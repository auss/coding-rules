import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FRONTEND = REPO / "frontend"
SOURCES = FRONTEND / "overlay" / "apps" / "web" / "src"
LOGIC = SOURCES / "components" / "cooking" / "cooking.logic.ts"
ROUTE = SOURCES / "routes" / "_chat.cooking.tsx"
HARNESS = Path(__file__).resolve().parent / "cooking_harness.mjs"
MIN_NODE = (22, 18)

NOW = datetime(2026, 5, 20, 12, 0, tzinfo=timezone.utc)
NOW_MS = int(NOW.timestamp() * 1000)
HOME = "env-home"
ALL = {"text": "", "source": None}
READY = [{"source": source, "environmentId": HOME, "state": "ready"} for source in ("workflow", "thread")]


def require_node(node_bin="node"):
    """Verify Node >= 22.18 is available (needed for native TypeScript type stripping)."""
    needed = f"Node {MIN_NODE[0]}.{MIN_NODE[1]} or later is required to run the Cooking page tests"
    try:
        proc = subprocess.run([node_bin, "--version"], capture_output=True, text=True, check=False)
    except FileNotFoundError:
        raise AssertionError(f"{needed}, but {node_bin!r} was not found on PATH.")
    found = re.match(r"^v(\d+)\.(\d+)\.", proc.stdout)
    if proc.returncode != 0 or not found or (int(found[1]), int(found[2])) < MIN_NODE:
        raise AssertionError(f"{needed}, but {node_bin!r} --version gave {proc.stdout.strip()!r}.")


