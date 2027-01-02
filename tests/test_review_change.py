import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from test_launch_worker import install_fake_clis, isolated_path
from test_plan_workers import GLOBAL, quota
from test_quota import install_fake_quota_axi, raw_row

SCRIPT = Path(__file__).resolve().parent.parent / "skills/multi-llm-default/scripts/review-change"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
FAKE_SKILL_CONTENT = b"# fake code-review skill\nCheck the diff against the spec.\n"
FAKE_SKILL_VERSION = "a943b36504a9"


def install_fake_skill(home, content=FAKE_SKILL_CONTENT):
    skill = Path(home) / ".agents/skills/code-review/SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_bytes(content)
    return skill


class ReviewChange(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "test-home"
        self.home.mkdir()
        self.skill = install_fake_skill(self.home)
        self.spec = self.root / "spec.md"
        self.spec.write_text("# Spec\nChange x from 1 to 2.\n", encoding="utf-8")
        install_fake_clis(self.root / "bin")
        self.record = self.root / "record"
        self.record.mkdir()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        subprocess.run([*GIT, "init", "-q", str(self.repo)], check=True)
        (self.repo / "app.py").write_text("x = 1\n")
        subprocess.run([*GIT, "-C", str(self.repo), "add", "."], check=True)
        subprocess.run([*GIT, "-C", str(self.repo), "commit", "-qm", "init"], check=True)
        table = json.loads(json.dumps(GLOBAL))
        table["limits"]["quotaFloor"] = 10
        self.roles = self.root / "roles.json"
        self.roles.write_text(json.dumps(table))
        self.quota = self.root / "quota.json"
        self.quota.write_text(json.dumps(quota(codex=50, claude=50)))

    def tearDown(self):
        self.tmp.cleanup()

    def review(self, *args, spec=..., cwd=None):
        if spec is ...:
            spec = self.spec
        cmd = [sys.executable, str(SCRIPT), "--roles", str(self.roles), "--quota", str(self.quota)]
        if spec is not None:
            cmd += ["--spec", str(spec)]
        cmd += list(args)
        env = {
            **os.environ,
            "HOME": str(self.home),
            "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}",
            "FAKE_RECORD": str(self.record),
        }
        return subprocess.run(cmd, cwd=cwd or self.repo, capture_output=True, text=True, env=env)

    def change(self):
        (self.repo / "app.py").write_text("x = 2\n")
        (self.repo / "new_module.py").write_text("y = 1\n")

    def test_nothing_to_review_starts_no_reviewer(self):
        out = self.review("--author-model", "claude-opus-5-6")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("nothing to review", out.stdout)
        self.assertEqual(list(self.record.iterdir()), [])

    def test_a_change_is_reviewed_by_another_family_without_asking(self):
        self.change()
        out = self.review("--author-model", "claude-opus-5-6")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("gpt-6.2-sol / low via codex", out.stdout)
        self.assertIn("REPORT from codex: no findings", out.stdout)
        argv = json.loads((self.record / "codex.json").read_text())["argv"]
        self.assertEqual(argv[argv.index("-s") + 1], "read-only")

    def test_the_brief_follows_the_template_and_names_the_whole_change(self):
        self.change()
        out = self.review("--author-model", "claude-opus-5-6", "--plan-only")
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual((plan["reviewer"]["model"], plan["reviewer"]["effort"]), ("gpt-6.2-sol", "low"))
        brief = Path(plan["brief"]).read_text()
        self.assertEqual(brief.splitlines()[0], "Brief template: v4")
        self.assertNotIn("em dash", brief)
        self.assertIn("git diff --merge-base HEAD`", brief)
        self.assertIn("new_module.py", brief)
        self.assertIn("Never", brief)
        self.assertEqual(list(self.record.iterdir()), [], "plan-only must not start a reviewer")

    def test_the_brief_is_kept_out_of_the_working_tree(self):
        self.change()
        plan = json.loads(self.review("--author-model", "claude-opus-5-6", "--plan-only").stdout)
        status = subprocess.run(["git", "status", "--porcelain"], cwd=self.repo, capture_output=True, text=True).stdout
        self.assertNotIn("brief", status)
        self.assertTrue(Path(plan["brief"]).is_file())

    def test_a_committed_change_is_reviewed_against_the_given_base(self):
        self.change()
        subprocess.run([*GIT, "-C", str(self.repo), "add", "."], check=True)
        subprocess.run([*GIT, "-C", str(self.repo), "commit", "-qm", "change"], check=True)
        plan = json.loads(self.review("--author-model", "claude-opus-5-6", "--base", "HEAD~1", "--plan-only").stdout)
        brief = Path(plan["brief"]).read_text()
        self.assertIn("git diff --merge-base HEAD~1`", brief)
        self.assertIn("new_module.py", brief)

    def test_quota_below_the_floor_stops_and_asks_the_owner(self):
        self.change()
        self.quota.write_text(json.dumps(quota(codex=5, claude=50)))
        out = self.review("--author-model", "claude-opus-5-6")
        self.assertEqual(out.returncode, 3)
        self.assertIn("ask the owner", out.stdout)
        self.assertEqual(list(self.record.iterdir()), [])

    def test_quota_above_floor_that_runs_out_within_30_minutes_exits_3(self):
        self.change()
        # 5-hour limit with 20% left (> floor 10%), 1h elapsed and 4h left -> burns 80%/60m, runs out in 15m.
        self.quota.write_text(json.dumps({
            "providers": [
                {
                    "provider": "codex",
                    "readAt": "2026-12-24T12:00:00Z",
                    "limits": [{"name": "five_hour", "left": 20, "resetsAt": "2026-12-24T16:00:00Z", "seconds": 18000}],
                },
                {"provider": "claude", "limits": [{"name": "weekly", "left": 50}]},
            ],
        }))
        out = self.review("--author-model", "claude-opus-5-6")
        self.assertEqual(out.returncode, 3)
        self.assertIn("ask the owner", out.stdout)
        self.assertEqual(list(self.record.iterdir()), [])

    def test_no_cross_family_reviewer_stops_and_asks_the_owner(self):
        self.change()
        table = json.loads(self.roles.read_text())
        table["roles"]["reviewer"] = [r for r in table["roles"]["reviewer"] if r["family"] == "claude"]
        self.roles.write_text(json.dumps(table))
        out = self.review("--author-model", "claude-opus-5-6")
        self.assertEqual(out.returncode, 3)
        self.assertIn("ask the owner", out.stdout)

    def test_an_unknown_author_family_is_rejected(self):
        self.change()
        out = self.review("--author-model", "claude-opus-5-6", "--author-family", "anthropic")
        self.assertEqual(out.returncode, 2)
        self.assertIn("anthropic", out.stderr)

    def test_several_author_families_are_forwarded_to_plan_workers(self):
        self.change()
        table = json.loads(self.roles.read_text())
        table["roles"]["reviewer"].append(
            {"model": "gemini-3.8-pro", "effort": "low", "family": "gemini", "quota": "agy"}
        )
        self.roles.write_text(json.dumps(table))
        self.quota.write_text(json.dumps(quota(codex=50, claude=50, agy=50)))
        out = self.review(
            "--author-model", "gpt-6.3-astra", "--author-family", "gpt-6.3-astra=gpt",
            "--author-model", "claude-opus-5-7", "--author-family", "claude-opus-5-7=claude",
            "--plan-only",
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual(plan["reviewer"]["family"], "gemini")
        self.assertIsNone(plan["reviewerFallback"])
        self.assertEqual(list(self.record.iterdir()), [])

    def test_no_author_model_reviews_when_a_fresh_model_in_the_fallback_family_exists(self):
        self.change()
        out = self.review("--author-model", "gpt-6.2-sol", "--author-model", "claude-sonnet-5-6",
                          "--minor-author", "claude-sonnet-5-6")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("claude-opus-5-6 / medium via claude", out.stdout)
        self.assertIn("same-family fallback", out.stdout)
        self.assertTrue((self.record / "claude.json").is_file())

    def test_minor_author_selects_the_same_family_fallback_reviewer(self):
        self.change()
        out = self.review("--author-model", "claude-opus-5-6", "--author-model", "gpt-6.2-sol",
                          "--minor-author", "gpt-6.2-sol", "--plan-only")
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual(plan["reviewer"]["model"], "gpt-6.2-sol")
        self.assertEqual(plan["reviewerFallback"]["family"], "gpt")
        self.assertTrue(any("same-family fallback" in n for n in plan["notes"]), plan["notes"])

        table = json.loads(self.roles.read_text())
        table["roles"]["reviewer"].append(
            {"model": "gpt-6.3-astra", "effort": "low", "family": "gpt", "quota": "codex"}
        )
        self.roles.write_text(json.dumps(table))
        out2 = self.review("--author-model", "claude-opus-5-6", "--author-model", "gpt-6.2-sol",
                           "--minor-author", "gpt-6.2-sol", "--plan-only")
        self.assertEqual(out2.returncode, 0, out2.stderr)
        plan2 = json.loads(out2.stdout)
        self.assertEqual(plan2["reviewer"]["model"], "gpt-6.3-astra")

    def test_same_family_fallback_without_minor_author_uses_first_author_family(self):
        self.change()
        out = self.review("--author-model", "claude-opus-5-6", "--author-model", "gpt-6.2-sol", "--plan-only")
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual(plan["reviewer"]["family"], "claude")
        self.assertIn("claude-opus-5-6 (the first --author-model)", plan["reviewerFallback"]["reason"])

    def test_fallback_reviewer_below_the_quota_floor_stops_and_asks_the_owner(self):
        self.change()
        self.quota.write_text(json.dumps(quota(codex=5, claude=50)))
        out = self.review("--author-model", "claude-opus-5-6", "--author-model", "gpt-6.2-sol",
                          "--minor-author", "gpt-6.2-sol")
        self.assertEqual(out.returncode, 3)
        self.assertIn("ask the owner", out.stdout)
        self.assertIn("gpt-6.2-sol", out.stdout)
        self.assertEqual(list(self.record.iterdir()), [])

    def test_the_author_model_is_required(self):
        self.change()
        out = self.review()
        self.assertEqual(out.returncode, 2)

    def codex_2_quota(self):
        return {
            "providers": [
                {"provider": "codex", "account": "codex", "main": True, "limits": [{"name": "weekly", "left": 7}]},
                {"provider": "claude", "account": "claude_default", "main": True, "limits": [{"name": "weekly", "left": 50}]},
                {"provider": "codex", "account": "codex_2", "main": False, "limits": [{"name": "weekly", "left": 56}]},
            ],
        }

    def test_plan_only_carries_account_and_t3_instance_for_non_main_reviewer(self):
        self.change()
        self.quota.write_text(json.dumps(self.codex_2_quota()))
        out = self.review("--author-model", "claude-opus-5-6", "--plan-only")
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual(plan["reviewer"]["model"], "gpt-6.2-sol")
        self.assertEqual(plan["reviewer"]["account"], "codex_2")
        self.assertEqual(plan["reviewer"]["t3Instance"], "codex_2")

    def test_a_refused_reviewer_account_can_be_excluded_on_rerun(self):
        self.change()
        self.quota.write_text(json.dumps(self.codex_2_quota()))
        out = self.review("--author-model", "claude-opus-5-6", "--exclude-account", "codex_2", "--plan-only")
        self.assertEqual(out.returncode, 3, out.stderr)
        self.assertIn("gpt-6.2-sol", out.stdout)
        self.assertNotIn("codex_2", out.stdout)

    def test_review_launches_with_account_and_prints_account_in_review_by_line(self):
        self.change()
        self.quota.write_text(json.dumps(self.codex_2_quota()))
        home = self.root / "home"
        install_fake_skill(home)
        second_dir = home / ".codex-2"
        second_dir.mkdir(parents=True)
        (second_dir / "signed-in").write_text("")
        settings = self.root / "settings.json"
        settings.write_text(json.dumps({
            "providerInstances": {
                "codex": {"driver": "codex", "enabled": True},
                "codex_2": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex-2"}},
            }
        }))
        env = {
            **os.environ,
            "HOME": str(home),
            "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}",
            "FAKE_RECORD": str(self.record),
        }
        env.pop("CODEX_HOME", None)
        env.pop("CLAUDE_CONFIG_DIR", None)
        env.pop("ANTHROPIC_BASE_URL", None)
        out = subprocess.run(
            [sys.executable, str(SCRIPT), "--roles", str(self.roles), "--quota", str(self.quota),
             "--settings", str(settings), "--spec", str(self.spec), "--author-model", "claude-opus-5-6"],
            cwd=self.repo, capture_output=True, text=True, env=env,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("Review by gpt-6.2-sol / low via codex, codex-pool, account codex_2 (quota 56%)", out.stdout)
        self.assertIn("REPORT from codex: no findings", out.stdout)
        rec = json.loads((self.record / "codex.json").read_text())
        self.assertEqual(rec["CODEX_HOME"], str(second_dir))

    def assert_brief_content(self, brief_text, *, base, untracked, files, spec, skill):
        lines = brief_text.splitlines()
        self.assertEqual(lines[0], "Brief template: v4")
        self.assertIn(f"Workspace: {self.repo.resolve()}", lines)
        self.assertIn(
            f"Change: `git diff --merge-base {base}` plus these untracked files:\n{untracked}\n"
            f"Files in the diff:\n{files}\nSpec: {spec}",
            brief_text,
        )
        self.assertIn(skill, brief_text)
        self.assertRegex(
            brief_text,
            r"(?i)do not use [`']?multi-llm-default[`']? and do not start workers or subagents",
        )
        for line in lines:
            if re.search(r"sub-?agents?", line, re.I):
                self.assertRegex(
                    line,
                    r"(?i)\b(do not|never)\b",
                    f"reviewer brief must not tell the reviewer to start or brief a sub-agent: {line}",
                )

    def test_brief_matches_expected_full_text(self):
        self.change()
        out = self.review("--author-model", "claude-opus-5-6", "--base", "HEAD", "--plan-only")
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        brief_path = Path(plan["brief"])
        self.assert_brief_content(
            brief_path.read_text(),
            base="HEAD",
            untracked="  - new_module.py",
            files=" app.py | 2 +-\n 1 file changed, 1 insertion(+), 1 deletion(-)",
            spec=str(brief_path.parent / "spec.md"),
            skill=str(self.skill),
        )

        (self.repo / "new_module.py").unlink()
        out_no_untracked = self.review("--author-model", "claude-opus-5-6", "--plan-only")
        self.assertEqual(out_no_untracked.returncode, 0, out_no_untracked.stderr)
        plan_no_untracked = json.loads(out_no_untracked.stdout)
        brief_no_untracked_path = Path(plan_no_untracked["brief"])
        self.assert_brief_content(
            brief_no_untracked_path.read_text(),
            base="HEAD",
            untracked="  - none",
            files=" app.py | 2 +-\n 1 file changed, 1 insertion(+), 1 deletion(-)",
            spec=str(brief_no_untracked_path.parent / "spec.md"),
            skill=str(self.skill),
        )

        (self.repo / "app.py").write_text("x = 1\n")
        (self.repo / "new_module.py").write_text("y = 1\n")
        out_only_untracked = self.review("--author-model", "claude-opus-5-6", "--plan-only")
        self.assertEqual(out_only_untracked.returncode, 0, out_only_untracked.stderr)
        plan_only_untracked = json.loads(out_only_untracked.stdout)
        brief_only_untracked_path = Path(plan_only_untracked["brief"])
        self.assert_brief_content(
            brief_only_untracked_path.read_text(),
            base="HEAD",
            untracked="  - new_module.py",
            files="  none",
            spec=str(brief_only_untracked_path.parent / "spec.md"),
            skill=str(self.skill),
        )

    def test_untracked_filename_with_markers_is_kept_unchanged(self):
        self.change()
        tricky = "keep_{{base}}_and_{{spec}}_and_{{unknown}}.py"
        (self.repo / tricky).write_text("z = 1\n")
        out = self.review("--author-model", "claude-opus-5-6", "--plan-only")
        self.assertEqual(out.returncode, 0, out.stderr)
        brief = Path(json.loads(out.stdout)["brief"]).read_text()
        self.assertIn(f"  - {tricky}", brief.splitlines())

    def test_broken_review_template_exits_2_without_starting_reviewer(self):
        self.change()
        valid_template = (
            "<!-- By bin/build-factory from factory/stages/review.md. "
            "Never edit this file by hand: edit factory/ and run bin/build-factory. -->\n"
            "Workspace: {{workspace}}\nBase: {{base}}\nUntracked: {{untracked}}\n"
            "Files: {{files}}\nSpec: {{spec}}\nSkill: {{skill}}\n"
        )
        cases = [
            ("missing", None, ("missing", "no such file", "not found", "unreadable", "cannot")),
            ("unknown marker", valid_template + "Extra: {{bogus}}\n", ("unknown", "bogus")),
            ("unknown goal marker", valid_template + "Goal: {{goal}}\n", ("unknown", "goal")),
            ("unknown marker on two lines", valid_template + "Extra: {{bo\ngus}}\n", ("unknown",)),
            ("missing spec marker", valid_template.replace("Spec: {{spec}}\n", ""), ("missing", "spec")),
            ("missing skill marker", valid_template.replace("Skill: {{skill}}\n", ""), ("missing", "skill")),
        ]
        for label, content, words in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as copy_tmp:
                copy_root = Path(copy_tmp)
                skill_copy = copy_root / "multi-llm-default"
                shutil.copytree(SCRIPT.parents[1], skill_copy)
                template = skill_copy / "references/review.md"
                if content is None:
                    template.unlink(missing_ok=True)
                else:
                    template.write_text(content, encoding="utf-8")
                record = copy_root / "record"
                record.mkdir()
                env = {
                    **os.environ,
                    "HOME": str(self.home),
                    "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}",
                    "FAKE_RECORD": str(record),
                }
                out = subprocess.run(
                    [sys.executable, str(skill_copy / "scripts/review-change"),
                     "--roles", str(self.roles), "--quota", str(self.quota),
                     "--spec", str(self.spec), "--author-model", "claude-opus-5-6"],
                    cwd=self.repo, capture_output=True, text=True, env=env,
                )
                self.assertEqual(out.returncode, 2, out.stderr)
                self.assertEqual(out.stdout, "")
                self.assertNotIn("Traceback", out.stderr)
                self.assertEqual(len(out.stderr.splitlines()), 1, out.stderr)
                self.assertIn("review.md", out.stderr)
                self.assertTrue(any(w in out.stderr.lower() for w in words), out.stderr)
                self.assertEqual(list(record.iterdir()), [])

    def test_spec_is_required_and_goal_flag_is_rejected(self):
        self.change()
        missing = self.review("--author-model", "claude-opus-5-6", spec=None)
        self.assertEqual(missing.returncode, 2)
        self.assertIn("--spec", missing.stderr)
        self.assertEqual(list(self.record.iterdir()), [])

        with_goal_only = self.review("--author-model", "claude-opus-5-6", "--goal", "Fix x", spec=None)
        self.assertEqual(with_goal_only.returncode, 2)
        self.assertEqual(list(self.record.iterdir()), [])

        with_goal_and_spec = self.review("--author-model", "claude-opus-5-6", "--goal", "Fix x")
        self.assertEqual(with_goal_and_spec.returncode, 2)
        self.assertIn("--goal", with_goal_and_spec.stderr)
        self.assertEqual(list(self.record.iterdir()), [])

    def test_a_base_that_moved_on_does_not_change_what_is_reviewed(self):
        git = lambda *args: subprocess.run([*GIT, *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout
        base = git("branch", "--show-current").strip()
        git("checkout", "-q", "-b", "feature")
        (self.repo / "app.py").write_text("x = 2\n")
        git("commit", "-qam", "feature")
        git("checkout", "-q", base)
        (self.repo / "app.py").write_text("x = 2\n")
        (self.repo / "other.py").write_text("z = 1\n")
        git("add", "-A")
        git("commit", "-qm", "base moved on")
        git("checkout", "-q", "feature")
        out = self.review("--author-model", "claude-opus-5-6", "--base", base, "--plan-only")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn("nothing to review", out.stdout)
        brief = Path(json.loads(out.stdout)["brief"]).read_text()
        self.assertIn(" app.py | 2 +-", brief)
        self.assertNotIn("other.py", brief)

    def test_reviews_started_at_the_same_time_keep_their_own_spec(self):
        self.change()
        specs = []
        for i in range(4):
            path = self.root / f"spec-{i}.md"
            path.write_text(f"# Spec {i}\n")
            specs.append(path)
        with ThreadPoolExecutor(len(specs)) as pool:
            runs = list(pool.map(
                lambda path: self.review("--author-model", "claude-opus-5-6", "--plan-only", spec=path), specs))
        for path, out in zip(specs, runs):
            self.assertEqual(out.returncode, 0, out.stderr)
            copied = Path(json.loads(out.stdout)["brief"]).parent / "spec.md"
            self.assertEqual(copied.read_text(), path.read_text())

    def test_relative_spec_path_is_resolved_from_current_directory(self):
        self.change()
        sub = self.repo / "sub"
        sub.mkdir()
        rel_spec = sub / "local-spec.md"
        rel_bytes = b"# Local spec\nResolved from current directory.\n"
        rel_spec.write_bytes(rel_bytes)
        out = self.review("--author-model", "claude-opus-5-6", "--plan-only", spec="local-spec.md", cwd=sub)
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        spec_copy = Path(plan["brief"]).parent / "spec.md"
        self.assertEqual(spec_copy.read_bytes(), rel_bytes)

    def test_nothing_to_review_ignores_spec_content_and_missing_skill(self):
        self.skill.unlink()
        out = self.review("--author-model", "claude-opus-5-6", spec="no-such-spec.md")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("nothing to review", out.stdout)
        self.assertEqual(list(self.record.iterdir()), [])

    def test_invalid_spec_file_exits_2_with_one_stderr_line_and_starts_nothing(self):
        self.change()
        unreadable = self.root / "unreadable-spec.md"
        unreadable.write_text("# Secret\n", encoding="utf-8")
        os.chmod(unreadable, 0)
        self.addCleanup(lambda: os.chmod(unreadable, 0o600) if unreadable.exists() else None)

        spec_dir = self.root / "spec-dir"
        spec_dir.mkdir()

        non_utf8 = self.root / "binary-spec.md"
        non_utf8.write_bytes(b"\xff\xfe\x00invalid utf8")

        empty = self.root / "empty-spec.md"
        empty.write_bytes(b"")

        blank = self.root / "blank-spec.md"
        blank.write_text("  \n\t\r\n  ", encoding="utf-8")

        cases = [
            ("missing", "missing-spec.md", "cannot be read ("),
            ("unreadable", str(unreadable), "cannot be read ("),
            ("directory", str(spec_dir), "cannot be read ("),
            ("non_utf8", str(non_utf8), "is not UTF-8 text"),
            ("empty", str(empty), "is empty"),
            ("whitespace_only", str(blank), "is empty"),
        ]
        for label, given, problem in cases:
            with self.subTest(label=label):
                out = self.review("--author-model", "claude-opus-5-6", spec=given)
                self.assertEqual(out.returncode, 2, out.stderr)
                self.assertEqual(out.stdout, "")
                lines = out.stderr.splitlines()
                self.assertEqual(len(lines), 1, out.stderr)
                prefix = f"review-change: --spec {given}: "
                if problem.endswith("("):
                    self.assertTrue(lines[0].startswith(prefix + problem), lines[0])
                    self.assertTrue(lines[0].endswith(")"), lines[0])
                else:
                    self.assertEqual(lines[0], prefix + problem)
                self.assertEqual(list(self.record.iterdir()), [])

    def test_missing_or_unreadable_skill_exits_2_with_install_hint_and_starts_nothing(self):
        self.change()
        expected = (
            f"review-change: the skill code-review is not installed (no {self.skill}); "
            "install it with: npx skills add mattpocock/skills --skill code-review --global"
        )

        def assert_skill_error(label):
            out = self.review("--author-model", "claude-opus-5-6")
            self.assertEqual(out.returncode, 2, (label, out.stderr))
            self.assertEqual(out.stdout, "", label)
            self.assertEqual(out.stderr.splitlines(), [expected], label)
            self.assertEqual(list(self.record.iterdir()), [], label)

        # Missing file
        self.skill.unlink()
        assert_skill_error("missing")

        # Unreadable file
        self.skill.write_bytes(FAKE_SKILL_CONTENT)
        os.chmod(self.skill, 0)
        try:
            assert_skill_error("unreadable")
        finally:
            os.chmod(self.skill, 0o600)
            self.skill.unlink()

        # Directory instead of file
        self.skill.mkdir()
        try:
            assert_skill_error("directory")
        finally:
            self.skill.rmdir()

        # Dangling symlink
        self.skill.symlink_to(self.root / "missing-skill-target.md")
        try:
            assert_skill_error("dangling_symlink")
        finally:
            self.skill.unlink()

    def test_skill_symlink_is_accepted(self):
        self.change()
        target = self.root / "real-code-review-skill.md"
        target.write_bytes(FAKE_SKILL_CONTENT)
        self.skill.unlink()
        self.skill.symlink_to(target)
        out = self.review("--author-model", "claude-opus-5-6", "--plan-only")
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual(plan["skill"]["name"], "code-review")
        self.assertEqual(plan["skill"]["version"], FAKE_SKILL_VERSION)
        self.assertEqual(Path(plan["skill"]["path"]).resolve(), target.resolve())

    def test_skill_version_in_normal_run_plan_only_and_exit_3(self):
        self.change()

        # Normal run: Skill line comes directly after Review by line.
        out = self.review("--author-model", "claude-opus-5-6")
        self.assertEqual(out.returncode, 0, out.stderr)
        lines = out.stdout.splitlines()
        review_idx = next(i for i, line in enumerate(lines) if line.startswith("Review by "))
        self.assertEqual(lines[review_idx + 1], f"Skill: code-review, version {FAKE_SKILL_VERSION}")

        # --plan-only: JSON includes skill name, path, and version.
        out_plan = self.review("--author-model", "claude-opus-5-6", "--plan-only")
        self.assertEqual(out_plan.returncode, 0, out_plan.stderr)
        plan = json.loads(out_plan.stdout)
        self.assertEqual(plan["skill"], {
            "name": "code-review",
            "path": str(self.skill),
            "version": FAKE_SKILL_VERSION,
        })

        # Exit 3: output is unchanged (no Skill line).
        self.quota.write_text(json.dumps(quota(codex=5, claude=50)))
        out_exit3 = self.review("--author-model", "claude-opus-5-6")
        self.assertEqual(out_exit3.returncode, 3)
        self.assertIn("ask the owner", out_exit3.stdout)
        self.assertNotIn("Skill:", out_exit3.stdout)

    def test_spec_is_copied_byte_for_byte_next_to_brief_in_plan_only_and_normal_runs(self):
        self.change()
        spec_bytes = b"# Spec\r\nMust handle caf\xc3\xa9.\r\n\n"
        self.spec.write_bytes(spec_bytes)

        # --plan-only
        out_plan = self.review("--author-model", "claude-opus-5-6", "--plan-only")
        self.assertEqual(out_plan.returncode, 0, out_plan.stderr)
        brief_path = Path(json.loads(out_plan.stdout)["brief"])
        spec_copy = brief_path.parent / "spec.md"
        self.assertTrue(spec_copy.is_file())
        self.assertEqual(spec_copy.read_bytes(), spec_bytes)
        self.assertTrue(brief_path.parent.name.startswith("review-"))
        self.assertEqual(brief_path.parent.parent.resolve(), (self.repo / ".git/multi-llm").resolve())

        # Normal run (clear previous review folder so we inspect the new one cleanly)
        shutil.rmtree(self.repo / ".git/multi-llm")
        out_run = self.review("--author-model", "claude-opus-5-6")
        self.assertEqual(out_run.returncode, 0, out_run.stderr)
        review_dirs = list((self.repo / ".git/multi-llm").glob("review-*"))
        self.assertEqual(len(review_dirs), 1)
        self.assertTrue((review_dirs[0] / "brief.md").is_file())
        self.assertEqual((review_dirs[0] / "spec.md").read_bytes(), spec_bytes)

        status = subprocess.run(["git", "status", "--porcelain"], cwd=self.repo, capture_output=True, text=True).stdout
        self.assertNotIn("spec.md", status)

    def test_spec_text_is_never_in_brief_plan_or_cli_command_line(self):
        self.change()
        sentinel = "SPEC_BODY_SENTINEL_UNIQUE_98765"
        self.spec.write_text(f"# Spec\n{sentinel}\n", encoding="utf-8")

        out_plan = self.review("--author-model", "claude-opus-5-6", "--plan-only")
        self.assertEqual(out_plan.returncode, 0, out_plan.stderr)
        self.assertNotIn(sentinel, out_plan.stdout)
        brief_path = Path(json.loads(out_plan.stdout)["brief"])
        spec_copy = brief_path.parent / "spec.md"
        brief_text = brief_path.read_text()
        self.assertNotIn(sentinel, brief_text)
        self.assertIn(str(spec_copy), brief_text)
        self.assertIn(sentinel, spec_copy.read_text())

        shutil.rmtree(self.repo / ".git/multi-llm")
        out_run = self.review("--author-model", "claude-opus-5-6")
        self.assertEqual(out_run.returncode, 0, out_run.stderr)
        self.assertNotIn(sentinel, out_run.stdout)
        self.assertNotIn(sentinel, out_run.stderr)
        rec = json.loads((self.record / "codex.json").read_text())
        self.assertNotIn(sentinel, json.dumps(rec["argv"]))
        [review_dir] = list((self.repo / ".git/multi-llm").glob("review-*"))
        self.assertNotIn(sentinel, (review_dir / "brief.md").read_text())

    def setup_live_review(self):
        self.change()
        qdir = self.root / "quota"
        qdir.mkdir(exist_ok=True)
        install_fake_quota_axi(self.root / "bin")
        table = json.loads(self.roles.read_text())
        table["quotaSources"] = {
            "quota-axi": ["agy", "claude", "codex", "zai"],
            "t3": ["antigravity", "claudeAgent", "codex"],
        }
        table["providers"]["codex"] = {"signIn": "codex login"}
        table["providers"]["claude"] = {"t3": "claudeAgent", "signIn": "claude auth login"}
        table["providers"]["agy"]["signIn"] = "agy login"
        table["providers"]["zai"] = {"signIn": "opencode auth login"}
        self.roles.write_text(json.dumps(table))
        return qdir

    def run_live_review(self, qdir, settings, *args):
        env = {
            **os.environ,
            "HOME": str(self.home),
            "PATH": isolated_path(self.root / "bin"),
            "FAKE_RECORD": str(self.record),
            "FAKE_QUOTA_DIR": str(qdir),
        }
        env.pop("CODEX_HOME", None)
        env.pop("CLAUDE_CONFIG_DIR", None)
        env.pop("ANTHROPIC_BASE_URL", None)
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--roles", str(self.roles), "--quota", "live",
             "--settings", str(settings), "--spec", str(self.spec), *args],
            cwd=self.repo, capture_output=True, text=True, env=env,
        )

    def test_unknown_quota_normal_run_prints_block_before_notes_and_only_reviewer_role(self):
        qdir = self.setup_live_review()
        missing_settings = self.root / "no-such-settings.json"
        (qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [
                raw_row("codex", status="auth_required"),
                raw_row("claude", status="auth_required"),
                raw_row("agy", status="auth_required"),
                raw_row("zai", status="rate_limited"),
            ],
        }))
        out = self.run_live_review(qdir, missing_settings, "--author-model", "claude-opus-5-6")
        self.assertEqual(out.returncode, 0, out.stderr)
        expected_block = (
            "  Quota unknown:\n"
            "    codex (chosen: reviewer): quota-axi: sign-in required. Run `codex login`, then plan again."
        )
        self.assertIn(expected_block, out.stdout)
        note_text = f"T3 settings not found at {missing_settings}"
        self.assertIn(note_text, out.stdout)
        self.assertLess(out.stdout.index(expected_block), out.stdout.index(note_text))
        self.assertNotIn("agy", out.stdout)
        self.assertNotIn("zai", out.stdout)
        self.assertNotIn("claude (", out.stdout)
        self.assertIn("REPORT from codex: no findings", out.stdout)

    def test_unknown_quota_exit_3_preserves_exit_code_and_omits_empty_block(self):
        qdir = self.setup_live_review()
        settings = self.root / "settings.json"
        settings.write_text(json.dumps({
            "providerInstances": {
                "codex": {"driver": "codex", "enabled": True},
            }
        }))
        (qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [
                raw_row("codex", windows=[{"id": "weekly", "percentRemaining": 5}]),
                raw_row("claude", windows=[{"id": "weekly", "percentRemaining": 50}]),
            ],
        }))
        out = self.run_live_review(qdir, settings, "--author-model", "claude-opus-5-6")
        self.assertEqual(out.returncode, 3, out.stderr)
        self.assertIn("ask the owner", out.stdout)
        self.assertNotIn("Quota unknown:", out.stdout)

    def test_unknown_quota_plan_only_json_has_unknown_quota_for_reviewer_only(self):
        qdir = self.setup_live_review()
        settings = self.root / "settings.json"
        settings.write_text(json.dumps({
            "providerInstances": {
                "codex": {"driver": "codex", "enabled": True},
                "codex_2": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex-2"}},
            }
        }))
        (qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [
                raw_row("codex", windows=[{"id": "weekly", "percentRemaining": 60}]),
                raw_row("claude", status="auth_required"),
                raw_row("agy", status="error"),
            ],
        }))
        (qdir / "profile-.codex-2.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("codex", account_id="second-id", status="rate_limited")],
        }))
        out = self.run_live_review(qdir, settings, "--author-model", "claude-opus-5-6", "--plan-only")
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertIn("unknownQuota", plan)
        self.assertEqual(plan["unknownQuota"], [{
            "provider": "codex",
            "pool": "codex-pool",
            "candidateFor": ["reviewer"],
            "chosenFor": ["reviewer"],
            "reasons": [{"source": "quota-axi", "code": "source_failed", "detail": "rate limited", "login": "codex_2"}],
            "action": "Plan again later.",
            "accounts": 2,
            "accountsRead": 1,
        }])
        self.assertEqual(list(self.record.iterdir()), [])

        # When all reviewer candidates have known quota, unknownQuota is [] in --plan-only JSON.
        out_known = self.review("--author-model", "claude-opus-5-6", "--plan-only")
        self.assertEqual(out_known.returncode, 0, out_known.stderr)
        plan_known = json.loads(out_known.stdout)
        self.assertIn("unknownQuota", plan_known)
        self.assertEqual(plan_known["unknownQuota"], [])

    def test_change_json_records_head_and_tree_with_uncommitted_and_untracked_without_ignored(self):
        (self.repo / ".gitignore").write_text("*.ignored\n", encoding="utf-8")
        subprocess.run([*GIT, "-C", str(self.repo), "add", ".gitignore"], check=True)
        subprocess.run([*GIT, "-C", str(self.repo), "commit", "-qm", "add gitignore"], check=True)
        head = subprocess.run(
            ["git", "-C", str(self.repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()

        (self.repo / "app.py").write_text("x = 2\n", encoding="utf-8")
        (self.repo / "untracked.py").write_text("u = 3\n", encoding="utf-8")
        (self.repo / "secret.ignored").write_text("ignore me\n", encoding="utf-8")

        out = self.review("--author-model", "claude-opus-5-6", "--plan-only")
        self.assertEqual(out.returncode, 0, out.stderr)
        review_dir = Path(json.loads(out.stdout)["brief"]).parent
        change_file = review_dir / "change.json"
        self.assertTrue(change_file.is_file(), f"missing {change_file}")
        recorded = json.loads(change_file.read_text(encoding="utf-8"))
        self.assertEqual(recorded["head"], head)
        tree = recorded["tree"]
        self.assertRegex(tree, r"^[0-9a-f]{40}$")
        obj_type = subprocess.run(
            ["git", "-C", str(self.repo), "cat-file", "-t", tree],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        self.assertEqual(obj_type, "tree")

        tree_files = set(subprocess.run(
            ["git", "-C", str(self.repo), "ls-tree", "-r", "--name-only", tree],
            capture_output=True, text=True, check=True,
        ).stdout.splitlines())
        self.assertIn("app.py", tree_files)
        self.assertIn("untracked.py", tree_files)
        self.assertNotIn("secret.ignored", tree_files)

        app_blob = subprocess.run(
            ["git", "-C", str(self.repo), "show", f"{tree}:app.py"],
            capture_output=True, text=True, check=True,
        ).stdout
        self.assertEqual(app_blob, "x = 2\n")
        untracked_blob = subprocess.run(
            ["git", "-C", str(self.repo), "show", f"{tree}:untracked.py"],
            capture_output=True, text=True, check=True,
        ).stdout
        self.assertEqual(untracked_blob, "u = 3\n")

    def test_change_json_sees_an_edit_made_in_the_moment_the_index_was_written(self):
        # Git compares such a file's content only while the index is not newer than the file.
        app, index = self.repo / "app.py", self.repo / ".git/index"
        moment = (1_700_000_000 * 10**9,) * 2
        subprocess.run(["git", "-C", str(self.repo), "config", "core.trustctime", "false"], check=True)
        os.utime(app, ns=moment)
        subprocess.run(["git", "-C", str(self.repo), "add", "app.py"], check=True)
        app.write_text("x = 2\n", encoding="utf-8")
        os.utime(app, ns=moment)
        os.utime(index, ns=moment)
        (self.repo / "other.py").write_text("o = 1\n", encoding="utf-8")
        out = self.review("--author-model", "claude-opus-5-6", "--plan-only")
        self.assertEqual(out.returncode, 0, out.stderr)
        tree = json.loads((Path(json.loads(out.stdout)["brief"]).parent / "change.json").read_text())["tree"]
        shown = subprocess.run(["git", "-C", str(self.repo), "show", f"{tree}:app.py"],
                               capture_output=True, text=True, check=True).stdout
        self.assertEqual(shown, "x = 2\n")

    def test_real_index_and_working_files_are_untouched_by_review_change(self):
        (self.repo / ".gitignore").write_text("*.ignored\n", encoding="utf-8")
        (self.repo / "staged.py").write_text("s = 1\n", encoding="utf-8")
        (self.repo / "partial.py").write_text("p = 1\n", encoding="utf-8")
        subprocess.run([*GIT, "-C", str(self.repo), "add", ".gitignore", "staged.py", "partial.py"], check=True)
        subprocess.run([*GIT, "-C", str(self.repo), "commit", "-qm", "base files"], check=True)

        (self.repo / "staged.py").write_text("s = 2\n", encoding="utf-8")
        subprocess.run([*GIT, "-C", str(self.repo), "add", "staged.py"], check=True)
        (self.repo / "partial.py").write_text("p = 2\n", encoding="utf-8")
        subprocess.run([*GIT, "-C", str(self.repo), "add", "partial.py"], check=True)
        (self.repo / "partial.py").write_text("p = 3\n", encoding="utf-8")
        (self.repo / "app.py").write_text("x = 2\n", encoding="utf-8")
        (self.repo / "untracked.py").write_text("u = 1\n", encoding="utf-8")
        (self.repo / "skip.ignored").write_text("ignored\n", encoding="utf-8")

        def snapshot():
            run_git = lambda *a: subprocess.run(
                ["git", "-C", str(self.repo), *a], capture_output=True, text=True, check=True,
            ).stdout
            return (
                run_git("status", "--porcelain"),
                run_git("diff", "--cached"),
                run_git("diff"),
                run_git("write-tree"),
                (self.repo / "staged.py").read_text(encoding="utf-8"),
                (self.repo / "partial.py").read_text(encoding="utf-8"),
                (self.repo / "app.py").read_text(encoding="utf-8"),
                (self.repo / "untracked.py").read_text(encoding="utf-8"),
                (self.repo / "skip.ignored").read_text(encoding="utf-8"),
            )

        before = snapshot()
        out = self.review("--author-model", "claude-opus-5-6", "--plan-only")
        self.assertEqual(out.returncode, 0, out.stderr)
        after = snapshot()
        self.assertEqual(after, before)

        review_dir = Path(json.loads(out.stdout)["brief"]).parent
        change_file = review_dir / "change.json"
        self.assertTrue(change_file.is_file(), f"missing {change_file}")
        change = json.loads(change_file.read_text(encoding="utf-8"))
        partial_in_tree = subprocess.run(
            ["git", "-C", str(self.repo), "show", f"{change['tree']}:partial.py"],
            capture_output=True, text=True, check=True,
        ).stdout
        self.assertEqual(partial_in_tree, "p = 3\n")

    def test_plan_only_includes_save_report_as_pointing_to_missing_reviewed_md(self):
        self.change()
        out = self.review("--author-model", "claude-opus-5-6", "--plan-only")
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertIn("saveReportAs", plan)
        save_path = Path(plan["saveReportAs"])
        self.assertEqual(save_path, Path(plan["brief"]).parent / "reviewed.md")
        self.assertFalse(save_path.exists())


if __name__ == "__main__":
    unittest.main()
