"""Shared helpers for fast, isolated in-process CLI calls and template fixtures."""

import contextlib
import io
import os
from pathlib import Path
import shutil
import stat
import subprocess
from typing import Dict, Optional, Sequence
from unittest.mock import patch

from vogsync import cli


def isolated_git_env(base: Path, **extra: str) -> Dict[str, str]:
    """Build an isolated environment dict without inherited GIT_* overrides."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(
        HOME=str(base),
        XDG_CONFIG_HOME=str(base),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
    )
    env.update(extra)
    return env


def run_cli(args: Sequence[str], cwd: Path, env: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
    """Invoke vogsync.cli.main in-process with isolated streams and working directory."""
    stdout_buffer = io.StringIO()
    stderr_buffer = io.StringIO()
    previous_cwd = os.getcwd()
    exit_code = 0
    env_context = patch.dict(os.environ, env, clear=True) if env is not None else contextlib.nullcontext()
    try:
        os.chdir(str(cwd))
        with env_context, contextlib.redirect_stdout(stdout_buffer), contextlib.redirect_stderr(stderr_buffer):
            try:
                exit_code = cli.main(list(args))
            except SystemExit as exc:
                if exc.code is None:
                    exit_code = 0
                elif isinstance(exc.code, int):
                    exit_code = exc.code
                else:
                    stderr_buffer.write(str(exc.code) + "\n")
                    exit_code = 1
    finally:
        os.chdir(previous_cwd)
    return subprocess.CompletedProcess(
        ["vogsync", *args],
        exit_code,
        stdout_buffer.getvalue(),
        stderr_buffer.getvalue(),
    )


def copy_template(template_base: Path, target_base: Path, config_relpaths: Sequence[str] = ()) -> None:
    """Copy a pre-seeded repository fixture and rewrite template root paths in Git configs."""
    shutil.copytree(template_base, target_base, dirs_exist_ok=True)
    if not config_relpaths:
        return
    replacements = [
        (template_base.as_posix(), target_base.as_posix()),
        (str(template_base).replace("\\", "\\\\"), str(target_base).replace("\\", "\\\\")),
        (str(template_base), str(target_base)),
    ]
    for relpath in config_relpaths:
        cfg_path = target_base / relpath
        text = cfg_path.read_text(encoding="utf-8")
        for old, new in replacements:
            if old != new:
                text = text.replace(old, new)
        cfg_path.write_bytes(text.encode("utf-8"))


def remove_tree(path: Path) -> None:
    """Remove a temporary directory tree cleanly, clearing read-only pack/index bits on Windows."""
    def _handle_readonly(func, target, _exc_info):
        os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
        func(target)

    if path.exists():
        shutil.rmtree(path, onerror=_handle_readonly)
