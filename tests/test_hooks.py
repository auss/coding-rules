import os
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HOOKS = REPO / "hooks"
COMMIT_MSG = HOOKS / "commit-msg"
PASS_THROUGH = HOOKS / "pass-through"
EM_DASH = "\u2014"

OTHER_HOOK_NAMES = [
    "applypatch-msg",
    "pre-applypatch",
    "post-applypatch",
    "pre-commit",
    "pre-merge-commit",
    "prepare-commit-msg",
    "post-commit",
    "pre-rebase",
    "post-checkout",
    "post-merge",
    "pre-push",
    "pre-auto-gc",
    "post-rewrite",
    "sendemail-validate",
    "reference-transaction",
    "post-index-change",
    "p4-changelist",
    "p4-prepare-changelist",
    "p4-post-changelist",
    "p4-pre-submit",
    "pre-receive",
    "update",
    "post-receive",
    "post-update",
]

# Hooks whose mere presence changes what git does, so the global directory must not ship them.
BEHAVIOR_CHANGING_HOOKS = ["push-to-checkout", "proc-receive", "fsmonitor-watchman"]


class HooksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.gitconfig = self.root / "gitconfig"
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "GIT_CONFIG_GLOBAL": str(self.gitconfig),
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        subprocess.run(
            ["git", "config", "--global", "core.hooksPath", str(HOOKS)],
            env=self.env,
            check=True,
        )
        subprocess.run(
            ["git", "init", "-q", str(self.repo)],
            env=self.env,
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(self.repo), "config", "user.name", "Test User"],
            env=self.env,
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(self.repo), "config", "user.email", "test@example.com"],
            env=self.env,
            check=True,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args, **kwargs):
        env = kwargs.pop("env", self.env)
        return subprocess.run(
            ["git", "-C", str(self.repo), *args],
            capture_output=True,
            text=True,
            env=env,
            **kwargs,
        )

    def stage_change(self, name="file.txt", content="hello\n"):
        (self.repo / name).write_text(content)
        self.git("add", name, check=True)

    def commit_count(self):
        out = self.git("rev-list", "--count", "--all")
        return int(out.stdout.strip()) if out.returncode == 0 and out.stdout.strip() else 0

    def write_repo_hook(self, name, body):
        hook = self.repo / ".git/hooks" / name
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text(body)
        hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return hook

    def write_editor(self, prefix_text):
        editor = self.root / "editor.py"
        editor.write_text(
            textwrap.dedent(
                f"""\
                import pathlib, sys
                p = pathlib.Path(sys.argv[1])
                p.write_text({prefix_text!r} + p.read_text())
                """
            )
        )
        return f'"{sys.executable}" "{editor}"'

    def test_hooks_directory_layout_and_symlinks(self):
        self.assertTrue(COMMIT_MSG.exists(), f"{COMMIT_MSG} missing")
        self.assertTrue(os.access(COMMIT_MSG, os.X_OK), f"{COMMIT_MSG} not executable")
        self.assertTrue(PASS_THROUGH.exists(), f"{PASS_THROUGH} missing")
        self.assertTrue(os.access(PASS_THROUGH, os.X_OK), f"{PASS_THROUGH} not executable")
        for name in OTHER_HOOK_NAMES:
            hook = HOOKS / name
            with self.subTest(hook=name):
                self.assertTrue(hook.exists(), f"{hook} missing")
                self.assertTrue(os.access(hook, os.X_OK), f"{hook} not executable")
                self.assertTrue(hook.is_symlink(), f"{hook} is not a symlink")
                self.assertEqual(hook.resolve(), PASS_THROUGH.resolve())

    def test_rejects_em_dash_in_commit_message(self):
        self.stage_change()
        out = self.git("commit", "-m", f"Add feature {EM_DASH} details")
        self.assertNotEqual(out.returncode, 0)
        err_lines = [l for l in out.stderr.splitlines() if l.strip()]
        self.assertTrue(
            any("em dash" in l.lower() and "plain dash" in l.lower() for l in err_lines),
            out.stderr,
        )
        self.assertEqual(self.commit_count(), 0)

    def test_rejects_agent_co_author_trailers(self):
        trailers = [
            "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>",
            "Co-Authored-By: OpenAI Codex <noreply@openai.com>",
            "Co-Authored-By: Helper <codex@openai.com>",
            "Co-Authored-By: Helper <cursoragent@cursor.com>",
            "Co-Authored-By: dependabot[bot] <49699333+dependabot[bot]@users.noreply.github.com>",
            "Co-Authored-By: GPT-6.2 Sol <someone@example.com>",
        ]
        for idx, trailer in enumerate(trailers):
            with self.subTest(trailer=trailer):
                self.stage_change(name=f"bad{idx}.txt", content=f"{idx}\n")
                out = self.git("commit", "-m", f"Clean subject\n\n{trailer}")
                self.assertNotEqual(out.returncode, 0, trailer)
                self.assertIn("co-author", out.stderr.lower(), out.stderr)
                self.assertEqual(self.commit_count(), 0)

    def test_accepts_plain_message_and_human_co_authors(self):
        messages = [
            "Plain commit message with a plain dash - ok",
            "Add feature\n\nCo-Authored-By: Jane Doe <jane@example.com>",
            "Add feature\n\nCo-Authored-By: Claude Martin <claude.martin@example.com>",
        ]
        for idx, msg in enumerate(messages):
            with self.subTest(msg=msg):
                self.stage_change(name=f"f{idx}.txt", content=f"{idx}\n")
                out = self.git("commit", "-m", msg)
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertEqual(self.commit_count(), idx + 1)

    def test_ignores_em_dash_below_scissors_line_in_verbose_commit(self):
        self.stage_change(content=f"line with {EM_DASH} in diff\n")
        env = {**self.env, "GIT_EDITOR": self.write_editor("Clean subject\n\n")}
        out = self.git("commit", "-v", env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.commit_count(), 1)

    def test_ignores_em_dash_on_comment_line(self):
        self.stage_change()
        env = {
            **self.env,
            "GIT_EDITOR": self.write_editor(f"Clean subject\n# comment with {EM_DASH}\n"),
        }
        out = self.git("commit", env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.commit_count(), 1)

    def test_commit_msg_hook_never_modifies_message_file(self):
        self.assertTrue(COMMIT_MSG.is_file(), f"{COMMIT_MSG} missing")
        msg_file = self.root / "COMMIT_EDITMSG"
        raw = (
            f"Bad subject {EM_DASH} here\n\n"
            "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n"
        ).encode("utf-8")
        msg_file.write_bytes(raw)
        out = subprocess.run(
            [str(COMMIT_MSG), str(msg_file)],
            cwd=self.repo,
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(out.returncode, 0)
        self.assertEqual(msg_file.read_bytes(), raw)

    def test_chains_to_repo_local_pre_commit_hook(self):
        self.write_repo_hook("pre-commit", "#!/bin/sh\nexit 1\n")
        self.stage_change()
        out = self.git("commit", "-m", "Clean message")
        self.assertNotEqual(out.returncode, 0)
        self.assertEqual(self.commit_count(), 0)

    def test_chains_to_repo_local_commit_msg_hook(self):
        marker = self.root / "commit-msg-ran"
        self.write_repo_hook(
            "commit-msg",
            f'#!/bin/sh\nprintf "%s" "$1" > "{marker}"\nexit 0\n',
        )
        self.stage_change()
        out = self.git("commit", "-m", "Clean message")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(marker.is_file())
        self.assertTrue(marker.read_text().endswith("COMMIT_EDITMSG"))

        self.write_repo_hook("commit-msg", "#!/bin/sh\nexit 1\n")
        self.stage_change(name="second.txt", content="two\n")
        out2 = self.git("commit", "-m", "Another clean message")
        self.assertNotEqual(out2.returncode, 0)
        self.assertEqual(self.commit_count(), 1)

    def test_pass_through_forwards_arguments_to_repo_hook(self):
        self.stage_change()
        self.git("commit", "-m", "Initial commit", check=True)
        args_file = self.root / "post-checkout-args"
        self.write_repo_hook(
            "post-checkout",
            f'#!/bin/sh\nprintf "%s\\n" "$@" > "{args_file}"\n',
        )
        out = self.git("checkout", "-b", "x")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(args_file.is_file())
        self.assertEqual(len(args_file.read_text().splitlines()), 3)

    def test_ships_no_hook_whose_presence_changes_git_behavior(self):
        for name in BEHAVIOR_CHANGING_HOOKS:
            self.assertFalse((HOOKS / name).exists(), name)

    def test_init_and_clone_print_no_errors(self):
        out = subprocess.run(["git", "init", "-q", str(self.root / "fresh")], capture_output=True, text=True, env=self.env)
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        self.stage_change()
        self.git("commit", "-qm", "Initial commit", check=True)
        out = subprocess.run(["git", "clone", "-q", str(self.repo), str(self.root / "copy")],
                             capture_output=True, text=True, env=self.env)
        self.assertEqual((out.returncode, out.stderr), (0, ""))

    def test_checks_comment_lines_when_cleanup_keeps_them(self):
        for mode in ("verbatim", "whitespace"):
            with self.subTest(mode=mode):
                self.stage_change(name=f"{mode}.txt")
                out = self.git("-c", f"commit.cleanup={mode}", "commit", "-m", f"Subject\n# kept {EM_DASH} line")
                self.assertNotEqual(out.returncode, 0)
                self.assertIn("em dash", out.stderr)
                self.assertEqual(self.commit_count(), 0)

    def test_ignores_the_verbose_diff_whatever_the_cleanup_mode(self):
        self.stage_change(content=f"line with {EM_DASH} in diff\n")
        env = {**self.env, "GIT_EDITOR": self.write_editor("Clean subject\n\n")}
        out = self.git("-c", "commit.cleanup=whitespace", "commit", "-v", env=env)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_the_comment_setting_set_last_wins(self):
        # commentChar and commentString are aliases: the local commentChar overrides the global commentString.
        subprocess.run(["git", "config", "--global", "core.commentString", ";"], env=self.env, check=True)
        self.git("config", "core.commentChar", "#", check=True)
        self.stage_change(content=f"line with {EM_DASH} in diff\n")
        env = {**self.env, "GIT_EDITOR": self.write_editor("Clean subject\n\n")}
        out = self.git("commit", "-v", env=env)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_finds_the_scissors_line_git_chose_for_auto_comment_char(self):
        # A message line starting with "#" makes git pick another comment character.
        self.git("config", "core.commentChar", "auto", check=True)
        self.stage_change(content=f"line with {EM_DASH} in diff\n")
        env = {**self.env, "GIT_EDITOR": self.write_editor("")}
        out = self.git("commit", "-v", "-e", "-m", "#1 Clean subject", env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.git("log", "-1", "--format=%s").stdout.strip(), "#1 Clean subject")


if __name__ == "__main__":
    unittest.main()
