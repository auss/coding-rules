"""T3 as the first quota source: plan-workers and review-change run as commands, with a fake t3 and quota-axi."""
import json
import shutil
import subprocess
import sys
import time
import unittest

from test_launch_worker import TESTS, install_fake_clis
from test_quota import QuotaHarness, raw_row
from test_review_change import GIT, SCRIPT as REVIEW_SCRIPT, install_fake_skill

ENVIRONMENT = "SECRET-environment-id"
EMAIL = "SECRET-owner@example.com"
USAGE_PAGE = "Open T3's Usage page, then plan again."
WEEKLY_RESET = "2026-12-28T00:00:00.000Z"


def window(name, left, resets_at=WEEKLY_RESET, minutes=10080, **extra):
    found = {"id": name, "kind": "weekly", "label": f"SECRET-label {EMAIL}", "usedPercent": 100 - left,
             "remainingPercent": left, "resetsAt": resets_at, "windowDurationMins": minutes, **extra}
    return {key: value for key, value in found.items() if value is not None}


def t3_row(driver, instance, *windows, checked_at="2026-12-24T11:50:00.000Z", **extra):
    return {"id": f"{ENVIRONMENT}:{instance}", "driver": driver, "displayName": "SECRET-display-name",
            "email": EMAIL, "plan": "SECRET-plan", "sourceLabel": None,
            "limits": {"checkedAt": checked_at, "windows": list(windows)}, **extra}


def proxied_row(driver, *windows, **extra):
    return t3_row(driver, f"cliproxy-SECRET-label:{EMAIL}:SECRET-auth-id", *windows, sourceLabel="SECRET-label", **extra)


def axi_row(provider, left, **extra):
    return raw_row(provider, windows=[{"id": "weekly", "percentRemaining": left, "resetsAt": WEEKLY_RESET,
                                       "windowSeconds": 604800}], **extra)


def failed(source, detail):
    return {"source": source, "code": "source_failed", "detail": detail}


SIGN_IN = {"source": "quota-axi", "code": "sign_in_required", "detail": None}


class T3Harness(QuotaHarness):
    def setUp(self):
        super().setUp()
        (self.bin / "t3").symlink_to(TESTS / "fake_t3.py")
        self.extra_env = {}
        self.instances({"codex": {"driver": "codex"}, "claudeAgent": {"driver": "claudeAgent"}})
        self.axi(axi_row("codex", 40), axi_row("claude", 30))

    def base_table(self, floor=10):
        table = super().base_table(floor=floor)
        for provider, command in (("codex", "codex login"), ("claude", "claude auth login"), ("agy", "agy login"),
                                  ("cursor", "cursor-agent login")):
            table["providers"].setdefault(provider, {})["signIn"] = command
        table["routes"]["cursor"] = "cursor-agent"
        return table

    def env(self, extra=None):
        return super().env({"PYTHONPATH": str(TESTS / "fake_python"), "FAKE_NOW": "2026-12-24T12:00:00+00:00",
                            **self.extra_env, **(extra or {})})

    def instances(self, instances):
        self.settings.write_text(json.dumps({"providerInstances": instances}))

    def t3(self, *rows, **extra):
        self.t3_prints(json.dumps({"readAt": "2026-12-24T12:00:00.000Z", "cached": True, "accounts": list(rows),
                                   "quotaSources": [], "notices": [], **extra}))

    def t3_prints(self, text):
        (self.qdir / "t3.json").write_text(text)

    def axi(self, *rows):
        (self.qdir / "main.json").write_text(json.dumps({"generatedAt": "2026-12-24T12:00:00Z",
                                                         "providers": list(rows)}))

    def axi_profile(self, home, row):
        (self.qdir / f"profile-{home}.json").write_text(json.dumps({"providers": [row]}))

    def t3_calls(self):
        path = self.qdir / "t3-calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []


