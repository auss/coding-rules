import copy
import json
import unittest
from pathlib import Path

import test_machine_families
from test_plan_workers import GLOBAL, quota

REPO_ROLES = json.loads((Path(__file__).resolve().parent.parent / "roles.json").read_text())


class SingleFamilyTests(unittest.TestCase):
    setUp = test_machine_families.MachineFamiliesTests.setUp
    tearDown = test_machine_families.MachineFamiliesTests.tearDown
    write_file = test_machine_families.MachineFamiliesTests.write_file
    run_plan = test_machine_families.MachineFamiliesTests.run_plan
    make_repo_with_change = test_machine_families.MachineFamiliesTests.make_repo_with_change
    run_review_plan_only = test_machine_families.MachineFamiliesTests.run_review_plan_only

    def test_r1_single_family_non_author_reviewer_keeps_existing_note(self):
        cases = [
            (
                "machine",
                {"families": ["claude"]},
                None,
                "reviewer: no cross-family review, only claude is allowed here; claude-opus-5-6 reviews instead",
            ),
            (
                "project_override",
                None,
                {"families": ["claude"]},
                "reviewer: no cross-family review, the project allows only claude; claude-opus-5-6 reviews instead",
            ),
        ]
        for label, machine, override, expected_note in cases:
            with self.subTest(scope=label):
                out = self.run_plan(
                    "--author-model", "claude-sonnet-5-6", "reviewer",
                    machine=machine,
                    override=override,
                    quota_data=quota(codex=90, claude=50),
                )
                self.assertEqual(out.returncode, 0, out.stderr)
                plan = json.loads(out.stdout)
                self.assertEqual([(w["role"], w["model"]) for w in plan["workers"]],
                                 [("reviewer", "claude-opus-5-6")])
                self.assertIn(expected_note, plan["notes"])
                self.assertIsNone(plan["reviewerFallback"])

    def test_r2_single_family_all_reviewers_are_authors_uses_fresh_session(self):
        cases = [
            (
                "machine_author_flag",
                ("--author-model", "claude-opus-5-6", "reviewer"),
                {"families": ["claude"]},
                None,
                [("reviewer", "claude-opus-5-6")],
                "reviewer: no cross-family review, only claude is allowed here; "
                "every reviewer model wrote part of the change, so a fresh claude-opus-5-6 session reviews",
            ),
            (
                "project_override_author_flag",
                ("--author-model", "claude-opus-5-6", "reviewer"),
                None,
                {"families": ["claude"]},
                [("reviewer", "claude-opus-5-6")],
                "reviewer: no cross-family review, the project allows only claude; "
                "every reviewer model wrote part of the change, so a fresh claude-opus-5-6 session reviews",
            ),
            (
                "machine_planned_writer",
                ("implementer-hard", "reviewer"),
                {"families": ["gpt"]},
                None,
                [("implementer-hard", "gpt-6.2-sol"), ("reviewer", "gpt-6.2-sol")],
                "reviewer: no cross-family review, only gpt is allowed here; "
                "every reviewer model wrote part of the change, so a fresh gpt-6.2-sol session reviews",
            ),
        ]
        for label, args, machine, override, expected_workers, expected_note in cases:
            with self.subTest(case=label):
                out = self.run_plan(
                    *args,
                    machine=machine,
                    override=override,
                    quota_data=quota(codex=50, claude=50),
                )
                self.assertEqual(out.returncode, 0, out.stderr)
                plan = json.loads(out.stdout)
                self.assertEqual([(w["role"], w["model"]) for w in plan["workers"]], expected_workers)
                self.assertIn(expected_note, plan["notes"])
                self.assertIsNone(plan["reviewerFallback"])

    def test_r2_single_family_fresh_session_prefers_minor_author_then_normal_ranking(self):
        table = copy.deepcopy(GLOBAL)
        table["roles"]["reviewer"].append(
            {"model": "claude-sonnet-5-6", "effort": "medium", "family": "claude", "quota": "claude"}
        )
        table["roles"]["scout"].append(
            {"model": "claude-haiku-5-5", "effort": "low", "family": "claude", "quota": "claude"}
        )

        # Explicit --minor-author chooses that reviewer candidate over the higher-ranked candidate.
        out_minor = self.run_plan(
            "--author-model", "claude-opus-5-6",
            "--author-model", "claude-sonnet-5-6",
            "--minor-author", "claude-sonnet-5-6",
            "reviewer",
            roles=table,
            machine={"families": ["claude"]},
            quota_data=quota(claude=50),
        )
        self.assertEqual(out_minor.returncode, 0, out_minor.stderr)
        plan_minor = json.loads(out_minor.stdout)
        self.assertEqual([(w["role"], w["model"]) for w in plan_minor["workers"]],
                         [("reviewer", "claude-sonnet-5-6")])
        self.assertIn(
            "reviewer: no cross-family review, only claude is allowed here; "
            "every reviewer model wrote part of the change, so a fresh claude-sonnet-5-6 session reviews",
            plan_minor["notes"],
        )
        self.assertIsNone(plan_minor["reviewerFallback"])

        # Without --minor-author, the first --author-model is preferred when it is a reviewer candidate.
        out_default = self.run_plan(
            "--author-model", "claude-sonnet-5-6",
            "--author-model", "claude-opus-5-6",
            "reviewer",
            roles=table,
            machine={"families": ["claude"]},
            quota_data=quota(claude=50),
        )
        self.assertEqual(out_default.returncode, 0, out_default.stderr)
        plan_default = json.loads(out_default.stdout)
        self.assertEqual([(w["role"], w["model"]) for w in plan_default["workers"]],
                         [("reviewer", "claude-sonnet-5-6")])
        self.assertIn(
            "reviewer: no cross-family review, only claude is allowed here; "
            "every reviewer model wrote part of the change, so a fresh claude-sonnet-5-6 session reviews",
            plan_default["notes"],
        )
        self.assertIsNone(plan_default["reviewerFallback"])

        # When the minor author is not a reviewer candidate, normal ranking decides (claude-opus-5-6 is first).
        out_rank = self.run_plan(
            "--author-model", "claude-haiku-5-5",
            "--author-model", "claude-opus-5-6",
            "--author-model", "claude-sonnet-5-6",
            "reviewer",
            roles=table,
            machine={"families": ["claude"]},
            quota_data=quota(claude=50),
        )
        self.assertEqual(out_rank.returncode, 0, out_rank.stderr)
        plan_rank = json.loads(out_rank.stdout)
        self.assertEqual([(w["role"], w["model"]) for w in plan_rank["workers"]],
                         [("reviewer", "claude-opus-5-6")])
        self.assertIn(
            "reviewer: no cross-family review, only claude is allowed here; "
            "every reviewer model wrote part of the change, so a fresh claude-opus-5-6 session reviews",
            plan_rank["notes"],
        )
        self.assertIsNone(plan_rank["reviewerFallback"])

    def test_r2_review_change_plan_only_uses_fresh_session_for_single_family(self):
        repo = self.make_repo_with_change()
        out = self.run_review_plan_only(
            repo,
            "--author-model", "claude-opus-5-6",
            machine={"families": ["claude"]},
            quota_data=quota(codex=95, claude=50),
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual((plan["reviewer"]["model"], plan["reviewer"]["family"]),
                         ("claude-opus-5-6", "claude"))
        self.assertIsNone(plan["reviewerFallback"])
        self.assertIn(
            "reviewer: no cross-family review, only claude is allowed here; "
            "every reviewer model wrote part of the change, so a fresh claude-opus-5-6 session reviews",
            plan["notes"],
        )

    def test_r3_single_family_no_reviewer_requested_carries_r2_note_when_writers_planned(self):
        out_machine = self.run_plan(
            "implementer-hard",
            machine={"families": ["gpt"]},
            quota_data=quota(codex=50),
        )
        self.assertEqual(out_machine.returncode, 0, out_machine.stderr)
        plan_m = json.loads(out_machine.stdout)
        self.assertEqual([(w["role"], w["model"]) for w in plan_m["workers"]],
                         [("implementer-hard", "gpt-6.2-sol")])
        self.assertIsNone(plan_m["reviewerFallback"])
        self.assertIn(
            "reviewer: no cross-family review, only gpt is allowed here; "
            "every reviewer model wrote part of the change, so a fresh gpt-6.2-sol session reviews",
            plan_m["notes"],
        )

        out_override = self.run_plan(
            "--author-model", "claude-opus-5-6", "implementer-hard",
            override={"families": ["claude"]},
            quota_data=quota(claude=50),
        )
        self.assertEqual(out_override.returncode, 0, out_override.stderr)
        plan_o = json.loads(out_override.stdout)
        self.assertEqual([(w["role"], w["model"]) for w in plan_o["workers"]],
                         [("implementer-hard", "claude-sonnet-5-6")])
        self.assertIsNone(plan_o["reviewerFallback"])
        self.assertIn(
            "reviewer: no cross-family review, the project allows only claude; "
            "every reviewer model wrote part of the change, so a fresh claude-opus-5-6 session reviews",
            plan_o["notes"],
        )

        # When no writer is planned, no reviewer note is added.
        table = copy.deepcopy(GLOBAL)
        table["roles"]["scout"].append(
            {"model": "claude-haiku-5-5", "effort": "low", "family": "claude", "quota": "claude"}
        )
        out_scout = self.run_plan(
            "--author-model", "claude-opus-5-6", "scout",
            roles=table,
            machine={"families": ["claude"]},
            quota_data=quota(claude=50),
        )
        self.assertEqual(out_scout.returncode, 0, out_scout.stderr)
        plan_s = json.loads(out_scout.stdout)
        self.assertFalse(any(n.startswith("reviewer:") for n in plan_s["notes"]), plan_s["notes"])

    def test_r3_single_family_no_reviewer_requested_names_fresh_session_that_will_review(self):
        out = self.run_plan(
            "--author-model", "gpt-6.2-sol", "implementer-routine",
            roles=REPO_ROLES, machine={"families": ["gpt"]}, quota_data=quota(codex=50),
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual([(w["role"], w["model"]) for w in plan["workers"]],
                         [("implementer-routine", "gpt-6.2-sol")])
        self.assertIn(
            "reviewer: no cross-family review, only gpt is allowed here; "
            "every reviewer model wrote part of the change, so a fresh gpt-6.2-sol session reviews",
            plan["notes"],
        )

    def test_r3_single_family_no_reviewer_requested_names_the_other_model_that_will_review(self):
        out = self.run_plan(
            "--author-model", "claude-sonnet-5-6", "implementer-routine",
            roles=REPO_ROLES, machine={"families": ["claude"]}, quota_data=quota(claude=50),
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual([(w["role"], w["model"]) for w in plan["workers"]],
                         [("implementer-routine", "claude-sonnet-5-6")])
        self.assertIn("reviewer: no cross-family review, only claude is allowed here; claude-opus-5-6 reviews instead",
                      plan["notes"])

    def test_tests_first_note_does_not_ask_for_another_family_when_one_is_allowed(self):
        out = self.run_plan(
            "implementer-routine",
            roles=REPO_ROLES, machine={"families": ["glm"]}, quota_data=quota(zai=50),
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("implementer-routine: zai-coding-plan/glm-5.4 works tests first, "
                      "but no test writer is available", json.loads(out.stdout)["notes"])

    def test_r4_single_family_non_author_fails_capacity_falls_back_to_fresh_author_session(self):
        table = copy.deepcopy(GLOBAL)
        table["limits"]["quotaFloor"] = 10
        table["roles"]["reviewer"].append(
            {"model": "claude-sonnet-5-6", "effort": "medium", "family": "claude", "quota": "sonnet"}
        )
        cases = [
            (
                "machine",
                {"families": ["claude"]},
                None,
                "reviewer: no cross-family review, only claude is allowed here; "
                "no other model passes the capacity check, so a fresh claude-opus-5-6 session reviews",
            ),
            (
                "project_override",
                None,
                {"families": ["claude"]},
                "reviewer: no cross-family review, the project allows only claude; "
                "no other model passes the capacity check, so a fresh claude-opus-5-6 session reviews",
            ),
        ]
        for label, machine, override, expected_note in cases:
            with self.subTest(scope=label):
                out = self.run_plan(
                    "--author-model", "claude-opus-5-6", "reviewer",
                    roles=table,
                    machine=machine,
                    override=override,
                    quota_data=quota(claude=50, sonnet=5),
                )
                self.assertEqual(out.returncode, 0, out.stderr)
                plan = json.loads(out.stdout)
                [rev] = plan["workers"]
                self.assertEqual((rev["role"], rev["model"]), ("reviewer", "claude-opus-5-6"))
                self.assertEqual(rev["capacityCheck"], {"passed": True, "failed": []})
                self.assertIsNone(plan["reviewerFallback"])
                self.assertIn(expected_note, plan["notes"])

    def test_t1_single_family_non_author_test_writer_writes_tests(self):
        cases = [
            (
                "machine_author_flag",
                ("--author-model", "claude-opus-5-6", "test-writer"),
                {"families": ["claude"]},
                None,
                [("test-writer", "claude-sonnet-5-6")],
                "test-writer: no other family, only claude is allowed here; claude-sonnet-5-6 writes the tests instead",
            ),
            (
                "project_override_author_flag",
                ("--author-model", "claude-opus-5-6", "test-writer"),
                None,
                {"families": ["claude"]},
                [("test-writer", "claude-sonnet-5-6")],
                "test-writer: no other family, the project allows only claude; claude-sonnet-5-6 writes the tests instead",
            ),
            (
                "machine_with_planned_implementer",
                ("implementer-hard", "test-writer"),
                {"families": ["gpt"]},
                None,
                [("implementer-hard", "gpt-6.2-sol"), ("test-writer", "gpt-6-luna")],
                "test-writer: no other family, only gpt is allowed here; gpt-6-luna writes the tests instead",
            ),
        ]
        for label, args, machine, override, expected_workers, expected_note in cases:
            with self.subTest(case=label):
                out = self.run_plan(
                    *args,
                    machine=machine,
                    override=override,
                    quota_data=quota(codex=50, claude=50),
                )
                self.assertEqual(out.returncode, 0, out.stderr)
                plan = json.loads(out.stdout)
                self.assertEqual([(w["role"], w["model"]) for w in plan["workers"]], expected_workers)
                self.assertIn(expected_note, plan["notes"])

    def test_t2_single_family_author_test_writer_allowed_only_when_not_planned_implementer(self):
        # All test-writer candidates are author models, but claude-opus-5-6 is not the planned implementer's model.
        table = copy.deepcopy(GLOBAL)
        table["roles"]["test-writer"] = [
            {"model": "claude-opus-5-6", "effort": "medium", "family": "claude", "quota": "claude"}
        ]
        out_with_impl = self.run_plan(
            "--author-model", "claude-opus-5-6", "implementer-hard", "test-writer",
            roles=table,
            machine={"families": ["claude"]},
            quota_data=quota(claude=50),
        )
        self.assertEqual(out_with_impl.returncode, 0, out_with_impl.stderr)
        plan_impl = json.loads(out_with_impl.stdout)
        self.assertEqual([(w["role"], w["model"]) for w in plan_impl["workers"]],
                         [("implementer-hard", "claude-sonnet-5-6"), ("test-writer", "claude-opus-5-6")])
        self.assertIn(
            "test-writer: no other family, only claude is allowed here; claude-opus-5-6 writes the tests instead",
            plan_impl["notes"],
        )

        # When no implementer is planned, the authors do the implementing, so none of their models qualifies.
        out_no_impl = self.run_plan(
            "--author-model", "claude-sonnet-5-6", "test-writer",
            machine={"families": ["claude"]},
            quota_data=quota(claude=50),
        )
        self.assertEqual(out_no_impl.returncode, 0, out_no_impl.stderr)
        plan_no_impl = json.loads(out_no_impl.stdout)
        self.assertEqual(plan_no_impl["workers"], [])
        self.assertIn("test-writer: no available candidate", plan_no_impl["notes"])

    def test_t2_single_family_model_that_wrote_nothing_goes_before_an_author(self):
        table = copy.deepcopy(GLOBAL)
        table["limits"]["quotaFloor"] = 10
        table["roles"]["implementer-hard"] = [
            {"model": "claude-haiku-5-5", "effort": "low", "family": "claude", "quota": "claude"}
        ]
        table["roles"]["test-writer"] = [
            {"model": "claude-sonnet-5-6", "effort": "medium", "family": "claude", "quota": "claude"},
            {"model": "claude-opus-5-6", "effort": "medium", "family": "claude", "quota": "opus"},
        ]
        for opus_left, expected in ((50, "claude-opus-5-6"), (5, "claude-sonnet-5-6")):
            with self.subTest(opus_left=opus_left):
                out = self.run_plan(
                    "--author-model", "claude-sonnet-5-6", "implementer-hard", "test-writer",
                    roles=table,
                    machine={"families": ["claude"]},
                    quota_data=quota(claude=80, opus=opus_left),
                )
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertEqual([(w["role"], w["model"]) for w in json.loads(out.stdout)["workers"]],
                                 [("implementer-hard", "claude-haiku-5-5"), ("test-writer", expected)])

    def test_t3_single_family_implementers_own_model_never_writes_its_tests(self):
        out = self.run_plan(
            "implementer-hard", "test-writer",
            machine={"families": ["claude"]},
            quota_data=quota(claude=50),
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual([(w["role"], w["model"]) for w in plan["workers"]],
                         [("implementer-hard", "claude-sonnet-5-6")])
        self.assertIn("test-writer: no available candidate", plan["notes"])

    def test_n1_several_families_allowed_keeps_cross_family_requirement_for_review_and_tests(self):
        # Other family's reviewer is at 0% quota; with several families allowed, no same-family reviewer is picked.
        out_plan = self.run_plan(
            "--author-model", "claude-sonnet-5-6", "reviewer",
            machine={"families": ["gpt", "claude"]},
            quota_data=quota(codex=0, claude=50),
        )
        self.assertEqual(out_plan.returncode, 0, out_plan.stderr)
        plan = json.loads(out_plan.stdout)
        self.assertEqual(plan["workers"], [])
        self.assertIsNone(plan["reviewerFallback"])
        self.assertIn("reviewer: no cross-family reviewer available, ask the owner how to review", plan["notes"])

        # review-change exits 3 when the other family's reviewer is at 0% quota.
        repo = self.make_repo_with_change()
        out_review = self.run_review_plan_only(
            repo,
            "--author-model", "claude-sonnet-5-6",
            machine={"families": ["gpt", "claude"]},
            quota_data=quota(codex=0, claude=50),
        )
        self.assertEqual(out_review.returncode, 3, (out_review.stdout, out_review.stderr))
        self.assertIn("ask the owner", out_review.stdout)

        # With several families allowed, a test writer still comes only from another family.
        out_tw = self.run_plan(
            "--author-model", "claude-opus-5-6", "test-writer",
            machine={"families": ["gpt", "claude"]},
            quota_data=quota(codex=0, claude=50),
        )
        self.assertEqual(out_tw.returncode, 0, out_tw.stderr)
        plan_tw = json.loads(out_tw.stdout)
        self.assertEqual(plan_tw["workers"], [])
        self.assertIn("test-writer: no available candidate", plan_tw["notes"])

    def test_d1_real_roles_json_single_family_claude_and_gpt(self):
        out_claude = self.run_plan(
            "--author-model", "claude-opus-5-6",
            "implementer-routine", "test-writer", "reviewer",
            roles=REPO_ROLES,
            machine={"families": ["claude"]},
            quota_data=quota(claude=50),
        )
        self.assertEqual(out_claude.returncode, 0, out_claude.stderr)
        plan_claude = json.loads(out_claude.stdout)
        self.assertEqual(
            [(w["role"], w["model"], w["effort"]) for w in plan_claude["workers"]],
            [
                ("implementer-routine", "claude-sonnet-5-6", "medium"),
                ("test-writer", "claude-opus-5-6", "medium"),
                ("reviewer", "claude-opus-5-6", "medium"),
            ],
        )
        self.assertIsNone(plan_claude["reviewerFallback"])
        self.assertIn(
            "test-writer: no other family, only claude is allowed here; claude-opus-5-6 writes the tests instead",
            plan_claude["notes"],
        )
        self.assertIn(
            "reviewer: no cross-family review, only claude is allowed here; "
            "every reviewer model wrote part of the change, so a fresh claude-opus-5-6 session reviews",
            plan_claude["notes"],
        )

        out_gpt = self.run_plan(
            "--author-model", "gpt-6.2-sol",
            "implementer-routine", "test-writer", "reviewer",
            roles=REPO_ROLES,
            machine={"families": ["gpt"]},
            quota_data=quota(codex=50),
        )
        self.assertEqual(out_gpt.returncode, 0, out_gpt.stderr)
        plan_gpt = json.loads(out_gpt.stdout)
        self.assertEqual(
            [(w["role"], w["model"], w["effort"]) for w in plan_gpt["workers"]],
            [
                ("implementer-routine", "gpt-6.2-sol", "low"),
                ("test-writer", "gpt-6-luna", "medium"),
                ("reviewer", "gpt-6.2-sol", "low"),
            ],
        )
        self.assertIsNone(plan_gpt["reviewerFallback"])
        self.assertIn(
            "test-writer: no other family, only gpt is allowed here; gpt-6-luna writes the tests instead",
            plan_gpt["notes"],
        )
        self.assertIn(
            "reviewer: no cross-family review, only gpt is allowed here; "
            "every reviewer model wrote part of the change, so a fresh gpt-6.2-sol session reviews",
            plan_gpt["notes"],
        )


if __name__ == "__main__":
    unittest.main()
