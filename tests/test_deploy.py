"""Exercise two-destination deployments with disposable local Git repositories."""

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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests import _helpers
from vogsync import cli, deploy as deploy_mod, git as git_mod, output


class DeployTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._template_dir = tempfile.TemporaryDirectory(prefix="vogsync-deploy-tpl-")
        cls._template_base = Path(cls._template_dir.name)
        env = _helpers.isolated_git_env(cls._template_base)
        with patch.dict(os.environ, env, clear=True):
            root = cls._template_base / "main repo"
            root.mkdir()
            for args in (
                ("init", "-b", "main"),
                ("config", "user.name", "Deploy Test"),
                ("config", "user.email", "deploy@example.invalid"),
            ):
                subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)
            (root / "libft").mkdir()
            (root / "libft" / "code.c").write_text("initial\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True, text=True)
            subprocess.run(["git", "commit", "-m", "Initial projects"], cwd=root, check=True, capture_output=True, text=True)
            github = cls._template_base / "github.git"
            vogsphere = cls._template_base / "vogsphere.git"
            for destination in (github, vogsphere):
                subprocess.run(["git", "init", "--bare", str(destination)], check=True, capture_output=True)
            subprocess.run(["git", "remote", "add", "origin", str(github)], cwd=root, check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        _helpers.remove_tree(cls._template_base)
        cls._template_dir.cleanup()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="vogsync-deploy-test-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        _helpers.copy_template(self._template_base, self.base, ("main repo/.git/config",))
        self.root = self.base / "main repo"
        self.github = self.base / "github.git"
        self.vogsphere = self.base / "vogsphere.git"
        environment = patch.dict(os.environ, _helpers.isolated_git_env(self.base), clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.configure(self.vogsphere)
        self.git("add", ".vogsync.json")
        self.git("commit", "-m", "Track project configuration")
        self.git("push", "-u", "origin", "main")
        self.initial = self.git("rev-parse", "HEAD")
        (self.root / "libft" / "code.c").write_text("updated\n")
        (self.root / "README.md").write_text("whole monorepo\n")
        self.git("add", ".")
        self.git("commit", "-m", "Update project and main repo")

    def git(self, *args, root=None):
        return subprocess.run(["git", *args], cwd=root or self.root, check=True,
                              capture_output=True, text=True, encoding="utf-8").stdout.strip()

    def configure(self, destination):
        (self.root / ".vogsync.json").write_text(json.dumps({"libft": str(destination)}))

    def deploy(self, *options):
        args = cli.build_parser().parse_args(["deploy", "libft", *options])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            deploy_mod.command_deploy(args, self.root)
        return output.getvalue()

    def assert_not_deployed(self):
        self.assertEqual(self.git("ls-remote", str(self.vogsphere), "refs/heads/master"), "")

    def test_deploy_pushes_whole_monorepo_then_project(self):
        original = git_mod.git
        pushes = []

        def record(args, root=None, **kwargs):
            if args[0] == "push":
                pushes.append(args)
            return original(args, root, **kwargs)

        with patch.object(deploy_mod, "git", side_effect=record), patch.object(git_mod, "git", side_effect=record):
            output = self.deploy()
        self.assertEqual(pushes[0], ["push", "--", "origin", "HEAD:refs/heads/main"])
        self.assertEqual(pushes[1][:4], ["push", "--force", "--", str(self.vogsphere)])
        self.assertEqual(self.git("rev-parse", "main", root=self.github), self.git("rev-parse", "HEAD"))
        self.assertEqual(self.git("show", "main:README.md", root=self.github), "whole monorepo")
        self.assertEqual(self.git("ls-tree", "--name-only", "master", root=self.vogsphere), "code.c")
        self.assertEqual(self.git("show", "master:code.c", root=self.vogsphere), "updated")
        self.assertIn("Main repo pushed to origin/main", output)

    def test_dry_run_does_not_push_either_destination(self):
        self.deploy("--dry-run")
        self.assertEqual(self.git("rev-parse", "main", root=self.github), self.initial)
        self.assert_not_deployed()

    def test_cli_deploy_and_removed_command_name(self):
        command = [sys.executable, str(Path(__file__).resolve().parents[1] / "vogsync.py")]
        result = subprocess.run(command + ["deploy", "libft", "--dry-run"], cwd=self.root,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Dry run successful", result.stdout)
        self.assertEqual(self.git("rev-parse", "main", root=self.github), self.initial)
        self.assert_not_deployed()
        result = subprocess.run(command + ["render", "libft"], cwd=self.root,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid choice", result.stderr)

    def test_missing_upstream_stops_before_deployment(self):
        self.git("branch", "--unset-upstream")
        with self.assertRaisesRegex(output.ToolError, "no upstream"):
            self.deploy()
        self.assert_not_deployed()

    def test_detached_head_stops_before_deployment(self):
        self.git("checkout", "--detach")
        with self.assertRaisesRegex(output.ToolError, "detached"):
            self.deploy()
        self.assert_not_deployed()

    def test_rejected_main_repo_push_stops_vogsphere_push(self):
        # Advance GitHub independently so the main repo push is non-fast-forward.
        other = self.base / "other clone"
        self.git("clone", "--branch", "main", str(self.github), str(other))
        self.git("config", "user.name", "Other", root=other)
        self.git("config", "user.email", "other@example.invalid", root=other)
        (other / "remote.txt").write_text("remote commit\n")
        self.git("add", ".", root=other)
        self.git("commit", "-m", "Independent change", root=other)
        self.git("push", root=other)
        remote_head = self.git("rev-parse", "HEAD", root=other)
        with self.assertRaisesRegex(output.ToolError, "Main repo push failed; Vogsphere was not updated"):
            self.deploy()
        self.assertEqual(self.git("rev-parse", "main", root=self.github), remote_head)
        self.assert_not_deployed()

    def test_vogsphere_failure_reports_that_main_repo_was_pushed(self):
        self.configure(self.base / "missing-vogsphere.git")
        self.git("add", ".vogsync.json")
        self.git("commit", "-m", "Change project destination")
        with self.assertRaisesRegex(output.ToolError, "Main repo push succeeded, but Vogsphere deployment failed"):
            self.deploy()
        self.assertEqual(self.git("rev-parse", "main", root=self.github), self.git("rev-parse", "HEAD"))

    def test_uses_configured_upstream_and_requested_project_branch(self):
        self.git("remote", "rename", "origin", "github")
        self.git("config", "push.default", "nothing")
        self.deploy("--branch", "submission")
        self.assertEqual(self.git("rev-parse", "main", root=self.github), self.git("rev-parse", "HEAD"))
        self.assertEqual(self.git("show", "submission:code.c", root=self.vogsphere), "updated")
        self.assert_not_deployed()

    def test_dirty_tree_stops_both_pushes(self):
        (self.root / "libft" / "code.c").write_text("not committed\n")
        with self.assertRaisesRegex(output.ToolError, "dirty"):
            self.deploy()
        self.assertEqual(self.git("rev-parse", "main", root=self.github), self.initial)
        self.assert_not_deployed()

    def test_untracked_or_staged_file_in_target_project_stops_deploy(self):
        untracked = self.root / "libft" / "new.c"
        untracked.write_text("not tracked\n")
        with self.assertRaisesRegex(output.ToolError, "dirty"):
            self.deploy("--dry-run")
        self.git("add", "libft/new.c")
        with self.assertRaisesRegex(output.ToolError, "dirty"):
            self.deploy("--dry-run")
        self.assert_not_deployed()

    def test_unrelated_dirty_files_do_not_block_deploy(self):
        (self.root / "README.md").write_text("unstaged root edit\n")
        other = self.root / "other_project"
        other.mkdir()
        (other / "wip.c").write_text("staged wip\n")
        self.git("add", "other_project/wip.c")
        (other / "notes.txt").write_text("untracked wip\n")
        self.deploy("--dry-run")
        self.assert_not_deployed()
        self.deploy()
        self.assertEqual(self.git("rev-parse", "main", root=self.github), self.git("rev-parse", "HEAD"))
        self.assertEqual(self.git("show", "main:README.md", root=self.github), "whole monorepo")
        self.assertEqual(self.git("ls-tree", "--name-only", "master", root=self.vogsphere), "code.c")
        self.assertEqual(self.git("show", "master:code.c", root=self.vogsphere), "updated")

    def test_git_operation_in_progress_stops_deploy(self):
        merge_head = self.root / ".git" / "MERGE_HEAD"
        merge_head.write_text(self.git("rev-parse", "HEAD") + "\n")
        try:
            with self.assertRaisesRegex(output.ToolError, "operation in progress"):
                self.deploy("--dry-run")
        finally:
            merge_head.unlink()
        self.assert_not_deployed()

    def test_pull_then_deploy_updates_both_destinations(self):
        # Publish the new commit, then test pulling from the old tip in this
        # disposable clone. No user repository or network is involved.
        self.git("push")
        latest = self.git("rev-parse", "HEAD")
        self.git("checkout", "-B", "main", self.initial)
        self.deploy("--pull")
        self.assertEqual(self.git("rev-parse", "HEAD"), latest)
        self.assertEqual(self.git("rev-parse", "main", root=self.github), latest)
        self.assertEqual(self.git("show", "master:code.c", root=self.vogsphere), "updated")


if __name__ == "__main__":
    unittest.main()