def call(name, *arguments):
    proc = subprocess.run(
        ["node", "--no-warnings", str(HARNESS), str(LOGIC), name],
        input=json.dumps(arguments),
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if proc.returncode != 0:
        raise AssertionError(f"{name} failed: {proc.stderr}")
    return json.loads(proc.stdout)


def ago(minutes):
    return (NOW - timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def run(run_id, status, **more):
    fields = {
        "runId": run_id,
        "workflow": "bake",
        "about": "",
        "title": f"Title {run_id}",
        "status": status,
        "resumesAt": None,
        "parentRunId": None,
        "startedAt": ago(60),
        "updatedAt": ago(10),
        "endedAt": None,
    }
    return {**fields, **more}


def question(run_id, minutes, **more):
    return {"runId": run_id, "name": "scope", "request": {"title": "Which one?"}, "askedAt": ago(minutes), **more}


def thread(thread_id, status, *, run_status="completed", ended=None, requested=None, snoozed=False, child=False, **shell):
    fields = {
        "environmentId": HOME,
        "id": thread_id,
        "title": f"Title {thread_id}",
        "updatedAt": ago(5),
        "archivedAt": None,
        "deletedAt": None,
        "settledOverride": None,
        "latestRun": {
            "status": run_status,
            "requestedAt": ago(90),
            "startedAt": ago(90),
            "completedAt": None if ended is None else ago(ended),
        },
        "runtime": None,
    }
    return {
        "shell": {**fields, **shell},
        "project": "saffron",
        "status": status,
        "requestedAt": None if requested is None else ago(requested),
        "snoozed": snoozed,
        "underParent": child,
    }


def rows(runs=(), questions=(), threads=()):
    workflows = [{"environmentId": HOME, "runs": list(runs), "questions": list(questions)}]
    return call("cookingRows", {"now": NOW_MS, "workflows": workflows, "threads": list(threads)})


def placed(found):
    """(group, item, status) of each row, in the order of the page."""
    return [(row["group"], row["key"].rsplit(":", 1)[1].rsplit("/", 1)[-1], row["status"]) for row in found]


def view(found, reports=READY, **changed):
    return call("cookingView", found, reports, {**ALL, **changed})


def shown(result):
    return {group["group"]: [row["title"] for row in group["rows"]] for group in result["groups"]}


def empty(result):
    return {group["group"]: group["empty"] for group in result["groups"]}


class CookingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require_node()


class WorkflowRunTests(CookingTests):
    def test_runs_that_need_the_owner(self):
        found = rows(
            runs=[
                run("asks", "waiting"),
                run("asks-while-running", "running"),
                run("stuck", "paused", updatedAt=ago(30)),
            ],
            questions=[question("asks", 50), question("asks", 40, name="later"), question("asks-while-running", 20)],
        )
        self.assertEqual(
            placed(found),
            [
                ("needsYou", "asks", "question"),
                ("needsYou", "stuck", "paused"),
                ("needsYou", "asks-while-running", "question"),
            ],
        )
        self.assertEqual([row["since"] for row in found], [ago(50), ago(30), ago(20)])

    def test_runs_in_progress(self):
        found = rows(
            runs=[
                run("works", "running", startedAt=ago(1)),
                run("waits", "waiting", startedAt=ago(2)),
                run("resumes", "paused", startedAt=ago(3), resumesAt=ago(-60)),
            ]
        )
        self.assertEqual(
            placed(found),
            [("running", "works", "working"), ("running", "waits", "waiting"), ("running", "resumes", "resuming")],
        )

    def test_runs_that_ended_in_the_last_day(self):
        found = rows(
            runs=[
                run("done", "completed", endedAt=ago(1)),
                run("stopped", "stopped", endedAt=ago(2)),
                run("skipped", "skipped", endedAt=ago(3)),
                run("cancelled", "cancelled", endedAt=ago(24 * 60)),
                run("too-old", "completed", endedAt=ago(24 * 60 + 1)),
            ]
        )
        self.assertEqual(
            placed(found),
            [
                ("recent", "done", "done"),
                ("recent", "stopped", "stopped"),
                ("recent", "skipped", "skipped"),
                ("recent", "cancelled", "cancelled"),
            ],
        )

    def test_a_child_run_shows_only_when_it_needs_the_owner(self):
        found = rows(
            runs=[
                run("child-works", "running", parentRunId="parent"),
                run("child-resumes", "paused", parentRunId="parent", resumesAt=ago(-60)),
                run("child-done", "completed", parentRunId="parent", endedAt=ago(1)),
                run("child-asks", "waiting", parentRunId="parent"),
                run("child-stuck", "paused", parentRunId="parent"),
            ],
            questions=[question("child-asks", 20)],
        )
        self.assertEqual(
            placed(found), [("needsYou", "child-asks", "question"), ("needsYou", "child-stuck", "paused")]
        )

    def test_a_question_shows_when_the_list_left_its_run_out(self):
        self.assertEqual(
            rows(questions=[question("unlisted", 15)]),
            [
                {
                    "group": "needsYou",
                    "status": "question",
                    "since": ago(15),
                    "key": "workflow:env-home:unlisted",
                    "source": "workflow",
                    "environmentId": "env-home",
                    "title": "Which one?",
                    "place": "",
                    "target": {"kind": "workflow", "runId": "unlisted"},
                }
            ],
        )


class ThreadTests(CookingTests):
    def test_threads_that_need_the_owner(self):
        found = rows(
            threads=[
                thread("approval", "approval", requested=50),
                thread("input", "input", requested=40),
                thread("action", "action", ended=30),
                thread("guest", "request", ended=25),
                thread("failed", "failed", run_status="failed", ended=20),
                thread("limited", "limited", run_status="failed", ended=15),
                # T3 calls a failure ready once it was looked at.
                thread("failed-and-seen", "ready", run_status="failed", ended=3000),
            ]
        )
        self.assertEqual(
            placed(found),
            [
                ("needsYou", "failed-and-seen", "failed"),
                ("needsYou", "approval", "approval"),
                ("needsYou", "input", "input"),
                ("needsYou", "action", "action"),
                ("needsYou", "guest", "guest"),
                ("needsYou", "failed", "failed"),
                ("needsYou", "limited", "limited"),
            ],
        )

    def test_threads_in_progress(self):
        found = rows(
            threads=[
                thread("works", "working", runtime={"status": "running", "activityStartedAt": ago(1)}),
                thread("queued", "working", runtime={"status": "queued", "activityStartedAt": ago(2)}),
                thread("prepares", "preparing", runtime={"status": "preparing", "activityStartedAt": ago(3)}),
                thread("background", "waiting", runtime={"status": "idle", "activityStartedAt": ago(4)}),
            ]
        )
        self.assertEqual(
            placed(found),
            [
                ("running", "works", "working"),
                ("running", "queued", "queued"),
                ("running", "prepares", "working"),
                ("running", "background", "waiting"),
            ],
        )

    def test_threads_that_ended_in_the_last_day(self):
        found = rows(
            threads=[
                thread("done", "ready", ended=1),
                thread("stopped", "ready", run_status="interrupted", ended=24 * 60),
                thread("too-old", "ready", ended=24 * 60 + 1),
                thread("never-ran", "ready", latestRun=None),
            ]
        )
        self.assertEqual(placed(found), [("recent", "done", "done"), ("recent", "stopped", "stopped")])

    def test_settled_snoozed_archived_deleted_and_subagent_threads_are_left_out(self):
        found = rows(
            threads=[
                thread("settled", "input", requested=5, settledOverride="settled"),
                thread("snoozed", "input", requested=5, snoozed=True),
                thread("archived", "input", requested=5, archivedAt=ago(1)),
                thread("deleted", "input", requested=5, deletedAt=ago(1)),
                thread("subagent", "input", requested=5, child=True),
                thread("kept", "input", requested=5, settledOverride="active"),
            ]
        )
        self.assertEqual(placed(found), [("needsYou", "kept", "input")])

    def test_a_thread_of_a_computer_that_is_away_has_no_status_to_show(self):
        states = ("connecting", "reconnecting", "offline")
        self.assertEqual(rows(threads=[thread(state, state, ended=1) for state in states]), [])


# The route file holds no JSX, so Node can run it with T3's router and the page replaced.
ROUTE_SCRIPT = """
import { readFileSync } from "node:fs";
import { registerHooks } from "node:module";
import { pathToFileURL } from "node:url";

const [route, logic, raw] = process.argv.slice(1);
const stubs = {
  "@tanstack/react-router": "export const createFileRoute = () => (options) => options;",
  "../components/cooking/CookingPage": "export const CookingPage = () => null;",
};
registerHooks({
  resolve(specifier, context, next) {
    if (specifier in stubs) return { url: "stub:" + specifier, shortCircuit: true };
    if (specifier === "../components/cooking/cooking.logic") {
      return { url: pathToFileURL(logic).href, shortCircuit: true };
    }
    return next(specifier, context);
  },
  load(url, context, next) {
    if (url.startsWith("stub:")) return { format: "module", source: stubs[url.slice(5)], shortCircuit: true };
    if (url.endsWith(".tsx")) {
      return { format: "module-typescript", source: readFileSync(new URL(url)), shortCircuit: true };
    }
    return next(url, context);
  },
});
const { Route } = await import(pathToFileURL(route).href);
process.stdout.write(JSON.stringify(Route.validateSearch(JSON.parse(raw))));
"""


def evaluate(script, *arguments):
    proc = subprocess.run(
        ["node", "--no-warnings", "--input-type=module", "-e", script, *arguments],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if proc.returncode != 0:
        raise AssertionError(f"node failed: {proc.stderr}")
    return json.loads(proc.stdout)


class NoPullRequestTests(CookingTests):
    def test_pull_requests_make_no_row_whatever_their_checks_or_age(self):
        entries = [
            {
                "projectId": "project-saffron",
                "host": "github.com",
                "repository": "example/saffron",
                "number": number,
                "title": f"Change {number}",
                "url": f"https://github.com/example/saffron/pull/{number}",
                "author": {"login": "octo-cook"},
                "state": state,
                "checksState": checks,
                "updatedAt": ago(minutes),
            }
            for number, (state, checks, minutes) in enumerate(
                [
                    ("open", "failing", 24 * 60 + 1),
                    ("open", "pending", 5),
                    ("open", "passing", 5),
                    ("merged", "passing", 5),
                    ("closed", "failing", 5),
                ],
                1,
            )
        ]
        result = {"entries": entries, "truncated": False, "nextCursors": {}, "errors": [], "providers": []}
        given = {"environmentId": HOME, "state": "open", "observedAt": NOW_MS, "result": result}
        found = call("cookingRows", {"now": NOW_MS, "workflows": [], "threads": [], "pullRequests": [given]})
        self.assertEqual(found, [])

    def test_the_sources_are_workflows_and_threads(self):
        script = "const cooking = await import(process.argv[1]); console.log(JSON.stringify(cooking.COOKING_SOURCES));"
        self.assertEqual(evaluate(script, LOGIC.as_uri()), ["workflow", "thread"])

    def test_the_decision_module_exports_nothing_else_about_pull_requests(self):
        script = "const cooking = await import(process.argv[1]); console.log(JSON.stringify(Object.keys(cooking)));"
        self.assertEqual(
            sorted(evaluate(script, LOGIC.as_uri())),
            ["COOKING_GROUPS", "COOKING_SOURCES", "cookingRows", "cookingView"],
        )

    def test_the_view_counts_no_dependabot_rows(self):
        self.assertEqual(sorted(view([])), ["groups", "notices"])

    def test_an_old_url_opens_the_page_with_all_sources(self):
        def search(raw):
            return evaluate(ROUTE_SCRIPT, str(ROUTE), str(LOGIC), json.dumps(raw))

        self.assertEqual(search({"source": "pullRequest", "dependabot": True}), {})
        # The parameters that stay are still read.
        self.assertEqual(search({"q": "saffron", "source": "thread"}), {"q": "saffron", "source": "thread"})


class PageTests(CookingTests):
    def mixed(self):
        return rows(
            runs=[
                run("r-ask", "waiting"),
                run("r-run", "running", startedAt=ago(8)),
                run("r-done", "completed", endedAt=ago(200)),
            ],
            questions=[question("r-ask", 30)],
            threads=[
                thread("t-input", "input", requested=60),
                thread("t-work", "working", runtime={"status": "running", "activityStartedAt": ago(3)}),
                thread("t-done", "ready", ended=100),
            ],
        )

    def test_groups_order_and_one_group_per_item(self):
        found = self.mixed()
        self.assertEqual(
            shown(view(found)),
            {
                "needsYou": ["Title t-input", "Title r-ask"],
                "running": ["Title t-work", "Title r-run"],
                "recent": ["Title t-done", "Title r-done"],
            },
        )
        self.assertEqual([group["group"] for group in view(found)["groups"]], ["needsYou", "running", "recent"])
        self.assertEqual(len({row["key"] for row in found}), 6)
        self.assertEqual(len(found), 6)

    def test_each_row_names_its_place_and_its_target(self):
        found = {row["title"]: (row["source"], row["place"], row["target"]) for row in self.mixed()}
        self.assertEqual(found["Title r-ask"], ("workflow", "bake", {"kind": "workflow", "runId": "r-ask"}))
        self.assertEqual(found["Title t-input"], ("thread", "saffron", {"kind": "thread", "threadId": "t-input"}))

    def test_a_run_names_what_it_is_about(self):
        found = rows(runs=[run("r", "running", about="example/saffron #7")])
        self.assertEqual(found[0]["place"], "bake · example/saffron #7")

    def test_text_filter_matches_every_word_in_title_or_place(self):
        found = self.mixed()
        cases = {
            "TITLE saffron": {"needsYou": ["Title t-input"], "running": ["Title t-work"], "recent": ["Title t-done"]},
            "bake r-run": {"needsYou": [], "running": ["Title r-run"], "recent": []},
            "input bake": {"needsYou": [], "running": [], "recent": []},
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(shown(view(found, text=text)), expected)

    def test_source_filter(self):
        found = self.mixed()
        cases = {
            "workflow": {"needsYou": ["Title r-ask"], "running": ["Title r-run"], "recent": ["Title r-done"]},
            "thread": {"needsYou": ["Title t-input"], "running": ["Title t-work"], "recent": ["Title t-done"]},
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(shown(view(found, source=source)), expected)

    def test_nothing_is_said_only_when_every_source_is_ready(self):
        nothing = {"needsYou": "nothing", "running": "nothing", "recent": "nothing"}
        unknown = {"needsYou": "unknown", "running": "unknown", "recent": "unknown"}
        self.assertEqual(empty(view([])), nothing)
        self.assertEqual(empty(view([], reports=[])), unknown)
        for state in ("loading", "off", "partial", "error"):
            with self.subTest(state=state):
                report = {"source": "workflow", "environmentId": HOME, "state": state, "message": "No answer."}
                result = view([], reports=[report, READY[1]])
                self.assertEqual(empty(result), unknown)
                self.assertEqual(result["notices"], [report])

    def test_a_failed_source_is_reported_beside_the_rows_of_the_others(self):
        failed = {"source": "workflow", "environmentId": HOME, "state": "error", "message": "No answer."}
        result = view(rows(threads=[thread("t", "input", requested=5)]), reports=[failed, *READY[1:]])
        self.assertEqual(shown(result), {"needsYou": ["Title t"], "running": [], "recent": []})
        self.assertEqual(empty(result), {"needsYou": None, "running": "unknown", "recent": "unknown"})
        self.assertEqual(result["notices"], [failed])

    def test_a_group_that_the_filters_emptied_says_so(self):
        found = rows(threads=[thread("t", "input", requested=5)])
        self.assertEqual(
            empty(view(found, source="workflow")), {"needsYou": "filtered", "running": "nothing", "recent": "nothing"}
        )


FAKE_TOOL = r"""#!{python}
import json, os, sys, time
from pathlib import Path

tool, args = Path(sys.argv[0]).name, sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps([tool, *args, os.getcwd()]) + "\n")
step = "clone" if "clone" in args else "apply" if "apply" in args else tool
if step == os.environ.get("FAKE_HANG"):
    time.sleep(60)
if step == os.environ.get("FAKE_FAIL"):
    sys.exit("fake " + step + " failed")
if step == "clone":
    checkout = Path(args[-1])
    (checkout / "apps" / "web").mkdir(parents=True)
    (checkout / "LICENSE").write_text("T3 license", encoding="utf-8")
    (checkout / "package.json").write_text('{{"packageManager": "pnpm@1.2.3"}}', encoding="utf-8")
    if os.environ.get("FAKE_TAKEN"):
        (checkout / "apps" / "web" / "new.ts").write_text("theirs", encoding="utf-8")
if step == "vp":
    dist = Path.cwd() / "dist"
    dist.mkdir()
    (dist / "index.html").write_text((Path.cwd() / "new.ts").read_text(encoding="utf-8"), encoding="utf-8")
"""


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        root = Path(self.folder.name).resolve()
        self.frontend, self.bin = root / "frontend", root / "bin"
        for path in (self.frontend / "overlay" / "apps" / "web", self.bin):
            path.mkdir(parents=True)
        shutil.copy2(FRONTEND / "build", self.frontend / "build")
        (self.frontend / "T3CODE_VERSION").write_text("v1.0.0\n", encoding="utf-8")
        (self.frontend / "t3code.patch").write_text("fake patch", encoding="utf-8")
        (self.frontend / "overlay" / "apps" / "web" / "new.ts").write_text("ours", encoding="utf-8")
        for tool in ("git", "node", "pnpm", "vp"):
            self.add_tool(tool)
        self.log = root / "log"
        self.log.touch()
        self.dist = self.frontend / "dist"

    def add_tool(self, name):
        path = self.bin / name
        path.write_text(FAKE_TOOL.format(python=sys.executable), encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def old_dist(self):
        self.dist.mkdir()
        (self.dist / "index.html").write_text("old", encoding="utf-8")
        (self.dist / "COOKING_BUILD").write_text("old build", encoding="utf-8")

    def environment(self, **more):
        fixed = {"PATH": str(self.bin), "FAKE_LOG": str(self.log)}
        return {**fixed, **more}

    def build(self, *arguments, **environment):
        return subprocess.run(
            [sys.executable, str(self.frontend / "build"), *arguments],
            env=self.environment(**environment),
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    def calls(self):
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def assert_old_dist_kept(self):
        files = {path.name: path.read_text(encoding="utf-8") for path in self.dist.iterdir()}
        self.assertEqual(files, {"index.html": "old", "COOKING_BUILD": "old build"})
        self.assert_no_leftovers()

    def assert_no_leftovers(self):
        self.assertEqual(list(self.frontend.glob(".build-*")), [])

    def test_a_successful_build_replaces_the_old_dist(self):
        self.old_dist()
        (self.dist / "stale.js").write_text("old", encoding="utf-8")
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        files = {path.name: path.read_text(encoding="utf-8") for path in self.dist.iterdir()}
        marker = "T3 Code v1.0.0 with the Cooking page. Unofficial build.\n"
        self.assertEqual(files, {"index.html": "ours", "LICENSE": "T3 license", "COOKING_BUILD": marker})
        self.assert_no_leftovers()

    def test_the_tag_is_the_pinned_one_or_the_one_given(self):
        for arguments, tag in (((), "v1.0.0"), (("v2.0.0",), "v2.0.0")):
            with self.subTest(tag=tag):
                self.log.write_text("", encoding="utf-8")
                self.assertEqual(self.build(*arguments).returncode, 0)
                clone = self.calls()[0]
                self.assertEqual(clone[clone.index("--branch") + 1], tag)

    def test_a_patch_that_does_not_apply_stops_the_build(self):
        self.old_dist()
        result = self.build("v2.0.0", FAKE_FAIL="apply")
        self.assertEqual(result.returncode, 1)
        self.assertIn("t3code.patch does not fit T3 Code v2.0.0", result.stderr)
        self.assertEqual([call[0] for call in self.calls()], ["git", "git"])
        self.assert_old_dist_kept()

    def test_a_step_that_fails_keeps_the_old_dist(self):
        self.old_dist()
        for step in ("clone", "pnpm", "vp"):
            with self.subTest(step=step):
                result = self.build(FAKE_FAIL=step)
                self.assertEqual(result.returncode, 1)
                self.assertIn("failed with exit code 1", result.stderr)
                self.assert_old_dist_kept()

    def test_a_missing_tool_is_named_before_anything_runs(self):
        self.old_dist()
        for tool in ("git", "node", "pnpm"):
            with self.subTest(tool=tool):
                (self.bin / tool).unlink()
                result = self.build()
                self.add_tool(tool)
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"Not found on PATH: {tool}", result.stderr)
                self.assertEqual(self.calls(), [])
                self.assert_old_dist_kept()

    def test_npx_fetches_the_pnpm_that_t3_code_names(self):
        (self.bin / "pnpm").unlink()
        self.add_tool("npx")
        self.assertEqual(self.build().returncode, 0)
        npx = next(call for call in self.calls() if call[0] == "npx")
        self.assertEqual(npx[1:4], ["--yes", "pnpm@1.2.3", "install"])

    def test_a_file_that_t3_code_already_has_is_not_overwritten(self):
        result = self.build(FAKE_TAKEN="1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("already has apps/web/new.ts", result.stderr)
        self.assertFalse(self.dist.exists())

    def test_a_dist_that_something_else_made_is_left_alone(self):
        self.dist.mkdir()
        (self.dist / "notes.txt").write_text("mine", encoding="utf-8")
        result = self.build()
        self.assertEqual(result.returncode, 1)
        self.assertIn("was not made by this script", result.stderr)
        self.assertEqual((self.dist / "notes.txt").read_text(encoding="utf-8"), "mine")
        self.assertEqual(self.calls(), [])

    def test_a_stopped_build_cleans_up_and_keeps_the_old_dist(self):
        self.old_dist()
        process = subprocess.Popen(
            [sys.executable, str(self.frontend / "build")],
            env=self.environment(FAKE_HANG="pnpm"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(process.kill)
        deadline = time.monotonic() + 30
        while not any(call[0] == "pnpm" for call in self.calls()):
            self.assertLess(time.monotonic(), deadline, "the build never reached pnpm")
            time.sleep(0.05)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=30), 128 + signal.SIGTERM)
        self.assert_old_dist_kept()

    def test_a_stop_while_dist_is_replaced_leaves_a_dist(self):
        self.old_dist()
        # Runs the script with a stop signal sent right after the old dist was moved away.
        script = """
import os, pathlib, runpy, signal, sys
rename = pathlib.Path.rename
def stop_after(path, target):
    result = rename(path, target)
    if path.name == "dist" and pathlib.Path(target).name == "old-dist":
        os.kill(os.getpid(), signal.SIGTERM)
    return result
pathlib.Path.rename = stop_after
sys.argv = [sys.argv[1]]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.frontend / "build")],
            env=self.environment(),
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.dist / "index.html").read_text(encoding="utf-8"), "ours")
        self.assert_no_leftovers()


class FilesTests(unittest.TestCase):
    def test_the_decision_module_needs_nothing_from_t3_at_run_time(self):
        imports = re.findall(r"^import (?!type ).*$", LOGIC.read_text(encoding="utf-8"), re.MULTILINE)
        self.assertEqual(imports, [])

    def test_the_page_depends_on_t3_for_pull_requests_only_for_its_text_field(self):
        # Without these modules the page cannot ask for pull request lists, or refresh them.
        found = {
            module
            for source in SOURCES.rglob("*.ts*")
            for module in re.findall(r'\bfrom "([^"]+)"', source.read_text(encoding="utf-8"))
            if re.search(r"pull-?requests?|useLiveRefresh", module, re.IGNORECASE)
        }
        self.assertEqual(found, {"../pullRequest/PullRequestListFilters"})

    def test_the_command_palette_does_not_offer_cooking_for_checks(self):
        patch = (FRONTEND / "t3code.patch").read_text(encoding="utf-8")
        terms = re.search(r'^\+ +searchTerms: (\["cooking".*\]),$', patch, re.MULTILINE)
        self.assertNotIn("checks", json.loads(terms[1]))

    def test_the_pinned_version_is_one_release_tag(self):
        self.assertRegex((FRONTEND / "T3CODE_VERSION").read_text(encoding="utf-8"), r"\Av\d+\.\d+\.\d+\S*\n\Z")


if __name__ == "__main__":
    unittest.main()
