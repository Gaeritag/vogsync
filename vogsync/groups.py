"""Layout resolution, registered group submodules, and parent pinning."""

import argparse
import os
from pathlib import Path
import re
import tempfile
from typing import Dict, Optional, Tuple

from .config import (
    check_url,
    destination_key,
    group_clone_url,
    load_config,
    repository_destinations,
    validate_project,
)
from .git import current_branch, git, index_entries, preflight_repository, push_upstream, upstream
from .output import ToolError, say


def registered_groups(root: Path) -> Dict[str, str]:
    """Accept only .gitmodules registrations backed by committed/index gitlinks."""
    modules = root / ".gitmodules"
    entries = index_entries(root)
    links = {path for path, value in entries.items() if value[0] == "160000"}
    groups = {}
    if modules.is_symlink():
        raise ToolError(".gitmodules must not be a symlink.")
    if modules.exists():
        data = git(["config", "--null", "--file", str(modules), "--list"], root).stdout
        sections = {}
        for item in data.split("\0"):
            if not item:
                continue
            key, _, value = item.partition("\n")
            match = re.fullmatch(r"submodule\.(.+)\.([^.]+)", key)
            if match:
                section = sections.setdefault(match[1], {})
                if match[2] not in ("path", "url"):
                    continue
                if match[2] in section:
                    raise ToolError("Duplicate .gitmodules registration: {}.".format(key))
                section[match[2]] = value
        for section in sections.values():
            if set(section) != {"path", "url"}:
                raise ToolError("Malformed .gitmodules registration: each group needs path and url.")
            path, url = section["path"], section["url"]
            validate_project(path)
            check_url(url)
            if path in groups or path not in links:
                raise ToolError("Malformed submodule registration at {}: expected one index gitlink.".format(path))
            committed = git(["ls-tree", "HEAD", "--", ":(literal)" + path], root).stdout
            if not committed.startswith("160000 commit "):
                raise ToolError("Commit the submodule registration for {} first.".format(path))
            if (root / path).is_symlink():
                raise ToolError("Group path must not be a symlink: {}.".format(path))
            groups[path] = url
    if groups:
        registration = entries.get(".gitmodules")
        committed_modules = git(["ls-tree", "HEAD", "--", ".gitmodules"], root).stdout
        if (not registration or registration[0] not in ("100644", "100755") or
                not committed_modules.startswith(("100644 blob ", "100755 blob "))):
            raise ToolError("Commit .gitmodules as a regular file before using group repositories.")
    if links != set(groups):
        raise ToolError("Submodule/gitlink at {} has no valid .gitmodules registration.".format(", ".join(sorted(links - set(groups)))))
    return groups


def group_repository(root: Path, project: str) -> Optional[Path]:
    """Return the checkout path of a registered group, or None for regular projects."""
    groups = registered_groups(root)
    if project not in groups:
        return None
    path = root / project
    if not (path / ".git").exists():
        raise ToolError("Group {} is uninitialized. Run 'git submodule update --init -- {}' explicitly, then select a branch with 'git -C {} switch <branch>'.".format(project, project, project))
    if Path(git(["rev-parse", "--show-toplevel"], path).stdout.strip()).resolve() != path.resolve():
        raise ToolError("Invalid group checkout: {}.".format(path))
    check_layout(path, {})
    return path


def check_layout(root: Path, groups: Dict[str, str]) -> None:
    """Reject nested Git repositories outside registered group roots."""
    def scan_error(exc: OSError) -> None:
        raise ToolError("Could not inspect project layout: {}".format(exc))

    for directory, directories, files in os.walk(root, followlinks=False, onerror=scan_error):
        path = Path(directory)
        if path != root and (".git" in directories or ".git" in files):
            relative = path.relative_to(root).as_posix()
            if relative not in groups:
                raise ToolError("Nested Git repository at {}; only registered top-level groups are supported.".format(relative))
        if ".git" in directories:
            directories.remove(".git")
    if not groups and any(value[0] == "160000" for value in index_entries(root).values()):
        raise ToolError("Nested submodules inside group repositories are unsupported.")


