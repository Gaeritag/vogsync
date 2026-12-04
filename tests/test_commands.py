"""Tests for CLI commands (remote, commit, pin, status) and Git helpers."""

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests import _helpers
from vogsync import cli, commands, git as git_mod, output


class CommandAndGitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._template_dir = tempfile.TemporaryDirectory(prefix="vogsync-cmd-tpl-")
        cls._template_base = Path(cls._template_dir.name)
        env = _helpers.isolated_git_env(cls._template_base)
        with patch.dict(os.environ, env, clear=True):
            root = cls._template_base / "monorepo"
            root.mkdir()
            for args in (
                ("init", "-b", "main"),
                ("config", "user.name", "Cmd Test"),
                ("config", "user.email", "cmd@example.invalid"),
            ):
                subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)
            (root / "libft").mkdir()
            (root / "libft" / "a.c").write_text("v1\n", encoding="utf-8")
            (root / "ft_printf").mkdir()
            (root / "ft_printf" / "b.c").write_text("v1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True, text=True)
            subprocess.run(["git", "commit", "-m", "initial"], cwd=root, check=True, capture_output=True, text=True)

    @classmethod
    def tearDownClass(cls):
        _helpers.remove_tree(cls._template_base)
        cls._template_dir.cleanup()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="vogsync-cmd-test-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        _helpers.copy_template(self._template_base, self.base)
        environment = patch.dict(os.environ, _helpers.isolated_git_env(self.base), clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.root = self.base / "monorepo"

    def git(self, *args, root=None):
        return subprocess.run(
            ["git", *args],
            cwd=root or self.root,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        ).stdout.strip()

    def run_cli(self, *args, cwd=None):
        return _helpers.run_cli(args, cwd=cwd or self.root)

    def test_remote_list_get_set_and_errors(self):
        out = self.run_cli("remote", "list")
        self.assertEqual(out.returncode, 0)
        self.assertIn("No project remotes configured", out.stdout)

        self.assertEqual(self.run_cli("remote", "set", "libft", "git@vog:libft").returncode, 0)
        self.assertEqual(self.run_cli("remote", "set", "ft_printf", "git@vog:printf").returncode, 0)
        listed = self.run_cli("remote", "list")
        self.assertEqual(listed.returncode, 0)
        lines = listed.stdout.splitlines()
        self.assertIn("PROJECT", lines[0])
        self.assertLess(lines[1].index("ft_printf"), len(lines[1]))
        self.assertIn("libft", lines[2])

        got = self.run_cli("remote", "get", "libft")
        self.assertEqual(got.returncode, 0)
        self.assertEqual(got.stdout.strip(), "git@vog:libft")

        self.assertEqual(self.run_cli("remote", "get", "missing").returncode, 1)
        self.assertEqual(self.run_cli("remote", "set", "exclude", "git@vog:x").returncode, 1)
        self.assertEqual(self.run_cli("remote", "set", "nonexistent", "git@vog:x").returncode, 1)
        self.assertEqual(self.run_cli("remote", "set", "libft", "--bad").returncode, 2)

    def test_regular_commit_prefix_scoping_and_push(self):
        # Empty commit message fails.
        (self.root / "libft" / "a.c").write_text("v2\n")
        self.assertIn("must not be empty", self.run_cli("commit", "libft", "-a", "-m", "   ").stderr)

        # --no-pin rejected for regular projects.
        self.assertIn("--no-pin is only supported", self.run_cli("commit", "libft", "-a", "-m", "x", "--no-pin").stderr)

        # --push without upstream stops before creating a commit.
        head_before = self.git("rev-parse", "HEAD")
        res = self.run_cli("commit", "libft", "-a", "-m", "push fail", "--push")
        self.assertEqual(res.returncode, 1)
        self.assertIn("no upstream", res.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), head_before)

        # Project-scoped -a leaves unrelated staged files intact and adds [project] prefix.
        (self.root / "ft_printf" / "b.c").write_text("staged unrelated\n")
        self.git("add", "ft_printf/b.c")
        (self.root / "libft" / "untracked.c").write_text("ignore me\n")
        self.assertEqual(self.run_cli("commit", "-a", "-m", "update a", cwd=self.root / "libft").returncode, 0)
        self.assertEqual(self.git("show", "-s", "--format=%s"), "[libft] update a")
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "ft_printf/b.c")
        self.assertNotIn("untracked.c", self.git("ls-tree", "--name-only", "HEAD", "libft"))

        # Unprefixed commit at root warns and pushes to custom upstream remote.
        remote = self.base / "upstream.git"
        self.git("init", "--bare", str(remote))
        self.git("remote", "add", "github", str(remote))
        self.git("push", "-u", "github", "main")
        self.git("config", "push.default", "nothing")
        res = self.run_cli("commit", "-m", "root commit", "--push")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("unprefixed commit", res.stdout)
        self.assertEqual(self.git("show", "-s", "--format=%s"), "root commit")
        self.assertEqual(self.git("rev-parse", "main", root=remote), self.git("rev-parse", "HEAD"))

    def test_pin_rejects_regular_project(self):
        res = self.run_cli("pin", "libft")
        self.assertEqual(res.returncode, 1)
        self.assertIn("registered group", res.stderr)

    def test_status_remote_states_and_partial_failure(self):
        vog1 = self.base / "vog1.git"
        vog2 = self.base / "vog2.git"
        self.git("init", "--bare", str(vog1))
        self.git("init", "--bare", str(vog2))
        (self.root / ".vogsync.json").write_text(json.dumps({
            "libft": str(vog1),
            "ft_printf": str(vog2),
        }))
        self.git("add", ".vogsync.json")
        self.git("commit", "-m", "config")

        # Missing master branch on vog1, in sync after push, different after local edit.
        split = git_mod.split_project(self.root, "libft")
        self.git("push", str(vog2), "{}:refs/heads/master".format(git_mod.split_project(self.root, "ft_printf")))
        (self.root / "ft_printf" / "b.c").write_text("v2\n")
        self.git("add", "ft_printf")
        self.git("commit", "-m", "[ft_printf] v2")

        res = self.run_cli("status", "--remote")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("libft: remote master does not exist", res.stdout)
        self.assertIn("ft_printf: different", res.stdout)

        self.git("push", str(vog1), "{}:refs/heads/master".format(split))
        self.assertIn("libft: in sync", self.run_cli("status", "libft", "--remote").stdout)

        # Unavailable remote causes exit code 1 while still checking reachable ones.
        (self.root / ".vogsync.json").write_text(json.dumps({
            "libft": str(vog1),
            "ft_printf": str(self.base / "does-not-exist.git"),
        }))
        fail = self.run_cli("status", "--remote")
        self.assertEqual(fail.returncode, 1)
        self.assertIn("libft: in sync", fail.stdout)
        self.assertIn("ft_printf: unavailable", fail.stdout)
        self.assertIn("Could not check: ft_printf", fail.stderr)

    def test_git_helpers_and_error_handling(self):
        head = self.git("rev-parse", "HEAD")
        (self.root / "libft" / "a.c").write_text("v2\n")
        self.git("add", "libft")
        self.git("commit", "-m", "second")
        head2 = self.git("rev-parse", "HEAD")

        self.assertTrue(git_mod.is_ancestor(self.root, head, head2))
        self.assertFalse(git_mod.is_ancestor(self.root, head2, head))
        self.assertEqual(git_mod.merge_base(self.root, head, head2), head)
        self.assertTrue(git_mod.commit_exists(self.root, head))
        self.assertFalse(git_mod.commit_exists(self.root, "0" * 40))

        # Unborn repo checks.
        unborn = self.base / "unborn"
        unborn.mkdir()
        self.git("init", "-b", "main", root=unborn)
        with self.assertRaises(output.ToolError):
            git_mod.require_head(unborn)
        self.assertFalse(git_mod.commit_exists(unborn, "HEAD"))

        # Split uncommitted folder fails.
        (self.root / "newproj").mkdir()
        with self.assertRaises(output.ToolError):
            git_mod.split_project(self.root, "newproj")

        # Timeout and FileNotFoundError are converted into ToolError.
        with patch.object(git_mod.subprocess, "run", side_effect=subprocess.TimeoutExpired(["git"], 10)):
            with self.assertRaisesRegex(output.ToolError, "timed out"):
                git_mod.remote_head(self.root, "https://example.invalid/repo.git", "master")

        with patch.object(git_mod.subprocess, "run", side_effect=FileNotFoundError()):
            with self.assertRaisesRegex(output.ToolError, "Git was not found"):
                git_mod.git(["status"], self.root)

    def test_module_entrypoint(self):
        repo_root = Path(__file__).resolve().parents[1]
        ver = subprocess.run([sys.executable, "-m", "vogsync", "--version"], cwd=repo_root, capture_output=True, text=True)
        self.assertEqual(ver.returncode, 0)
        self.assertIn(output.VERSION, ver.stdout)

        bad = subprocess.run([sys.executable, "-m", "vogsync", "unknown"], cwd=repo_root, capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)


if __name__ == "__main__":
    unittest.main()
