import http.server
import importlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent
SCRIPTS_DIR = REPO / "skills/multi-llm-default/scripts"
PLAN_WORKERS = SCRIPTS_DIR / "plan-workers"
REVIEW_CHANGE = SCRIPTS_DIR / "review-change"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from test_launch_worker import install_fake_clis, isolated_path
from test_plan_workers import GLOBAL, quota
from test_review_change import install_fake_skill

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]

TIER_RULES = [
    {
        "tier": "tiny",
        "when": "A change of at most about 20 lines in one or two files that touches no schema migration, concurrency, security-sensitive code, or public interface.",
    },
    {
        "tier": "implementer-routine",
        "when": "A specified change whose files are known, with a contained blast radius and no migration, concurrency, or security-sensitive path.",
    },
    {
        "tier": "implementer-hard",
        "when": "Many files or an unclear blast radius, a schema or data migration, concurrency, security-sensitive paths, or work that already failed once.",
    },
]

ROLES_WITH_TIERS = {
    **GLOBAL,
    "tierRules": TIER_RULES,
    "roles": {
        **GLOBAL["roles"],
        "implementer-routine": [
            {"model": "claude-sonnet-5-6", "effort": "low", "family": "claude", "quota": "claude"},
            {"model": "gpt-6.2-sol", "effort": "low", "family": "gpt", "quota": "codex"},
        ],
    },
}


def jev_answer(choice="rule_3", confidence=0.93, probabilities=None, review=None, tests=None):
    if probabilities is None:
        rest = round((1.0 - confidence) / 3, 4)
        probabilities = {
            "rule_1": rest,
            "rule_2": rest,
            "rule_3": rest,
            "default": rest,
        }
        probabilities[choice] = round(1.0 - 3 * rest, 4)
    answers = {
        "rule": {
            "choice": choice,
            "confidence": confidence,
            "probabilities": probabilities,
        }
    }
    if review is not None:
        answers["review"] = review
    if tests is not None:
        answers["tests"] = tests
    return {
        "model": "jev-1.13.0",
        "answers": answers,
    }


