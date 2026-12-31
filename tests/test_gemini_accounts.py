"""Gemini workers on T3's Antigravity accounts: plan-workers, launch-worker and review-change run as commands, with
fakes on the PATH, a temporary home folder and temporary T3 settings."""
import hashlib
import json
import os
import signal
import stat
import subprocess
import sys
import time
import unittest
from pathlib import Path

from test_launch_worker import SCRIPT as LAUNCH_SCRIPT, install_fake_clis
from test_quota import raw_row
from test_review_change import GIT, SCRIPT as REVIEW_SCRIPT, install_fake_skill
from test_t3_quota import EMAIL, SIGN_IN, WEEKLY_RESET, T3Harness, failed, running, t3_row, window

LOGIN = "antigravity-oauth-token"
NAMES = ("antigravity", "antigravity_2", "antigravity_3")
NOT_FOUND = {"source": "T3", "code": "login_not_found", "detail": None}
SIGN_IN_AGAIN = "Sign in to that account again in T3, then plan again."
TERMINAL = "agy terminal login"


def content(name):
    """A stored login: not text, and with a marker for the token and the email."""
    return f"SECRET-token-{name} {EMAIL}\n".encode() + b"\xff\x00"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def snapshot(*folders):
    """Type, mode, mtime and content or link target of everything below the folders, links not followed."""
    found = {}
    for top in folders:
        for path in [Path(top), *Path(top).rglob("*")]:
            info = path.lstat()
            detail = (os.readlink(path) if path.is_symlink() else path.read_bytes() if path.is_file() else None)
            # A folder's mtime changes with its entries, which are in the snapshot themselves.
            found[str(path)] = info.st_mode, None if stat.S_ISDIR(info.st_mode) else info.st_mtime_ns, detail
    return found


