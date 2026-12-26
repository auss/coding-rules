"""Account pools: all logins of one provider, direct or behind CLIProxyAPI (CPA), planned with plan-workers and
review-change as commands."""
import hashlib
import json
import subprocess
import sys
import unittest

from test_launch_worker import SCRIPT as LAUNCH_SCRIPT, install_fake_clis
from test_quota import raw_row
from test_review_change import GIT, SCRIPT as REVIEW_SCRIPT, install_fake_skill
from test_t3_quota import EMAIL, ENVIRONMENT, SIGN_IN, USAGE_PAGE, T3Harness, axi_row, t3_row, window

CPA = "https://cpa.example.com"
KEY = "cliproxy-SECRET-source"
NOW = "2026-12-24T12:00:00.000Z"
OLD = "2026-12-24T09:00:00.000Z"
RESET = "2026-12-24T11:55:00.000Z"
SIGN_IN_ACTION = "Check that account's sign-in in CPA."
SOURCE_ACTION = "Check the CPA source in T3, then plan again."
ONLY_CODEX = ("--exclude-model", "claude-sonnet-5-6", "implementer-hard")
ONLY_CLAUDE = ("--exclude-model", "gpt-6.2-sol", "implementer-hard")


def pool_row(driver, person, *windows, key=KEY, checked_at=NOW, **extra):
    """T3's row for one account in the CPA. Half of the week is left at `checked_at`, so 80% left is a gap of 1.2."""
    return t3_row(driver, f"{key}:SECRET-{person}@example.com:SECRET-workspace", *windows, checked_at=checked_at,
                  **{"sourceLabel": "SECRET-label", "email": f"SECRET-{person}@example.com", **extra})


def codex_row(person, left, **extra):
    return pool_row("codex", person, window("primary", 100, "2026-12-24T14:00:00.000Z", 300), window("secondary", left),
                    **extra)


def claude_row(person, left, *more, **extra):
    return pool_row("claudeAgent", person, window("seven_day", left), *more, **extra)


def direct_row(name, left, driver="codex", limit="secondary", checked_at=NOW, **extra):
    """T3's row for the login of one of its own instances."""
    return t3_row(driver, name, window(limit, left), checked_at=checked_at,
                  **{"email": f"SECRET-{name}@example.com", **extra})


def reason(code, detail=None, **extra):
    return {"source": "T3", "code": code, "detail": detail, **extra}


class PoolHarness(T3Harness):
    # --- Fixtures ---

    def write_t3(self, **changes):
        doc = json.loads(self.settings.read_text())
        self.settings.write_text(json.dumps({**doc, **changes}))

    def instances(self, instances):
        doc = json.loads(self.settings.read_text()) if self.settings.exists() else {}
        self.settings.write_text(json.dumps({**doc, "providerInstances": instances}))

    def sources(self, urls, **changes):
        self.write_t3(usageLimitSources={
            key: {"kind": "cliproxy", "url": url, "managementKey": "SECRET-management-key", "enabled": True, **changes}
            for key, url in urls.items()})

    def config(self, folder, name, text):
        (self.home / folder).mkdir(exist_ok=True)
        (self.home / folder / name).write_text(text)

    def codex_config(self, text, folder=".codex"):
        self.config(folder, "config.toml", text)

    def claude_config(self, doc, folder=".claude"):
        self.config(folder, "settings.json", doc if isinstance(doc, str) else json.dumps(doc))

    def two_codex(self, main=CPA, extra=CPA):
        """The main Codex login and the instance codex_b, each with this base address, or None for a direct login."""
        self.instances({"codex": {"driver": "codex"},
                        "codex_b": {"driver": "codex", "config": {"homePath": "~/.codex-b"}},
                        "claudeAgent": {"driver": "claudeAgent"}})
        for folder, url in ((".codex", main), (".codex-b", extra)):
            self.codex_config(f'openai_base_url = "{url}/v1"\n' if url else "", folder)

    # --- Reading the plan ---

    def only(self, *args, **kwargs):
        """(the one worker, the unknown-quota entry of its provider or None)."""
        plan = self.plan(*args, **kwargs)
        [worker] = plan["workers"]
        provider = {"gpt": "codex", "claude": "claude"}[worker["family"]]
        return worker, next((e for e in plan["unknownQuota"] if e["provider"] == provider), None)

    def codex(self, **kwargs):
        return self.only(*ONLY_CODEX, **kwargs)

    def repo(self):
        install_fake_clis(self.bin)
        install_fake_skill(self.home)
        self.record = self.root / "record"
        self.record.mkdir()
        self.extra_env["FAKE_RECORD"] = str(self.record)
        repo = self.root / "repo"
        subprocess.run([*GIT, "init", "-q", str(repo)], check=True)
        (repo / "app.py").write_text("x = 1\n")
        subprocess.run([*GIT, "-C", str(repo), "commit", "-q", "--allow-empty", "-m", "init"], check=True)
        (self.root / "spec.md").write_text("# Spec\nChange x to 2.\n")
        (self.root / "roles.json").write_text(json.dumps(self.base_table()))
        return repo

    def review(self, repo, *args):
        return subprocess.run(
            [sys.executable, str(REVIEW_SCRIPT), "--roles", str(self.root / "roles.json"), "--settings",
             str(self.settings), "--spec", str(self.root / "spec.md"), "--author-model", "claude-opus-5-6", *args],
            cwd=repo, capture_output=True, text=True, env=self.env())


