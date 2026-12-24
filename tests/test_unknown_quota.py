import json
import os
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

from test_launch_worker import install_fake_clis
from test_plan_workers import SCRIPT
from test_quota import QuotaHarness, raw_row
from test_review_change import install_fake_skill

REVIEW_SCRIPT = Path(__file__).resolve().parent.parent / "skills/multi-llm-default/scripts/review-change"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]


class UnknownQuotaTests(QuotaHarness):
    def base_table(self, floor=10):
        table = super().base_table(floor=floor)
        table["providers"]["codex"] = {"signIn": "codex login"}
        table["providers"]["claude"]["signIn"] = "claude auth login"
        table["providers"]["agy"]["signIn"] = "agy login"
        table["providers"]["zai"]["signIn"] = "opencode auth login"
        table["providers"]["cursor"]["signIn"] = "cursor-agent login"
        return table

    def write_main(self, *rows, generated_at="2026-12-24T12:00:00Z"):
        (self.qdir / "main.json").write_text(json.dumps({
            "generatedAt": generated_at,
            "providers": list(rows),
        }))

    def write_settings(self, instances):
        self.settings.write_text(json.dumps({"providerInstances": instances}))

    def unknown_quota(self, plan):
        self.assertIn("unknownQuota", plan)
        return plan["unknownQuota"]

    def assert_invariant(self, plan):
        """Every worker with quotaRemaining null has an entry with its role in chosenFor."""
        unknown = self.unknown_quota(plan)
        for w in plan["workers"]:
            if w["quotaRemaining"] is None:
                acct = w.get("account")
                matches = [
                    e for e in unknown
                    if w["role"] in e["chosenFor"] and e.get("account") == acct
                ]
                self.assertTrue(matches, f"worker {w} has quotaRemaining None but no chosenFor entry in {unknown}")

    # --- Every quota-axi reason ---

    def test_quota_axi_row_reasons(self):
        self.write_settings({"codex": {"driver": "codex", "enabled": True}})
        claude_fresh = raw_row("claude", windows=[{"id": "weekly", "percentRemaining": 60}])
        cases = [
            ("auth_required", raw_row("codex", status="auth_required"),
             "sign_in_required", None, "Run `codex login`, then plan again."),
            ("rate_limited", raw_row("codex", status="rate_limited"),
             "source_failed", "rate limited", "Plan again later."),
            ("error", raw_row("codex", status="error"),
             "source_failed", "reported an error", "Plan again later."),
            ("unavailable", raw_row("codex", status="unavailable"),
             "source_failed", "unavailable", "Plan again later."),
            ("stale", raw_row("codex", status="fresh", stale=True,
                              windows=[{"id": "weekly", "percentRemaining": 80}]),
             "source_failed", "only an old number", "Plan again later."),
            ("unrecognised_status", raw_row("codex", status="ok"),
             "source_failed", "unexpected status", "Plan again later."),
            ("non_string_status_list", {**raw_row("codex"), "state": {"status": ["bad"]}},
             "source_failed", "unexpected status", "Plan again later."),
            ("non_string_status_int", {**raw_row("codex"), "state": {"status": 500}},
             "source_failed", "unexpected status", "Plan again later."),
            ("non_string_status_none", {**raw_row("codex"), "state": {"status": None}},
             "source_failed", "unexpected status", "Plan again later."),
        ]
        for label, row, code, detail, action in cases:
            with self.subTest(case=label):
                self.write_main(row, claude_fresh)
                plan = self.plan("implementer-hard")
                self.assertEqual(self.unknown_quota(plan), [{
                    "provider": "codex",
                    "candidateFor": ["implementer-hard"],
                    "chosenFor": [],
                    "reasons": [{"source": "quota-axi", "code": code, "detail": detail}],
                    "action": action,
                }])
                self.assert_invariant(plan)

    def test_quota_axi_no_row_for_provider(self):
        self.write_settings({"codex": {"driver": "codex", "enabled": True}})
        self.write_main(raw_row("claude", windows=[{"id": "weekly", "percentRemaining": 60}]))
        plan = self.plan("implementer-hard")
        self.assertEqual(self.unknown_quota(plan), [{
            "provider": "codex",
            "candidateFor": ["implementer-hard"],
            "chosenFor": [],
            "reasons": [{"source": "quota-axi", "code": "source_failed", "detail": "no row for this provider"}],
            "action": "Plan again later.",
        }])

    def test_quota_axi_exit_code_and_garbage_output(self):
        self.write_settings({"codex": {"driver": "codex", "enabled": True}})
        # Exit code 7 with no stdout
        (self.qdir / "main.exit").write_text("7")
        out = self.run_plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard")
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual(self.unknown_quota(plan), [{
            "provider": "codex",
            "candidateFor": ["implementer-hard"],
            "chosenFor": ["implementer-hard"],
            "reasons": [{"source": "quota-axi", "code": "source_failed", "detail": "exit code 7"}],
            "action": "Plan again later.",
        }])
        self.assert_invariant(plan)
        (self.qdir / "main.exit").unlink()

        # Garbage output cases: never crash, always exit 0
        garbage_cases = [
            ("not_json", "<<<not json>>>", "unexpected output"),
            ("missing_providers", json.dumps({"generatedAt": "2026-12-24T12:00:00Z"}), "unexpected output"),
            ("providers_not_list", json.dumps({"providers": "bad"}), "unexpected output"),
            ("row_not_dict", json.dumps({"providers": ["not-a-dict"]}), "no row for this provider"),
            ("row_bad_state_and_windows", json.dumps({
                "providers": [{"provider": "codex", "state": "bad", "windows": "bad"}],
            }), "unexpected status"),
        ]
        for label, payload, detail in garbage_cases:
            with self.subTest(case=label):
                (self.qdir / "main.json").write_text(payload)
                out = self.run_plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard")
                self.assertEqual(out.returncode, 0, out.stderr)
                plan = json.loads(out.stdout)
                self.assertEqual(self.unknown_quota(plan), [{
                    "provider": "codex",
                    "candidateFor": ["implementer-hard"],
                    "chosenFor": ["implementer-hard"],
                    "reasons": [{"source": "quota-axi", "code": "source_failed", "detail": detail}],
                    "action": "Plan again later.",
                }])
                self.assert_invariant(plan)

    def test_rows_count_although_quota_axi_exits_1_because_every_provider_failed(self):
        # The real quota-axi does this. An extra account is read alone, so its expired login always exits 1.
        self.write_settings({
            "codex": {"driver": "codex", "enabled": True},
            "codex_2": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex-2"}},
        })
        self.write_main(raw_row("codex", status="auth_required"), raw_row("claude", status="rate_limited"))
        (self.qdir / "profile-.codex-2.json").write_text(json.dumps({
            "providers": [raw_row("codex", status="auth_required")]}))
        for name in ("main", "profile-.codex-2"):
            (self.qdir / f"{name}.exit").write_text("1")
        entries = {(e["provider"], e.get("account")): e for e in self.unknown_quota(self.plan("implementer-hard"))}
        self.assertEqual(entries["codex", None]["action"], "Run `codex login`, then plan again.")
        self.assertEqual(entries["codex", "codex_2"]["action"],
                         f"Run `CODEX_HOME={shlex.quote(str(self.home / '.codex-2'))} codex login`, then plan again.")
        self.assertEqual(entries["claude", None]["reasons"][0]["detail"], "rate limited")

    def test_quota_axi_missing_from_path(self):
        self.write_settings({"codex": {"driver": "codex", "enabled": True}})
        roles_path = self.root / "roles.json"
        roles_path.write_text(json.dumps(self.base_table()))
        empty_bin = self.root / "empty-bin"
        empty_bin.mkdir()
        env = self.env({"PATH": str(empty_bin)})
        out = subprocess.run(
            [sys.executable, str(SCRIPT), "--roles", str(roles_path), "--project", str(self.project),
             "--format", "json", "--quota", "live", "--settings", str(self.settings),
             "--exclude-model", "claude-sonnet-5-6", "implementer-hard"],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual(self.unknown_quota(plan), [{
            "provider": "codex",
            "candidateFor": ["implementer-hard"],
            "chosenFor": ["implementer-hard"],
            "reasons": [{"source": "quota-axi", "code": "source_failed", "detail": "not found on the PATH"}],
            "action": "Plan again later.",
        }])
        self.assert_invariant(plan)

    def test_fresh_row_with_no_limit_that_counts(self):
        self.write_settings({})
        # Empty windows on codex
        self.write_main(
            raw_row("codex", windows=[]),
            raw_row("claude", windows=[{"id": "weekly", "percentRemaining": 60}]),
            raw_row("zai", windows=[{"id": "mcp_month", "percentRemaining": 90}]),
            raw_row("agy", windows=[{"id": "claude_gpt_5h", "percentRemaining": 80}]),
        )
        plan = self.plan("implementer-hard")
        self.assertEqual(self.unknown_quota(plan), [{
            "provider": "codex",
            "candidateFor": ["implementer-hard"],
            "chosenFor": [],
            "reasons": [{"source": "quota-axi", "code": "source_failed",
                         "detail": "no limit that counts for gpt-6.2-sol"}],
            "action": "Plan again later.",
        }])

        # Non-applying limits on zai (mcp_month has models: []) and agy (claude_gpt_5h doesn't apply to gemini)
        plan_scout = self.plan("scout")
        by_provider = {e["provider"]: e for e in self.unknown_quota(plan_scout)}
        self.assertEqual(by_provider["zai"]["reasons"], [{
            "source": "quota-axi", "code": "source_failed",
            "detail": "no limit that counts for glm-5.3-flash",
        }])
        self.assertEqual(by_provider["agy"]["reasons"], [{
            "source": "quota-axi", "code": "source_failed",
            "detail": "no limit that counts for gemini-3.8-flash",
        }])
        self.assert_invariant(plan_scout)

        # Two models on the same provider with no limit that counts -> both models named, comma-separated
        plan_two = self.plan("implementer-hard", "test-writer")
        [codex_entry] = [e for e in self.unknown_quota(plan_two) if e["provider"] == "codex"]
        detail = codex_entry["reasons"][0]["detail"]
        self.assertIn("no limit that counts for ", detail)
        self.assertIn("gpt-6.2-sol", detail)
        self.assertIn("gpt-6-luna", detail)
        self.assertIn(", ", detail)

    def test_live_unlisted_limit_is_named_unless_its_name_is_free_text(self):
        self.write_settings({"codex": {"driver": "codex", "enabled": True}})
        cases = [("code_review_weekly", "code_review_weekly"), ("model:gpt-9:7d", "model:gpt-9:7d"),
                 ("cap of owner@example.com", "unnamed"), (["owner@example.com"], "unnamed"), (None, "unnamed")]
        for given, shown in cases:
            with self.subTest(name=given):
                self.write_main(raw_row("codex", windows=[{"id": given, "percentRemaining": 5}]))
                plan = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard")
                [failed] = plan["workers"][0]["capacityCheck"]["failed"]
                self.assertEqual(failed["limit"], shown)
                self.assertNotIn("owner@example.com", json.dumps(plan))

    def test_same_family_fallback_explains_the_accounts_it_could_have_picked(self):
        self.write_settings({
            "codex": {"driver": "codex", "enabled": True},
            "codex_2": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex-2"}},
        })
        self.write_main(raw_row("codex", windows=[{"id": "weekly", "percentRemaining": 60}]),
                        raw_row("claude", status="auth_required"))
        (self.qdir / "profile-.codex-2.json").write_text(json.dumps({
            "providers": [raw_row("codex", account_id="second", status="rate_limited")],
        }))
        plan = self.plan("--author-model", "claude-opus-5-6", "--author-model", "gpt-6.2-sol",
                         "--minor-author", "gpt-6.2-sol", "reviewer")
        self.assertEqual([w["model"] for w in plan["workers"]], ["gpt-6.2-sol"])
        [entry] = self.unknown_quota(plan)
        self.assertEqual((entry["account"], entry["candidateFor"], entry["chosenFor"]), ("codex_2", ["reviewer"], []))

    # --- Sign-in commands ---

    def test_sign_in_commands_for_main_extra_quoted_at_and_missing(self):
        # Main login with signIn
        self.write_settings({"codex": {"driver": "codex", "enabled": True}})
        self.write_main(raw_row("codex", status="auth_required"))
        plan = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard")
        self.assertEqual(self.unknown_quota(plan)[0]["action"], "Run `codex login`, then plan again.")

        # Extra accounts: normal codex, normal claude, folder needing shell quoting, folder containing "@"
        quoted_dir = self.home / ".codex work's dir"
        at_codex_dir = self.home / ".codex-alice@example.com"
        at_claude_dir = self.home / ".claude-bob@example.com"
        normal_codex_dir = self.home / ".codex-2"
        normal_claude_dir = self.home / ".claude-work"
        self.write_settings({
            "codex": {"driver": "codex", "enabled": True},
            "codex_2": {"driver": "codex", "enabled": True, "config": {"homePath": str(normal_codex_dir)}},
            "codex_quoted": {"driver": "codex", "enabled": True, "config": {"homePath": str(quoted_dir)}},
            "codex_at": {"driver": "codex", "enabled": True, "config": {"homePath": str(at_codex_dir)}},
            "claude_default": {"driver": "claudeAgent", "enabled": True},
            "claude_work": {"driver": "claudeAgent", "enabled": True, "config": {"homePath": str(normal_claude_dir)}},
            "claude_at": {"driver": "claudeAgent", "enabled": True, "config": {"homePath": str(at_claude_dir)}},
        })
        self.write_main(
            raw_row("codex", windows=[{"id": "weekly", "percentRemaining": 60}]),
            raw_row("claude", windows=[{"id": "weekly", "percentRemaining": 60}]),
        )
        for pdir, prov in (
            (normal_codex_dir, "codex"),
            (quoted_dir, "codex"),
            (at_codex_dir, "codex"),
            (normal_claude_dir, "claude"),
            (at_claude_dir, "claude"),
        ):
            (self.qdir / f"profile-{pdir.name}.json").write_text(json.dumps({
                "generatedAt": "2026-12-24T12:00:00Z",
                "providers": [raw_row(prov, status="auth_required")],
            }))

        out = self.run_plan("implementer-hard")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn("alice@example.com", out.stdout + out.stderr)
        self.assertNotIn("bob@example.com", out.stdout + out.stderr)
        plan = json.loads(out.stdout)
        by_acct = {e.get("account"): e for e in self.unknown_quota(plan)}
        self.assertEqual(by_acct["codex_2"]["action"],
                         f"Run `CODEX_HOME={shlex.quote(str(normal_codex_dir))} codex login`, then plan again.")
        self.assertEqual(by_acct["codex_quoted"]["action"],
                         f"Run `CODEX_HOME={shlex.quote(str(quoted_dir))} codex login`, then plan again.")
        self.assertEqual(by_acct["codex_at"]["action"],
                         "Run `CODEX_HOME=<folder of codex_at> codex login`, then plan again.")
        self.assertEqual(by_acct["claude_work"]["action"],
                         f"Run `CLAUDE_CONFIG_DIR={shlex.quote(str(normal_claude_dir))} claude auth login`, then plan again.")
        self.assertEqual(by_acct["claude_at"]["action"],
                         "Run `CLAUDE_CONFIG_DIR=<folder of claude_at> claude auth login`, then plan again.")

        # Without signIn in role table (both main and extra)
        table_no_signin = self.base_table()
        table_no_signin["providers"]["codex"].pop("signIn")
        self.write_main(
            raw_row("codex", status="auth_required"),
            raw_row("claude", windows=[{"id": "weekly", "percentRemaining": 60}]),
        )
        plan_no_signin = self.plan("implementer-hard", roles=table_no_signin)
        by_key = {(e["provider"], e.get("account")): e for e in self.unknown_quota(plan_no_signin)}
        self.assertEqual(by_key[("codex", None)]["action"], "Sign in to codex again, then plan again.")
        self.assertEqual(by_key[("codex", "codex_2")]["action"], "Sign in to codex again, then plan again.")

    # --- Chosen, not chosen, one entry for several roles ---

    def test_one_entry_for_several_roles_with_chosen_and_not_chosen(self):
        self.write_settings({
            "codex": {"driver": "codex", "enabled": True},
            "codex_2": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex-2"}},
        })
        table = self.base_table()
        table["roles"]["scout"] = [
            {"model": "gpt-6-luna", "effort": "low", "family": "gpt", "quota": "codex"},
        ]
        self.write_main(
            raw_row("codex", status="auth_required"),
            raw_row("claude", windows=[{"id": "weekly", "percentRemaining": 0}]),
        )
        (self.qdir / "profile-.codex-2.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("codex", account_id="second", status="rate_limited")],
        }))
        plan = self.plan("implementer-hard", "scout", roles=table)
        unknown = self.unknown_quota(plan)
        self.assertEqual(len(unknown), 2)
        by_acct = {e.get("account"): e for e in unknown}
        main_entry = by_acct[None]
        self.assertEqual(main_entry["provider"], "codex")
        self.assertNotIn("account", main_entry)
        self.assertEqual(main_entry["candidateFor"], ["implementer-hard", "scout"])
        self.assertEqual(main_entry["chosenFor"], ["implementer-hard", "scout"])
        extra_entry = by_acct["codex_2"]
        self.assertEqual(extra_entry["candidateFor"], ["implementer-hard", "scout"])
        self.assertEqual(extra_entry["chosenFor"], [])
        self.assert_invariant(plan)

    def test_when_all_known_unknown_quota_is_empty_and_no_text_block(self):
        self.write_settings({"codex": {"driver": "codex", "enabled": True}})
        self.write_main(
            raw_row("codex", windows=[{"id": "weekly", "percentRemaining": 70}]),
            raw_row("claude", windows=[{"id": "weekly", "percentRemaining": 60}]),
        )
        plan = self.plan("implementer-hard")
        self.assertEqual(self.unknown_quota(plan), [])
        text = self.plan("implementer-hard", fmt="text")
        self.assertNotIn("Quota unknown:", text)

    # --- Every "no entry" case ---

    def test_no_entry_for_excluded_disallowed_author_model_account_unrequested_and_ruled_out_tests_first(self):
        self.write_settings({
            "codex": {"driver": "codex", "enabled": True},
            "codex_2": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex-2"}},
        })
        self.write_main(
            raw_row("codex", status="auth_required"),
            raw_row("claude", windows=[{"id": "weekly", "percentRemaining": 60}]),
            raw_row("agy", status="error"),
            raw_row("zai", status="rate_limited"),
        )
        (self.qdir / "profile-.codex-2.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("codex", account_id="second", status="auth_required")],
        }))

        # 1. Excluded family (excludeFamilies)
        with self.subTest(case="excluded_family"):
            table = self.base_table()
            table["limits"]["excludeFamilies"] = ["gpt"]
            plan = self.plan("implementer-hard", roles=table)
            self.assertEqual(self.unknown_quota(plan), [])

        # 2. Disallowed family (project override)
        with self.subTest(case="disallowed_family_override"):
            plan = self.plan("implementer-hard", override={"families": ["claude"]})
            self.assertEqual(self.unknown_quota(plan), [])

        # 3. Author's own family for reviewer and test-writer
        with self.subTest(case="author_family_reviewer"):
            self.write_main(
                raw_row("codex", windows=[{"id": "weekly", "percentRemaining": 60}]),
                raw_row("claude", status="auth_required"),
            )
            plan = self.plan("--author-model", "claude-opus-5-6", "--exclude-account", "codex_2", "reviewer")
            self.assertEqual(self.unknown_quota(plan), [])

        with self.subTest(case="author_family_test_writer"):
            plan = self.plan("--author-model", "claude-opus-5-6", "--exclude-account", "codex_2", "test-writer")
            self.assertEqual(self.unknown_quota(plan), [])

        # 4. --exclude-model
        with self.subTest(case="exclude_model"):
            self.write_main(
                raw_row("codex", status="auth_required"),
                raw_row("claude", windows=[{"id": "weekly", "percentRemaining": 60}]),
            )
            plan = self.plan("--exclude-model", "gpt-6.2-sol", "implementer-hard")
            self.assertEqual(self.unknown_quota(plan), [])

        # 5. --exclude-account (extra account, AND main login when quota-axi failed as a whole)
        with self.subTest(case="exclude_extra_account"):
            self.write_main(
                raw_row("codex", windows=[{"id": "weekly", "percentRemaining": 60}]),
                raw_row("claude", windows=[{"id": "weekly", "percentRemaining": 60}]),
            )
            plan = self.plan("--exclude-account", "codex_2", "implementer-hard")
            self.assertEqual(self.unknown_quota(plan), [])

        with self.subTest(case="exclude_main_account_when_quota_axi_fails_as_whole"):
            (self.qdir / "main.json").unlink()
            (self.qdir / "profile-.codex-2.json").write_text(json.dumps({
                "generatedAt": "2026-12-24T12:00:00Z",
                "providers": [raw_row("codex", account_id="second", windows=[{"id": "weekly", "percentRemaining": 60}])],
            }))
            plan = self.plan("--exclude-account", "codex", "--exclude-model", "claude-sonnet-5-6", "implementer-hard")
            self.assertEqual(self.unknown_quota(plan), [])

        # 6. Roles not requested (internal reviewer probing must not add entries)
        with self.subTest(case="unrequested_role_internal_probing"):
            table = self.base_table()
            table["roles"]["reviewer"].append(
                {"model": "gemini-3.8-flash", "effort": "low", "family": "gemini", "quota": "agy"}
            )
            self.write_main(
                raw_row("codex", windows=[{"id": "weekly", "percentRemaining": 60}]),
                raw_row("claude", windows=[{"id": "weekly", "percentRemaining": 60}]),
                raw_row("agy", status="auth_required"),
            )
            plan = self.plan("--exclude-account", "codex_2", "implementer-hard", roles=table)
            self.assertEqual(self.unknown_quota(plan), [])

        # 7. testsFirst candidate ruled out because no test writer is left
        with self.subTest(case="tests_first_ruled_out"):
            table = self.base_table()
            table["roles"]["implementer-hard"] = [
                {"model": "gpt-6.2-sol", "effort": "medium", "family": "gpt", "quota": "codex", "testsFirst": True},
                {"model": "claude-sonnet-5-6", "effort": "medium", "family": "claude", "quota": "claude"},
            ]
            # Exclude claude from test-writer so no other-family test-writer exists for gpt-6.2-sol
            table["roles"]["test-writer"] = [
                {"model": "gpt-6-luna", "effort": "medium", "family": "gpt", "quota": "codex"},
            ]
            self.write_main(
                raw_row("codex", status="auth_required"),
                raw_row("claude", windows=[{"id": "weekly", "percentRemaining": 60}]),
            )
            plan = self.plan("--exclude-account", "codex_2", "implementer-hard", roles=table)
            self.assertEqual(plan["workers"][0]["model"], "claude-sonnet-5-6")
            self.assertEqual(self.unknown_quota(plan), [])

        # Contrast: when test-writer IS auto-added, an unknown candidate for test-writer IS included
        with self.subTest(case="tests_first_auto_added_test_writer_included"):
            table = self.base_table()
            table["roles"]["implementer-hard"] = [
                {"model": "claude-sonnet-5-6", "effort": "medium", "family": "claude", "quota": "claude", "testsFirst": True},
            ]
            self.write_main(
                raw_row("codex", status="auth_required"),
                raw_row("claude", windows=[{"id": "weekly", "percentRemaining": 60}]),
            )
            plan = self.plan("--exclude-account", "codex_2", "implementer-hard", roles=table)
            self.assertEqual([w["role"] for w in plan["workers"]], ["test-writer", "implementer-hard"])
            self.assertEqual(self.unknown_quota(plan), [{
                "provider": "codex",
                "candidateFor": ["test-writer"],
                "chosenFor": ["test-writer"],
                "reasons": [{"source": "quota-axi", "code": "sign_in_required", "detail": None}],
                "action": "Run `codex login`, then plan again.",
            }])
            self.assert_invariant(plan)

    # --- no_source only when chosen ---

    def test_no_source_listed_only_when_chosen(self):
        self.write_settings({})
        table = self.base_table()
        table["providers"]["local"] = {"noSource": True}
        table["providers"]["t3only"] = {"t3": "cursor"}
        table["routes"]["localfam"] = "local-cli"
        table["routes"]["t3fam"] = "t3-cli"
        table["roles"]["scout"] = [
            {"model": "gemini-3.8-flash", "effort": "low", "family": "gemini", "quota": "agy"},
            {"model": "local-1", "family": "localfam", "quota": "local"},
            {"model": "t3only-1", "family": "t3fam", "quota": "t3only"},
        ]

        # Not chosen: agy is fresh (70%), so neither local nor t3only appears in unknownQuota
        self.write_main(raw_row("agy", windows=[{"id": "gemini_5h", "percentRemaining": 70}]))
        plan_not_chosen = self.plan("scout", roles=table)
        self.assertEqual(plan_not_chosen["workers"][0]["model"], "gemini-3.8-flash")
        self.assertEqual(self.unknown_quota(plan_not_chosen), [])

        plan_file = self.plan("scout", roles=table, quota_data={"providers": [
            {"provider": "agy", "limits": [{"name": "gemini_5h", "left": 70}]}]})
        self.assertEqual(self.unknown_quota(plan_file), [])

        # Chosen (noSource: True): local is picked
        plan_local = self.plan("--exclude-model", "gemini-3.8-flash", "--exclude-model", "t3only-1",
                               "scout", roles=table)
        self.assertEqual(self.unknown_quota(plan_local), [{
            "provider": "local",
            "candidateFor": ["scout"],
            "chosenFor": ["scout"],
            "reasons": [{"source": None, "code": "no_source", "detail": None}],
            "action": None,
        }])
        self.assert_invariant(plan_local)

        # Chosen (not in quotaSources["quota-axi"]): t3only is picked
        plan_t3only = self.plan("--exclude-model", "gemini-3.8-flash", "--exclude-model", "local-1",
                                "scout", roles=table)
        self.assertEqual(self.unknown_quota(plan_t3only), [{
            "provider": "t3only",
            "candidateFor": ["scout"],
            "chosenFor": ["scout"],
            "reasons": [{"source": None, "code": "no_source", "detail": None}],
            "action": None,
        }])
        self.assert_invariant(plan_t3only)

    # --- Exact text block, placement, and notes ---

    def test_exact_text_block_placement_and_notes(self):
        self.write_settings({
            "codex": {"driver": "codex", "enabled": True},
            "codex_2": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex-2"}},
            "agy_main": {"driver": "antigravity", "enabled": True},
            "agy_work": {"driver": "antigravity", "enabled": True, "config": {"homePath": "~/.gemini-work"}},
        })
        table = self.base_table()
        table["providers"]["local"] = {"noSource": True}
        table["routes"]["localfam"] = "local-cli"
        table["roles"]["scout"] = [
            {"model": "local-1", "family": "localfam", "quota": "local"},
        ]
        table["limits"]["maxWorkers"] = 1  # gives a note
        self.write_main(
            raw_row("codex", status="auth_required"),
            raw_row("claude", windows=[{"id": "weekly", "percentRemaining": 0}]),
        )
        (self.qdir / "profile-.codex-2.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("codex", account_id="second", status="rate_limited")],
        }))

        text = self.plan("--author-model", "claude-opus-5-6", "reviewer", "scout", roles=table, fmt="text")
        expected_lines = [
            "  Quota unknown:",
            "    codex (chosen: reviewer): quota-axi: sign-in required. Run `codex login`, then plan again.",
            "    codex, account codex_2 (not chosen): quota-axi: failed (rate limited). Plan again later.",
            "    local (chosen: scout): neither T3 nor quota-axi can read this provider.",
        ]
        block = "\n".join(expected_lines)
        self.assertIn(block, text)
        # Placement: after worker rows, before "  Note:" lines, before "Approve?"
        lines = text.splitlines()
        block_start = lines.index("  Quota unknown:")
        first_note = next(i for i, line in enumerate(lines) if line.startswith("  Note:"))
        worker_rows = [i for i, line in enumerate(lines) if line.startswith("  Reviewer") or line.startswith("  Scout")]
        self.assertTrue(worker_rows)
        self.assertGreater(block_start, max(worker_rows))
        self.assertLess(block_start, first_note)
        self.assertEqual(lines[-1], "Approve?")
        # No agy candidate was asked for, so its accounts are not mentioned.
        # No quota read failed / quota-axi failed note.
        self.assertNotIn("agy_work", text)
        self.assertNotIn("quota read failed", text)
        self.assertNotIn("quota-axi failed", text)

        # Several chosen roles joined with ", "
        table_multi = self.base_table()
        table_multi["roles"]["scout"] = [
            {"model": "gpt-6-luna", "effort": "low", "family": "gpt", "quota": "codex"},
        ]
        text_multi = self.plan("implementer-hard", "scout", roles=table_multi, fmt="text")
        self.assertIn("    codex (chosen: implementer-hard, scout): quota-axi: sign-in required. "
                      "Run `codex login`, then plan again.", text_multi)

    # --- --quota FILE and --quota none ---

    def test_quota_file_and_quota_none(self):
        # --quota FILE: missing provider and non-applying limit
        q_file = {"providers": [
            {"provider": "claude", "limits": [{"name": "weekly", "left": 60}]},
            {"provider": "zai", "limits": [{"name": "mcp_month", "left": 80}]},
        ]}
        plan_file = self.plan("implementer-hard", "scout", quota_data=q_file)
        by_provider = {e["provider"]: e for e in self.unknown_quota(plan_file)}
        self.assertEqual(by_provider["codex"], {
            "provider": "codex",
            "candidateFor": ["implementer-hard"],
            "chosenFor": [],
            "reasons": [{"source": "quota file", "code": "source_failed", "detail": "no limits in the file"}],
            "action": "Plan again later.",
        })
        self.assertEqual(by_provider["agy"], {
            "provider": "agy",
            "candidateFor": ["scout"],
            "chosenFor": ["scout"],
            "reasons": [{"source": "quota file", "code": "source_failed", "detail": "no limits in the file"}],
            "action": "Plan again later.",
        })
        self.assertEqual(by_provider["zai"], {
            "provider": "zai",
            "candidateFor": ["scout"],
            "chosenFor": [],
            "reasons": [{"source": "quota file", "code": "source_failed",
                         "detail": "no limit that counts for glm-5.3-flash"}],
            "action": "Plan again later.",
        })
        self.assert_invariant(plan_file)

        text_file = self.plan("implementer-hard", quota_data=q_file, fmt="text")
        self.assertIn("    codex (not chosen): quota file: failed (no limits in the file). Plan again later.",
                      text_file)

        # --quota none: unknownQuota is [] and no text block
        plan_none = self.plan("implementer-hard", quota_arg="none")
        self.assertEqual(self.unknown_quota(plan_none), [])
        self.assertIsNone(plan_none["workers"][0]["quotaRemaining"])
        text_none = self.plan("implementer-hard", quota_arg="none", fmt="text")
        self.assertNotIn("Quota unknown:", text_none)

    # --- Secrets test ---

    def test_secrets_never_leak_from_any_fixture_or_output(self):
        install_fake_clis(self.bin)
        install_fake_skill(self.home)
        spec_path = self.root / "spec.md"
        spec_path.write_text("# Spec\nChange x to 2.\n", encoding="utf-8")
        record = self.root / "record"
        record.mkdir()
        repo = self.root / "repo"
        repo.mkdir()
        subprocess.run([*GIT, "init", "-q", str(repo)], check=True)
        (repo / "app.py").write_text("x = 1\n")
        subprocess.run([*GIT, "-C", str(repo), "add", "."], check=True)
        subprocess.run([*GIT, "-C", str(repo), "commit", "-qm", "init"], check=True)
        (repo / "app.py").write_text("x = 2\n")

        at_dir = self.home / ".codex-SECRET_PATH_EMAIL@example.com"
        self.write_settings({
            "codex": {
                "driver": "codex",
                "enabled": True,
                "apiKey": "SECRET_T3_API_KEY_MAIN",
                "config": {"homePath": "~/.codex", "apiKey": "SECRET_T3_CFG_KEY_MAIN", "token": "SECRET_T3_TOKEN_MAIN"},
                "environment": [
                    {"name": "OPENAI_API_KEY", "value": "SECRET_ENV_OPENAI_KEY"},
                    {"name": "CODEX_HOME", "value": "~/.codex"},
                ],
            },
            "codex_secret": {
                "driver": "codex",
                "enabled": True,
                "apiKey": "SECRET_T3_API_KEY_EXTRA",
                "config": {"homePath": str(at_dir)},
                "environment": [
                    {"name": "ANTHROPIC_API_KEY", "value": "SECRET_ENV_ANTHROPIC_KEY"},
                ],
            },
        })

        roles_path = self.root / "roles.json"
        roles_path.write_text(json.dumps(self.base_table()))

        markers = (
            "SECRET_T3_API_KEY_MAIN",
            "SECRET_T3_CFG_KEY_MAIN",
            "SECRET_T3_TOKEN_MAIN",
            "SECRET_ENV_OPENAI_KEY",
            "SECRET_T3_API_KEY_EXTRA",
            "SECRET_ENV_ANTHROPIC_KEY",
            "SECRET_PATH_EMAIL@example.com",
            "SECRET_STATE_ERROR",
            "SECRET_REMEDY_CMD",
            "SECRET_STATUS_EMAIL@example.com",
            "SECRET_ROW_EMAIL@example.com",
            "SECRET_ROW_ACCT_ID",
            "SECRET_ROW_ACCT_NAME",
            "SECRET_LOCATOR_PATH",
            "SECRET_ATTEMPT_CMD",
            "SECRET_ATTEMPT_ERR",
            "SECRET_WIN_ID",
            "SECRET_WIN_LABEL",
            "SECRET_STDERR_TOKEN",
            "SECRET_STDERR_EMAIL@example.com",
            "SECRET_GARBAGE_TOKEN",
            "SECRET_GARBAGE_EMAIL@example.com",
            "SECRET_GARBAGE_STDERR",
        )

        # Case 1: structured quota-axi rows with secrets in every free-text field + stderr
        main_codex = {
            "provider": "codex",
            "state": {
                "status": "error",
                "error": "SECRET_STATE_ERROR",
                "remedyCommand": "SECRET_REMEDY_CMD",
            },
            "remedyCommand": "SECRET_REMEDY_CMD",
            "account": {
                "accountId": "SECRET_ROW_ACCT_ID",
                "email": "SECRET_ROW_EMAIL@example.com",
                "name": "SECRET_ROW_ACCT_NAME",
            },
            "accountLocator": {"path": "/secret/SECRET_LOCATOR_PATH"},
            "attempts": [{"cmd": "SECRET_ATTEMPT_CMD", "error": "SECRET_ATTEMPT_ERR"}],
            "windows": [{"id": "SECRET_WIN_ID", "label": "SECRET_WIN_LABEL", "percentRemaining": None}],
        }
        extra_codex = {
            "provider": "codex",
            "state": {
                "status": "auth_required",
                "error": "SECRET_STATE_ERROR",
                "remedyCommand": "SECRET_REMEDY_CMD",
            },
            "account": {
                "accountId": "SECRET_ROW_ACCT_ID",
                "email": "SECRET_ROW_EMAIL@example.com",
            },
            "accountLocator": {"path": "/secret/SECRET_LOCATOR_PATH"},
            "attempts": [{"cmd": "SECRET_ATTEMPT_CMD"}],
            "windows": [{"id": "SECRET_WIN_ID", "label": "SECRET_WIN_LABEL", "percentRemaining": None}],
        }
        main_claude = {
            "provider": "claude",
            "state": {
                "status": "failed for SECRET_STATUS_EMAIL@example.com",
                "error": "SECRET_STATE_ERROR",
            },
            "account": {"email": "SECRET_ROW_EMAIL@example.com", "accountId": "SECRET_ROW_ACCT_ID"},
            "windows": [{"id": "SECRET_WIN_ID", "label": "SECRET_WIN_LABEL", "percentRemaining": None}],
        }
        self.write_main(main_codex, main_claude)
        (self.qdir / "main.stderr").write_text(
            "fatal: token SECRET_STDERR_TOKEN for SECRET_STDERR_EMAIL@example.com\n"
        )
        (self.qdir / f"profile-{at_dir.name}.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [extra_codex],
        }))
        (self.qdir / f"profile-{at_dir.name}.stderr").write_text(
            "stderr SECRET_STDERR_TOKEN SECRET_STDERR_EMAIL@example.com\n"
        )

        env = self.env({"FAKE_RECORD": str(record)})

        def check_run(label):
            outputs = []
            for fmt in ("json", "text"):
                out = self.run_plan("implementer-hard", fmt=fmt)
                self.assertEqual(out.returncode, 0, out.stderr)
                outputs.append((f"plan-{fmt}", out.stdout + out.stderr))
            for extra_args in (("--plan-only",), ()):
                out = subprocess.run(
                    [sys.executable, str(REVIEW_SCRIPT), "--roles", str(roles_path), "--quota", "live",
                     "--settings", str(self.settings), "--spec", str(spec_path),
                     "--author-model", "claude-opus-5-6", *extra_args],
                    cwd=repo, capture_output=True, text=True, env=env,
                )
                self.assertEqual(out.returncode, 0, out.stderr)
                outputs.append((f"review-{extra_args or 'run'}", out.stdout + out.stderr))

            # Recorded fake arguments (argv)
            for call in self.calls():
                outputs.append(("quota-axi-argv", json.dumps(call["argv"])))
            for rec_file in record.glob("*.json"):
                rec = json.loads(rec_file.read_text())
                outputs.append((f"fake-cli-argv-{rec_file.name}", json.dumps(rec["argv"])))

            # All files in the review log folder
            log_root = repo / ".git/multi-llm"
            self.assertTrue(log_root.is_dir(), "expected review log folder")
            log_files = [p for p in log_root.rglob("*") if p.is_file()]
            self.assertTrue(log_files, "expected files in review log folder")
            for lf in log_files:
                outputs.append((f"log-{lf.name}", lf.read_text(errors="replace")))

            for where, text in outputs:
                for marker in markers:
                    self.assertNotIn(marker, text, f"[{label}] leaked {marker!r} in {where}")

        check_run("structured")

        # Case 2: garbage stdout + stderr from quota-axi
        (self.qdir / "main.json").write_text(
            "<html>SECRET_GARBAGE_TOKEN SECRET_GARBAGE_EMAIL@example.com</html>"
        )
        (self.qdir / "main.stderr").write_text("SECRET_GARBAGE_STDERR\n")
        check_run("garbage")


if __name__ == "__main__":
    unittest.main()
