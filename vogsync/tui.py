"""Interactive terminal UI and offline repository analyzer."""

import argparse
from dataclasses import dataclass, field
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Dict, List, Optional, Tuple

from .commands import (
    command_commit,
    command_pin,
    command_project_git,
    command_remote,
    command_status,
)
from .config import check_url, configured_url, load_config, load_settings, save_settings
from .deploy import command_deploy
from .doctor import command_doctor
from .git import current_branch, git, push_upstream, upstream
from .groups import (
    active_project,
    command_group_init,
    group_repository,
    pointers,
    registered_groups,
    repository_root,
    safe_destination,
    select_group_branch,
    sync_group,
)
from .output import CONFIG_FILE_NAME, ToolError, VERSION, say
from .pull import command_pull


@dataclass
class ProjectInfo:
    name: str
    is_group: bool
    remote_url: Optional[str]
    committed: bool
    staged: int = 0
    unstaged: int = 0
    untracked: int = 0
    group_initialized: bool = True
    group_branch: Optional[str] = None
    group_upstream: Optional[str] = None
    group_ahead: int = 0
    group_behind: int = 0
    group_unpinned: bool = False
    group_staged_pointer: bool = False
    error: Optional[str] = None

    @property
    def dirty(self) -> int:
        return self.staged + self.unstaged + self.untracked


@dataclass
class Recommendation:
    priority: int
    action: str
    label: str
    detail: str
    project: Optional[str] = None


@dataclass
class RepoState:
    root: Path
    active_project: Optional[str]
    branch: Optional[str]
    upstream: Optional[str]
    ahead: int
    behind: int
    has_head: bool
    has_remotes: bool
    user_name: str
    user_email: str
    operations_in_progress: List[str] = field(default_factory=list)
    conflicts: List[str] = field(default_factory=list)
    nested_repos: List[str] = field(default_factory=list)
    config_dirty: bool = False
    config_error: Optional[str] = None
    projects: List[ProjectInfo] = field(default_factory=list)
    recommendations: List[Recommendation] = field(default_factory=list)


def _porcelain_counts(root: Path) -> Dict[str, Tuple[int, int, int]]:
    """Return (staged, unstaged, untracked) counts grouped by top-level entry."""
    counts: Dict[str, List[int]] = {}
    output = git(["--no-optional-locks", "status", "--porcelain=v1", "-z", "--untracked-files=all"], root).stdout
    items = output.split("\0")
    i = 0
    while i < len(items):
        entry = items[i]
        i += 1
        if not entry or len(entry) < 4:
            continue
        xy = entry[:2]
        rel = entry[3:]
        if xy[0] in ("R", "C"):
            i += 1
        top = rel.split("/", 1)[0]
        bucket = counts.setdefault(top, [0, 0, 0])
        if xy == "??":
            bucket[2] += 1
        else:
            if xy[0] not in (" ", "?"):
                bucket[0] += 1
            if xy[1] not in (" ", "?"):
                bucket[1] += 1
    return {k: (v[0], v[1], v[2]) for k, v in counts.items()}


def _git_config_get(root: Path, key: str) -> str:
    try:
        return git(["--no-optional-locks", "config", "--get", key], root).stdout.strip()
    except ToolError:
        return ""


def _ahead_behind(root: Path) -> Tuple[int, int]:
    counts = git(["--no-optional-locks", "rev-list", "--left-right", "--count", "HEAD...@{upstream}"], root).stdout.split()
    return int(counts[0]), int(counts[1])


