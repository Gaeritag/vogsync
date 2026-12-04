"""Integration tests for group add, init, sync, pull --upstream, and overwrite guard."""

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
from vogsync import cli, deploy as deploy_mod, groups, output, tui


class GroupHelperTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="vogsync-group-helpers-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.update(
            HOME=str(self.base),
            XDG_CONFIG_HOME=str(self.base),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_TERMINAL_PROMPT="0",
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0="protocol.file.allow",
            GIT_CONFIG_VALUE_0="always",
        )
        environment = patch.dict(os.environ, env, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

        self.root = self.base / "monorepo"
        self.root.mkdir()
        self.git("init", "-b", "main")
        self.identity(self.root)
        (self.root / "README.md").write_text("main repo\n")
        (self.root / "regular").mkdir()
        (self.root / "regular" / "file.c").write_text("regular\n")
        self.git("add", ".")
        self.git("commit", "-m", "initial monorepo")

        self.parent_remote = self.base / "parent.git"
        self.collab = self.base / "collab.git"
        self.vogsphere = self.base / "vogsphere.git"
        for bare in (self.parent_remote, self.collab, self.vogsphere):
            self.git("init", "--bare", str(bare))

        self.git("remote", "add", "origin", str(self.parent_remote))
        self.git("push", "-u", "origin", "main")

        # Seed shared collaboration repository.
        seed = self.base / "seed"
        seed.mkdir()
        self.git("init", "-b", "main", root=seed)
        self.identity(seed)
        (seed / "main.c").write_text("v1\n")
        self.git("add", ".", root=seed)
        self.git("commit", "-m", "initial group", root=seed)
        self.git("remote", "add", "origin", str(self.collab), root=seed)
        self.git("push", "-u", "origin", "main", root=seed)

    def git(self, *args, root=None):
        return subprocess.run(
            ["git", *args],
            cwd=root or self.root,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        ).stdout.strip()

    def identity(self, root):
        self.git("config", "user.name", "Group Tester", root=root)
        self.git("config", "user.email", "group@example.invalid", root=root)

    def run_cli(self, *args, cwd=None):
        return subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parents[1] / "vogsync.py"), *args],
            cwd=cwd or self.root,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def ok(self, *args, cwd=None):
        result = self.run_cli(*args, cwd=cwd)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def fails(self, *args, text=None, cwd=None):
        result = self.run_cli(*args, cwd=cwd)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        if text:
            self.assertIn(text, result.stderr)
        return result.stderr

    def make_teammate_commit(self, url, branch="main", files=None, message="teammate commit"):
        peer = tempfile.TemporaryDirectory(dir=str(self.base), prefix="teammate-")
        self.addCleanup(peer.cleanup)
        peer_path = Path(peer.name)
        self.git("clone", "--branch", branch, str(url), str(peer_path), root=self.base)
        self.identity(peer_path)
        for rel, content in (files or {}).items():
            target = peer_path / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
        self.git("add", "-A", root=peer_path)
        self.git("commit", "-m", message, root=peer_path)
        self.git("push", "origin", branch, root=peer_path)
        return self.git("rev-parse", "HEAD", root=peer_path)

    def test_group_add_registers_commits_only_group_and_preserves_unrelated_work(self):
        # Unrelated staged and unstaged edits in parent must survive group add.
        (self.root / "regular" / "file.c").write_text("staged unrelated\n")
        self.git("add", "regular/file.c")
        (self.root / "README.md").write_text("unstaged unrelated\n")

        out = self.ok("group", "add", str(self.collab), "minishell", "--branch", "main")
        self.assertIn("Added group minishell (branch main)", out)
        group = self.root / "minishell"
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD", root=group), "main")
        self.assertEqual(
            set(self.git("diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD").splitlines()),
            {".gitmodules", "minishell"},
        )
        self.assertEqual(self.git("show", ":regular/file.c"), "staged unrelated")
        self.assertEqual((self.root / "README.md").read_text(), "unstaged unrelated\n")

        # Reject duplicate group, existing path, main-repo URL, and dirty .gitmodules.
        self.fails("group", "add", str(self.collab), "minishell", text="already registered")
        self.fails("group", "add", str(self.collab), "regular", text="already exists")
        self.fails("group", "add", str(self.parent_remote), "other", text="must not point to the main repo")
        with (self.root / ".gitmodules").open("a") as handle:
            handle.write("\n# dirty edit\n")
        self.fails("group", "add", str(self.collab), "second", text="Commit or restore existing .gitmodules")
        self.git("restore", ".gitmodules")

    def test_group_init_on_fresh_clone_checks_out_branch_not_detached(self):
        self.ok("group", "add", str(self.collab), "minishell", "--branch", "main")
        self.git("push")

        clone = self.base / "campus_clone"
        self.git("clone", "--branch", "main", str(self.parent_remote), str(clone), root=self.base)
        self.assertFalse((clone / "minishell" / ".git").exists())

        out = self.ok("group", "init", "minishell", cwd=clone)
        self.assertIn("Initialized group minishell on branch main", out)
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD", root=clone / "minishell"), "main")
        self.assertEqual((clone / "minishell" / "main.c").read_text(), "v1\n")

        # Reject non-group directories.
        self.fails("group", "init", "regular", cwd=clone, text="not a registered group")

    def test_group_sync_and_pull_upstream_update_and_pin(self):
        self.ok("group", "add", str(self.collab), "minishell", "--branch", "main")
        group = self.root / "minishell"
        self.identity(group)
        self.git("push")

        # Up-to-date sync is a safe no-op.
        self.assertIn("already up to date", self.ok("group", "sync", "minishell"))

        # Teammate pushes to shared GitHub repo.
        r1 = self.make_teammate_commit(self.collab, branch="main", files={"parser.c": "parsed\n"}, message="feat: parser")

        # Unrelated staged change in parent is preserved while syncing and pinning.
        (self.root / "regular" / "file.c").write_text("unrelated staged\n")
        self.git("add", "regular/file.c")

        # TUI analyzer detects behind group after fetch.
        self.git("fetch", root=group)
        state = tui.analyze_repo(self.root)
        self.assertIn(("sync_group", "minishell"), [(r.action, r.project) for r in state.recommendations])

        out = self.ok("group", "sync", "minishell", "--push")
        self.assertIn("Updated group minishell", out)
        self.assertEqual((group / "parser.c").read_text(), "parsed\n")
        self.assertEqual(groups.pointers(self.root, "minishell"), (r1, r1))
        self.assertEqual(self.git("rev-parse", "main", root=self.parent_remote), self.git("rev-parse", "HEAD"))
        self.assertEqual(self.git("show", ":regular/file.c"), "unrelated staged")

        # Running from inside the group with --no-pin leaves parent unpinned.
        r2 = self.make_teammate_commit(self.collab, branch="main", files={"exec.c": "exec\n"}, message="feat: exec")
        self.ok("group", "sync", "--no-pin", cwd=group)
        self.assertEqual(self.git("rev-parse", "HEAD", root=group), r2)
        self.assertEqual(groups.pointers(self.root, "minishell"), (r1, r1))

        # vogsync pull minishell --upstream pins the already-updated HEAD or pulls new commits.
        r3 = self.make_teammate_commit(self.collab, branch="main", files={"builtin.c": "cd\n"}, message="feat: builtin")
        self.ok("pull", "minishell", "--upstream")
        self.assertEqual((group / "builtin.c").read_text(), "cd\n")
        self.assertEqual(groups.pointers(self.root, "minishell"), (r3, r3))

        # --upstream is rejected on regular projects.
        self.fails("pull", "regular", "--upstream", text="only supported for registered group")

        # Dirty group blocks sync.
        (group / "main.c").write_text("dirty\n")
        self.fails("group", "sync", "minishell", text="dirty")
        self.git("restore", "main.c", root=group)

        # Diverged (non-fast-forward) group branch fails cleanly without altering HEAD.
        (group / "local_diverge.c").write_text("local\n")
        self.ok("add", "minishell")
        self.ok("commit", "minishell", "-m", "local diverge")
        head_before = self.git("rev-parse", "HEAD", root=group)
        self.make_teammate_commit(self.collab, branch="main", files={"remote_diverge.c": "remote\n"}, message="remote diverge")
        self.fails("group", "sync", "minishell")
        self.assertEqual(self.git("rev-parse", "HEAD", root=group), head_before)

    def test_group_deploy_vogsphere_overwrite_guard(self):
        self.ok("group", "add", str(self.collab), "minishell", "--branch", "main")
        group = self.root / "minishell"
        self.identity(group)
        (self.root / ".vogsync.json").write_text(json.dumps({"minishell": str(self.vogsphere)}))
        self.git("add", ".vogsync.json")
        self.git("commit", "-m", "track vogsphere")
        self.git("push")

        # Initial deploy to empty Vogsphere succeeds without --force.
        self.ok("deploy", "minishell")
        self.assertEqual(self.git("show", "master:main.c", root=self.vogsphere), "v1")

        # Teammate pushes a commit directly to Vogsphere master.
        peer_vog = self.make_teammate_commit(
            self.vogsphere, branch="master", files={"teammate.c": "from vogsphere\n"}, message="teammate hotfix"
        )
        # Local user makes a separate commit in group.
        (group / "local.c").write_text("local work\n")
        self.ok("add", "minishell")
        self.ok("commit", "minishell", "-m", "local work")
        parent_before = self.git("rev-parse", "main", root=self.parent_remote)
        collab_before = self.git("rev-parse", "main", root=self.collab)

        # Both --dry-run and real deploy must stop BEFORE pushing collab or parent!
        self.fails("deploy", "minishell", "--dry-run", text="not in local group")
        self.fails("deploy", "minishell", text="not in local group")
        self.assertEqual(self.git("rev-parse", "main", root=self.parent_remote), parent_before)
        self.assertEqual(self.git("rev-parse", "main", root=self.collab), collab_before)
        self.assertEqual(self.git("rev-parse", "master", root=self.vogsphere), peer_vog)

        # Pulling from Vogsphere and pinning lets normal deploy succeed without --force.
        self.ok("pull", "minishell")
        self.ok("pin", "minishell")
        self.ok("deploy", "minishell")
        self.assertEqual(self.git("show", "master:teammate.c", root=self.vogsphere), "from vogsphere")
        self.assertEqual(self.git("show", "master:local.c", root=self.vogsphere), "local work")

        # --force overrides an unrelated/newer commit on Vogsphere when intentional.
        self.make_teammate_commit(self.vogsphere, branch="master", files={"extra.c": "override me\n"}, message="extra")
        self.ok("deploy", "minishell", "--force")
        self.assertEqual(self.git("rev-parse", "master", root=self.vogsphere), self.git("rev-parse", "HEAD", root=group))

        # Concurrent remote change between preflight and final push aborts cleanly.
        (group / "race.c").write_text("race\n")
        self.ok("add", "minishell")
        self.ok("commit", "minishell", "-m", "race commit")
        current_vog = self.git("rev-parse", "master", root=self.vogsphere)
        calls = iter([current_vog, "f" * 40])
        args = cli.build_parser().parse_args(["deploy", "minishell"])
        with patch.object(deploy_mod, "remote_head", side_effect=lambda *a: next(calls)), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(output.ToolError, "changed during push"):
                deploy_mod.command_deploy(args, self.root)
        self.assertEqual(self.git("rev-parse", "master", root=self.vogsphere), current_vog)


if __name__ == "__main__":
    unittest.main()
