"""Project and group deployment commands."""

import argparse
from pathlib import Path
from typing import Optional

from .config import check_url, configured_url, load_config
from .git import (
    commit_exists,
    git,
    is_ancestor,
    preflight_repository,
    push_upstream,
    remote_head,
    require_head,
    split_project,
    upstream,
)
from .groups import (
    group_repository,
    pointers,
    project_directory,
    push_group_and_parent,
    safe_destination,
)
from .output import ToolError, say


def _check_group_vogsphere_overwrite(group: Path, url: str, branch: str, target: str,
                                     project: str, force: bool) -> Optional[str]:
    """Prevent silently overwriting newer teammate commits already on Vogsphere."""
    remote = remote_head(group, url, branch)
    if remote and remote != target and not force:
        if not (commit_exists(group, remote) and is_ancestor(group, remote, target)):
            raise ToolError(
                "Vogsphere branch {!r} is at {}, which is not in local group {!r} HEAD ({}). "
                "A teammate may have deployed newer commits. Run 'vogsync pull {} --branch {}' or "
                "'vogsync group sync {}' first, or re-run with '--force' to overwrite Vogsphere.".format(
                    branch, remote[:12], project, target[:12], project, branch, project
                )
            )
    return remote


def command_group_deploy(args: argparse.Namespace, root: Path) -> None:
    """Push group and parent normally, then force-push group HEAD to Vogsphere."""
    if args.pull:
        raise ToolError("--pull is unsupported for groups. Update both repositories explicitly, select a group branch, and pin its reviewed HEAD before deploying.")
    group = group_repository(root, args.project)
    assert group is not None
    preflight_repository(root, True, identity=False)
    preflight_repository(group, True, identity=False)
    target = git(["rev-parse", "HEAD"], group).stdout.strip()
    if pointers(root, args.project) != (target, target):
        raise ToolError("Parent committed/index pointers must match group HEAD. Review changes, then run 'vogsync pin {}'.".format(args.project))
    for kind in ([], ["--cached"]):
        if git(["diff", *kind, "--name-only", "--", ".gitmodules"], root).stdout.strip():
            raise ToolError("Commit or restore .gitmodules registration changes explicitly before deploying.")
    if git(["status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none"], group).stdout.strip():
        raise ToolError("Working tree is dirty in {}. Commit or stash explicitly before deploying.".format(group))
    if git(["status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none", "--", ":(literal)" + args.project], root).stdout.strip():
        raise ToolError("Working tree is dirty in {}. Commit or stash changes in {} before deploying.".format(args.project, args.project))
    url = configured_url(load_config(root), args.project)
    check_url(url)
    git(["check-ref-format", "refs/heads/" + args.branch], root)
    safe_destination(root, url, group)
    force = getattr(args, "force", False)
    expected_remote = _check_group_vogsphere_overwrite(group, url, args.branch, target, args.project, force)
    if args.dry_run:
        say("Dry run successful: group history {} selected; nothing pushed or changed.".format(target), "success")
        return
    push_group_and_parent(root, group, True)
    # A push hook can modify either checkout; never deploy a newly selected HEAD.
    if (git(["rev-parse", "HEAD"], group).stdout.strip() != target or
            pointers(root, args.project) != (target, target) or
            git(["status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none"], group).stdout.strip() or
            git(["status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none", "--", ":(literal)" + args.project, ".gitmodules"], root).stdout.strip()):
        raise ToolError("Group and parent pushes succeeded, but local state changed during push; Vogsphere was not updated. Review before retrying.")
    try:
        safe_destination(root, url, group)
        if not force and remote_head(group, url, args.branch) != expected_remote:
            raise ToolError("Vogsphere branch {!r} changed during push; Vogsphere was not updated. Re-run after inspecting remote changes (or use '--force').".format(args.branch))
        git(["push", "--force", "--", url, "{}:refs/heads/{}".format(target, args.branch)], group)
    except ToolError as exc:
        raise ToolError("Group and main repo pushes succeeded, but Vogsphere deployment failed. Fix the destination/access problem and retry deploy.\n{}".format(exc))
    say("Deployed {} directly to Vogsphere branch {}.".format(args.project, args.branch), "success")


def command_deploy(args: argparse.Namespace, root: Path) -> None:
    """Back up the main repo to its upstream, then deploy a project split."""
    project_directory(root, args.project)
    if group_repository(root, args.project):
        command_group_deploy(args, root)
        return
    url = configured_url(load_config(root), args.project)
    check_url(url)
    safe_destination(root, url)
    if not args.branch or args.branch.startswith("-"):
        raise ToolError("Invalid target branch: {!r}".format(args.branch))
    git(["check-ref-format", "refs/heads/" + args.branch], root)
    require_head(root)
    for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "BISECT_LOG"):
        path = Path(git(["rev-parse", "--git-path", marker], root).stdout.strip())
        if (root / path).exists():
            raise ToolError("Git operation in progress ({}) in {}; finish it before deploying.".format(marker, root))
    if git(["status", "--porcelain", "--untracked-files=all", "--", ":(literal)" + args.project], root).stdout.strip():
        raise ToolError("Working tree is dirty in {}. Commit or stash changes in {} before deploying.".format(args.project, args.project))
    tracking = upstream(root)
    if args.pull:
        git(["pull", "--ff-only"], root)
        say("Updated from the configured upstream.", "success")
        project_directory(root, args.project)
    say("Splitting committed history for {}...".format(args.project))
    commit = split_project(root, args.project)
    if args.dry_run:
        remote_head(root, url, args.branch)
        say("Dry run successful: split {} and reached the remote; nothing pushed.".format(commit), "success")
    else:
        say("Pushing main repo to {}...".format(tracking))
        try:
            push_upstream(root)
        except ToolError as exc:
            raise ToolError("Main repo push failed; Vogsphere was not updated.\n{}".format(exc))
        say("Main repo pushed to {}.".format(tracking), "success")
        try:
            safe_destination(root, url)
            git(["push", "--force", "--", url, "{}:refs/heads/{}".format(commit, args.branch)], root)
        except ToolError as exc:
            raise ToolError("Main repo push succeeded, but Vogsphere deployment failed. "
                            "Fix the destination/access problem and retry deploy.\n{}".format(exc))
        say("Deployed {} to remote branch {}.".format(args.project, args.branch), "success")