def analyze_repo(root: Path) -> RepoState:
    """Inspect repository and project health offline without modifying anything."""
    try:
        active = active_project(root)
    except ToolError:
        active = None
    user_name = _git_config_get(root, "user.name")
    user_email = _git_config_get(root, "user.email")
    try:
        git(["--no-optional-locks", "rev-parse", "--verify", "HEAD^{commit}"], root)
        has_head = True
    except ToolError:
        has_head = False
    branch = current_branch(root)
    has_remotes = bool(git(["--no-optional-locks", "remote"], root).stdout.splitlines())
    tracking = None
    ahead = behind = 0
    if branch is not None:
        try:
            tracking = upstream(root)
            if has_head:
                ahead, behind = _ahead_behind(root)
        except ToolError:
            tracking = None

    operations = []
    for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "BISECT_LOG"):
        marker_path = Path(git(["--no-optional-locks", "rev-parse", "--git-path", marker], root).stdout.strip())
        if (root / marker_path).exists():
            operations.append(marker)

    conflicts = []
    seen_conflicts = set()
    for entry in git(["--no-optional-locks", "ls-files", "--stage", "-z"], root).stdout.split("\0"):
        if not entry:
            continue
        meta, path = entry.split("\t", 1)
        if meta.split()[-1] != "0" and path not in seen_conflicts:
            seen_conflicts.add(path)
            conflicts.append(path)

    groups: Dict[str, str] = {}
    group_error: Optional[str] = None
    try:
        groups = registered_groups(root)
    except ToolError as exc:
        group_error = str(exc)

    nested_repos: List[str] = []
    for directory, directories, files in os.walk(root, followlinks=False):
        path = Path(directory)
        if path != root and (".git" in directories or ".git" in files):
            rel = path.relative_to(root).as_posix()
            if rel not in groups:
                nested_repos.append(rel)
        if ".git" in directories:
            directories.remove(".git")
    nested_repos.sort()

    config: Dict[str, str] = {}
    excluded: List[str] = []
    config_error: Optional[str] = None
    try:
        config, excluded = load_settings(root)
    except ToolError as exc:
        config_error = str(exc)
    config_dirty = bool(
        git(["--no-optional-locks", "status", "--porcelain", "--untracked-files=all", "--", CONFIG_FILE_NAME], root).stdout.strip()
    )

    project_names = set(config) | set(groups)
    if has_head:
        tree = git(["--no-optional-locks", "ls-tree", "-z", "--name-only", "-d", "HEAD"], root).stdout
        project_names.update(name for name in tree.split("\0") if name and not name.startswith("."))
    for entry in root.iterdir():
        if not entry.name.startswith(".") and entry.is_dir():
            ignored = subprocess.run(
                ["git", "check-ignore", "-q", "--", entry.name],
                cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            if ignored.returncode == 1:
                project_names.add(entry.name)

    top_counts = _porcelain_counts(root)
    projects: List[ProjectInfo] = []
    for name in sorted(project_names - set(excluded)):
        is_group = name in groups
        url = config.get(name)
        if is_group:
            committed = bool(
                has_head and git(["--no-optional-locks", "ls-tree", "HEAD", "--", ":(literal)" + name], root).stdout.startswith("160000 commit ")
            )
            group_dir = root / name
            if not (group_dir / ".git").exists():
                projects.append(ProjectInfo(
                    name=name, is_group=True, remote_url=url, committed=committed,
                    group_initialized=False, error=group_error,
                ))
                continue
            try:
                group = group_repository(root, name)
                assert group is not None
                g_branch = current_branch(group)
                g_upstream = None
                g_ahead = g_behind = 0
                if g_branch is not None:
                    try:
                        g_upstream = upstream(group)
                        g_ahead, g_behind = _ahead_behind(group)
                    except ToolError:
                        g_upstream = None
                g_counts = _porcelain_counts(group)
                g_staged = sum(v[0] for v in g_counts.values())
                g_unstaged = sum(v[1] for v in g_counts.values())
                g_untracked = sum(v[2] for v in g_counts.values())
                committed_ptr, staged_ptr = pointers(root, name)
                g_head = git(["--no-optional-locks", "rev-parse", "HEAD"], group).stdout.strip()
                projects.append(ProjectInfo(
                    name=name, is_group=True, remote_url=url, committed=committed,
                    staged=g_staged, unstaged=g_unstaged, untracked=g_untracked,
                    group_initialized=True, group_branch=g_branch, group_upstream=g_upstream,
                    group_ahead=g_ahead, group_behind=g_behind,
                    group_unpinned=(committed_ptr != g_head),
                    group_staged_pointer=(staged_ptr != committed_ptr),
                    error=group_error,
                ))
            except ToolError as exc:
                projects.append(ProjectInfo(
                    name=name, is_group=True, remote_url=url, committed=committed,
                    group_initialized=True, error=str(exc),
                ))
        else:
            committed = False
            if has_head:
                entry = git(["--no-optional-locks", "ls-tree", "HEAD", "--", ":(literal)" + name], root).stdout
                committed = entry.startswith("040000 tree ")
            staged, unstaged, untracked = top_counts.get(name, (0, 0, 0))
            err = None
            target = root / name
            if target.is_symlink() or (target.exists() and not target.is_dir()):
                err = "Not a regular directory: {}".format(target)
            elif not target.exists() and not committed and not url:
                err = "Directory does not exist"
            projects.append(ProjectInfo(
                name=name, is_group=False, remote_url=url, committed=committed,
                staged=staged, unstaged=unstaged, untracked=untracked, error=err,
            ))

    recs: List[Recommendation] = []
    if not user_name or not user_email:
        recs.append(Recommendation(10, "set_identity", "Configure Git identity", "user.name or user.email is missing"))
    if not has_head:
        recs.append(Recommendation(10, "initial_commit", "Create initial commit", "Repository has no commits yet"))
    elif branch is None:
        recs.append(Recommendation(10, "switch_branch", "Select a local branch", "HEAD is currently detached"))
    if has_head and not has_remotes:
        recs.append(Recommendation(15, "add_origin", "Add main repo remote (origin)", "No remote configured for main repo"))
    elif has_head and branch is not None and has_remotes and tracking is None:
        recs.append(Recommendation(15, "push_set_upstream", "Set upstream for '{}'".format(branch), "Branch has no tracking upstream"))

    for proj in projects:
        if proj.is_group and not proj.group_initialized:
            recs.append(Recommendation(20, "group_init", "Initialize group '{}'".format(proj.name), "Submodule checkout is not initialized", proj.name))
        elif proj.is_group and proj.group_initialized and proj.group_branch is None and proj.error is None:
            recs.append(Recommendation(20, "group_switch_branch", "Select branch for group '{}'".format(proj.name), "Group HEAD is detached", proj.name))
    if config_dirty and not config_error:
        recs.append(Recommendation(20, "commit_config", "Commit {}".format(CONFIG_FILE_NAME), "Project remote configuration has uncommitted changes"))

    for proj in projects:
        if proj.dirty > 0:
            parts = []
            if proj.staged:
                parts.append("{} staged".format(proj.staged))
            if proj.unstaged:
                parts.append("{} modified".format(proj.unstaged))
            if proj.untracked:
                parts.append("{} untracked".format(proj.untracked))
            recs.append(Recommendation(30, "commit_project", "Commit changes in '{}'".format(proj.name), ", ".join(parts), proj.name))
        elif not proj.is_group and not proj.committed and proj.remote_url and proj.error is None:
            recs.append(Recommendation(30, "pull_project", "Pull '{}' from remote".format(proj.name), "Project is not committed locally yet", proj.name))
        if proj.is_group and proj.group_initialized and proj.group_branch and proj.group_behind > 0:
            recs.append(Recommendation(25, "sync_group", "Sync group '{}' ({} behind)".format(proj.name, proj.group_behind), "Fast-forward from collaboration upstream and pin", proj.name))
        if proj.is_group and proj.group_initialized and proj.group_branch and proj.group_unpinned:
            recs.append(Recommendation(35, "pin_group", "Pin group '{}' in parent".format(proj.name), "Group HEAD is not recorded in main repo", proj.name))
        if proj.is_group and proj.group_initialized and proj.group_branch and proj.group_ahead > 0:
            recs.append(Recommendation(35, "push_group", "Push group '{}' ({} ahead)".format(proj.name, proj.group_ahead), "Push commits to collaboration upstream", proj.name))

    if behind > 0:
        recs.append(Recommendation(40, "pull_main", "Pull main repo ({} behind)".format(behind), "Fast-forward from {}".format(tracking or "upstream")))
    if ahead > 0:
        recs.append(Recommendation(40, "push_main", "Push main repo ({} ahead)".format(ahead), "Push commits to {}".format(tracking or "upstream")))

    for proj in projects:
        if not proj.remote_url and proj.error is None:
            recs.append(Recommendation(50, "set_remote", "Configure Vogsphere URL for '{}'".format(proj.name), "No deployment remote set (or exclude directory)", proj.name))

    for proj in projects:
        group_ok = (not proj.is_group) or (
            proj.group_initialized and proj.group_branch is not None and proj.group_upstream is not None
            and not proj.group_unpinned and not proj.group_staged_pointer
        )
        if proj.remote_url and proj.committed and proj.dirty == 0 and proj.error is None and has_head and branch is not None and tracking is not None and group_ok:
            recs.append(Recommendation(60, "deploy_project", "Deploy '{}' to Vogsphere".format(proj.name), "Clean and ready to deploy", proj.name))

    recs.sort(key=lambda r: (r.priority, 0 if r.project == active else 1, r.project or "", r.label))
    return RepoState(
        root=root, active_project=active, branch=branch, upstream=tracking,
        ahead=ahead, behind=behind, has_head=has_head, has_remotes=has_remotes,
        user_name=user_name, user_email=user_email,
        operations_in_progress=operations, conflicts=conflicts, nested_repos=nested_repos,
        config_dirty=config_dirty, config_error=config_error,
        projects=projects, recommendations=recs,
    )


def _use_color() -> bool:
    return os.name != "nt" and sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def _style(text: str, code: str) -> str:
    return "\033[{}m{}\033[0m".format(code, text) if _use_color() else text


def _clear_screen() -> None:
    if sys.stdout.isatty():
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()


def read_key() -> str:
    """Read a single navigation keypress without leaving the terminal in raw mode."""
    if os.name == "nt":
        import msvcrt
        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):
            ext = msvcrt.getwch()
            return {"H": "UP", "P": "DOWN", "K": "LEFT", "M": "RIGHT"}.get(ext, "")
        if ch in ("\r", "\n"):
            return "ENTER"
        if ch == "\x03":
            raise KeyboardInterrupt
        if ch == "\x1b":
            return "ESC"
        return ch
    import termios
    import tty
    fd = sys.stdin.fileno()
    try:
        old = termios.tcgetattr(fd)
    except termios.error:
        return input().strip() or "ENTER"
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch == "\x03":
            raise KeyboardInterrupt
        if ch in ("\r", "\n"):
            return "ENTER"
        if ch == "\x1b":
            ch2 = sys.stdin.read(1)
            if ch2 == "[":
                ch3 = sys.stdin.read(1)
                return {"A": "UP", "B": "DOWN", "C": "RIGHT", "D": "LEFT"}.get(ch3, "")
            return "ESC"
        return ch
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def _prompt(text: str, default: str = "") -> str:
    suffix = " [{}]".format(default) if default else ""
    value = input("{}{}: ".format(text, suffix)).strip()
    return value or default