class T3QuotaTests(T3Harness):
    def codex(self, *args, **kwargs):
        """(the codex worker, its unknown-quota entry or None) when only codex can be picked."""
        plan = self.plan("--exclude-model", "claude-sonnet-5-6", *args, "implementer-hard", **kwargs)
        [worker] = plan["workers"]
        return worker, next((e for e in plan["unknownQuota"] if "account" not in e), None)

    def cursor_table(self, model="composer-2.5"):
        table = self.base_table()
        table["roles"]["scout"] = [{"model": model, "family": "cursor", "quota": "cursor"}]
        return table

    def assert_codex_unknown(self, reasons, action):
        worker, entry = self.codex()
        self.assertIsNone(worker["quotaRemaining"])
        self.assertEqual((entry["reasons"], entry["action"]), (reasons, action))

    # --- Which source wins ---

    def test_t3_wins_when_both_sources_are_valid(self):
        # Half of the week is left at the time of the reading: 80% left gives a gap of 1.2.
        self.t3(t3_row("codex", "codex", window("primary", 93, "2026-12-24T14:00:00.000Z", 300), window("secondary", 80),
                       checked_at="2026-12-24T12:00:00.000Z"))
        worker, entry = self.codex()
        self.assertEqual((worker["quotaRemaining"], worker["spendPriority"]), (80, 1.2))
        self.assertNotIn("account", worker)
        self.assertIsNone(entry)
        self.assertEqual([call["argv"] for call in self.t3_calls()], [["usage", "limits"]])
        self.assertEqual(len(self.calls()), 1)

    def test_sources_are_chosen_per_provider_and_never_mixed_within_one(self):
        # T3 has no 5-hour limit for codex. quota-axi's spent one must not be added to T3's reading.
        self.axi(raw_row("codex", windows=[{"id": "five_hour", "percentRemaining": 0}]), axi_row("claude", 30))
        self.t3(t3_row("codex", "codex", window("secondary", 80)))
        self.assertEqual(self.codex()[0]["quotaRemaining"], 80)
        plan = self.plan("--exclude-model", "gpt-6.2-sol", "implementer-hard")
        self.assertEqual(plan["workers"][0]["quotaRemaining"], 30)

    def test_times_are_calculated_for_the_moment_t3_checked(self):
        # At checkedAt exactly half of the week was left, 20 minutes ago.
        self.t3(t3_row("codex", "codex", window("secondary", 80, "2026-12-27T23:40:00.000Z"),
                       checked_at="2026-12-24T11:40:00.000Z"))
        self.assertEqual(self.codex()[0]["spendPriority"], 1.2)

    def test_missing_reset_and_length_are_taken_as_missing(self):
        self.t3(t3_row("codex", "codex", window("secondary", 80, resets_at=None, minutes=None)))
        worker, _ = self.codex()
        self.assertEqual((worker["quotaRemaining"], worker["spendPriority"]), (80, None))
        # A monthly limit without a length uses the calendar month before its reset, as for quota-axi.
        self.t3(t3_row("codex", "codex", window("monthly", 80, "2026-12-15T00:00:00.000Z", None, kind="monthly"),
                       checked_at="2026-11-30T00:00:00.000Z"))
        self.extra_env["FAKE_NOW"] = "2026-11-30T00:00:00+00:00"
        self.assertEqual(self.codex()[0]["spendPriority"], 1.2)

    # --- Age and resets ---

    def test_number_counts_until_it_is_30_minutes_old(self):
        for checked_at, left in (("2026-12-24T11:30:00.000Z", 80), ("2026-12-24T11:29:59.999Z", 40)):
            with self.subTest(checked_at=checked_at):
                self.t3(t3_row("codex", "codex", window("secondary", 80), checked_at=checked_at))
                self.assertEqual(self.codex()[0]["quotaRemaining"], left)

    def test_old_number_says_its_age_and_what_to_do(self):
        self.axi(raw_row("codex", status="auth_required"))
        for checked_at, age in (("2026-12-24T11:29:59.999Z", "31 minutes old"), ("2026-12-24T08:45:00.000Z", "3 hours old"),
                                ("2026-12-21T11:00:00.000Z", "3 days old")):
            with self.subTest(age=age):
                self.t3(t3_row("codex", "codex", window("secondary", 80), checked_at=checked_at))
                self.assert_codex_unknown([{"source": "T3", "code": "old_number", "detail": age}, SIGN_IN], USAGE_PAGE)
        text = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard", fmt="text")
        self.assertIn("    codex (chosen: implementer-hard): T3's number is 3 days old; quota-axi: sign-in required. "
                      "Open T3's Usage page, then plan again.", text)

    def test_number_does_not_count_after_a_limit_that_applies_has_reset(self):
        for resets_at, left in (("2026-12-24T12:00:01.000Z", 80), ("2026-12-24T12:00:00.000Z", 40),
                                ("2026-12-24T11:55:00.000Z", 40)):
            with self.subTest(resets_at=resets_at):
                self.t3(t3_row("codex", "codex", window("primary", 90, resets_at, 300), window("secondary", 80)))
                self.assertEqual(self.codex()[0]["quotaRemaining"], left)
        self.axi(raw_row("codex", status="rate_limited"))
        self.assert_codex_unknown([{"source": "T3", "code": "old_number",
                                    "detail": "10 minutes old, and primary has reset since"},
                                   failed("quota-axi", "rate limited")], USAGE_PAGE)

    def test_reset_of_a_limit_that_counts_for_no_candidate_does_not_matter(self):
        # No candidate is a Fable model.
        self.t3(t3_row("claudeAgent", "claudeAgent", window("seven_day", 80),
                       window("seven_day_fable", 10, "2026-12-24T11:55:00.000Z")))
        plan = self.plan("--exclude-model", "gpt-6.2-sol", "implementer-hard")
        self.assertEqual(plan["workers"][0]["quotaRemaining"], 80)

    # --- T3 fails as a whole ---

    def test_failed_t3_never_hides_quota_axi_and_leaves_its_action(self):
        cases = [
            ("not_running", None, None, "exit code 1, is T3 running?"),
            ("other_exit_code", None, "7", "exit code 7, is T3 running?"),
            ("empty", "", "0", "unexpected output"),
            ("invalid_json", "<html>SECRET</html>", None, "unexpected output"),
            ("broken_json", '{"accounts": [}', None, "unexpected output"),
            ("deeply_nested", "[" * 200000, None, "unexpected output"),
            ("list", "[]", None, "unexpected output"),
            ("no_accounts", "{}", None, "unexpected output"),
            ("accounts_not_a_list", '{"accounts": {"codex": 1}}', None, "unexpected output"),
            ("no_row_recognised", '{"accounts": ["codex", {"provider": "codex", "instance": "codex"}]}', None,
             "unexpected output"),
        ]
        for label, printed, exit_code, detail in cases:
            with self.subTest(case=label):
                for name, content in (("t3.json", printed), ("t3.exit", exit_code)):
                    (self.qdir / name).unlink(missing_ok=True)
                    if content is not None:
                        (self.qdir / name).write_text(content)
                self.axi(axi_row("codex", 40))
                self.assertEqual(self.codex()[0]["quotaRemaining"], 40)
                self.axi(raw_row("codex", status="auth_required"))
                self.assert_codex_unknown([failed("T3", detail), SIGN_IN], "Run `codex login`, then plan again.")

    def test_hanging_t3_is_stopped_after_30_seconds_with_its_children(self):
        (self.qdir / "t3.hang").touch()
        self.extra_env["FAKE_T3_WAIT"] = "3"  # long enough for the fake to start its child
        started = time.monotonic()
        self.assertEqual(self.codex()[0]["quotaRemaining"], 40)
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual((self.qdir / "t3.timeout").read_text(), "30")
        child = int((self.qdir / "t3.hang").read_text())
        for _ in range(100):  # a killed child stays visible until init has collected it
            if not running(child):
                break
            time.sleep(0.05)
        self.assertFalse(running(child))
        self.extra_env["FAKE_T3_WAIT"] = "0.2"
        self.axi(raw_row("codex", status="auth_required"))
        self.assert_codex_unknown([failed("T3", "timed out"), SIGN_IN], "Run `codex login`, then plan again.")

    def test_without_t3_the_plan_never_mentions_it(self):
        (self.bin / "t3").unlink()
        self.axi(raw_row("codex", status="auth_required"), axi_row("claude", 30))
        text = self.plan("implementer-hard", fmt="text")
        self.assertIn("    codex (not chosen): quota-axi: sign-in required. Run `codex login`, then plan again.", text)
        self.assertNotIn("T3", text)
        self.assertIn("(quota 30%", text)

    def test_quota_axi_failing_does_not_hide_t3(self):
        self.t3(t3_row("codex", "codex", window("secondary", 80)))
        (self.qdir / "main.json").unlink()
        self.assertEqual(self.codex()[0]["quotaRemaining"], 80)
        (self.bin / "quota-axi").unlink()
        self.assertEqual(self.codex()[0]["quotaRemaining"], 80)

    def test_both_sources_run_at_the_same_time_without_the_jev_key(self):
        self.t3(t3_row("codex", "codex", window("secondary", 80)))
        (self.qdir / "meet").touch()  # each source fails unless the other one starts while it runs
        self.extra_env["TYPESAFE_API_KEY"] = "SECRET-jev-key"
        plan = self.plan("implementer-hard")
        self.assertEqual((plan["workers"][0]["quotaRemaining"], plan["unknownQuota"]), (80, []))
        for call in self.t3_calls() + self.calls():
            self.assertFalse(call["TYPESAFE_API_KEY"], call)

    # --- Untrusted rows ---

    def test_malformed_row_is_skipped_beside_a_good_one(self):
        good = window("secondary", 80)
        cases = {
            "limits_missing": {"limits": None},
            "limits_a_list": {"limits": [good]},
            "windows_missing": {"limits": {"checkedAt": "2026-12-24T11:50:00Z"}},
            "window_not_an_object": {"limits": {"checkedAt": "2026-12-24T11:50:00Z", "windows": [good, "weekly"]}},
            "checked_at_missing": {"limits": {"windows": [good]}},
            "checked_at_a_number": {"limits": {"checkedAt": 1782300000, "windows": [good]}},
            "checked_at_in_the_future": {"limits": {"checkedAt": "2026-12-24T12:00:01Z", "windows": [good]}},
        }
        for key, values in {"remainingPercent": (None, "80", True, -1, 101, float("nan"), float("inf"), 10 ** 400),
                            "resetsAt": ("soon", 5, "2026-99-99T00:00:00Z"),
                            "windowDurationMins": (0, -5, "300", True, float("inf"), 1e300, 10 ** 400)}.items():
            for value in values:
                cases[f"{key}={str(value)[:12]}"] = {"limits": {
                    "checkedAt": "2026-12-24T11:50:00Z", "windows": [good, {**good, "id": "other", key: value}]}}
        self.axi(raw_row("codex", status="auth_required"))
        for label, change in cases.items():
            with self.subTest(case=label):
                self.t3(t3_row("codex", "codex", **change), t3_row("claudeAgent", "claudeAgent", window("seven_day", 70)))
                plan = self.plan("implementer-hard")
                self.assertEqual((plan["workers"][0]["model"], plan["workers"][0]["quotaRemaining"]),
                                 ("claude-sonnet-5-6", 70))
                [entry] = plan["unknownQuota"]
                self.assertEqual((entry["provider"], entry["reasons"], entry["action"]),
                                 ("codex", [failed("T3", "unexpected row"), SIGN_IN],
                                  "Check the account codex in T3, then plan again."))

    def test_rows_that_name_no_login_are_ignored(self):
        self.t3("codex", None, 5, {}, {"id": 5, "driver": "codex"}, {"id": "codex", "driver": "codex"},
                {"id": f"{ENVIRONMENT}:codex", "driver": ["codex"]}, t3_row("codex", "codex", window("secondary", 80)))
        self.assertEqual(self.codex()[0]["quotaRemaining"], 80)

    def test_limit_with_an_odd_name_counts_but_is_not_quoted(self):
        for name in (f"cap of {EMAIL}", ["x"], None):
            with self.subTest(name=name):
                self.t3(t3_row("codex", "codex", window("secondary", 80), {**window("x", 5), "id": name}))
                worker, _ = self.codex()
                self.assertEqual(worker["capacityCheck"]["failed"][0]["limit"], "unnamed")

    def test_row_without_a_limit_that_counts_falls_back(self):
        table = self.base_table()
        table["providers"]["codex"]["limits"] = [{"names": ["other_model"], "models": ["gpt-9"]}]
        for windows in ([], [window("other_model", 90)]):
            with self.subTest(windows=len(windows)):
                self.t3(t3_row("codex", "codex", *windows))
                self.axi(axi_row("codex", 40))
                self.assertEqual(self.codex(roles=table)[0]["quotaRemaining"], 40)
                self.axi(raw_row("codex", windows=[]))
                _, entry = self.codex(roles=table)
                self.assertEqual(entry["reasons"], [failed("T3", "no limit that counts for gpt-6.2-sol"),
                                                    failed("quota-axi", "no limit that counts for gpt-6.2-sol")])

    # --- The number must belong to the worker's login ---

    def test_proxied_rows_do_not_count_and_the_login_is_named(self):
        self.axi(raw_row("codex", status="auth_required"), raw_row("claude", status="auth_required"))
        self.t3(proxied_row("codex", window("secondary", 80)), proxied_row("claudeAgent", window("seven_day", 70)),
                # The right name, but reached through a proxy.
                t3_row("codex", "codex", window("secondary", 90), sourceLabel="proxy.example"),
                # Another driver's instance with the login's name.
                t3_row("opencode", "claudeAgent", window("seven_day", 90)))
        plan = self.plan("implementer-hard")
        self.assertIsNone(plan["workers"][0]["quotaRemaining"])
        for entry, login in zip(plan["unknownQuota"], ("codex", "claudeAgent")):
            self.assertEqual(entry["reasons"], [{"source": "T3", "code": "login_not_matched", "detail": login}, SIGN_IN])
            self.assertEqual(entry["action"], f"Check the account {login} in T3, then plan again.")
        text = self.plan("implementer-hard", fmt="text")
        self.assertIn("    codex (chosen: implementer-hard): T3 shows no number for the login codex; quota-axi: sign-in "
                      "required. Check the account codex in T3, then plan again.", text)
        self.assertNotIn("codex login", text)
        self.assertNotIn("claude auth login", text)

    def test_main_login_is_matched_by_its_instance_name_not_by_the_driver(self):
        self.instances({"codex": {"driver": "codex", "config": {"homePath": "~/.codex-other"}},
                        "codex_home": {"driver": "codex"}})
        self.t3(t3_row("codex", "codex", window("secondary", 60)), t3_row("codex", "codex_home", window("secondary", 80)))
        worker, _ = self.codex("--exclude-account", "codex")
        self.assertNotIn("account", worker)
        self.assertEqual(worker["quotaRemaining"], 80)

    def test_login_without_a_t3_instance_is_not_matched(self):
        self.instances({})
        self.t3(t3_row("codex", "codex", window("secondary", 80)))
        self.assertEqual(self.codex()[0]["quotaRemaining"], 40)

    # --- Cursor and agy ---

    def test_cursor_row_counts_only_with_cursors_own_limits(self):
        self.axi(axi_row("cursor", 40))
        monthly = "2027-01-08T00:00:00.000Z"
        for name in ("totalPercentUsed", "autoPercentUsed"):
            with self.subTest(limit=name):
                self.t3(t3_row("cursor", "cursor", window(name, 80, monthly, 44640)))
                self.assertEqual(self.plan("scout", roles=self.cursor_table())["workers"][0]["quotaRemaining"], 80)
        self.t3(t3_row("cursor", "cursor", window("apiPercentUsed", 60, monthly, 44640)))
        other = self.cursor_table("claude-opus-5-6")
        self.assertEqual(self.plan("scout", roles=other)["workers"][0]["quotaRemaining"], 60)

        self.t3(t3_row("cursor", "cursor", window("subscription", 100)))
        self.assertEqual(self.plan("scout", roles=self.cursor_table())["workers"][0]["quotaRemaining"], 40)
        self.axi(raw_row("cursor", status="auth_required"))
        [entry] = self.plan("scout", roles=self.cursor_table())["unknownQuota"]
        self.assertEqual(entry["reasons"], [
            {"source": "T3", "code": "source_failed", "detail": "no limits of Cursor's own"}, SIGN_IN])
        self.assertEqual(entry["action"], "Run `cursor-agent login`, then plan again.")

    def test_terminal_agy_login_is_read_from_quota_axi(self):
        # T3 stores no login for its account here, so the terminal's counts and T3's row does not.
        self.instances({"antigravity": {"driver": "antigravity"}})
        self.t3(t3_row("antigravity", "antigravity", window("gemini-weekly", 80)))
        self.axi(raw_row("agy", windows=[{"id": "gemini_weekly", "percentRemaining": 40}]))
        plan = self.plan("--exclude-model", "glm-5.3-flash", "scout")
        self.assertEqual(plan["workers"][0]["quotaRemaining"], 40)
        self.axi(raw_row("agy", status="auth_required"))
        [entry] = self.plan("--exclude-model", "glm-5.3-flash", "scout")["unknownQuota"]
        self.assertEqual(entry["reasons"][0], {**SIGN_IN, "login": "agy terminal login"})
        self.assertTrue(entry["action"].startswith("Run `agy login`, then plan again."), entry["action"])

    def test_t3_is_not_started_when_it_covers_no_provider_in_use(self):
        self.plan("scout", override={"families": ["gemini", "glm"]})
        self.assertEqual(self.t3_calls(), [])

    def test_provider_that_only_t3_can_read(self):
        table = self.cursor_table()
        table["quotaSources"]["quota-axi"].remove("cursor")
        self.t3(t3_row("cursor", "cursor", window("totalPercentUsed", 80)))
        self.assertEqual(self.plan("scout", roles=table)["workers"][0]["quotaRemaining"], 80)
        self.t3()
        [entry] = self.plan("scout", roles=table)["unknownQuota"]
        self.assertEqual(entry["reasons"], [
            {"source": "T3", "code": "source_failed", "detail": "no limits of Cursor's own"}])

    # --- Separate accounts ---

    def separate_accounts(self):
        self.instances({"codex": {"driver": "codex"},
                        "codex_covered": {"driver": "codex", "config": {"homePath": "~/.codex-covered"}},
                        "codex_other": {"driver": "codex", "config": {"homePath": "~/.codex-other"}}})

    def test_quota_axi_is_started_only_for_the_separate_account_t3_does_not_cover(self):
        self.separate_accounts()
        self.axi(axi_row("codex", 20))
        self.axi_profile(".codex-other", axi_row("codex", 50, account_id="other"))
        self.t3(t3_row("codex", "codex_covered", window("secondary", 80)))
        worker, _ = self.codex()
        self.assertEqual((worker["account"], worker["t3Instance"], worker["quotaRemaining"]),
                         ("codex_covered", "codex_covered", 80))
        profiles = [call for call in self.calls() if "--profile-only" in call["argv"]]
        self.assertEqual([call["CODEX_HOME"] for call in profiles], [str(self.home / ".codex-other")])
        self.assertEqual(self.codex("--exclude-account", "codex_covered")[0]["quotaRemaining"], 50)

    def test_separate_account_unknown_in_both_sources_gives_both_reasons(self):
        self.separate_accounts()
        self.t3(t3_row("codex", "codex_covered", window("secondary", 80), checked_at="2026-12-24T09:00:00Z"))
        self.axi_profile(".codex-covered", raw_row("codex", status="auth_required"))
        plan = self.plan("implementer-hard")
        [entry] = plan["unknownQuota"]
        self.assertEqual((entry["accounts"], entry["accountsRead"]), (3, 1))
        self.assertEqual(entry["reasons"], [
            {"source": "T3", "code": "old_number", "detail": "3 hours old", "login": "codex_covered"},
            {**SIGN_IN, "login": "codex_covered"},
            {"source": "T3", "code": "login_not_matched", "detail": "codex_other", "login": "codex_other"},
            {**failed("quota-axi", "exit code 1"), "login": "codex_other"}])
        self.assertEqual(entry["action"], f"{USAGE_PAGE} Check the account codex_other in T3, then plan again.")

    def test_same_login_in_two_folders_is_one_account_whichever_source_read_it(self):
        self.instances({"codex": {"driver": "codex"},
                        "codex_dup": {"driver": "codex", "config": {"homePath": "~/.codex-dup"}}})
        merged = "codex_dup: same login as codex, merged"
        main, dup = (t3_row("codex", name, window("secondary", 80)) for name in ("codex", "codex_dup"))
        self.t3(main, dup)
        self.assertIn(merged, self.plan("implementer-hard")["notes"])
        # Two workspaces can share an email.
        self.t3(main, {**dup, "plan": "another"})
        self.assertNotIn(merged, self.plan("implementer-hard")["notes"])
        # T3 read the main login, and quota-axi the other folder.
        self.t3(main)
        self.axi_profile(".codex-dup", axi_row("codex", 40))
        self.assertIn(merged, self.plan("implementer-hard")["notes"])

    # --- Secrets ---

    def test_nothing_from_t3s_free_text_reaches_output_arguments_or_logs(self):
        install_fake_clis(self.bin)
        install_fake_skill(self.home)
        record = self.root / "record"
        record.mkdir()
        spec = self.root / "spec.md"
        spec.write_text("# Spec\nChange x to 2.\n")
        repo = self.root / "repo"
        subprocess.run([*GIT, "init", "-q", str(repo)], check=True)
        (repo / "app.py").write_text("x = 1\n")
        subprocess.run([*GIT, "-C", str(repo), "commit", "-q", "--allow-empty", "-m", "init"], check=True)
        self.extra_env.update(FAKE_RECORD=str(record), TYPESAFE_API_KEY="SECRET-jev-key")
        self.separate_accounts()
        for name in (".codex-covered", ".codex-other"):
            (self.home / name).mkdir()
            (self.home / name / "signed-in").touch()
        (self.qdir / "t3.stderr").write_text(f"SECRET-stderr {EMAIL}\n")
        notices = [f"SECRET-notice for {EMAIL}", {"message": f"SECRET-notice {EMAIL}"}]
        usage = {"notices": notices, "quotaSources": [{"name": "SECRET-source", "managementKey": "SECRET-key"}]}
        old = {"checked_at": "2026-12-24T09:00:00Z"}
        cases = {
            "valid": [t3_row("codex", "codex", window("secondary", 80)), proxied_row("codex", window("secondary", 5))],
            "odd_limits": [t3_row("codex", "codex", window(f"SECRET {EMAIL}", 5))],
            "old": [t3_row("codex", name, window("secondary", 80), **old) for name in ("codex", "codex_covered")],
            "reset": [t3_row("codex", "codex", window(f"SECRET {EMAIL}", 5, "2026-12-24T11:59:00Z"))],
            "proxied": [proxied_row("codex", window("secondary", 80)), proxied_row("claudeAgent")],
            "malformed": [t3_row("codex", "codex", limits=f"SECRET {EMAIL}"), f"SECRET {EMAIL}"],
        }
        self.axi(raw_row("codex", status="rate_limited"))
        roles = self.root / "roles.json"
        for label, rows in [*cases.items(), ("garbage", None)]:
            if rows is None:
                self.t3_prints(f"<html>SECRET {EMAIL}</html>")
            else:
                self.t3(*rows, **usage)
            outputs = []
            for fmt in ("json", "text"):
                outputs.append(self.run_plan("implementer-hard", "reviewer", fmt=fmt))
            for args in (["--plan-only"], []):
                outputs.append(subprocess.run(
                    [sys.executable, str(REVIEW_SCRIPT), "--roles", str(roles), "--quota", "live", "--settings",
                     str(self.settings), "--spec", str(spec), "--author-model", "claude-opus-5-6", *args],
                    cwd=repo, capture_output=True, text=True, env=self.env()))
            texts = [out.stdout + out.stderr for out in outputs]
            for out in outputs:
                self.assertIn(out.returncode, (0, 3), (label, out.stderr))
            texts += [json.dumps(call["argv"]) for call in self.calls() + self.t3_calls()]
            texts += [path.read_text() for path in record.iterdir()]
            texts += [path.read_text() for path in (repo / ".git/multi-llm").rglob("*") if path.is_file()]
            for text in texts:
                for marker in ("SECRET", "@example.com"):
                    self.assertNotIn(marker, text, label)

    def test_review_change_explains_the_reviewers_quota_from_both_sources(self):
        install_fake_clis(self.bin)
        install_fake_skill(self.home)
        record = self.root / "record"
        record.mkdir()
        self.extra_env["FAKE_RECORD"] = str(record)
        spec = self.root / "spec.md"
        spec.write_text("# Spec\nChange x to 2.\n")
        repo = self.root / "repo"
        subprocess.run([*GIT, "init", "-q", str(repo)], check=True)
        (repo / "app.py").write_text("x = 1\n")
        subprocess.run([*GIT, "-C", str(repo), "commit", "-q", "--allow-empty", "-m", "init"], check=True)
        roles = self.root / "roles.json"
        roles.write_text(json.dumps(self.base_table()))

        def review():
            out = subprocess.run(
                [sys.executable, str(REVIEW_SCRIPT), "--roles", str(roles), "--quota", "live", "--settings",
                 str(self.settings), "--spec", str(spec), "--author-model", "claude-opus-5-6"],
                cwd=repo, capture_output=True, text=True, env=self.env())
            self.assertEqual(out.returncode, 0, out.stderr)
            return out.stdout

        self.t3(t3_row("codex", "codex", window("secondary", 80)))
        self.assertIn("(quota 80%)", review())
        self.t3(t3_row("codex", "codex", window("secondary", 80), checked_at="2026-12-24T09:00:00Z"))
        self.axi(raw_row("codex", status="auth_required"))
        self.assertIn("  Quota unknown:\n    codex (chosen: reviewer): T3's number is 3 hours old; quota-axi: sign-in "
                      f"required. {USAGE_PAGE}\n", review())


def running(pid):
    out = subprocess.run([shutil.which("ps") or "/bin/ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return bool(out.stdout.strip()) and not out.stdout.startswith("Z")


if __name__ == "__main__":
    unittest.main()
