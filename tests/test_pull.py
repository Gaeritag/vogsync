"""Exercise project pulls from configured remote URLs using disposable Git repos."""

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
from vogsync import groups


class PullTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._template_dir = tempfile.TemporaryDirectory(prefix="vogsync-pull-tpl-")
        cls._template_base = Path(cls._template_dir.name)
        env = _helpers.isolated_git_env(cls._template_base)
        with patch.dict(os.environ, env, clear=True):
            root = cls._template_base / "main repo"
            root.mkdir()
            cls._git("init", "-b", "main", root=root)
            cls._git("config", "user.name", "Pull Test", root=root)
            cls._git("config", "user.email", "pull@example.invalid", root=root)
            (root / "README.md").write_text("monorepo\n", encoding="utf-8")
            (root / "libft").mkdir()
            (root / "libft" / "a.c").write_text("v1\n", encoding="utf-8")
            (root / "libft" / "old.c").write_text("remove me\n", encoding="utf-8")
            cls._git("add", ".", root=root)
            cls._git("commit", "-m", "Initial projects", root=root)

            github = cls._template_base / "github.git"
            vogsphere = cls._template_base / "vogsphere.git"
            for remote in (github, vogsphere):
                cls._git("init", "--bare", str(remote), root=cls._template_base)
            cls._git("remote", "add", "origin", str(github), root=root)

    @classmethod
    def tearDownClass(cls):
        _helpers.remove_tree(cls._template_base)
        cls._template_dir.cleanup()

    @classmethod
    def _git(cls, *args, root):
        return subprocess.run(["git", *args], cwd=root, check=True,
                              capture_output=True, text=True, encoding="utf-8").stdout.strip()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="vogsync-pull-test-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        _helpers.copy_template(self._template_base, self.base, ("main repo/.git/config",))
        environment = patch.dict(os.environ, _helpers.isolated_git_env(self.base), clear=True)
        environment.start()
        self.addCleanup(environment.stop)

        self.root = self.base / "main repo"
        self.github = self.base / "github.git"
        self.vogsphere = self.base / "vogsphere.git"
        self.configure({"libft": str(self.vogsphere)})
        self.git("add", ".vogsync.json")
        self.git("commit", "-m", "Track configuration")
        self.git("push", "-u", "origin", "main")

    def git(self, *args, root=None):
        return subprocess.run(["git", *args], cwd=root or self.root, check=True,
                              capture_output=True, text=True, encoding="utf-8").stdout.strip()

    def identity(self, root):
        self.git("config", "user.name", "Pull Test", root=root)
        self.git("config", "user.email", "pull@example.invalid", root=root)

    def configure(self, config):
        (self.root / ".vogsync.json").write_text(json.dumps(config))

    def run_cli(self, *args, cwd=None):
        return _helpers.run_cli(args, cwd=cwd or self.root)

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

    def make_peer_commit(self, url, branch="master", files=None, delete=None, message="peer commit", base_clone=None):
        if base_clone is None:
            peer = tempfile.TemporaryDirectory(dir=str(self.base), prefix="peer-")
            self.addCleanup(peer.cleanup)
            peer_path = Path(peer.name)
            self.git("clone", "--branch", branch, str(url), str(peer_path), root=self.base)
            self.identity(peer_path)
        else:
            peer_path = base_clone
        for rel, content in (files or {}).items():
            target = peer_path / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
        for rel in (delete or []):
            (peer_path / rel).unlink()
        self.git("add", "-A", root=peer_path)
        self.git("commit", "-m", message, root=peer_path)
        self.git("push", "origin", branch, root=peer_path)
        return self.git("rev-parse", "HEAD", root=peer_path), peer_path

    def test_initial_pull_into_missing_and_empty_directory(self):
        # Create an independent project remote first.
        ext = self.base / "ext.git"
        self.git("init", "--bare", str(ext))
        seed = self.base / "seed"
        seed.mkdir()
        self.git("init", "-b", "master", root=seed)
        self.identity(seed)
        (seed / "Makefile").write_text("all:\n")
        (seed / "src" / "main.c").parent.mkdir(parents=True)
        (seed / "src" / "main.c").write_text("int main(void) { return 0; }\n")
        self.git("add", ".", root=seed)
        self.git("commit", "-m", "initial", root=seed)
        self.git("push", str(ext), "master:refs/heads/master", root=seed)

        # Missing directory case.
        self.configure({"libft": str(self.vogsphere), "gnl": str(ext)})
        self.git("add", ".vogsync.json")
        self.git("commit", "-m", "add gnl config")
        out = self.ok("pull", "gnl")
        self.assertIn("Pulled gnl from remote branch master", out)
        self.assertEqual((self.root / "gnl" / "Makefile").read_text(), "all:\n")
        self.assertEqual((self.root / "gnl" / "src" / "main.c").read_text(), "int main(void) { return 0; }\n")
        self.assertIn("gnl: in sync", self.ok("status", "gnl", "--remote"))

        # Subsequent commit and deploy still work cleanly.
        (self.root / "gnl" / "extra.c").write_text("extra\n")
        self.ok("add", "gnl")
        self.ok("commit", "gnl", "-m", "add extra")
        self.ok("deploy", "gnl")
        self.assertEqual(self.git("show", "master:extra.c", root=ext), "extra")

        # Existing empty directory case.
        ext2 = self.base / "ext2.git"
        self.git("init", "--bare", str(ext2))
        self.git("push", str(ext2), "master:refs/heads/master", root=seed)
        (self.root / "born2beroot").mkdir()
        self.configure({"libft": str(self.vogsphere), "gnl": str(ext), "born2beroot": str(ext2)})
        self.git("add", ".vogsync.json")
        self.git("commit", "-m", "add born2beroot")
        self.ok("pull", "born2beroot")
        self.assertEqual((self.root / "born2beroot" / "Makefile").read_text(), "all:\n")
        self.assertIn("born2beroot: in sync", self.ok("status", "born2beroot", "--remote"))

    def test_fast_forward_pull_adds_modifies_deletes_and_preserves_unrelated_changes(self):
        self.ok("deploy", "libft")
        self.make_peer_commit(
            self.vogsphere,
            files={"a.c": "v2 from peer\n", "sub/new.c": "new file\n"},
            delete=["old.c"],
            message="peer update",
        )

        # Create unrelated staged, unstaged, and untracked changes in monorepo.
        (self.root / "README.md").write_text("staged readme\n")
        self.git("add", "README.md")
        (self.root / "README.md").write_text("unstaged readme\n")
        (self.root / "notes.txt").write_text("untracked note\n")

        out = self.ok("pull", "libft")
        self.assertIn("Pulled libft from remote branch master", out)
        self.assertEqual((self.root / "libft" / "a.c").read_text(), "v2 from peer\n")
        self.assertEqual((self.root / "libft" / "sub" / "new.c").read_text(), "new file\n")
        self.assertFalse((self.root / "libft" / "old.c").exists())
        self.assertIn("libft: in sync", self.ok("status", "libft", "--remote"))

        # Unrelated changes are completely untouched.
        self.assertEqual(self.git("show", ":README.md"), "staged readme")
        self.assertEqual((self.root / "README.md").read_text(), "unstaged readme\n")
        self.assertEqual((self.root / "notes.txt").read_text(), "untracked note\n")

    def test_up_to_date_and_local_ahead_are_no_ops(self):
        self.ok("deploy", "libft")
        head_before = self.git("rev-parse", "HEAD")
        out = self.ok("pull", "libft")
        self.assertIn("already up to date", out)
        self.assertEqual(self.git("rev-parse", "HEAD"), head_before)

        # Local ahead of remote.
        (self.root / "libft" / "a.c").write_text("v2 local\n")
        self.ok("commit", "libft", "-a", "-m", "local ahead")
        ahead_head = self.git("rev-parse", "HEAD")
        out = self.ok("pull", "libft")
        self.assertIn("local is ahead", out)
        self.assertEqual(self.git("rev-parse", "HEAD"), ahead_head)

    def test_diverged_clean_merge_succeeds(self):
        self.ok("deploy", "libft")
        (self.root / "libft" / "local.c").write_text("local only\n")
        self.ok("add", "libft")
        self.ok("commit", "libft", "-m", "local addition")

        self.make_peer_commit(
            self.vogsphere,
            files={"peer.c": "peer only\n"},
            message="peer addition",
        )

        out = self.ok("pull", "libft")
        self.assertIn("Pulled libft from remote branch master", out)
        self.assertEqual((self.root / "libft" / "local.c").read_text(), "local only\n")
        self.assertEqual((self.root / "libft" / "peer.c").read_text(), "peer only\n")
        self.assertEqual((self.root / "libft" / "a.c").read_text(), "v1\n")

        # Subsequent deploy succeeds and pushes combined files.
        self.ok("deploy", "libft")
        self.assertEqual(self.git("show", "master:local.c", root=self.vogsphere), "local only")
        self.assertEqual(self.git("show", "master:peer.c", root=self.vogsphere), "peer only")

    def test_diverged_conflict_fails_cleanly_and_force_replaces_preserving_history(self):
        self.ok("deploy", "libft")
        (self.root / "libft" / "a.c").write_text("local conflict\n")
        self.ok("commit", "libft", "-a", "-m", "local edit")
        head_before = self.git("rev-parse", "HEAD")

        self.make_peer_commit(
            self.vogsphere,
            files={"a.c": "remote conflict\n", "remote_only.c": "remote\n"},
            message="remote conflicting edit",
        )

        self.fails("pull", "libft", text="--force")
        self.assertEqual(self.git("rev-parse", "HEAD"), head_before)
        self.assertEqual((self.root / "libft" / "a.c").read_text(), "local conflict\n")
        self.assertEqual(self.git("status", "--porcelain"), "")

        out = self.ok("pull", "libft", "--force")
        self.assertIn("Pulled libft from remote branch master", out)
        self.assertEqual((self.root / "libft" / "a.c").read_text(), "remote conflict\n")
        self.assertEqual((self.root / "libft" / "remote_only.c").read_text(), "remote\n")
        self.assertIn("libft: in sync", self.ok("status", "libft", "--remote"))
        # Prior local edit commit is preserved in history.
        self.assertIn("[libft] local edit", self.ok("log", "libft"))

        # Fresh clone subtree split matches after editing post-force-pull.
        (self.root / "libft" / "a.c").write_text("after force pull\n")
        self.ok("commit", "libft", "-a", "-m", "after force")
        self.git("push")
        clone = self.base / "fresh-clone"
        self.git("clone", "--branch", "main", str(self.github), str(clone), root=self.base)
        self.assertEqual(
            self.git("subtree", "split", "--prefix=libft"),
            self.git("subtree", "split", "--prefix=libft", root=clone),
        )

    def test_unrelated_histories_require_force_unless_identical_tree(self):
        # Create unrelated history in vogsphere with different contents.
        other = self.base / "other"
        other.mkdir()
        self.git("init", "-b", "master", root=other)
        self.identity(other)
        (other / "different.c").write_text("unrelated\n")
        self.git("add", ".", root=other)
        self.git("commit", "-m", "unrelated", root=other)
        self.git("push", str(self.vogsphere), "master:refs/heads/master", root=other)

        head_before = self.git("rev-parse", "HEAD")
        self.fails("pull", "libft", text="--force")
        self.assertEqual(self.git("rev-parse", "HEAD"), head_before)

        self.ok("pull", "libft", "--force")
        self.assertEqual((self.root / "libft" / "different.c").read_text(), "unrelated\n")
        self.assertFalse((self.root / "libft" / "a.c").exists())
        self.assertIn("libft: in sync", self.ok("status", "libft", "--remote"))

        # Unrelated history with identical tree links without --force.
        other2 = self.base / "other2"
        other2.mkdir()
        self.git("init", "-b", "master", root=other2)
        self.identity(other2)
        (other2 / "different.c").write_text("unrelated\n")
        self.git("add", ".", root=other2)
        self.git("commit", "-m", "same files different sha", root=other2)
        self.git("push", "--force", str(self.vogsphere), "master:refs/heads/master", root=other2)

        self.ok("pull", "libft")
        self.assertIn("libft: in sync", self.ok("status", "libft", "--remote"))

    def test_custom_branch_and_dry_run(self):
        self.ok("deploy", "libft", "--branch", "submission")
        self.make_peer_commit(
            self.vogsphere,
            branch="submission",
            files={"a.c": "submission v2\n"},
            message="submission update",
        )
        head_before = self.git("rev-parse", "HEAD")
        dry = self.ok("pull", "libft", "--branch", "submission", "--dry-run")
        self.assertIn("Dry run successful", dry)
        self.assertEqual(self.git("rev-parse", "HEAD"), head_before)
        self.assertEqual((self.root / "libft" / "a.c").read_text(), "v1\n")

        self.fails("pull", "libft", "--branch", "nonexistent", "--dry-run", text="does not exist")

        self.ok("pull", "libft", "--branch", "submission")
        self.assertEqual((self.root / "libft" / "a.c").read_text(), "submission v2\n")

    def test_safety_checks_and_rejections(self):
        self.ok("deploy", "libft")
        self.make_peer_commit(self.vogsphere, files={"a.c": "v2\n"})

        # Dirty unstaged, staged, untracked.
        (self.root / "libft" / "a.c").write_text("dirty\n")
        self.fails("pull", "libft", text="dirty")
        self.git("add", "libft/a.c")
        self.fails("pull", "libft", text="dirty")
        self.git("restore", "--staged", "--worktree", "libft/a.c")
        (self.root / "libft" / "untracked.c").write_text("x\n")
        self.fails("pull", "libft", text="dirty")
        (self.root / "libft" / "untracked.c").unlink()

        # Detached HEAD.
        self.git("checkout", "--detach")
        self.fails("pull", "libft", text="detached")
        self.git("switch", "main")

        # Git operation in progress.
        merge_head = self.root / ".git" / "MERGE_HEAD"
        merge_head.write_text(self.git("rev-parse", "HEAD") + "\n")
        try:
            self.fails("pull", "libft", text="operation in progress")
        finally:
            merge_head.unlink()

        # Regular file or symlink at project path.
        (self.root / "notadir").write_text("file\n")
        self.configure({"libft": str(self.vogsphere), "notadir": str(self.vogsphere)})
        self.fails("pull", "notadir", text="non-symlink directory")
        try:
            (self.root / "sym").symlink_to(self.root / "libft", target_is_directory=True)
            self.configure({"libft": str(self.vogsphere), "sym": str(self.vogsphere)})
            self.fails("pull", "sym", text="non-symlink directory")
            (self.root / "sym").unlink()
        except OSError:
            pass
        (self.root / "notadir").unlink()

        # Unconfigured, invalid project name, invalid branch name, self destination.
        self.configure({"libft": str(self.vogsphere), "selfdest": str(self.github)})
        self.fails("pull", "selfdest", text="separate Vogsphere")
        self.fails("pull", "unknown", text="No remote configured")
        self.fails("pull", "../libft", text="top-level directory")
        self.fails("pull", "libft", "--branch=-bad", text="Invalid target branch")
        self.fails("pull", "libft", "--branch=", text="Invalid target branch")
        self.fails("pull", "libft", "--branch", "bad..branch", text="check-ref-format")
        self.configure({"libft": str(self.vogsphere)})

        # Remote tree containing .git or submodule gitlink is rejected.
        bad = self.base / "bad.git"
        self.git("init", "--bare", str(bad))
        bad_seed = self.base / "bad_seed"
        bad_seed.mkdir()
        self.git("init", "-b", "master", root=bad_seed)
        self.identity(bad_seed)
        sha = self.git("rev-parse", "HEAD")
        (bad_seed / "ok.c").write_text("ok\n")
        self.git("add", ".", root=bad_seed)
        self.git("update-index", "--add", "--cacheinfo", f"160000,{sha},nested", root=bad_seed)
        self.git("commit", "-m", "has gitlink", root=bad_seed)
        self.git("push", str(bad), "master:refs/heads/master", root=bad_seed)

        self.configure({"libft": str(self.vogsphere), "badproj": str(bad)})
        self.git("add", ".vogsync.json")
        self.git("commit", "-m", "badproj config")
        self.fails("pull", "badproj", text="nested Git repository or submodule")

        # Remote tree with nested .git file inside subdirectory is also rejected.
        bad2 = self.base / "bad2.git"
        self.git("init", "--bare", str(bad2))
        blob = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"],
            cwd=bad2,
            input=b"gitdir: ../.git\n",
            check=True,
            capture_output=True,
        ).stdout.decode("utf-8").strip()
        sub_tree = subprocess.run(
            ["git", "mktree"],
            cwd=bad2,
            input=f"100644 blob {blob}\t.git\n".encode("utf-8"),
            check=True,
            capture_output=True,
        ).stdout.decode("utf-8").strip()
        root_tree = subprocess.run(
            ["git", "mktree"],
            cwd=bad2,
            input=f"040000 tree {sub_tree}\tsub\n".encode("utf-8"),
            check=True,
            capture_output=True,
        ).stdout.decode("utf-8").strip()
        bad2_commit = subprocess.run(
            ["git", "-c", "user.name=T", "-c", "user.email=t@e", "commit-tree", root_tree, "-m", "nested git file"],
            cwd=bad2,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        self.git("update-ref", "refs/heads/master", bad2_commit, root=bad2)
        self.configure({"libft": str(self.vogsphere), "bad2proj": str(bad2)})
        self.git("add", ".vogsync.json")
        self.git("commit", "-m", "bad2proj config")
        self.fails("pull", "bad2proj", text="nested Git repository or submodule")

    def test_empty_remote_pull_and_all_files_deleted_pull(self):
        empty_vog = self.base / "empty_vog.git"
        self.git("init", "--bare", str(empty_vog))
        empty_seed = self.base / "empty_seed"
        empty_seed.mkdir()
        self.git("init", "-b", "master", root=empty_seed)
        self.identity(empty_seed)
        self.git("commit", "--allow-empty", "-m", "empty commit", root=empty_seed)
        self.git("push", str(empty_vog), "master:refs/heads/master", root=empty_seed)

        self.configure({"libft": str(self.vogsphere), "emptyproj": str(empty_vog)})
        self.git("add", ".vogsync.json")
        self.git("commit", "-m", "add emptyproj")
        self.ok("pull", "emptyproj")
        self.assertFalse((self.root / "emptyproj").exists())

        # Fast-forward pull when remote deletes all project files.
        self.ok("deploy", "libft")
        self.make_peer_commit(self.vogsphere, delete=["a.c", "old.c"], message="delete all")
        self.ok("pull", "libft")
        self.assertFalse((self.root / "libft").exists())

    def test_group_pull_workflows_and_guards(self):
        collab = self.base / "collab.git"
        vog_group = self.base / "vog_group.git"
        self.git("init", "--bare", str(collab))
        self.git("init", "--bare", str(vog_group))

        src = self.base / "group_src"
        src.mkdir()
        self.git("init", "-b", "main", root=src)
        self.identity(src)
        (src / "code.c").write_text("group v1\n")
        self.git("add", ".", root=src)
        self.git("commit", "-m", "group init", root=src)
        self.git("remote", "add", "origin", str(collab), root=src)
        self.git("push", "-u", "origin", "main", root=src)

        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-b", "main", str(collab), "push_swap")
        group = self.root / "push_swap"
        self.identity(group)
        self.configure({"libft": str(self.vogsphere), "push_swap": str(vog_group)})
        self.git("add", ".")
        self.git("commit", "-m", "register group")
        self.git("push")

        # Deploy group to Vogsphere first.
        self.ok("deploy", "push_swap")
        parent_before = self.git("rev-parse", "HEAD")

        # Peer pushes new commit to Vogsphere master.
        r1, peer_path = self.make_peer_commit(vog_group, files={"code.c": "group v2\n", "helper.c": "help\n"}, message="peer group update")

        # --force and --dry-run checks.
        self.fails("pull", "push_swap", "--force", text="--force is unsupported")
        dry = self.ok("pull", "push_swap", "--dry-run")
        self.assertIn("Dry run successful", dry)

        # Fast-forward pull into group.
        out = self.ok("pull", "push_swap")
        self.assertIn("Pulled remote branch master into group push_swap", out)
        self.assertIn("vogsync pin push_swap", out)
        self.assertEqual((group / "code.c").read_text(), "group v2\n")
        self.assertEqual((group / "helper.c").read_text(), "help\n")
        self.assertEqual(self.git("rev-parse", "HEAD", root=group), r1)
        # Parent pointer is not automatically pinned.
        self.assertEqual(self.git("rev-parse", "HEAD"), parent_before)
        self.ok("pin", "push_swap")
        self.assertEqual(groups.pointers(self.root, "push_swap"), (r1, r1))

        # Diverged clean 3-way merge inside group.
        (group / "local.c").write_text("group local\n")
        self.ok("add", "push_swap")
        self.ok("commit", "push_swap", "-m", "local group file")
        self.make_peer_commit(vog_group, files={"peer2.c": "peer2\n"}, message="peer2", base_clone=peer_path)
        self.ok("pull", "push_swap")
        self.assertEqual((group / "local.c").read_text(), "group local\n")
        self.assertEqual((group / "peer2.c").read_text(), "peer2\n")

        # Conflicting merge fails cleanly without leaving MERGE_HEAD or dirty files.
        (group / "code.c").write_text("group conflict\n")
        self.ok("commit", "push_swap", "-a", "-m", "group conflict")
        group_head = self.git("rev-parse", "HEAD", root=group)
        self.make_peer_commit(vog_group, files={"code.c": "peer conflict\n"}, message="peer conflict", base_clone=peer_path)
        self.fails("pull", "push_swap", text="Merge conflicts")
        self.assertEqual(self.git("rev-parse", "HEAD", root=group), group_head)
        self.assertEqual(self.git("status", "--porcelain", root=group), "")
        self.assertFalse((Path(self.git("rev-parse", "--absolute-git-dir", root=group)) / "MERGE_HEAD").exists())

        # Detached group HEAD and dirty group tree are rejected.
        (group / "code.c").write_text("dirty\n")
        self.fails("pull", "push_swap", text="dirty")
        self.git("restore", "code.c", root=group)
        self.git("checkout", "--detach", root=group)
        self.fails("pull", "push_swap", text="detached")
        self.git("switch", "main", root=group)

        # Unrelated histories in group are rejected.
        unrel = self.base / "unrel"
        unrel.mkdir()
        self.git("init", "-b", "master", root=unrel)
        self.identity(unrel)
        (unrel / "other.c").write_text("unrelated\n")
        self.git("add", ".", root=unrel)
        self.git("commit", "-m", "unrelated", root=unrel)
        self.git("push", "--force", str(vog_group), "master:refs/heads/master", root=unrel)
        self.fails("pull", "push_swap", text="unrelated histories")


if __name__ == "__main__":
    unittest.main()