def _confirm(text: str, default: bool = False) -> bool:
    hint = "Y/n" if default else "y/N"
    reply = input("{} [{}]: ".format(text, hint)).strip().lower()
    if not reply:
        return default
    return reply in ("y", "yes", "o", "oui")


def _pause() -> None:
    if sys.stdin.isatty():
        input("\nPress Enter to continue...")


def _find_project(state: RepoState, name: Optional[str]) -> Optional[ProjectInfo]:
    for proj in state.projects:
        if proj.name == name:
            return proj
    return None


def _switch_group_branch(root: Path, group: Path, target: str) -> None:
    select_group_branch(root, group, target)


def execute_action(state: RepoState, rec: Recommendation, prompt_fn=_prompt, confirm_fn=_confirm) -> bool:
    """Execute one guided recommendation. Returns False if user cancelled."""
    root = state.root
    action = rec.action
    project = rec.project

    if action == "set_identity":
        name = prompt_fn("Git user.name", state.user_name)
        email = prompt_fn("Git user.email", state.user_email)
        if not name or not email:
            raise ToolError("Both user.name and user.email are required.")
        git(["config", "user.name", name], root)
        git(["config", "user.email", email], root)
        say("Git identity updated.", "success")
        return True

    if action == "initial_commit":
        status = git(["status", "--porcelain"], root).stdout.strip()
        msg = prompt_fn("Initial commit message", "Initial commit")
        if not msg:
            raise ToolError("Commit message must not be empty.")
        if status and confirm_fn("Stage all files for the initial commit?", default=True):
            git(["add", "-A"], root)
            git(["commit", "-m", msg], root)
        else:
            git(["commit", "--allow-empty", "-m", msg], root)
        say("Initial commit created.", "success")
        return True

    if action == "switch_branch":
        branches = [b.strip() for b in git(["branch", "--format=%(refname:short)"], root).stdout.splitlines() if b.strip()]
        if branches:
            print("Local branches: " + ", ".join(branches))
        target = prompt_fn("Branch to switch to (or new branch name)", branches[0] if branches else "main")
        if not target:
            return False
        if target in branches:
            git(["switch", target], root)
        else:
            git(["switch", "-c", target], root)
        say("Switched to branch {}.".format(target), "success")
        return True

    if action == "add_origin":
        url = prompt_fn("Main repo remote URL (GitHub)")
        if not url:
            return False
        check_url(url)
        git(["remote", "add", "origin", url], root)
        say("Added remote 'origin'.", "success")
        return True

    if action == "push_set_upstream":
        remotes = git(["remote"], root).stdout.splitlines()
        remote = "origin" if "origin" in remotes else (remotes[0] if remotes else "")
        if not remote or not state.branch:
            raise ToolError("A remote and a local branch are required.")
        if not confirm_fn("Push and track {}/{}?".format(remote, state.branch), default=True):
            return False
        git(["push", "-u", remote, state.branch], root)
        say("Pushed and configured upstream {}/{}.".format(remote, state.branch), "success")
        return True

    if action == "group_init":
        assert project is not None
        if not confirm_fn("Initialize group submodule '{}'?".format(project), default=True):
            return False
        command_group_init(argparse.Namespace(project=project, branch=None), root)
        return True

    if action == "group_switch_branch":
        assert project is not None
        group = group_repository(root, project)
        assert group is not None
        branches = [b.strip() for b in git(["branch", "--format=%(refname:short)"], group).stdout.splitlines() if b.strip()]
        if branches:
            print("Local group branches: " + ", ".join(branches))
        target = prompt_fn("Branch to select in {}".format(project), branches[0] if branches else "main")
        if not target:
            return False
        _switch_group_branch(root, group, target)
        say("Group {} switched to {}.".format(project, target), "success")
        return True

    if action == "sync_group":
        assert project is not None
        sync_group(root, project, no_pin=False, push=False)
        return True

    if action == "commit_config":
        msg = prompt_fn("Commit message for {}".format(CONFIG_FILE_NAME), "Track Vogsphere configuration")
        if not msg:
            return False
        git(["add", "--", CONFIG_FILE_NAME], root)
        git(["commit", "-m", msg, "--", CONFIG_FILE_NAME], root)
        say("Committed {}.".format(CONFIG_FILE_NAME), "success")
        if state.upstream and confirm_fn("Push main repo to {}?".format(state.upstream), default=False):
            push_upstream(root)
            say("Pushed main repo.", "success")
        return True

    if action == "commit_project":
        assert project is not None
        info = _find_project(state, project)
        if info and (info.unstaged > 0 or info.untracked > 0):
            if confirm_fn("Stage all changes in '{}' before committing?".format(project), default=True):
                command_project_git(argparse.Namespace(project=project, command="add", cached=False, staged=False), root)
        msg = prompt_fn("Commit message for '{}'".format(project))
        if not msg:
            raise ToolError("Commit message must not be empty.")
        can_push = bool(state.upstream and (not info or not info.is_group or info.group_upstream))
        do_push = can_push and confirm_fn("Push after committing?", default=False)
        command_commit(argparse.Namespace(project=project, message=msg, all=False, push=do_push, no_pin=False), root)
        return True

    if action == "pin_group":
        assert project is not None
        command_pin(argparse.Namespace(project=project), root)
        return True

    if action == "push_group":
        assert project is not None
        group = group_repository(root, project)
        assert group is not None
        push_upstream(group)
        say("Group {} pushed to collaboration upstream.".format(project), "success")
        return True

    if action == "pull_main":
        if not confirm_fn("Fast-forward main repo from {}?".format(state.upstream or "upstream"), default=True):
            return False
        git(["pull", "--ff-only"], root)
        say("Main repo updated.", "success")
        return True

    if action == "push_main":
        if not confirm_fn("Push main repo to {}?".format(state.upstream or "upstream"), default=True):
            return False
        push_upstream(root)
        say("Main repo pushed.", "success")
        return True

    if action == "set_remote":
        assert project is not None
        answer = prompt_fn("Vogsphere URL for '{}' (or type 'exclude' to ignore directory)".format(project))
        if not answer:
            return False
        if answer.lower() == "exclude":
            if not confirm_fn("Add '{}' to 'exclude' in {}?".format(project, CONFIG_FILE_NAME), default=False):
                return False
            config, excluded = load_settings(root)
            if project not in excluded:
                excluded.append(project)
            save_settings(root, config, excluded)
            say("Excluded '{}' in {}.".format(project, CONFIG_FILE_NAME), "success")
            return True
        check_url(answer)
        group = group_repository(root, project) if project in registered_groups(root) else None
        safe_destination(root, answer, group)
        command_remote(argparse.Namespace(remote_command="set", project=project, url=answer), root)
        return True

    if action == "pull_project":
        assert project is not None
        info = _find_project(state, project)
        branch = prompt_fn("Remote branch to pull", "master")
        dry_run = confirm_fn("Run --dry-run check first?", default=False)
        force = False
        if not dry_run and info and not info.is_group:
            force = confirm_fn("Use --force on conflicts or unrelated histories?", default=False)
        command_pull(argparse.Namespace(project=project, branch=branch, dry_run=dry_run, force=force, upstream=False), root)
        return True

    if action == "deploy_project":
        assert project is not None
        info = _find_project(state, project)
        url = (info.remote_url if info else None) or configured_url(load_config(root), project)
        branch = prompt_fn("Target Vogsphere branch", "master")
        if confirm_fn("Run --dry-run check first?", default=True):
            command_deploy(argparse.Namespace(project=project, pull=False, dry_run=True, branch=branch, force=False), root)
            if not confirm_fn("Proceed with real force-push deploy of '{}' to {} ({})?".format(project, url, branch), default=False):
                say("Deployment cancelled.", "warning")
                return False
        elif not confirm_fn("Confirm force-push deploy of '{}' to {} ({})?".format(project, url, branch), default=False):
            say("Deployment cancelled.", "warning")
            return False
        command_deploy(argparse.Namespace(project=project, pull=False, dry_run=False, branch=branch, force=False), root)
        return True

    return False