def repository_root() -> Path:
    """Resolve the repository root, including worktrees and submodules."""
    root = Path(git(["rev-parse", "--show-toplevel"]).stdout.strip()).resolve()
    # Accidental nested repositories must not hide the main repo, whereas a
    # registered top-level group submodule resolves back to its parent.
    for parent in root.parents:
        if (parent / ".git").exists():
            groups = registered_groups(parent)
            relative = root.relative_to(parent)
            if len(relative.parts) != 1 or relative.name not in groups:
                raise ToolError("Nested Git repository at {}; only registered top-level submodules are supported.".format(relative))
            return parent
    return root


def active_project(root: Path) -> Optional[str]:
    """Return the top-level directory containing the working directory."""
    try:
        parts = Path.cwd().resolve().relative_to(root.resolve()).parts
    except ValueError:
        raise ToolError("The current directory is outside the repository root.")
    return parts[0] if parts else None


def project_directory(root: Path, project: str) -> Path:
    """Ensure the named project exists as a real directory."""
    validate_project(project)
    path = root / project
    groups = registered_groups(root)
    if project in groups and not path.exists():
        raise ToolError("Group {} is uninitialized. Run 'git submodule update --init -- {}' explicitly, then select its branch.".format(project, project))
    if path.is_symlink() or not path.is_dir():
        raise ToolError("Project must be an existing, non-symlink directory: {}".format(path))
    check_layout(root, groups)
    return path


def safe_destination(root: Path, url: str, group: Optional[Path] = None) -> None:
    """Reject project URLs pointing back to the main repo or group upstream."""
    protected = repository_destinations(root)
    if group:
        protected.update(repository_destinations(group))
        clone_url = group_clone_url(root, registered_groups(root)[group.name])
        protected.update(destination_key(context, clone_url) for context in (root, group))
    for context in (root, group) if group else (root,):
        candidates = {destination_key(context, url)}
        if url in git(["remote"], context).stdout.splitlines():
            candidates.update(
                destination_key(context, item)
                for item in git(["remote", "get-url", "--push", "--all", url], context).stdout.splitlines()
            )
        # Git applies the longest pushInsteadOf prefix to literal push URLs.
        rules = git(["config", "--null", "--list"], context).stdout.split("\0")
        rewrites = []
        for rule in rules:
            key, _, prefix = rule.partition("\n")
            if key.startswith("url.") and key.endswith(".pushinsteadof") and url.startswith(prefix):
                rewrites.append((len(prefix), key[4:-14] + url[len(prefix):]))
        if rewrites:
            candidates.add(destination_key(context, max(rewrites, key=lambda item: item[0])[1]))
        if candidates & protected:
            raise ToolError("Deployment points to the main repo or group collaboration repository; use a separate Vogsphere destination.")


def pointers(root: Path, project: str) -> Tuple[str, str]:
    """Return the committed and indexed parent gitlink object IDs."""
    entry = index_entries(root).get(project)
    if not entry or entry[0] != "160000":
        raise ToolError("Missing index gitlink for {}.".format(project))
    line = git(["ls-tree", "HEAD", "--", ":(literal)" + project], root).stdout
    if not line.startswith("160000 commit "):
        raise ToolError("Missing committed parent pointer for {}.".format(project))
    return line.split()[2], entry[1]


def preflight_pointer(root: Path, project: str, target: str, allow_target: bool = False) -> None:
    """Guard against clobbering an existing staged group pointer or .gitmodules edit."""
    committed, staged = pointers(root, project)
    if staged != committed and not (allow_target and staged == target):
        raise ToolError("An already-staged group pointer for {} would be overwritten. Review 'git diff --cached -- {}' and explicitly unstage it before retrying.".format(project, project))
    for kind in ([], ["--cached"]):
        if git(["diff", *kind, "--name-only", "--", ".gitmodules"], root).stdout.strip():
            raise ToolError("Commit or restore .gitmodules registration changes explicitly before pinning a group.")


