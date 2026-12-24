import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
SCRIPT = TESTS.parent / "skills/multi-llm-default/scripts/launch-worker"
CLIS = ["codex", "claude", "opencode", "agy", "cursor-agent"]


def install_fake_clis(bin_dir):
    """Put fake_cli.py on PATH under every worker CLI's name."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    for name in CLIS:
        (bin_dir / name).symlink_to(TESTS / "fake_cli.py")


def isolated_path(bin_dir):
    """A PATH with only the fakes in bin_dir, python3 and git, so that no test reaches the machine's own t3 or
    quota-axi, and every test runs the same on a machine without them."""
    for name, target in (("python3", sys.executable), ("git", shutil.which("git"))):
        if not (bin_dir / name).exists():
            (bin_dir / name).symlink_to(target)
    return str(bin_dir)


class LaunchWorker(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        install_fake_clis(self.root / "bin")
        self.record = self.root / "record"
        self.record.mkdir()
        self.work = self.root / "work"
        self.work.mkdir()
        (self.root / "home").mkdir()
        self.brief = self.root / "brief.md"
        self.brief.write_text("Brief template: v1\n\nGoal: review it\n")

    def tearDown(self):
        self.tmp.cleanup()

    def launch(self, route, model, *args, env=None):
        environ = {**os.environ, "HOME": str(self.root / "home"), "FAKE_RECORD": str(self.record),
                   "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", **(env or {})}
        return subprocess.run([sys.executable, str(SCRIPT), "--route", route, "--model", model, "--brief",
                               str(self.brief), "--cwd", str(self.work), "--out", str(self.root / "out"), *args],
                              capture_output=True, text=True, env=environ)

    def started(self, cli):
        return json.loads((self.record / f"{cli}.json").read_text())

    def test_codex_reviewer_runs_read_only_with_the_planned_model_and_effort(self):
        out = self.launch("codex", "gpt-6.2-sol", "--effort", "low", "--role", "reviewer")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "REPORT from codex: no findings")
        argv = self.started("codex")["argv"]
        self.assertEqual(argv[0], "exec")
        self.assertEqual(argv[argv.index("-m") + 1], "gpt-6.2-sol")
        self.assertIn('model_reasoning_effort="low"', argv)
        self.assertEqual(argv[argv.index("-s") + 1], "read-only")
        self.assertEqual(argv[-1], self.brief.read_text())

    def test_empty_report_is_a_failure_on_every_route(self):
        for route in CLIS:
            with self.subTest(route=route):
                out = self.launch(route, "some-model", "--role", "scout", env={"FAKE_SILENT": "1"})
                self.assertEqual((out.returncode, out.stdout), (1, ""))
                self.assertIn("ended without a report", out.stderr)

    def test_codex_implementer_may_write_the_workspace(self):
        self.launch("codex", "gpt-6.2-sol", "--effort", "medium", "--role", "implementer-hard")
        argv = self.started("codex")["argv"]
        self.assertEqual(argv[argv.index("-s") + 1], "workspace-write")

    def test_claude_reviewer_runs_in_plan_mode_with_permission_checks(self):
        out = self.launch("claude", "claude-opus-5-6", "--effort", "medium", "--role", "reviewer")
        self.assertEqual(out.stdout.strip(), "REPORT from claude: no findings")
        argv = self.started("claude")["argv"]
        self.assertIn("-p", argv)
        self.assertEqual(argv[argv.index("--model") + 1], "claude-opus-5-6")
        self.assertEqual(argv[argv.index("--effort") + 1], "medium")
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "plan")
        self.assertNotIn("--dangerously-skip-permissions", argv)

    def test_claude_implementer_may_edit_without_asking(self):
        self.launch("claude", "claude-sonnet-5-6", "--effort", "low", "--role", "implementer-routine")
        argv = self.started("claude")["argv"]
        self.assertIn("--dangerously-skip-permissions", argv)
        self.assertNotIn("--permission-mode", argv)

    def test_read_only_roles_never_skip_permission_checks(self):
        for route, model, plan_flag in [("agy", "gemini-3.8-flash", ["--mode", "plan"]),
                                        ("opencode", "zai-coding-plan/glm-5.3-flash", ["--agent", "plan"]),
                                        ("cursor-agent", "composer-2.5", ["--mode", "plan"])]:
            for role in ("reviewer", "scout"):
                self.launch(route, model, "--role", role)
                argv = self.started(route)["argv"]
                i = argv.index(plan_flag[0])
                self.assertEqual(argv[i:i + 2], plan_flag, (route, argv))
                self.assertFalse({"--dangerously-skip-permissions", "--auto", "--force"} & set(argv), (route, argv))

    def test_a_relative_out_directory_is_where_the_codex_report_lands(self):
        sub = self.work / "sub"
        sub.mkdir()
        environ = {**os.environ, "HOME": str(self.root / "home"), "FAKE_RECORD": str(self.record),
                   "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}"}
        out = subprocess.run([sys.executable, str(SCRIPT), "--route", "codex", "--model", "gpt-6.2-sol", "--role",
                              "reviewer", "--brief", str(self.brief), "--cwd", str(sub), "--out", "results"],
                             cwd=self.work, capture_output=True, text=True, env=environ)
        self.assertEqual(out.stdout.strip(), "REPORT from codex: no findings", out.stderr)
        self.assertTrue((self.work / "results/report.md").is_file())

    def test_opencode_takes_effort_as_a_model_variant(self):
        self.launch("opencode", "zai-coding-plan/glm-5.3", "--effort", "high", "--role", "implementer-routine")
        argv = self.started("opencode")["argv"]
        self.assertEqual(argv[:1], ["run"])
        self.assertEqual(argv[argv.index("-m") + 1], "zai-coding-plan/glm-5.3#high")

    def test_agy_takes_effort_as_part_of_the_model_id(self):
        self.launch("agy", "gemini-3.8-flash", "--effort", "low", "--role", "scout")
        argv = self.started("agy")["argv"]
        self.assertEqual(argv[argv.index("--model") + 1], "gemini-3.8-flash-low")

    def test_cursor_runs_without_effort_and_never_trusts_the_workspace_itself(self):
        self.launch("cursor-agent", "composer-2.5", "--role", "implementer-routine")
        argv = self.started("cursor-agent")["argv"]
        self.assertEqual(argv[argv.index("--model") + 1], "composer-2.5")
        self.assertNotIn("--trust", argv)

    def test_no_cli_is_given_a_flag_that_bypasses_trust(self):
        for route, model in [("codex", "gpt-6.2-sol"), ("cursor-agent", "composer-2.5")]:
            self.launch(route, model, "--role", "implementer-routine")
            argv = self.started(route)["argv"]
            self.assertFalse([a for a in argv if "trust" in a], argv)

    def test_the_worker_runs_in_the_workspace_with_stdin_closed(self):
        for route, model in [("codex", "gpt-6.2-sol"), ("claude", "claude-opus-5-6"), ("agy", "gemini-3.8-flash")]:
            self.launch(route, model, "--role", "reviewer")
            started = self.started(route)
            self.assertEqual(Path(started["cwd"]).resolve(), self.work.resolve())
            self.assertEqual(started["stdin"], "/dev/null")

    def test_a_failing_worker_returns_its_exit_code_and_points_at_the_log(self):
        out = self.launch("claude", "claude-opus-5-6", "--role", "reviewer", env={"FAKE_EXIT": "3"})
        self.assertEqual(out.returncode, 3)
        self.assertIn("log", out.stderr)
        self.assertIn("some diagnostics", (self.root / "out/log.txt").read_text())

    def test_a_worker_that_runs_too_long_is_stopped(self):
        out = self.launch("claude", "claude-opus-5-6", "--role", "reviewer", "--timeout", "1", env={"FAKE_SLEEP": "5"})
        self.assertEqual(out.returncode, 124)
        self.assertIn("timed out", out.stderr)

    def test_an_unknown_route_is_rejected(self):
        out = self.launch("herdr", "x", "--role", "reviewer")
        self.assertEqual(out.returncode, 2)

    def account_env(self, home_dir, extra=None):
        e = {
            **os.environ,
            "HOME": str(home_dir),
            "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}",
            "FAKE_RECORD": str(self.record),
        }
        e.pop("CODEX_HOME", None)
        e.pop("CLAUDE_CONFIG_DIR", None)
        e.pop("ANTHROPIC_BASE_URL", None)
        if extra:
            e.update(extra)
        return e

    def test_account_codex_2_starts_codex_with_expanded_codex_home(self):
        home = self.root / "home"
        second_dir = home / ".codex-2"
        second_dir.mkdir(parents=True)
        (second_dir / "signed-in").write_text("")
        settings = self.root / "settings.json"
        settings.write_text(json.dumps({
            "providerInstances": {
                "codex": {"driver": "codex", "enabled": True},
                "codex_2": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex-2/"}},
            }
        }))
        out = subprocess.run(
            [sys.executable, str(SCRIPT), "--route", "codex", "--model", "gpt-6.2-sol", "--effort", "low",
             "--role", "reviewer", "--account", "codex_2", "--settings", str(settings),
             "--brief", str(self.brief), "--cwd", str(self.work), "--out", str(self.root / "out")],
            capture_output=True, text=True, env=self.account_env(home),
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        rec = self.started("codex")
        self.assertEqual(rec["CODEX_HOME"], str(second_dir))

    def test_claude_account_sets_claude_config_dir_and_sheds_anthropic_tokens(self):
        home = self.root / "home"
        c_dir = home / ".claude-alt"
        c_dir.mkdir(parents=True)
        (c_dir / "signed-in").write_text("")
        settings = self.root / "settings.json"
        settings.write_text(json.dumps({
            "providerInstances": {
                "claude_alt": {
                    "driver": "claudeAgent",
                    "enabled": True,
                    "environment": [{"name": "CLAUDE_CONFIG_DIR", "value": "~/.claude-alt/"}],
                },
            }
        }))
        env = self.account_env(home, {
            "ANTHROPIC_API_KEY": "sk-ant-secret",
            "CLAUDE_CODE_OAUTH_TOKEN": "oauth-secret",
            "ANTHROPIC_AUTH_TOKEN": "auth-secret",
            "CLAUDE_CODE_USE_BEDROCK": "1",
        })
        out = subprocess.run(
            [sys.executable, str(SCRIPT), "--route", "claude", "--model", "claude-opus-5-6",
             "--role", "reviewer", "--account", "claude_alt", "--settings", str(settings),
             "--brief", str(self.brief), "--cwd", str(self.work), "--out", str(self.root / "out")],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        rec = self.started("claude")
        self.assertEqual(rec["CLAUDE_CONFIG_DIR"], str(c_dir))
        self.assertEqual(rec["CLAUDE_SHED"], [])

    def test_main_account_named_by_ambient_codex_home_is_checked_on_that_folder(self):
        home = self.root / "home"
        custom = home / ".codex-custom"
        custom.mkdir(parents=True)
        settings = self.root / "settings.json"
        settings.write_text(json.dumps({"providerInstances": {
            "codex": {"driver": "codex", "enabled": True, "config": {"homePath": str(custom)}}}}))

        def launch():
            return subprocess.run(
                [sys.executable, str(SCRIPT), "--route", "codex", "--model", "gpt-6.2-sol", "--role", "reviewer",
                 "--account", "codex", "--settings", str(settings), "--brief", str(self.brief),
                 "--cwd", str(self.work), "--out", str(self.root / "out")],
                capture_output=True, text=True, env=self.account_env(home, {"CODEX_HOME": str(custom)}))

        out = launch()
        self.assertEqual(out.returncode, 4, out.stderr)
        self.assertFalse((self.record / "codex.json").exists())
        (custom / "signed-in").write_text("")
        out = launch()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.started("codex")["CODEX_HOME"], str(custom))

    def test_refused_accounts_exit_4_start_nothing_and_never_fall_back_to_main(self):
        home = self.root / "home"
        (home / ".codex").mkdir(parents=True)
        (home / ".codex" / "signed-in").write_text("")
        signed_out = home / ".codex-signed-out"
        signed_out.mkdir(parents=True)
        (home / ".gemini-work").mkdir(parents=True)
        settings = self.root / "settings.json"
        settings.write_text(json.dumps({
            "providerInstances": {
                "codex": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex"}},
                "codex_dup_folder": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex/"}},
                "codex_missing_dir": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex-no-such-dir"}},
                "codex_signed_out": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex-signed-out"}},
                "agy_work": {"driver": "antigravity", "enabled": True, "config": {"homePath": "~/.gemini-work"}},
            }
        }))
        cases = [
            ("codex", "gpt-6.2-sol", "codex_missing_dir", settings),
            ("codex", "gpt-6.2-sol", "no_such_account", settings),
            ("codex", "gpt-6.2-sol", "codex_dup_folder", settings),
            ("claude", "claude-opus-5-6", "codex", settings),
            ("codex", "gpt-6.2-sol", "codex", self.root / "missing-settings.json"),
            ("codex", "gpt-6.2-sol", "codex_signed_out", settings),
            ("agy", "gemini-3.8-flash", "agy_work", settings),
        ]
        for route, model, account, s_path in cases:
            with self.subTest(route=route, account=account, settings=s_path.name):
                out = subprocess.run(
                    [sys.executable, str(SCRIPT), "--route", route, "--model", model,
                     "--role", "reviewer", "--account", account, "--settings", str(s_path),
                     "--brief", str(self.brief), "--cwd", str(self.work), "--out", str(self.root / "out")],
                    capture_output=True, text=True, env=self.account_env(home),
                )
                self.assertEqual(out.returncode, 4, (account, out.stdout, out.stderr))
                self.assertIn(f"launch-worker: account {account} refused:", out.stderr)
                self.assertIn("this is an infrastructure failure, plan the next candidate", out.stderr)
                self.assertEqual(list(self.record.iterdir()), [])

    def test_without_account_argv_and_env_are_unchanged(self):
        env = {"ANTHROPIC_API_KEY": "keep-when-no-account", "CODEX_HOME": "/custom/ambient/codex"}
        out = self.launch("claude", "claude-opus-5-6", "--role", "reviewer", env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        rec = self.started("claude")
        self.assertIn("ANTHROPIC_API_KEY", rec["CLAUDE_SHED"])
        self.assertEqual(rec["CODEX_HOME"], "/custom/ambient/codex")
        self.assertIsNone(rec["CLAUDE_CONFIG_DIR"])


if __name__ == "__main__":
    unittest.main()