def _draw_dashboard(state: RepoState, cursor: int) -> None:
    _clear_screen()
    width = max(60, min(92, shutil.get_terminal_size((80, 24)).columns))
    print(_style("vogsync v{}".format(VERSION), "1;36") + "  " + _style(str(state.root), "2"))
    branch_text = state.branch or "(detached HEAD)"
    if state.upstream:
        sync_bits = []
        if state.ahead:
            sync_bits.append("{} ahead".format(state.ahead))
        if state.behind:
            sync_bits.append("{} behind".format(state.behind))
        upstream_text = "{} ({})".format(state.upstream, ", ".join(sync_bits) if sync_bits else "in sync")
    else:
        upstream_text = "no upstream"
    active_text = state.active_project or "(root)"
    print("Branch: {} -> {}   Active: {}".format(branch_text, upstream_text, active_text))
    print("-" * width)

    if state.operations_in_progress or state.conflicts or state.nested_repos or state.config_error:
        print(_style("Blockers:", "1;31"))
        if state.operations_in_progress:
            print("  ! Git operation in progress: " + ", ".join(state.operations_in_progress))
        if state.conflicts:
            print("  ! Unresolved conflicts: " + ", ".join(state.conflicts[:5]))
        if state.nested_repos:
            print("  ! Nested Git repositories: " + ", ".join(state.nested_repos[:5]))
        if state.config_error:
            print("  ! Config error: " + state.config_error)
        print()

    print(_style("Recommended Next Steps:", "1"))
    if not state.recommendations:
        print("  " + _style("Everything looks clean and synchronized.", "32"))
    else:
        for idx, rec in enumerate(state.recommendations[:9]):
            prefix = _style(">", "1;36") if idx == cursor else " "
            tag = "[{}] ".format(idx + 1)
            line = "{} {}{} — {}".format(prefix, tag, rec.label, _style(rec.detail, "2"))
            print(_style(line, "1") if idx == cursor else line)

    print("\n" + _style("Projects ({}):".format(len(state.projects)), "1"))
    if not state.projects:
        print("  (none discovered)")
    else:
        for proj in state.projects[:8]:
            kind = "group" if proj.is_group else "dir"
            if proj.error:
                state_str = _style("error", "31")
            elif proj.dirty:
                state_str = _style("{} change(s)".format(proj.dirty), "33")
            elif not proj.committed:
                state_str = _style("uncommitted", "33")
            elif not proj.remote_url:
                state_str = _style("no URL", "33")
            elif proj.is_group and proj.group_unpinned:
                state_str = _style("unpinned", "33")
            else:
                state_str = _style("ready", "32")
            marker = "*" if proj.name == state.active_project else " "
            print("  {}{:<20} {:<6} {}".format(marker, proj.name[:20], kind, state_str))
        if len(state.projects) > 8:
            print("  ... and {} more (press 'p')".format(len(state.projects) - 8))

    print("\n" + _style("↑/↓ move · Enter/1-9 run · p projects · s status --remote · d doctor · r refresh · q quit", "2"))