def unpublished_warning(project: str) -> None:
    say("Warning: group commits may be unpublished. Publishing the parent alone could reference an unavailable group commit. Push {} to its collaboration upstream FIRST, then push the parent.".format(project), "warning")


def group_status(root: Path, project: str) -> str:
    """Format detailed status for a registered group submodule."""
    committed, staged = pointers(root, project)
    deployment = load_config(root).get(project) or "missing; run vogsync remote set {} <Vogsphere URL>".format(project)
    try:
        group = group_repository(root, project)
    except ToolError as exc:
        return (
            "\nGroup {}: {}\n  Parent committed pointer: {}\n  Parent index pointer: {}\n"
            "  Group HEAD/branch/upstream/internal changes: unavailable\n  Deployment: {}"
        ).format(project, exc, committed, staged, deployment)
    assert group is not None
    head = git(["rev-parse", "HEAD"], group).stdout.strip()
    try:
        tracking = upstream(group)
        comparison = git(["rev-list", "--left-right", "--count", "HEAD...@{upstream}"], group).stdout.split()
        tracking += " (cached: {} ahead, {} behind)".format(*comparison)
    except ToolError as exc:
        tracking = str(exc)
    return (
        "\nGroup {}: initialized\n  Branch: {}\n  Upstream: {}\n"
        "  Parent committed pointer: {}\n  Parent index pointer: {}{}\n"
        "  Group HEAD: {}{}\n  Deployment: {}\n  Inside group (XY = staged/unstaged):\n{}"
    ).format(
        project,
        current_branch(group) or "detached HEAD; select a branch with git switch <branch>",
        tracking,
        committed,
        staged,
        " (staged pointer change)" if staged != committed else "",
        head,
        " (not recorded in parent; run vogsync pin {})".format(project) if head != committed else " (recorded)",
        deployment,
        git(["--no-optional-locks", "status", "--short"], group).stdout.rstrip() or "  (clean)",
    )


