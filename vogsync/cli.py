"""CLI argument parsing and subcommand dispatch."""

import argparse
import sys
from typing import List, Optional

from .commands import (
    command_commit,
    command_pin,
    command_project_git,
    command_remote,
    command_status,
)
from .deploy import command_deploy
from .doctor import command_doctor
from .git import git
from .groups import (
    command_group_add,
    command_group_init,
    command_group_sync,
    repository_root,
)
from .output import PROG, ToolError, VERSION, say
from .pull import command_pull
from .tui import command_tui


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI with its fixed command name."""
    parser = argparse.ArgumentParser(prog=PROG, description="Manage project-specific Vogsphere deployments from a main repo.")
    parser.add_argument("-v", "--version", action="version", version="%(prog)s " + VERSION)
    commands = parser.add_subparsers(dest="command", required=False)
    remote = commands.add_parser("remote", help="Manage project remote URLs.")
    remotes = remote.add_subparsers(dest="remote_command", required=True)
    remote_set = remotes.add_parser("set", help="Set a project's remote URL.")
    remote_set.add_argument("project")
    remote_set.add_argument("url")
    remote_get = remotes.add_parser("get", help="Print a project's remote URL.")
    remote_get.add_argument("project")
    remotes.add_parser("list", help="List configured remotes.")
    commit = commands.add_parser("commit", help="Commit a regular project or group, automatically pinning groups.",
                                 description="Regular projects commit the parent index (with -a: tracked changes in the project only). Groups commit their own index (with -a: tracked changes only), then create a separate pointer-only parent commit. Unrelated parent changes are preserved; successful commits are never rolled back.")
    commit.add_argument("project", nargs="?", help="Project name; defaults to cwd.")
    commit.add_argument("-m", "--message", required=True, help="Commit message.")
    commit.add_argument("-a", "--all", action="store_true", help="Include tracked modifications and deletions, limited to the active project when applicable.")
    commit.add_argument("-p", "--push", action="store_true", help="Push normally to configured upstreams: group first, then parent (group only with --no-pin).")
    commit.add_argument("--no-pin", action="store_true", help="Group only: commit without recording the parent pointer; --push pushes only the group.")
    pin = commands.add_parser("pin", help="Commit only a registered group's current pointer in the parent (no push).")
    pin.add_argument("project", help="Registered top-level group name; already recorded is a safe no-op.")
    group = commands.add_parser("group", help="Add, initialize, or sync shared group repositories.")
    group_commands = group.add_subparsers(dest="group_command", required=True)
    group_add = group_commands.add_parser("add", help="Register a shared collaboration repository as a top-level group submodule.")
    group_add.add_argument("url", help="Shared collaboration repository URL (e.g. GitHub).")
    group_add.add_argument("project", help="Top-level directory name for the group project.")
    group_add.add_argument("--branch", default=None, help="Branch to track in the group submodule.")
    group_init = group_commands.add_parser("init", help="Initialize an existing group submodule and select its tracking branch.")
    group_init.add_argument("project", help="Registered top-level group name.")
    group_init.add_argument("--branch", default=None, help="Branch to select after initializing.")
    group_sync = group_commands.add_parser("sync", help="Fast-forward a group from its collaboration upstream and pin the parent pointer.")
    group_sync.add_argument("project", nargs="?", help="Registered top-level group name; defaults to cwd.")
    group_sync.add_argument("--no-pin", action="store_true", help="Do not create the parent pointer commit.")
    group_sync.add_argument("-p", "--push", action="store_true", help="Push the updated parent pointer to its upstream after pinning.")
    deploy = commands.add_parser("deploy", help="Push the main repo to its upstream, then deploy a project.",
                                 description="Push group (if applicable), then main repo upstreams without force; force-push project history only to Vogsphere. Groups require clean branches/upstreams and a matching committed parent pointer; --pull is unsupported for groups.")
    deploy.add_argument("project")
    deploy.add_argument("--pull", action="store_true", help="Regular projects only: fast-forward parent first, even in dry runs. Rejected for groups.")
    deploy.add_argument("--dry-run", action="store_true", help="Select committed history and check remote read connectivity without pushing. Groups never update branches/pointers.")
    deploy.add_argument("--branch", default="master", help="Target remote branch (default: master).")
    deploy.add_argument("--force", action="store_true", help="Group only: allow force-pushing even if Vogsphere has commits not in the local group branch.")
    pull = commands.add_parser(
        "pull",
        help="Pull a project from its configured remote URL into its project folder.",
        description="Fetch the configured project remote branch and update the project directory in a new commit, preserving unrelated changes in the main repo. Group repositories pull into the group checkout and leave parent pinning explicit.",
    )
    pull.add_argument("project")
    pull.add_argument("--branch", default="master", help="Remote branch to pull from (default: master).")
    pull.add_argument("--dry-run", action="store_true", help="Check remote branch reachability without pulling or changing local files.")
    pull.add_argument("--force", action="store_true", help="Regular projects only: replace the project directory with the remote branch in a new commit on unrelated histories or conflicts.")
    pull.add_argument("--upstream", action="store_true", help="Group only: fast-forward from the group's collaboration upstream and pin the parent pointer.")
    status = commands.add_parser("status", help="Show repository status and configured remotes.")
    status.add_argument("project", nargs="?", help="Show only this project's changes and remote (default: whole repo).")
    status.add_argument("-r", "--remote", action="store_true", help="Check synchronization with Vogsphere remotes (requires network).")
    for name, help_text in (("add", "Stage all changes in a project."),
                            ("diff", "Show unstaged changes in a project."),
                            ("log", "Show commits affecting a project."),
                            ("restore", "Restore unstaged changes in a project.")):
        project_command = commands.add_parser(name, help=help_text)
        project_command.add_argument("project", nargs="?", help="Project name; defaults to cwd (required at repo root).")
        if name == "diff":
            project_command.add_argument("--cached", action="store_true", help="Show staged changes instead.")
        if name == "restore":
            project_command.add_argument("--staged", action="store_true", help="Unstage project changes instead.")
    doctor = commands.add_parser("doctor", help="Diagnose Git health, project layout, and deployment configuration (read-only).")
    doctor.add_argument("-r", "--remote", action="store_true", help="Also check read access to main repo and project remotes (requires network).")
    doctor.add_argument("--branch", default="master", help="Project remote branch to check (default: master).")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    """Dispatch a command and convert expected failures to exit codes."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command is None:
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                print(parser.format_usage(), end="", file=sys.stderr)
                return 2
            return command_tui()
        root = repository_root()
        if args.command == "remote":
            command_remote(args, root)
        elif args.command == "commit":
            command_commit(args, root)
        elif args.command == "pin":
            command_pin(args, root)
        elif args.command == "group":
            if args.group_command == "add":
                command_group_add(args, root)
            elif args.group_command == "init":
                command_group_init(args, root)
            elif args.group_command == "sync":
                command_group_sync(args, root)
        elif args.command == "deploy":
            command_deploy(args, root)
        elif args.command == "pull":
            command_pull(args, root)
        elif args.command == "status":
            command_status(root, args.remote, args.project)
        elif args.command in ("add", "diff", "log", "restore"):
            command_project_git(args, root)
        elif args.command == "doctor":
            if not args.branch or args.branch.startswith("-"):
                raise ToolError("Invalid target branch: {!r}".format(args.branch))
            git(["check-ref-format", "refs/heads/" + args.branch], root)
            return 0 if command_doctor(root, args.remote, args.branch) else 1
        return 0
    except ToolError as exc:
        say("{}: error: {}".format(PROG, exc), "error", error=True)
        return 1
    except KeyboardInterrupt:
        say("{}: interrupted".format(PROG), "warning", error=True)
        return 1
    except OSError as exc:
        say("{}: error: {}".format(PROG, exc), "error", error=True)
        return 1