class AccountPoolTests(PoolHarness):
    def setUp(self):
        super().setUp()
        self.sources({KEY: CPA})
        self.codex_config(f'openai_base_url = "{CPA}/v1"\n')
        self.claude_config({"env": {"ANTHROPIC_BASE_URL": CPA}})

    def assert_unknown(self, reasons, action, **counts):
        worker, entry = self.codex()
        self.assertEqual((worker["quotaRemaining"], worker["spendPriority"], worker["capacityCheck"]),
                         (None, None, None))
        self.assertEqual((entry["reasons"], entry["action"]), (reasons, action))
        self.assertEqual({key: entry[key] for key in counts}, counts)
        self.assertEqual(entry["pool"], "codex-pool")
        text = self.plan(*ONLY_CODEX, fmt="text")
        for command in ("codex login", "claude auth login", "install"):
            self.assertNotIn(command, text)
        return text

    # --- Numbers ---

    def test_pool_is_one_candidate_with_the_mean_of_the_known_values(self):
        self.t3(codex_row("a", 80.5), codex_row("b", 60.5), codex_row("c", 40.5))
        plan = self.plan(*ONLY_CODEX)
        [worker] = plan["workers"]
        self.assertEqual((worker["spendPriority"], worker["quotaRemaining"], worker["pool"]),
                         (0.42, 80.5, "codex-pool"))
        self.assertEqual((worker["capacityCheck"]["passed"], plan["unknownQuota"]), (True, []))
        self.assertNotIn("account", worker)
        self.assertNotIn("t3Instance", worker)
        self.assertIn("via codex, codex-pool  (quota 80.5%, spend priority 0.42)", self.plan(*ONLY_CODEX, fmt="text"))

    def test_quota_axi_is_not_started_for_a_login_behind_a_cpa(self):
        self.t3(codex_row("a", 80), claude_row("a", 70))
        plan = self.plan("implementer-hard", "scout", "--exclude-model", "gemini-3.8-flash")
        self.assertEqual(plan["workers"][0]["quotaRemaining"], 80)
        for call in self.calls():
            self.assertEqual(call["argv"][:2], ["--provider", "agy,zai"])
        (self.qdir / "calls.jsonl").unlink(missing_ok=True)
        self.plan("implementer-hard", override={"families": ["gpt", "claude"]})
        self.assertEqual(self.calls(), [])

    def test_a_new_account_counts_and_a_spent_one_leaves_the_mean(self):
        self.t3(codex_row("a", 80), codex_row("b", 60))
        self.assertEqual(self.codex()[0]["spendPriority"], 0.8)
        self.t3(codex_row("a", 80), codex_row("b", 60), codex_row("c", 0))
        worker, entry = self.codex()
        self.assertEqual((worker["spendPriority"], worker["quotaRemaining"], entry), (0.8, 80, None))

    def test_spent_pool_is_left_out(self):
        self.t3(codex_row("a", 0), codex_row("b", 0), claude_row("a", 20))
        plan = self.plan("implementer-hard")
        self.assertEqual((plan["workers"][0]["model"], plan["workers"][0]["pool"]),
                         ("claude-sonnet-5-6", "claude-pool"))
        self.assertEqual(plan["unknownQuota"], [])
        self.assertIn("implementer-hard: gpt-6.2-sol on codex-pool is left out: a limit of every account is at 0%",
                      plan["notes"])

    def test_capacity_check_passes_when_one_account_passes(self):
        self.t3(codex_row("a", 5), codex_row("b", 60))
        worker, _ = self.codex()
        self.assertEqual((worker["capacityCheck"], worker["quotaRemaining"]), ({"passed": True, "failed": []}, 60))
        self.t3(codex_row("a", 5), codex_row("b", 7), codex_row("c", 0))
        worker, _ = self.codex()
        self.assertEqual(worker["capacityCheck"], {"passed": False, "failed": [
            {"limit": "secondary", "left": 7, "reason": "below_quota_floor"}]})

    def test_account_without_a_spend_priority_stays_out_of_the_mean(self):
        no_reset = pool_row("codex", "b", window("secondary", 90, resets_at=None))
        self.t3(codex_row("a", 80), no_reset)
        worker, _ = self.codex()
        self.assertEqual((worker["spendPriority"], worker["quotaRemaining"]), (1.2, 90))
        self.t3(no_reset)
        worker, _ = self.codex()
        self.assertEqual((worker["spendPriority"], worker["quotaRemaining"]), (None, 90))

    def test_fables_own_limit_counts_only_for_fable(self):
        table = self.base_table()
        table["roles"]["scout"] = [{"model": "claude-fable-6", "family": "claude", "quota": "claude"}]
        self.t3(claude_row("a", 80, window("seven_day_fable", 0)), claude_row("b", 60, window("seven_day_fable", 30)))
        workers = {w["role"]: w for w in self.plan("--exclude-model", "gpt-6.2-sol", "implementer-hard", "scout",
                                                    roles=table)["workers"]}
        self.assertEqual((workers["implementer-hard"]["quotaRemaining"], workers["scout"]["quotaRemaining"]), (80, 30))

    # --- Accounts that cannot be read ---

    def test_partly_readable_pool_keeps_its_number_and_is_explained(self):
        for label, bad in (("old", codex_row("b", 5, checked_at=OLD)),
                           ("malformed", codex_row("b", 5, limits="SECRET")),
                           ("failed", codex_row("b", 5, limits={"checkedAt": NOW, "windows": []}))):
            with self.subTest(case=label):
                self.t3(codex_row("a", 80), bad, codex_row("c", 60))
                worker, entry = self.codex()
                self.assertEqual((worker["quotaRemaining"], worker["spendPriority"]), (80, 0.8))
                self.assertEqual(entry, {
                    "provider": "codex", "pool": "codex-pool", "accounts": 3, "accountsRead": 2,
                    "candidateFor": ["implementer-hard"], "chosenFor": ["implementer-hard"],
                    "reasons": [reason("account_not_readable", "1 of 3 accounts")], "action": SIGN_IN_ACTION})
                self.assertIn("    codex-pool (chosen: implementer-hard): 1 of 3 accounts could not be read. "
                              f"{SIGN_IN_ACTION}\n", self.plan(*ONLY_CODEX, fmt="text"))
        self.t3(codex_row("a", 80), codex_row("b", 5, checked_at=OLD), codex_row("c", 5, checked_at=OLD))
        self.assertEqual(self.codex()[1]["action"], "Check those accounts' sign-ins in CPA.")

    def test_reset_on_one_account_leaves_only_that_one_out(self):
        # The account answered minutes ago, so its sign-in works: T3 only has to read it again.
        self.t3(codex_row("a", 80), pool_row("codex", "b", window("primary", 3, RESET, 300), window("secondary", 60)))
        worker, entry = self.codex()
        self.assertEqual((worker["quotaRemaining"], worker["spendPriority"]), (80, 1.2))
        self.assertEqual((entry["reasons"], entry["action"], entry["accountsRead"]),
                         ([reason("account_not_readable", "1 of 2 accounts")], USAGE_PAGE, 1))

    def test_no_readable_account_is_unknown(self):
        self.t3(codex_row("a", 80, checked_at=OLD), codex_row("b", 80, checked_at="2026-12-24T11:00:00.000Z"))
        text = self.assert_unknown([reason("old_number", "60 minutes old")], USAGE_PAGE, accounts=2, accountsRead=0)
        self.assertIn("    codex-pool (chosen: implementer-hard): T3's number is 60 minutes old. "
                      "Open T3's Usage page, then plan again.", text)
        self.t3(codex_row("a", 80, limits=None), codex_row("b", 80, limits={"checkedAt": NOW, "windows": []}))
        self.assert_unknown([reason("account_not_readable", "2 of 2 accounts")],
                            "Check those accounts' sign-ins in CPA.", accounts=2, accountsRead=0)
        self.t3(codex_row("a", 80, checked_at=OLD), codex_row("b", 80, limits=None))
        self.assert_unknown([reason("account_not_readable", "2 of 2 accounts")],
                            "Check those accounts' sign-ins in CPA.", accounts=2, accountsRead=0)

    def test_spent_accounts_beside_an_unreadable_one_are_unknown(self):
        self.t3(codex_row("a", 0), codex_row("b", 80, checked_at=OLD), codex_row("c", 0))
        self.assert_unknown([reason("account_not_readable", "1 of 3 accounts")], SIGN_IN_ACTION, accounts=3,
                            accountsRead=2)

    def test_untrusted_rows_never_crash_a_plan(self):
        good = codex_row("a", 80)
        for bad in ("SECRET", None, 5, {"id": 5, "driver": "codex"}, {"id": f"{ENVIRONMENT}:{KEY}", "driver": "codex"},
                    {"id": f"{ENVIRONMENT}:{KEY}:", "driver": "codex"}, {**good, "driver": ["codex"]}):
            with self.subTest(row=str(bad)[:40]):
                self.t3(good, bad)
                self.assertEqual(self.codex()[0]["quotaRemaining"], 80)

    # --- Matching T3's rows to the CPA ---

    def test_label_does_not_matter_and_only_this_cpas_rows_count(self):
        other = "cliproxy-SECRET-other"
        self.sources({KEY: f"{CPA}/management.html", other: "https://other.example.com"})
        for label in (None, "renamed", "other.example.com", 5):
            with self.subTest(label=label):
                self.t3(codex_row("a", 80, sourceLabel=label),
                        codex_row("b", 20, key=other, sourceLabel="cpa.example.com"),
                        t3_row("codex", "codex", window("secondary", 30)))
                worker, entry = self.codex()
                self.assertEqual((worker["quotaRemaining"], worker["spendPriority"], entry), (80, 1.2, None))

    def test_host_port_and_case_decide_which_source_it_is(self):
        self.t3(codex_row("a", 80))
        for base, url, same in (
                ("https://CPA.Example.com/v1", "https://cpa.example.com:443/some/path", True),
                ("http://cpa.example.com:80/v1", "http://cpa.example.com", True),
                ("http://localhost:8317/v1", "http://LOCALHOST:8317/management.html", True),
                ("https://SECRET-user:SECRET-key@cpa.example.com/v1?SECRET", CPA, True),
                ("http://localhost:8317/v1", "http://localhost:8318", False),
                ("https://cpa.example.com/v1", "https://cpa.example.com.evil.example", False),
                ("https://cpa.example.com:8443/v1", CPA, False)):
            with self.subTest(base=base, url=url):
                self.codex_config(f'openai_base_url = "{base}"\n')
                self.sources({KEY: url})
                worker, entry = self.codex()
                self.assertEqual(worker["quotaRemaining"], 80 if same else None)
                if not same:
                    self.assertEqual(entry["reasons"], [reason("cpa_not_a_source")])

    def test_source_key_that_starts_like_another(self):
        self.sources({"cpa": CPA, "cpa:two": "https://other.example.com", "cp": "https://third.example.com"})
        self.t3(codex_row("a", 80, key="cpa"), codex_row("b", 20, key="cpa:two"), codex_row("c", 10, key="cp"),
                codex_row("d", 10, key="cpa-3"))
        worker, entry = self.codex()
        self.assertEqual((worker["quotaRemaining"], worker["spendPriority"], entry), (80, 1.2, None))

    def test_one_account_shown_by_two_sources_counts_once(self):
        self.sources({KEY: CPA, "again": f"{CPA}/"})
        self.t3(codex_row("a", 80), codex_row("b", 60), codex_row("a", 80, key="again", checked_at=OLD))
        worker, entry = self.codex()
        self.assertEqual((worker["spendPriority"], entry), (0.8, None))

    # --- The CPA as a whole cannot be read ---

    def test_cpa_that_is_not_a_source_in_t3(self):
        self.t3(codex_row("a", 80))
        action = "Add it as a source in T3, then plan again."
        for label, change in (("none", lambda: self.sources({})),
                              ("missing", lambda: self.write_t3(usageLimitSources=None)),
                              ("disabled", lambda: self.sources({KEY: CPA}, enabled=False)),
                              ("another_kind", lambda: self.sources({KEY: CPA}, kind="http")),
                              ("odd_kind", lambda: self.sources({KEY: CPA}, kind=["cliproxy"])),
                              ("odd_url", lambda: self.sources({KEY: 5})),
                              ("broken_url", lambda: self.sources({KEY: "https://[SECRET"})),
                              ("bad_port", lambda: self.sources({KEY: f"{CPA}:99999"})),
                              ("odd_source", lambda: self.write_t3(usageLimitSources={KEY: "SECRET"})),
                              ("odd_sources", lambda: self.write_t3(usageLimitSources=["SECRET"]))):
            with self.subTest(case=label):
                change()
                text = self.assert_unknown([reason("cpa_not_a_source")], action, accounts=0, accountsRead=0)
        self.assertIn("    codex-pool (chosen: implementer-hard): this CPA is not an enabled source in T3. "
                      "Add it as a source in T3, then plan again.", text)

    def test_t3_not_running(self):
        text = self.assert_unknown([reason("t3_not_running", "exit code 1")], "Start T3, then plan again.")
        self.assertIn("    codex-pool (chosen: implementer-hard): T3 is not running (exit code 1). "
                      "Start T3, then plan again.", text)

    def test_t3_hanging_or_printing_something_else(self):
        self.t3_prints("<html>SECRET</html>")
        self.assert_unknown([reason("source_failed", "unexpected output")], "Plan again later.")
        (self.qdir / "t3.hang").touch()
        self.extra_env["FAKE_T3_WAIT"] = "0.2"
        self.assert_unknown([reason("source_failed", "timed out")], "Plan again later.")

    def test_without_t3_the_pool_is_unknown_and_nobody_is_told_to_install_it(self):
        (self.bin / "t3").unlink()
        text = self.assert_unknown([{"source": None, "code": "no_source", "detail": None}], None)
        self.assertIn("    codex-pool (chosen: implementer-hard): neither T3 nor quota-axi can read this pool.\n", text)

    def test_cpa_that_t3_cannot_read_quotes_only_the_http_status(self):
        hub = f"SECRET-label for {EMAIL}: The hub answered with HTTP "
        release = "Check the CPA source in T3, and whether CPA was updated to a release without `v0`. Then plan again."
        for notices, detail, action in (
                ([f"{hub}404."], "HTTP 404", release),
                ([f"{hub}401."], "HTTP 401", SOURCE_ACTION),
                ([f"{hub}502.", f"{hub}404. SECRET", f"{hub}404."], "HTTP 404, HTTP 502", release),
                (["SECRET-label: The hub did not answer.", {"SECRET": "HTTP 404"}, 404, "HTTP 4040", "xHTTP 404"],
                 "no codex account from it", SOURCE_ACTION),
                ("HTTP 404", "no codex account from it", SOURCE_ACTION),
                ([], "no codex account from it", SOURCE_ACTION)):
            with self.subTest(detail=detail, notices=len(notices)):
                self.t3(t3_row("codex", "codex", window("secondary", 90)), notices=notices)
                text = self.assert_unknown([reason("cpa_not_readable", detail)], action, accounts=0, accountsRead=0)
                self.assertIn(f"T3 cannot read this CPA ({detail}). {action}", text)
                self.assertNotIn("SECRET", text)
                self.assertNotIn(EMAIL, text)

    # --- Which logins are behind the CPA ---

    def test_two_instances_on_one_cpa_are_one_candidate_on_the_main_login(self):
        self.two_codex()
        self.t3(codex_row("a", 80), codex_row("b", 60))
        worker, _ = self.codex()
        self.assertEqual((worker["pool"], worker["spendPriority"], "account" in worker), ("codex-pool", 0.8, False))
        self.t3(codex_row("a", 80, checked_at=OLD))
        self.assertEqual(len([e for e in self.plan(*ONLY_CODEX)["unknownQuota"] if e["provider"] == "codex"]), 1)

    def test_only_an_extra_instance_is_behind_the_cpa(self):
        self.two_codex(main=None)
        self.axi(axi_row("codex", 20))
        self.t3(codex_row("a", 80))
        worker, _ = self.codex()
        self.assertEqual((worker["pool"], worker["account"], worker["t3Instance"], worker["quotaRemaining"]),
                         ("codex-pool", "codex_b", "codex_b", 80))
        self.assertIn("via codex, codex-pool, account codex_b  (quota 80%", self.plan(*ONLY_CODEX, fmt="text"))
        self.assertFalse([call for call in self.calls() if "--profile-only" in call["argv"]])
        worker, _ = self.only("--exclude-account", "codex_b", *ONLY_CODEX)
        self.assertNotIn("pool", worker)
        self.assertEqual(worker["quotaRemaining"], 20)
        self.assertEqual(self.plan("--exclude-account", "codex-pool", *ONLY_CODEX)["workers"], [])
        # T3's row of the direct main login counts for that login.
        self.t3(codex_row("a", 40), t3_row("codex", "codex", window("secondary", 90)))
        worker, _ = self.codex()
        self.assertEqual((worker["quotaRemaining"], worker["pool"], "account" in worker), (90, "codex-pool", False))

    def test_only_the_main_login_is_behind_the_cpa(self):
        self.two_codex(extra=None)
        self.t3(codex_row("a", 40), t3_row("codex", "codex_b", window("secondary", 90)))
        worker, _ = self.codex()
        self.assertEqual((worker["account"], worker["quotaRemaining"], worker["pool"]), ("codex_b", 90, "codex-pool"))
        worker, _ = self.only("--exclude-account", "codex_b", *ONLY_CODEX)
        self.assertEqual((worker["pool"], worker["quotaRemaining"], "account" in worker), ("codex-pool", 40, False))
        # The direct account that T3 does not cover is still read with quota-axi.
        self.t3(codex_row("a", 40))
        self.axi_profile(".codex-b", axi_row("codex", 70))
        self.assertEqual(self.codex()[0]["quotaRemaining"], 70)

    def test_main_login_without_a_t3_instance_or_t3_settings(self):
        self.instances({})
        self.t3(codex_row("a", 80))
        worker, _ = self.codex()
        self.assertEqual((worker["pool"], worker["quotaRemaining"]), ("codex-pool", 80))
        self.settings.unlink()
        self.assertEqual(self.codex()[1]["reasons"], [reason("cpa_not_a_source")])

    def test_two_cpas_of_one_provider_are_one_pool(self):
        self.two_codex(extra="https://two.example.com")
        self.sources({KEY: CPA, "two": "https://two.example.com"})
        self.t3(codex_row("a", 40), codex_row("b", 80, key="two"), claude_row("a", 10))
        worker, _ = self.codex()
        self.assertEqual((worker["pool"], worker["account"], worker["spendPriority"]), ("codex-pool", "codex_b", 0.4))
        worker, _ = self.only("--exclude-account", "codex_b", *ONLY_CODEX)
        self.assertEqual((worker["pool"], worker["quotaRemaining"], "account" in worker), ("codex-pool", 40, False))
        self.assertEqual(self.only(*ONLY_CLAUDE)[0]["pool"], "claude-pool")
        # On one host, the port tells them apart.
        self.two_codex(main="http://localhost:8317", extra="http://localhost:8318")
        self.assertEqual(self.codex()[1]["reasons"], [reason("cpa_not_a_source", login="codex"),
                                                      reason("cpa_not_a_source", login="codex_b")])

    # --- Excluding ---

    def test_pool_is_excluded_by_its_name_and_a_login_by_its_instance(self):
        self.two_codex()
        self.t3(codex_row("a", 80), claude_row("a", 20))
        plan = self.plan("--exclude-account", "codex-pool", "implementer-hard")
        self.assertEqual((plan["workers"][0]["pool"], plan["unknownQuota"]), ("claude-pool", []))
        worker, _ = self.only("--exclude-account", "codex", *ONLY_CODEX)
        self.assertEqual((worker["pool"], worker["account"]), ("codex-pool", "codex_b"))
        for name in (["codex", "codex_b"], ["codex-pool"]):
            args = [arg for one in name for arg in ("--exclude-account", one)]
            self.assertEqual(self.plan(*args, *ONLY_CODEX)["workers"], [])

    # --- The CLIs' settings ---

    def test_claude_settings_win_over_the_shell_which_counts_without_them(self):
        self.t3(claude_row("a", 80))
        self.axi(axi_row("claude", 30))
        cases = [({"env": {"ANTHROPIC_BASE_URL": CPA}}, "https://other.example.com", 80),
                 ({"env": {"ANTHROPIC_BASE_URL": "https://api.anthropic.com"}}, CPA, 30),
                 ({"env": {}}, CPA, 80), (None, CPA, 80), (None, None, 30), (None, "https://api.anthropic.com/", 30)]
        for doc, shell, left in cases:
            with self.subTest(settings=doc, shell=shell):
                (self.home / ".claude/settings.json").unlink(missing_ok=True)
                if doc is not None:
                    self.claude_config(doc)
                self.extra_env = {"ANTHROPIC_BASE_URL": shell} if shell else {}
                self.assertEqual(self.only(*ONLY_CLAUDE)[0]["quotaRemaining"], left)

    def test_the_shell_does_not_count_for_codex(self):
        self.codex_config("")
        self.extra_env = {"ANTHROPIC_BASE_URL": CPA, "OPENAI_BASE_URL": CPA}
        self.assertEqual(self.codex()[0]["quotaRemaining"], 40)

    def test_official_addresses_are_direct_logins(self):
        self.t3(codex_row("a", 80))
        for url in ("https://api.openai.com/v1", "https://ChatGPT.com/backend-api/codex",
                    "https://api.openai.com:443/v1"):
            with self.subTest(url=url):
                self.codex_config(f'openai_base_url = "{url}"\n')
                worker, _ = self.codex()
                self.assertEqual((worker["quotaRemaining"], "pool" in worker), (40, False))
        self.axi(raw_row("codex", status="auth_required"))
        _, entry = self.codex()
        self.assertEqual(entry["reasons"][1], SIGN_IN)

    def test_ways_to_write_the_codex_address(self):
        self.t3(codex_row("a", 80))
        line = f'openai_base_url = "{CPA}/v1"'
        quotes = '"' * 3
        behind = {
            "comment_after": f"{line} # comment\n",
            "single_quotes": f"openai_base_url='{CPA}/v1'",
            "three_quotes": f"openai_base_url = {quotes}{CPA}/v1{quotes}",
            "quoted_key": f'"openai_base_url" = "{CPA}/v1"',
            "windows_lines": f'model = "x"\r\n{line}\r\n',
            "after_an_array": f'notify = [\n  "a", # ]\n  ["b"],\n]\n{line}\n',
            "after_a_text": f'text = {quotes}\n[table]\n"quoted" \\{quotes}\n{quotes}\n{line}\n',
            "before_a_table": f'{line}\n[table]\nopenai_base_url = "https://other.example.com"\n',
            "broken_elsewhere": f'= = "\n{line}\nmodel = [',
        }
        direct = {
            "commented_out": f"# {line}\n",
            "in_a_table": f"[profiles.x]\n{line}\n",
            "in_an_array_of_tables": f"model = 'x'\n[[things]]\n{line}\n",
            "in_a_text": f"text = {quotes}\n{line}\n{quotes}\n",
            "in_a_literal_text": f"text = '''\n{line}\n'''\n",
            "in_an_inline_table": f'x = {{ openai_base_url = "{CPA}" }}\n',
            "in_a_dotted_key": f"other.{line}\n",
            "another_key": f"my_{line}\n",
            "number": "openai_base_url = 5\n",
            "list": f'openai_base_url = ["{CPA}"]\n',
            "no_value": "openai_base_url =\n",
            "unclosed": f'openai_base_url = "{CPA}\n',
            "not_an_address": 'openai_base_url = "SECRET"\n',
            "another_scheme": 'openai_base_url = "ftp://cpa.example.com"\n',
            "bad_address": 'openai_base_url = "https://[SECRET"\n',
            "empty": "",
        }
        for left, cases in ((80, behind), (40, direct)):
            for label, text in cases.items():
                with self.subTest(case=label):
                    self.config(".codex", "config.toml", "")
                    (self.home / ".codex/config.toml").write_bytes(text.encode())
                    self.assertEqual(self.codex()[0]["quotaRemaining"], left)

    def test_unusable_cli_settings_never_crash_a_plan(self):
        self.t3(claude_row("a", 80))
        path = self.home / ".claude/settings.json"
        for content in (b"", b"{", b"[]", b"5", b"\xff\xfe\x00", b"[" * 200000, b'{"env": 5}', b'{"env": ["SECRET"]}',
                        b'{"env": {"ANTHROPIC_BASE_URL": 5}}', b'{"env": {"ANTHROPIC_BASE_URL": null}}',
                        b'{"env": {"ANTHROPIC_BASE_URL": ""}}', b'{"x": ' + b"9" * 5000 + b"}",
                        b'{"env": {"ANTHROPIC_BASE_URL": "https://' + b"a" * 2000000 + b'"}}'):
            with self.subTest(content=content[:45]):
                path.write_bytes(content)
                self.assertEqual(self.only(*ONLY_CLAUDE)[0]["quotaRemaining"], 30)
        path.unlink()
        path.mkdir()
        self.assertEqual(self.only(*ONLY_CLAUDE)[0]["quotaRemaining"], 30)
        for content in (b"\xff\xfe\x00", b'"' * 200001, b"[" * 200000, b"x = [" * 50000):
            with self.subTest(toml=content[:10]):
                (self.home / ".codex/config.toml").write_bytes(content)
                self.assertEqual(self.codex()[0]["quotaRemaining"], 40)

    def test_unusable_t3_settings_never_crash_a_plan(self):
        self.t3(codex_row("a", 80))
        odd = {"list_driver": {"driver": ["codex"]}, "odd_environment": {"driver": "codex", "environment": 5},
               "odd_home": {"driver": "codex", "config": {"homePath": "/\0SECRET"}}, "text": "SECRET"}
        self.instances({"codex": {"driver": "codex"}, **odd})
        self.assertEqual(self.codex()[0]["quotaRemaining"], 80)
        for text in ("[" * 200000, "[]", "5", '{"providerInstances": 5, "usageLimitSources": 5}'):
            with self.subTest(text=text[:10]):
                self.settings.write_text(text)
                self.assertEqual(self.codex()[1]["reasons"], [reason("cpa_not_a_source")])

    # --- review-change, launch-worker and secrets ---

    def test_review_change_names_excludes_and_explains_the_pool(self):
        repo = self.repo()
        self.t3(codex_row("a", 80), codex_row("b", 80, checked_at=OLD))
        out = self.review(repo)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("via codex, codex-pool (quota 80%)", out.stdout)
        self.assertIn(f"    codex-pool (chosen: reviewer): 1 of 2 accounts could not be read. {SIGN_IN_ACTION}\n",
                      out.stdout)
        planned = json.loads(self.review(repo, "--plan-only").stdout)
        self.assertEqual((planned["reviewer"]["pool"], planned["unknownQuota"][0]["accountsRead"]), ("codex-pool", 1))
        # The author is a Claude model, so without the pool no reviewer of another family is left.
        out = self.review(repo, "--exclude-account", "codex-pool")
        self.assertEqual(out.returncode, 3, out.stderr)
        self.assertIn("no reviewer started", out.stdout)
        self.assertNotIn("codex-pool", out.stdout)
        self.t3(codex_row("a", 5), codex_row("b", 4))
        self.assertEqual(self.review(repo).returncode, 3)

    def test_workers_start_on_the_login_the_plan_names_for_the_pool(self):
        repo = self.repo()
        self.two_codex(main=None)
        self.axi(axi_row("codex", 20))
        (self.home / ".codex-b/signed-in").touch()
        self.t3(codex_row("a", 80))
        out = self.review(repo)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("via codex, codex-pool, account codex_b (quota 80%)", out.stdout)
        started = json.loads((self.record / "codex.json").read_text())
        self.assertEqual(started["CODEX_HOME"], str(self.home / ".codex-b"))

        self.two_codex()
        for args, folder in (((), None), (("--exclude-account", "codex"), ".codex-b")):
            worker, _ = self.only(*args, *ONLY_CODEX)
            account = ["--account", worker["account"]] if "account" in worker else []
            out = subprocess.run(
                [sys.executable, str(LAUNCH_SCRIPT), "--route", worker["route"], "--model", worker["model"], "--role",
                 worker["role"], "--brief", str(self.root / "spec.md"), "--cwd", str(repo), "--out",
                 str(self.root / "out"), "--settings", str(self.settings), *account],
                capture_output=True, text=True, env=self.env())
            self.assertEqual(out.returncode, 0, out.stderr)
            started = json.loads((self.record / "codex.json").read_text())
            self.assertEqual(started["CODEX_HOME"], folder and str(self.home / folder))

    def test_no_secret_reaches_output_arguments_or_logs(self):
        repo = self.repo()
        self.two_codex()
        secret_url = "https://SECRET-user:SECRET-pass@cpa.example.com/SECRET-path?key=SECRET"
        toml = f'api_key = "SECRET-openai-key"\nopenai_base_url = "{secret_url}"\n[x]\ntoken = "SECRET-token"\n'
        for folder in (".codex", ".codex-b"):
            self.codex_config(toml, folder)
        self.claude_config({"env": {"ANTHROPIC_BASE_URL": secret_url, "ANTHROPIC_API_KEY": "SECRET-anthropic-key"},
                            "apiKeyHelper": "echo SECRET-helper"})
        self.extra_env["TYPESAFE_API_KEY"] = "SECRET-jev-key"
        (self.qdir / "t3.stderr").write_text(f"SECRET-stderr {EMAIL}\n")
        usage = {"notices": [f"SECRET-notice {EMAIL}: HTTP 404", {"SECRET": EMAIL}],
                 "quotaSources": [{"id": KEY, "label": "SECRET"}]}
        old = {"checked_at": OLD}
        cases = {
            "valid": [codex_row("a", 80), claude_row("a", 70)],
            "partly": [codex_row("a", 80), codex_row("b", 60, **old), claude_row("a", 70),
                       claude_row("b", 70, limits=EMAIL)],
            "old": [codex_row("a", 80, **old), claude_row("a", 70, **old)],
            "spent": [codex_row("a", 0), claude_row("a", 0)],
            "failing": [codex_row("a", 5), claude_row("a", 5)],
            "odd_limit": [pool_row("codex", "a", window(f"SECRET {EMAIL}", 5))],
            "no_rows": [],
            "not_a_source": [codex_row("a", 80)],
            "not_running": None,
        }
        for label, rows in cases.items():
            self.sources({} if label == "not_a_source" else {KEY: secret_url})
            (self.qdir / "t3.json").unlink(missing_ok=True)
            if rows is not None:
                self.t3(*rows, **usage)
            outputs = [self.run_plan("implementer-hard", "reviewer", fmt=fmt) for fmt in ("json", "text")]
            outputs += [self.review(repo, *args) for args in (["--plan-only"], [])]
            for out in outputs:
                self.assertIn(out.returncode, (0, 3), (label, out.stderr))
                self.assertNotIn("Traceback", out.stderr)
            texts = [out.stdout + out.stderr for out in outputs]
            texts += [json.dumps(call["argv"]) for call in self.calls() + self.t3_calls()]
            texts += [path.read_text() for path in self.record.iterdir()]
            texts += [path.read_text() for path in (repo / ".git/multi-llm").rglob("*") if path.is_file()]
            for text in texts:
                for marker in ("SECRET", "@", "cpa.example.com"):
                    self.assertNotIn(marker, text, label)