def _project_menu(state: RepoState, proj: ProjectInfo) -> None:
    root = state.root
    while True:
        _clear_screen()
        print(_style("Project: {}".format(proj.name), "1;36") + (" [group]" if proj.is_group else " [regular]"))
        print("Remote URL: {}".format(proj.remote_url or "(not set)"))
        if proj.is_group:
            print("Group branch: {}  Upstream: {}".format(proj.group_branch or "(detached/uninit)", proj.group_upstream or "(none)"))
        print("Changes: {} staged, {} modified, {} untracked".format(proj.staged, proj.unstaged, proj.untracked))
        options = [
            ("1", "Status & diff", "inspect"),
            ("2", "Stage & commit", "commit"),
            ("3", "Pull from Vogsphere URL", "pull"),
            ("4", "Deploy to Vogsphere", "deploy"),
            ("5", "Set Vogsphere URL / exclude", "remote"),
            ("6", "Commit log", "log"),
            ("7", "Unstage changes (restore --staged)", "unstage"),
            ("8", "Discard unstaged changes (restore)", "discard"),
        ]
        if proj.is_group:
            options.append(("9", "Pin / push / init group", "group"))
            if proj.group_initialized:
                options.append(("0", "Sync from collaboration upstream", "sync"))
        print()
        for key, title, _ in options:
            print("  [{}] {}".format(key, title))
        print("  [b] Back")
        choice = read_key().lower()
        if choice in ("b", "q", "esc"):
            return
        mapping = {k: act for k, _, act in options}
        act = mapping.get(choice)
        if not act:
            continue
        print()
        try:
            if act == "inspect":
                command_status(root, False, proj.name)
                print()
                command_project_git(argparse.Namespace(project=proj.name, command="diff", cached=False, staged=False), root)
                command_project_git(argparse.Namespace(project=proj.name, command="diff", cached=True, staged=False), root)
            elif act == "commit":
                execute_action(state, Recommendation(30, "commit_project", "", "", proj.name))
            elif act == "pull":
                execute_action(state, Recommendation(30, "pull_project", "", "", proj.name))
            elif act == "deploy":
                execute_action(state, Recommendation(60, "deploy_project", "", "", proj.name))
            elif act == "remote":
                execute_action(state, Recommendation(50, "set_remote", "", "", proj.name))
            elif act == "log":
                command_project_git(argparse.Namespace(project=proj.name, command="log", cached=False, staged=False), root)
            elif act == "unstage":
                command_project_git(argparse.Namespace(project=proj.name, command="restore", cached=False, staged=True), root)
                say("Unstaged changes in {}.".format(proj.name), "success")
            elif act == "discard":
                if _confirm("Discard ALL unstaged changes in '{}'? This cannot be undone.".format(proj.name), default=False):
                    command_project_git(argparse.Namespace(project=proj.name, command="restore", cached=False, staged=False), root)
                    say("Discarded unstaged changes in {}.".format(proj.name), "warning")
            elif act == "group":
                if not proj.group_initialized:
                    execute_action(state, Recommendation(20, "group_init", "", "", proj.name))
                elif proj.group_branch is None:
                    execute_action(state, Recommendation(20, "group_switch_branch", "", "", proj.name))
                elif proj.group_unpinned:
                    execute_action(state, Recommendation(35, "pin_group", "", "", proj.name))
                elif proj.group_ahead > 0:
                    execute_action(state, Recommendation(35, "push_group", "", "", proj.name))
                else:
                    say("Group {} is initialized, on branch {}, and pinned.".format(proj.name, proj.group_branch), "success")
            elif act == "sync":
                execute_action(state, Recommendation(25, "sync_group", "", "", proj.name))
        except (ToolError, KeyboardInterrupt) as exc:
            say("{}".format(exc), "error", error=True)
        _pause()
        state = analyze_repo(root)
        updated = _find_project(state, proj.name)
        if updated is None:
            return
        proj = updated


