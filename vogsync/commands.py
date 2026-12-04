"""Remote management, project-scoped Git commands, commit, pin, and status."""

import argparse
from pathlib import Path
from typing import List, Optional

from .config import check_url, configured_url, load_config, save_config, validate_project
from .git import (
    current_branch,
    git,
    preflight_repository,
    push_upstream,
    remote_head,
    require_head,
    split_project,
    upstream,
)
from .groups import (
    active_project,
    check_layout,
    group_repository,
    group_status,
    pin_group,
    pointers,
    preflight_pointer,
    project_directory,
    push_group_and_parent,
    registered_groups,
    unpublished_warning,
)
from .output import CONFIG_FILE_NAME, PROG, ToolError, say


def command_remote(args: argparse.Namespace, root: Path) -> None:
    """Manage project remote mappings."""
    config = load_config(root)
    if args.remote_command == "set":
        if args.project == "exclude":
            raise ToolError("'exclude' is reserved for directory exclusions in {}.".format(CONFIG_FILE_NAME))
        project_directory(root, args.project)
        check_url(args.url)
        config[args.project] = args.url
        save_config(root, config)
        say("Remote configured for {}.".format(args.project), "success")
    elif args.remote_command == "get":
        validate_project(args.project)
        print(configured_url(config, args.project))
    elif not config:
        say("No project remotes configured.")
    else:
        width = max(len("PROJECT"), *(len(name) for name in config))
        print("{:<{}}  {}".format("PROJECT", width, "URL"))
        for project, url in sorted(config.items()):
            print("{:<{}}  {}".format(project, width, url))


def command_group_commit(args: argparse.Namespace, root: Path, project: str) -> None:
    """Commit inside a group submodule and optionally pin/push to both upstreams."""
    project_directory(root, project)
    group = group_repository(root, project)
    assert group is not None
    if not args.message.strip():
        raise ToolError("Commit message must not be empty.")
    preflight_repository(group, args.push)
    if not args.no_pin:
        preflight_repository(root, args.push)
        preflight_pointer(root, project, git(["rev-parse", "HEAD"], group).stdout.strip())
    before = git(["rev-parse", "HEAD"], group).stdout.strip()
    branch = current_branch(group)
    try:
        result = git(["commit", *(["--all"] if args.all else []), "-m", args.message], group)
        print(result.stdout.strip())
        target = git(["rev-parse", "HEAD"], group).stdout.strip()
        if current_branch(group) != branch or git(["rev-parse", "HEAD^"], group).stdout.strip() != before:
            raise ToolError("Group hooks changed branch/history; review before pinning or pushing.")
        if not args.no_pin:
            pin_group(root, project, expected=target)
    except (ToolError, OSError) as exc:
        now = git(["rev-parse", "HEAD"], group).stdout.strip()
        if now != before:
            try:
                committed, staged = pointers(root, project)
            except ToolError:
                committed, staged = "unavailable (inspect parent HEAD)", "unavailable (inspect parent index)"
            raise ToolError(
                "Group HEAD is now {} (was {}); successful commits are retained and may be unpublished. "
                "Parent committed pointer: {}; parent index pointer: {}. Inspect 'vogsync status {}', "
                "then recover with 'vogsync pin {}'. Push the group before publishing the parent.\n{}".format(
                    now, before, committed, staged, project, project, exc
                )
            )
        raise
    if args.push:
        push_group_and_parent(root, group, not args.no_pin)
    else:
        if args.no_pin:
            say("--no-pin: group committed; parent pointer remains unrecorded. Run 'vogsync pin {}'.".format(project), "warning")
        unpublished_warning(project)


