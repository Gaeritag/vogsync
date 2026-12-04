"""Tests for the interactive TUI repository analyzer, dashboard, and guided actions."""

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
from vogsync import config, groups, tui


class TuiTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="vogsync-tui-test-")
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
            NO_COLOR="1",
        )
        environment = patch.dict(os.environ, env, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

        self.root = self.base / "monorepo"
        self.root.mkdir()
        self.git("init", "-b", "main")
        self.git("config", "user.name", "TUI Test")
        self.git("config", "user.email", "tui@example.invalid")

    def git(self, *args, root=None):
        return subprocess.run(["git", *args], cwd=root or self.root, check=True,
                              capture_output=True, text=True, encoding="utf-8").stdout.strip()

    def init_standard_repo(self):
        (self.root / "libft").mkdir(exist_ok=True)
        (self.root / "libft" / "code.c").write_text("v1\n")
        (self.root / "ft_printf").mkdir(exist_ok=True)
        (self.root / "ft_printf" / "code.c").write_text("v1\n")
        self.git("add", ".")
        self.git("commit", "-m", "initial")
        self.github = self.base / "github.git"
        self.vog_libft = self.base / "vog_libft.git"
        self.vog_printf = self.base / "vog_printf.git"
        for remote in (self.github, self.vog_libft, self.vog_printf):
            self.git("init", "--bare", str(remote))
        self.git("remote", "add", "origin", str(self.github))
        (self.root / ".vogsync.json").write_text(json.dumps({
            "libft": str(self.vog_libft),
            "ft_printf": str(self.vog_printf),
        }))
        self.git("add", ".vogsync.json")
        self.git("commit", "-m", "track config")
        self.git("push", "-u", "origin", "main")

    def test_analyze_unborn_missing_identity_and_remotes(self):
        self.git("config", "user.useConfigOnly", "true")
        self.git("config", "--unset", "user.email")
        state = tui.analyze_repo(self.root)
        actions = [r.action for r in state.recommendations]
        self.assertIn("set_identity", actions)
        self.assertIn("initial_commit", actions)

        rec = next(r for r in state.recommendations if r.action == "set_identity")
        answers = iter(["Alice", "alice@example.invalid"])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(tui.execute_action(state, rec, prompt_fn=lambda *a: next(answers), confirm_fn=lambda *a, **kw: True))
        self.assertEqual(self.git("config", "user.name"), "Alice")
        self.assertEqual(self.git("config", "user.email"), "alice@example.invalid")

        state = tui.analyze_repo(self.root)
        rec = next(r for r in state.recommendations if r.action == "initial_commit")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(tui.execute_action(state, rec, prompt_fn=lambda *a: "init", confirm_fn=lambda *a, **kw: True))
        state = tui.analyze_repo(self.root)
        self.assertTrue(state.has_head)
        self.assertIn("add_origin", [r.action for r in state.recommendations])

        # Execute add_origin -> then push_set_upstream.
        bare = self.base / "origin.git"
        self.git("init", "--bare", str(bare))
        rec_origin = next(r for r in state.recommendations if r.action == "add_origin")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(tui.execute_action(state, rec_origin, prompt_fn=lambda *a: str(bare), confirm_fn=lambda *a, **kw: True))
        state = tui.analyze_repo(self.root)
        rec_up = next(r for r in state.recommendations if r.action == "push_set_upstream")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(tui.execute_action(state, rec_up, prompt_fn=lambda *a: "", confirm_fn=lambda *a, **kw: True))
        self.assertEqual(self.git("rev-parse", "main", root=bare), self.git("rev-parse", "HEAD"))

    def test_analyze_blockers_counts_exclusions_and_pull_project(self):
        self.init_standard_repo()
        (self.root / "docs").mkdir()
        (self.root / "docs" / "notes.md").write_text("notes\n")
        (self.root / "libft" / "code.c").write_text("staged\n")
        self.git("add", "libft/code.c")
        (self.root / "libft" / "code.c").write_text("staged and unstaged\n")
        (self.root / "libft" / "extra.c").write_text("untracked\n")

        # Seed remote for an uncommitted local project -> pull_project recommendation.
        seed = self.base / "seed"
        seed.mkdir()
        self.git("init", "-b", "master", root=seed)
        self.git("config", "user.name", "S", root=seed)
        self.git("config", "user.email", "s@e", root=seed)
        (seed / "gnl.c").write_text("gnl\n")
        self.git("add", ".", root=seed)
        self.git("commit", "-m", "gnl", root=seed)
        vog_gnl = self.base / "vog_gnl.git"
        self.git("init", "--bare", str(vog_gnl))
        self.git("push", str(vog_gnl), "master:refs/heads/master", root=seed)

        (self.root / ".vogsync.json").write_text(json.dumps({
            "exclude": ["docs"],
            "libft": str(self.vog_libft),
            "ft_printf": str(self.vog_printf),
            "get_next_line": str(vog_gnl),
        }))
        (self.root / ".git" / "MERGE_HEAD").write_text(self.git("rev-parse", "HEAD") + "\n")
        nested = self.root / "ft_printf" / "nested"
        nested.mkdir()
        (nested / ".git").mkdir()

        state = tui.analyze_repo(self.root)
        self.assertIn("MERGE_HEAD", state.operations_in_progress)
        self.assertIn("ft_printf/nested", state.nested_repos)
        names = [p.name for p in state.projects]
        self.assertNotIn("docs", names)
        libft_info = next(p for p in state.projects if p.name == "libft")
        self.assertEqual((libft_info.staged, libft_info.unstaged, libft_info.untracked), (1, 1, 1))
        self.assertIn(("pull_project", "get_next_line"), [(r.action, r.project) for r in state.recommendations])

        # Render dashboard with blockers and recommendations.
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            tui._draw_dashboard(state, 0)
        rendered = buf.getvalue()
        self.assertIn("Blockers:", rendered)
        self.assertIn("MERGE_HEAD", rendered)
        self.assertIn("get_next_line", rendered)

        # Execute pull_project and exclude action cleanly.
        (self.root / ".git" / "MERGE_HEAD").unlink()
        (nested / ".git").rmdir()
        nested.rmdir()
        self.git("add", ".vogsync.json")
        self.git("commit", "-m", "add gnl")
        state = tui.analyze_repo(self.root)
        rec_pull = next(r for r in state.recommendations if r.action == "pull_project")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(tui.execute_action(
                state,
                rec_pull,
                prompt_fn=lambda text, default="": default or "master",
                confirm_fn=lambda *a, **kw: False,
            ))
        self.assertEqual((self.root / "get_next_line" / "gnl.c").read_text(), "gnl\n")

        # Exclude directory via set_remote -> "exclude".
        (self.root / "notes").mkdir()
        state = tui.analyze_repo(self.root)
        rec_excl = next(r for r in state.recommendations if r.action == "set_remote" and r.project == "notes")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(tui.execute_action(
                state,
                rec_excl,
                prompt_fn=lambda *a: "exclude",
                confirm_fn=lambda *a, **kw: True,
            ))
        self.assertIn("notes", config.load_settings(self.root)[1])

        # Invalid .vogsync.json sets config_error.
        (self.root / ".vogsync.json").write_text("{broken")
        self.assertIsNotNone(tui.analyze_repo(self.root).config_error)

    def test_analyze_detached_ahead_behind_dirty_and_active_priority(self):
        self.init_standard_repo()
        (self.root / "libft" / "code.c").write_text("modified\n")
        (self.root / "ft_printf" / "code.c").write_text("modified\n")
        (self.root / ".vogsync.json").write_text(json.dumps({"libft": str(self.vog_libft)}))

        with patch.object(Path, "cwd", return_value=self.root / "libft"):
            state = tui.analyze_repo(self.root)
        actions = [(r.action, r.project) for r in state.recommendations]
        self.assertIn(("commit_config", None), actions)
        commit_recs = [r for r in state.recommendations if r.action == "commit_project"]
        self.assertEqual(commit_recs[0].project, "libft")

        # Guided commit_config commits .vogsync.json.
        rec_cfg = next(r for r in state.recommendations if r.action == "commit_config")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(tui.execute_action(state, rec_cfg, prompt_fn=lambda text, default="": default, confirm_fn=lambda *a, **kw: False))

        # Detached HEAD recommendation and switch_branch action.
        self.git("add", ".")
        self.git("commit", "-m", "clean")
        self.git("checkout", "--detach")
        state = tui.analyze_repo(self.root)
        self.assertEqual(state.recommendations[0].action, "switch_branch")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(tui.execute_action(state, state.recommendations[0], prompt_fn=lambda *a: "main"))
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD"), "main")

        # Ahead and behind detection and guided push_main / pull_main.
        state = tui.analyze_repo(self.root)
        rec_push = next(r for r in state.recommendations if r.action == "push_main")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(tui.execute_action(state, rec_push, confirm_fn=lambda *a, **kw: True))
        self.git("reset", "--hard", "HEAD~1")
        state = tui.analyze_repo(self.root)
        rec_pull = next(r for r in state.recommendations if r.action == "pull_main")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(tui.execute_action(state, rec_pull, confirm_fn=lambda *a, **kw: True))
        self.assertEqual(self.git("rev-parse", "HEAD"), self.git("rev-parse", "main", root=self.github))

    def test_analyze_group_states_and_guided_group_actions(self):
        self.init_standard_repo()
        collab = self.base / "collab.git"
        self.git("init", "--bare", str(collab))
        src = self.base / "src"
        src.mkdir()
        self.git("init", "-b", "main", root=src)
        self.git("config", "user.name", "T", root=src)
        self.git("config", "user.email", "t@e", root=src)
        (src / "g.c").write_text("v1\n")
        self.git("add", ".", root=src)
        self.git("commit", "-m", "g init", root=src)
        self.git("remote", "add", "origin", str(collab), root=src)
        self.git("push", "-u", "origin", "main", root=src)

        self.git("submodule", "add", "-b", "main", str(collab), "push_swap")
        group = self.root / "push_swap"
        self.git("config", "user.name", "T", root=group)
        self.git("config", "user.email", "t@e", root=group)
        self.git("add", ".")
        self.git("commit", "-m", "add group")
        self.git("push")

        # Missing Vogsphere URL for push_swap -> set_remote.
        state = tui.analyze_repo(self.root)
        self.assertIn(("set_remote", "push_swap"), [(r.action, r.project) for r in state.recommendations])
        vog_group = self.base / "vog_group.git"
        self.git("init", "--bare", str(vog_group))
        rec_remote = next(r for r in state.recommendations if r.action == "set_remote" and r.project == "push_swap")
        with contextlib.redirect_stdout(io.StringIO()):
            tui.execute_action(state, rec_remote, prompt_fn=lambda *a: str(vog_group), confirm_fn=lambda *a, **kw: True)
        self.git("add", ".vogsync.json")
        self.git("commit", "-m", "add group vog")
        self.git("push")

        # Unpinned group commit -> pin_group + push_group.
        (group / "g.c").write_text("v2\n")
        self.git("commit", "-am", "direct", root=group)
        state = tui.analyze_repo(self.root)
        actions = [(r.action, r.project) for r in state.recommendations]
        self.assertIn(("pin_group", "push_swap"), actions)
        self.assertIn(("push_group", "push_swap"), actions)
        with contextlib.redirect_stdout(io.StringIO()):
            tui.execute_action(state, next(r for r in state.recommendations if r.action == "pin_group"))
            tui.execute_action(state, next(r for r in state.recommendations if r.action == "push_group"))
        self.assertEqual(groups.pointers(self.root, "push_swap")[0], self.git("rev-parse", "HEAD", root=group))
        self.assertEqual(self.git("rev-parse", "main", root=collab), self.git("rev-parse", "HEAD", root=group))

        # Detached group HEAD -> guided group_switch_branch.
        self.git("checkout", "--detach", root=group)
        state = tui.analyze_repo(self.root)
        rec_sw = next(r for r in state.recommendations if r.action == "group_switch_branch")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(tui.execute_action(state, rec_sw, prompt_fn=lambda *a: "main"))
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD", root=group), "main")

        # Uninitialized group -> guided group_init.
        self.git("submodule", "deinit", "-f", "--", "push_swap")
        state = tui.analyze_repo(self.root)
        rec_init = next(r for r in state.recommendations if r.action == "group_init")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(tui.execute_action(state, rec_init, confirm_fn=lambda *a, **kw: True))
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD", root=group), "main")

    def test_guided_commit_deploy_confirmations_and_tui_loop(self):
        self.init_standard_repo()
        (self.root / "libft" / "code.c").write_text("v2\n")
        state = tui.analyze_repo(self.root)
        rec_commit = next(r for r in state.recommendations if r.action == "commit_project" and r.project == "libft")
        with contextlib.redirect_stdout(io.StringIO()):
            tui.execute_action(
                state,
                rec_commit,
                prompt_fn=lambda text, default="": "update code",
                confirm_fn=lambda text, default=False: "Stage" in text,
            )
        self.assertEqual(self.git("show", "HEAD:libft/code.c"), "v2")

        # Declining real deploy after dry-run must not push to Vogsphere.
        state = tui.analyze_repo(self.root)
        rec_deploy = next(r for r in state.recommendations if r.action == "deploy_project" and r.project == "libft")
        with contextlib.redirect_stdout(io.StringIO()):
            deployed = tui.execute_action(
                state,
                rec_deploy,
                prompt_fn=lambda text, default="": default or "master",
                confirm_fn=lambda text, default=False: "dry-run" in text,
            )
        self.assertFalse(deployed)
        self.assertEqual(self.git("ls-remote", str(self.vog_libft)), "")

        # Confirming deploy pushes to Vogsphere.
        with contextlib.redirect_stdout(io.StringIO()):
            deployed = tui.execute_action(
                state,
                rec_deploy,
                prompt_fn=lambda text, default="": default or "master",
                confirm_fn=lambda text, default=False: True,
            )
        self.assertTrue(deployed)
        self.assertEqual(self.git("show", "master:code.c", root=self.vog_libft), "v2")

        # Interactive TUI loop navigation and exit.
        keys = iter(["DOWN", "UP", "d", "p", "b", "q"])
        with patch.object(tui, "repository_root", return_value=self.root), \
                patch.object(tui, "read_key", side_effect=lambda: next(keys)), \
                patch.object(tui, "_pause"), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = tui.command_tui()
        self.assertEqual(rc, 0)

    def test_non_tty_no_args_returns_usage_exit_2(self):
        result = subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parents[1] / "vogsync.py")],
            cwd=self.root,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stderr)


if __name__ == "__main__":
    unittest.main()
