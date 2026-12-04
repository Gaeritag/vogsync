"""Comprehensive tests for configuration parsing, validation, and URL keys."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from vogsync import cli, commands, config, output


class ConfigTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="vogsync-config-test-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.update(
            HOME=str(self.base),
            XDG_CONFIG_HOME=str(self.base),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_TERMINAL_PROMPT="0",
        )
        environment = patch.dict(os.environ, env, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

        self.root = self.base / "repo"
        self.root.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.root)], check=True)

    def test_remote_set_leaves_config_available_for_git(self):
        (self.root / "libft").mkdir()
        args = cli.build_parser().parse_args(["remote", "set", "libft", "git@example:libft"])
        commands.command_remote(args, self.root)

        self.assertFalse((self.root / ".gitignore").exists())
        self.assertEqual(config.load_config(self.root), {"libft": "git@example:libft"})
        status = subprocess.run(
            ["git", "status", "--short", "--untracked-files=all"],
            cwd=self.root,
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn("?? .vogsync.json", status.stdout.splitlines())

    def test_validate_project_and_check_url(self):
        for valid in ("libft", "ft_printf", "my project", "born2beroot-v2"):
            config.validate_project(valid)
        for invalid in ("", ".", "..", ".git", "a/b", "a\\b", "a\x00b", "C:libft"):
            with self.assertRaises(output.ToolError, msg=invalid):
                config.validate_project(invalid)

        config.check_url("git@vogsphere.42.fr:vogsphere/intra-uuid-1234")
        config.check_url("https://github.com/user/repo.git")
        for bad_url in ("", "-upload-pack=evil", "git@host:repo\x00x"):
            with self.assertRaises(output.ToolError, msg=bad_url):
                config.check_url(bad_url)

    def test_load_and_save_settings_validation_and_permissions(self):
        cfg_path = self.root / output.CONFIG_FILE_NAME
        self.assertEqual(config.load_settings(self.root), ({}, []))

        for bad_payload in (
            '["not", "a", "dict"]',
            '{"libft": 123}',
            '{"libft": ""}',
            '{"exclude": "not-a-list"}',
            '{"exclude": [123]}',
            '{"exclude": ["../bad"]}',
            '{"exclude": ["libft"], "libft": "git@example:libft"}',
        ):
            cfg_path.write_text(bad_payload, encoding="utf-8")
            with self.assertRaises(output.ToolError, msg=bad_payload):
                config.load_settings(self.root)

        cfg_path.unlink()
        config.save_settings(self.root, {"zeta": "url-z", "alpha": "url-a"}, ["docs", "build"])
        self.assertEqual(
            config.load_settings(self.root),
            ({"alpha": "url-a", "zeta": "url-z"}, ["build", "docs"]),
        )
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(raw["exclude"], ["build", "docs"])
        if os.name != "nt":
            self.assertEqual(cfg_path.stat().st_mode & 0o777, 0o600)

        # save_config preserves exclusions and refuses symlink overwrite.
        config.save_config(self.root, {"alpha": "url-a2"})
        self.assertEqual(config.load_settings(self.root), ({"alpha": "url-a2"}, ["build", "docs"]))

        target = self.base / "target.json"
        target.write_text("{}", encoding="utf-8")
        cfg_path.unlink()
        try:
            cfg_path.symlink_to(target)
        except OSError:
            if os.name == "nt":
                self.skipTest("Windows symlinks require Developer Mode or elevated privileges")
            raise
        with self.assertRaises(output.ToolError):
            config.save_settings(self.root, {"alpha": "url-a2"}, [])

    def test_destination_key_normalizes_protocols_and_ports(self):
        k_scp = config.destination_key(self.root, "git@GitHub.COM:Org/Repo.git")
        k_https = config.destination_key(self.root, "https://github.com/Org/Repo/")
        k_ssh22 = config.destination_key(self.root, "ssh://git@github.com:22/Org/Repo.git")
        k_ssh_alt = config.destination_key(self.root, "ssh://git@github.com:2222/Org/Repo.git")
        self.assertEqual(k_scp, k_https)
        self.assertEqual(k_scp, k_ssh22)
        self.assertNotEqual(k_scp, k_ssh_alt)

        f_local = config.destination_key(self.root, "file://localhost/" + (self.base / "bare.git").as_posix().lstrip("/"))
        f_plain = config.destination_key(self.root, str(self.base / "bare.git"))
        self.assertEqual(f_local, f_plain)

        with self.assertRaises(output.ToolError):
            config.destination_key(self.root, "https://github.com:notaport/Org/Repo.git")

    def test_group_clone_url_resolution(self):
        self.assertEqual(config.group_clone_url(self.root, "https://github.com/org/group.git"),
                         "https://github.com/org/group.git")

        subprocess.run(["git", "remote", "add", "origin", "https://github.com/user/main.git"],
                       cwd=self.root, check=True)
        self.assertEqual(
            config.group_clone_url(self.root, "../shared-group.git"),
            "https://github.com/user/shared-group.git",
        )

        subprocess.run(["git", "remote", "set-url", "origin", "git@github.com:user/main.git"],
                       cwd=self.root, check=True)
        self.assertEqual(
            config.group_clone_url(self.root, "../shared-group.git"),
            "git@github.com:user/shared-group.git",
        )

        local_parent = self.base / "repos" / "main.git"
        subprocess.run(["git", "remote", "set-url", "origin", str(local_parent)],
                       cwd=self.root, check=True)
        self.assertEqual(
            os.path.normpath(config.group_clone_url(self.root, "../group.git")),
            os.path.normpath(str(self.base / "repos" / "group.git")),
        )


if __name__ == "__main__":
    unittest.main()
