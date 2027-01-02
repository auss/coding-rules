import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_launch_worker import isolated_path

SCRIPT = Path(__file__).resolve().parent.parent / "skills/multi-llm-default/scripts/plan-workers"

GLOBAL = {
    "limits": {
        "maxWorkers": 4,
        "excludeFamilies": ["grok"],
        "effortCaps": {"claude-opus-5-6": "medium", "gpt-6.2-sol": "medium", "gpt-6.3-astra": "low", "glm-5.3": "high"},
    },
    "providers": {
        "agy": {
            "t3": "antigravity",
            "limits": [
                {"names": ["gemini_5h"], "models": ["gemini"], "hours": 5},
                {"names": ["gemini_weekly"], "models": ["gemini"], "hours": 168},
                {"names": ["claude_gpt_5h"], "models": ["claude", "gpt"], "hours": 5},
                {"names": ["claude_gpt_weekly"], "models": ["claude", "gpt"], "hours": 168},
            ],
        },
    },
    "routes": {"gpt": "codex", "claude": "claude", "gemini": "agy", "glm": "opencode"},
    "roles": {
        "reviewer": [
            {"model": "gpt-6.2-sol", "effort": "low", "family": "gpt", "quota": "codex"},
            {"model": "claude-opus-5-6", "effort": "medium", "family": "claude", "quota": "claude"},
        ],
        "implementer-hard": [
            {"model": "gpt-6.2-sol", "effort": "medium", "family": "gpt", "quota": "codex"},
            {"model": "claude-sonnet-5-6", "effort": "medium", "family": "claude", "quota": "claude"},
        ],
        "test-writer": [
            {"model": "gpt-6-luna", "effort": "medium", "family": "gpt", "quota": "codex"},
            {"model": "claude-sonnet-5-6", "effort": "medium", "family": "claude", "quota": "claude"},
        ],
        "scout": [
            {"model": "gemini-3.8-flash", "effort": "low", "family": "gemini", "quota": "agy"},
            {"model": "glm-5.3-flash", "family": "glm", "quota": "zai"},
        ],
    },
}


def quota(**remaining):
    providers = []
    for name, pct in remaining.items():
        limits = ([{"name": k, "left": v} for k, v in pct.items()]
                  if isinstance(pct, dict) else [{"name": "weekly", "left": pct}])
        providers.append({"provider": name, "limits": limits})
    return {"providers": providers}


