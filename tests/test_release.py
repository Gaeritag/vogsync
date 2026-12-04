"""Tests for release artifact building, checksums, reproducibility, and metadata."""

import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile

from vogsync.output import VERSION


ROOT = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = ROOT / "scripts" / "build_release.py"


class ReleaseTests(unittest.TestCase):
    def run_builder(self, out_dir: Path, *extra):
        return subprocess.run(
            [sys.executable, str(BUILD_SCRIPT), "--output-dir", str(out_dir), *extra],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def test_release_artifacts_checksums_and_execution(self):
        with tempfile.TemporaryDirectory(prefix="vogsync-release-") as d:
            out = Path(d) / "dist"
            res = self.run_builder(out, "--check-version", "v" + VERSION)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

            expected = {"vogsync", "vogsync.pyz", "vogsync-windows.zip", "SHA256SUMS.txt"}
            self.assertEqual({p.name for p in out.iterdir()}, expected)

            # Verify SHA256SUMS.txt matches actual artifact hashes.
            sums = (out / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(sums), 3)
            for line in sums:
                digest, name = line.split("  ", 1)
                self.assertEqual(digest, hashlib.sha256((out / name).read_bytes()).hexdigest())

            # Verify cross-platform zipapp runs --version, --help, and returns 2 on non-TTY no-args.
            pyz = out / "vogsync.pyz"
            ver = subprocess.run([sys.executable, str(pyz), "--version"], capture_output=True, text=True)
            self.assertEqual(ver.returncode, 0)
            self.assertIn("vogsync " + VERSION, ver.stdout)

            hlp = subprocess.run([sys.executable, str(pyz), "--help"], capture_output=True, text=True)
            self.assertEqual(hlp.returncode, 0)
            self.assertIn("group", hlp.stdout)

            non_tty = subprocess.run([sys.executable, str(pyz)], stdin=subprocess.DEVNULL, capture_output=True, text=True)
            self.assertEqual(non_tty.returncode, 2)

            if os.name != "nt":
                unix_bin = out / "vogsync"
                self.assertTrue(os.access(unix_bin, os.X_OK))
                direct = subprocess.run([str(unix_bin), "--version"], capture_output=True, text=True)
                self.assertEqual(direct.returncode, 0)
                self.assertIn("vogsync " + VERSION, direct.stdout)

            # Verify Windows ZIP bundle contents and executable vogsync.py inside it.
            extract_dir = Path(d) / "win"
            with zipfile.ZipFile(out / "vogsync-windows.zip", "r") as bundle:
                self.assertEqual(sorted(bundle.namelist()), ["vogsync.bat", "vogsync.py"])
                bundle.extractall(extract_dir)
            bat = (extract_dir / "vogsync.bat").read_text(encoding="ascii")
            self.assertIn('"%~dp0vogsync.py" %*', bat)
            win_ver = subprocess.run([sys.executable, str(extract_dir / "vogsync.py"), "--version"], capture_output=True, text=True)
            self.assertEqual(win_ver.returncode, 0)
            self.assertIn("vogsync " + VERSION, win_ver.stdout)

    def test_release_reproducibility_and_version_mismatch(self):
        with tempfile.TemporaryDirectory(prefix="vogsync-repro-") as d:
            dir1 = Path(d) / "a"
            dir2 = Path(d) / "b"
            self.assertEqual(self.run_builder(dir1).returncode, 0)
            self.assertEqual(self.run_builder(dir2).returncode, 0)
            self.assertEqual(
                (dir1 / "SHA256SUMS.txt").read_text(encoding="utf-8"),
                (dir2 / "SHA256SUMS.txt").read_text(encoding="utf-8"),
            )

            mismatch = self.run_builder(Path(d) / "bad", "--check-version", "v9.9.9")
            self.assertEqual(mismatch.returncode, 1)
            self.assertIn("Version mismatch", mismatch.stderr)

    def test_pyproject_version_matches_package(self):
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), VERSION)


if __name__ == "__main__":
    unittest.main()
