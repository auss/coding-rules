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
from test_tier import FakeJevServer, ROLES_WITH_TIERS, jev_answer


class ProjectOverrideTests(unittest.TestCase):
    write_key = test_tier.TierTests.write_key
    write_task = test_tier.TierTests.write_task

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.project = self.root / "project"
        self.project.mkdir()
        self.override_path = self.project / ".agents" / "roles.json"

    def tearDown(self):
        if self.override_path.exists():
            os.chmod(self.override_path, 0o600)
        self.tmp.cleanup()

    def write_override(self, data):
        self.override_path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            self.override_path.write_text(data)
        else:
            self.override_path.write_text(json.dumps(data))
        return self.override_path

    def run_plan(self, *args, roles=GLOBAL, override=None, quota_data=None, env_extra=None):
        roles_path = self.root / "roles.json"
        roles_path.write_text(json.dumps(roles))
        if override is not None:
            self.write_override(override)
        cmd = [
            sys.executable,
            str(SCRIPT),
            "--roles",
            str(roles_path),
            "--project",
            str(self.project),
            "--format",
            "json",
        ]
        if quota_data is not None:
            q = self.root / "quota.json"
            q.write_text(json.dumps(quota_data))
            cmd += ["--quota", str(q)]
        else:
            cmd += ["--quota", "none"]
        env = {**os.environ, "HOME": str(self.home)}
        if env_extra:
            env.update(env_extra)
        return subprocess.run(cmd + list(args), capture_output=True, text=True, env=env)

    def assert_refused(self, out, *expected_substrings):
        self.assertEqual(out.returncode, 2, (out.stdout, out.stderr))
        self.assertEqual(out.stdout, "", out.stdout)
        self.assertIn(f"plan-workers: {self.override_path}:", out.stderr)
        for sub in expected_substrings:
            self.assertIn(sub, out.stderr)

    # --- Refusal 1: unreadable, invalid JSON, not an object, duplicate key ---

    def test_unreadable_override_file_is_refused(self):
        self.write_override({})
        os.chmod(self.override_path, 0)
        out = self.run_plan("scout")
        self.assert_refused(out)

    def test_dangling_symlink_override_is_refused(self):
        self.override_path.parent.mkdir(parents=True, exist_ok=True)
        self.override_path.symlink_to(self.root / "moved-away.json")
        out = self.run_plan("scout")
        self.assert_refused(out, "cannot be read")

    def test_invalid_json_override_is_refused(self):
        out = self.run_plan("scout", override="{not valid json")
        self.assert_refused(out)

    def test_non_object_override_is_refused(self):
        for raw in ("[]", '"claude"', "42", "null", "true"):
            with self.subTest(raw=raw):
                out = self.run_plan("scout", override=raw)
                self.assert_refused(out)

    def test_duplicate_key_at_any_level_is_refused(self):
        cases = [
            ("top_level", '{"families": ["claude"], "families": ["gpt"]}', "families"),
            ("limits", '{"limits": {"maxWorkers": 2, "maxWorkers": 3}}', "maxWorkers"),
            ("effortCaps", '{"limits": {"effortCaps": {"gpt-6.2-sol": "low", "gpt-6.2-sol": "medium"}}}', "gpt-6.2-sol"),
            ("roles", '{"roles": {"scout": [{"model": "gpt-6.2-sol"}], "scout": [{"model": "claude-sonnet-5-6"}]}}', "scout"),
            ("role_entry", '{"roles": {"scout": [{"model": "gpt-6.2-sol", "model": "claude-sonnet-5-6"}]}}', "model"),
        ]
        for label, raw, key in cases:
            with self.subTest(level=label):
                out = self.run_plan("scout", override=raw)
                self.assert_refused(out, key)

    # --- Refusal 2: unknown keys and global-table-only role entry keys ---

    def test_misspelled_familys_and_maxWorker_are_refused(self):
        out_familys = self.run_plan("scout", override={"familys": ["claude"]})
        self.assert_refused(out_familys, "familys")

        out_max_worker = self.run_plan("scout", override={"limits": {"maxWorker": 2}})
        self.assert_refused(out_max_worker, "maxWorker")

    def test_unknown_top_level_routes_and_role_entry_keys_are_refused(self):
        for key, value in (("routes", {"gpt": "codex"}), ("providers", {}), ("quotaSources", {})):
            with self.subTest(key=key):
                out = self.run_plan("scout", override={key: value})
                self.assert_refused(out, "unknown", key)

        for key, entry in (
            ("provider", {"model": "gpt-6.2-sol", "provider": "codex"}),
            ("scope", {"model": "gemini-3.8-flash", "scope": "gemini"}),
        ):
            with self.subTest(entry_key=key):
                out_entry = self.run_plan("scout", override={"roles": {"scout": [entry]}})
                self.assert_refused(out_entry, "unknown", key)

    def test_role_entry_global_metadata_keys_are_refused_with_global_table_message(self):
        cases = [
            ("family", {"model": "gpt-6.2-sol", "family": "gpt"}),
            ("quota", {"model": "gpt-6.2-sol", "quota": "codex"}),
            ("testsFirst", {"model": "gpt-6.2-sol", "testsFirst": False}),
        ]
        for key, entry in cases:
            with self.subTest(key=key):
                out = self.run_plan("scout", override={"roles": {"scout": [entry]}})
                self.assert_refused(out, key)
                self.assertIn("global", out.stderr.lower())

    def test_grok_5_labelled_as_family_claude_is_refused(self):
        override = {"roles": {"scout": [{"model": "grok-5", "family": "claude"}]}}
        out = self.run_plan("scout", override=override)
        self.assert_refused(out)
        self.assertTrue(
            "family" in out.stderr or "grok-5" in out.stderr,
            f"expected 'family' or 'grok-5' in stderr: {out.stderr}",
        )

    # --- Refusal 3: tierRules, reviewRules, testRules ---

    def test_rule_sections_in_override_are_refused(self):
        for key in ("tierRules", "reviewRules", "testRules"):
            with self.subTest(key=key):
                out = self.run_plan("scout", override={key: []})
                self.assert_refused(out, f"cannot change {key}")

    # --- Refusal 4: families and limits.excludeFamilies ---

    def test_invalid_families_is_refused(self):
        for bad in ([], "claude", [123], [None], {}, None):
            with self.subTest(families=bad):
                out = self.run_plan("scout", override={"families": bad})
                self.assert_refused(out, "families")

        out_unknown = self.run_plan("scout", override={"families": ["anthropic"]})
        self.assert_refused(out_unknown, "anthropic")

    def test_invalid_exclude_families_is_refused(self):
        for bad in ("grok", [123], [None], {}, None):
            with self.subTest(excludeFamilies=bad):
                out = self.run_plan("scout", override={"limits": {"excludeFamilies": bad}})
                self.assert_refused(out, "excludeFamilies")

        out_unknown = self.run_plan("scout", override={"limits": {"excludeFamilies": ["unknownfam"]}})
        self.assert_refused(out_unknown, "unknownfam")

    # --- Refusal 5: roles shape and unknown roles ---

    def test_invalid_roles_shape_and_unknown_role_are_refused(self):
        for bad in ([], "scout", 42, None):
            with self.subTest(roles=bad):
                out = self.run_plan("scout", override={"roles": bad})
                self.assert_refused(out, "roles")

        out_unknown = self.run_plan("scout", override={"roles": {"wizard": [{"model": "gpt-6.2-sol"}]}})
        self.assert_refused(out_unknown, "wizard")

        for label, bad_role in (
            ("empty_list", []),
            ("not_a_list", {"model": "gpt-6.2-sol"}),
            ("non_object_entry", ["gpt-6.2-sol"]),
        ):
            with self.subTest(bad_role=label):
                out = self.run_plan("scout", override={"roles": {"scout": bad_role}})
                self.assert_refused(out, "scout")

    # --- Refusal 6: missing model or model not in any global role ---

    def test_role_entry_without_model_or_unknown_model_is_refused(self):
        for label, entry in (
            ("missing_model", {"effort": "low"}),
            ("non_string_model", {"model": 123}),
            ("empty_model", {"model": ""}),
        ):
            with self.subTest(case=label):
                out = self.run_plan("scout", override={"roles": {"scout": [entry]}})
                self.assert_refused(out, "model")

        out_unknown = self.run_plan("scout", override={"roles": {"scout": [{"model": "made-up-model-9"}]}})
        self.assert_refused(out_unknown, "made-up-model-9")

    # --- Refusal 7: role entry whose model belongs to a globally excluded family ---

    def test_role_entry_with_globally_excluded_family_model_is_refused(self):
        table = copy.deepcopy(GLOBAL)
        table["roles"]["scout"].append({"model": "grok-5", "family": "grok", "quota": "grok"})
        out = self.run_plan("scout", roles=table, override={"roles": {"scout": [{"model": "grok-5"}]}})
        self.assert_refused(out, "cannot relax")
        self.assertTrue(
            "grok-5" in out.stderr or "grok" in out.stderr,
            f"expected 'grok-5' or 'grok' in stderr: {out.stderr}",
        )

    # --- Refusal 8: invalid effort or effort cap ---

    def test_invalid_effort_or_effort_cap_is_refused(self):
        out_effort = self.run_plan("scout", override={"roles": {"scout": [{"model": "claude-sonnet-5-6", "effort": "turbo"}]}})
        self.assert_refused(out_effort, "turbo")

        out_non_str = self.run_plan("scout", override={"roles": {"scout": [{"model": "claude-sonnet-5-6", "effort": 3}]}})
        self.assert_refused(out_non_str, "effort")

        out_null = self.run_plan("scout", override={"roles": {"scout": [{"model": "gpt-6.2-sol", "effort": None}]}})
        self.assert_refused(out_null, "effort null")

        out_cap = self.run_plan("scout", override={"limits": {"effortCaps": {"gpt-6.2-sol": "ultra"}}})
        self.assert_refused(out_cap, "ultra")

    # --- Refusal 9: relaxing limits ---

    def test_relaxing_max_workers_or_quota_floor_is_refused(self):
        out_workers = self.run_plan("scout", override={"limits": {"maxWorkers": 5}})
        self.assert_refused(out_workers, "cannot relax maxWorkers")

        table = copy.deepcopy(GLOBAL)
        table["limits"]["quotaFloor"] = 10
        out_floor = self.run_plan("scout", roles=table, override={"limits": {"quotaFloor": 5}})
        self.assert_refused(out_floor, "cannot relax quotaFloor")

    def test_relaxing_effort_caps_exact_and_substring_is_refused(self):
        # Exact cap key above global cap (gpt-6.2-sol global cap is medium).
        out_exact = self.run_plan("scout", override={"limits": {"effortCaps": {"gpt-6.2-sol": "high"}}})
        self.assert_refused(out_exact, "cannot relax effortCaps", "gpt-6.2-sol")

        # Narrower key matching a model already capped by a broader global key (glm-5.3 -> high).
        out_narrow = self.run_plan("scout", override={"limits": {"effortCaps": {"glm-5.3-flash": "max"}}})
        self.assert_refused(out_narrow, "cannot relax effortCaps", "glm-5.3-flash")

        # Broader key matching a global model capped more strictly (gpt-6.3-astra -> low).
        table = copy.deepcopy(GLOBAL)
        table["roles"]["reviewer"].append({"model": "gpt-6.3-astra", "effort": "low", "family": "gpt", "quota": "codex"})
        out_broad = self.run_plan("scout", roles=table, override={"limits": {"effortCaps": {"gpt-6.3": "medium"}}})
        self.assert_refused(out_broad, "cannot relax effortCaps", "gpt-6.3")

    def test_role_entry_effort_above_global_or_project_cap_is_refused(self):
        # Above global cap (gpt-6.2-sol capped at medium).
        out_global = self.run_plan("scout", override={"roles": {"scout": [{"model": "gpt-6.2-sol", "effort": "high"}]}})
        self.assert_refused(out_global, "cannot relax effortCaps", "gpt-6.2-sol")

        # Above the project's own tighter cap (claude-sonnet-5-6 capped at low by project).
        out_project = self.run_plan(
            "scout",
            override={
                "limits": {"effortCaps": {"claude-sonnet-5-6": "low"}},
                "roles": {"scout": [{"model": "claude-sonnet-5-6", "effort": "medium"}]},
            },
        )
        self.assert_refused(out_project, "cannot relax effortCaps", "claude-sonnet-5-6")

    # --- Refusal 10: bad types/ranges for limits and unmatched effortCaps key ---

    def test_invalid_limit_types_ranges_and_unmatched_effort_cap_key_are_refused(self):
        out_limits = self.run_plan("scout", override={"limits": []})
        self.assert_refused(out_limits, "limits")

        for bad_workers in (0, -1, 1.5, True, False, "2", None):
            with self.subTest(maxWorkers=bad_workers):
                out = self.run_plan("scout", override={"limits": {"maxWorkers": bad_workers}})
                self.assert_refused(out, "maxWorkers")

        for bad_floor in (-1, 101, True, False, "10", None):
            with self.subTest(quotaFloor=bad_floor):
                out = self.run_plan("scout", override={"limits": {"quotaFloor": bad_floor}})
                self.assert_refused(out, "quotaFloor")

        for bad_caps in ([], "low", None, 5):
            with self.subTest(effortCaps=bad_caps):
                out = self.run_plan("scout", override={"limits": {"effortCaps": bad_caps}})
                self.assert_refused(out, "effortCaps")

        out_unmatched = self.run_plan("scout", override={"limits": {"effortCaps": {"nonexistent-model": "low"}}})
        self.assert_refused(out_unmatched, "nonexistent-model")

    def test_an_empty_effort_cap_key_is_refused_instead_of_capping_every_model(self):
        for key in ("", "  "):
            with self.subTest(key=key):
                out = self.run_plan("scout", override={"limits": {"effortCaps": {key: "low"}}})
                self.assert_refused(out, "limits.effortCaps", "empty")

    # --- Real case: composer-2.5 listed without testsFirst ---

    def test_composer_2_5_listed_without_tests_first_inherits_tests_first_and_plans_test_writer(self):
        table = copy.deepcopy(GLOBAL)
        table["routes"]["cursor"] = "cursor-agent"
        table["roles"]["implementer-routine"] = [
            {"model": "claude-sonnet-5-6", "effort": "low", "family": "claude", "quota": "claude"},
            {"model": "composer-2.5", "family": "cursor", "quota": "cursor", "testsFirst": True},
        ]
        override = {"roles": {"implementer-routine": [{"model": "composer-2.5"}]}}
        out = self.run_plan(
            "implementer-routine",
            roles=table,
            override=override,
            quota_data=quota(cursor=90, codex=50, claude=40),
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual([w["role"] for w in plan["workers"]], ["test-writer", "implementer-routine"])
        impl = plan["workers"][1]
        self.assertEqual((impl["model"], impl["family"], impl["effort"], impl["route"]), ("composer-2.5", "cursor", None, "cursor-agent"))
        self.assertTrue(any("tests first" in n for n in plan["notes"]), plan["notes"])

    # --- Real case: capped model listed without effort ---

    def test_capped_model_without_effort_is_planned_at_cap_and_uncapped_keeps_null(self):
        # Override lists a capped model without effort (gpt-6.2-sol has global cap medium).
        out_override = self.run_plan("scout", override={"roles": {"scout": [{"model": "gpt-6.2-sol"}]}})
        self.assertEqual(out_override.returncode, 0, out_override.stderr)
        plan_override = json.loads(out_override.stdout)
        [w] = plan_override["workers"]
        self.assertEqual((w["model"], w["effort"]), ("gpt-6.2-sol", "medium"))
        self.assertIn("scout: gpt-6.2-sol has no effort, so the medium cap is used", plan_override["notes"])

        # Global candidate without effort also gets its cap (glm-5.3-flash matches glm-5.3 -> high).
        self.override_path.unlink()
        out_global = self.run_plan("scout", quota_data=quota(zai=90, agy={"gemini_weekly": 10}))
        self.assertEqual(out_global.returncode, 0, out_global.stderr)
        plan_global = json.loads(out_global.stdout)
        [wg] = plan_global["workers"]
        self.assertEqual((wg["model"], wg["effort"]), ("glm-5.3-flash", "high"))
        self.assertIn("scout: glm-5.3-flash has no effort, so the high cap is used", plan_global["notes"])

        # Uncapped model without effort keeps null and adds no cap note.
        out_uncapped = self.run_plan("scout", override={"roles": {"scout": [{"model": "claude-sonnet-5-6"}]}})
        self.assertEqual(out_uncapped.returncode, 0, out_uncapped.stderr)
        plan_uncapped = json.loads(out_uncapped.stdout)
        [wu] = plan_uncapped["workers"]
        self.assertEqual((wu["model"], wu["effort"]), ("claude-sonnet-5-6", None))
        self.assertFalse(any("has no effort" in n for n in plan_uncapped["notes"]), plan_uncapped["notes"])

    # --- Valid cases ---

    def test_empty_override_is_valid_and_keeps_global_plan(self):
        base = self.run_plan("implementer-hard", "reviewer", quota_data=quota(codex=80, claude=50))
        self.assertEqual(base.returncode, 0, base.stderr)
        with_empty = self.run_plan("implementer-hard", "reviewer", override={}, quota_data=quota(codex=80, claude=50))
        self.assertEqual(with_empty.returncode, 0, with_empty.stderr)
        self.assertEqual(json.loads(with_empty.stdout), json.loads(base.stdout))

    def test_metadata_comes_from_same_role_first_then_other_roles(self):
        table = copy.deepcopy(GLOBAL)
        table["roles"]["implementer-routine"] = [
            {"model": "gemini-3.8-flash", "effort": "low", "family": "gemini", "quota": "agy-alt", "testsFirst": True},
        ]
        # Same role first: overriding scout picks scout's metadata (quota agy), not implementer-routine's.
        out_same = self.run_plan(
            "scout",
            roles=table,
            override={"roles": {"scout": [{"model": "gemini-3.8-flash", "effort": "low"}]}},
            quota_data=quota(agy={"gemini_weekly": 15, "claude_gpt_weekly": 90}, **{"agy-alt": 88}),
        )
        self.assertEqual(out_same.returncode, 0, out_same.stderr)
        [ws] = json.loads(out_same.stdout)["workers"]
        self.assertEqual((ws["model"], ws["family"], ws["quotaRemaining"]), ("gemini-3.8-flash", "gemini", 15))

        # Other roles fallback: gemini-3.8-flash is not in implementer-hard, so it inherits from other roles,
        # and testsFirst is True because implementer-routine has testsFirst: True.
        out_other = self.run_plan(
            "implementer-hard",
            roles=table,
            override={"roles": {"implementer-hard": [{"model": "gemini-3.8-flash", "effort": "low"}]}},
            quota_data=quota(agy={"gemini_weekly": 15, "claude_gpt_weekly": 90}, codex=70, claude=60),
        )
        self.assertEqual(out_other.returncode, 0, out_other.stderr)
        plan_other = json.loads(out_other.stdout)
        self.assertEqual([w["role"] for w in plan_other["workers"]], ["test-writer", "implementer-hard"])
        self.assertEqual(plan_other["workers"][1]["family"], "gemini")

    def test_tightened_limits_and_families_intersection_apply(self):
        table = copy.deepcopy(GLOBAL)
        table["limits"]["quotaFloor"] = 10
        table["families"] = ["gpt", "claude", "gemini"]
        override = {
            "families": ["gpt", "claude"],
            "limits": {
                "maxWorkers": 1,
                "quotaFloor": 60,
                "excludeFamilies": ["claude"],
                "effortCaps": {"gpt-6.2-sol": "low"},
            },
        }
        out = self.run_plan(
            "implementer-hard",
            "scout",
            roles=table,
            override=override,
            quota_data=quota(codex=50, claude=90, agy=95),
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        # Global implementer-hard gpt-6.2-sol has effort medium, lowered to project's low cap with a note (not refused).
        self.assertEqual(len(plan["workers"]), 1)
        [w] = plan["workers"]
        self.assertEqual((w["role"], w["model"], w["effort"]), ("implementer-hard", "gpt-6.2-sol", "low"))
        self.assertFalse(w["capacityCheck"]["passed"])
        self.assertTrue(any("effort lowered from medium to the low cap" in n for n in plan["notes"]), plan["notes"])

        # Tighter maxWorkers flags exceeding the project's limit of 1.
        out_two = self.run_plan(
            "implementer-hard",
            "reviewer",
            roles=table,
            override={"limits": {"maxWorkers": 1}},
            quota_data=quota(codex=80, claude=80),
        )
        self.assertEqual(out_two.returncode, 0, out_two.stderr)
        self.assertTrue(json.loads(out_two.stdout)["exceedsMaxWorkers"])

    def test_globally_excluded_family_listed_in_families_stays_excluded(self):
        table = copy.deepcopy(GLOBAL)
        table["roles"]["scout"].insert(0, {"model": "grok-5", "family": "grok", "quota": "grok"})
        out = self.run_plan(
            "scout",
            roles=table,
            override={"families": ["grok", "glm"]},
            quota_data=quota(grok=100, zai=10),
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual([w["model"] for w in plan["workers"]], ["glm-5.3-flash"])

    def test_author_model_from_replaced_role_is_still_recognized_from_global_table(self):
        # gemini-3.8-flash is listed only under scout in GLOBAL.
        override = {"roles": {"scout": [{"model": "claude-sonnet-5-6", "effort": "low"}]}}
        out = self.run_plan("--author-model", "gemini-3.8-flash", "reviewer", override=override)
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual(len(plan["workers"]), 1)
        self.assertNotEqual(plan["workers"][0]["family"], "gemini")

    # --- With --task, a wrong override sends no request to Jev ---

    def test_wrong_override_with_task_sends_no_request_to_jev(self):
        server = FakeJevServer()
        self.addCleanup(server.close)
        server.response_body = jev_answer(choice="rule_2", confidence=0.9)
        self.write_key()
        task_file = self.write_task()

        bad_overrides = [
            ("misspelled_key", {"limits": {"maxWorker": 2}}, "maxWorker"),
            ("unknown_model", {"roles": {"scout": [{"model": "made-up-model"}]}}, "made-up-model"),
            ("invalid_json", "{broken", ""),
            ("tier_rules", {"tierRules": []}, "cannot change tierRules"),
        ]
        for label, bad, token in bad_overrides:
            with self.subTest(case=label):
                out = self.run_plan(
                    "--task",
                    str(task_file),
                    roles=ROLES_WITH_TIERS,
                    override=bad,
                    quota_data=quota(codex=80, claude=70),
                    env_extra={"CODING_RULES_TYPESAFE_URL": server.url},
                )
                expected = (token,) if token else ()
                self.assert_refused(out, *expected)
        self.assertEqual(server.requests, [])


if __name__ == "__main__":
    unittest.main()