class PlanWorkers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "test-home"
        self.home.mkdir()
        self.project = self.root / "project"
        self.project.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def plan(self, *args, roles=GLOBAL, override=None, quota_data=None):
        roles_path = self.root / "roles.json"
        roles_path.write_text(json.dumps(roles))
        if override is not None:
            (self.project / ".agents").mkdir(exist_ok=True)
            (self.project / ".agents/roles.json").write_text(json.dumps(override))
        cmd = [sys.executable, str(SCRIPT), "--roles", str(roles_path), "--project", str(self.project), "--format", "json"]
        if quota_data is not None:
            q = self.root / "quota.json"
            q.write_text(json.dumps(quota_data))
            cmd += ["--quota", str(q)]
        else:
            cmd += ["--quota", "none"]
        out = subprocess.run(cmd + list(args), capture_output=True, text=True,
                             env={**os.environ, "HOME": str(self.home)})
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout if "text" in args else json.loads(out.stdout)

    def test_reviewer_for_claude_authored_change_comes_from_another_family(self):
        plan = self.plan("--author-model", "claude-opus-5-6", "--author-family", "claude", "reviewer",
                         quota_data=quota(codex=10, claude=90))
        [w] = plan["workers"]
        self.assertEqual((w["role"], w["model"], w["effort"], w["route"]), ("reviewer", "gpt-6.2-sol", "low", "codex"))

    def run_raw(self, *args, roles=GLOBAL, override=None, quota_data=None):
        roles_path = self.root / "roles.json"
        roles_path.write_text(json.dumps(roles))
        if override is not None:
            (self.project / ".agents").mkdir(exist_ok=True)
            (self.project / ".agents/roles.json").write_text(json.dumps(override))
        cmd = [sys.executable, str(SCRIPT), "--roles", str(roles_path), "--project", str(self.project)]
        if quota_data is not None:
            q = self.root / "quota.json"
            q.write_text(json.dumps(quota_data))
            cmd += ["--quota", str(q)]
        else:
            cmd += ["--quota", "none"]
        return subprocess.run(cmd + list(args), capture_output=True, text=True,
                              env={**os.environ, "HOME": str(self.home)})

    def test_an_author_family_missing_from_the_table_is_rejected(self):
        out = self.run_raw("--author-model", "claude-opus-5-6", "--author-family", "anthropic", "reviewer")
        self.assertEqual(out.returncode, 2)
        self.assertIn("anthropic", out.stderr)
        self.assertIn("claude", out.stderr)

    def test_author_family_is_taken_from_the_table_when_omitted(self):
        plan = self.plan("--author-model", "gpt-6.2-sol", "reviewer")
        self.assertNotEqual(plan["workers"][0]["family"], "gpt")

    def test_an_unknown_author_model_needs_a_family(self):
        out = self.run_raw("--author-model", "some-new-model", "reviewer")
        self.assertEqual(out.returncode, 2)
        self.assertIn("--author-family", out.stderr)

    def test_an_author_family_without_an_author_model_is_rejected(self):
        out = self.run_raw("--author-family", "gpt", "reviewer")
        self.assertEqual(out.returncode, 2)
        self.assertIn("--author-model", out.stderr)

    def test_an_author_family_that_contradicts_the_table_is_rejected(self):
        out = self.run_raw("--author-model", "gpt-6.2-sol", "--author-family", "claude", "reviewer")
        self.assertEqual(out.returncode, 2)
        self.assertIn("gpt", out.stderr)

    def test_a_model_listed_under_two_families_needs_an_explicit_family(self):
        table = json.loads(json.dumps(GLOBAL))
        table["roles"]["scout"] = [{"model": "gpt-6.2-sol", "family": "claude", "quota": "claude"}]
        out = self.run_raw("--author-model", "gpt-6.2-sol", "reviewer", roles=table)
        self.assertEqual(out.returncode, 2)
        self.assertIn("--author-family", out.stderr)

    def floored(self, floor=10):
        table = json.loads(json.dumps(GLOBAL))
        table["limits"]["quotaFloor"] = floor
        return table

    def test_a_candidate_below_the_quota_floor_is_flagged_when_nothing_better_exists(self):
        plan = self.plan("--author-model", "glm-5.3-flash", "reviewer", roles=self.floored(),
                         quota_data=quota(codex=9, claude=5))
        [w] = plan["workers"]
        self.assertEqual(w["model"], "gpt-6.2-sol")
        self.assertEqual(w["capacityCheck"], {
            "passed": False,
            "failed": [{"limit": "weekly", "left": 9, "reason": "below_quota_floor"}],
        })
        self.assertNotIn("belowQuotaFloor", w)
        self.assertTrue(any("quota floor" in n and "ask the owner before using it" in n for n in plan["notes"]))

    def test_an_unmeasured_candidate_beats_one_below_the_quota_floor(self):
        plan = self.plan("scout", roles=self.floored(), quota_data=quota(agy={"gemini_weekly": 5}))
        [w] = plan["workers"]
        self.assertEqual((w["model"], w["capacityCheck"]), ("glm-5.3-flash", None))

    def test_a_candidate_above_the_quota_floor_is_not_flagged(self):
        plan = self.plan("--author-model", "glm-5.3-flash", "reviewer", roles=self.floored(),
                         quota_data=quota(codex=50, claude=5))
        self.assertEqual(plan["workers"][0]["capacityCheck"], {"passed": True, "failed": []})

    def test_a_project_may_raise_the_quota_floor_but_not_lower_it(self):
        raised = self.plan("--author-model", "glm-5.3-flash", "reviewer", roles=self.floored(),
                           override={"limits": {"quotaFloor": 60}}, quota_data=quota(codex=50, claude=5))
        self.assertFalse(raised["workers"][0]["capacityCheck"]["passed"])
        lowered = self.run_raw("--author-model", "glm-5.3-flash", "reviewer", roles=self.floored(),
                               override={"limits": {"quotaFloor": 5}}, quota_data=quota(codex=9, claude=5))
        self.assertEqual(lowered.returncode, 2, (lowered.stdout, lowered.stderr))
        self.assertEqual(lowered.stdout, "")
        self.assertIn(str(self.project / ".agents/roles.json"), lowered.stderr)
        self.assertIn("cannot relax quotaFloor", lowered.stderr)

    def test_multi_family_authors_fall_back_to_a_non_author_model_in_the_minor_family(self):
        plan = self.plan("--author-model", "gpt-6.2-sol", "--author-model", "claude-sonnet-5-6",
                         "--minor-author", "claude-sonnet-5-6", "reviewer")
        [w] = plan["workers"]
        self.assertEqual((w["role"], w["model"], w["family"]), ("reviewer", "claude-opus-5-6", "claude"))
        self.assertEqual(plan["reviewerFallback"]["family"], "claude")
        self.assertTrue(any(n.startswith("reviewer: same-family fallback") for n in plan["notes"]), plan["notes"])

    def test_author_family_is_ambiguous_with_several_author_models(self):
        out = self.run_raw("--author-model", "gpt-6.2-sol", "--author-model", "glm-5.3-flash",
                           "--author-family", "gpt", "reviewer")
        self.assertEqual(out.returncode, 2)
        self.assertEqual(out.stdout, "")
        self.assertIn("exactly one --author-model", out.stderr)
        self.assertIn("MODEL=FAMILY", out.stderr)

    def with_extra_reviewers(self):
        table = json.loads(json.dumps(GLOBAL))
        table["roles"]["reviewer"] += [
            {"model": "glm-5.3", "effort": "high", "family": "glm", "quota": "zai"},
            {"model": "gemini-3.8-pro", "effort": "low", "family": "gemini", "quota": "agy"},
        ]
        return table

    def test_unlisted_author_with_two_listed_authors_picks_other_family_reviewer(self):
        plan = self.plan(
            "--author-model", "gpt-6.3-astra", "--author-family", "gpt-6.3-astra=gpt",
            "--author-model", "claude-opus-5-6", "--author-model", "glm-5.3-flash",
            "reviewer", roles=self.with_extra_reviewers(),
        )
        [w] = plan["workers"]
        self.assertEqual((w["role"], w["family"]), ("reviewer", "gemini"))
        self.assertIsNone(plan["reviewerFallback"])

    def test_two_unlisted_authors_of_different_families_pick_other_family_reviewer(self):
        plan = self.plan(
            "--author-model", "gpt-6.3-astra", "--author-family", "gpt-6.3-astra=gpt",
            "--author-model", "claude-opus-5-7", "--author-family", "claude-opus-5-7=claude",
            "reviewer", roles=self.with_extra_reviewers(),
        )
        [w] = plan["workers"]
        self.assertEqual(w["role"], "reviewer")
        self.assertNotIn(w["family"], {"gpt", "claude"})
        self.assertIsNone(plan["reviewerFallback"])

    def test_invalid_author_family_options_are_refused(self):
        cases = [
            ("unknown_family",
             ["--author-model", "gpt-6.3-astra", "--author-model", "claude-opus-5-6",
              "--author-family", "gpt-6.3-astra=anthropic"],
             "anthropic"),
            ("contradicts_table",
             ["--author-model", "gpt-6.2-sol", "--author-model", "claude-opus-5-6",
              "--author-family", "gpt-6.2-sol=claude"],
             "claude"),
            ("model_not_an_author",
             ["--author-model", "gpt-6.2-sol", "--author-model", "claude-opus-5-6",
              "--author-family", "ghost-model=gpt"],
             "ghost-model"),
            ("empty_model",
             ["--author-model", "gpt-6.3-astra", "--author-model", "claude-opus-5-6",
              "--author-family", "=gpt"],
             "=gpt"),
            ("empty_family",
             ["--author-model", "gpt-6.3-astra", "--author-model", "claude-opus-5-6",
              "--author-family", "gpt-6.3-astra="],
             "gpt-6.3-astra="),
            ("conflicting_families_for_one_model",
             ["--author-model", "gpt-6.3-astra", "--author-model", "claude-opus-5-6",
              "--author-family", "gpt-6.3-astra=gpt", "--author-family", "gpt-6.3-astra=claude"],
             "gpt-6.3-astra"),
            ("bare_family_with_several_authors",
             ["--author-model", "gpt-6.2-sol", "--author-model", "glm-5.3-flash",
              "--author-family", "gpt"],
             "gpt"),
        ]
        for label, args, offending in cases:
            with self.subTest(label=label):
                out = self.run_raw(*args, "reviewer")
                self.assertEqual(out.returncode, 2, out.stderr)
                self.assertEqual(out.stdout, "")
                self.assertIn(offending, out.stderr)

    def test_unlisted_or_ambiguous_author_message_shows_model_equals_flag(self):
        unlisted = self.run_raw("--author-model", "gpt-6.3-astra", "--author-model", "claude-opus-5-6", "reviewer")
        self.assertEqual(unlisted.returncode, 2)
        self.assertEqual(unlisted.stdout, "")
        self.assertIn("--author-family gpt-6.3-astra=", unlisted.stderr)
        self.assertIn("gpt", unlisted.stderr)

        table = json.loads(json.dumps(GLOBAL))
        table["roles"]["scout"] = [{"model": "gpt-6.2-sol", "family": "claude", "quota": "claude"}]
        ambiguous = self.run_raw("--author-model", "gpt-6.2-sol", "reviewer", roles=table)
        self.assertEqual(ambiguous.returncode, 2)
        self.assertEqual(ambiguous.stdout, "")
        self.assertIn("--author-family gpt-6.2-sol=", ambiguous.stderr)

    def test_reviewer_differs_from_the_family_of_the_planned_implementer(self):
        plan = self.plan("implementer-hard", "reviewer", quota_data=quota(codex=10, claude=90))
        roles = {w["role"]: (w["model"], w["family"]) for w in plan["workers"]}
        self.assertEqual(roles["implementer-hard"], ("claude-sonnet-5-6", "claude"))
        self.assertEqual(roles["reviewer"], ("gpt-6.2-sol", "gpt"))

    def test_test_writer_differs_from_the_implementer_family(self):
        plan = self.plan("test-writer", "implementer-hard", quota_data=quota(codex=90, claude=10))
        roles = {w["role"]: w["family"] for w in plan["workers"]}
        self.assertEqual(roles, {"implementer-hard": "gpt", "test-writer": "claude"})

    def test_project_override_replaces_one_role_and_keeps_the_rest(self):
        override = {"roles": {"scout": [{"model": "claude-sonnet-5-6", "effort": "low"}]}}
        plan = self.plan("scout", "implementer-hard", override=override, quota_data=quota(codex=90, claude=10, agy=100))
        roles = {w["role"]: w["model"] for w in plan["workers"]}
        self.assertEqual(roles, {"scout": "claude-sonnet-5-6", "implementer-hard": "gpt-6.2-sol"})

    def test_single_family_project_reviews_with_another_model_and_says_so(self):
        plan = self.plan("implementer-hard", "reviewer", override={"families": ["claude"]},
                         quota_data=quota(codex=90, claude=50))
        roles = {w["role"]: w["model"] for w in plan["workers"]}
        self.assertEqual(roles, {"implementer-hard": "claude-sonnet-5-6", "reviewer": "claude-opus-5-6"})
        self.assertTrue(any("no cross-family review" in n for n in plan["notes"]), plan["notes"])
        self.assertIsNone(plan["reviewerFallback"])

    def test_override_cannot_raise_an_effort_cap(self):
        override = {"limits": {"effortCaps": {"gpt-6.2-sol": "max"}}}
        out = self.run_raw("scout", override=override, quota_data=quota(codex=90))
        self.assertEqual(out.returncode, 2, (out.stdout, out.stderr))
        self.assertEqual(out.stdout, "")
        self.assertIn(str(self.project / ".agents/roles.json"), out.stderr)
        self.assertIn("cannot relax effortCaps", out.stderr)
        self.assertIn("gpt-6.2-sol", out.stderr)

    def test_excluded_family_stays_excluded_even_when_a_project_lists_it(self):
        table = json.loads(json.dumps(GLOBAL))
        table["roles"]["scout"].insert(0, {"model": "grok-4.7", "family": "grok", "quota": "grok"})
        override = {"limits": {"excludeFamilies": []}, "families": ["grok", "glm"]}
        plan = self.plan("scout", roles=table, override=override, quota_data=quota(grok=100, zai=5))
        self.assertEqual([w["model"] for w in plan["workers"]], ["glm-5.3-flash"])

    def test_more_workers_than_the_limit_needs_explicit_approval(self):
        plan = self.plan("implementer-hard", "test-writer", "scout", "scout", "reviewer", quota_data=quota(codex=50, claude=50, agy=50, zai=50))
        self.assertEqual(len(plan["workers"]), 5)
        self.assertTrue(plan["exceedsMaxWorkers"])
        within = self.plan("implementer-hard", "reviewer", quota_data=quota(codex=50, claude=50))
        self.assertFalse(within["exceedsMaxWorkers"])

    def test_text_format_is_the_launch_plan_the_owner_approves(self):
        text = self.plan("implementer-hard", "reviewer", "--format", "text", quota_data=quota(codex=10, claude=90))
        self.assertIn("Launch plan (2 workers):", text)
        self.assertRegex(text, r"Implementer-hard\s+claude-sonnet-5-6 / medium\s+via claude\s+\(quota 90%\)")
        self.assertRegex(text, r"Reviewer\s+gpt-6.2-sol / low\s+via codex\s+\(quota 10%\)")
        self.assertTrue(text.rstrip().endswith("Approve?"))

    def test_without_quota_data_the_table_order_decides(self):
        plan = self.plan("implementer-hard")
        self.assertEqual(plan["workers"][0]["model"], "gpt-6.2-sol")
        self.assertIsNone(plan["workers"][0]["quotaRemaining"])

    def test_workers_are_listed_in_the_requested_order(self):
        plan = self.plan("reviewer", "scout", "implementer-hard", quota_data=quota(codex=50, claude=50, agy=50))
        self.assertEqual([w["role"] for w in plan["workers"]], ["reviewer", "scout", "implementer-hard"])

    def test_no_same_family_review_unless_the_project_allows_only_that_family(self):
        roles = {**GLOBAL, "roles": {**GLOBAL["roles"], "reviewer": [GLOBAL["roles"]["reviewer"][1]]}}
        plan = self.plan("--author-model", "claude-sonnet-5-6", "--author-family", "claude", "reviewer",
                         roles=roles, quota_data=quota(claude=50))
        self.assertEqual(plan["workers"], [])
        self.assertTrue(any("no cross-family reviewer available" in n for n in plan["notes"]), plan["notes"])
        self.assertIsNone(plan["reviewerFallback"])

    def test_the_strictest_matching_effort_cap_wins(self):
        table = json.loads(json.dumps(GLOBAL))
        table["roles"]["scout"] = [{"model": "glm-5.3-flash", "effort": "max", "family": "glm", "quota": "zai"}]
        override = {"limits": {"effortCaps": {"glm-5.3-flash": "low"}}}
        plan = self.plan("scout", roles=table, override=override, quota_data=quota(zai=90))
        self.assertEqual(plan["workers"][0]["effort"], "low")

    def test_test_writer_differs_from_an_orchestrator_author(self):
        plan = self.plan("--author-model", "gpt-6.2-sol", "--author-family", "gpt", "test-writer",
                         quota_data=quota(codex=90, claude=10))
        self.assertEqual(plan["workers"][0]["family"], "claude")

    def test_a_failed_model_can_be_excluded_on_rerun(self):
        plan = self.plan("--exclude-model", "gpt-6.2-sol", "implementer-hard", quota_data=quota(codex=90, claude=10))
        self.assertEqual(plan["workers"][0]["model"], "claude-sonnet-5-6")

    def test_tests_first_implementer_gets_a_test_writer_from_another_family(self):
        roles = {**GLOBAL, "roles": {**GLOBAL["roles"], "implementer-routine": [
            {"model": "glm-5.3", "effort": "high", "family": "glm", "quota": "zai", "testsFirst": True}]}}
        plan = self.plan("implementer-routine", "reviewer", roles=roles, quota_data=quota(zai=90, codex=50, claude=50))
        self.assertEqual([w["role"] for w in plan["workers"]], ["test-writer", "implementer-routine", "reviewer"])
        self.assertNotEqual(plan["workers"][0]["family"], "glm")
        self.assertTrue(any("tests first" in n for n in plan["notes"]), plan["notes"])

    def test_tests_first_does_not_add_a_second_test_writer(self):
        roles = {**GLOBAL, "roles": {**GLOBAL["roles"], "implementer-routine": [
            {"model": "glm-5.3", "family": "glm", "quota": "zai", "testsFirst": True}]}}
        plan = self.plan("implementer-routine", "test-writer", roles=roles, quota_data=quota(zai=90, codex=50, claude=50))
        self.assertEqual(sorted(w["role"] for w in plan["workers"]), ["implementer-routine", "test-writer"])

    def test_a_requested_test_writer_also_runs_before_a_tests_first_implementer(self):
        roles = {**GLOBAL, "roles": {**GLOBAL["roles"], "implementer-routine": [
            {"model": "composer-2.5", "family": "cursor", "quota": "cursor", "testsFirst": True}]}}
        plan = self.plan("implementer-routine", "test-writer", roles=roles, quota_data=quota(cursor=90, codex=50, claude=40))
        self.assertEqual([w["role"] for w in plan["workers"]], ["test-writer", "implementer-routine"])
        self.assertTrue(any("tests first" in n for n in plan["notes"]), plan["notes"])

    def test_tests_first_implementer_without_a_possible_test_writer_is_replaced(self):
        roles = {**GLOBAL, "roles": {**GLOBAL["roles"], "implementer-routine": [
            {"model": "composer-2.5", "family": "cursor", "quota": "cursor", "testsFirst": True},
            {"model": "claude-sonnet-5-6", "effort": "low", "family": "claude", "quota": "claude"}]}}
        override = {"roles": {"test-writer": [{"model": "composer-2.5"}]}}
        plan = self.plan("implementer-routine", override=override, roles=roles, quota_data=quota(cursor=90, claude=40))
        self.assertEqual([(w["role"], w["model"]) for w in plan["workers"]], [("implementer-routine", "claude-sonnet-5-6")])
        self.assertTrue(any("no test writer" in n for n in plan["notes"]), plan["notes"])

    def test_tests_first_implementer_with_no_alternative_is_blocked(self):
        roles = {**GLOBAL, "roles": {**GLOBAL["roles"], "implementer-routine": [
            {"model": "composer-2.5", "family": "cursor", "quota": "cursor", "testsFirst": True}]}}
        plan = self.plan("implementer-routine", override={"families": ["cursor"]}, roles=roles, quota_data=quota(cursor=90))
        self.assertEqual(plan["workers"], [])
        self.assertTrue(any("implementer-routine: no available candidate" in n for n in plan["notes"]), plan["notes"])
        self.assertFalse(any("added" in n for n in plan["notes"]), plan["notes"])

    def test_plan_time_check_notes_when_no_cross_family_reviewer_is_left(self):
        plan = self.plan("--author-model", "claude-opus-5-6", "--minor-author", "gpt-6.2-sol", "implementer-hard",
                         quota_data=quota(codex=90, claude=10))
        self.assertEqual([(w["role"], w["model"]) for w in plan["workers"]], [("implementer-hard", "gpt-6.2-sol")])
        self.assertTrue(any("no cross-family reviewer is left" in n and "gpt-6.2-sol" in n for n in plan["notes"]),
                        plan["notes"])
        self.assertEqual(plan["reviewerFallback"]["model"], "gpt-6.2-sol")
        self.assertEqual(plan["reviewerFallback"]["family"], "gpt")

    def test_first_author_family_is_default_same_family_fallback(self):
        plan = self.plan("--author-model", "claude-opus-5-6", "implementer-hard")
        self.assertEqual([(w["role"], w["model"]) for w in plan["workers"]], [("implementer-hard", "gpt-6.2-sol")])
        self.assertEqual((plan["reviewerFallback"]["model"], plan["reviewerFallback"]["family"]),
                         ("claude-opus-5-6", "claude"))
        self.assertIn("claude-opus-5-6 (the first --author-model)", plan["reviewerFallback"]["reason"])
        self.assertIn("--minor-author", plan["reviewerFallback"]["reason"])
        self.assertTrue(any(n.startswith("reviewer: no cross-family reviewer is left") and
                            "claude-opus-5-6" in n for n in plan["notes"]), plan["notes"])

    def test_explicit_minor_author_can_be_a_planned_implementer(self):
        out = self.run_raw("--author-model", "claude-opus-5-6", "--minor-author", "gpt-6.2-sol",
                           "implementer-hard", "--format", "json")
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual(plan["reviewerFallback"]["family"], "gpt")
        self.assertIn("gpt-6.2-sol wrote the smaller share", plan["reviewerFallback"]["reason"])

    def test_first_author_family_without_reviewer_falls_through_to_next_author_family(self):
        table = json.loads(json.dumps(GLOBAL))
        table["roles"]["implementer-hard"].append({"model": "glm-5.3", "family": "glm", "quota": "zai"})
        plan = self.plan("--author-model", "glm-5.3", "--author-model", "gpt-6.2-sol",
                         "--author-model", "claude-sonnet-5-6", "reviewer", roles=table)
        [reviewer] = plan["workers"]
        self.assertEqual(reviewer["family"], "gpt")
        self.assertIn("glm-5.3's family has no reviewer", plan["reviewerFallback"]["reason"])

    def test_without_author_model_the_last_planned_writer_is_the_default_minor_author(self):
        plan = self.plan("implementer-hard", "test-writer", "reviewer")
        by_role = {w["role"]: w["model"] for w in plan["workers"]}
        self.assertEqual((by_role["implementer-hard"], by_role["test-writer"]), ("gpt-6.2-sol", "claude-sonnet-5-6"))
        self.assertEqual(by_role["reviewer"], "claude-opus-5-6")
        self.assertIn("claude-sonnet-5-6 (the last planned writer)", plan["reviewerFallback"]["reason"])

    def test_minor_author_must_name_an_author_or_planned_writer(self):
        out = self.run_raw("--author-model", "claude-opus-5-6", "--minor-author", "gpt-6-luna", "implementer-hard")
        self.assertEqual(out.returncode, 2)
        for model in ("gpt-6-luna", "claude-opus-5-6", "gpt-6.2-sol"):
            self.assertIn(model, out.stderr)

    def test_test_writers_count_as_authors_for_later_reviewer_selection(self):
        table = json.loads(json.dumps(GLOBAL))
        table["roles"]["implementer-routine"] = [
            {"model": "claude-sonnet-5-6", "effort": "low", "family": "claude", "quota": "claude"}
        ]
        table["roles"]["reviewer"].append(
            {"model": "glm-5.3", "effort": "high", "family": "glm", "quota": "zai"}
        )
        plan = self.plan("--author-model", "claude-opus-5-6", "test-writer", "implementer-routine", "reviewer",
                         roles=table, quota_data=quota(codex=90, claude=90, zai=50))
        by_role = {w["role"]: w["model"] for w in plan["workers"]}
        self.assertEqual(by_role["test-writer"], "gpt-6-luna")
        self.assertEqual(by_role["reviewer"], "glm-5.3")
        self.assertIsNone(plan["reviewerFallback"])

    def test_test_writer_author_triggers_same_family_fallback_when_no_third_family_exists(self):
        table = json.loads(json.dumps(GLOBAL))
        table["roles"]["implementer-routine"] = [
            {"model": "claude-sonnet-5-6", "effort": "low", "family": "claude", "quota": "claude"}
        ]
        plan = self.plan("--author-model", "claude-opus-5-6", "test-writer", "implementer-routine", "reviewer",
                         roles=table, quota_data=quota(codex=90, claude=90, zai=50))
        by_role = {w["role"]: w["model"] for w in plan["workers"]}
        self.assertEqual(by_role["test-writer"], "gpt-6-luna")
        self.assertEqual(by_role["reviewer"], "claude-opus-5-6")
        self.assertTrue(any(n.startswith("reviewer: same-family fallback") for n in plan["notes"]), plan["notes"])
        self.assertEqual(plan["reviewerFallback"]["family"], "claude")

    def test_same_family_fallback_prefers_a_non_author_model_or_reuses_the_only_candidate(self):
        plan = self.plan("--author-model", "claude-opus-5-6", "--author-model", "gpt-6.2-sol",
                         "--minor-author", "gpt-6.2-sol", "reviewer")
        [w] = plan["workers"]
        self.assertEqual(w["model"], "gpt-6.2-sol")
        self.assertTrue(any("same-family fallback" in n for n in plan["notes"]), plan["notes"])

        table = json.loads(json.dumps(GLOBAL))
        table["roles"]["reviewer"].append(
            {"model": "gpt-6.3-astra", "effort": "low", "family": "gpt", "quota": "codex"}
        )
        plan2 = self.plan("--author-model", "claude-opus-5-6", "--author-model", "gpt-6.2-sol",
                          "--minor-author", "gpt-6.2-sol", "reviewer", roles=table)
        [w2] = plan2["workers"]
        self.assertEqual(w2["model"], "gpt-6.3-astra")

    def test_minor_author_selects_the_fallback_family(self):
        plan = self.plan("--author-model", "gpt-6.2-sol", "--author-model", "claude-sonnet-5-6",
                         "--minor-author", "gpt-6.2-sol", "reviewer")
        [w] = plan["workers"]
        self.assertEqual((w["family"], w["model"]), ("gpt", "gpt-6.2-sol"))

    def test_fallback_without_minor_author_picks_first_author_family_and_notes_the_default(self):
        plan = self.plan("--author-model", "claude-opus-5-6", "--author-model", "gpt-6.2-sol", "reviewer")
        [w] = plan["workers"]
        self.assertEqual(w["family"], "claude")
        self.assertIn("claude-opus-5-6 (the first --author-model)", plan["reviewerFallback"]["reason"])

    def test_a_project_allowing_several_families_uses_the_same_family_fallback(self):
        plan = self.plan("--author-model", "gpt-6.2-sol", "--author-model", "claude-sonnet-5-6",
                         "--minor-author", "gpt-6.2-sol", "reviewer", override={"families": ["gpt", "claude"]})
        [w] = plan["workers"]
        self.assertEqual(w["model"], "gpt-6.2-sol")
        self.assertEqual(plan["reviewerFallback"]["family"], "gpt")

    def test_an_author_model_above_the_quota_floor_beats_a_fresh_one_below_it(self):
        table = self.floored()
        table["roles"]["reviewer"].append({"model": "gpt-6.3-astra", "effort": "low", "family": "gpt", "quota": "astra"})
        plan = self.plan("--author-model", "claude-opus-5-6", "--author-model", "gpt-6.2-sol",
                         "--minor-author", "gpt-6.2-sol", "reviewer",
                         roles=table, quota_data=quota(codex=50, astra=5, claude=50))
        [w] = plan["workers"]
        self.assertEqual((w["model"], w["capacityCheck"]), ("gpt-6.2-sol", {"passed": True, "failed": []}))

    def test_the_note_says_when_the_minor_authors_family_has_no_reviewer(self):
        table = json.loads(json.dumps(GLOBAL))
        table["roles"]["implementer-hard"].append({"model": "glm-5.3", "family": "glm", "quota": "zai"})
        plan = self.plan("--author-model", "claude-opus-5-6", "--author-model", "gpt-6.2-sol",
                         "--author-model", "glm-5.3", "--minor-author", "glm-5.3", "reviewer", roles=table)
        [w] = plan["workers"]
        self.assertEqual(w["family"], "claude")
        self.assertIn("glm-5.3's family has no reviewer", plan["reviewerFallback"]["reason"])

    def test_minor_author_not_in_author_models_is_rejected(self):
        out = self.run_raw("--author-model", "claude-opus-5-6", "--minor-author", "gpt-6.2-sol", "reviewer")
        self.assertEqual(out.returncode, 2)
        self.assertNotIn("unrecognized arguments", out.stderr)
        self.assertIn("--author-model", out.stderr)

    def test_fallback_below_the_quota_floor_is_flagged(self):
        plan = self.plan("--author-model", "claude-opus-5-6", "--author-model", "gpt-6.2-sol",
                         "--minor-author", "gpt-6.2-sol", "reviewer",
                         roles=self.floored(), quota_data=quota(codex=5, claude=50))
        [w] = plan["workers"]
        self.assertEqual(w["model"], "gpt-6.2-sol")
        self.assertFalse(w["capacityCheck"]["passed"])

    def test_no_plan_time_note_when_a_cross_family_reviewer_remains(self):
        plan = self.plan("--author-model", "claude-opus-5-6", "implementer-hard",
                         quota_data=quota(codex=10, claude=90))
        self.assertEqual([(w["role"], w["model"]) for w in plan["workers"]], [("implementer-hard", "claude-sonnet-5-6")])
        self.assertFalse(any("reviewer" in n for n in plan["notes"]), plan["notes"])
        self.assertIsNone(plan["reviewerFallback"])

    def test_plan_time_check_only_runs_when_a_writer_is_planned(self):
        plan = self.plan("--author-model", "claude-opus-5-6", "--author-model", "gpt-6.2-sol", "scout")
        self.assertFalse(any("reviewer" in n for n in plan["notes"]), plan["notes"])
        self.assertIsNone(plan["reviewerFallback"])

    def codex_accounts_fixture(self, main_pct=7, second_pct=56, claude_pct=30,
                               read_at="2026-12-24T12:00:00Z",
                               main_reset=None, second_reset=None, claude_reset=None,
                               seconds=604800):
        def row(provider, account, main, pct, resets_at):
            limit = {"name": "weekly", "left": pct}
            if resets_at is not None:
                limit["resetsAt"] = resets_at
                limit["seconds"] = seconds
            out = {"provider": provider, "account": account, "main": main, "limits": [limit]}
            if resets_at is not None:
                out["readAt"] = read_at
            return out

        return {
            "providers": [
                row("codex", "codex", True, main_pct, main_reset),
                row("claude", "claude_default", True, claude_pct, claude_reset),
                row("codex", "codex_2", False, second_pct, second_reset),
            ],
        }

    def test_extra_account_with_more_headroom_wins_and_is_named_in_json_and_text(self):
        fixture = self.codex_accounts_fixture(main_pct=7, second_pct=56, claude_pct=30)
        plan = self.plan("implementer-hard", roles=self.floored(10), quota_data=fixture)
        [w] = plan["workers"]
        self.assertEqual(w["model"], "gpt-6.2-sol")
        self.assertEqual(w["account"], "codex_2")
        self.assertEqual(w["t3Instance"], "codex_2")
        self.assertEqual(w["quotaRemaining"], 56)
        self.assertEqual(w["capacityCheck"], {"passed": True, "failed": []})
        self.assertEqual(
            set(w.keys()),
            {"role", "model", "effort", "family", "route", "quotaRemaining", "capacityCheck", "spendPriority", "pool", "account",
             "t3Instance"},
        )

        text = self.plan("implementer-hard", "--format", "text", roles=self.floored(10), quota_data=fixture)
        self.assertIn("via codex, codex-pool, account codex_2", text)
        self.assertIn("(quota 56%)", text)

    def test_main_account_pick_has_no_account_or_t3_instance_keys_and_only_the_pool_differs_from_a_single_row(self):
        single = quota(codex=50, claude=30)
        multi_main_wins = self.codex_accounts_fixture(main_pct=50, second_pct=20, claude_pct=30)
        roles_path = self.root / "roles.json"
        roles_path.write_text(json.dumps(self.floored(10)))
        q_single = self.root / "q_single.json"
        q_single.write_text(json.dumps(single))
        q_multi = self.root / "q_multi.json"
        q_multi.write_text(json.dumps(multi_main_wins))

        for fmt in ("json", "text"):
            env = {**os.environ, "HOME": str(self.home)}
            out_single = subprocess.run(
                [sys.executable, str(SCRIPT), "--roles", str(roles_path), "--project", str(self.project),
                 "--quota", str(q_single), "--format", fmt, "implementer-hard", "reviewer"],
                capture_output=True, text=True, check=True, env=env,
            ).stdout
            out_multi = subprocess.run(
                [sys.executable, str(SCRIPT), "--roles", str(roles_path), "--project", str(self.project),
                 "--quota", str(q_multi), "--format", fmt, "implementer-hard", "reviewer"],
                capture_output=True, text=True, check=True, env=env,
            ).stdout
            if fmt == "json":
                single_plan, multi_plan = json.loads(out_single), json.loads(out_multi)
                self.assertNotIn("codex-pool", out_single)
                self.assertEqual(multi_plan["workers"][0].pop("pool"), "codex-pool")
                self.assertEqual(single_plan, multi_plan)
                for w in multi_plan["workers"]:
                    self.assertNotIn("account", w)
                    self.assertNotIn("t3Instance", w)
            else:
                self.assertEqual(out_single.split(), out_multi.replace("codex, codex-pool", "codex").split())

    def test_exclude_account_skips_that_account(self):
        fixture = self.codex_accounts_fixture(main_pct=20, second_pct=56, claude_pct=30)
        plan = self.plan("--exclude-account", "codex_2", "implementer-hard", roles=self.floored(10), quota_data=fixture)
        [w] = plan["workers"]
        self.assertEqual(w["model"], "claude-sonnet-5-6")
        self.assertNotIn("account", w)

        plan2 = self.plan("--exclude-account", "codex_2", "--exclude-account", "claude_default",
                          "implementer-hard", roles=self.floored(10), quota_data=fixture)
        [w2] = plan2["workers"]
        self.assertEqual(w2["model"], "gpt-6.2-sol")
        self.assertEqual(w2["quotaRemaining"], 20)
        self.assertNotIn("account", w2)

    def test_second_gpt_account_never_makes_gpt_reviewer_or_test_writer_eligible_for_gpt_work(self):
        fixture = self.codex_accounts_fixture(main_pct=90, second_pct=95, claude_pct=25)
        rev_plan = self.plan("--author-model", "gpt-6.2-sol", "reviewer", roles=self.floored(10), quota_data=fixture)
        [rev] = rev_plan["workers"]
        self.assertEqual(rev["family"], "claude")
        self.assertNotIn("account", rev)

        tw_plan = self.plan("implementer-hard", "test-writer", roles=self.floored(10), quota_data=fixture)
        by_role = {w["role"]: w for w in tw_plan["workers"]}
        self.assertEqual(by_role["implementer-hard"]["family"], "gpt")
        self.assertEqual(by_role["implementer-hard"]["account"], "codex_2")
        self.assertEqual(by_role["test-writer"]["family"], "claude")

    def test_notes_name_the_pool_for_effort_cap_and_below_floor(self):
        fixture = self.codex_accounts_fixture(main_pct=3, second_pct=8, claude_pct=2)
        override = {"limits": {"effortCaps": {"gpt-6.2-sol": "low"}}}
        plan = self.plan("implementer-hard", roles=self.floored(10), override=override, quota_data=fixture)
        [w] = plan["workers"]
        self.assertEqual(w["account"], "codex_2")
        self.assertFalse(w["capacityCheck"]["passed"])
        self.assertTrue(any("gpt-6.2-sol on codex-pool effort lowered" in n for n in plan["notes"]), plan["notes"])
        self.assertTrue(any("gpt-6.2-sol on codex-pool" in n and "weekly" in n and "quota floor" in n
                            and "ask the owner before using it" in n for n in plan["notes"]), plan["notes"])

    def two_codex_accounts(self, main_limits, second_limits, read_at="2026-12-24T12:00:00Z"):
        return {
            "providers": [
                {"provider": "codex", "account": "codex", "main": True, "readAt": read_at, "limits": main_limits},
                {"provider": "codex", "account": "codex_2", "main": False, "readAt": read_at, "limits": second_limits},
            ],
        }

    def test_the_limiting_spend_priority_is_the_lower_gap_of_equally_long_limits(self):
        # At 50% timeLeft: 80% left -> gap 1.2, 40% left -> gap -0.4; second 60% left -> gap 0.4.
        fixture = self.two_codex_accounts(
            [
                {"name": "weekly_a", "left": 80, "resetsAt": "2026-12-28T00:00:00Z", "seconds": 604800},
                {"name": "weekly_b", "left": 40, "resetsAt": "2026-12-28T00:00:00Z", "seconds": 604800},
            ],
            [{"name": "weekly", "left": 60, "resetsAt": "2026-12-28T00:00:00Z", "seconds": 604800}],
        )
        plan = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard", roles=self.floored(10),
                         quota_data=fixture)
        [w] = plan["workers"]
        self.assertEqual((w.get("account"), w["spendPriority"]), ("codex_2", 0))  # the mean of -0.4 and 0.4

    def test_an_account_at_zero_on_any_applying_limit_is_never_chosen(self):
        fixture = self.two_codex_accounts(
            [{"name": "weekly", "left": 80}, {"name": "five_hour", "left": 0}],
            [{"name": "weekly", "left": 20}],
        )
        plan = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard", roles=self.floored(10),
                         quota_data=fixture)
        [w] = plan["workers"]
        self.assertEqual(w.get("account"), "codex_2")

    def test_quota_left_is_the_lowest_of_the_applying_limits(self):
        fixture = self.two_codex_accounts(
            [{"name": "weekly", "left": 90}, {"name": "five_hour", "left": 3}],
            [{"name": "weekly", "left": 40}],
        )
        plan = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard", roles=self.floored(10),
                         quota_data=fixture)
        [w] = plan["workers"]
        self.assertEqual((w.get("account"), w["quotaRemaining"]), ("codex_2", 40))

    def test_quota_live_uses_fake_quota_axi_and_settings_fixture(self):
        home = self.root / "home"
        home.mkdir()
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        (bin_dir / "quota-axi").symlink_to(Path(__file__).resolve().parent / "fake_quota_axi.py")
        qdir = self.root / "qdir"
        qdir.mkdir()
        settings = self.root / "settings.json"
        settings.write_text(json.dumps({
            "providerInstances": {
                "codex": {"driver": "codex", "enabled": True},
                "codex_2": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex-2"}},
                "agy_custom": {"driver": "antigravity", "enabled": True, "config": {"homePath": "~/.gemini-custom"}},
            }
        }))
        (qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [
                {
                    "provider": "codex",
                    "state": {"status": "fresh", "refreshedAt": "2026-12-24T12:00:00Z"},
                    "account": {"accountId": "main-id"},
                    "windows": [{"id": "weekly", "percentRemaining": 7, "resetsAt": "2026-12-28T00:00:00Z", "windowSeconds": 604800}],
                },
                {
                    "provider": "claude",
                    "state": {"status": "fresh", "refreshedAt": "2026-12-24T12:00:00Z"},
                    "account": {"accountId": "claude-id"},
                    "windows": [{"id": "weekly", "percentRemaining": 25, "resetsAt": "2026-12-28T00:00:00Z", "windowSeconds": 604800}],
                },
            ],
        }))
        (qdir / "profile-.codex-2.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [
                {
                    "provider": "codex",
                    "state": {"status": "fresh", "refreshedAt": "2026-12-24T12:00:00Z"},
                    "account": {"accountId": "second-id"},
                    "windows": [{"id": "weekly", "percentRemaining": 56, "resetsAt": "2026-12-28T00:00:00Z", "windowSeconds": 604800}],
                },
            ],
        }))
        roles_path = self.root / "roles.json"
        roles_path.write_text(json.dumps(self.floored(10)))
        env = {
            **os.environ,
            "HOME": str(home),
            "PATH": isolated_path(bin_dir),
            "FAKE_QUOTA_DIR": str(qdir),
        }
        env.pop("CODEX_HOME", None)
        env.pop("CLAUDE_CONFIG_DIR", None)
        env.pop("ANTHROPIC_BASE_URL", None)
        out = subprocess.run(
            [sys.executable, str(SCRIPT), "--roles", str(roles_path), "--project", str(self.project),
             "--quota", "live", "--settings", str(settings), "--format", "json", "implementer-hard"],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        [w] = plan["workers"]
        self.assertEqual(w["model"], "gpt-6.2-sol")
        self.assertEqual(w["account"], "codex_2")
        self.assertEqual(w["t3Instance"], "codex_2")
        # Its stored login is missing, but no agy model is a candidate for this role.
        self.assertNotIn("agy_custom", out.stdout)

    def test_two_codex_accounts_at_equal_headroom_picks_higher_spend_priority(self):
        # main: 56% left, 50% timeLeft -> gap 0.24; second: 56% left, 25% timeLeft -> gap 1.6533.
        fixture = self.codex_accounts_fixture(
            main_pct=56, second_pct=56, claude_pct=20,
            main_reset="2026-12-28T00:00:00Z",
            second_reset="2026-12-26T06:00:00Z",
            claude_reset="2026-12-28T00:00:00Z",
        )
        plan = self.plan("implementer-hard", roles=self.floored(10), quota_data=fixture)
        [w] = plan["workers"]
        self.assertEqual(w["model"], "gpt-6.2-sol")
        self.assertEqual(w["account"], "codex_2")
        self.assertEqual(w["spendPriority"], 0.9466)  # the mean of both

        text = self.plan("implementer-hard", "--format", "text", roles=self.floored(10), quota_data=fixture)
        self.assertIn("(quota 56%, spend priority 0.9466)", text)

    def test_account_below_quota_floor_loses_to_one_above_it_even_with_higher_spend_priority(self):
        # main: 8% left (< floor 10), 5% timeLeft -> gap 0.6316; second: 30% left, 50% timeLeft -> gap -0.8.
        fixture = self.codex_accounts_fixture(
            main_pct=8, second_pct=30, claude_pct=20,
            main_reset="2026-12-24T20:24:00Z",
            second_reset="2026-12-28T00:00:00Z",
            claude_reset="2026-12-28T00:00:00Z",
        )
        plan = self.plan("implementer-hard", roles=self.floored(10), quota_data=fixture)
        [w] = plan["workers"]
        self.assertEqual(w["model"], "gpt-6.2-sol")
        self.assertEqual(w["account"], "codex_2")
        self.assertEqual(w["capacityCheck"], {"passed": True, "failed": []})
        self.assertEqual(w["spendPriority"], -0.0842)  # the mean of both

    def test_known_spend_priority_beats_unknown_and_equal_spend_priority_falls_back_to_headroom(self):
        fixture_known = self.codex_accounts_fixture(
            main_pct=80, second_pct=30, claude_pct=20,
            main_reset=None,
            second_reset="2026-12-28T00:00:00Z",
            claude_reset=None,
        )
        plan_known = self.plan("implementer-hard", roles=self.floored(10), quota_data=fixture_known)
        [w_known] = plan_known["workers"]
        self.assertEqual(w_known["account"], "codex_2")
        self.assertEqual(w_known["spendPriority"], -0.8)

        # When left == timeLeft, burn = 1.0 and gap = 0.0 for all three accounts (exact tie on spendPriority).
        # Window length 100000s (> 24h): 40% = 40000s (11h 6m 40s), 70% = 70000s (19h 26m 40s), 20% = 20000s (5h 33m 20s).
        fixture_tie = self.codex_accounts_fixture(
            main_pct=40, second_pct=70, claude_pct=20,
            read_at="2026-12-24T00:00:00Z",
            main_reset="2026-12-24T11:06:40Z",
            second_reset="2026-12-24T19:26:40Z",
            claude_reset="2026-12-24T05:33:20Z",
            seconds=100000,
        )
        plan_tie = self.plan("implementer-hard", roles=self.floored(10), quota_data=fixture_tie)
        [w_tie] = plan_tie["workers"]
        self.assertEqual(w_tie["account"], "codex_2")
        self.assertEqual(w_tie["quotaRemaining"], 70)
        self.assertEqual(w_tie["spendPriority"], 0)


if __name__ == "__main__":
    unittest.main()