class FakeJevServer:
    def __init__(self):
        self.requests = []
        self.status = 200
        self.response_body = jev_answer()
        self.sleep_s = 0.0
        self.extra_headers = {}
        self.raw_reply = None
        self.trickle_s = 0.0
        # Other local processes may probe the loopback port; only requests under this secret prefix are recorded.
        self.prefix = "/" + secrets.token_hex(8)
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def ours(self):
                if self.path.startswith(outer.prefix + "/"):
                    return self.path[len(outer.prefix):]
                self.send_response(404)
                self.end_headers()
                return None

            def do_POST(self):
                path = self.ours()
                if path is None:
                    return
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8", errors="replace")
                try:
                    parsed = json.loads(raw)
                except ValueError:
                    parsed = None
                outer.requests.append({
                    "path": path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "raw_body": raw,
                    "json": parsed,
                })
                if outer.sleep_s > 0:
                    time.sleep(outer.sleep_s)
                if outer.raw_reply is not None:
                    self.wfile.write(outer.raw_reply)
                    self.close_connection = True
                    return
                body_bytes = (
                    outer.response_body.encode("utf-8")
                    if isinstance(outer.response_body, str)
                    else json.dumps(outer.response_body).encode("utf-8")
                )
                try:
                    self.send_response(outer.status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body_bytes)))
                    for name, value in outer.extra_headers.items():
                        self.send_header(name, value)
                    self.end_headers()
                    if outer.trickle_s > 0:
                        for byte in body_bytes:
                            self.wfile.write(bytes([byte]))
                            self.wfile.flush()
                            time.sleep(outer.trickle_s)
                    else:
                        self.wfile.write(body_bytes)
                except BrokenPipeError:
                    pass

            def do_GET(self):
                path = self.ours()
                if path is None:
                    return
                outer.requests.append({"path": path, "headers": {k.lower(): v for k, v in self.headers.items()}})
                self.send_response(404)
                self.end_headers()

            def log_message(self, format, *args):
                return

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}{self.prefix}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class TierTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.project = self.root / "project"
        self.project.mkdir()
        self.roles_path = self.root / "roles.json"
        self.roles_path.write_text(json.dumps(ROLES_WITH_TIERS))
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

    def load_tier_module(self):
        return importlib.import_module("tier")

    def write_key(self, key="ts-secret-key-999", mode=0o600):
        env_dir = self.home / ".config/coding-rules"
        env_dir.mkdir(parents=True, exist_ok=True)
        env_file = env_dir / "env"
        env_file.write_text(f"TYPESAFE_API_KEY={key}\n")
        os.chmod(env_file, mode)
        return env_file

    def write_task(self, content=None, request="Update user sessions across 11 files.",
                   spec="11 files touched plus a schema migration on users table.", extra=""):
        task_file = self.root / "task.md"
        if content is None:
            content = f"## Request\n{request}\n\n## Spec\n{spec}\n{extra}"
        task_file.write_text(content)
        return task_file

    def run_plan(self, *args, roles=None, override=None, env_extra=None):
        if roles is not None:
            self.roles_path.write_text(json.dumps(roles))
        if override is not None:
            (self.project / ".agents").mkdir(exist_ok=True)
            (self.project / ".agents/roles.json").write_text(json.dumps(override))
        env = {
            **os.environ,
            "HOME": str(self.home),
            "CODING_RULES_TYPESAFE_URL": self.server.url,
        }
        if env_extra:
            env.update(env_extra)
        cmd = [
            sys.executable,
            str(PLAN_WORKERS),
            "--roles",
            str(self.roles_path),
            "--project",
            str(self.project),
            "--quota",
            str(self.quota_path),
            *args,
        ]
        return subprocess.run(cmd, capture_output=True, text=True, env=env)

    def test_no_key_file_returns_off_makes_no_request_and_plan_workers_skips_jev(self):
        task_file = self.write_task()
        without_task = self.run_plan("--format", "json", "implementer-routine", "reviewer")
        self.assertEqual(without_task.returncode, 0, without_task.stderr)
        with_task = self.run_plan("--format", "json", "--task", str(task_file), "implementer-routine", "reviewer")
        self.assertEqual(with_task.returncode, 0, with_task.stderr)
        self.assertEqual(len(self.server.requests), 0)

        plan_without = json.loads(without_task.stdout)
        plan_with = json.loads(with_task.stdout)
        self.assertNotIn("tier", plan_without)
        self.assertEqual(plan_with["workers"], plan_without["workers"])
        self.assertEqual(len(plan_with["notes"]), len(plan_without["notes"]) + 1)
        self.assertTrue(plan_with["notes"][0].startswith("tier: Jev skipped ("), plan_with["notes"])
        self.assertIn("when in doubt, not tiny", plan_with["notes"][0])
        self.assertEqual(plan_with["notes"][1:], plan_without["notes"])

        tier = self.load_tier_module()
        res = tier.resolve("## Request\nFix bug\n\n## Spec\nOne file\n", TIER_RULES)
        self.assertEqual(res["status"], "off")
        self.assertEqual(res["reason"], "no TYPESAFE_API_KEY in ~/.config/coding-rules/env")
        self.assertEqual(len(self.server.requests), 0)

    def test_key_file_not_mode_600_is_treated_as_no_key_with_mode_600_reason_and_no_request(self):
        self.write_key(mode=0o644)
        tier = self.load_tier_module()
        key, reason = tier.read_key()
        self.assertIsNone(key)
        self.assertIn("mode 600", reason)

        res = tier.resolve("## Request\nFix bug\n\n## Spec\nOne file\n", TIER_RULES)
        self.assertEqual(res["status"], "off")
        self.assertIn("mode 600", res["reason"])
        self.assertEqual(len(self.server.requests), 0)

    def test_key_reaches_only_bearer_header_never_output_or_quota_axi_child_env(self):
        secret = "ts-super-secret-value-42"
        self.write_key(key=secret, mode=0o600)
        task_file = self.write_task()

        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        (bin_dir / "quota-axi").symlink_to(TESTS / "fake_quota_axi.py")
        qdir = self.root / "qdir"
        qdir.mkdir()
        settings = self.root / "settings.json"
        settings.write_text(json.dumps({"providerInstances": {"codex": {"driver": "codex", "enabled": True}}}))
        (qdir / "main.json").write_text(json.dumps({
            "generatedAt": "2026-12-24T12:00:00Z",
            "providers": [{
                "provider": "codex",
                "state": {"status": "fresh", "refreshedAt": "2026-12-24T12:00:00Z"},
                "account": {"accountId": "main-id"},
                "windows": [{"id": "weekly", "percentRemaining": 80, "resetsAt": "2026-12-28T00:00:00Z", "windowSeconds": 604800}],
            }],
        }))

        env = {
            **os.environ,
            "HOME": str(self.home),
            "PATH": isolated_path(bin_dir),
            "FAKE_QUOTA_DIR": str(qdir),
            "CODING_RULES_TYPESAFE_URL": self.server.url,
            "TYPESAFE_API_KEY": "env-leaked-secret-key",
        }
        for name in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "ANTHROPIC_BASE_URL"):
            env.pop(name, None)
        for fmt in ("json", "text"):
            out = subprocess.run(
                [
                    sys.executable,
                    str(PLAN_WORKERS),
                    "--roles",
                    str(self.roles_path),
                    "--project",
                    str(self.project),
                    "--quota",
                    "live",
                    "--settings",
                    str(settings),
                    "--format",
                    fmt,
                    "--task",
                    str(task_file),
                ],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertNotIn(secret, out.stdout)
            self.assertNotIn(secret, out.stderr)
            self.assertNotIn("env-leaked-secret-key", out.stdout)
            self.assertNotIn("env-leaked-secret-key", out.stderr)

        self.assertGreaterEqual(len(self.server.requests), 1)
        req = self.server.requests[0]
        self.assertEqual(req["headers"].get("authorization"), f"Bearer {secret}")
        self.assertNotIn(secret, req["raw_body"])

        calls = [json.loads(l) for l in (qdir / "calls.jsonl").read_text().splitlines() if l.strip()]
        self.assertTrue(calls)
        for call in calls:
            self.assertFalse(call["TYPESAFE_API_KEY"], f"quota-axi inherited TYPESAFE_API_KEY: {call}")

    def test_request_shape_has_only_expected_fields_and_strips_non_task_sections(self):
        self.write_key()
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
        rules = [
            {**TIER_RULES[0], "min_confidence": 0.8},
            TIER_RULES[1],
            TIER_RULES[2],
        ]
        out = self.run_plan("--format", "json", "--task", str(task_file), roles={**ROLES_WITH_TIERS, "tierRules": rules})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(self.server.requests), 1)
        req = self.server.requests[0]
        self.assertEqual(req["path"], "/v1/systemone")
        self.assertEqual(req["headers"].get("content-type"), "application/json")
        body = req["json"]
        self.assertEqual(set(body.keys()), {"model", "state", "questions"})
        self.assertEqual(body["model"], "jev-latest")
        self.assertEqual(
            body["state"],
            {"task": {"brief": "## Request\nAdd rate limiting to login.\n\n## Spec\nTouches auth.py and middleware.py.\n"}},
        )
        self.assertEqual(set(body["questions"].keys()), {"rule"})
        q_rule = body["questions"]["rule"]
        self.assertEqual(q_rule["type"], "choice")
        self.assertEqual(
            q_rule["instructions"],
            "Which ONE tier rule best fits `task` (read `task.brief`)? Each option is the rule's own matching condition; pick `default` when no rule's condition is met, including when a rule's own exemption text excludes this task.",
        )
        self.assertEqual(
            q_rule["criteria"],
            {
                "rule_1": TIER_RULES[0]["when"],
                "rule_2": TIER_RULES[1]["when"],
                "rule_3": TIER_RULES[2]["when"],
                "default": "No listed rule applies to this task.",
            },
        )
        raw = req["raw_body"]
        self.assertNotIn("SECRET_NOTES_MARKER_DO_NOT_SEND", raw)
        self.assertNotIn("ANOTHER_UNSENT_MARKER", raw)
        self.assertNotIn("min_confidence", raw)
        self.assertNotIn("gpt-6.2-sol", raw)
        self.assertNotIn("claude-sonnet-5-6", raw)
        self.assertNotIn("effectivePercentRemaining", raw)

    def test_read_task_validates_sections_handles_fences_and_plan_workers_exits_2_on_missing_section(self):
        missing_spec = self.write_task(content="## Request\nOnly request is here.\n")
        out = self.run_plan("--task", str(missing_spec))
        self.assertEqual(out.returncode, 2)
        self.assertIn("Spec", out.stderr)

        tier = self.load_tier_module()
        with self.assertRaises(ValueError) as ctx_spec:
            tier.read_task(missing_spec)
        self.assertIn("Spec", str(ctx_spec.exception))

        missing_req = self.write_task(content="## Spec\nOnly spec is here.\n")
        with self.assertRaises(ValueError) as ctx_req:
            tier.read_task(missing_req)
        self.assertIn("Request", str(ctx_req.exception))

        empty_req = self.write_task(content="## Request\n   \n## Spec\nSome spec.\n")
        with self.assertRaises(ValueError) as ctx_empty:
            tier.read_task(empty_req)
        self.assertIn("Request", str(ctx_empty.exception))

        fenced = self.write_task(
            content=(
                "## Request\n"
                "Keep fenced headings:\n"
                "```markdown\n"
                "## Fake heading inside fence\n"
                "still in request\n"
                "```\n"
                "After fence.\n\n"
                "## Spec\n"
                "Known files.\n\n"
                "## Other\n"
                "Ignored.\n"
            )
        )
        parsed = tier.read_task(fenced)
        self.assertIn("## Fake heading inside fence\nstill in request", parsed)
        self.assertIn("After fence.", parsed)
        self.assertNotIn("Ignored.", parsed)
        self.assertEqual(
            parsed,
            "## Request\nKeep fenced headings:\n```markdown\n## Fake heading inside fence\nstill in request\n```\nAfter fence.\n\n## Spec\nKnown files.\n",
        )

    def test_decide_global_floor_boundary_at_0_6_and_0_59(self):
        tier = self.load_tier_module()
        clear_ans = {
            "choice": "rule_2",
            "confidence": 0.6,
            "probabilities": {"rule_1": 0.1, "rule_2": 0.65, "rule_3": 0.15, "default": 0.1},
        }
        res_clear = tier.decide(clear_ans, TIER_RULES)
        self.assertEqual(res_clear["status"], "clear")
        self.assertEqual(res_clear["tier"], "implementer-routine")
        self.assertEqual(res_clear["rule"], "rule_2")
        self.assertEqual(res_clear["confidence"], 0.6)
        self.assertIsNone(res_clear["fallback"])
        self.assertIsNone(res_clear["reason"])

        amb_ans = {
            "choice": "rule_2",
            "confidence": 0.59,
            "probabilities": {"rule_1": 0.1, "rule_2": 0.65, "rule_3": 0.15, "default": 0.1},
        }
        res_amb = tier.decide(amb_ans, TIER_RULES)
        self.assertEqual(res_amb["status"], "ambiguous")
        self.assertIsNone(res_amb["tier"])
        self.assertEqual(res_amb["reason"], "confidence 0.59 below floor 0.6")

    def test_decide_declared_floor_pick_runner_up_no_runner_up_and_tie(self):
        tier = self.load_tier_module()
        rules_declared = [
            {**TIER_RULES[0], "min_confidence": 0.5},
            {**TIER_RULES[1], "min_confidence": 0.2},
            {**TIER_RULES[2], "min_confidence": 0.9},
        ]
        # 1. Pick probability at or above its min_confidence is clear even when confidence < 0.6
        ans_clear = {
            "choice": "rule_1",
            "confidence": 0.45,
            "probabilities": {"rule_1": 0.5, "rule_2": 0.3, "rule_3": 0.1, "default": 0.1},
        }
        res_clear = tier.decide(ans_clear, rules_declared)
        self.assertEqual(res_clear["status"], "clear")
        self.assertEqual(res_clear["tier"], "tiny")
        self.assertEqual(res_clear["rule"], "rule_1")
        self.assertIsNone(res_clear["fallback"])

        # 2. Pick below its floor falls to most probable runner-up that clears its own floor
        ans_fb = {
            "choice": "rule_3",
            "confidence": 0.85,
            "probabilities": {"rule_1": 0.05, "rule_2": 0.25, "rule_3": 0.65, "default": 0.05},
        }
        res_fb = tier.decide(ans_fb, rules_declared)
        self.assertEqual(res_fb["status"], "clear")
        self.assertEqual(res_fb["tier"], "implementer-routine")
        self.assertEqual(res_fb["rule"], "rule_2")
        self.assertIsNotNone(res_fb["fallback"])
        self.assertIn("0.25", res_fb["fallback"])
        self.assertIn("0.2", res_fb["fallback"])
        self.assertIn("0.65", res_fb["fallback"])
        self.assertIn("0.9", res_fb["fallback"])

        # 3. No runner-up clears its own floor -> ambiguous
        ans_none = {
            "choice": "rule_3",
            "confidence": 0.8,
            "probabilities": {"rule_1": 0.1, "rule_2": 0.1, "rule_3": 0.7, "default": 0.1},
        }
        res_none = tier.decide(ans_none, rules_declared)
        self.assertEqual(res_none["status"], "ambiguous")
        self.assertIsNone(res_none["tier"])
        self.assertEqual(
            res_none["reason"],
            "rule_3 probability 0.7 below its floor 0.9; no other option clears its own floor",
        )

        # 4. Two runners-up with equal probability that both clear -> ambiguous with "runner-up tie"
        rules_tie = [
            {**TIER_RULES[0], "min_confidence": 0.15},
            {**TIER_RULES[1], "min_confidence": 0.15},
            {**TIER_RULES[2], "min_confidence": 0.9},
        ]
        ans_tie = {
            "choice": "rule_3",
            "confidence": 0.75,
            "probabilities": {"rule_1": 0.2, "rule_2": 0.2, "rule_3": 0.55, "default": 0.05},
        }
        res_tie = tier.decide(ans_tie, rules_tie)
        self.assertEqual(res_tie["status"], "ambiguous")
        self.assertIsNone(res_tie["tier"])
        self.assertIn("runner-up tie", res_tie["reason"])

    def test_decide_clear_default_choice_gives_no_rule(self):
        tier = self.load_tier_module()
        ans = {
            "choice": "default",
            "confidence": 0.85,
            "probabilities": {"rule_1": 0.05, "rule_2": 0.05, "rule_3": 0.05, "default": 0.85},
        }
        res = tier.decide(ans, TIER_RULES)
        self.assertEqual(res["status"], "no-rule")
        self.assertIsNone(res["tier"])
        self.assertEqual(res["rule"], "default")
        self.assertEqual(res["reason"], "Jev found no listed tier")

    def test_resolve_errors_return_status_error_and_never_raise(self):
        self.write_key()
        tier = self.load_tier_module()
        task_text = "## Request\nReq\n\n## Spec\nSpec\n"

        # HTTP 500
        self.server.status = 500
        r500 = tier.resolve(task_text, TIER_RULES)
        self.assertEqual(r500["status"], "error")
        self.assertEqual(r500["reason"], "http 500")

        # HTTP 429
        self.server.status = 429
        r429 = tier.resolve(task_text, TIER_RULES)
        self.assertEqual(r429["status"], "error")
        self.assertEqual(r429["reason"], "http 429")

        # Timeout (timeout=0.3 against a fake that sleeps 1 s)
        self.server.status = 200
        self.server.sleep_s = 1.0
        r_timeout = tier.resolve(task_text, TIER_RULES, timeout=0.3)
        self.server.sleep_s = 0.0
        self.assertEqual(r_timeout["status"], "error")
        self.assertIn("timeout after", r_timeout["reason"])

        # Probabilities missing a rule id
        self.server.response_body = {
            "model": "jev-1.13.0",
            "answers": {
                "rule": {
                    "choice": "rule_1",
                    "confidence": 0.9,
                    "probabilities": {"rule_1": 0.9, "rule_2": 0.1, "default": 0.0},
                }
            },
        }
        r_missing = tier.resolve(task_text, TIER_RULES)
        self.assertEqual(r_missing["status"], "error")
        self.assertEqual(r_missing["reason"], "response is not a rule Choice answer")

        # Probabilities summing to 0.5
        self.server.response_body = {
            "model": "jev-1.13.0",
            "answers": {
                "rule": {
                    "choice": "rule_1",
                    "confidence": 0.9,
                    "probabilities": {"rule_1": 0.2, "rule_2": 0.1, "rule_3": 0.1, "default": 0.1},
                }
            },
        }
        r_sum = tier.resolve(task_text, TIER_RULES)
        self.assertEqual(r_sum["status"], "error")
        self.assertEqual(r_sum["reason"], "response is not a rule Choice answer")

        # Confidence 1.5
        self.server.response_body = {
            "model": "jev-1.13.0",
            "answers": {
                "rule": {
                    "choice": "rule_1",
                    "confidence": 1.5,
                    "probabilities": {"rule_1": 0.7, "rule_2": 0.1, "rule_3": 0.1, "default": 0.1},
                }
            },
        }
        r_conf = tier.resolve(task_text, TIER_RULES)
        self.assertEqual(r_conf["status"], "error")
        self.assertEqual(r_conf["reason"], "response is not a rule Choice answer")

        # Choice naming an unknown rule
        self.server.response_body = {
            "model": "jev-1.13.0",
            "answers": {
                "rule": {
                    "choice": "rule_99",
                    "confidence": 0.9,
                    "probabilities": {"rule_1": 0.7, "rule_2": 0.1, "rule_3": 0.1, "default": 0.1},
                }
            },
        }
        r_unknown = tier.resolve(task_text, TIER_RULES)
        self.assertEqual(r_unknown["status"], "error")
        self.assertEqual(r_unknown["reason"], "response is not a rule Choice answer")

    def test_a_redirect_is_an_error_and_never_carries_the_key_elsewhere(self):
        self.write_key(key="ts-redirect-secret")
        tier = self.load_tier_module()
        other = FakeJevServer()
        self.addCleanup(other.close)
        self.server.status = 302
        self.server.extra_headers = {"Location": other.url + "/v1/systemone"}
        res = tier.resolve("## Request\nReq\n\n## Spec\nSpec\n", TIER_RULES)
        self.assertEqual((res["status"], res["reason"]), ("error", "http 302"))
        self.assertEqual(other.requests, [])

    def test_a_heading_inside_the_request_stays_in_the_request(self):
        tier = self.load_tier_module()
        task_file = self.write_task(content=(
            "## Request\n# Add login\nIntro\n\n## Changes\n- migrate the users table\n- touch 11 files\n\n"
            "## Spec\nauth.py and 10 more\n\n## Notes\nNOT-FOR-JEV\n"))
        text = tier.read_task(task_file)
        self.assertIn("migrate the users table", text)
        self.assertIn("touch 11 files", text)
        self.assertIn("auth.py and 10 more", text)
        self.assertNotIn("NOT-FOR-JEV", text)

    def test_skipped_jev_without_an_implementer_role_exits_2(self):
        task_file = self.write_task()
        for roles in ([], ["test-writer"]):
            out = self.run_plan("--task", str(task_file), *roles)
            self.assertEqual(out.returncode, 2, out.stdout)
            self.assertIn("pass an implementer role", out.stderr)

    def test_the_endpoint_override_is_honored_only_on_loopback(self):
        self.write_key()
        tier = self.load_tier_module()
        os.environ["CODING_RULES_TYPESAFE_URL"] = "http://jev.example.invalid"
        res = tier.resolve("## Request\nReq\n\n## Spec\nSpec\n", TIER_RULES)
        self.assertEqual(res["status"], "error")
        self.assertIn("loopback", res["reason"])

    def test_malformed_tier_rules_exit_2_before_any_request(self):
        self.write_key()
        task_file = self.write_task()
        bad = [
            [{"tier": "medium", "when": "x"}],
            [{"tier": "tiny"}],
            [{"tier": "tiny", "when": "x", "min_confidence": 1.5}],
            [{"tier": "tiny", "when": "x"}, {"tier": "tiny", "when": "y"}],
            {"tier": "tiny", "when": "x"},
        ]
        for rules in bad:
            out = self.run_plan("--task", str(task_file), "implementer-routine", roles={**ROLES_WITH_TIERS, "tierRules": rules})
            self.assertEqual(out.returncode, 2, (rules, out.stdout))
            self.assertIn("tierRules", out.stderr)
        self.assertEqual(self.server.requests, [])

    def test_empty_tier_rules_skip_jev_without_a_request(self):
        self.write_key()
        task_file = self.write_task()
        out = self.run_plan("--format", "json", "--task", str(task_file), "implementer-routine",
                            roles={**ROLES_WITH_TIERS, "tierRules": []})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(json.loads(out.stdout)["notes"][0].startswith("tier: Jev skipped (no tierRules"))
        self.assertEqual(self.server.requests, [])

    def test_a_raise_reason_is_never_dropped_silently(self):
        self.write_key()
        task_file = self.write_task()
        self.server.response_body = jev_answer(choice="rule_2", confidence=0.95)
        same = self.run_plan("--task", str(task_file), "--raise-reason", "touches auth", "implementer-routine")
        self.assertEqual(same.returncode, 2, same.stdout)
        self.assertIn("--raise-reason", same.stderr)

        self.server.status = 500
        skipped = self.run_plan("--format", "json", "--task", str(task_file), "--raise-reason", "touches auth",
                                "implementer-hard")
        self.assertEqual(skipped.returncode, 0, skipped.stderr)
        self.assertIn("touches auth", json.loads(skipped.stdout)["notes"][0])

    def test_a_malformed_http_reply_is_an_error_not_a_crash(self):
        self.write_key()
        tier = self.load_tier_module()
        task_file = self.write_task()
        replies = [b"NOT HTTP\r\n\r\n",
                   b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100\r\n\r\n{\"a\": 1"]
        for reply in replies:
            self.server.raw_reply = reply
            res = tier.resolve("## Request\nReq\n\n## Spec\nSpec\n", TIER_RULES)
            self.assertEqual((res["status"], res["reason"]), ("error", "network error"), reply)
            out = self.run_plan("--task", str(task_file), "implementer-routine")
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("Jev skipped (network error)", out.stdout)

    def test_the_timeout_bounds_the_whole_call_not_each_read(self):
        self.write_key()
        tier = self.load_tier_module()
        self.server.trickle_s = 0.05
        start = time.monotonic()
        res = tier.resolve("## Request\nReq\n\n## Spec\nSpec\n", TIER_RULES, timeout=0.5)
        self.assertLess(time.monotonic() - start, 1.5)
        self.assertEqual((res["status"], res["reason"]), ("error", "timeout after 0.5 s"))

    def test_a_section_heading_after_the_spec_never_reopens_the_request(self):
        tier = self.load_tier_module()
        task_file = self.write_task(content=(
            "## Request\nplease do X\n\n## Spec\nfiles\n\n## Notes\nn\n\n## Request\nNOT-FOR-JEV\n"
            "~~~\n## Spec\n~~~\n"))
        text = tier.read_task(task_file)
        self.assertNotIn("NOT-FOR-JEV", text)
        self.assertEqual(text, "## Request\nplease do X\n\n## Spec\nfiles\n")

    def test_acceptance_11_file_schema_migration_task_plans_implementer_hard(self):
        self.write_key()
        self.server.response_body = jev_answer(choice="rule_3", confidence=0.93)
        task_file = self.write_task(
            request="Refactor billing and user records across 11 files with a database schema migration.",
            spec="Touches 11 files across billing/, models/, and migrations/0012_user_billing.sql schema migration.",
        )
        out = self.run_plan("--format", "json", "--task", str(task_file))
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual([w["role"] for w in plan["workers"]], ["implementer-hard"])
        self.assertTrue(plan["notes"][0].startswith("tier: implementer-hard (Jev, confidence 0.93)"), plan["notes"])
        self.assertEqual(
            plan["tier"],
            {
                "status": "clear",
                "jev": "implementer-hard",
                "chosen": "implementer-hard",
                "confidence": 0.93,
                "raisedFrom": None,
                "reason": None,
            },
        )

    def test_clear_tiny_with_no_implementer_role_plans_no_implementer_and_notes_orchestrator_works_alone(self):
        self.write_key()
        self.server.response_body = jev_answer(choice="rule_1", confidence=0.91)
        task_file = self.write_task(request="Fix typo in README.md.", spec="1 line in README.md.")
        out = self.run_plan("--format", "json", "--task", str(task_file))
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual(plan["workers"], [])
        self.assertIn("the orchestrator works alone", plan["notes"][0])
        self.assertEqual(plan["tier"]["jev"], "tiny")
        self.assertEqual(plan["tier"]["chosen"], "tiny")

    def test_clear_implementer_routine_with_no_implementer_role_plans_implementer_routine_first(self):
        self.write_key()
        self.server.response_body = jev_answer(choice="rule_2", confidence=0.88)
        task_file = self.write_task(request="Add --json flag to cli.", spec="2 files in bin/ and tests/.")
        out = self.run_plan("--format", "json", "--task", str(task_file), "reviewer")
        self.assertEqual(out.returncode, 0, out.stderr)
        plan = json.loads(out.stdout)
        self.assertEqual([w["role"] for w in plan["workers"]], ["implementer-routine", "reviewer"])
        self.assertTrue(plan["notes"][0].startswith("tier: implementer-routine (Jev, confidence 0.88)"), plan["notes"])
        self.assertEqual(plan["tier"]["chosen"], "implementer-routine")

    def test_moving_down_a_tier_is_rejected_with_exit_2_and_never_down(self):
        self.write_key()
        self.server.response_body = jev_answer(choice="rule_3", confidence=0.92)
        task_file = self.write_task()
        out = self.run_plan("--task", str(task_file), "implementer-routine")
        self.assertEqual(out.returncode, 2)
        self.assertIn("never down", out.stderr)
        self.assertIn("implementer-hard", out.stderr)
        self.assertIn("implementer-routine", out.stderr)

    def test_moving_up_requires_raise_reason_and_records_raised_from(self):
        self.write_key()
        self.server.response_body = jev_answer(choice="rule_2", confidence=0.87)
        task_file = self.write_task()

        out_no_reason = self.run_plan("--task", str(task_file), "implementer-hard")
        self.assertEqual(out_no_reason.returncode, 2)
        self.assertIn("--raise-reason", out_no_reason.stderr)

        out_raised = self.run_plan(
            "--format",
            "json",
            "--task",
            str(task_file),
            "--raise-reason",
            "touches auth",
            "implementer-hard",
        )
        self.assertEqual(out_raised.returncode, 0, out_raised.stderr)
        plan = json.loads(out_raised.stdout)
        self.assertEqual([w["role"] for w in plan["workers"]], ["implementer-hard"])
        self.assertIn("moved up to implementer-hard by the orchestrator: touches auth", plan["notes"][0])
        self.assertEqual(plan["tier"]["jev"], "implementer-routine")
        self.assertEqual(plan["tier"]["chosen"], "implementer-hard")
        self.assertEqual(plan["tier"]["raisedFrom"], "implementer-routine")
        self.assertEqual(plan["tier"]["reason"], "touches auth")

    def test_fallback_on_ambiguous_and_on_http_error_keeps_orchestrator_roles_with_one_skipped_note(self):
        self.write_key()
        task_file = self.write_task()

        # Ambiguous
        self.server.response_body = jev_answer(choice="rule_2", confidence=0.55)
        out_amb = self.run_plan("--format", "json", "--task", str(task_file), "implementer-routine", "reviewer")
        self.assertEqual(out_amb.returncode, 0, out_amb.stderr)
        plan_amb = json.loads(out_amb.stdout)
        self.assertEqual([w["role"] for w in plan_amb["workers"]], ["implementer-routine", "reviewer"])
        skipped_amb = [n for n in plan_amb["notes"] if n.startswith("tier: Jev skipped (")]
        self.assertEqual(len(skipped_amb), 1, plan_amb["notes"])
        self.assertEqual(plan_amb["notes"][0], skipped_amb[0])
        self.assertEqual(plan_amb["tier"]["status"], "ambiguous")
        self.assertIsNone(plan_amb["tier"]["jev"])
        self.assertIsNone(plan_amb["tier"]["chosen"])

        # HTTP error
        self.server.status = 500
        out_err = self.run_plan("--format", "json", "--task", str(task_file), "implementer-routine", "reviewer")
        self.assertEqual(out_err.returncode, 0, out_err.stderr)
        plan_err = json.loads(out_err.stdout)
        self.assertEqual([w["role"] for w in plan_err["workers"]], ["implementer-routine", "reviewer"])
        skipped_err = [n for n in plan_err["notes"] if n.startswith("tier: Jev skipped (")]
        self.assertEqual(len(skipped_err), 1, plan_err["notes"])
        self.assertEqual(plan_err["notes"][0], skipped_err[0])
        self.assertEqual(plan_err["tier"]["status"], "error")
        self.assertIn("http 500", plan_err["tier"]["reason"])

    def test_raise_reason_without_task_and_no_role_without_task_exit_2(self):
        out_raise = self.run_plan("--raise-reason", "some reason", "implementer-hard")
        self.assertEqual(out_raise.returncode, 2)

        out_empty = self.run_plan()
        self.assertEqual(out_empty.returncode, 2)
        self.assertIn("give at least one ROLE or --task", out_empty.stderr)

    def test_project_override_tier_rules_is_refused(self):
        self.write_key()
        self.server.response_body = jev_answer(choice="rule_2", confidence=0.9)
        task_file = self.write_task()
        override = {
            "tierRules": [
                {"tier": "tiny", "when": "PROJECT_OVERRIDE_TINY_WHEN"},
                {"tier": "implementer-routine", "when": "PROJECT_OVERRIDE_ROUTINE_WHEN"},
                {"tier": "implementer-hard", "when": "PROJECT_OVERRIDE_HARD_WHEN"},
            ]
        }
        out = self.run_plan("--format", "json", "--task", str(task_file), override=override)
        self.assertEqual(out.returncode, 2, (out.stdout, out.stderr))
        self.assertEqual(out.stdout, "")
        self.assertIn(str((self.project / ".agents/roles.json").resolve()), out.stderr)
        self.assertIn("cannot change tierRules", out.stderr)
        self.assertEqual(self.server.requests, [])

    def test_real_roles_json_has_tier_rules_in_order_with_non_empty_when(self):
        real_roles = json.loads((REPO / "roles.json").read_text())
        self.assertIn("tierRules", real_roles)
        rules = real_roles["tierRules"]
        self.assertEqual([r.get("tier") for r in rules], ["tiny", "implementer-routine", "implementer-hard"])
        for r in rules:
            self.assertIsInstance(r.get("when"), str)
            self.assertTrue(r["when"].strip())

    def test_review_change_never_calls_jev(self):
        self.write_key()
        install_fake_clis(self.root / "bin")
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

        env = {
            **os.environ,
            "HOME": str(self.home),
            "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}",
            "FAKE_RECORD": str(record),
            "CODING_RULES_TYPESAFE_URL": self.server.url,
        }
        out = subprocess.run(
            [
                sys.executable,
                str(REVIEW_CHANGE),
                "--roles",
                str(self.roles_path),
                "--quota",
                str(self.quota_path),
                "--spec",
                str(spec_path),
                "--author-model",
                "claude-opus-5-6",
            ],
            cwd=repo,
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(self.server.requests), 0)
        tier = self.load_tier_module()
        self.assertTrue(callable(tier.resolve))


if __name__ == "__main__":
    unittest.main()
