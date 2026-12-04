"""Shared constants, error type, and terminal output helper."""

import os
import sys

CLI_NAME = "vogsync"
CONFIG_FILE_NAME = ".vogsync.json"
VERSION = "1.0.0"
PROG = CLI_NAME
COLORS = {"success": "\033[32m", "warning": "\033[33m", "error": "\033[31m", "info": "\033[36m"}


class ToolError(Exception):
    """An operational error suitable for display without a traceback."""


def say(message: str, level: str = "info", error: bool = False) -> None:
    """Print a message with color when standard output is a terminal."""
    if os.name != "nt" and sys.stdout.isatty() and level in COLORS:
        message = COLORS[level] + message + "\033[0m"
    print(message, file=sys.stderr if error else sys.stdout)
