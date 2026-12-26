import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_launch_worker import isolated_path
from test_plan_workers import GLOBAL, SCRIPT

TESTS = Path(__file__).resolve().parent
SECRET_EMAIL = "secret-owner-marker@example.com"
SECRET_EMAIL_2 = "secret-extra-marker@example.com"
SECRET_ACCT_ID = "secret-acct-id-marker-1"
SECRET_ACCT_ID_2 = "secret-acct-id-marker-2"
SECRET_LOCATOR = "/secret/locator/marker/path"
SECRET_ATTEMPT = "secret-attempt-marker"


def install_fake_quota_axi(bin_dir):
    bin_dir.mkdir(parents=True, exist_ok=True)
    (bin_dir / "quota-axi").symlink_to(TESTS / "fake_quota_axi.py")


def raw_row(provider, windows=None, status="fresh", stale=False, refreshed_at="2026-12-24T12:00:00Z",
            account_id=SECRET_ACCT_ID, email=SECRET_EMAIL, extra=None):
    state = {"status": status}
    if refreshed_at is not None:
        state["refreshedAt"] = refreshed_at
    if stale:
        state["stale"] = True
    row = {
        "provider": provider,
        "state": state,
        "windows": windows if windows is not None else [],
        "accountLocator": {"path": SECRET_LOCATOR},
        "attempts": [{"cmd": SECRET_ATTEMPT}],
    }
    if account_id or email:
        acct = {}
        if account_id:
            acct["accountId"] = account_id
        if email:
            acct["email"] = email
        row["account"] = acct
    if extra:
        row.update(extra)
    return row


class QuotaHarness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.project = self.root / "project"
        self.project.mkdir()
        self.bin = self.root / "bin"
        install_fake_quota_axi(self.bin)
        self.qdir = self.root / "quota"
        self.qdir.mkdir()
        self.settings = self.root / "settings.json"

    def tearDown(self):
        self.tmp.cleanup()

    def base_table(self, floor=10):
        table = copy.deepcopy(GLOBAL)
        table["limits"]["quotaFloor"] = floor
        table["quotaSources"] = {
            "quota-axi": ["agy", "claude", "codex", "cursor", "zai"],
            "t3": ["antigravity", "claudeAgent", "codex", "cursor"],
        }
        table["providers"] = {
            "claude": {
                "t3": "claudeAgent",
                "limits": [
                    {"names": ["seven_day_fable", "model:fable"], "models": ["fable"]},
                ],
            },
            "agy": {
                "t3": "antigravity",
                "limits": [
                    {"names": ["gemini-5h", "gemini_5h"], "models": ["gemini"], "hours": 5},
                    {"names": ["gemini-weekly", "gemini_weekly"], "models": ["gemini"], "hours": 168},
                    {"names": ["3p-5h", "claude_gpt_5h"], "models": ["claude", "gpt"], "hours": 5},
                    {"names": ["3p-weekly", "claude_gpt_weekly"], "models": ["claude", "gpt"], "hours": 168},
                ],
            },
            "zai": {
                "limits": [
                    {"names": ["mcp_month"], "models": []},
                    {"names": ["five_hour"], "hours": 5},
                ],
            },
            "cursor": {
                "limits": [
                    {"names": ["apiPercentUsed", "api_usage"], "exceptModels": ["composer"]},
                ],
            },
        }
        return table

    def env(self, extra=None):
        e = {
            **os.environ,
            "HOME": str(self.home),
            "PATH": isolated_path(self.bin),
            "FAKE_QUOTA_DIR": str(self.qdir),
        }
        e.pop("CODEX_HOME", None)
        e.pop("CLAUDE_CONFIG_DIR", None)
        e.pop("ANTHROPIC_BASE_URL", None)
        if extra:
            e.update(extra)
        return e

    def calls(self):
        p = self.qdir / "calls.jsonl"
        if not p.is_file():
            return []
        return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]

    def run_plan(self, *args, roles=None, override=None, quota_data=None, quota_arg=None, settings=None, fmt="json"):
        table = self.base_table() if roles is None else roles
        roles_path = self.root / "roles.json"
        roles_path.write_text(json.dumps(table))
        override_path = self.project / ".agents/roles.json"
        if override is not None:
            override_path.parent.mkdir(parents=True, exist_ok=True)
            override_path.write_text(json.dumps(override))
        elif override_path.exists():
            override_path.unlink()
        cmd = [sys.executable, str(SCRIPT), "--roles", str(roles_path), "--project", str(self.project),
               "--format", fmt]
        if quota_arg is not None:
            cmd += ["--quota", str(quota_arg)]
        elif quota_data is not None:
            qpath = self.root / "quota.json"
            qpath.write_text(json.dumps(quota_data))
            cmd += ["--quota", str(qpath)]
        else:
            cmd += ["--quota", "live"]
        if settings is not None:
            cmd += ["--settings", str(settings)]
        elif quota_arg == "live" or (quota_arg is None and quota_data is None):
            cmd += ["--settings", str(self.settings)]
        return subprocess.run(cmd + list(args), capture_output=True, text=True, env=self.env())

    def plan(self, *args, **kwargs):
        out = self.run_plan(*args, **kwargs)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout if kwargs.get("fmt") == "text" else json.loads(out.stdout)


