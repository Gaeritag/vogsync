"""Low-level Git wrappers, branch/upstream checks, and history helpers."""

import os
from pathlib import Path
import subprocess
from typing import Dict, Optional, Sequence, Tuple

from .output import ToolError


def _run_git(args: Sequence[str], root: Optional[Path] = None,
             env: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
    """Invoke Git without check=True, translating OS/missing-binary errors."""
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(root) if root else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
    except FileNotFoundError:
        raise ToolError("Git was not found. Install Git and make sure it is in PATH.")
    except OSError as exc:
        raise ToolError("Could not run Git: {}".format(exc))


def git(args: Sequence[str], root: Optional[Path] = None, env: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
    """Run Git without a shell and provide a useful error on failure."""
    result = _run_git(args, root, env=env)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip() or "Git exited with status {}.".format(result.returncode)
        raise ToolError("git {} failed:\n{}".format(" ".join(args), detail))
    return result


def index_entries(root: Path) -> Dict[str, Tuple[str, str, str]]:
    """Read stage-zero entries without refreshing or writing the index."""
    entries = {}
    for entry in git(["ls-files", "--stage", "-z"], root).stdout.split("\0"):
        if entry:
            metadata, path = entry.split("\t", 1)
            mode, sha, stage = metadata.split()
            if stage != "0":
                raise ToolError("Unresolved merge conflict at {}.".format(path))
            entries[path] = (mode, sha, stage)
    return entries


def current_branch(root: Path) -> Optional[str]:
    """Return the current branch, or None for a detached HEAD."""
    try:
        result = subprocess.run(
            ["git", "symbolic-ref", "--quiet", "--short", "HEAD"],
            cwd=str(root),
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return result.stdout.strip()
    except subprocess.CalledProcessError as exc:
        if exc.returncode == 1:
            return None
        raise ToolError((exc.stderr or "Could not determine current branch.").strip())
    except OSError as exc:
        raise ToolError("Could not determine current branch: {}".format(exc))


def upstream(root: Path) -> str:
    """Ensure the current branch has an upstream and return its name."""
    if current_branch(root) is None:
        raise ToolError("HEAD is detached. Check out a branch with an upstream first.")
    try:
        return git(["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"], root).stdout.strip()
    except ToolError:
        raise ToolError("The current branch has no upstream. Configure one with 'git push -u <remote> <branch>' first.")


def push_upstream(root: Path) -> None:
    """Push HEAD explicitly to the configured upstream, regardless of push.default."""
    branch = current_branch(root)
    upstream(root)
    assert branch is not None
    remote = git(["config", "--get", "branch.{}.remote".format(branch)], root).stdout.strip()
    merge = git(["config", "--get", "branch.{}.merge".format(branch)], root).stdout.strip()
    if not remote or remote.startswith("-") or not merge.startswith("refs/heads/"):
        raise ToolError("Invalid upstream configuration for branch {!r}.".format(branch))
    git(["push", "--", remote, "HEAD:" + merge], root)


def require_head(root: Path) -> None:
    """Ensure the repository has at least one commit."""
    try:
        git(["rev-parse", "--verify", "HEAD"], root)
    except ToolError:
        raise ToolError("The repository has no commit yet. Create an initial commit first.")


def split_project(root: Path, project: str) -> str:
    """Compute a subtree split and return its commit object ID."""
    output = git(["subtree", "split", "--prefix=" + project], root).stdout.strip().splitlines()
    if not output:
        raise ToolError("No committed history found for {!r}; commit its files first.".format(project))
    sha = output[-1].strip()
    # Git repositories can use either SHA-1 or SHA-256 object IDs.
    if len(sha) not in (40, 64) or any(c not in "0123456789abcdef" for c in sha):
        raise ToolError("Failed to parse split commit ID: {}".format(sha))
    return sha


def remote_head(root: Path, url: str, branch: str) -> Optional[str]:
    """Query a remote branch, returning None if it does not exist."""
    if not url or url.startswith("-") or "\x00" in url:
        raise ToolError("Remote URL must be nonempty and must not begin with '-'.")
    env = dict(os.environ, GIT_SSH_COMMAND="ssh -o ConnectTimeout=2 -o BatchMode=yes")
    try:
        result = subprocess.run(
            ["git", "ls-remote", "--heads", "--", url, "refs/heads/" + branch],
            cwd=str(root),
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=10,
        )
    except subprocess.TimeoutExpired:
        raise ToolError("Remote check timed out (is the Vogsphere network reachable?).")
    except (subprocess.CalledProcessError, OSError) as exc:
        detail = (exc.stderr or "").strip() if isinstance(exc, subprocess.CalledProcessError) else str(exc)
        raise ToolError("Remote check failed (is the Vogsphere network reachable?): {}".format(detail))
    lines = result.stdout.strip().splitlines()
    return lines[0].split()[0] if lines else None


def is_ancestor(root: Path, ancestor: str, descendant: str) -> bool:
    """Return whether ancestor is reachable from descendant."""
    result = _run_git(["merge-base", "--is-ancestor", ancestor, descendant], root)
    if result.returncode == 0:
        return True
    if result.returncode == 1:
        return False
    detail = (result.stderr or result.stdout or "").strip() or "Git exited with status {}.".format(result.returncode)
    raise ToolError("git merge-base --is-ancestor failed:\n{}".format(detail))


def merge_base(root: Path, first: str, second: str) -> Optional[str]:
    """Return a common ancestor commit ID, or None if histories are unrelated."""
    result = _run_git(["merge-base", first, second], root)
    if result.returncode == 0:
        lines = result.stdout.strip().splitlines()
        return lines[0].strip() if lines else None
    if result.returncode == 1:
        return None
    detail = (result.stderr or result.stdout or "").strip() or "Git exited with status {}.".format(result.returncode)
    raise ToolError("git merge-base failed:\n{}".format(detail))


def commit_exists(root: Path, rev: str) -> bool:
    """Return whether rev exists as a commit object in the repository."""
    return _run_git(["cat-file", "-e", rev + "^{commit}"], root).returncode == 0


def preflight_repository(root: Path, push: bool = False, own_index_lock: bool = False, identity: bool = True) -> None:
    """Check local write prerequisites without changing refs, branches or files."""
    require_head(root)
    if current_branch(root) is None:
        raise ToolError("HEAD is detached in {}. Select a branch with 'git -C {} switch <branch>' first.".format(root, root))
    reference = git(["symbolic-ref", "HEAD"], root).stdout.strip()
    if not reference.startswith("refs/heads/"):
        raise ToolError("HEAD must reference a local branch in {}.".format(root))
    if identity:
        git(["var", "GIT_AUTHOR_IDENT"], root)
        git(["var", "GIT_COMMITTER_IDENT"], root)
    index_entries(root)
    for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "BISECT_LOG", "index.lock", reference + ".lock"):
        if marker == "index.lock" and own_index_lock:
            continue
        path = Path(git(["rev-parse", "--git-path", marker], root).stdout.strip())
        if (root / path).exists():
            raise ToolError("Git operation in progress ({}) in {}; finish it before continuing.".format(marker, root))
    if push:
        try:
            upstream(root)
        except ToolError as exc:
            raise ToolError("{}: {}".format(root, exc))
        branch = current_branch(root)
        remote = git(["config", "--get", "branch.{}.remote".format(branch)], root).stdout.strip()
        merge = git(["config", "--get", "branch.{}.merge".format(branch)], root).stdout.strip()
        if not remote or remote.startswith("-") or not merge.startswith("refs/heads/"):
            raise ToolError("Invalid upstream configuration in {}.".format(root))
        if remote != ".":
            git(["remote", "get-url", "--push", remote], root)