class ProviderPoolTests(PoolHarness):
    """Several logins of one provider, all of them direct unless a test says otherwise."""

    NAMES = ("codex", "codex_b", "codex_c")

    def setUp(self):
        super().setUp()
        self.logins(*self.NAMES)

    def logins(self, *names, driver="codex"):
        """T3 instances of one driver; the first one is the main login."""
        main, *extra = names
        self.instances({main: {"driver": driver}, **{
            name: {"driver": driver, "config": {"homePath": f"~/.{name}"}} for name in extra}})
        for name in extra:
            (self.home / f".{name}").mkdir(exist_ok=True)

    def scouts_table(self):
        """Every role that these tests use can only be done by a Codex model."""
        table = self.base_table()
        for role, model in (("implementer-hard", "gpt-6.2-sol"), ("scout", "gpt-6-luna")):
            table["roles"][role] = [{"model": model, "effort": "low", "family": "gpt", "quota": "codex"}]
        return table

    def starts(self, *args):
        """The login that each of three Codex workers starts on, None for the main one."""
        plan = self.plan(*args, "implementer-hard", "scout", "scout", roles=self.scouts_table())
        return [worker.get("account") for worker in plan["workers"]]

    # --- One candidate ---

    def test_all_logins_of_a_provider_are_one_candidate(self):
        models = {"codex": ONLY_CODEX, "claude": ONLY_CLAUDE,
                  "agy": ("--exclude-model", "glm-5.3-flash", "scout")}
        for provider, driver, limit in (("codex", "codex", "secondary"), ("claude", "claudeAgent", "seven_day"),
                                        ("agy", "antigravity", "gemini-weekly")):
            with self.subTest(provider=provider):
                names = [f"{provider}_{n}" for n in range(4)]
                self.logins(*names, driver=driver)
                for name in names if provider == "agy" else ():
                    folder = self.settings.parent / "providers/antigravity" / hashlib.sha256(
                        name.encode()).hexdigest() / "antigravity-acp"
                    folder.mkdir(parents=True)
                    (folder / "antigravity-oauth-token").write_text(f"SECRET-{name}")
                self.t3(*(direct_row(name, left, driver, limit) for name, left in zip(names, (60, 80, 0, 40))))
                plan = self.plan(*models[provider])
                [worker] = plan["workers"]
                # The mean of 0.4, 1.2 and -0.4: the spent login is left out.
                self.assertEqual((worker["pool"], worker["spendPriority"], worker["quotaRemaining"]),
                                 (f"{provider}-pool", 0.4, 80))
                self.assertEqual((worker["account"], worker["t3Instance"]), (names[1],) * 2)
                self.assertEqual(plan["unknownQuota"], [])
                self.assertNotIn("left out", json.dumps(plan["notes"]))
                self.assertIn(f"{provider}-pool, account {names[1]}  (quota 80%, spend priority 0.4)",
                              self.plan(*models[provider], fmt="text"))

    def test_spent_or_failing_login_never_pushes_the_pool_out(self):
        self.logins("codex", "codex_b")
        for left in (0, 5):
            with self.subTest(left=left):
                self.t3(direct_row("codex", left), direct_row("codex_b", 60))
                plan = self.plan(*ONLY_CODEX)
                [worker] = plan["workers"]
                self.assertEqual((worker["pool"], worker["account"], worker["quotaRemaining"]),
                                 ("codex-pool", "codex_b", 60))
                self.assertEqual((worker["capacityCheck"], plan["notes"]), ({"passed": True, "failed": []}, []))

    def test_pool_with_only_spent_logins_is_left_out_with_one_note(self):
        self.t3(*(direct_row(name, 0) for name in self.NAMES))
        plan = self.plan("implementer-hard")
        self.assertEqual(plan["workers"][0]["model"], "claude-sonnet-5-6")
        self.assertEqual([note for note in plan["notes"] if "gpt-6.2-sol" in note], [
            "implementer-hard: gpt-6.2-sol on codex-pool is left out: a limit of every account is at 0%"])

    def test_single_direct_login_has_no_pool(self):
        self.logins("codex")
        self.t3(direct_row("codex", 80))
        worker, _ = self.codex()
        self.assertEqual(worker["quotaRemaining"], 80)
        for key in ("pool", "account"):
            self.assertNotIn(key, worker)

    def test_start_login_is_chosen_for_each_model(self):
        # codex is spent for Luna only, and codex_b for Sol only.
        table = self.scouts_table()
        table["providers"]["codex"] = {"limits": [{"names": ["sol"], "models": ["sol"]},
                                                  {"names": ["luna"], "models": ["luna"]}]}
        self.logins("codex", "codex_b")
        self.t3(t3_row("codex", "codex", window("sol", 80), window("luna", 0), checked_at=NOW, email="SECRET-1"),
                t3_row("codex", "codex_b", window("sol", 0), window("luna", 60), checked_at=NOW, email="SECRET-2"))
        plan = self.plan("implementer-hard", "scout", roles=table)
        self.assertEqual([(w.get("pool"), w.get("account"), w["quotaRemaining"]) for w in plan["workers"]],
                         [("codex-pool", None, 80), ("codex-pool", "codex_b", 60)])

    # --- Logins that cannot be read ---

    def test_unreadable_login_is_counted_and_keeps_its_action(self):
        self.t3(direct_row("codex", 80), direct_row("codex_b", 60), direct_row("codex_c", 5, checked_at=OLD))
        self.axi_profile(".codex_c", raw_row("codex", status="auth_required"))
        worker, entry = self.codex()
        self.assertEqual((worker["quotaRemaining"], worker["spendPriority"]), (80, 0.8))
        self.assertEqual(entry, {
            "provider": "codex", "pool": "codex-pool", "accounts": 3, "accountsRead": 2,
            "candidateFor": ["implementer-hard"], "chosenFor": ["implementer-hard"],
            "reasons": [reason("old_number", "3 hours old", login="codex_c"), {**SIGN_IN, "login": "codex_c"}],
            "action": USAGE_PAGE})
        self.assertIn("    codex-pool (chosen: implementer-hard): 1 of 3 accounts could not be read; codex_c: T3's "
                      f"number is 3 hours old; quota-axi: sign-in required. {USAGE_PAGE}\n",
                      self.plan(*ONLY_CODEX, fmt="text"))

    def test_every_unreadable_login_gets_its_action(self):
        (self.bin / "t3").unlink()
        self.axi(axi_row("codex", 80))
        for name in self.NAMES[1:]:
            self.axi_profile(f".{name}", raw_row("codex", status="auth_required"))
        entry = self.codex()[1]
        self.assertEqual((entry["accounts"], entry["accountsRead"]), (3, 1))
        self.assertEqual(entry["action"], " ".join(
            f"Run `CODEX_HOME={self.home / f'.{name}'} codex login`, then plan again." for name in self.NAMES[1:]))

    def test_spent_logins_beside_an_unreadable_one_start_on_that_one(self):
        self.t3(direct_row("codex", 0), direct_row("codex_b", 0))
        self.axi_profile(".codex_c", raw_row("codex", status="rate_limited"))
        worker, entry = self.codex()
        self.assertEqual((worker["quotaRemaining"], worker["account"], entry["accountsRead"]), (None, "codex_c", 2))

    # --- Spreading ---

    def test_workers_are_spread_over_the_logins_that_pass(self):
        self.t3(*(direct_row(name, left) for name, left in zip(self.NAMES, (60, 80, 70))))
        self.assertEqual(self.starts(), ["codex_b", "codex_c", None])
        self.t3(*(direct_row(name, left) for name, left in zip(self.NAMES, (5, 80, 70))))
        self.assertEqual(self.starts(), ["codex_b", "codex_c", "codex_b"])
        # The main login is the best one, and the plan names no account for it.
        self.t3(*(direct_row(name, left) for name, left in zip(self.NAMES, (90, 80, 70))))
        self.assertEqual(self.starts(), [None, "codex_b", "codex_c"])
        # One spent login, one that fails the check, and one that passes.
        self.t3(*(direct_row(name, left) for name, left in zip(self.NAMES, (0, 80, 5))))
        self.assertEqual(self.starts(), ["codex_b"] * 3)

    # --- Excluding ---

    def test_excluding_a_login_keeps_the_rest_and_excluding_the_pool_drops_the_provider(self):
        self.t3(*(direct_row(name, left) for name, left in zip(self.NAMES, (60, 80, 70))))
        worker, _ = self.only("--exclude-account", "codex_b", *ONLY_CODEX)
        self.assertEqual((worker["pool"], worker["account"], worker["quotaRemaining"], worker["spendPriority"]),
                         ("codex-pool", "codex_c", 70, 0.6))
        # The main login goes by its instance's name, or by a name that the plan's reader always knows.
        self.t3(*(direct_row(name, left) for name, left in zip(self.NAMES, (90, 80, 70))))
        worker, _ = self.codex()
        self.assertEqual((worker["quotaRemaining"], "account" in worker, "t3Instance" in worker), (90, False, False))
        for name in ("codex", "codex-main"):
            self.assertEqual(self.only("--exclude-account", name, *ONLY_CODEX)[0]["account"], "codex_b")
        self.assertEqual(self.plan("--exclude-account", "codex-pool", *ONLY_CODEX)["workers"], [])
        # Also when one login is left, which is no pool.
        self.assertEqual(self.plan("--exclude-account", "codex", "--exclude-account", "codex_b", "--exclude-account",
                                   "codex-pool", *ONLY_CODEX)["workers"], [])

    def test_main_login_that_is_no_t3_instance_can_be_excluded_too(self):
        self.instances({"codex_b": {"driver": "codex", "config": {"homePath": "~/.codex_b"}}})
        self.axi(axi_row("codex", 90))
        self.t3(direct_row("codex_b", 60))
        worker, _ = self.codex()
        self.assertEqual((worker["pool"], "account" in worker), ("codex-pool", False))
        worker, _ = self.only("--exclude-account", "codex-main", *ONLY_CODEX)
        self.assertEqual((worker["account"], "pool" in worker), ("codex_b", False))

    # --- Direct logins beside a CPA ---

    def mixed(self):
        """The main login is direct, and codex_b uses the CPA."""
        self.two_codex(main=None)
        self.sources({KEY: CPA})

    def test_cpa_login_and_a_direct_login_are_one_pool(self):
        self.mixed()
        self.t3(direct_row("codex", 60), codex_row("a", 80), codex_row("b", 60), codex_row("c", 0))
        worker, entry = self.codex()
        self.assertEqual((worker["pool"], worker["spendPriority"], worker["quotaRemaining"], entry),
                         ("codex-pool", 0.6667, 80, None))
        # The CPA login is rated on its own accounts, 0.8, and the direct one is at 0.4.
        self.assertEqual(worker["account"], "codex_b")
        self.t3(direct_row("codex", 75), codex_row("a", 80), codex_row("b", 60))
        self.assertEqual(self.codex()[0].get("account"), None)
        self.t3(direct_row("codex", 0), codex_row("a", 60))
        self.assertEqual(self.codex()[0]["account"], "codex_b")
        self.t3(direct_row("codex", 60), codex_row("a", 0))
        self.assertEqual(self.codex()[0].get("account"), None)
        self.assertEqual(self.plan("--exclude-account", "codex", *ONLY_CODEX)["workers"], [])

    def test_cpa_that_cannot_be_read_beside_a_direct_login(self):
        self.mixed()
        self.sources({})
        self.t3(direct_row("codex", 80))
        worker, entry = self.codex()
        self.assertEqual((worker.get("account"), worker["quotaRemaining"]), (None, 80))
        self.assertEqual((entry["reasons"], entry["action"]), (
            [reason("cpa_not_a_source", login="codex_b")], "Add it as a source in T3, then plan again."))
        # Its accounts are not known to be spent, so neither is the pool.
        self.t3(direct_row("codex", 0))
        worker, _ = self.codex()
        self.assertEqual((worker["account"], worker["quotaRemaining"]), ("codex_b", None))

    def test_partly_readable_cpa_beside_a_direct_login(self):
        self.mixed()
        self.t3(direct_row("codex", 80), codex_row("a", 60), codex_row("b", 60, checked_at=OLD))
        worker, entry = self.codex()
        self.assertEqual((worker["quotaRemaining"], worker["spendPriority"]), (80, 0.8))
        self.assertEqual((entry["accounts"], entry["accountsRead"], entry["reasons"], entry["action"]), (
            3, 2, [reason("account_not_readable", "1 of 2 accounts", login="codex_b")], SIGN_IN_ACTION))

    def test_login_that_is_also_in_the_cpa_counts_once(self):
        self.mixed()
        same = {"email": EMAIL}
        self.t3(direct_row("codex", 80, **same), codex_row("a", 80, **same), codex_row("b", 40))
        self.assertEqual(self.codex()[0]["spendPriority"], 0.4)

    # --- A quota file ---

    def test_quota_file_with_several_logins_follows_the_same_rules(self):
        def file(**left):
            return {"providers": [{"provider": "codex", "account": name, "readAt": NOW, "limits": [] if value is None
                                   else [{"name": "weekly", "left": value, "resetsAt": "2026-12-28T00:00:00.000Z",
                                          "seconds": 604800}]} for name, value in left.items()]}

        worker, entry = self.codex(quota_data=file(codex=0, codex_b=80, codex_c=60, codex_d=None))
        self.assertEqual((worker["pool"], worker["account"], worker["quotaRemaining"], worker["spendPriority"]),
                         ("codex-pool", "codex_b", 80, 0.8))
        self.assertEqual((entry["accounts"], entry["accountsRead"]), (4, 3))
        plan = self.plan("--exclude-account", "codex_b", *ONLY_CODEX, quota_data=file(codex=0, codex_b=80, codex_c=60))
        self.assertEqual((plan["workers"][0]["account"], plan["notes"]), ("codex_c", []))
        plan = self.plan("--exclude-account", "codex-pool", *ONLY_CODEX, quota_data=file(codex=70, codex_b=80))
        self.assertEqual(plan["workers"], [])

    # --- review-change ---

    def test_review_starts_on_the_chosen_login_and_another_after_excluding_it(self):
        repo = self.repo()
        for name in self.NAMES[1:]:
            (self.home / f".{name}/signed-in").touch()
        self.t3(*(direct_row(name, left) for name, left in zip(self.NAMES, (0, 80, 60))))
        for args, name in (((), "codex_b"), (("--exclude-account", "codex_b"), "codex_c")):
            with self.subTest(name=name):
                out = self.review(repo, *args)
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertIn(f"via codex, codex-pool, account {name} (quota", out.stdout)
                self.assertNotIn("left out", out.stdout)
                started = json.loads((self.record / "codex.json").read_text())
                self.assertEqual(started["CODEX_HOME"], str(self.home / f".{name}"))
        self.t3(*(direct_row(name, left) for name, left in zip(self.NAMES, (90, 80, 60))))
        self.assertIn("via codex, codex-pool (quota 90%)", self.review(repo).stdout)


if __name__ == "__main__":
    unittest.main()
