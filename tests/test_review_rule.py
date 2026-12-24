import json
import os
import tempfile
import unittest
from pathlib import Path

import test_tier
from test_plan_workers import quota
from test_tier import (
    FakeJevServer,
    ROLES_WITH_TIERS,
    TIER_RULES,
    jev_answer,
)

REVIEW_RULES = [
    {
        "review": "none",
        "min_confidence": 0.9,
        "when": "A trivial non-behavioral change such as fixing a typo in docs or comments with no logic or config impact.",
    },
    {
        "review": "required",
        "when": "Any code, test, configuration, schema, or behavior change that warrants a second pair of eyes.",
    },
]

ROLES_WITH_REVIEW = {
    **ROLES_WITH_TIERS,
    "reviewRules": REVIEW_RULES,
}

NONE_WHEN = "No listed rule applies to this task."
REVIEW_KEYS = {"decision", "status", "confidence", "source", "reason"}


def review_answer(choice="rule_1", confidence=0.95, probabilities=None):
    if probabilities is None:
        rest = round((1.0 - confidence) / 2, 4)
        probabilities = {
            "rule_1": rest,
            "rule_2": rest,
            "default": rest,
        }
        probabilities[choice] = round(1.0 - 2 * rest, 4)
    return {
        "choice": choice,
        "confidence": confidence,
        "probabilities": probabilities,
    }


