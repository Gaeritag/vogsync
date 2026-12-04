"""Pull projects from their configured remote URLs into their project folders."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from .config import check_url, configured_url, load_config, validate_project
from .git import git, is_ancestor, merge_base, preflight_repository, remote_head, split_project
from .groups import check_layout, group_repository, registered_groups, safe_destination, sync_group
from .output import ToolError, say


def check_pulled_tree(root: Path, tree: str, project: str, branch: str) -> None:
    """Reject remote trees containing nested Git directories or submodules."""
    for entry in git(["ls-tree", "-r", "-z", tree], root).stdout.split("\0"):
        if not entry:
            continue
        metadata, path = entry.split("\t", 1)
        mode = metadata.split()[0]
        if mode == "160000" or any(part.lower() == ".git" for part in path.split("/")):
            raise ToolError(
                "Remote branch {!r} contains a nested Git repository or submodule ({}); "
                "refusing to pull into regular project {!r}.".format(branch, path, project)
            )


def merge_project_trees(root: Path, base: str, local: str, remote: str,
                        project: str, branch: str, allow_force_hint: bool = True) -> str:
    """Perform an in-object 3-way merge without touching the working tree or index."""
    try:
        result = subprocess.run(
            ["git", "merge-tree", "--write-tree", "--merge-base=" + base, local, remote],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError:
        raise ToolError("Git was not found. Install Git and make sure it is in PATH.")
    except OSError as exc:
        raise ToolError("Could not run Git: {}".format(exc))
    lines = result.stdout.splitlines()
    if result.returncode == 0 and lines:
        return lines[0].strip()
    if result.returncode == 1:
        details = "\n".join(lines[1:]).strip() or (result.stderr or "").strip() or "Conflicting changes."
        if allow_force_hint:
            guidance = (
                "Merge conflicts while pulling {!r} from remote branch {!r}; no local files were changed.\n{}\n"
                "Resolve the conflict manually or re-run with '--force' to replace {!r} with the remote branch's files in a new commit."
            ).format(project, branch, details, project)
        else:
            guidance = (
                "Merge conflicts while pulling group {!r} from remote branch {!r}; no local files were changed.\n{}\n"
                "Reconcile inside {} manually."
            ).format(project, branch, details, root)
        raise ToolError(guidance)
    detail = (result.stderr or result.stdout or "").strip() or "Git exited with status {}.".format(result.returncode)
    raise ToolError("git merge-tree failed:\n{}".format(detail))


def commit_pulled_project(root: Path, project: str, branch: str, target_tree: str,
                          fetched: str, link_subtree: bool, head_has_project: bool) -> str:
    """Commit the pulled project tree in an isolated index and update only project files."""
    old_head = git(["rev-parse", "HEAD"], root).stdout.strip()
    ref = git(["symbolic-ref", "HEAD"], root).stdout.strip()
    git_dir = Path(git(["rev-parse", "--absolute-git-dir"], root).stdout.strip())
    target_has_files = bool(git(["ls-tree", target_tree], root).stdout.strip())
    with tempfile.TemporaryDirectory(prefix="vogsync-pull-", dir=str(git_dir)) as directory:
        temporary = Path(directory)
        isolated = temporary / "index"
        env = dict(os.environ, GIT_INDEX_FILE=str(isolated))
        git(["read-tree", old_head], root, env=env)
        if head_has_project:
            git(["rm", "--cached", "-r", "--quiet", "--", ":(literal)" + project], root, env=env)
        if target_has_files:
            git(["read-tree", "--prefix=" + project + "/", target_tree], root, env=env)
        new_root_tree = git(["write-tree"], root, env=env).stdout.strip()
        signing = git(["config", "--type=bool", "--default=false", "--get", "commit.gpgSign"], root).stdout.strip() == "true"
        if link_subtree:
            parents = ["-p", old_head, "-p", fetched]
            text = "[{}] Pull from {}\n\ngit-subtree-dir: {}\ngit-subtree-mainline: {}\ngit-subtree-split: {}\n".format(
                project, branch, project, old_head, fetched
            )
        else:
            parents = ["-p", old_head]
            text = "[{}] Pull and merge from {}\n".format(project, branch)
        message = temporary / "message"
        message.write_text(text, encoding="utf-8")
        commit = git(
            ["commit-tree", *(["-S"] if signing else []), new_root_tree, *parents, "-F", str(message)],
            root,
            env=env,
        ).stdout.strip()
    git(["update-ref", "-m", "vogsync: pull " + project, ref, commit, old_head], root)
    if head_has_project or target_has_files:
        git(["restore", "--source", commit, "--staged", "--worktree", "--", ":(literal)" + project], root)
    return commit


def command_group_pull(args: argparse.Namespace, root: Path) -> None:
    """Pull a configured remote branch into a registered group repository."""
    if args.force:
        raise ToolError(
            "--force is unsupported for group repositories. "
            "Reconcile divergent or unrelated histories inside {} explicitly.".format(args.project)
        )
    group = group_repository(root, args.project)
    assert group is not None
    url = configured_url(load_config(root), args.project)
    check_url(url)
    safe_destination(root, url, group)
    preflight_repository(group, push=False, identity=not args.dry_run)
    if git(["status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none"], group).stdout.strip():
        raise ToolError("Working tree is dirty in {}. Commit or stash explicitly before pulling.".format(group))
    if args.dry_run:
        remote = remote_head(group, url, args.branch)
        if remote is None:
            raise ToolError("Remote branch {!r} does not exist at {}.".format(args.branch, url))
        local_head = git(["rev-parse", "HEAD"], group).stdout.strip()
        if local_head == remote:
            say("Dry run successful: {} is already up to date with remote branch {} ({}).".format(args.project, args.branch, remote[:12]), "success")
        else:
            say("Dry run successful: remote branch {} is at {}; nothing pulled or changed.".format(args.branch, remote[:12]), "success")
        return
    say("Fetching {} from remote branch {}...".format(args.project, args.branch))
    git(["fetch", "--", url, "refs/heads/" + args.branch], group)
    fetched = git(["rev-parse", "--verify", "FETCH_HEAD^{commit}"], group).stdout.strip()
    local_head = git(["rev-parse", "HEAD"], group).stdout.strip()
    if local_head == fetched:
        say("{} is already up to date with remote branch {}.".format(args.project, args.branch), "success")
        return
    if is_ancestor(group, fetched, local_head):
        say("{} is already up to date with remote branch {} (local is ahead).".format(args.project, args.branch), "success")
        return
    if is_ancestor(group, local_head, fetched):
        git(["merge", "--ff-only", fetched], group)
    else:
        base = merge_base(group, local_head, fetched)
        if base is None:
            raise ToolError(
                "Group {!r} and remote branch {!r} have unrelated histories. "
                "Inspect and reconcile inside {} explicitly.".format(args.project, args.branch, group)
            )
        merge_project_trees(group, base, local_head, fetched, args.project, args.branch, allow_force_hint=False)
        git(["merge", "--no-edit", fetched], group)
    say(
        "Pulled remote branch {} into group {} ({}). Review changes, push {} to its collaboration upstream, "
        "and run 'vogsync pin {}' to record the new revision in the parent.".format(
            args.branch, args.project, fetched[:12], args.project, args.project
        ),
        "success",
    )


def command_pull(args: argparse.Namespace, root: Path) -> None:
    """Pull a project from its configured remote URL into its project folder."""
    validate_project(args.project)
    groups = registered_groups(root)
    if getattr(args, "upstream", False):
        if args.project not in groups:
            raise ToolError("--upstream is only supported for registered group repositories.")
        if args.force or args.dry_run:
            raise ToolError("--upstream cannot be combined with --force or --dry-run; use 'vogsync group sync {}'.".format(args.project))
        sync_group(root, args.project, no_pin=False, push=False)
        return
    if not args.branch or args.branch.startswith("-"):
        raise ToolError("Invalid target branch: {!r}".format(args.branch))
    git(["check-ref-format", "refs/heads/" + args.branch], root)
    if args.project in groups:
        command_group_pull(args, root)
        return
    check_layout(root, groups)
    path = root / args.project
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise ToolError("Project must be a non-symlink directory: {}".format(path))
    url = configured_url(load_config(root), args.project)
    check_url(url)
    safe_destination(root, url)
    preflight_repository(root, push=False, identity=not args.dry_run)
    if git(["status", "--porcelain", "--untracked-files=all", "--", ":(literal)" + args.project], root).stdout.strip():
        raise ToolError(
            "Working tree is dirty in {}. Commit, stash, or remove uncommitted changes in {} before pulling.".format(
                args.project, args.project
            )
        )
    head_entry = git(["ls-tree", "HEAD", "--", ":(literal)" + args.project], root).stdout.strip()
    if head_entry and not head_entry.startswith("040000 tree "):
        raise ToolError("Project path {!r} exists in HEAD as a non-directory.".format(args.project))
    head_has_project = bool(head_entry)
    if args.dry_run:
        remote = remote_head(root, url, args.branch)
        if remote is None:
            raise ToolError("Remote branch {!r} does not exist at {}.".format(args.branch, url))
        if head_has_project and split_project(root, args.project) == remote:
            say("Dry run successful: {} is already up to date with remote branch {} ({}).".format(args.project, args.branch, remote[:12]), "success")
        else:
            say("Dry run successful: remote branch {} is at {}; nothing pulled or changed.".format(args.branch, remote[:12]), "success")
        return
    say("Fetching {} from remote branch {}...".format(args.project, args.branch))
    git(["fetch", "--", url, "refs/heads/" + args.branch], root)
    fetched = git(["rev-parse", "--verify", "FETCH_HEAD^{commit}"], root).stdout.strip()
    remote_tree = git(["rev-parse", fetched + "^{tree}"], root).stdout.strip()
    if not head_has_project:
        target_tree = remote_tree
        link_subtree = True
    else:
        local_split = split_project(root, args.project)
        if local_split == fetched:
            say("{} is already up to date with remote branch {}.".format(args.project, args.branch), "success")
            return
        if not args.force and is_ancestor(root, fetched, local_split):
            say("{} is already up to date with remote branch {} (local is ahead).".format(args.project, args.branch), "success")
            return
        if args.force or is_ancestor(root, local_split, fetched):
            target_tree = remote_tree
            link_subtree = True
        else:
            base = merge_base(root, local_split, fetched)
            if base is not None:
                target_tree = merge_project_trees(root, base, local_split, fetched, args.project, args.branch, allow_force_hint=True)
                link_subtree = (target_tree == remote_tree)
            else:
                local_tree = git(["rev-parse", "HEAD:" + args.project], root).stdout.strip()
                if local_tree == remote_tree:
                    target_tree = remote_tree
                    link_subtree = True
                else:
                    raise ToolError(
                        "Local history in {!r} and remote branch {!r} have unrelated histories. "
                        "Commit/back up local work first, or re-run with '--force' to replace {!r} "
                        "with the remote branch's files in a new commit.".format(args.project, args.branch, args.project)
                    )
    check_pulled_tree(root, target_tree, args.project, args.branch)
    commit = commit_pulled_project(root, args.project, args.branch, target_tree, fetched, link_subtree, head_has_project)
    say("Pulled {} from remote branch {} ({}).".format(args.project, args.branch, commit[:12]), "success")
