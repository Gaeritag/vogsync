"""Project configuration (.vogsync.json) and URL canonicalization."""

import json
import ntpath
import os
from pathlib import Path
import posixpath
import re
from typing import Dict, List, Tuple
from urllib.parse import unquote, urlsplit

from .git import current_branch, git
from .output import CONFIG_FILE_NAME, PROG, ToolError


def validate_project(project: str) -> None:
    """Accept only a single, non-special top-level directory name."""
    if not project or project in (".", "..", ".git") or ntpath.splitdrive(project)[0] or any(c in project for c in ("/", "\\", "\x00")):
        raise ToolError("Project must be a single top-level directory name.")


def check_url(url: str) -> None:
    """Reject empty values and values that Git could interpret as options."""
    if not url or url.startswith("-") or "\x00" in url:
        raise ToolError("Remote URL must be nonempty and must not begin with '-'.")


def load_settings(root: Path) -> Tuple[Dict[str, str], List[str]]:
    """Read project URLs and optional top-level directory exclusions."""
    path = root / CONFIG_FILE_NAME
    if not path.exists():
        return {}, []
    try:
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise ToolError("Could not read {}: {}".format(path, exc))
    if not isinstance(data, dict):
        raise ToolError("{} must contain a JSON object.".format(path))
    excluded = data.pop("exclude", [])
    if not isinstance(excluded, list) or any(not isinstance(name, str) for name in excluded):
        raise ToolError("{}: exclude must be a list of top-level directory names.".format(path))
    for name in excluded:
        validate_project(name)
    result: Dict[str, str] = {}
    for key, value in data.items():
        if not isinstance(key, str) or not isinstance(value, str) or not value:
            raise ToolError("{} must map project names to nonempty URLs.".format(path))
        validate_project(key)
        check_url(value)
        result[key] = value
    if set(excluded) & result.keys():
        raise ToolError("{}: excluded directories cannot also have project Vogsphere URLs.".format(path))
    return result, excluded


def load_config(root: Path) -> Dict[str, str]:
    """Read the project-to-URL mapping."""
    return load_settings(root)[0]


def save_settings(root: Path, config: Dict[str, str], excluded: List[str]) -> None:
    """Write .vogsync.json with restrictive permissions on creation."""
    if set(excluded) & config.keys():
        raise ToolError("Remove the project from exclude before configuring its Vogsphere URL.")
    settings: Dict[str, object] = dict(config)
    if excluded:
        settings["exclude"] = sorted(excluded)
    path = root / CONFIG_FILE_NAME
    if path.is_symlink():
        raise ToolError("Refusing to overwrite symlink: {}".format(path))
    try:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(settings, handle, indent=2, sort_keys=True)
            handle.write("\n")
    except OSError as exc:
        raise ToolError("Could not write {}: {}".format(path, exc))


def save_config(root: Path, config: Dict[str, str]) -> None:
    """Save the configuration while preserving existing exclusions."""
    _, excluded = load_settings(root)
    save_settings(root, config, excluded)


def configured_url(config: Dict[str, str], project: str) -> str:
    """Get a remote URL or explain how to configure it."""
    if project not in config:
        raise ToolError("No remote configured for {!r}. Run '{} remote set {} <url>'.".format(project, PROG, project))
    return config[project]


def destination_key(root: Path, url: str) -> str:
    """Compare common URL spellings, honoring Git's local URL rewrites."""
    url = git(["ls-remote", "--get-url", "--", url], root).stdout.strip()
    # Drive-letter paths are local destinations, not SCP-style host:path URLs.
    if re.match(r"^[A-Za-z]:[/\\]", url) or url.startswith("\\\\"):
        if os.name == "nt" and not url.startswith("\\\\"):
            url = os.path.realpath(url)
        return ntpath.normcase(ntpath.normpath(url))
    if "://" in url:
        try:
            parsed = urlsplit(url)
        except ValueError as exc:
            raise ToolError("Invalid remote URL: {}".format(exc))
        if parsed.scheme != "file":
            host = (parsed.hostname or "").lower()
            default_ports = {"ssh": 22, "https": 443, "http": 80, "git": 9418}
            try:
                port = parsed.port
            except ValueError as exc:
                raise ToolError("Invalid remote URL: {}".format(exc))
            if port is not None and port != default_ports.get(parsed.scheme):
                host += ":{}".format(port)
            return "{}:{}".format(host, parsed.path.lstrip("/").rstrip("/").removesuffix(".git"))
        url = unquote(parsed.path)
        if parsed.netloc and parsed.netloc.lower() != "localhost":
            return ntpath.normcase(ntpath.normpath("//" + parsed.netloc + url))
        if re.match(r"^/[A-Za-z]:/", url):
            local = url[1:]
            if os.name == "nt":
                local = os.path.realpath(local)
            return ntpath.normcase(ntpath.normpath(local))
    elif re.match(r"^(?:[^/@:]+@)?[^/:]+:", url):
        host, path = url.split(":", 1)
        return "{}:{}".format(host.split("@")[-1].lower(), path.lstrip("/").rstrip("/").removesuffix(".git"))
    return os.path.normcase(str((root / url).resolve()))


def repository_destinations(root: Path) -> set:
    """Protect every configured fetch/push URL and the local repository itself."""
    result = {destination_key(root, str(root)), destination_key(root, git(["rev-parse", "--absolute-git-dir"], root).stdout.strip())}
    for remote in git(["remote"], root).stdout.splitlines():
        for mode in ([], ["--push"]):
            for url in git(["remote", "get-url", "--all", *mode, remote], root).stdout.splitlines():
                result.add(destination_key(root, url))
    return result


def group_clone_url(root: Path, url: str) -> str:
    """Resolve relative .gitmodules URLs against the parent's default remote."""
    if not url.startswith(("./", "../")):
        return url
    branch = current_branch(root)
    try:
        remote = git(["config", "--get", "branch.{}.remote".format(branch)], root).stdout.strip() if branch else "origin"
    except ToolError:
        remote = "origin"
    try:
        base = git(["remote", "get-url", remote], root).stdout.strip() if remote != "." else str(root)
    except ToolError:
        base = str(root)
    if "://" in base:
        try:
            parsed = urlsplit(base)
        except ValueError as exc:
            raise ToolError("Invalid parent remote URL: {}".format(exc))
        return parsed._replace(path=posixpath.normpath(parsed.path + "/" + url)).geturl()
    if re.match(r"^(?:[^/@:]+@)?[^/:]+:", base) and not ntpath.splitdrive(base)[0]:
        host, path = base.split(":", 1)
        return host + ":" + posixpath.normpath(path + "/" + url)
    return os.path.normpath(os.path.join(base, url))