def _pick_project(state: RepoState) -> None:
    if not state.projects:
        print("\nNo projects found in {}.".format(state.root))
        _pause()
        return
    cursor = 0
    for idx, proj in enumerate(state.projects):
        if proj.name == state.active_project:
            cursor = idx
            break
    while True:
        _clear_screen()
        print(_style("Select a Project:", "1;36") + "\n")
        for idx, proj in enumerate(state.projects):
            marker = _style(">", "1;36") if idx == cursor else " "
            kind = "group" if proj.is_group else "dir"
            print("{} {:<22} [{}] ({} change(s))".format(marker, proj.name, kind, proj.dirty))
        print("\n" + _style("↑/↓ move · Enter select · b back", "2"))
        key = read_key()
        if key in ("UP", "k"):
            cursor = (cursor - 1) % len(state.projects)
        elif key in ("DOWN", "j"):
            cursor = (cursor + 1) % len(state.projects)
        elif key in ("b", "q", "ESC"):
            return
        elif key == "ENTER":
            _project_menu(state, state.projects[cursor])
            return


def command_tui() -> int:
    """Launch the interactive repository assistant."""
    root = repository_root()
    cursor = 0
    while True:
        state = analyze_repo(root)
        visible = state.recommendations[:9]
        if visible:
            cursor = min(cursor, len(visible) - 1)
        else:
            cursor = 0
        _draw_dashboard(state, cursor)
        key = read_key()
        low = key.lower()
        if low in ("q", "esc"):
            print()
            return 0
        if key in ("UP", "k") and visible:
            cursor = (cursor - 1) % len(visible)
        elif key in ("DOWN", "j") and visible:
            cursor = (cursor + 1) % len(visible)
        elif low == "r":
            continue
        elif low == "p":
            _pick_project(state)
        elif low == "s":
            print()
            try:
                command_status(root, check_remote=True, project=None)
            except ToolError as exc:
                say("{}".format(exc), "error", error=True)
            _pause()
        elif low == "d":
            print()
            try:
                command_doctor(root, check_remote=False, target_branch="master")
            except ToolError as exc:
                say("{}".format(exc), "error", error=True)
            _pause()
        elif (key == "ENTER" and visible) or (key.isdigit() and 1 <= int(key) <= len(visible)):
            chosen = visible[cursor if key == "ENTER" else int(key) - 1]
            print()
            try:
                execute_action(state, chosen)
            except (ToolError, KeyboardInterrupt) as exc:
                say("{}".format(exc), "error", error=True)
            _pause()
