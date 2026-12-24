import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import test_tier
from test_plan_workers import GLOBAL, SCRIPT, quota
from test_review_change import GIT, SCRIPT as REVIEW_SCRIPT, install_fake_skill
from test_review_rule import review_answer
from test_tests_rule import ROLES_WITH_TESTS, tests_answer
from test_tier import FakeJevServer, ROLES_WITH_TIERS, jev_answer


class MachineFamiliesTests(unittest.TestCase):
    write_key = test_tier.TierTests.write_key
    write_task = test_tier.TierTests.write_task

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.project = self.root / "project"
        self.project.mkdir()
        self.machine_path = self.home / ".config" / "coding-rules" / "machine.json"
        self.override_path = self.project / ".agents" / "roles.json"

    def tearDown(self):
        if self.machine_path.exists():
            os.chmod(self.machine_path, 0o600)
        if self.override_path.exists():
            os.chmod(self.override_path, 0o600)
        self.tmp.cleanup()

    def write_file(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            path.write_text(data)
        else:
            path.write_text(json.dumps(data))
        return path

    def run_plan(self, *args, roles=GLOBAL, machine=None, override=None, quota_data=None,
                 fmt="json", home=None, env_extra=None):
        roles_path = self.root / "roles.json"
        roles_path.write_text(json.dumps(roles))
        target_home = Path(home) if home is not None else self.home
        target_machine = target_home / ".config" / "coding-rules" / "machine.json"
        wrote_machine = False
        wrote_override = False
        if machine is not None:
            self.write_file(target_machine, machine)
            wrote_machine = True
        if override is not None:
            self.write_file(self.override_path, override)
            wrote_override = True
        cmd = [
            sys.executable,
            str(SCRIPT),
            "--roles",
            str(roles_path),
            "--project",
            str(self.project),
            "--format",
            fmt,
        ]
        if quota_data is not None:
            q = self.root / "quota.json"
            q.write_text(json.dumps(quota_data))
            cmd += ["--quota", str(q)]
        else:
            cmd += ["--quota", "none"]
        env = {**os.environ, "HOME": str(target_home)}
        if env_extra:
            env.update(env_extra)
        try:
            return subprocess.run(cmd + list(args), capture_output=True, text=True, env=env)
        finally:
            if wrote_machine and os.path.lexists(target_machine):
                target_machine.unlink()
            if wrote_override and os.path.lexists(self.override_path):
                self.override_path.unlink()

    def assert_refused(self, out, *expected_substrings):
        self.assertEqual(out.returncode, 2, (out.stdout, out.stderr))
        self.assertEqual(out.stdout, "", out.stdout)
        self.assertIn(f"plan-workers: {self.machine_path}:", out.stderr)
        for sub in expected_substrings:
            self.assertIn(sub, out.stderr)

    # --- Filtering: workers, reviewers, same-family fallback ---

    def test_disallowed_family_is_never_planned_as_worker_or_reviewer_even_with_higher_quota(self):
        out_impl = self.run_plan(
            "implementer-hard",
            machine={"families": ["claude", "glm"]},
            quota_data=quota(codex=100, agy=100, claude=5, zai=10),
        )
        self.assertEqual(out_impl.returncode, 0, out_impl.stderr)
        plan_impl = json.loads(out_impl.stdout)
        self.assertEqual([(w["role"], w["model"], w["family"]) for w in plan_impl["workers"]],
                         [("implementer-hard", "claude-sonnet-5-6", "claude")])

        out_scout = self.run_plan(
            "scout",
            machine={"families": ["claude", "glm"]},
            quota_data=quota(codex=100, agy=100, claude=5, zai=10),
        )
        self.assertEqual(out_scout.returncode, 0, out_scout.stderr)
        plan_scout = json.loads(out_scout.stdout)
        self.assertEqual([(w["role"], w["model"], w["family"]) for w in plan_scout["workers"]],
                         [("scout", "glm-5.3-flash", "glm")])

        out_rev = self.run_plan(
            "--author-model", "glm-5.3-flash", "reviewer",
            machine={"families": ["claude", "glm"]},
            quota_data=quota(codex=100, agy=100, claude=5, zai=10),
        )
        self.assertEqual(out_rev.returncode, 0, out_rev.stderr)
        plan_rev = json.loads(out_rev.stdout)
        self.assertEqual([(w["role"], w["model"], w["family"]) for w in plan_rev["workers"]],
                         [("reviewer", "claude-opus-5-6", "claude")])

    def test_disallowed_family_is_never_picked_as_same_family_fallback(self):
        table = copy.deepcopy(GLOBAL)
        table["roles"]["reviewer"].append(
            {"model": "glm-5.3", "effort": "high", "family": "glm", "quota": "zai"}
        )
        # Minor author is gpt (disallowed by machine.json); fallback must skip gpt and pick an allowed family.
        out = self.run_plan(
            "--author-model", "gpt-6.2-sol",
            "--author-model", "claude-sonnet-5-6",
            "--author-model", "glm-5.3",
            "--minor-author", "gpt-6.2-sol",
            "reviewer",
            roles=table,
            machine={"families": ["claude", "glm"]},
            quota_data=quota(codex=100, claude=10, zai=10),
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        [rev] = plan["workers"]
        self.assertEqual(rev["family"], "claude")
        self.assertEqual(rev["model"], "claude-opus-5-6")
        self.assertEqual(plan["reviewerFallback"]["family"], "claude")

        # When only a disallowed family has a reviewer, no reviewer is picked at all.
        out_none = self.run_plan(
            "--author-model", "gpt-6.2-sol",
            "--author-model", "claude-sonnet-5-6",
            "--minor-author", "gpt-6.2-sol",
            "reviewer",
            machine={"families": ["gemini"]},
            quota_data=quota(codex=100, claude=100, agy=10),
        )
        self.assertEqual(out_none.returncode, 0, out_none.stderr)
        plan_none = json.loads(out_none.stdout)
        self.assertEqual(plan_none["workers"], [])
        self.assertIsNone(plan_none["reviewerFallback"])

    def test_author_model_from_disallowed_family_is_still_recognized_from_global_table(self):
        out = self.run_plan(
            "--author-model", "gpt-6.2-sol", "reviewer",
            machine={"families": ["claude"]},
            quota_data=quota(codex=100, claude=50),
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual([(w["role"], w["model"], w["family"]) for w in plan["workers"]],
                         [("reviewer", "claude-opus-5-6", "claude")])

    # --- Interaction with global table families and project overrides ---

    def test_machine_list_is_cut_to_global_table_families(self):
        table = copy.deepcopy(GLOBAL)
        table["families"] = ["gpt", "claude"]
        out = self.run_plan(
            "implementer-hard", "scout",
            roles=table,
            machine={"families": ["claude", "glm"]},
            quota_data=quota(codex=100, claude=10, zai=100),
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual([(w["role"], w["model"]) for w in plan["workers"]],
                         [("implementer-hard", "claude-sonnet-5-6")])
        self.assertIn("families allowed: claude (this machine's list)", plan["notes"])
        self.assertIn("scout: no available candidate", plan["notes"])

    def test_project_override_cuts_machine_list_further_and_does_not_add_back_disallowed_family(self):
        # Project override cuts ["gpt", "claude"] down to ["claude"].
        out_cut = self.run_plan(
            "implementer-hard",
            machine={"families": ["gpt", "claude"]},
            override={"families": ["claude"]},
            quota_data=quota(codex=100, claude=10),
        )
        self.assertEqual(out_cut.returncode, 0, out_cut.stderr)
        plan_cut = json.loads(out_cut.stdout)
        self.assertEqual([(w["role"], w["model"]) for w in plan_cut["workers"]],
                         [("implementer-hard", "claude-sonnet-5-6")])
        self.assertIn("families allowed: claude (this machine's list and the project override)", plan_cut["notes"])

        # Project override naming gemini cannot add gemini back when machine allows only gpt and claude.
        out_no_add = self.run_plan(
            "implementer-hard", "scout",
            machine={"families": ["gpt", "claude"]},
            override={"families": ["gpt", "gemini"]},
            quota_data=quota(codex=10, claude=100, agy=100),
        )
        self.assertEqual(out_no_add.returncode, 0, out_no_add.stderr)
        plan_no_add = json.loads(out_no_add.stdout)
        self.assertEqual([(w["role"], w["model"]) for w in plan_no_add["workers"]],
                         [("implementer-hard", "gpt-6.2-sol")])
        self.assertIn("families allowed: gpt (this machine's list and the project override)", plan_no_add["notes"])
        self.assertIn("scout: no available candidate", plan_no_add["notes"])

    def test_project_role_entry_of_disallowed_family_is_not_planned_and_not_an_error(self):
        # Disallowed model listed first, allowed model second -> picks allowed model without error.
        out_fallback = self.run_plan(
            "scout",
            machine={"families": ["claude"]},
            override={"roles": {"scout": [
                {"model": "gpt-6.2-sol", "effort": "low"},
                {"model": "claude-sonnet-5-6", "effort": "low"},
            ]}},
            quota_data=quota(codex=100, claude=10),
        )
        self.assertEqual(out_fallback.returncode, 0, out_fallback.stderr)
        plan_fb = json.loads(out_fallback.stdout)
        self.assertEqual([(w["role"], w["model"]) for w in plan_fb["workers"]],
                         [("scout", "claude-sonnet-5-6")])

        # Only disallowed model listed in project role override -> exits 0, not planned.
        out_only = self.run_plan(
            "scout",
            machine={"families": ["claude"]},
            override={"roles": {"scout": [{"model": "gpt-6.2-sol", "effort": "low"}]}},
            quota_data=quota(codex=100, claude=10),
        )
        self.assertEqual(out_only.returncode, 0, out_only.stderr)
        plan_only = json.loads(out_only.stdout)
        self.assertEqual(plan_only["workers"], [])
        self.assertIn("scout: no available candidate", plan_only["notes"])

    # --- Notes: three forms in JSON and text, ordering after tier/review/tests, excluded family, single-family ---

    def test_families_allowed_note_in_three_forms_for_json_and_text(self):
        cases = [
            (
                "machine_only",
                {"families": ["gpt", "claude"]},
                None,
                "families allowed: claude, gpt (this machine's list)",
            ),
            (
                "machine_and_project",
                {"families": ["gpt", "claude"]},
                {"families": ["claude", "gemini"]},
                "families allowed: claude (this machine's list and the project override)",
            ),
            (
                "none_from_machine",
                {"families": ["grok"]},
                None,
                "families allowed: none (this machine's list)",
            ),
            (
                "none_from_intersection",
                {"families": ["claude"]},
                {"families": ["gpt"]},
                "families allowed: none (this machine's list and the project override)",
            ),
        ]
        for label, machine, override, expected_note in cases:
            with self.subTest(case=label):
                out_json = self.run_plan(
                    "implementer-hard",
                    machine=machine,
                    override=override,
                    quota_data=quota(codex=50, claude=50),
                    fmt="json",
                )
                self.assertEqual(out_json.returncode, 0, out_json.stderr)
                plan = json.loads(out_json.stdout)
                self.assertIn(expected_note, plan["notes"])

                out_text = self.run_plan(
                    "implementer-hard",
                    machine=machine,
                    override=override,
                    quota_data=quota(codex=50, claude=50),
                    fmt="text",
                )
                self.assertEqual(out_text.returncode, 0, out_text.stderr)
                self.assertIn(f"  Note: {expected_note}", out_text.stdout)

    def test_families_allowed_note_comes_after_tier_review_and_tests_notes(self):
        server = FakeJevServer()
        self.addCleanup(server.close)
        server.response_body = jev_answer(
            choice="rule_2",
            confidence=0.95,
            review=review_answer("rule_2", 0.95),
            tests=tests_answer("rule_2", 0.95),
        )
        self.write_key()
        task_file = self.write_task()
        expected = "families allowed: claude, gpt (this machine's list)"

        out_json = self.run_plan(
            "--task", str(task_file),
            roles=ROLES_WITH_TESTS,
            machine={"families": ["gpt", "claude"]},
            quota_data=quota(codex=80, claude=70, zai=90),
            fmt="json",
            env_extra={"CODING_RULES_TYPESAFE_URL": server.url},
        )
        self.assertEqual(out_json.returncode, 0, out_json.stderr)
        notes = json.loads(out_json.stdout)["notes"]
        self.assertIn(expected, notes)
        idx_tier = next(i for i, n in enumerate(notes) if n.startswith("tier: "))
        idx_review = next(i for i, n in enumerate(notes) if n.startswith("review: "))
        idx_tests = next(i for i, n in enumerate(notes) if n.startswith("tests: "))
        idx_families = notes.index(expected)
        self.assertGreater(idx_families, max(idx_tier, idx_review, idx_tests), notes)

        out_text = self.run_plan(
            "--task", str(task_file),
            roles=ROLES_WITH_TESTS,
            machine={"families": ["gpt", "claude"]},
            quota_data=quota(codex=80, claude=70, zai=90),
            fmt="text",
            env_extra={"CODING_RULES_TYPESAFE_URL": server.url},
        )
        self.assertEqual(out_text.returncode, 0, out_text.stderr)
        note_lines = [line.strip() for line in out_text.stdout.splitlines() if line.strip().startswith("Note: ")]
        self.assertIn(f"Note: {expected}", note_lines)
        t_tier = next(i for i, l in enumerate(note_lines) if l.startswith("Note: tier: "))
        t_review = next(i for i, l in enumerate(note_lines) if l.startswith("Note: review: "))
        t_tests = next(i for i, l in enumerate(note_lines) if l.startswith("Note: tests: "))
        t_families = note_lines.index(f"Note: {expected}")
        self.assertGreater(t_families, max(t_tier, t_review, t_tests), note_lines)

    def test_excluded_family_in_machine_list_stays_excluded_and_is_not_named(self):
        table = copy.deepcopy(GLOBAL)
        table["roles"]["scout"].insert(0, {"model": "grok-5", "family": "grok", "quota": "grok"})
        out = self.run_plan(
            "scout",
            roles=table,
            machine={"families": ["grok", "glm"]},
            quota_data=quota(grok=100, zai=5),
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual([w["model"] for w in plan["workers"]], ["glm-5.3-flash"])
        self.assertIn("families allowed: glm (this machine's list)", plan["notes"])
        self.assertFalse(any("grok" in n for n in plan["notes"]), plan["notes"])

    def test_one_family_allowed_uses_different_model_for_review_with_here_note(self):
        expected_note = "reviewer: no cross-family review, only claude is allowed here; claude-opus-5-6 reviews instead"

        # Single family via machine.json alone.
        out_machine = self.run_plan(
            "implementer-hard", "reviewer",
            machine={"families": ["claude"]},
            quota_data=quota(codex=90, claude=50),
        )
        self.assertEqual(out_machine.returncode, 0, out_machine.stderr)
        plan_m = json.loads(out_machine.stdout)
        roles_m = {w["role"]: w["model"] for w in plan_m["workers"]}
        self.assertEqual(roles_m, {"implementer-hard": "claude-sonnet-5-6", "reviewer": "claude-opus-5-6"})
        self.assertIn(expected_note, plan_m["notes"])
        self.assertIsNone(plan_m["reviewerFallback"])

        # Single family via intersection of machine.json and project override.
        out_both = self.run_plan(
            "implementer-hard", "reviewer",
            machine={"families": ["gpt", "claude"]},
            override={"families": ["claude"]},
            quota_data=quota(codex=90, claude=50),
        )
        self.assertEqual(out_both.returncode, 0, out_both.stderr)
        plan_b = json.loads(out_both.stdout)
        roles_b = {w["role"]: w["model"] for w in plan_b["workers"]}
        self.assertEqual(roles_b, {"implementer-hard": "claude-sonnet-5-6", "reviewer": "claude-opus-5-6"})
        self.assertIn(expected_note, plan_b["notes"])
        self.assertIsNone(plan_b["reviewerFallback"])

    # --- Wrong machine.json files (checked with no project override, and before Jev) ---

    def test_unreadable_and_dangling_symlink_machine_file_are_refused(self):
        # No project override exists in self.project.
        self.assertFalse(self.override_path.exists())
        self.write_file(self.machine_path, {"families": ["claude"]})
        os.chmod(self.machine_path, 0)
        try:
            out_unreadable = self.run_plan("scout")
        finally:
            os.chmod(self.machine_path, 0o600)
            self.machine_path.unlink()
        self.assert_refused(out_unreadable, "cannot be read")

        self.machine_path.parent.mkdir(parents=True, exist_ok=True)
        self.machine_path.symlink_to(self.root / "missing-machine.json")
        try:
            out_symlink = self.run_plan("scout")
        finally:
            self.machine_path.unlink()
        self.assert_refused(out_symlink, "cannot be read")

    def test_a_machine_file_or_project_override_in_a_closed_folder_is_refused(self):
        for path in (self.machine_path, self.override_path):
            with self.subTest(path=path.name):
                self.write_file(path, {"families": ["claude"]})
                os.chmod(path.parent, 0)
                try:
                    out = self.run_plan("scout")
                finally:
                    os.chmod(path.parent, 0o700)
                    path.unlink()
                self.assertEqual(out.returncode, 2, (out.stdout, out.stderr))
                self.assertEqual(out.stdout, "")
                self.assertIn(f"plan-workers: {path}: cannot be read", out.stderr)

    def test_an_excluded_family_in_the_list_does_not_count_for_the_one_family_reviewer(self):
        out = self.run_plan("--author-model", "claude-sonnet-5-6", "reviewer",
                            machine={"families": ["claude", "grok"]}, quota_data=quota(codex=90, claude=50))
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual([w["model"] for w in plan["workers"]], ["claude-opus-5-6"])
        self.assertIn("reviewer: no cross-family review, only claude is allowed here; claude-opus-5-6 reviews instead",
                      plan["notes"])

    def test_wrong_machine_file_shapes_and_values_are_refused_without_project_override(self):
        self.assertFalse(self.override_path.exists())
        cases = [
            ("invalid_json", "{not valid json", "JSON"),
            ("not_json", "not json", "JSON"),
            ("array", "[]", "object"),
            ("string", '"claude"', "object"),
            ("number", "42", "object"),
            ("null", "null", "object"),
            ("boolean", "true", "object"),
            ("duplicate_key", '{"families": ["claude"], "families": ["gpt"]}', "families"),
            ("missing_families", {}, "families"),
            ("extra_key", {"families": ["claude"], "limits": {}}, "limits"),
            ("misspelled_key", {"familys": ["claude"]}, "familys"),
            ("empty_list", {"families": []}, "families"),
            ("string_families", {"families": "claude"}, "families"),
            ("int_element", {"families": [123]}, "families"),
            ("null_element", {"families": [None]}, "families"),
            ("object_families", {"families": {}}, "families"),
            ("null_families", {"families": None}, "families"),
            ("unknown_family", {"families": ["anthropic"]}, "anthropic"),
        ]
        for label, bad, expected in cases:
            with self.subTest(case=label):
                out = self.run_plan("scout", machine=bad)
                self.assert_refused(out, expected)

    def test_wrong_machine_file_with_task_sends_no_request_to_jev_and_precedes_override(self):
        server = FakeJevServer()
        self.addCleanup(server.close)
        server.response_body = jev_answer(choice="rule_2", confidence=0.9)
        self.write_key()
        task_file = self.write_task()

        bad_files = [
            ("invalid_json", "{broken", "JSON"),
            ("missing_families", {}, "families"),
            ("extra_key", {"families": ["claude"], "roles": {}}, "roles"),
            ("empty_list", {"families": []}, "families"),
            ("unknown_family", {"families": ["anthropic"]}, "anthropic"),
        ]
        for label, bad, expected in bad_files:
            with self.subTest(case=label):
                out = self.run_plan(
                    "--task", str(task_file),
                    roles=ROLES_WITH_TIERS,
                    machine=bad,
                    quota_data=quota(codex=80, claude=70),
                    env_extra={"CODING_RULES_TYPESAFE_URL": server.url},
                )
                self.assert_refused(out, expected)

        # Also checked before a wrong project override.
        out_before_override = self.run_plan(
            "--task", str(task_file),
            roles=ROLES_WITH_TIERS,
            machine={"families": ["anthropic"]},
            override="{broken override",
            quota_data=quota(codex=80, claude=70),
            env_extra={"CODING_RULES_TYPESAFE_URL": server.url},
        )
        self.assert_refused(out_before_override, "anthropic")
        self.assertEqual(server.requests, [])

    # --- Without the file ---

    def test_without_machine_file_matches_fresh_home_and_keeps_project_only_note(self):
        fresh_home = self.root / "fresh-home"
        fresh_home.mkdir()

        for fmt in ("json", "text"):
            out_main = self.run_plan(
                "implementer-hard", "reviewer",
                quota_data=quota(codex=80, claude=50),
                fmt=fmt,
            )
            out_fresh = self.run_plan(
                "implementer-hard", "reviewer",
                quota_data=quota(codex=80, claude=50),
                fmt=fmt,
                home=fresh_home,
            )
            self.assertEqual(out_main.returncode, 0, out_main.stderr)
            self.assertEqual(out_fresh.returncode, 0, out_fresh.stderr)
            self.assertEqual(out_main.stdout, out_fresh.stdout)
            self.assertNotIn("families allowed:", out_main.stdout)

        # Single-family project override without machine.json keeps the existing "the project allows only" note.
        out_single = self.run_plan(
            "implementer-hard", "reviewer",
            override={"families": ["claude"]},
            quota_data=quota(codex=90, claude=50),
        )
        self.assertEqual(out_single.returncode, 0, out_single.stderr)
        plan_single = json.loads(out_single.stdout)
        self.assertIn(
            "reviewer: no cross-family review, the project allows only claude; claude-opus-5-6 reviews instead",
            plan_single["notes"],
        )
        self.assertFalse(any("families allowed:" in n for n in plan_single["notes"]), plan_single["notes"])

    # --- review-change --plan-only ---

    def make_repo_with_change(self):
        repo = self.root / "repo"
        repo.mkdir()
        subprocess.run([*GIT, "init", "-q", str(repo)], check=True)
        (repo / "app.py").write_text("x = 1\n")
        subprocess.run([*GIT, "-C", str(repo), "add", "."], check=True)
        subprocess.run([*GIT, "-C", str(repo), "commit", "-qm", "init"], check=True)
        (repo / "app.py").write_text("x = 2\n")
        return repo

    def run_review_plan_only(self, repo, *args, machine=None, quota_data=None):
        install_fake_skill(self.home)
        spec_path = self.root / "review-spec.md"
        spec_path.write_text("# Spec\nChange x to 2.\n", encoding="utf-8")
        table = copy.deepcopy(GLOBAL)
        table["limits"]["quotaFloor"] = 10
        roles_path = self.root / "review-roles.json"
        roles_path.write_text(json.dumps(table))
        quota_path = self.root / "review-quota.json"
        quota_path.write_text(json.dumps(quota_data or quota(codex=95, claude=20)))
        wrote_machine = False
        if machine is not None:
            self.write_file(self.machine_path, machine)
            wrote_machine = True
        env = {**os.environ, "HOME": str(self.home)}
        try:
            return subprocess.run(
                [
                    sys.executable,
                    str(REVIEW_SCRIPT),
                    "--roles", str(roles_path),
                    "--quota", str(quota_path),
                    "--spec", str(spec_path),
                    "--plan-only",
                    *args,
                ],
                cwd=repo,
                capture_output=True,
                text=True,
                env=env,
            )
        finally:
            if wrote_machine and os.path.lexists(self.machine_path):
                self.machine_path.unlink()

    def test_review_change_plan_only_picks_only_allowed_reviewer(self):
        repo = self.make_repo_with_change()
        out = self.run_review_plan_only(
            repo,
            "--author-model", "glm-5.3-flash",
            machine={"families": ["claude"]},
            quota_data=quota(codex=95, claude=20),
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual((plan["reviewer"]["model"], plan["reviewer"]["family"]), ("claude-opus-5-6", "claude"))
        self.assertIn("families allowed: claude (this machine's list)", plan["notes"])

        # Single allowed family that also wrote the change gets the "only <family> is allowed here" note.
        out_same = self.run_review_plan_only(
            repo,
            "--author-model", "claude-sonnet-5-6",
            machine={"families": ["claude"]},
            quota_data=quota(codex=95, claude=20),
        )
        self.assertEqual(out_same.returncode, 0, out_same.stderr)
        plan_same = json.loads(out_same.stdout)
        self.assertEqual(plan_same["reviewer"]["model"], "claude-opus-5-6")
        self.assertIn(
            "reviewer: no cross-family review, only claude is allowed here; claude-opus-5-6 reviews instead",
            plan_same["notes"],
        )

    def test_review_change_plan_only_exits_2_with_message_on_wrong_machine_file(self):
        repo = self.make_repo_with_change()
        for label, bad, expected in (
            ("not_json", "not json", "JSON"),
            ("unknown_family", {"families": ["anthropic"]}, "anthropic"),
        ):
            with self.subTest(case=label):
                out = self.run_review_plan_only(
                    repo,
                    "--author-model", "claude-opus-5-6",
                    machine=bad,
                )
                self.assert_refused(out, expected)


if __name__ == "__main__":
    unittest.main()
