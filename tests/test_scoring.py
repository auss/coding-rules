import datetime
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCORE = REPO / "scoring/score.py"
EXTRACT = REPO / "scoring/extract.py"


def item(i, model, final="done", brief="b"):
    return {"id": i, "childModel": model, "effort": "low", "brief": brief, "childFinal": final, "parentReaction": "r"}


def verdict(i, model, role, outcome, brief="followed", note="", evidence="", overclaim=False, infra_failure=None):
    v = {"id": i, "childModel": model, "role": role, "outcome": outcome, "brief_following": brief,
         "overclaim": overclaim, "evidence": evidence, "note": note}
    if infra_failure is not None:
        v["infra_failure"] = infra_failure
    return v


class Scorecard(unittest.TestCase):
    def score(self, items, verdicts, roles=None):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "items.json").write_text(json.dumps(items))
            (d / "judged.jsonl").write_text("\n".join(json.dumps(v) for v in verdicts))
            cmd = [sys.executable, str(SCORE), "--items", str(d / "items.json"), "--judged", str(d / "judged.jsonl"), "--format", "json"]
            if roles:
                (d / "roles.json").write_text(json.dumps(roles))
                cmd += ["--roles", str(d / "roles.json")]
            out = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            return json.loads(out.stdout)

    def test_quota_failures_do_not_count_against_quality(self):
        items = [item(1, "m"), item(2, "m"), item(3, "m"), item(4, "m", final="You have reached your current quota")]
        verdicts = [
            verdict(1, "m", "reviewer", "accepted"),
            verdict(2, "m", "reviewer", "accepted"),
            verdict(3, "m", "reviewer", "redone_or_rejected", brief="partial", evidence="wrong"),
            verdict(4, "m", "reviewer", "redone_or_rejected", brief="skipped", evidence="quota"),
        ]
        card = self.score(items, verdicts)["scores"]["m"]["reviewer"]
        self.assertEqual(card["results"], 4)
        self.assertEqual(card["infrastructureFailures"], 1)
        self.assertEqual(card["judged"], 3)
        self.assertEqual(card["acceptedPct"], 67)
        self.assertEqual(card["briefBrokenPct"], 33)

    def test_flags_a_weak_table_candidate_and_a_strong_one_missing_from_the_table(self):
        items, verdicts = [], []
        for i in range(10):
            items.append(item(i, "zai/weak-1"))
            verdicts.append(verdict(i, "zai/weak-1", "implementer", "accepted" if i < 3 else "redone_or_rejected", evidence="x"))
        for i in range(10, 25):
            items.append(item(i, "strong-2"))
            verdicts.append(verdict(i, "strong-2", "reviewer", "accepted"))
        roles = {"roles": {"implementer-routine": [{"model": "plan/weak-1", "family": "x"}], "reviewer": []}}
        suggestions = self.score(items, verdicts, roles=roles)["suggestions"]
        self.assertTrue(any("weak-1" in s and "implementer-routine" in s and "consider removing" in s for s in suggestions), suggestions)
        self.assertTrue(any("strong-2" in s and "reviewer" in s and "consider adding" in s for s in suggestions), suggestions)

    def test_results_are_split_by_brief_template_version(self):
        items = [item(1, "m"), item(2, "m"), item(3, "m", brief="Brief template: v1\nGoal: x"), item(4, "m", brief="Brief template: v1\n")]
        verdicts = [verdict(1, "m", "implementer", "accepted", brief="partial", evidence="e"),
                    verdict(2, "m", "implementer", "accepted", brief="partial", evidence="e"),
                    verdict(3, "m", "implementer", "accepted"),
                    verdict(4, "m", "implementer", "accepted", brief="partial", evidence="e")]
        card = self.score(items, verdicts)["scores"]["m"]["implementer"]
        self.assertEqual(card["briefBrokenPct"], 75)
        self.assertEqual(card["byBriefTemplate"]["none"]["briefBrokenPct"], 100)
        self.assertEqual(card["byBriefTemplate"]["v1"]["briefBrokenPct"], 50)

    def test_only_an_exact_first_line_marks_a_brief_template(self):
        items = [item(1, "m", brief="Goal: review\nBrief template: v1\nexample"), item(2, "m", brief="Brief template: v1garbage\n"),
                 item(3, "m", brief="Brief template: v2\nGoal: x")]
        verdicts = [verdict(i, "m", "implementer", "accepted") for i in (1, 2, 3)]
        templates = self.score(items, verdicts)["scores"]["m"]["implementer"]["byBriefTemplate"]
        self.assertEqual({t: c["judged"] for t, c in templates.items()}, {"none": 2, "v2": 1})

    def test_the_opening_line_t3_adds_is_skipped_before_the_template_is_read(self):
        opening = "Act as the {} sub-agent for this task.\n\n"
        briefs = {
            1: opening.format("review") + "Brief template: v2\nGoal: x",
            2: opening.format("implementation") + "Brief template: v1\n",
            3: opening.format("review") + "Goal: review\nBrief template: v1\nexample",
            4: opening.format("review") * 2 + "Brief template: v1\n",
            5: "Act as the review sub-agent for this task.\nBrief template: v1\n",
            6: "Act as the review sub-agent for this task. Be strict.\n\nBrief template: v1\n",
            7: "Goal: x\n\nBrief template: v1\n",
        }
        items = [item(i, "m", brief=b) for i, b in briefs.items()]
        verdicts = [verdict(i, "m", "reviewer", "accepted") for i in briefs]
        templates = self.score(items, verdicts)["scores"]["m"]["reviewer"]["byBriefTemplate"]
        self.assertEqual({t: c["judged"] for t, c in templates.items()}, {"v2": 1, "v1": 1, "none": 5})

    def test_model_names_merge_by_normalized_name(self):
        items = [
            item(1, "zai/glm-5.3"),
            item(2, "zai-coding-plan/glm-5.3"),
            item(3, "org/sub/glm-5.3-high"),
        ]
        verdicts = [
            verdict(1, "zai/glm-5.3", "implementer", "accepted"),
            verdict(2, "zai-coding-plan/glm-5.3", "implementer", "accepted"),
            verdict(3, "org/sub/glm-5.3-high", "implementer", "redone_or_rejected", evidence="e"),
        ]
        scores = self.score(items, verdicts)["scores"]
        self.assertEqual(set(scores.keys()), {"glm-5.3"})
        self.assertEqual(scores["glm-5.3"]["implementer"]["judged"], 3)
        self.assertEqual(scores["glm-5.3"]["implementer"]["acceptedPct"], 67)

    def test_exclude_families_blocks_add_suggestions_for_matching_models(self):
        items, verdicts = [], []
        idx = 0
        for model in ("xai/grok-4.7", "grok", "grokking-1", "claude-sonnet-5-6"):
            for _ in range(15):
                items.append(item(idx, model))
                verdicts.append(verdict(idx, model, "reviewer", "accepted"))
                idx += 1
        roles = {
            "limits": {"excludeFamilies": ["grok"]},
            "roles": {"reviewer": []},
        }
        suggestions = self.score(items, verdicts, roles=roles)["suggestions"]
        self.assertFalse(any("grok-4.7" in s for s in suggestions), suggestions)
        self.assertFalse(any("consider adding grok " in s for s in suggestions), suggestions)
        self.assertTrue(any("grokking-1" in s and "consider adding" in s for s in suggestions), suggestions)
        self.assertTrue(any("claude-sonnet-5-6" in s and "consider adding" in s for s in suggestions), suggestions)

    def test_suggestion_thresholds_for_adding_and_removing(self):
        items, verdicts = [], []
        idx = 0
        for _ in range(14):
            items.append(item(idx, "strong-14"))
            verdicts.append(verdict(idx, "strong-14", "reviewer", "accepted"))
            idx += 1
        for _ in range(15):
            items.append(item(idx, "strong-15"))
            verdicts.append(verdict(idx, "strong-15", "reviewer", "accepted"))
            idx += 1
        for _ in range(9):
            items.append(item(idx, "weak-9"))
            verdicts.append(verdict(idx, "weak-9", "reviewer", "redone_or_rejected", evidence="x"))
            idx += 1
        for _ in range(10):
            items.append(item(idx, "weak-10"))
            verdicts.append(verdict(idx, "weak-10", "reviewer", "redone_or_rejected", evidence="x"))
            idx += 1
        roles = {
            "roles": {
                "reviewer": [
                    {"model": "weak-9", "family": "x"},
                    {"model": "weak-10", "family": "x"},
                ]
            }
        }
        suggestions = self.score(items, verdicts, roles=roles)["suggestions"]
        self.assertFalse(any("strong-14" in s for s in suggestions), suggestions)
        self.assertTrue(any("strong-15" in s and "consider adding" in s for s in suggestions), suggestions)
        self.assertFalse(any("weak-9" in s for s in suggestions), suggestions)
        self.assertTrue(any("weak-10" in s and "consider removing" in s for s in suggestions), suggestions)

    def listed_model_suggestions(self, outcomes, brief_broken=0):
        items, verdicts = [], []
        for idx, outcome in enumerate(outcomes):
            items.append(item(idx, "m"))
            verdicts.append(verdict(idx, "m", "implementer", outcome,
                                    evidence="" if outcome == "accepted" and idx >= brief_broken else "x",
                                    brief="partial" if idx < brief_broken else "followed"))
        roles = {"roles": {"implementer-routine": [{"model": "m", "family": "x"}]}}
        return self.score(items, verdicts, roles=roles)["suggestions"]

    def test_a_listed_model_mostly_used_after_fixes_is_not_weak(self):
        outcomes = ["accepted"] * 7 + ["accepted_with_fixes"] * 9 + ["redone_or_rejected"]
        self.assertEqual(self.listed_model_suggestions(outcomes, brief_broken=3), [])

    def test_a_listed_model_with_a_quarter_redone_is_weak(self):
        outcomes = ["accepted"] * 9 + ["redone_or_rejected"] * 3
        self.assertEqual(self.listed_model_suggestions(outcomes),
                         ["implementer-routine: consider removing m (25% redone, 0% brief broken, n=12)"])

    def test_a_listed_model_with_most_briefs_broken_is_weak(self):
        self.assertEqual(self.listed_model_suggestions(["accepted"] * 10, brief_broken=5),
                         ["implementer-routine: consider removing m (0% redone, 50% brief broken, n=10)"])

    def test_suggestions_skip_a_model_with_no_judged_results(self):
        items = [item(1, "m", final="You have reached your current quota"), item(2, "m")]
        verdicts = [verdict(1, "m", "reviewer", "redone_or_rejected", evidence="quota"),
                    verdict(2, "m", "reviewer", "unclear")]
        roles = {"roles": {"reviewer": [{"model": "m", "family": "x"}]}}
        self.assertEqual(self.score(items, verdicts, roles=roles)["suggestions"], [])

    def test_a_non_boolean_infra_failure_flag_falls_back_to_the_regex(self):
        items = [item(1, "m-str", final="all good"), item(2, "m-null", final="You have reached your current quota")]
        v1 = verdict(1, "m-str", "reviewer", "redone_or_rejected", evidence="wrong")
        v2 = verdict(2, "m-null", "reviewer", "redone_or_rejected", evidence="quota")
        v1["infra_failure"], v2["infra_failure"] = "true", None
        scores = self.score(items, [v1, v2])["scores"]
        self.assertEqual(scores["m-str"]["reviewer"]["infrastructureFailures"], 0)
        self.assertEqual(scores["m-null"]["reviewer"]["infrastructureFailures"], 1)

    def test_explicit_infra_failure_flag_overrides_regex_except_when_accepted(self):
        items = [
            item(1, "m-true", final="all good, normal text"),
            item(2, "m-false", final="You have reached your current quota"),
            item(3, "m-absent", final="You have reached your current quota"),
            item(4, "m-accepted", final="You have reached your current quota"),
        ]
        verdicts = [
            verdict(1, "m-true", "reviewer", "redone_or_rejected", evidence="normal", infra_failure=True),
            verdict(2, "m-false", "reviewer", "redone_or_rejected", evidence="quota", infra_failure=False),
            verdict(3, "m-absent", "reviewer", "redone_or_rejected", evidence="quota"),
            verdict(4, "m-accepted", "reviewer", "accepted", infra_failure=True),
        ]
        scores = self.score(items, verdicts)["scores"]
        self.assertEqual(scores["m-true"]["reviewer"]["infrastructureFailures"], 1)
        self.assertEqual(scores["m-true"]["reviewer"]["judged"], 0)
        self.assertEqual(scores["m-false"]["reviewer"]["infrastructureFailures"], 0)
        self.assertEqual(scores["m-false"]["reviewer"]["judged"], 1)
        self.assertEqual(scores["m-absent"]["reviewer"]["infrastructureFailures"], 1)
        self.assertEqual(scores["m-absent"]["reviewer"]["judged"], 0)
        self.assertEqual(scores["m-accepted"]["reviewer"]["infrastructureFailures"], 0)
        self.assertEqual(scores["m-accepted"]["reviewer"]["judged"], 1)