class QuotaTests(QuotaHarness):
    # --- Formula: spendPriority ---

    def test_weekly_gap_is_1_24_alone_and_unchanged_with_five_hour_limit(self):
        weekly = {"name": "weekly", "left": 81, "resetsAt": "2026-12-28T00:00:00.000Z", "seconds": 604800}
        five_h = {"name": "five_hour", "left": 90, "resetsAt": "2026-12-24T14:30:00.000Z", "seconds": 18000}

        for label, limits in (("weekly_only", [weekly]), ("weekly_plus_5h", [weekly, five_h])):
            with self.subTest(case=label):
                q = {"providers": [
                    {"provider": "codex", "readAt": "2026-12-24T12:00:00Z", "limits": limits},
                ]}
                plan = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard", quota_data=q)
                [w] = plan["workers"]
                self.assertEqual(w["quotaRemaining"], 81)
                self.assertEqual(w["spendPriority"], 1.24)
                self.assertEqual(w["capacityCheck"], {"passed": True, "failed": []})

        text = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard", fmt="text",
                         quota_data={"providers": [{"provider": "codex", "readAt": "2026-12-24T12:00:00Z",
                                                    "limits": [weekly, five_h]}]})
        self.assertIn("(quota 81%, spend priority 1.24)", text)

    def test_length_weighted_mean_of_weekly_and_monthly_limits(self):
        # Weekly (7d): 80% left, 50% time left -> gap = 1.2.
        # Monthly (30d): 40% left, 50% time left -> gap = -0.4.
        # Weighted mean: (7 * 1.2 + 30 * -0.4) / 37 = -3.6 / 37 = -0.0973.
        q = {"providers": [{
            "provider": "codex",
            "readAt": "2026-12-24T12:00:00Z",
            "limits": [
                {"name": "weekly", "left": 80, "resetsAt": "2026-12-28T00:00:00Z", "seconds": 604800},
                {"name": "monthly", "left": 40, "resetsAt": "2027-01-08T12:00:00Z", "seconds": 2592000},
            ],
        }]}
        plan = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard", quota_data=q)
        [w] = plan["workers"]
        self.assertEqual(w["quotaRemaining"], 40)
        self.assertEqual(w["spendPriority"], -0.0973)

    def test_two_equally_long_limits_use_only_the_lower_gap(self):
        # Both 7d at 50% time left: 80% -> gap 1.2, 60% -> gap 0.4. Lower gap = 0.4.
        q = {"providers": [{
            "provider": "codex",
            "readAt": "2026-12-24T12:00:00Z",
            "limits": [
                {"name": "weekly_a", "left": 80, "resetsAt": "2026-12-28T00:00:00Z", "seconds": 604800},
                {"name": "weekly_b", "left": 60, "resetsAt": "2026-12-28T00:00:00Z", "seconds": 604800},
            ],
        }]}
        plan = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard", quota_data=q)
        [w] = plan["workers"]
        self.assertEqual(w["quotaRemaining"], 60)
        self.assertEqual(w["spendPriority"], 0.4)

    def test_only_short_limits_give_zero_spend_priority(self):
        q = {"providers": [{
            "provider": "codex",
            "readAt": "2026-12-24T12:00:00Z",
            "limits": [
                {"name": "five_hour", "left": 80, "resetsAt": "2026-12-24T14:30:00Z", "seconds": 18000},
                {"name": "daily", "left": 70, "resetsAt": "2026-12-25T00:00:00Z", "seconds": 86400},
            ],
        }]}
        plan = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard", quota_data=q)
        [w] = plan["workers"]
        self.assertEqual(w["quotaRemaining"], 70)
        self.assertEqual(w["spendPriority"], 0)

    def test_missing_reset_or_missing_length_clears_spend_priority(self):
        cases = [
            ("missing_reset", [{"name": "weekly", "left": 80, "seconds": 604800}]),
            ("missing_length", [{"name": "weekly", "left": 80, "resetsAt": "2026-12-28T00:00:00Z"}]),
            ("second_long_limit_missing_reset", [
                {"name": "weekly", "left": 80, "resetsAt": "2026-12-28T00:00:00Z", "seconds": 604800},
                {"name": "monthly", "left": 90, "seconds": 2592000},
            ]),
        ]
        for label, limits in cases:
            with self.subTest(case=label):
                q = {"providers": [{"provider": "codex", "readAt": "2026-12-24T12:00:00Z", "limits": limits}]}
                plan = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard", quota_data=q)
                [w] = plan["workers"]
                self.assertIsNone(w["spendPriority"])
                self.assertEqual(w["capacityCheck"], {"passed": True, "failed": []})

    def test_calendar_month_for_monthly_limit_without_length_including_march_31(self):
        self.settings.write_text(json.dumps({"providerInstances": {"codex": {"driver": "codex", "enabled": True}}}))
        cases = [
            # Dec 15 reset -> previous calendar month starts Nov 15 (30 days); readAt Nov 30 is 50% left -> gap 1.2.
            ("normal_month", "2026-11-30T00:00:00Z", {"id": "monthly", "percentRemaining": 80,
                                                      "resetsAt": "2026-12-15T00:00:00Z", "kind": "monthly"}, 1.2),
            # Mar 31 reset (non-leap 2026) -> starts Feb 28 (31 days); readAt Mar 15 12:00 is 15.5/31 = 50% -> gap 1.2.
            ("march_31_clamped", "2026-03-15T12:00:00Z", {"id": "monthly", "percentRemaining": 80,
                                                          "resetsAt": "2026-03-31T00:00:00Z", "kind": "monthly"}, 1.2),
            # resetsAt - startsAt gives length (7 days) when windowSeconds is absent; 50% left -> gap 1.2.
            ("from_starts_at", "2026-12-24T12:00:00Z", {"id": "weekly", "percentRemaining": 80,
                                                        "startsAt": "2026-12-21T00:00:00Z",
                                                        "resetsAt": "2026-12-28T00:00:00Z"}, 1.2),
        ]
        for label, refreshed_at, window, expected in cases:
            with self.subTest(case=label):
                (self.qdir / "main.json").write_text(json.dumps({
                    "generatedAt": refreshed_at,
                    "providers": [raw_row("codex", windows=[window], refreshed_at=refreshed_at)],
                }))
                plan = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard")
                [w] = plan["workers"]
                self.assertEqual(w["spendPriority"], expected)

    def test_factory_hours_used_only_when_reading_has_no_length(self):
        # zai.five_hour has hours: 5 in providers.
        no_len = {"providers": [{
            "provider": "zai",
            "readAt": "2026-12-24T12:00:00Z",
            "limits": [{"name": "five_hour", "left": 80, "resetsAt": "2026-12-24T14:30:00Z"}],
        }]}
        plan_no_len = self.plan("--exclude-model", "gemini-3.8-flash", "scout", quota_data=no_len)
        self.assertEqual(plan_no_len["workers"][0]["spendPriority"], 0)

        # When reading supplies a length (7 days), factory's hours: 5 is not used.
        with_len = {"providers": [{
            "provider": "zai",
            "readAt": "2026-12-24T12:00:00Z",
            "limits": [{"name": "five_hour", "left": 80, "resetsAt": "2026-12-28T00:00:00Z", "seconds": 604800}],
        }]}
        plan_with_len = self.plan("--exclude-model", "gemini-3.8-flash", "scout", quota_data=with_len)
        self.assertEqual(plan_with_len["workers"][0]["spendPriority"], 1.2)

    def test_quota_axi_computed_fields_are_ignored_in_favor_of_raw_windows(self):
        self.settings.write_text(json.dumps({"providerInstances": {"codex": {"driver": "codex", "enabled": True}}}))
        # Computed fields claim exhausted/5%/negative spendPriority, while raw window is healthy (81%, 1.24).
        (self.qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [
                raw_row(
                    "codex",
                    windows=[{"id": "weekly", "percentRemaining": 81,
                              "resetsAt": "2026-12-28T00:00:00.000Z", "windowSeconds": 604800}],
                    extra={
                        "pace": {"burnRate": 999},
                        "selection": {"spendPriority": -9.9},
                        "runway": {"status": "exhausted_now"},
                        "quotaSemantics": {
                            "status": "known",
                            "effectiveAvailability": [{
                                "scope": "all_models",
                                "effectivePercentRemaining": 5,
                                "selection": {"spendPriority": -9.9},
                                "runway": {"status": "exhausted_now"},
                            }],
                        },
                    },
                ),
                # Reverse: computed fields claim 95% and spendPriority 5.0, while raw window is 0% (spent).
                raw_row(
                    "claude",
                    windows=[{"id": "weekly", "percentRemaining": 0,
                              "resetsAt": "2026-12-28T00:00:00Z", "windowSeconds": 604800}],
                    extra={
                        "quotaSemantics": {
                            "status": "known",
                            "effectiveAvailability": [{
                                "scope": "all_models",
                                "effectivePercentRemaining": 95,
                                "selection": {"spendPriority": 5.0},
                                "runway": {"status": "healthy"},
                            }],
                        },
                    },
                ),
            ],
        }))
        plan = self.plan("implementer-hard")
        [w] = plan["workers"]
        self.assertEqual(w["model"], "gpt-6.2-sol")
        self.assertEqual(w["quotaRemaining"], 81)
        self.assertEqual(w["spendPriority"], 1.24)
        self.assertEqual(w["capacityCheck"], {"passed": True, "failed": []})

        # Confirm claude was actually dropped because of raw 0%, not just outranked.
        plan_claude = self.plan("--exclude-model", "gpt-6.2-sol", "implementer-hard")
        self.assertEqual(plan_claude["workers"], [])

    def test_stale_and_failed_quota_axi_rows_are_unknown(self):
        self.settings.write_text(json.dumps({"providerInstances": {"codex": {"driver": "codex", "enabled": True}}}))
        good_win = [{"id": "weekly", "percentRemaining": 80, "resetsAt": "2026-12-28T00:00:00Z", "windowSeconds": 604800}]
        cases = [
            ("stale_fresh", raw_row("codex", windows=good_win, status="fresh", stale=True)),
            ("auth_required", raw_row("codex", windows=good_win, status="auth_required")),
            ("status_ok_not_fresh", raw_row("codex", windows=good_win, status="ok")),
            ("no_numeric_percent", raw_row("codex", windows=[{"id": "weekly", "percentRemaining": None}])),
        ]
        for label, row in cases:
            with self.subTest(case=label):
                (self.qdir / "main.json").write_text(json.dumps({
                    "generatedAt": "2026-12-24T12:00:00Z",
                    "providers": [row],
                }))
                plan = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard")
                [w] = plan["workers"]
                self.assertIsNone(w["quotaRemaining"])
                self.assertIsNone(w["spendPriority"])
                self.assertIsNone(w["capacityCheck"])

        # When state.refreshedAt is omitted, document generatedAt is used as readAt.
        (self.qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("codex", windows=good_win, refreshed_at=None)],
        }))
        plan_gen = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard")
        self.assertEqual(plan_gen["workers"][0]["spendPriority"], 1.2)

    # --- Ranking: four groups and ties ---

    def test_four_ranking_groups_and_tie_breaking(self):
        # Group 1 (passes + spendPriority, even -0.8) beats Group 2 (passes + no spendPriority, 95% left).
        q12 = {"providers": [
            {"provider": "codex", "limits": [{"name": "weekly", "left": 95}]},
            {"provider": "claude", "readAt": "2026-12-24T12:00:00Z", "limits": [
                {"name": "weekly", "left": 30, "resetsAt": "2026-12-28T00:00:00Z", "seconds": 604800},
            ]},
        ]}
        self.assertEqual(self.plan("implementer-hard", quota_data=q12)["workers"][0]["model"], "claude-sonnet-5-6")

        # Group 2 (passes + no spendPriority) beats Group 3 (unknown).
        q23 = {"providers": [
            {"provider": "codex", "limits": []},
            {"provider": "claude", "limits": [{"name": "weekly", "left": 20}]},
        ]}
        self.assertEqual(self.plan("implementer-hard", quota_data=q23)["workers"][0]["model"], "claude-sonnet-5-6")

        # Group 3 (unknown) beats Group 4 (fails capacity check).
        q34 = {"providers": [
            {"provider": "codex", "limits": [{"name": "weekly", "left": 5}]},
            {"provider": "claude", "limits": []},
        ]}
        w34 = self.plan("implementer-hard", quota_data=q34)["workers"][0]
        self.assertEqual((w34["model"], w34["capacityCheck"]), ("claude-sonnet-5-6", None))

        # Ties within Group 1: exact same spendPriority (1.2) and left (80) -> table order (codex before claude).
        q_tie_table = {"providers": [
            {"provider": "codex", "readAt": "2026-12-24T12:00:00Z", "limits": [
                {"name": "weekly", "left": 80, "resetsAt": "2026-12-28T00:00:00Z", "seconds": 604800},
            ]},
            {"provider": "claude", "readAt": "2026-12-24T12:00:00Z", "limits": [
                {"name": "weekly", "left": 80, "resetsAt": "2026-12-28T00:00:00Z", "seconds": 604800},
            ]},
        ]}
        self.assertEqual(self.plan("implementer-hard", quota_data=q_tie_table)["workers"][0]["model"], "gpt-6.2-sol")

        # Ties within Group 1 across accounts: account order (main before extra).
        q_tie_acct = {"providers": [
            {"provider": "codex", "account": "codex", "main": True, "readAt": "2026-12-24T12:00:00Z", "limits": [
                {"name": "weekly", "left": 80, "resetsAt": "2026-12-28T00:00:00Z", "seconds": 604800},
            ]},
            {"provider": "codex", "account": "codex_2", "main": False, "readAt": "2026-12-24T12:00:00Z", "limits": [
                {"name": "weekly", "left": 80, "resetsAt": "2026-12-28T00:00:00Z", "seconds": 604800},
            ]},
        ]}
        w_acct = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard", quota_data=q_tie_acct)["workers"][0]
        self.assertNotIn("account", w_acct)

        # Ties within Group 2: equal left -> table order, then account order.
        q2_tie = {"providers": [
            {"provider": "codex", "limits": [{"name": "weekly", "left": 50}]},
            {"provider": "claude", "limits": [{"name": "weekly", "left": 50}]},
        ]}
        self.assertEqual(self.plan("implementer-hard", quota_data=q2_tie)["workers"][0]["model"], "gpt-6.2-sol")

        # Group 3: table order, then account order (main before extra).
        q3_tie = {"providers": [
            {"provider": "codex", "account": "codex", "main": True, "limits": []},
            {"provider": "codex", "account": "codex_2", "main": False, "limits": []},
            {"provider": "claude", "limits": []},
        ]}
        w3_tie = self.plan("implementer-hard", quota_data=q3_tie)["workers"][0]
        self.assertEqual(w3_tie["model"], "gpt-6.2-sol")
        self.assertNotIn("account", w3_tie)

    # --- Capacity check & spent ---

    def test_five_hour_limit_running_out_within_30_minutes_fails_unless_reset_comes_first(self):
        # 5h limit: 20% left (> floor 10%), 1h elapsed, 4h left -> burns 80%/60m, runs out in 15m (< 30m).
        q_fail = {"providers": [{
            "provider": "codex",
            "readAt": "2026-12-24T12:00:00Z",
            "limits": [{"name": "five_hour", "left": 20, "resetsAt": "2026-12-24T16:00:00Z", "seconds": 18000}],
        }]}
        plan_fail = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard", quota_data=q_fail)
        [w_fail] = plan_fail["workers"]
        self.assertEqual(w_fail["capacityCheck"], {
            "passed": False,
            "failed": [{"limit": "five_hour", "left": 20, "reason": "runs_out"}],
        })
        self.assertTrue(
            any("implementer-hard" in n and "gpt-6.2-sol" in n and "five_hour" in n
                and "30 minutes" in n and "ask the owner before using it" in n for n in plan_fail["notes"]),
            plan_fail["notes"],
        )

        # 5h limit with floor 5%: 6% left, 290m elapsed, 10m left -> lasts 18.51m (< 30m) >= 10m until reset -> PASSES.
        q_pass = {"providers": [{
            "provider": "codex",
            "readAt": "2026-12-24T12:00:00Z",
            "limits": [{"name": "five_hour", "left": 6, "resetsAt": "2026-12-24T12:10:00Z", "seconds": 18000}],
        }]}
        plan_pass = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard",
                              roles=self.base_table(floor=5), quota_data=q_pass)
        self.assertEqual(plan_pass["workers"][0]["capacityCheck"], {"passed": True, "failed": []})

        # Limit below floor AND running out within 30m is listed once, with below_quota_floor.
        q_both = {"providers": [{
            "provider": "codex",
            "readAt": "2026-12-24T12:00:00Z",
            "limits": [{"name": "five_hour", "left": 5, "resetsAt": "2026-12-24T16:00:00Z", "seconds": 18000}],
        }]}
        plan_both = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard", quota_data=q_both)
        self.assertEqual(plan_both["workers"][0]["capacityCheck"], {
            "passed": False,
            "failed": [{"limit": "five_hour", "left": 5, "reason": "below_quota_floor"}],
        })

    def test_spent_limit_drops_candidate(self):
        q = {"providers": [
            {"provider": "codex", "limits": [{"name": "weekly", "left": 80}, {"name": "five_hour", "left": 0}]},
            {"provider": "claude", "limits": [{"name": "weekly", "left": 5}]},
        ]}
        plan = self.plan("implementer-hard", quota_data=q)
        [w] = plan["workers"]
        self.assertEqual(w["model"], "claude-sonnet-5-6")

        q_all_spent = {"providers": [
            {"provider": "codex", "limits": [{"name": "weekly", "left": 0}]},
            {"provider": "claude", "limits": [{"name": "weekly", "left": 0}]},
        ]}
        self.assertEqual(self.plan("implementer-hard", quota_data=q_all_spent)["workers"], [])

    # --- Limit exceptions: models, exceptModels, [] ---

    def test_limit_exceptions_models_except_models_and_empty_models(self):
        table = self.base_table()
        table["routes"]["cursor"] = "cursor-agent"
        table["roles"]["scout"] = [
            {"model": "gemini-3.8-flash", "effort": "low", "family": "gemini", "quota": "agy"},
            {"model": "claude-sonnet-5-6", "effort": "low", "family": "claude", "quota": "agy"},
            {"model": "composer-2.5", "family": "cursor", "quota": "cursor"},
            {"model": "claude-opus-5-6", "effort": "medium", "family": "claude", "quota": "cursor"},
            {"model": "glm-5.3-flash", "family": "glm", "quota": "zai"},
        ]

        # models: ["gemini"] applies to gemini-3.8-flash (0% drops it), not to claude-sonnet-5-6 on agy (70%).
        q_models = {"providers": [
            {"provider": "agy", "limits": [{"name": "gemini_5h", "left": 0}, {"name": "claude_gpt_5h", "left": 70}]},
        ]}
        p_models = self.plan("--exclude-model", "composer-2.5", "--exclude-model", "claude-opus-5-6",
                             "--exclude-model", "glm-5.3-flash", "scout", roles=table, quota_data=q_models)
        self.assertEqual((p_models["workers"][0]["model"], p_models["workers"][0]["quotaRemaining"]),
                         ("claude-sonnet-5-6", 70))

        # exceptModels: ["composer"] applies to claude-opus-5-6 on cursor (0% drops it), not to composer-2.5 (60%).
        q_except = {"providers": [
            {"provider": "cursor", "limits": [{"name": "api_usage", "left": 0}, {"name": "total", "left": 60}]},
        ]}
        p_except = self.plan("--exclude-model", "gemini-3.8-flash", "--exclude-model", "claude-sonnet-5-6",
                             "--exclude-model", "glm-5.3-flash", "scout", roles=table, quota_data=q_except)
        self.assertEqual((p_except["workers"][0]["model"], p_except["workers"][0]["quotaRemaining"]),
                         ("composer-2.5", 60))

        # models: [] (mcp_month) counts for no model: 0% does not drop glm-5.3-flash.
        q_empty = {"providers": [
            {"provider": "zai", "limits": [{"name": "mcp_month", "left": 0}, {"name": "five_hour", "left": 80}]},
        ]}
        p_empty = self.plan("--exclude-model", "gemini-3.8-flash", "--exclude-model", "claude-sonnet-5-6",
                            "--exclude-model", "composer-2.5", "--exclude-model", "claude-opus-5-6",
                            "scout", roles=table, quota_data=q_empty)
        self.assertEqual((p_empty["workers"][0]["model"], p_empty["workers"][0]["quotaRemaining"]),
                         ("glm-5.3-flash", 80))

        # Only non-applying limit present -> unknown quota.
        q_none_apply = {"providers": [{"provider": "zai", "limits": [{"name": "mcp_month", "left": 90}]}]}
        p_none = self.plan("--exclude-model", "gemini-3.8-flash", "--exclude-model", "claude-sonnet-5-6",
                           "--exclude-model", "composer-2.5", "--exclude-model", "claude-opus-5-6",
                           "scout", roles=table, quota_data=q_none_apply)
        self.assertIsNone(p_none["workers"][0]["quotaRemaining"])
        self.assertIsNone(p_none["workers"][0]["capacityCheck"])

    # --- Unlisted limits & notes ---

    def test_unlisted_limit_blocks_and_is_named_when_picked_or_not_picked(self):
        # Picked while failing on unlisted limit.
        q_picked = {"providers": [
            {"provider": "codex", "limits": [{"name": "mystery_cap", "left": 5}]},
        ]}
        p_picked = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard", quota_data=q_picked)
        self.assertTrue(
            any("implementer-hard" in n and "gpt-6.2-sol" in n and "mystery_cap" in n
                and "quota floor" in n and "ask the owner before using it" in n for n in p_picked["notes"]),
            p_picked["notes"],
        )

        # Not picked: spent (0%) on main, failing check on extra account, missing reset/length on another.
        q_not_picked = {"providers": [
            {"provider": "codex", "account": "codex", "main": True,
             "limits": [{"name": "mystery_spent", "left": 0}]},
            {"provider": "codex", "account": "codex_2", "main": False,
             "limits": [{"name": "mystery_low", "left": 4}]},
            {"provider": "claude", "account": "claude_default", "main": True,
             "readAt": "2026-12-24T12:00:00Z",
             "limits": [{"name": "weekly", "left": 60, "resetsAt": "2026-12-28T00:00:00Z", "seconds": 604800}]},
        ]}
        p_not = self.plan("implementer-hard", quota_data=q_not_picked)
        self.assertEqual(p_not["workers"][0]["model"], "claude-sonnet-5-6")
        # The spent login does not count beside another one, so only the pool's own problem is noted.
        self.assertFalse(any("mystery_spent" in n for n in p_not["notes"]), p_not["notes"])
        q_spent = {"providers": [q_not_picked["providers"][0], q_not_picked["providers"][2]]}
        p_spent = self.plan("implementer-hard", quota_data=q_spent)
        self.assertTrue(
            any("implementer-hard" in n and "gpt-6.2-sol" in n and "mystery_spent is at 0%" in n
                for n in p_spent["notes"]),
            p_spent["notes"],
        )
        self.assertTrue(
            any("implementer-hard" in n and "gpt-6.2-sol on codex-pool" in n and "mystery_low" in n
                for n in p_not["notes"]),
            p_not["notes"],
        )
        # No duplicate notes and no notes from internal reviewer probing.
        self.assertEqual(len(p_not["notes"]), len(set(p_not["notes"])), p_not["notes"])
        self.assertFalse(any("reviewer:" in n and "mystery_" in n for n in p_not["notes"]), p_not["notes"])

        # Not picked because missing reset/length pushed candidate into group 2.
        q_no_sp = {"providers": [
            {"provider": "codex", "limits": [{"name": "mystery_unbounded", "left": 90}]},
            {"provider": "claude", "readAt": "2026-12-24T12:00:00Z", "limits": [
                {"name": "weekly", "left": 60, "resetsAt": "2026-12-28T00:00:00Z", "seconds": 604800},
            ]},
        ]}
        p_no_sp = self.plan("implementer-hard", quota_data=q_no_sp)
        self.assertEqual(p_no_sp["workers"][0]["model"], "claude-sonnet-5-6")
        self.assertTrue(
            any("implementer-hard" in n and "gpt-6.2-sol" in n and "mystery_unbounded" in n
                for n in p_no_sp["notes"]),
            p_no_sp["notes"],
        )

    def test_same_family_fallback_prefers_passing_author_over_fresh_model_that_runs_out(self):
        table = self.base_table(floor=10)
        table["roles"]["reviewer"].append({"model": "gpt-6.3-astra", "effort": "low", "family": "gpt", "quota": "astra"})
        # Fresh model gpt-6.3-astra has 20% left (> floor 10%) on a 5h limit that runs out in 15m -> fails check.
        # Author model gpt-6.2-sol passes -> author model beats fresh model.
        q = {"providers": [
            {"provider": "codex", "limits": [{"name": "weekly", "left": 50}]},
            {"provider": "astra", "readAt": "2026-12-24T12:00:00Z", "limits": [
                {"name": "five_hour", "left": 20, "resetsAt": "2026-12-24T16:00:00Z", "seconds": 18000},
            ]},
            {"provider": "claude", "limits": [{"name": "weekly", "left": 50}]},
        ]}
        plan = self.plan("--author-model", "claude-opus-5-6", "--author-model", "gpt-6.2-sol",
                         "--minor-author", "gpt-6.2-sol", "reviewer", roles=table, quota_data=q)
        [w] = plan["workers"]
        self.assertEqual((w["model"], w["capacityCheck"]), ("gpt-6.2-sol", {"passed": True, "failed": []}))

    # --- Live quota: providers asked for & project override ---

    def test_live_quota_asks_only_for_providers_in_use_including_project_override(self):
        self.settings.write_text(json.dumps({
            "providerInstances": {
                "codex": {"driver": "codex", "enabled": True},
                "codex_2": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex-2"}},
                "claude_default": {"driver": "claudeAgent", "enabled": True},
            }
        }))
        (self.qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [
                raw_row("codex", windows=[{"id": "weekly", "percentRemaining": 50}]),
                raw_row("claude", windows=[{"id": "weekly", "percentRemaining": 60}]),
                raw_row("agy", windows=[{"id": "gemini_5h", "percentRemaining": 70}]),
                raw_row("zai", windows=[{"id": "five_hour", "percentRemaining": 80}]),
            ],
        }))
        (self.qdir / "profile-.codex-2.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("codex", account_id=SECRET_ACCT_ID_2, email=SECRET_EMAIL_2,
                                  windows=[{"id": "weekly", "percentRemaining": 85}])],
        }))

        # Full table with a noSource provider added: only quotaSources["quota-axi"] providers in use are requested.
        table = self.base_table()
        table["providers"]["local"] = {"noSource": True}
        table["routes"]["localfam"] = "local-cli"
        table["roles"]["scout"].append({"model": "local-1", "family": "localfam", "quota": "local"})
        self.plan("scout", roles=table)
        calls = self.calls()
        self.assertEqual(calls[0]["argv"], ["--provider", "agy,claude,codex,zai", "--full", "--json"])
        self.assertEqual(calls[1]["argv"], ["--provider", "codex", "--profile-only", "--full", "--json"])

        # Project override restricts to claude only: only claude is asked for, and codex_2 is not called.
        (self.qdir / "calls.jsonl").unlink()
        self.plan("implementer-hard", roles=table, override={"families": ["claude"]})
        calls_override = self.calls()
        self.assertEqual([c["argv"] for c in calls_override], [["--provider", "claude", "--full", "--json"]])

        # Project override restricts to noSource family only: no quota-axi call at all.
        (self.qdir / "calls.jsonl").unlink()
        self.plan("scout", roles=table, override={"families": ["localfam"]})
        self.assertEqual(self.calls(), [])

        # Table without quotaSources asks for all quota names in use, sorted.
        (self.qdir / "calls.jsonl").unlink(missing_ok=True)
        table_no_sources = copy.deepcopy(GLOBAL)
        self.plan("scout", roles=table_no_sources)
        self.assertEqual(self.calls()[0]["argv"], ["--provider", "agy,claude,codex,zai", "--full", "--json"])

    # --- Invalid --quota FILE ---

    def test_invalid_quota_file_exits_2_and_names_file(self):
        missing = self.root / "does-not-exist.json"
        bad_json = self.root / "bad.json"
        bad_json.write_text("{not json")
        old_shape = self.root / "old-quota-axi.json"
        old_shape.write_text(json.dumps({
            "schemaVersion": 5,
            "providers": [{"provider": "codex", "quotaSemantics": {"status": "known", "effectiveAvailability": []}}],
        }))

        # A pick on an extra account needs its name to start there.
        unnamed_extra = self.root / "unnamed-extra.json"
        unnamed_extra.write_text(json.dumps({"providers": [
            {"provider": "codex", "limits": [{"name": "weekly", "left": 0}]},
            {"provider": "codex", "limits": [{"name": "weekly", "left": 99}]},
        ]}))
        two_mains = self.root / "two-mains.json"
        two_mains.write_text(json.dumps({"providers": [
            {"provider": "codex", "main": True, "limits": [{"name": "weekly", "left": 0}]},
            {"provider": "codex", "main": True, "limits": [{"name": "weekly", "left": 99}]},
        ]}))

        for label, path in (("two_mains", two_mains), ("missing", missing), ("invalid_json", bad_json), ("old_quota_axi_shape", old_shape),
                            ("unnamed_extra", unnamed_extra)):
            with self.subTest(case=label):
                out = self.run_plan("implementer-hard", quota_arg=path)
                self.assertEqual(out.returncode, 2, (out.stdout, out.stderr))
                self.assertEqual(out.stdout, "")
                self.assertIn(str(path), out.stderr)

    # --- Ported from test_quota_all.py via plan-workers --quota live ---

    def test_live_extra_codex_account_read_via_profile_only_with_codex_home(self):
        self.settings.write_text(json.dumps({
            "providerInstances": {
                "codex": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex/"}},
                "codex_2": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex-2/"}},
                "claude_default": {"driver": "claudeAgent", "enabled": True},
            }
        }))
        (self.qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [
                raw_row("codex", windows=[{"id": "weekly", "percentRemaining": 7}]),
                raw_row("claude", windows=[{"id": "weekly", "percentRemaining": 20}]),
            ],
        }))
        (self.qdir / "profile-.codex-2.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [
                raw_row("codex", account_id=SECRET_ACCT_ID_2, email=SECRET_EMAIL_2,
                        windows=[{"id": "weekly", "percentRemaining": 56}]),
            ],
        }))

        plan = self.plan("implementer-hard")
        [w] = plan["workers"]
        self.assertEqual((w["model"], w["account"], w["t3Instance"], w["quotaRemaining"]),
                         ("gpt-6.2-sol", "codex_2", "codex_2", 56))
        calls = self.calls()
        self.assertEqual(calls[0]["argv"], ["--provider", "agy,claude,codex,zai", "--full", "--json"])
        self.assertEqual(calls[1]["argv"], ["--provider", "codex", "--profile-only", "--full", "--json"])
        self.assertEqual(calls[1]["CODEX_HOME"], str(self.home / ".codex-2"))

    def test_live_two_antigravity_instances_sharing_main_folder_make_one_call(self):
        self.settings.write_text(json.dumps({
            "providerInstances": {
                "agy_first": {"driver": "antigravity", "enabled": True, "config": {"homePath": "~/.gemini/"}},
                "agy_second": {"driver": "antigravity", "enabled": True},
            }
        }))
        (self.qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [
                raw_row("agy", windows=[
                    {"id": "gemini_5h", "percentRemaining": 75},
                    {"id": "claude_gpt_5h", "percentRemaining": 40},
                ]),
            ],
        }))
        plan = self.plan("--exclude-model", "glm-5.3-flash", "scout")
        [w] = plan["workers"]
        self.assertEqual((w["model"], w["quotaRemaining"]), ("gemini-3.8-flash", 75))
        self.assertNotIn("account", w)
        self.assertEqual(len(self.calls()), 1)
        self.assertIn("--full", self.calls()[0]["argv"])

    def test_live_same_login_merged_only_into_valid_reading(self):
        self.settings.write_text(json.dumps({
            "providerInstances": {
                "codex": {"driver": "codex", "enabled": True},
                "codex_dup": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex-dup"}},
            }
        }))
        (self.qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("codex", account_id="same-id", windows=[{"id": "weekly", "percentRemaining": 42}])],
        }))
        (self.qdir / "profile-.codex-dup.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("codex", account_id="same-id", windows=[{"id": "weekly", "percentRemaining": 42}])],
        }))
        plan = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard")
        self.assertNotIn("account", plan["workers"][0])
        self.assertTrue(any("codex_dup: same login as codex, merged" in n for n in plan["notes"]), plan["notes"])

        # If main reading is stale (invalid), codex_dup is NOT merged into it and still counts.
        (self.qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("codex", account_id="same-id", status="fresh", stale=True,
                                  windows=[{"id": "weekly", "percentRemaining": 42}])],
        }))
        plan_stale = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard")
        self.assertEqual(plan_stale["workers"][0].get("account"), "codex_dup")
        self.assertFalse(any("merged" in n for n in plan_stale["notes"]), plan_stale["notes"])

    def test_live_failed_and_auth_required_extra_accounts_are_unknown_with_notes(self):
        self.settings.write_text(json.dumps({
            "providerInstances": {
                "codex": {"driver": "codex", "enabled": True},
                "codex_missing": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex-missing"}},
                "codex_expired": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex-expired"}},
            }
        }))
        (self.qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("codex", account_id="main-id", windows=[{"id": "weekly", "percentRemaining": 65}])],
        }))
        (self.qdir / "profile-.codex-expired.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("codex", account_id="exp-id", status="auth_required",
                                  windows=[{"id": "weekly", "percentRemaining": 0}])],
        }))
        plan = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard")
        [w] = plan["workers"]
        self.assertEqual(w["quotaRemaining"], 65)
        self.assertNotIn("account", w)
        self.assertFalse(any("quota read failed" in n for n in plan["notes"]), plan["notes"])
        self.assertEqual(plan["unknownQuota"], [{
            "provider": "codex",
            "pool": "codex-pool",
            "candidateFor": ["implementer-hard"],
            "chosenFor": ["implementer-hard"],
            "reasons": [
                {"source": "quota-axi", "code": "source_failed", "detail": "exit code 1", "login": "codex_missing"},
                {"source": "quota-axi", "code": "sign_in_required", "detail": None, "login": "codex_expired"}],
            "action": "Plan again later. Sign in to codex again, then plan again.",
            "accounts": 3,
            "accountsRead": 1,
        }])

    def test_live_stale_or_unrecognized_extra_status_is_noted_without_quoting_it(self):
        self.settings.write_text(json.dumps({
            "providerInstances": {
                "codex": {"driver": "codex", "enabled": True},
                "codex_extra": {"driver": "codex", "enabled": True, "config": {"homePath": "~/.codex-extra"}},
            }
        }))
        window = {"id": "weekly", "percentRemaining": 90}
        (self.qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("codex", account_id="main-id", windows=[{"id": "weekly", "percentRemaining": 65}])],
        }))
        cases = [
            ("stale", {"status": "fresh", "stale": True}, "only an old number"),
            ("unavailable", {"status": "unavailable"}, "unavailable"),
            ("unrecognized", {"status": f"auth failed for {SECRET_EMAIL}"}, "unexpected status"),
            ("not_a_string", {"status": [SECRET_EMAIL]}, "unexpected status"),
        ]
        for label, state, detail in cases:
            with self.subTest(case=label):
                row = {**raw_row("codex", account_id="extra-id", windows=[window]), "state": state}
                (self.qdir / "profile-.codex-extra.json").write_text(json.dumps({"providers": [row]}))
                out = self.run_plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard")
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertNotIn(SECRET_EMAIL, out.stdout + out.stderr)
                plan = json.loads(out.stdout)
                self.assertEqual(plan["workers"][0]["quotaRemaining"], 65)
                self.assertFalse(any("quota read failed" in n for n in plan["notes"]), plan["notes"])
                self.assertEqual(plan["unknownQuota"], [{
                    "provider": "codex",
                    "pool": "codex-pool",
                    "candidateFor": ["implementer-hard"],
                    "chosenFor": ["implementer-hard"],
                    "reasons": [{"source": "quota-axi", "code": "source_failed", "detail": detail,
                                 "login": "codex_extra"}],
                    "action": "Plan again later.",
                    "accounts": 2,
                    "accountsRead": 1,
                }])

    def test_live_native_quota_axi_extra_lanes_never_shadow_t3_instance(self):
        self.settings.write_text(json.dumps({
            "providerInstances": {
                "claudeAgent": {"driver": "claudeAgent", "enabled": True},
                "claude_work": {"driver": "claudeAgent", "enabled": True, "config": {"homePath": "~/.claude-work"}},
            }
        }))
        (self.qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [
                raw_row("claude", account_id="main-id", windows=[{"id": "weekly", "percentRemaining": 20}],
                        extra={"accountKey": "default"}),
                raw_row("claude", account_id="work-id", windows=[{"id": "weekly", "percentRemaining": 90}],
                        extra={"accountKey": "profile:abc"}),
            ],
        }))
        (self.qdir / "profile-.claude-work.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("claude", account_id="work-id", windows=[{"id": "weekly", "percentRemaining": 70}])],
        }))
        plan = self.plan("--exclude-model", "gpt-6.2-sol", "implementer-hard")
        [w] = plan["workers"]
        self.assertEqual((w["model"], w["account"], w["quotaRemaining"]), ("claude-sonnet-5-6", "claude_work", 70))
        extra_calls = [c for c in self.calls() if "--profile-only" in c["argv"]]
        self.assertEqual(len(extra_calls), 1)
        self.assertEqual(extra_calls[0]["CLAUDE_CONFIG_DIR"], str(self.home / ".claude-work"))

    def test_live_disabled_instance_is_ignored(self):
        self.settings.write_text(json.dumps({
            "providerInstances": {
                "codex": {"driver": "codex", "enabled": True},
                "codex_off": {"driver": "codex", "enabled": False, "config": {"homePath": "~/.codex-off"}},
            }
        }))
        (self.qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("codex", windows=[{"id": "weekly", "percentRemaining": 50}])],
        }))
        plan = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard")
        self.assertNotIn("account", plan["workers"][0])
        self.assertEqual(len(self.calls()), 1)

    def test_live_missing_settings_file_uses_main_logins_with_note(self):
        missing = self.root / "nonexistent-settings.json"
        (self.qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("codex", windows=[{"id": "weekly", "percentRemaining": 55}])],
        }))
        plan = self.plan("--exclude-model", "claude-sonnet-5-6", "implementer-hard", settings=missing)
        self.assertEqual(plan["workers"][0]["quotaRemaining"], 55)
        self.assertIn(f"T3 settings not found at {missing}: only the main logins are used", plan["notes"])
        self.assertEqual(len(self.calls()), 1)

    def test_live_agy_instance_without_a_stored_login_is_explained_and_never_picked(self):
        self.settings.write_text(json.dumps({
            "providerInstances": {
                "agy_main": {"driver": "antigravity", "enabled": True},
                "agy_work": {"driver": "antigravity", "enabled": True, "config": {"homePath": "~/.gemini-work"}},
            }
        }))
        (self.qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("agy", windows=[{"id": "gemini_5h", "percentRemaining": 5}])],
        }))
        plan = self.plan("--exclude-model", "glm-5.3-flash", "scout")
        [w] = plan["workers"]
        self.assertNotIn("account", w)
        [entry] = plan["unknownQuota"]
        self.assertEqual({reason["login"]: reason["code"] for reason in entry["reasons"]},
                         {"agy_main": "login_not_found", "agy_work": "login_not_found"})

    def test_live_failing_quota_axi_gives_note_and_does_not_stop_plan(self):
        self.settings.write_text(json.dumps({"providerInstances": {"codex": {"driver": "codex", "enabled": True}}}))
        # No main.json -> fake_quota_axi exits 1.
        plan = self.plan("implementer-hard")
        [w] = plan["workers"]
        self.assertEqual(w["model"], "gpt-6.2-sol")
        self.assertIsNone(w["quotaRemaining"])
        self.assertIsNone(w["capacityCheck"])
        self.assertFalse(any("quota-axi failed" in n for n in plan["notes"]), plan["notes"])
        by_provider = {e["provider"]: e for e in plan["unknownQuota"]}
        self.assertEqual(by_provider, {
            "codex": {
                "provider": "codex",
                "candidateFor": ["implementer-hard"],
                "chosenFor": ["implementer-hard"],
                "reasons": [{"source": "quota-axi", "code": "source_failed", "detail": "exit code 1"}],
                "action": "Plan again later.",
            },
            "claude": {
                "provider": "claude",
                "candidateFor": ["implementer-hard"],
                "chosenFor": [],
                "reasons": [{"source": "quota-axi", "code": "source_failed", "detail": "exit code 1"}],
                "action": "Plan again later.",
            },
        })

    # --- Secrets ---

    def test_secrets_emails_account_ids_and_locators_never_reach_output(self):
        self.settings.write_text(json.dumps({
            "providerInstances": {
                "codex": {
                    "driver": "codex",
                    "enabled": True,
                    "apiKey": "SECRET-api-key-1",
                    "config": {"homePath": "~/.codex", "apiKey": "SECRET-cfg-key-1"},
                    "environment": [
                        {"name": "OPENAI_API_KEY", "value": "SECRET-env-openai"},
                        {"name": "CODEX_HOME", "value": "~/.codex"},
                    ],
                },
                "codex_2": {
                    "driver": "codex",
                    "enabled": True,
                    "apiKey": "SECRET-api-key-2",
                    "environment": [
                        {"name": "CODEX_HOME", "value": "~/.codex-2"},
                        {"name": "ANTHROPIC_API_KEY", "value": "SECRET-env-anthropic"},
                    ],
                },
            }
        }))
        (self.qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("codex", account_id=SECRET_ACCT_ID, email=SECRET_EMAIL,
                                  windows=[{"id": "weekly", "percentRemaining": 20}])],
        }))
        (self.qdir / "profile-.codex-2.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [raw_row("codex", account_id=SECRET_ACCT_ID_2, email=SECRET_EMAIL_2,
                                  windows=[{"id": "weekly", "percentRemaining": 80}])],
        }))

        forbidden = (
            "SECRET-",
            SECRET_EMAIL,
            SECRET_EMAIL_2,
            SECRET_ACCT_ID,
            SECRET_ACCT_ID_2,
            SECRET_LOCATOR,
            SECRET_ATTEMPT,
        )
        for fmt in ("json", "text"):
            out = self.run_plan("implementer-hard", fmt=fmt)
            self.assertEqual(out.returncode, 0, out.stderr)
            combined = out.stdout + out.stderr
            for marker in forbidden:
                self.assertNotIn(marker, combined, f"leaked {marker!r} in {fmt} output")


if __name__ == "__main__":
    unittest.main()
