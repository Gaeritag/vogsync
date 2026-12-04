#!/usr/bin/env python3
"""Build reproducible distribution artifacts for GitHub Releases."""

import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from install import FIXED_ZIP_TIME, WINDOWS_LAUNCHER, build_archive
from vogsync.output import VERSION


def _write_windows_zip(path: Path, archive_bytes: bytes) -> None:
    entries = (
        ("vogsync.py", archive_bytes, 0o644),
        ("vogsync.bat", WINDOWS_LAUNCHER.encode("ascii"), 0o644),
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name, data, mode in entries:
            info = zipfile.ZipInfo(filename=name, date_time=FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = mode << 16
            bundle.writestr(info, data)


def build_release(output_dir: Path, check_version: str = "") -> None:
    """Create executable zipapps, Windows bundle, and SHA256SUMS.txt."""
    if check_version:
        expected = check_version.lstrip("v")
        if expected != VERSION:
            raise ValueError("Version mismatch: tag/requested {} != package {}.".format(expected, VERSION))

    output_dir.mkdir(parents=True, exist_ok=True)
    archive = build_archive(ROOT)

    unix_bin = output_dir / "vogsync"
    unix_bin.write_bytes(archive)
    if os.name != "nt":
        unix_bin.chmod(0o755)

    pyz_bin = output_dir / "vogsync.pyz"
    pyz_bin.write_bytes(archive)

    win_zip = output_dir / "vogsync-windows.zip"
    _write_windows_zip(win_zip, archive)

    smoke = subprocess.run(
        [sys.executable, str(pyz_bin), "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if smoke.returncode != 0 or ("vogsync " + VERSION) not in smoke.stdout:
        raise RuntimeError("Built zipapp smoke check failed:\n{}\n{}".format(smoke.stdout, smoke.stderr))

    artifacts = ("vogsync", "vogsync.pyz", "vogsync-windows.zip")
    lines = []
    for name in sorted(artifacts):
        digest = hashlib.sha256((output_dir / name).read_bytes()).hexdigest()
        lines.append("{}  {}".format(digest, name))
    (output_dir / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build release artifacts for vogsync.")
    parser.add_argument("--output-dir", default="dist", help="Destination directory (default: dist).")
    parser.add_argument("--check-version", default="", help="Verify version matches vogsync.output.VERSION (leading 'v' allowed).")
    args = parser.parse_args()
    try:
        build_release(Path(args.output_dir), args.check_version)
    except (OSError, ValueError, SyntaxError, RuntimeError) as exc:
        print("Error: {}".format(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