class ReviewRuleTests(unittest.TestCase):
    write_key = test_tier.TierTests.write_key
    write_task = test_tier.TierTests.write_task
    run_plan = test_tier.TierTests.run_plan

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.project = self.root / "project"
        self.project.mkdir()
        self.roles_path = self.root / "roles.json"
        self.roles_path.write_text(json.dumps(ROLES_WITH_REVIEW))
        self.quota_path = self.root / "quota.json"
        self.quota_path.write_text(json.dumps(quota(codex=80, claude=70, agy=60, zai=50)))
        self.server = FakeJevServer()
        self._old_home = os.environ.get("HOME")
        self._old_url = os.environ.get("CODING_RULES_TYPESAFE_URL")
        os.environ["HOME"] = str(self.home)
        os.environ["CODING_RULES_TYPESAFE_URL"] = self.server.url

    def tearDown(self):
        self.server.close()
        if self._old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._old_home
        if self._old_url is None:
            os.environ.pop("CODING_RULES_TYPESAFE_URL", None)
        else:
            os.environ["CODING_RULES_TYPESAFE_URL"] = self._old_url
        self.tmp.cleanup()

    def require_review(self, plan):
        self.assertIn("review", plan)
        review = plan["review"]
        self.assertIsInstance(review, dict)
        self.assertEqual(set(review.keys()), REVIEW_KEYS)
        return review

    def review_note(self, plan):
        self.assertTrue(plan["notes"], "expected notes in plan")
        self.assertTrue(plan["notes"][0].startswith("tier: "), plan["notes"])
        matches = [n for n in plan["notes"] if n.startswith("review: ")]
        self.assertEqual(len(matches), 1, plan["notes"])
        self.assertGreater(plan["notes"].index(matches[0]), 0, plan["notes"])
        return matches[0]

    def test_none_at_095_090_085_malformed_and_missing_keep_tier_and_workers_identical(self):
        self.write_key()
        task_file = self.write_task(request="Fix typo in CLI help.", spec="1 line in cli.py.")

        cases = [
            (
                "none_095",
                review_answer(choice="rule_1", confidence=0.95),
                "none",
                "clear",
                0.95,
                "jev",
                True,
                "review: none (Jev, confidence 0.95)",
                None,
            ),
            (
                "none_090_confidence_not_probability",
                review_answer(
                    choice="rule_1",
                    confidence=0.9,
                    probabilities={"rule_1": 0.85, "rule_2": 0.1, "default": 0.05},
                ),
                "none",
                "clear",
                0.9,
                "jev",
                True,
                "review: none (Jev, confidence 0.9)",
                None,
            ),
            (
                "none_085_below_floor_even_with_high_probability",
                review_answer(
                    choice="rule_1",
                    confidence=0.85,
                    probabilities={"rule_1": 0.92, "rule_2": 0.05, "default": 0.03},
                ),
                "required",
                "ambiguous",
                0.85,
                "jev",
                False,
                "review: required (",
                "0.85",
            ),
            (
                "malformed_review_answer",
                {
                    "choice": "rule_99",
                    "confidence": 0.95,
                    "probabilities": {"rule_1": 0.9, "rule_2": 0.05, "default": 0.05},
                },
                "required",
                "error",
                None,
                "jev",
                False,
                "review: required (",
                None,
            ),
            (
                "missing_review_answer",
                None,
                "required",
                "error",
                None,
                "jev",
                False,
                "review: required (",
                None,
            ),
        ]

        baseline_tier = None
        baseline_tier_note = None
        baseline_workers = None

        for label, rev, decision, status, conf, source, clear, note_prefix, note_contains in cases:
            with self.subTest(case=label):
                self.server.response_body = jev_answer(choice="rule_2", confidence=0.88, review=rev)
                out = self.run_plan("--format", "json", "--task", str(task_file))
                self.assertEqual(out.returncode, 0, out.stderr)
                plan = json.loads(out.stdout)

                if baseline_tier is None:
                    baseline_tier = plan["tier"]
                    baseline_tier_note = plan["notes"][0]
                    baseline_workers = plan["workers"]
                else:
                    self.assertEqual(plan["tier"], baseline_tier)
                    self.assertEqual(plan["notes"][0], baseline_tier_note)
                    self.assertEqual(plan["workers"], baseline_workers)

                review = self.require_review(plan)
                self.assertEqual(review["decision"], decision)
                self.assertEqual(review["status"], status)
                self.assertEqual(review["confidence"], conf)
                self.assertEqual(review["source"], source)
                if clear:
                    self.assertIsNone(review["reason"])
                else:
                    self.assertIsInstance(review["reason"], str)
                    self.assertTrue(review["reason"].strip())

                note = self.review_note(plan)
                self.assertTrue(note.startswith(note_prefix), note)
                if note_contains is not None:
                    self.assertIn(note_contains, note)

    def test_none_rule_without_min_confidence_defaults_to_floor_09(self):
        self.write_key()
        task_file = self.write_task()
        roles_default_floor = {
            **ROLES_WITH_TIERS,
            "reviewRules": [
                {"review": "none", "when": REVIEW_RULES[0]["when"]},
                {"review": "required", "when": REVIEW_RULES[1]["when"]},
            ],
        }

        self.server.response_body = jev_answer(
            choice="rule_2",
            confidence=0.88,
            review=review_answer(choice="rule_1", confidence=0.9),
        )
        out_ok = self.run_plan("--format", "json", "--task", str(task_file), roles=roles_default_floor)
        self.assertEqual(out_ok.returncode, 0, out_ok.stderr)
        plan_ok = json.loads(out_ok.stdout)
        review_ok = self.require_review(plan_ok)
        self.assertEqual(review_ok["decision"], "none")
        self.assertEqual(review_ok["status"], "clear")

        self.server.response_body = jev_answer(
            choice="rule_2",
            confidence=0.88,
            review=review_answer(choice="rule_1", confidence=0.85),
        )
        out_low = self.run_plan("--format", "json", "--task", str(task_file), roles=roles_default_floor)
        self.assertEqual(out_low.returncode, 0, out_low.stderr)
        plan_low = json.loads(out_low.stdout)
        review_low = self.require_review(plan_low)
        self.assertEqual(review_low["decision"], "required")
        self.assertEqual(review_low["status"], "ambiguous")

    def test_required_and_default_choices_are_clear_required_at_any_confidence(self):
        self.write_key()
        task_file = self.write_task()

        for choice, conf in (("rule_2", 0.88), ("rule_2", 0.45), ("default", 0.7)):
            with self.subTest(choice=choice, confidence=conf):
                self.server.response_body = jev_answer(
                    choice="rule_2",
                    confidence=0.9,
                    review=review_answer(choice=choice, confidence=conf),
                )
                out = self.run_plan("--format", "json", "--task", str(task_file))
                self.assertEqual(out.returncode, 0, out.stderr)
                plan = json.loads(out.stdout)
                review = self.require_review(plan)
                self.assertEqual(
                    review,
                    {
                        "decision": "required",
                        "status": "clear",
                        "confidence": conf,
                        "source": "jev",
                        "reason": None,
                    },
                )
                note = self.review_note(plan)
                self.assertTrue(note.startswith(f"review: required (Jev, confidence {conf})"), note)

    def test_malformed_tier_answer_with_valid_review_answer_keeps_review_decision(self):
        self.write_key()
        task_file = self.write_task()
        self.server.response_body = {
            "model": "jev-1.13.0",
            "answers": {
                "rule": {
                    "choice": "rule_99",
                    "confidence": 0.9,
                    "probabilities": {"rule_1": 0.7, "rule_2": 0.1, "rule_3": 0.1, "default": 0.1},
                },
                "review": review_answer(choice="rule_1", confidence=0.95),
            },
        }
        out = self.run_plan("--format", "json", "--task", str(task_file), "implementer-routine")
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual(plan["tier"]["status"], "error")
        self.assertTrue(plan["notes"][0].startswith("tier: Jev skipped ("), plan["notes"])
        self.assertEqual([w["role"] for w in plan["workers"]], ["implementer-routine"])
        review = self.require_review(plan)
        self.assertEqual(
            review,
            {
                "decision": "none",
                "status": "clear",
                "confidence": 0.95,
                "source": "jev",
                "reason": None,
            },
        )
        note = self.review_note(plan)
        self.assertTrue(note.startswith("review: none (Jev, confidence 0.95)"), note)

    def test_no_key_skips_jev_for_review_and_lets_orchestrator_decide(self):
        task_file = self.write_task()
        out = self.run_plan("--format", "json", "--task", str(task_file), "implementer-routine")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(self.server.requests), 0)
        plan = json.loads(out.stdout)
        review = self.require_review(plan)
        self.assertEqual(review["decision"], "orchestrator")
        self.assertEqual(review["status"], "off")
        self.assertIsNone(review["confidence"])
        self.assertEqual(review["source"], "jev-skipped")
        self.assertIsInstance(review["reason"], str)
        self.assertTrue(review["reason"].strip())
        note = self.review_note(plan)
        self.assertTrue(note.startswith("review: Jev skipped ("), note)
        self.assertIn("orchestrator", note)

    def test_http_error_skips_jev_for_review_and_lets_orchestrator_decide(self):
        self.write_key()
        task_file = self.write_task()
        self.server.status = 500
        out = self.run_plan("--format", "json", "--task", str(task_file), "implementer-routine")
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        review = self.require_review(plan)
        self.assertEqual(review["decision"], "orchestrator")
        self.assertEqual(review["status"], "error")
        self.assertIsNone(review["confidence"])
        self.assertEqual(review["source"], "jev-skipped")
        self.assertIn("http 500", review["reason"])
        note = self.review_note(plan)
        self.assertTrue(note.startswith("review: Jev skipped (http 500)"), note)
        self.assertIn("orchestrator", note)

    def test_no_review_rules_in_table_sends_only_rule_question_and_returns_role_table_required(self):
        self.write_key()
        task_file = self.write_task()
        self.server.response_body = jev_answer(choice="rule_2", confidence=0.9)
        out = self.run_plan("--format", "json", "--task", str(task_file), roles=ROLES_WITH_TIERS)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(self.server.requests), 1)
        self.assertEqual(set(self.server.requests[0]["json"]["questions"].keys()), {"rule"})

        plan = json.loads(out.stdout)
        review = self.require_review(plan)
        self.assertEqual(review["decision"], "required")
        self.assertEqual(review["status"], "off")
        self.assertIsNone(review["confidence"])
        self.assertEqual(review["source"], "role-table")
        self.assertIsInstance(review["reason"], str)
        self.assertTrue(review["reason"].strip())
        self.assertEqual(review["reason"], "no reviewRules in the role table")
        self.assertFalse(any(n.startswith("review: ") for n in plan["notes"]), plan["notes"])

    def test_malformed_review_rules_exit_2_before_any_request(self):
        self.write_key()
        task_file = self.write_task()
        bad_cases = [
            ("not_a_list", {"review": "none", "when": "x"}),
            ("missing_review", [{"when": "x"}]),
            ("unknown_review", [{"review": "optional", "when": "x"}]),
            ("non_dict_entry", ["none"]),
            ("listed_twice", [{"review": "none", "when": "x"}, {"review": "none", "when": "y"}]),
            ("missing_when", [{"review": "none"}]),
            ("empty_when", [{"review": "none", "when": "   "}]),
            ("min_confidence_none_below_09", [{"review": "none", "when": "x", "min_confidence": 0.8}]),
            ("min_confidence_gt_1", [{"review": "none", "when": "x", "min_confidence": 1.5}]),
            ("min_confidence_lt_0", [{"review": "none", "when": "x", "min_confidence": -0.1}]),
            ("min_confidence_string", [{"review": "none", "when": "x", "min_confidence": "0.9"}]),
            ("min_confidence_bool", [{"review": "none", "when": "x", "min_confidence": True}]),
        ]
        for label, bad_rules in bad_cases:
            with self.subTest(case=label):
                out = self.run_plan(
                    "--task",
                    str(task_file),
                    "implementer-routine",
                    roles={**ROLES_WITH_TIERS, "reviewRules": bad_rules},
                )
                self.assertEqual(out.returncode, 2, (label, out.stdout))
                self.assertIn("reviewRules", out.stderr)
        self.assertEqual(self.server.requests, [])

    def test_request_body_sends_both_questions_in_one_post_with_only_request_and_spec(self):
        self.write_key()
        self.server.response_body = jev_answer(
            choice="rule_2",
            confidence=0.9,
            review=review_answer(choice="rule_2", confidence=0.88),
        )
        task_file = self.write_task(
            content=(
                "# Task Overview\n"
                "Intro text.\n\n"
                "## Request\n"
                "Add rate limiting to login.\n\n"
                "## Spec\n"
                "Touches auth.py and middleware.py.\n\n"
                "## Notes\n"
                "SECRET_NOTES_MARKER_DO_NOT_SEND\n\n"
                "## Extra\n"
                "ANOTHER_UNSENT_MARKER\n"
            )
        )
        out = self.run_plan("--format", "json", "--task", str(task_file))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(self.server.requests), 1)
        req = self.server.requests[0]
        self.assertEqual(req["path"], "/v1/systemone")
        body = req["json"]
        self.assertEqual(set(body.keys()), {"model", "state", "questions"})
        self.assertEqual(
            body["state"],
            {"task": {"brief": "## Request\nAdd rate limiting to login.\n\n## Spec\nTouches auth.py and middleware.py.\n"}},
        )
        self.assertEqual(set(body["questions"].keys()), {"rule", "review"})
        self.assertEqual(
            body["questions"]["rule"]["criteria"],
            {
                "rule_1": TIER_RULES[0]["when"],
                "rule_2": TIER_RULES[1]["when"],
                "rule_3": TIER_RULES[2]["when"],
                "default": NONE_WHEN,
            },
        )
        q_review = body["questions"]["review"]
        self.assertEqual(q_review["type"], "choice")
        self.assertIsInstance(q_review["instructions"], str)
        self.assertTrue(q_review["instructions"].strip())
        self.assertEqual(
            q_review["criteria"],
            {
                "rule_1": REVIEW_RULES[0]["when"],
                "rule_2": REVIEW_RULES[1]["when"],
                "default": NONE_WHEN,
            },
        )
        raw = req["raw_body"]
        self.assertNotIn("SECRET_NOTES_MARKER_DO_NOT_SEND", raw)
        self.assertNotIn("ANOTHER_UNSENT_MARKER", raw)
        self.assertNotIn("min_confidence", raw)

    def test_explicit_reviewer_role_is_still_planned_after_none_decision(self):
        self.write_key()
        task_file = self.write_task()
        self.server.response_body = jev_answer(
            choice="rule_2",
            confidence=0.9,
            review=review_answer(choice="rule_1", confidence=0.95),
        )
        out = self.run_plan("--format", "json", "--task", str(task_file), "reviewer")
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        review = self.require_review(plan)
        self.assertEqual(review["decision"], "none")
        self.assertEqual([w["role"] for w in plan["workers"]], ["implementer-routine", "reviewer"])

    def test_no_reviewer_fallback_note_after_none_when_no_reviewer_requested(self):
        self.write_key()
        task_file = self.write_task()
        self.quota_path.write_text(json.dumps(quota(codex=90, claude=10, agy=60, zai=50)))

        # First confirm this exact setup triggers a reviewer fallback note when review is required.
        self.server.response_body = jev_answer(
            choice="rule_3",
            confidence=0.93,
            review=review_answer(choice="rule_2", confidence=0.9),
        )
        out_req = self.run_plan(
            "--format",
            "json",
            "--author-model",
            "claude-opus-5-6",
            "--task",
            str(task_file),
        )
        self.assertEqual(out_req.returncode, 0, out_req.stderr)
        plan_req = json.loads(out_req.stdout)
        review_req = self.require_review(plan_req)
        self.assertEqual(review_req["decision"], "required")
        self.assertIsNotNone(plan_req["reviewerFallback"])
        self.assertTrue(any(n.startswith("reviewer:") for n in plan_req["notes"]), plan_req["notes"])

        # With review decision "none" and no explicit reviewer role, the fallback note and field disappear.
        self.server.response_body = jev_answer(
            choice="rule_3",
            confidence=0.93,
            review=review_answer(choice="rule_1", confidence=0.95),
        )
        out_none = self.run_plan(
            "--format",
            "json",
            "--author-model",
            "claude-opus-5-6",
            "--task",
            str(task_file),
        )
        self.assertEqual(out_none.returncode, 0, out_none.stderr)
        plan_none = json.loads(out_none.stdout)
        review_none = self.require_review(plan_none)
        self.assertEqual(review_none["decision"], "none")
        self.assertIsNone(plan_none["reviewerFallback"])
        self.assertFalse(any(n.startswith("reviewer:") for n in plan_none["notes"]), plan_none["notes"])

    def test_project_override_review_rules_is_refused(self):
        self.write_key()
        task_file = self.write_task()
        self.server.response_body = jev_answer(
            choice="rule_2",
            confidence=0.9,
            review=review_answer(choice="rule_2", confidence=0.88),
        )
        override = {
            "reviewRules": [
                {"review": "none", "when": "PROJECT_OVERRIDE_NONE_WHEN"},
                {"review": "required", "when": "PROJECT_OVERRIDE_REQ_WHEN"},
            ]
        }
        out = self.run_plan("--format", "json", "--task", str(task_file), override=override)
        self.assertEqual(out.returncode, 2, (out.stdout, out.stderr))
        self.assertEqual(out.stdout, "")
        self.assertIn(str((self.project / ".agents/roles.json").resolve()), out.stderr)
        self.assertIn("cannot change reviewRules", out.stderr)
        self.assertEqual(self.server.requests, [])

    def test_text_and_json_output_include_review_note_after_tier_note_and_omit_without_task(self):
        self.write_key()
        task_file = self.write_task()
        self.server.response_body = jev_answer(
            choice="rule_2",
            confidence=0.88,
            review=review_answer(choice="rule_1", confidence=0.95),
        )

        out_text = self.run_plan("--format", "text", "--task", str(task_file))
        self.assertEqual(out_text.returncode, 0, out_text.stderr)
        lines = out_text.stdout.splitlines()
        tier_lines = [i for i, l in enumerate(lines) if l.startswith("  Note: tier: ")]
        review_lines = [i for i, l in enumerate(lines) if l.startswith("  Note: review: none (Jev, confidence 0.95)")]
        self.assertEqual(len(tier_lines), 1, out_text.stdout)
        self.assertEqual(len(review_lines), 1, out_text.stdout)
        self.assertLess(tier_lines[0], review_lines[0], out_text.stdout)
        self.assertTrue(out_text.stdout.rstrip().endswith("Approve?"), out_text.stdout)

        out_json = self.run_plan("--format", "json", "--task", str(task_file))
        self.assertEqual(out_json.returncode, 0, out_json.stderr)
        plan = json.loads(out_json.stdout)
        review = self.require_review(plan)
        self.assertEqual(
            review,
            {
                "decision": "none",
                "status": "clear",
                "confidence": 0.95,
                "source": "jev",
                "reason": None,
            },
        )

        # Without --task: no review key and no review note.
        out_no_task_json = self.run_plan("--format", "json", "implementer-routine")
        self.assertEqual(out_no_task_json.returncode, 0, out_no_task_json.stderr)
        plan_no_task = json.loads(out_no_task_json.stdout)
        self.assertNotIn("review", plan_no_task)
        self.assertFalse(any(n.startswith("review: ") for n in plan_no_task["notes"]), plan_no_task["notes"])

        out_no_task_text = self.run_plan("--format", "text", "implementer-routine")
        self.assertEqual(out_no_task_text.returncode, 0, out_no_task_text.stderr)
        self.assertNotIn("Note: review:", out_no_task_text.stdout)


if __name__ == "__main__":
    unittest.main()