class Extract(unittest.TestCase):
    def run_extract(self, setup_fn):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            db_path = d / "test.sqlite"
            out_dir = d / "out"
            conn = sqlite3.connect(db_path)
            conn.executescript("""
                CREATE TABLE orchestration_v2_projection_threads (
                    thread_id TEXT,
                    payload_json TEXT,
                    deleted_at TEXT
                );
                CREATE TABLE orchestration_v2_projection_messages (
                    run_id TEXT,
                    role TEXT,
                    payload_json TEXT,
                    streaming INTEGER,
                    created_at TEXT
                );
                CREATE TABLE orchestration_v2_projection_runs (
                    run_id TEXT,
                    thread_id TEXT,
                    ordinal INTEGER,
                    provider TEXT,
                    requested_at TEXT,
                    payload_json TEXT
                );
                CREATE TABLE orchestration_v2_projection_subagents (
                    subagent_id TEXT,
                    child_thread_id TEXT
                );
            """)
            setup_fn(conn)
            conn.commit()
            conn.close()
            cmd = [sys.executable, str(EXTRACT), "--db", str(db_path), "--out", str(out_dir)]
            out = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            return json.loads((out_dir / "items.json").read_text())

    def test_one_item_per_worker_with_child_thread_id_and_last_delivery_parent(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        t1 = (now - datetime.timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%S")
        t2 = (now - datetime.timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S")
        t3 = (now - datetime.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S")

        def setup(conn):
            conn.execute("INSERT INTO orchestration_v2_projection_threads VALUES (?, ?, NULL)",
                         ("parent-1", json.dumps({"createdBy": "user"})))
            conn.execute("INSERT INTO orchestration_v2_projection_threads VALUES (?, ?, NULL)",
                         ("child-1", json.dumps({"createdBy": "agent"})))
            conn.execute("INSERT INTO orchestration_v2_projection_subagents VALUES (?, ?)",
                         ("node:sub-1", "child-1"))
            conn.execute("INSERT INTO orchestration_v2_projection_subagents VALUES (?, ?)",
                         ("node:sub-2", "child-1"))
            # Child run
            conn.execute("INSERT INTO orchestration_v2_projection_runs VALUES (?, ?, ?, ?, ?, ?)",
                         ("crun-1", "child-1", 1, "codex", t1, json.dumps({"modelSelection": {"model": "gpt-6-luna"}})))
            conn.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?, ?, ?, 0, ?)",
                         ("crun-1", "user", json.dumps({"text": "Write tests"}), t1))
            conn.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?, ?, ?, 0, ?)",
                         ("crun-1", "assistant", json.dumps({"text": "Tests written"}), t1))
            # Parent runs: inserted out of chronological order to verify ordering by requested_at
            conn.execute("INSERT INTO orchestration_v2_projection_runs VALUES (?, ?, ?, ?, ?, ?)",
                         ("prun-late", "parent-1", 2, "claude", t3, json.dumps({"modelSelection": {"model": "claude-opus-5-6"}})))
            conn.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?, ?, ?, 0, ?)",
                         ("prun-late", "user", json.dumps({"text": "Delegated task node:sub-2."}), t3))
            conn.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?, ?, ?, 0, ?)",
                         ("prun-late", "assistant", json.dumps({"text": "Accepted final result"}), t3))

            conn.execute("INSERT INTO orchestration_v2_projection_runs VALUES (?, ?, ?, ?, ?, ?)",
                         ("prun-early", "parent-1", 1, "claude", t2, json.dumps({"modelSelection": {"model": "claude-sonnet-5-6"}})))
            conn.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?, ?, ?, 0, ?)",
                         ("prun-early", "user", json.dumps({"text": "Delegated task node:sub-1."}), t2))
            conn.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?, ?, ?, 0, ?)",
                         ("prun-early", "assistant", json.dumps({"text": "Please fix lint"}), t2))

        items = self.run_extract(setup)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].get("childThreadId"), "child-1")
        self.assertEqual(items[0]["parentModel"], "claude-opus-5-6")
        self.assertEqual(items[0]["parentReaction"], "Earlier: Please fix lint\nFinal: Accepted final result")

    def test_earlier_reactions_kept_up_to_last_three_and_single_delivery_unchanged(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        times = [(now - datetime.timedelta(hours=6 - i)).strftime("%Y-%m-%dT%H:%M:%S") for i in range(6)]

        def setup(conn):
            conn.execute("INSERT INTO orchestration_v2_projection_threads VALUES (?, ?, NULL)",
                         ("parent-1", json.dumps({"createdBy": "user"})))
            conn.execute("INSERT INTO orchestration_v2_projection_threads VALUES (?, ?, NULL)",
                         ("child-multi", json.dumps({"createdBy": "agent"})))
            conn.execute("INSERT INTO orchestration_v2_projection_threads VALUES (?, ?, NULL)",
                         ("child-single", json.dumps({"createdBy": "agent"})))

            conn.execute("INSERT INTO orchestration_v2_projection_runs VALUES (?, ?, ?, ?, ?, ?)",
                         ("crun-m", "child-multi", 1, "codex", times[0], json.dumps({"modelSelection": {"model": "gpt-6-luna"}})))
            conn.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?, ?, ?, 0, ?)",
                         ("crun-m", "user", json.dumps({"text": "Brief M"}), times[0]))
            conn.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?, ?, ?, 0, ?)",
                         ("crun-m", "assistant", json.dumps({"text": "Final M"}), times[0]))

            conn.execute("INSERT INTO orchestration_v2_projection_runs VALUES (?, ?, ?, ?, ?, ?)",
                         ("crun-s", "child-single", 1, "codex", times[0], json.dumps({"modelSelection": {"model": "gpt-6-luna"}})))
            conn.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?, ?, ?, 0, ?)",
                         ("crun-s", "user", json.dumps({"text": "Brief S"}), times[0]))
            conn.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?, ?, ?, 0, ?)",
                         ("crun-s", "assistant", json.dumps({"text": "Final S"}), times[0]))

            # 5 deliveries for child-multi: r0, r1, r2, r3, and final r4
            reactions = [
                "R0-" + ("a" * 350),
                "R1-" + ("b" * 350),
                "R2-" + ("c" * 350),
                "R3-" + ("d" * 350),
                "R4-" + ("e" * 2000),
            ]
            for idx, text in enumerate(reactions):
                sub_id = f"node:sub-m-{idx}"
                run_id = f"prun-m-{idx}"
                conn.execute("INSERT INTO orchestration_v2_projection_subagents VALUES (?, ?)",
                             (sub_id, "child-multi"))
                conn.execute("INSERT INTO orchestration_v2_projection_runs VALUES (?, ?, ?, ?, ?, ?)",
                             (run_id, "parent-1", idx + 1, "claude", times[idx + 1],
                              json.dumps({"modelSelection": {"model": "claude-opus-5-6"}})))
                conn.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?, ?, ?, 0, ?)",
                             (run_id, "user", json.dumps({"text": f"Delegated task {sub_id}"}), times[idx + 1]))
                conn.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?, ?, ?, 0, ?)",
                             (run_id, "assistant", json.dumps({"text": text}), times[idx + 1]))

            # 1 delivery for child-single
            single_reaction = "S0-" + ("z" * 2000)
            conn.execute("INSERT INTO orchestration_v2_projection_subagents VALUES (?, ?)",
                         ("node:sub-s-0", "child-single"))
            conn.execute("INSERT INTO orchestration_v2_projection_runs VALUES (?, ?, ?, ?, ?, ?)",
                         ("prun-s-0", "parent-1", 10, "claude", times[5],
                          json.dumps({"modelSelection": {"model": "claude-opus-5-6"}})))
            conn.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?, ?, ?, 0, ?)",
                         ("prun-s-0", "user", json.dumps({"text": "Delegated task node:sub-s-0"}), times[5]))
            conn.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?, ?, ?, 0, ?)",
                         ("prun-s-0", "assistant", json.dumps({"text": single_reaction}), times[5]))

        items = self.run_extract(setup)
        multi_items = [it for it in items if it["brief"] == "Brief M"]
        single_items = [it for it in items if it["brief"] == "Brief S"]
        self.assertTrue(multi_items)
        self.assertTrue(single_items)

        expected_earlier = " | ".join([
            ("R1-" + ("b" * 350))[:300],
            ("R2-" + ("c" * 350))[:300],
            ("R3-" + ("d" * 350))[:300],
        ])
        expected_final = ("R4-" + ("e" * 2000))[:1800]
        self.assertEqual(
            multi_items[-1]["parentReaction"],
            f"Earlier: {expected_earlier}\nFinal: {expected_final}",
        )
        self.assertEqual(
            single_items[-1]["parentReaction"],
            ("S0-" + ("z" * 2000))[:1800],
        )
        self.assertEqual(len(multi_items), 1)
        self.assertEqual(len(single_items), 1)


if __name__ == "__main__":
    unittest.main()