def wait_for(condition, seconds=15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = condition()
        if found:
            return found
        time.sleep(0.02)
    raise AssertionError("waited in vain")


class GeminiHarness(T3Harness):
    def setUp(self):
        super().setUp()
        self.homes = self.home / ".local/state/coding-rules/agy-homes"
        self.accounts(*NAMES)
        self.axi(raw_row("agy", windows=[{"id": "gemini_weekly", "percentRemaining": 99}]))

    def accounts(self, *names, stored=None):
        self.instances({name: {"driver": "antigravity"} for name in names})
        for name in names if stored is None else stored:
            self.store(name)

    def folder(self, name):
        return self.settings.parent / "providers/antigravity" / digest(name.encode()) / "antigravity-acp"

    def store(self, name, data=None):
        self.folder(name).mkdir(parents=True, exist_ok=True)
        path = self.folder(name) / LOGIN
        path.write_bytes(content(name) if data is None else data)
        path.chmod(0o600)
        return path

    def real_home(self):
        """A home folder as on a real machine, with the terminal's own login."""
        for folder in (".agents/skills", ".config/gh", ".gemini/skills", ".gemini/config/skills",
                       ".gemini/antigravity-cli", "Documents/deep/er"):
            (self.home / folder).mkdir(parents=True)
        for name in (".config/gh/hosts.yml", ".gemini/settings.json", ".gemini/config/c.json",
                     ".gemini/skills/s.md", "Documents/deep/er/file", "coding-rules-AGENTS.md"):
            (self.home / name).write_text(f"real {name}\n")
        (self.home / ".gitconfig").write_text("[user]\n")
        (self.home / ".gemini/AGENTS.md").symlink_to(self.home / "coding-rules-AGENTS.md")
        (self.home / "broken").symlink_to(self.root / "nowhere")
        (self.home / "linked").symlink_to(self.home / "Documents")
        (self.home / ".gemini/antigravity-cli" / LOGIN).write_bytes(content("terminal"))

    def left(self):
        """Every path in the private folder, and no login copy among them."""
        found = sorted(str(p.relative_to(self.homes)) for p in self.homes.rglob("*")) if self.homes.is_dir() else []
        for path in found:
            entry = self.homes / path
            if entry.is_file() and not entry.is_symlink():
                self.assertNotIn(b"SECRET-token", entry.read_bytes(), path)
        return found


class GeminiPlanTests(GeminiHarness):
    def scout(self, *args, **kwargs):
        plan = self.plan("--exclude-model", "glm-5.3-flash", *args, "scout", **kwargs)
        return (plan["workers"][0] if plan["workers"] else None), plan

    def axi_login(self, name, row):
        (self.qdir / f"login-{digest(content(name))[:12]}.json").write_text(json.dumps({"providers": [row]}))

    def test_instances_are_one_pool_and_excluding_one_starts_on_the_next(self):
        self.t3(*(t3_row("antigravity", name, window("gemini-weekly", left), email=f"{name}@example.com")
                  for name, left in zip(NAMES, (30, 80, 50))))
        excluded = []
        for name, left in (("antigravity_2", 80), ("antigravity_3", 50), ("antigravity", 30)):
            worker, plan = self.scout(*excluded)
            self.assertEqual((worker["account"], worker["t3Instance"], worker["quotaRemaining"]), (name, name, left))
            self.assertEqual((worker["route"], plan["unknownQuota"]), ("agy", []))
            self.assertNotIn("login", worker)
            excluded += ["--exclude-account", name]
        # Excluded accounts do not bring in the terminal's login, and nothing was left to ask quota-axi.
        worker, plan = self.scout(*excluded)
        self.assertIsNone(worker)
        self.assertNotIn(TERMINAL, json.dumps(plan))
        self.assertFalse([call for call in self.calls() if "agy" in call["argv"][1]])
        self.assertFalse(self.homes.exists())

    def test_quota_axi_reads_only_the_accounts_t3_does_not_cover_in_a_private_home(self):
        self.real_home()
        before = snapshot(self.settings.parent / "providers", self.home / ".gemini")
        self.t3(t3_row("antigravity", "antigravity", window("gemini-weekly", 30)),
                t3_row("antigravity", "antigravity_2", window("gemini-weekly", 90), checked_at="2026-12-24T09:00:00Z"))
        for name, left in (("antigravity_2", 60), ("antigravity_3", 70)):
            self.axi_login(name, raw_row("agy", account_id=name,
                                         windows=[{"id": "gemini_weekly", "percentRemaining": left,
                                                   "resetsAt": WEEKLY_RESET}]))
        # As agy does when quota-axi asks it: files of its own, and a new login.
        self.extra_env["FAKE_AXI_DO"] = (
            "(home_folder / 'made').mkdir(); (home_folder / 'made/file').write_text('x')\n"
            "login.with_suffix('.new').write_text('SECRET-token-new'); login.with_suffix('.new').replace(login)\n")
        worker, _ = self.scout()
        self.assertEqual((worker["account"], worker["quotaRemaining"]), ("antigravity_3", 70))
        self.assertEqual(self.scout("--exclude-account", "antigravity_3")[0]["quotaRemaining"], 60)
        calls = [call for call in self.calls() if "agy" in call["argv"][1]][:2]
        self.assertEqual([call["login"] for call in calls],
                         [digest(content(name))[:12] for name in ("antigravity_2", "antigravity_3")])
        for call in calls:
            self.assertEqual(call["argv"], ["--provider", "agy", "--full", "--json"])
            self.assertEqual((call["homeMode"], call["loginMode"]), ("0o700", "0o600"))
            self.assertEqual(Path(call["HOME"]).parent, self.homes)
        self.assertEqual(self.left(), [])
        self.assertEqual(snapshot(self.settings.parent / "providers", self.home / ".gemini"), before)

    def test_account_unknown_in_both_sources_gives_both_reasons(self):
        self.accounts("antigravity")
        sign_in = raw_row("agy", status="auth_required")
        self.axi_login("antigravity", sign_in)
        self.t3()
        [entry] = self.scout()[1]["unknownQuota"]
        self.assertEqual((entry["account"], entry["chosenFor"], entry["reasons"], entry["action"]), (
            "antigravity", ["scout"],
            [{"source": "T3", "code": "login_not_matched", "detail": "antigravity"}, SIGN_IN],
            "Check the account antigravity in T3, then plan again."))
        self.t3_prints("garbage")
        [entry] = self.scout()[1]["unknownQuota"]
        self.assertEqual((entry["reasons"], entry["action"]),
                         ([failed("T3", "unexpected output"), SIGN_IN], SIGN_IN_AGAIN))
        # The account may work all the same, so it does not bring in the terminal's login.
        self.assertNotIn(TERMINAL, json.dumps(entry))

    def test_unusable_stored_login_is_never_planned_and_says_why(self):
        other = self.root / "elsewhere"
        other.write_bytes(content("elsewhere"))

        def linked():
            (self.folder("antigravity") / LOGIN).symlink_to(other)

        def linked_folder():
            self.folder("antigravity").rmdir()
            self.folder("antigravity").symlink_to(self.folder("antigravity_2"))

        def unified():
            self.store("antigravity")
            (self.folder("antigravity") / f"{LOGIN}-unified-session").touch()

        cases = {"missing": lambda: None, "linked": linked, "unified": unified,
                 "a_folder": lambda: (self.folder("antigravity") / LOGIN).mkdir(),
                 "a_pipe": lambda: os.mkfifo(self.folder("antigravity") / LOGIN),
                 "linked_folder": linked_folder}
        self.accounts("antigravity", "antigravity_2", stored=["antigravity_2"])
        self.t3(t3_row("antigravity", "antigravity", window("gemini-weekly", 95)),
                t3_row("antigravity", "antigravity_2", window("gemini-weekly", 40), plan="other"))
        for label, prepare in cases.items():
            with self.subTest(case=label):
                folder = self.folder("antigravity")
                folder.mkdir(parents=True, exist_ok=True)
                for entry in folder.iterdir():
                    entry.rmdir() if entry.is_dir() and not entry.is_symlink() else entry.unlink()
                prepare()
                worker, plan = self.scout()
                self.assertEqual((worker["account"], worker["quotaRemaining"]), ("antigravity_2", 40))
                self.assertEqual(plan["unknownQuota"], [{
                    "provider": "agy", "pool": "agy-pool", "candidateFor": ["scout"], "chosenFor": ["scout"],
                    "reasons": [{**NOT_FOUND, "login": "antigravity"}], "action": SIGN_IN_AGAIN,
                    "accounts": 2, "accountsRead": 1}])
        text = self.plan("scout", fmt="text")
        self.assertIn("): 1 of 2 accounts could not be read; antigravity: T3's stored login for this account was not "
                      f"found. {SIGN_IN_AGAIN}\n", text)
        # A usable account that is excluded or spent keeps the terminal's login out.
        self.assertIsNone(self.scout("--exclude-account", "antigravity_2")[0])
        self.t3(t3_row("antigravity", "antigravity_2", window("gemini-weekly", 0)))
        worker, plan = self.scout()
        self.assertIsNone(worker)
        self.assertNotIn(TERMINAL, json.dumps(plan))

    def test_terminal_login_only_without_a_usable_account(self):
        self.accounts(*NAMES, stored=[])
        for name in NAMES:
            (self.folder(name) / LOGIN).unlink()
        self.t3(*(t3_row("antigravity", name, window("gemini-weekly", 95)) for name in NAMES))
        worker, plan = self.scout()
        self.assertEqual((worker["login"], worker["quotaRemaining"]), (TERMINAL, 99))
        self.assertNotIn("account", worker)
        self.assertNotIn("t3Instance", worker)
        [entry] = plan["unknownQuota"]
        self.assertEqual((entry["reasons"], entry["accounts"], entry["accountsRead"]),
                         ([{**NOT_FOUND, "login": name} for name in NAMES], 4, 1))
        [call] = self.calls()
        self.assertEqual(call["HOME"], str(self.home))
        text = self.plan("--exclude-model", "glm-5.3-flash", "scout", fmt="text")
        self.assertIn("via agy, agy-pool, agy terminal login  (quota 99%", text)

        self.axi(raw_row("agy", status="auth_required"))
        text = self.plan("--exclude-model", "glm-5.3-flash", "scout", fmt="text")
        self.assertIn("    agy-pool (chosen: scout): 4 of 4 accounts could not be read; agy terminal login: quota-axi: "
                      "sign-in required; antigravity: ", text)
        self.assertIn(f". Run `agy login`, then plan again. {SIGN_IN_AGAIN}\n", text)

    def test_terminal_login_without_t3(self):
        self.settings.unlink()
        (self.bin / "t3").unlink()
        worker, plan = self.scout()
        self.assertEqual((worker["login"], worker["quotaRemaining"], plan["unknownQuota"]), (TERMINAL, 99, []))

    def test_switched_off_account_is_no_candidate(self):
        self.instances({"antigravity": {"driver": "antigravity", "enabled": False},
                        "antigravity_2": {"driver": "antigravity", "enabled": True}})
        self.t3(*(t3_row("antigravity", name, window("gemini-weekly", left), plan=name)
                  for name, left in (("antigravity", 90), ("antigravity_2", 40))))
        self.assertEqual(self.scout()[0]["account"], "antigravity_2")
        self.assertIsNone(self.scout("--exclude-account", "antigravity_2")[0])

    def test_two_instances_with_the_same_login_are_one_account(self):
        self.accounts("antigravity", "antigravity_2")
        self.t3(*(t3_row("antigravity", name, window("gemini-weekly", 80)) for name in NAMES[:2]))
        worker, plan = self.scout()
        self.assertEqual(worker["account"], "antigravity")
        self.assertIn("antigravity_2: same login as antigravity, merged", plan["notes"])

    def test_signal_during_a_quota_read_removes_the_private_home(self):
        self.accounts("antigravity")
        self.t3()
        roles = self.root / "roles.json"
        roles.write_text(json.dumps(self.base_table()))
        self.extra_env["FAKE_AXI_DO"] = "import time; (qdir / 'reading').touch(); time.sleep(60)"
        for number in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=number):
                process = subprocess.Popen(
                    [sys.executable, "-c", RESTORE_SIGNALS, str(LAUNCH_SCRIPT.parent / "plan-workers"), "--roles",
                     str(roles), "--project", str(self.project), "--settings", str(self.settings), "scout"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.env())
                wait_for((self.qdir / "reading").exists)
                self.assertEqual(len(list(self.homes.iterdir())), 1)
                process.send_signal(number)
                process.communicate(timeout=20)
                self.assertEqual(process.returncode, 128 + number)
                self.assertEqual(self.left(), [])
                (self.qdir / "reading").unlink()


# A test runner started in the background can ignore these signals, and its children inherit that.
RESTORE_SIGNALS = ("import os, signal, sys; "
                   "[signal.signal(n, signal.SIG_DFL) for n in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)]; "
                   "os.execv(sys.executable, [sys.executable, *sys.argv[1:]])")


class GeminiLaunchTests(GeminiHarness):
    def setUp(self):
        super().setUp()
        self.real_home()
        install_fake_clis(self.bin)
        self.work = self.root / "work"
        self.work.mkdir()
        self.brief = self.root / "brief.md"
        self.brief.write_text("--mode is a word here\nGoal: review it\n")
        self.originals = self.originals_now()

    def tearDown(self):
        # No test may change T3's stored logins or anything in the real home folder.
        self.assertEqual(self.originals_now(), self.originals)
        super().tearDown()

    def originals_now(self):
        state = str(self.home / ".local")
        found = snapshot(self.settings.parent / "providers", self.home)
        return {path: entry for path, entry in found.items() if not path.startswith(state)}

    def start(self, account="antigravity_2", *args, record="record", role="scout", **env):
        folder = self.root / record
        folder.mkdir(exist_ok=True)
        (folder / "agy.json").unlink(missing_ok=True)
        process = subprocess.Popen(
            [sys.executable, "-c", RESTORE_SIGNALS, str(LAUNCH_SCRIPT), "--route", "agy", "--model", "gemini-3.8-flash",
             "--effort", "low", "--role", role, *(["--account", account] if account else []), "--settings",
             str(self.settings), "--brief", str(self.brief), "--cwd", str(self.work), "--out",
             str(self.root / f"out-{record}"), *args],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=self.env({"FAKE_RECORD": str(folder), **env}))
        self.addCleanup(process.kill)  # when a test fails while it runs
        return process

    def launch(self, *args, **kwargs):
        process = self.start(*args, **kwargs)
        stdout, stderr = process.communicate(timeout=60)
        return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)

    def started(self, record="record"):
        path = self.root / record / "agy.json"
        return json.loads(path.read_text()) if path.is_file() else None

    # --- What agy receives ---

    def test_worker_gets_the_planned_login_in_a_private_home(self):
        out = self.launch(AGY_ADC_AUTH="1", GEMINI_API_KEY="SECRET-key")
        self.assertEqual((out.returncode, out.stdout.strip()), (0, "REPORT from agy: no findings"), out.stderr)
        seen = self.started()
        self.assertEqual(seen["argv"], ["--model", "gemini-3.8-flash-low", "--mode", "plan",
                                        f"-p={self.brief.read_text()}"])
        self.assertEqual((Path(seen["cwd"]), seen["stdin"]), (self.work, "/dev/null"))
        self.assertEqual((Path(seen["HOME"]).parent, seen["homeMode"]), (self.homes, "0o700"))
        self.assertEqual(stat.S_IMODE(self.homes.stat().st_mode), 0o700)
        own = seen["home"].pop(".gemini")
        self.assertEqual(own[:2], ["folder", "0o700"])
        self.assertEqual({name: (kind, target) for name, (kind, _, target) in seen["home"].items()},
                         {path.name: ("link", str(path)) for path in self.home.iterdir() if path.name != ".gemini"})
        cli = seen["gemini"].pop("antigravity-cli")
        self.assertEqual(cli[:2], ["folder", "0o700"])
        self.assertEqual({name: (kind, target) for name, (kind, _, target) in seen["gemini"].items()},
                         {name: ("link", str(self.home / ".gemini" / name))
                          for name in ("AGENTS.md", "skills", "config")})
        self.assertEqual(seen["cli"], {LOGIN: ["file", "0o600", digest(content("antigravity_2"))]})
        self.assertEqual(seen["loginVariables"], [])
        self.assertEqual(self.left(), [])

    def test_links_only_to_what_exists(self):
        (self.home / ".gemini/AGENTS.md").unlink()
        (self.home / ".gemini/skills/s.md").unlink()
        (self.home / ".gemini/skills").rmdir()
        self.originals = self.originals_now()
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual(sorted(self.started()["gemini"]), ["antigravity-cli", "config"])

    def test_every_role_gets_the_brief_as_the_value_of_p(self):
        for role in ("scout", "reviewer", "test-writer", "implementer-routine", "implementer-hard"):
            for account in ("antigravity", None):
                with self.subTest(role=role, account=account):
                    self.assertEqual(self.launch(account, role=role).returncode, 0)
                    read_only = role in ("scout", "reviewer")
                    self.assertEqual(self.started()["argv"][2:], [
                        *(["--mode", "plan"] if read_only else ["--dangerously-skip-permissions"]),
                        f"-p={self.brief.read_text()}"])

    def test_without_an_account_the_terminal_login_is_used_as_it_is(self):
        self.assertEqual(self.launch(None).returncode, 0)
        self.assertEqual(self.started()["HOME"], str(self.home))
        self.assertEqual(self.left(), [])

    def test_worker_on_an_account_follows_the_terminals_agy_settings(self):
        settings = self.home / ".gemini/antigravity-cli/settings.json"
        settings.write_text('{"toolPermission": "SECRET-setting"}')
        self.originals = self.originals_now()
        for role in ("scout", "implementer-hard"):
            with self.subTest(role=role):
                out = self.launch(role=role)
                self.assertEqual(out.returncode, 0, out.stderr)
                argv = self.started()["argv"]
                self.assertEqual(argv[-3:], ["--settings", str(settings), f"-p={self.brief.read_text()}"])
                self.assertNotIn("SECRET-setting", json.dumps(self.started()) + out.stdout + out.stderr)
        # On the terminal's own login agy reads them itself.
        self.assertEqual(self.launch(None).returncode, 0)
        self.assertNotIn("--settings", self.started()["argv"])

    def test_empty_report_is_a_failure(self):
        out = self.launch(FAKE_SILENT="1")
        self.assertEqual((out.returncode, out.stdout), (1, ""))
        self.assertIn("ended without a report; log: ", out.stderr)
        self.assertEqual(self.launch(FAKE_SILENT="1", FAKE_EXIT="3").returncode, 3)

    # --- The login copy is removed ---

    def test_copy_is_removed_after_an_error_and_a_timeout(self):
        out = self.launch(FAKE_EXIT="3")
        self.assertEqual(out.returncode, 3)
        self.assertEqual(self.left(), [])
        out = self.launch("antigravity", "--timeout", "2", FAKE_SLEEP="60")
        self.assertEqual(out.returncode, 124)
        self.assertIn("timed out", out.stderr)
        self.assertEqual(self.left(), [])

    CHILDREN = """
import subprocess, time
code = ("import pathlib, time\\nlogin = pathlib.Path.home() / '.gemini/antigravity-cli/antigravity-oauth-token'\\n"
        "for _ in range(3000):\\n    login.parent.mkdir(parents=True, exist_ok=True)\\n"
        "    login.write_text('SECRET-token-late')\\n    time.sleep(0.01)")
record["children"] = [subprocess.Popen([sys.executable, "-c", code], start_new_session=own).pid
                      for own in (False, True)]
"""

    def assert_stopped(self, pids):
        for pid in pids:
            self.assertFalse(running(pid))

    def test_children_are_stopped_before_the_copy_is_removed(self):
        # They keep writing a login, so one that outlives the removal leaves a copy.
        # Outside Linux, one that left the group of a worker that has ended is not found (ADR 0018).
        found = self.CHILDREN if sys.platform == "linux" else self.CHILDREN.replace("(False, True)", "(False,)")
        for label, args, env, code, children in (
                ("timeout", ("--timeout", "2"), {"FAKE_SLEEP": "60"}, 124, self.CHILDREN), ("success", (), {}, 0, found)):
            with self.subTest(case=label):
                out = self.launch("antigravity", *args, FAKE_DO=children, **env)
                self.assertEqual(out.returncode, code, out.stderr)
                self.assert_stopped(self.started()["children"])
                time.sleep(0.1)
                self.assertEqual(self.left(), [])

    def test_signals_stop_the_worker_and_remove_the_copy(self):
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=number):
                process = self.start(FAKE_SLEEP="60", FAKE_DO=self.CHILDREN)
                seen = wait_for(self.started)
                process.send_signal(number)
                process.communicate(timeout=20)
                self.assertEqual(process.returncode, 128 + number)
                self.assert_stopped(seen["children"])
                self.assertEqual(self.left(), [])

    def test_two_accounts_at_once_each_on_its_own_login(self):
        runs = {name: self.start(name, record=name, FAKE_SLEEP="60") for name in NAMES[:2]}
        seen = {name: wait_for(lambda name=name: self.started(name)) for name in runs}
        for name, process in runs.items():
            self.assertIsNone(process.poll())
            self.assertEqual(seen[name]["cli"], {LOGIN: ["file", "0o600", digest(content(name))]})
        runs["antigravity"].terminate()
        runs["antigravity"].communicate(timeout=20)
        [home] = self.homes.iterdir()
        self.assertEqual(str(home), seen["antigravity_2"]["HOME"])
        self.assertEqual((home / ".gemini/antigravity-cli" / LOGIN).read_bytes(), content("antigravity_2"))
        runs["antigravity_2"].terminate()
        runs["antigravity_2"].communicate(timeout=20)
        self.assertEqual(self.left(), [])

    def test_parallel_runs_on_one_account_and_the_leftovers_of_a_killed_one(self):
        env = {"FAKE_SLEEP": "60", "FAKE_DO": "record['pid'] = os.getpid(); (home / 'mine').write_text('kept')"}
        runs = {name: self.start(record=name, **env) for name in ("killed", "going")}
        seen = {name: wait_for(lambda name=name: self.started(name)) for name in runs}
        self.assertNotEqual(seen["killed"]["HOME"], seen["going"]["HOME"])
        copies = {name: Path(seen[name]["HOME"]) / ".gemini/antigravity-cli" / LOGIN for name in runs}

        runs["killed"].kill()
        runs["killed"].communicate(timeout=20)
        # The worker outlives its launcher here, so its run is still going.
        self.assertEqual(self.launch().returncode, 0)
        self.assertTrue(copies["killed"].is_file())
        os.kill(seen["killed"]["pid"], signal.SIGKILL)
        wait_for(lambda: not running(seen["killed"]["pid"]))
        self.assertTrue(copies["killed"].is_file())
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual([path.name for path in Path(seen["killed"]["HOME"]).iterdir()], ["mine"])
        self.assertEqual(copies["going"].read_bytes(), content("antigravity_2"))
        self.assertTrue((Path(seen["going"]["HOME"]) / "Documents/deep/er/file").is_file())

        runs["going"].terminate()
        runs["going"].communicate(timeout=20)
        self.assertEqual({path.name for path in self.homes.rglob("*") if path.parent != self.homes}, {"mine"})
        self.left()

    def test_what_is_found_in_the_private_folder_is_not_trusted(self):
        self.homes.mkdir(parents=True, mode=0o700)
        (self.homes / "run-linked").symlink_to(self.home)
        (self.homes / "run-file").write_text("x")
        (self.homes / "other").mkdir()
        (self.homes / "other/file").write_text("x")
        # A leftover whose own folder is a link into the real home, and one that is not private inside.
        (self.homes / "run-gemini").mkdir()
        (self.homes / "run-gemini/.gemini").symlink_to(self.home / ".gemini")
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual(self.left(), ["other", "other/file", "run-file", "run-linked"])

    def test_worker_that_changes_its_home_loses_only_our_entries(self):
        cases = {
            "rewrites_login": ("p = home / '.gemini/antigravity-cli/antigravity-oauth-token'\n"
                               "p.with_name(p.name + '.tmp').write_text('SECRET-token-new')\n"
                               "p.with_name(p.name + '.tmp2').write_text('SECRET-token-half')\n"
                               "p.with_name(p.name + '.tmp').replace(p)", []),
            "read_only_folder": ("(home / '.gemini/antigravity-cli/state').mkdir()\n"
                                 "(home / '.gemini/antigravity-cli/state/f').write_text('x')\n"
                                 "(home / '.gemini/antigravity-cli/state').chmod(0o500)\n"
                                 "(home / '.gemini/antigravity-cli').chmod(0o500); home.chmod(0o500)", []),
            "own_files": ("(home / 'notes.txt').write_text('x'); (home / 'sub').mkdir()\n"
                          "(home / 'sub/link').symlink_to(home / 'Documents')", ["notes.txt", "sub", "sub/link"]),
            "folder_for_link": ("(home / 'Documents').unlink(); (home / 'Documents').mkdir()\n"
                                "(home / 'Documents/new').write_text('x')", ["Documents", "Documents/new"]),
            "file_for_link": ("(home / '.gitconfig').unlink(); (home / '.gitconfig').write_text('x')", [".gitconfig"]),
            "other_link": ("(home / 'other').symlink_to(home.parents[4] / 'Documents')", ["other"]),
            "links_in_gemini": ("real = Path(os.readlink(home / 'Documents'))\n"
                                "(home / '.gemini/more').symlink_to(real)\n"
                                "(home / '.gemini/antigravity-cli/more').symlink_to(real.parent)", []),
            "gemini_is_a_link": ("(home / '.gemini').rename(home / 'moved')\n"
                                 "(home / '.gemini').symlink_to("
                                 "Path(os.readlink(home / 'Documents')).parent / '.gemini')",
                                 ["moved", "moved/AGENTS.md", "moved/antigravity-cli", "moved/config", "moved/skills"]),
            "cli_is_a_link": ("(home / '.gemini/antigravity-cli').rename(home / 'moved')\n"
                              "(home / '.gemini/antigravity-cli').symlink_to("
                              "Path(os.readlink(home / 'Documents')).parent / '.gemini/antigravity-cli')", ["moved"]),
            "login_is_a_link": ("p = home / '.gemini/antigravity-cli/antigravity-oauth-token'; p.unlink()\n"
                                "p.symlink_to(Path(os.readlink(home / 'Documents')).parent / "
                                "'.gemini/antigravity-cli' / p.name)", []),
            "home_is_a_link": ("away = home.with_name('away'); home.rename(away)\n"
                               "home.symlink_to(os.path.dirname(os.readlink(away / 'Documents')))", None),
        }
        for label, (code, stays) in cases.items():
            with self.subTest(case=label):
                out = self.launch(FAKE_DO=code)
                self.assertEqual(out.returncode, 0, out.stderr)
                left = self.left()
                if stays is None:
                    home = Path(self.started()["HOME"])
                    self.assertEqual(left, ["away", home.name])
                    home.unlink()
                    (self.homes / "away").rmdir()
                    continue
                home = Path(self.started()["HOME"])
                self.assertEqual(left, [home.name, *(f"{home.name}/{name}" for name in stays)] if stays else [])
                (self.assertIn if stays else self.assertNotIn)(str(home), out.stderr)
                self.assertEqual(self.originals_now(), self.originals)
                for name in reversed(left):
                    path = self.homes / name
                    path.rmdir() if path.is_dir() and not path.is_symlink() else path.unlink()

    # --- Refused ---

    def test_unusable_login_refuses_with_exit_4_and_starts_nothing(self):
        path = self.folder("antigravity_2") / LOGIN
        other = self.root / "elsewhere"
        cases = {"missing": lambda: None, "linked": lambda: path.symlink_to(other), "a_folder": path.mkdir,
                 "unified": lambda: (path.write_bytes(b"x"), path.with_name(f"{LOGIN}-unified-session").touch())}
        other.write_bytes(content("elsewhere"))
        for label, prepare in cases.items():
            with self.subTest(case=label):
                path.rmdir() if path.is_dir() and not path.is_symlink() else path.unlink(missing_ok=True)
                prepare()
                self.originals = self.originals_now()
                out = self.launch()
                self.assertEqual(out.returncode, 4, out.stderr)
                self.assertIn("account antigravity_2 refused: T3's stored login for this account was not found",
                              out.stderr)
                self.assertIsNone(self.started())
                self.assertEqual(self.left(), [])

    def test_private_folder_that_others_can_read_is_refused(self):
        self.homes.mkdir(parents=True)
        self.homes.chmod(0o755)
        out = self.launch()
        self.assertEqual(out.returncode, 4)
        self.assertIn("antigravity_2 refused: ", out.stderr)
        self.homes.rmdir()
        self.homes.symlink_to(self.work)
        self.assertEqual(self.launch().returncode, 4)
        self.assertEqual((self.started(), list(self.work.iterdir())), (None, []))

    def test_agy_that_is_not_installed_makes_no_copy(self):
        (self.bin / "agy").unlink()
        out = self.launch()
        self.assertEqual(out.returncode, 2)
        self.assertIn("agy is not installed", out.stderr)
        self.assertEqual(self.left(), [])

    # --- review-change ---

    def test_review_runs_on_a_gemini_account_and_no_secret_shows(self):
        install_fake_skill(self.home)
        self.originals = self.originals_now()
        spec = self.root / "spec.md"
        spec.write_text("# Spec\nChange x to 2.\n")
        repo = self.root / "repo"
        subprocess.run([*GIT, "init", "-q", str(repo)], check=True)
        (repo / "app.py").write_text("x = 1\n")
        subprocess.run([*GIT, "-C", str(repo), "commit", "-q", "--allow-empty", "-m", "init"], check=True)
        table = self.base_table()
        table["roles"]["reviewer"] = [
            {"model": "gemini-3.8-flash", "effort": "low", "family": "gemini", "quota": "agy"}]
        roles = self.root / "roles.json"
        roles.write_text(json.dumps(table))
        (self.root / "record").mkdir()
        self.t3(t3_row("antigravity", "antigravity_3", window("gemini-weekly", 80)))
        for name in ("antigravity", "antigravity_2"):
            (self.qdir / f"login-{digest(content(name))[:12]}.json").write_text(
                json.dumps({"providers": [raw_row("agy", status="auth_required")]}))
        (self.qdir / f"login-{digest(content('antigravity'))[:12]}.stderr").write_text(f"SECRET {EMAIL}\n")

        def review(*args, **env):
            return subprocess.Popen(
                [sys.executable, "-c", RESTORE_SIGNALS, str(REVIEW_SCRIPT), "--roles", str(roles), "--settings",
                 str(self.settings), "--spec", str(spec), "--author-model", "claude-sonnet-5-6", *args],
                cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                env=self.env({"FAKE_RECORD": str(self.root / "record"), **env}))

        process = review()
        texts = [*process.communicate(timeout=60)]
        self.assertEqual(process.returncode, 0, texts)
        self.assertIn("via agy, agy-pool, account antigravity_3 (quota 80%)", texts[0])
        self.assertIn("REPORT from agy: no findings", texts[0])
        seen = self.started()
        self.assertEqual(seen["cli"][LOGIN][2], digest(content("antigravity_3")))
        texts += [json.dumps(seen["argv"]), *(json.dumps(call["argv"]) for call in self.calls() + self.t3_calls())]
        texts += [path.read_text() for path in (repo / ".git/multi-llm").rglob("*") if path.is_file()]
        for fmt in ("json", "text"):
            out = self.run_plan("scout", "reviewer", fmt=fmt, roles=table)
            texts += [out.stdout, out.stderr]
        for text in texts:
            for marker in ("SECRET", "@example.com"):
                self.assertNotIn(marker, text)
        self.assertEqual(self.left(), [])

        # A signal to review-change alone also stops the reviewer and removes its login.
        for number in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=number):
                (self.root / "record/agy.json").unlink()
                process = review(FAKE_SLEEP="60")
                wait_for(self.started)
                process.send_signal(number)
                process.communicate(timeout=20)
                self.assertEqual(process.returncode, 128 + number)
                self.assertEqual(self.left(), [])


if __name__ == "__main__":
    unittest.main()
