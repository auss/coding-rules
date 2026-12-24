import json
import os
import tempfile
import unittest
from pathlib import Path

import test_tier
from test_plan_workers import quota
from test_review_rule import NONE_WHEN, REVIEW_RULES, review_answer
from test_tier import (
    FakeJevServer,
    ROLES_WITH_TIERS,
    TIER_RULES,
    jev_answer,
)

TEST_RULES = [
    {
        "tests": "none",
        "min_confidence": 0.9,
        "when": "No testable behavior: the change edits only documents, instructions, comments, or wording.",
    },
    {
        "tests": "required",
        "when": "Testable behavior: the change alters what a script, hook, program, or configuration does.",
    },
]

ROLES_WITH_TESTS = {
    **ROLES_WITH_TIERS,
    "reviewRules": REVIEW_RULES,
    "testRules": TEST_RULES,
    "roles": {
        **ROLES_WITH_TIERS["roles"],
        "implementer-routine": [
            {"model": "glm-5.3", "effort": "high", "family": "glm", "quota": "zai", "testsFirst": True},
            {"model": "claude-sonnet-5-6", "effort": "low", "family": "claude", "quota": "claude"},
            {"model": "gpt-6.2-sol", "effort": "low", "family": "gpt", "quota": "codex"},
        ],
    },
}

TESTS_KEYS = {"decision", "status", "confidence", "source", "reason"}


def tests_answer(choice="rule_1", confidence=0.95, probabilities=None):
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