def pin_group(root: Path, project: str, expected: Optional[str] = None) -> bool:
    """Create a pointer-only parent commit for the group's HEAD while preserving unrelated index state."""
    group = group_repository(root, project)
    if group is None:
        raise ToolError("pin requires a registered group repository.")
    preflight_repository(root)
    preflight_repository(group)
    target = git(["rev-parse", "HEAD"], group).stdout.strip()
    group_branch = current_branch(group)
    if expected and target != expected:
        raise ToolError("Group HEAD changed after commit; review it before pinning.")
    preflight_pointer(root, project, target, allow_target=True)
    old = git(["rev-parse", "HEAD"], root).stdout.strip()
    branch = git(["symbolic-ref", "HEAD"], root).stdout.strip()
    committed, staged = pointers(root, project)
    if committed == target and staged == target:
        say("Group {} is already recorded; nothing to pin.".format(project), "success")
        return False
    index = root / Path(git(["rev-parse", "--git-path", "index"], root).stdout.strip())
    lock = index.with_name(index.name + ".lock")
    try:
        fd = os.open(str(lock), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise ToolError("Parent index is locked; no pointer commit created.")
    lock_stat = os.fstat(fd)
    os.close(fd)
    lock_owned = True

    def owns_lock() -> bool:
        try:
            current = lock.lstat()
            return (current.st_dev, current.st_ino) == (lock_stat.st_dev, lock_stat.st_ino)
        except FileNotFoundError:
            return False

    try:
        original_index = index.read_bytes()
        with tempfile.TemporaryDirectory(prefix="vogsync-pin-", dir=str(index.parent)) as directory:
            temporary = Path(directory)
            isolated = temporary / "index"
            env = dict(os.environ, GIT_INDEX_FILE=str(isolated))
            git(["read-tree", old], root, env=env)
            git(["update-index", "--add", "--cacheinfo", "160000,{},{}".format(target, project)], root, env=env)
            tree = git(["write-tree"], root, env=env).stdout.strip()
            message = temporary / "message"
            message.write_bytes("chore({}): update group repository revision\n".format(project).encode("utf-8"))
            hook_env = dict(env, GIT_EDITOR=":")
            for hook, arguments in (("pre-commit", []), ("prepare-commit-msg", [str(message), "message"]), ("commit-msg", [str(message)])):
                git(["hook", "run", "--ignore-missing", hook, "--", *arguments], root, env=hook_env)
            if not message.read_text(encoding="utf-8").strip():
                raise ToolError("Parent commit hook emptied the commit message; no parent commit created.")
            if git(["write-tree"], root, env=env).stdout.strip() != tree:
                raise ToolError("Parent commit hook changed the pointer-only index; no parent commit created.")
            preflight_repository(group)
            preflight_repository(root, own_index_lock=True)
            check_layout(root, registered_groups(root))
            if (git(["rev-parse", "HEAD"], group).stdout.strip() != target or
                    current_branch(group) != group_branch or
                    git(["symbolic-ref", "HEAD"], root).stdout.strip() != branch or
                    index.read_bytes() != original_index):
                raise ToolError("Repository state changed during parent hooks; no parent pointer recorded.")
            index_entries(root)
            preflight_pointer(root, project, target, allow_target=True)
            signing = git(["config", "--type=bool", "--default=false", "--get", "commit.gpgSign"], root).stdout.strip() == "true"
            commit = git(["commit-tree", *(["-S"] if signing else []), tree, "-p", old, "-F", str(message)], root, env=env).stdout.strip()
            preserved = temporary / "preserved-index"
            preserved.write_bytes(original_index)
            preserved_env = dict(os.environ, GIT_INDEX_FILE=str(preserved))
            git(["update-index", "--cacheinfo", "160000,{},{}".format(target, project)], root, env=preserved_env)
            if not owns_lock() or index.read_bytes() != original_index:
                raise ToolError("Parent index/lock changed during pinning; no parent pointer recorded.")
            lock.write_bytes(preserved.read_bytes())
            git(["update-ref", "-m", "vogsync: pin " + project, branch, commit, old], root)
            os.replace(str(lock), str(index))
            lock_owned = False
            say("Parent pointer committed: {} ({}).".format(project, commit), "success")
            try:
                git(["hook", "run", "--ignore-missing", "post-commit"], root, env=hook_env)
            except ToolError as exc:
                raise ToolError("Parent pointer commit {} succeeded, but post-commit hook failed. Commits retained.\n{}".format(commit, exc))
        return True
    finally:
        if lock_owned and owns_lock():
            lock.unlink()


def push_group_and_parent(root: Path, group: Path, pin: bool) -> None:
    """Push the group collaboration upstream first, then the parent if pinned."""
    group_head = git(["rev-parse", "HEAD"], group).stdout.strip()
    parent_head = git(["rev-parse", "HEAD"], root).stdout.strip()
    if pin and pointers(root, group.name) != (group_head, group_head):
        raise ToolError("Parent pointers no longer match group HEAD; nothing pushed. Review 'vogsync status {}' and recover with 'vogsync pin {}'.".format(group.name, group.name))
    try:
        push_upstream(group)
    except ToolError as exc:
        raise ToolError("Group push failed; parent and Vogsphere were not pushed. Local commits retained.\n{}".format(exc))
    say("Group collaboration upstream pushed.", "success")
    if not pin:
        say("--no-pin: only the group was pushed; the parent pointer remains unrecorded.", "warning")
        return
    if (git(["rev-parse", "HEAD"], group).stdout.strip() != group_head or
            git(["rev-parse", "HEAD"], root).stdout.strip() != parent_head or
            pointers(root, group.name) != (group_head, group_head)):
        raise ToolError("Group push succeeded, but repository state changed during push; parent and Vogsphere were not pushed. Review 'vogsync status {}' before retrying.".format(group.name))
    try:
        push_upstream(root)
    except ToolError as exc:
        raise ToolError("Group push succeeded, but parent push failed; Vogsphere was not updated. Local commits retained. Review and retry the parent push.\n{}".format(exc))
    say("Main repo pushed to {}.".format(upstream(root)), "success")


def _submodule_configured_branch(root: Path, project: str) -> Optional[str]:
    modules = root / ".gitmodules"
    if not modules.is_file():
        return None
    data = git(["config", "--null", "--file", str(modules), "--list"], root).stdout
    sections: Dict[str, Dict[str, str]] = {}
    for item in data.split("\0"):
        if not item:
            continue
        key, _, value = item.partition("\n")
        match = re.fullmatch(r"submodule\.(.+)\.([^.]+)", key)
        if match and match[2] in ("path", "branch"):
            sections.setdefault(match[1], {})[match[2]] = value
    for section in sections.values():
        if section.get("path") == project:
            return section.get("branch")
    return None


def select_group_branch(root: Path, group: Path, branch: Optional[str] = None) -> str:
    """Ensure the group checkout is on a local tracking branch rather than detached HEAD."""
    if branch is not None:
        if not branch or branch.startswith("-"):
            raise ToolError("Invalid target branch: {!r}".format(branch))
        git(["check-ref-format", "refs/heads/" + branch], group)
    current = current_branch(group)
    if current is not None and (branch is None or current == branch):
        return current
    target = branch
    if not target:
        target = _submodule_configured_branch(root, group.name)
    if not target:
        try:
            ref = git(["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"], group).stdout.strip()
            if ref.startswith("origin/"):
                target = ref[7:]
        except ToolError:
            target = None
    if not target:
        for candidate in ("main", "master"):
            try:
                git(["show-ref", "--verify", "--quiet", "refs/remotes/origin/" + candidate], group)
                target = candidate
                break
            except ToolError:
                pass
    local_branches = [b.strip() for b in git(["branch", "--format=%(refname:short)"], group).stdout.splitlines() if b.strip()]
    if not target and local_branches:
        target = local_branches[0]
    if not target:
        for ref in git(["for-each-ref", "--format=%(refname:short)", "refs/remotes/origin/"], group).stdout.splitlines():
            if ref != "origin/HEAD" and ref.startswith("origin/"):
                target = ref[7:]
                break
    if not target:
        raise ToolError("Could not determine a branch for group {}. Run 'git -C {} switch <branch>'.".format(group.name, group.name))
    if target in local_branches:
        git(["switch", target], group)
    else:
        try:
            git(["show-ref", "--verify", "--quiet", "refs/remotes/origin/" + target], group)
        except ToolError:
            raise ToolError("Branch {!r} does not exist in group {} or origin.".format(target, group.name))
        git(["switch", "-c", target, "--track", "origin/" + target], group)
    return target


def command_group_add(args: argparse.Namespace, root: Path) -> None:
    """Register a shared collaboration repo as a top-level group submodule."""
    if args.project == "exclude":
        raise ToolError("'exclude' is reserved for directory exclusions.")
    validate_project(args.project)
    check_url(args.url)
    if args.branch:
        if args.branch.startswith("-"):
            raise ToolError("Invalid target branch: {!r}".format(args.branch))
        git(["check-ref-format", "refs/heads/" + args.branch], root)
    groups = registered_groups(root)
    check_layout(root, groups)
    if args.project in groups:
        raise ToolError("Group {!r} is already registered.".format(args.project))
    if (root / args.project).exists():
        raise ToolError("Path already exists: {}".format(root / args.project))
    if destination_key(root, args.url) in repository_destinations(root):
        raise ToolError("Group collaboration URL must not point to the main repo.")
    preflight_repository(root, push=False, identity=True)
    for kind in ([], ["--cached"]):
        if git(["diff", *kind, "--name-only", "--", ".gitmodules", ":(literal)" + args.project], root).stdout.strip():
            raise ToolError("Commit or restore existing .gitmodules or {} changes before adding a group.".format(args.project))
    cmd = ["submodule", "add"]
    if args.branch:
        cmd.extend(["-b", args.branch])
    cmd.extend(["--", args.url, args.project])
    git(cmd, root)
    group = root / args.project
    selected = select_group_branch(root, group, args.branch)
    git(["commit", "--only", "-m", "chore({}): add group repository".format(args.project), "--", ".gitmodules", ":(literal)" + args.project], root)
    say("Added group {} (branch {}). Configure its Vogsphere remote with 'vogsync remote set {} <Vogsphere URL>'.".format(args.project, selected, args.project), "success")


def command_group_init(args: argparse.Namespace, root: Path) -> None:
    """Initialize a registered group submodule and select its tracking branch."""
    validate_project(args.project)
    if args.branch:
        if args.branch.startswith("-"):
            raise ToolError("Invalid target branch: {!r}".format(args.branch))
        git(["check-ref-format", "refs/heads/" + args.branch], root)
    groups = registered_groups(root)
    if args.project not in groups:
        raise ToolError("Project {!r} is not a registered group in .gitmodules.".format(args.project))
    git(["submodule", "update", "--init", "--", args.project], root)
    group = group_repository(root, args.project)
    assert group is not None
    selected = select_group_branch(root, group, args.branch)
    head = git(["rev-parse", "HEAD"], group).stdout.strip()
    committed_ptr, _ = pointers(root, args.project)
    say("Initialized group {} on branch {}.".format(args.project, selected), "success")
    if head != committed_ptr:
        say("Group HEAD ({}) differs from parent pointer ({}); review and run 'vogsync pin {}' if appropriate.".format(head[:12], committed_ptr[:12], args.project), "warning")


def sync_group(root: Path, project: str, no_pin: bool = False, push: bool = False) -> None:
    """Fast-forward a group from its collaboration upstream and pin the parent."""
    project_directory(root, project)
    group = group_repository(root, project)
    if group is None:
        raise ToolError("sync requires a registered group repository.")
    preflight_repository(group, push=False, identity=False)
    tracking = upstream(group)
    if git(["status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none"], group).stdout.strip():
        raise ToolError("Working tree is dirty in {}. Commit or stash explicitly before syncing.".format(group))
    if not no_pin:
        preflight_repository(root, push=push, identity=True)
        preflight_pointer(root, project, git(["rev-parse", "HEAD"], group).stdout.strip(), allow_target=True)
    before = git(["rev-parse", "HEAD"], group).stdout.strip()
    git(["pull", "--ff-only"], group)
    after = git(["rev-parse", "HEAD"], group).stdout.strip()
    if after == before:
        if not no_pin and pointers(root, project) != (after, after):
            pin_group(root, project, expected=after)
            if push:
                push_upstream(root)
                say("Main repo pushed to {}.".format(upstream(root)), "success")
        else:
            say("Group {} is already up to date with {}.".format(project, tracking), "success")
        return
    say("Updated group {} from {} ({} -> {}).".format(project, tracking, before[:12], after[:12]), "success")
    if not no_pin:
        pin_group(root, project, expected=after)
        if push:
            push_upstream(root)
            say("Main repo pushed to {}.".format(upstream(root)), "success")
    else:
        say("--no-pin: group updated; parent pointer remains unrecorded. Run 'vogsync pin {}'.".format(project), "warning")


def command_group_sync(args: argparse.Namespace, root: Path) -> None:
    """Fast-forward the active or specified group from its collaboration upstream."""
    project = args.project or active_project(root)
    if not project:
        raise ToolError("Specify a group project at the repository root.")
    sync_group(root, project, no_pin=args.no_pin, push=args.push)