def command_commit(args: argparse.Namespace, root: Path) -> None:
    """Commit the index, optionally including tracked changes and pushing."""
    check_layout(root, registered_groups(root))
    project = args.project or active_project(root)
    if project and group_repository(root, project):
        command_group_commit(args, root, project)
        return
    if args.no_pin:
        raise ToolError("--no-pin is only supported for group repositories.")
    if project:
        project_directory(root, project)
        message = "[{}] {}".format(project, args.message)
    else:
        say("At main repo root: creating an unprefixed commit.", "warning")
        message = args.message
    if not args.message.strip():
        raise ToolError("Commit message must not be empty.")
    if args.push:
        upstream(root)
    command = ["commit"]
    if args.all:
        command.append("--only" if project else "--all")
    command.extend(["-m", message])
    if args.all and project:
        command.extend(["--", ":(literal)" + project])
    result = git(command, root)
    if result.stdout.strip():
        print(result.stdout.strip())
    say("Commit created.", "success")
    if args.push:
        push_upstream(root)
        say("Pushed to the configured upstream.", "success")


def command_pin(args: argparse.Namespace, root: Path) -> None:
    """Pin a registered group's current HEAD into the parent repository."""
    project = args.project
    project_directory(root, project)
    try:
        pin_group(root, project)
    except (ToolError, OSError) as exc:
        raise ToolError("Pin failed; successful commits are retained. Inspect 'vogsync status {}', resolve the reported problem, then retry 'vogsync pin {}'.\n{}".format(project, project, exc))
    unpublished_warning(project)


def command_status(root: Path, check_remote: bool, project: Optional[str] = None) -> None:
    """Show repository state and compare project splits with remote master."""
    project = project or (active_project(root) if active_project(root) in registered_groups(root) else None)
    if project:
        project_directory(root, project)
    print("Main repo:  {}".format(root))
    print("Project:    {}".format(project or active_project(root) or "(main repo root)"))
    print("Branch:     {}".format(current_branch(root) or "(detached HEAD)"))
    print("\nWorking tree:")
    status_args = ["status", "--short", "--branch"]
    if project:
        status_args.extend(["--", ":(literal)" + project])
    print(git(status_args, root).stdout.rstrip() or "(clean)")
    groups = registered_groups(root)
    for name in sorted(groups):
        if not project or project == name:
            try:
                print(group_status(root, name))
            except ToolError as exc:
                print("Group {}: {}".format(name, exc))
    config = load_config(root)
    if project:
        config = {project: config[project]} if project in config else {}
    print("\nVogsphere synchronization (remote branch: master):")
    if not config:
        print("  No project remote configured for {}.".format(project) if project else "  No project remotes configured.")
        return
    if not check_remote:
        for proj, url in sorted(config.items()):
            print("  {}: {} (not checked)".format(proj, url))
        print("  Use '{} status {}--remote' to check synchronization.".format(PROG, project + " " if project else ""))
        return
    failures: List[str] = []
    for proj, url in sorted(config.items()):
        try:
            project_directory(root, proj)
            require_head(root)
            group = group_repository(root, proj)
            local = git(["rev-parse", "HEAD"], group).stdout.strip() if group else split_project(root, proj)
            remote = remote_head(root, url, "master")
            if remote is None:
                state = "remote master does not exist"
            elif local == remote:
                state = "in sync"
            else:
                state = "different (local {}, remote {})".format(local[:12], remote[:12])
            print("  {}: {}".format(proj, state))
        except ToolError as exc:
            failures.append(proj)
            print("  {}: unavailable ({})".format(proj, exc))
    if failures:
        raise ToolError("Could not check: {}.".format(", ".join(failures)))


def command_project_git(args: argparse.Namespace, root: Path) -> None:
    """Run a supported Git operation restricted to one top-level project."""
    project = args.project or active_project(root)
    if not project:
        raise ToolError("Specify a project at the repository root.")
    project_directory(root, project)
    group = group_repository(root, project)
    command = args.command
    options = []
    if command == "add":
        options = ["-A"]
    elif command == "log":
        options = ["--oneline"]
    elif command == "diff" and args.cached:
        options = ["--cached"]
    elif command == "restore" and args.staged:
        options = ["--staged"]
    pathspec = [] if group and command == "log" else ["--", "." if group else ":(literal)" + project]
    result = git([command, *options, *pathspec], group or root)
    if result.stdout:
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