class TestsRuleTests(unittest.TestCase):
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
        self.roles_path.write_text(json.dumps(ROLES_WITH_TESTS))
        self.quota_path = self.root / "quota.json"
        self.quota_path.write_text(json.dumps(quota(zai=95, claude=80, codex=70, agy=60)))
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

    def require_tests(self, plan):
        self.assertIn("tests", plan)
        tests = plan["tests"]
        self.assertIsInstance(tests, dict)
        self.assertEqual(set(tests.keys()), TESTS_KEYS)
        return tests

    def get_tests_note(self, plan):
        self.assertTrue(plan["notes"], "expected notes in plan")
        self.assertTrue(plan["notes"][0].startswith("tier: "), plan["notes"])
        review_matches = [i for i, n in enumerate(plan["notes"]) if n.startswith("review: ")]
        matches = [n for n in plan["notes"] if n.startswith("tests: ")]
        self.assertEqual(len(matches), 1, plan["notes"])
        tests_idx = plan["notes"].index(matches[0])
        if review_matches:
            self.assertGreater(tests_idx, review_matches[0], plan["notes"])
        else:
            self.assertGreater(tests_idx, 0, plan["notes"])
        return matches[0]

    def test_decisions_for_none_floors_malformed_missing_required_and_default_keep_tier_and_review_identical(self):
        self.write_key()
        task_file = self.write_task(request="Update docs wording.", spec="1 doc file.")
        rev = review_answer(choice="rule_2", confidence=0.88)

        cases = [
            (
                "none_095",
                tests_answer(choice="rule_1", confidence=0.95),
                "none",
                "clear",
                0.95,
                "jev",
                True,
                "tests: none (Jev, confidence 0.95)",
                None,
                [("implementer-routine", "claude-sonnet-5-6")],
            ),
            (
                "none_090_confidence_not_probability",
                tests_answer(
                    choice="rule_1",
                    confidence=0.9,
                    probabilities={"rule_1": 0.85, "rule_2": 0.1, "default": 0.05},
                ),
                "none",
                "clear",
                0.9,
                "jev",
                True,
                "tests: none (Jev, confidence 0.9)",
                None,
                [("implementer-routine", "claude-sonnet-5-6")],
            ),
            (
                "none_085_below_floor_even_with_high_probability",
                tests_answer(
                    choice="rule_1",
                    confidence=0.85,
                    probabilities={"rule_1": 0.92, "rule_2": 0.05, "default": 0.03},
                ),
                "required",
                "ambiguous",
                0.85,
                "jev",
                False,
                "tests: required (",
                "0.85",
                [("test-writer", "claude-sonnet-5-6"), ("implementer-routine", "glm-5.3")],
            ),
            (
                "malformed_tests_answer",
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
                "tests: required (",
                None,
                [("test-writer", "claude-sonnet-5-6"), ("implementer-routine", "glm-5.3")],
            ),
            (
                "missing_tests_answer",
                None,
                "required",
                "error",
                None,
                "jev",
                False,
                "tests: required (",
                None,
                [("test-writer", "claude-sonnet-5-6"), ("implementer-routine", "glm-5.3")],
            ),
            (
                "required_088",
                tests_answer(choice="rule_2", confidence=0.88),
                "required",
                "clear",
                0.88,
                "jev",
                True,
                "tests: required (Jev, confidence 0.88)",
                None,
                [("test-writer", "claude-sonnet-5-6"), ("implementer-routine", "glm-5.3")],
            ),
            (
                "required_low_confidence_045",
                tests_answer(choice="rule_2", confidence=0.45),
                "required",
                "clear",
                0.45,
                "jev",
                True,
                "tests: required (Jev, confidence 0.45)",
                None,
                [("test-writer", "claude-sonnet-5-6"), ("implementer-routine", "glm-5.3")],
            ),
            (
                "default_070",
                tests_answer(choice="default", confidence=0.7),
                "required",
                "clear",
                0.7,
                "jev",
                True,
                "tests: required (Jev, confidence 0.7)",
                None,
                [("test-writer", "claude-sonnet-5-6"), ("implementer-routine", "glm-5.3")],
            ),
        ]

        baseline_tier = None
        baseline_review = None

        for label, tst, decision, status, conf, source, clear, note_prefix, note_contains, expected_workers in cases:
            with self.subTest(case=label):
                self.server.response_body = jev_answer(choice="rule_2", confidence=0.88, review=rev, tests=tst)
                out = self.run_plan("--format", "json", "--task", str(task_file))
                self.assertEqual(out.returncode, 0, out.stderr)
                plan = json.loads(out.stdout)

                if baseline_tier is None:
                    baseline_tier = plan["tier"]
                    baseline_review = plan["review"]
                else:
                    self.assertEqual(plan["tier"], baseline_tier)
                    self.assertEqual(plan["review"], baseline_review)

                self.assertEqual([(w["role"], w["model"]) for w in plan["workers"]], expected_workers)

                tests = self.require_tests(plan)
                self.assertEqual(tests["decision"], decision)
                self.assertEqual(tests["status"], status)
                self.assertEqual(tests["confidence"], conf)
                self.assertEqual(tests["source"], source)
                if clear:
                    self.assertIsNone(tests["reason"])
                else:
                    self.assertIsInstance(tests["reason"], str)
                    self.assertTrue(tests["reason"].strip())

                note = self.get_tests_note(plan)
                self.assertTrue(note.startswith(note_prefix), note)
                if note_contains is not None:
                    self.assertIn(note_contains, note)

    def test_explicit_test_writer_after_none_is_still_planned_with_note_and_non_tests_first_implementer(self):
        self.write_key()
        task_file = self.write_task()
        self.server.response_body = jev_answer(
            choice="rule_2",
            confidence=0.9,
            review=review_answer(choice="rule_2", confidence=0.88),
            tests=tests_answer(choice="rule_1", confidence=0.95),
        )
        out = self.run_plan("--format", "json", "--task", str(task_file), "test-writer")
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        tests = self.require_tests(plan)
        self.assertEqual(tests["decision"], "none")
        self.assertEqual(
            [(w["role"], w["model"]) for w in plan["workers"]],
            [("implementer-routine", "claude-sonnet-5-6"), ("test-writer", "gpt-6-luna")],
        )
        self.assertIn(
            "test-writer: planned by the orchestrator, although Jev found no testable behavior",
            plan["notes"],
        )

    def test_no_tests_option_with_no_key_and_http_error_matches_clear_none_workers_and_shows_reason(self):
        task_file = self.write_task()

        # Capture clear "none" workers first for comparison.
        self.write_key()
        self.server.response_body = jev_answer(
            choice="rule_2",
            confidence=0.9,
            review=review_answer(choice="rule_2", confidence=0.88),
            tests=tests_answer(choice="rule_1", confidence=0.95),
        )
        out_clear = self.run_plan("--format", "json", "--task", str(task_file))
        self.assertEqual(out_clear.returncode, 0, out_clear.stderr)
        clear_workers = json.loads(out_clear.stdout)["workers"]
        self.assertEqual([(w["role"], w["model"]) for w in clear_workers], [("implementer-routine", "claude-sonnet-5-6")])

        # 1. No key with --no-tests "docs only"
        (self.home / ".config/coding-rules/env").unlink()
        self.server.requests.clear()
        out_nokey_json = self.run_plan(
            "--format", "json", "--task", str(task_file), "--no-tests", "docs only", "implementer-routine"
        )
        self.assertEqual(out_nokey_json.returncode, 0, out_nokey_json.stderr)
        self.assertEqual(self.server.requests, [])
        plan_nokey = json.loads(out_nokey_json.stdout)
        self.assertEqual(plan_nokey["workers"], clear_workers)
        tests_nokey = self.require_tests(plan_nokey)
        self.assertEqual(
            tests_nokey,
            {
                "decision": "none",
                "status": "off",
                "confidence": None,
                "source": "orchestrator",
                "reason": "docs only",
            },
        )
        note_nokey = self.get_tests_note(plan_nokey)
        self.assertTrue(note_nokey.startswith("tests: none (orchestrator: docs only; Jev skipped: "), note_nokey)

        out_nokey_text = self.run_plan(
            "--format", "text", "--task", str(task_file), "--no-tests", "docs only", "implementer-routine"
        )
        self.assertEqual(out_nokey_text.returncode, 0, out_nokey_text.stderr)
        self.assertIn("Note: tests: none (orchestrator: docs only; Jev skipped: ", out_nokey_text.stdout)

        # 2. HTTP error with --no-tests "docs only"
        self.write_key()
        self.server.status = 500
        out_http_json = self.run_plan(
            "--format", "json", "--task", str(task_file), "--no-tests", "docs only", "implementer-routine"
        )
        self.assertEqual(out_http_json.returncode, 0, out_http_json.stderr)
        plan_http = json.loads(out_http_json.stdout)
        self.assertEqual(plan_http["workers"], clear_workers)
        tests_http = self.require_tests(plan_http)
        self.assertEqual(
            tests_http,
            {
                "decision": "none",
                "status": "error",
                "confidence": None,
                "source": "orchestrator",
                "reason": "docs only",
            },
        )
        note_http = self.get_tests_note(plan_http)
        self.assertEqual(note_http, "tests: none (orchestrator: docs only; Jev skipped: http 500)")

        out_http_text = self.run_plan(
            "--format", "text", "--task", str(task_file), "--no-tests", "docs only", "implementer-routine"
        )
        self.assertEqual(out_http_text.returncode, 0, out_http_text.stderr)
        self.assertIn("Note: tests: none (orchestrator: docs only; Jev skipped: http 500)", out_http_text.stdout)

    def test_no_tests_refused_when_jev_answered(self):
        self.write_key()
        task_file = self.write_task()
        for label, tst in (
            ("required", tests_answer(choice="rule_2", confidence=0.9)),
            ("none", tests_answer(choice="rule_1", confidence=0.95)),
        ):
            with self.subTest(case=label):
                self.server.response_body = jev_answer(
                    choice="rule_2",
                    confidence=0.9,
                    review=review_answer(choice="rule_2", confidence=0.88),
                    tests=tst,
                )
                out = self.run_plan("--task", str(task_file), "--no-tests", "docs only")
                self.assertEqual(out.returncode, 2, out.stdout)
                self.assertNotIn("unrecognized arguments", out.stderr)
                lower = out.stderr.lower()
                self.assertIn("owner", lower, out.stderr)
                self.assertIn("launch plan", lower, out.stderr)

    def test_no_tests_refused_for_empty_blank_missing_task_and_explicit_test_writer(self):
        task_file = self.write_task()

        for label, reason in (("empty", ""), ("blank", "   ")):
            with self.subTest(case=label):
                out = self.run_plan("--task", str(task_file), "--no-tests", reason, "implementer-routine")
                self.assertEqual(out.returncode, 2, out.stdout)
                self.assertNotIn("unrecognized arguments", out.stderr)
                self.assertIn("--no-tests", out.stderr)
                self.assertIn("reason", out.stderr.lower())

        with self.subTest(case="without_task"):
            out = self.run_plan("--no-tests", "docs only", "implementer-routine")
            self.assertEqual(out.returncode, 2, out.stdout)
            self.assertNotIn("unrecognized arguments", out.stderr)
            self.assertIn("--task", out.stderr)

        with self.subTest(case="with_explicit_test_writer"):
            out = self.run_plan(
                "--task", str(task_file), "--no-tests", "docs only", "implementer-routine", "test-writer"
            )
            self.assertEqual(out.returncode, 2, out.stdout)
            self.assertNotIn("unrecognized arguments", out.stderr)
            self.assertIn("test-writer", out.stderr)

    def test_jev_skipped_without_no_tests_keeps_todays_workers_and_names_no_tests(self):
        task_file = self.write_task()

        # No key -> status "off"
        out_nokey = self.run_plan("--format", "json", "--task", str(task_file), "implementer-routine")
        self.assertEqual(out_nokey.returncode, 0, out_nokey.stderr)
        self.assertEqual(self.server.requests, [])
        plan_nokey = json.loads(out_nokey.stdout)
        self.assertEqual(
            [(w["role"], w["model"]) for w in plan_nokey["workers"]],
            [("test-writer", "claude-sonnet-5-6"), ("implementer-routine", "glm-5.3")],
        )
        tests_nokey = self.require_tests(plan_nokey)
        self.assertEqual(tests_nokey["decision"], "orchestrator")
        self.assertEqual(tests_nokey["status"], "off")
        self.assertIsNone(tests_nokey["confidence"])
        self.assertEqual(tests_nokey["source"], "jev-skipped")
        self.assertIsInstance(tests_nokey["reason"], str)
        self.assertTrue(tests_nokey["reason"].strip())
        note_nokey = self.get_tests_note(plan_nokey)
        self.assertTrue(note_nokey.startswith("tests: Jev skipped ("), note_nokey)
        self.assertIn("orchestrator", note_nokey)
        self.assertIn("--no-tests", note_nokey)

        # HTTP 500 -> status "error"
        self.write_key()
        self.server.status = 500
        out_http = self.run_plan("--format", "json", "--task", str(task_file), "implementer-routine")
        self.assertEqual(out_http.returncode, 0, out_http.stderr)
        plan_http = json.loads(out_http.stdout)
        self.assertEqual(
            [(w["role"], w["model"]) for w in plan_http["workers"]],
            [("test-writer", "claude-sonnet-5-6"), ("implementer-routine", "glm-5.3")],
        )
        tests_http = self.require_tests(plan_http)
        self.assertEqual(tests_http["decision"], "orchestrator")
        self.assertEqual(tests_http["status"], "error")
        self.assertIsNone(tests_http["confidence"])
        self.assertEqual(tests_http["source"], "jev-skipped")
        self.assertIn("http 500", tests_http["reason"])
        note_http = self.get_tests_note(plan_http)
        self.assertTrue(note_http.startswith("tests: Jev skipped (http 500)"), note_http)
        self.assertIn("orchestrator", note_http)
        self.assertIn("--no-tests", note_http)

    def test_malformed_test_rules_exit_2_before_any_request(self):
        self.write_key()
        task_file = self.write_task()
        bad_cases = [
            ("not_a_list", {"tests": "none", "when": "x"}),
            ("missing_tests", [{"when": "x"}]),
            ("unknown_tests", [{"tests": "optional", "when": "x"}]),
            ("non_dict_entry", ["none"]),
            ("listed_twice", [{"tests": "none", "when": "x"}, {"tests": "none", "when": "y"}]),
            ("missing_when", [{"tests": "none"}]),
            ("empty_when", [{"tests": "none", "when": "   "}]),
            ("min_confidence_none_below_09", [{"tests": "none", "when": "x", "min_confidence": 0.8}]),
            ("min_confidence_gt_1", [{"tests": "none", "when": "x", "min_confidence": 1.5}]),
            ("min_confidence_lt_0", [{"tests": "none", "when": "x", "min_confidence": -0.1}]),
            ("min_confidence_string", [{"tests": "none", "when": "x", "min_confidence": "0.9"}]),
            ("min_confidence_bool", [{"tests": "none", "when": "x", "min_confidence": True}]),
        ]
        for label, bad_rules in bad_cases:
            with self.subTest(case=label):
                out = self.run_plan(
                    "--task",
                    str(task_file),
                    "implementer-routine",
                    roles={**ROLES_WITH_TESTS, "testRules": bad_rules},
                )
                self.assertEqual(out.returncode, 2, (label, out.stdout))
                self.assertIn("testRules", out.stderr)
        self.assertEqual(self.server.requests, [])

    def test_request_body_sends_three_questions_in_one_post(self):
        self.write_key()
        self.server.response_body = jev_answer(
            choice="rule_2",
            confidence=0.9,
            review=review_answer(choice="rule_2", confidence=0.88),
            tests=tests_answer(choice="rule_2", confidence=0.91),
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
                "SECRET_NOTES_MARKER_DO_NOT_SEND\n"
            )
        )
        out = self.run_plan("--format", "json", "--task", str(task_file))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(self.server.requests), 1)
        req = self.server.requests[0]
        self.assertEqual(req["path"], "/v1/systemone")
        body = req["json"]
        self.assertEqual(set(body.keys()), {"model", "state", "questions"})
        self.assertEqual(set(body["questions"].keys()), {"rule", "review", "tests"})
        q_tests = body["questions"]["tests"]
        self.assertEqual(q_tests["type"], "choice")
        self.assertIsInstance(q_tests["instructions"], str)
        self.assertTrue(q_tests["instructions"].strip())
        self.assertEqual(
            q_tests["criteria"],
            {
                "rule_1": TEST_RULES[0]["when"],
                "rule_2": TEST_RULES[1]["when"],
                "default": NONE_WHEN,
            },
        )
        self.assertNotIn("SECRET_NOTES_MARKER_DO_NOT_SEND", req["raw_body"])
        self.assertNotIn("min_confidence", req["raw_body"])

    def test_no_test_rules_in_table_omits_tests_question_and_note_and_keeps_todays_workers(self):
        self.write_key()
        task_file = self.write_task()
        self.server.response_body = jev_answer(
            choice="rule_2",
            confidence=0.9,
            review=review_answer(choice="rule_2", confidence=0.88),
        )
        roles_without_test_rules = {k: v for k, v in ROLES_WITH_TESTS.items() if k != "testRules"}
        out = self.run_plan("--format", "json", "--task", str(task_file), roles=roles_without_test_rules)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(self.server.requests), 1)
        self.assertEqual(set(self.server.requests[0]["json"]["questions"].keys()), {"rule", "review"})

        plan = json.loads(out.stdout)
        self.assertEqual(
            [(w["role"], w["model"]) for w in plan["workers"]],
            [("test-writer", "claude-sonnet-5-6"), ("implementer-routine", "glm-5.3")],
        )
        tests = self.require_tests(plan)
        self.assertEqual(tests["decision"], "required")
        self.assertEqual(tests["status"], "off")
        self.assertIsNone(tests["confidence"])
        self.assertEqual(tests["source"], "role-table")
        self.assertIsInstance(tests["reason"], str)
        self.assertTrue(tests["reason"].strip())
        self.assertFalse(any(n.startswith("tests: ") for n in plan["notes"]), plan["notes"])

    def test_project_override_test_rules_is_refused(self):
        self.write_key()
        task_file = self.write_task()
        self.server.response_body = jev_answer(
            choice="rule_2",
            confidence=0.9,
            review=review_answer(choice="rule_2", confidence=0.88),
            tests=tests_answer(choice="rule_2", confidence=0.88),
        )
        override = {
            "testRules": [
                {"tests": "none", "when": "PROJECT_OVERRIDE_NONE_WHEN"},
                {"tests": "required", "when": "PROJECT_OVERRIDE_REQ_WHEN"},
            ]
        }
        out = self.run_plan("--format", "json", "--task", str(task_file), override=override)
        self.assertEqual(out.returncode, 2, (out.stdout, out.stderr))
        self.assertEqual(out.stdout, "")
        self.assertIn(str((self.project / ".agents/roles.json").resolve()), out.stderr)
        self.assertIn("cannot change testRules", out.stderr)
        self.assertEqual(self.server.requests, [])

    def test_text_output_orders_tests_note_after_tier_and_review_and_omits_without_task(self):
        self.write_key()
        task_file = self.write_task()
        self.server.response_body = jev_answer(
            choice="rule_2",
            confidence=0.88,
            review=review_answer(choice="rule_2", confidence=0.9),
            tests=tests_answer(choice="rule_1", confidence=0.95),
        )

        out_text = self.run_plan("--format", "text", "--task", str(task_file))
        self.assertEqual(out_text.returncode, 0, out_text.stderr)
        lines = out_text.stdout.splitlines()
        tier_lines = [i for i, l in enumerate(lines) if l.startswith("  Note: tier: ")]
        review_lines = [i for i, l in enumerate(lines) if l.startswith("  Note: review: ")]
        tests_lines = [i for i, l in enumerate(lines) if l.startswith("  Note: tests: none (Jev, confidence 0.95)")]
        self.assertEqual(len(tier_lines), 1, out_text.stdout)
        self.assertEqual(len(review_lines), 1, out_text.stdout)
        self.assertEqual(len(tests_lines), 1, out_text.stdout)
        self.assertLess(tier_lines[0], review_lines[0], out_text.stdout)
        self.assertLess(review_lines[0], tests_lines[0], out_text.stdout)
        self.assertTrue(out_text.stdout.rstrip().endswith("Approve?"), out_text.stdout)

        # Without --task: no tests key and no tests note.
        out_no_task_json = self.run_plan("--format", "json", "implementer-routine")
        self.assertEqual(out_no_task_json.returncode, 0, out_no_task_json.stderr)
        plan_no_task = json.loads(out_no_task_json.stdout)
        self.assertNotIn("tests", plan_no_task)
        self.assertFalse(any(n.startswith("tests: ") for n in plan_no_task["notes"]), plan_no_task["notes"])

        out_no_task_text = self.run_plan("--format", "text", "implementer-routine")
        self.assertEqual(out_no_task_text.returncode, 0, out_no_task_text.stderr)
        self.assertNotIn("Note: tests:", out_no_task_text.stdout)


if __name__ == "__main__":
    unittest.main()
