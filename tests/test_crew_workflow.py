import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WORKFLOW_FILE = REPO / "workflows" / "crew.ts"
HARNESS = Path(__file__).resolve().parent / "fake_workflow.mjs"
MIN_NODE = (22, 18)
OWNER_THREAD_ID = "thread-owner-main"


def require_node(node_bin="node"):
    """Verify Node >= 22.18 is available (needed for native TypeScript type stripping)."""
    try:
        proc = subprocess.run(
            [node_bin, "--version"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        raise AssertionError(
            f"Node {MIN_NODE[0]}.{MIN_NODE[1]} or later is required to run crew workflow tests, "
            f"but {node_bin!r} was not found on PATH."
        )
    if proc.returncode != 0:
        raise AssertionError(
            f"Node {MIN_NODE[0]}.{MIN_NODE[1]} or later is required to run crew workflow tests, "
            f"but {node_bin!r} --version exited {proc.returncode}: {proc.stderr.strip()}"
        )
    raw = proc.stdout.strip()
    m = re.match(r"^v(\d+)\.(\d+)\.(\d+)", raw)
    if not m:
        raise AssertionError(
            f"Node {MIN_NODE[0]}.{MIN_NODE[1]} or later is required, "
            f"could not parse version from {raw!r}."
        )
    version = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if version[:2] < MIN_NODE:
        raise AssertionError(
            f"Node {MIN_NODE[0]}.{MIN_NODE[1]} or later is required for TypeScript type stripping, "
            f"but found {raw}."
        )
    return version


def _make_executable(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


FAKE_T3_SCRIPT = r"""#!{python}
import json
import os
import re
import subprocess
import sys
from pathlib import Path

STATE_FILE = Path(os.environ["T3_STATE_FILE"])
LOG_FILE = Path(os.environ["T3_LOG_FILE"])
TIMELINE_FILE = Path(os.environ["CREW_TIMELINE_FILE"])


def load_state():
    return json.loads(STATE_FILE.read_text(encoding="utf-8"))


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def log_call(entry):
    with LOG_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def log_timeline(entry):
    with TIMELINE_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def question_text_from_card(message):
    # Single place controlling how the exact question text is extracted from a sent card.
    m = re.search(r'exactly this text:\s*"([^"]+)"', message)
    if m:
        return m.group(1)
    m = re.search(r'question text:\s*"([^"]+)"', message, re.IGNORECASE)
    if m:
        return m.group(1)
    for line in message.splitlines():
        if line.lower().startswith("question:"):
            return line.split(":", 1)[1].strip().strip('"')
    return message.strip()


def format_reply(question_text, answer_text):
    return f"{question_text}\n{answer_text}"


def make_message(role, text, created_by, creation_source, run_id="run-1", sender_thread_id=None):
    return {
        "role": role,
        "runId": run_id,
        "createdBy": created_by,
        "creationSource": creation_source,
        "senderThreadId": sender_thread_id,
        "text": text,
    }


def parse_args(args, value_flags):
    flags = {}
    pos = []
    i = 0
    while i < len(args):
        tok = args[i]
        if tok in value_flags and i + 1 < len(args):
            flags[tok] = args[i + 1]
            i += 2
            continue
        if tok.startswith("--") and "=" in tok:
            k, v = tok.split("=", 1)
            flags[k] = v
            i += 1
            continue
        if tok.startswith("-"):
            flags[tok] = True
            i += 1
            continue
        pos.append(tok)
        i += 1
    return flags, pos


def main():
    argv = sys.argv[1:]
    if argv[:2] == ["workflow", "show"]:
        # Each look sees the next scripted state of the run; the last one stays.
        state = load_state()
        shows = state.get("workflowShows", [])
        flags, pos = parse_args(argv[2:], set())
        if not shows or pos != [shows[0]["run"]["runId"]]:
            print(f"fake t3: unknown run {pos}", file=sys.stderr)
            return 1
        log_call({"argv": argv, "cmd": "workflow_show", "status": shows[0]["run"]["status"]})
        print(json.dumps(shows[0]))
        if len(shows) > 1:
            shows.pop(0)
            save_state(state)
        return 0
    if len(argv) < 2 or argv[0] != "thread":
        log_call({"argv": argv, "error": "unsupported"})
        print(f"fake t3: unsupported command: {argv}", file=sys.stderr)
        return 1

    sub = argv[1]
    rest = argv[2:]
    state = load_state()

    if sub == "show":
        flags, pos = parse_args(rest, {"--messages", "-m"})
        thread_id = pos[0] if pos else state["thread_id"]
        if thread_id != state["thread_id"]:
            print(f"fake t3: unknown thread {thread_id}", file=sys.stderr)
            return 1

        pending = state.get("pendingRequestCount", 0)
        polls_left = state.get("pendingPollsRemaining", 0)
        reported_pending = pending if polls_left > 0 else 0
        if polls_left > 0:
            state["pendingPollsRemaining"] = polls_left - 1
            if state["pendingPollsRemaining"] == 0:
                state["pendingRequestCount"] = 0
            save_state(state)

        messages = list(state.get("messages", []))
        if "--messages" in flags:
            try:
                limit = int(flags["--messages"])
                if limit >= 0:
                    messages = messages[-limit:] if limit > 0 else []
            except ValueError:
                pass

        log_call({
            "argv": argv,
            "cmd": "thread_show",
            "thread": thread_id,
            "pendingRequestCount": reported_pending,
            "messageCount": len(messages),
        })
        out = {
            "thread": {
                "threadId": thread_id,
                "status": "idle",
                "pendingRequestCount": reported_pending,
            },
            "messages": messages,
            "error": None,
        }
        print(json.dumps(out))
        return 0

    if sub == "send":
        flags, pos = parse_args(rest, set())
        if len(pos) < 2:
            print(f"fake t3: thread send requires <thread> <message>, got {argv}", file=sys.stderr)
            return 1
        thread_id, message = pos[0], pos[1]
        if thread_id != state["thread_id"]:
            print(f"fake t3: unknown thread {thread_id}", file=sys.stderr)
            return 1

        if message.startswith("Automatic message from the workflow `crew`, notice "):
            # A notice asks nothing, so it needs no scripted answer.
            state.setdefault("sentNotices", []).append(message)
            state["messages"].append(make_message("user", message, "agent", "mcp", run_id="notice"))
            save_state(state)
            log_call({"argv": argv, "cmd": "thread_send", "thread": thread_id, "message": message})
            if state.get("noticeCutoffFile"):
                Path(state["noticeCutoffFile"]).write_text("cut", encoding="utf-8")
            print(json.dumps({"threadId": thread_id, "delivery": "started"}))
            return 0

        card_index = len(state["sentCards"])
        q_text = question_text_from_card(message)
        card = {
            "index": card_index,
            "thread": thread_id,
            "message": message,
            "questionText": q_text,
        }
        state["sentCards"].append(card)
        state["messages"].append(
            make_message("user", message, "agent", "api", run_id=f"send-{card_index}")
        )

        log_call({
            "argv": argv,
            "cmd": "thread_send",
            "thread": thread_id,
            "cardIndex": card_index,
            "message": message,
            "questionText": q_text,
        })
        log_timeline({"kind": "t3_send", "cardIndex": card_index, "questionText": q_text, "message": message})

        # Consume the next scripted answer strictly, unless the last used entry allows re-ask repeats.
        scripted = None
        for entry in state["scriptedAnswers"]:
            if not entry.get("used"):
                scripted = entry
                entry["used"] = True
                break
        if scripted is None and state["scriptedAnswers"] and state["scriptedAnswers"][-1].get("allowRepeat"):
            scripted = state["scriptedAnswers"][-1]
        if scripted is None:
            save_state(state)
            print(f"fake t3: unscripted question sent to thread (card #{card_index}): {q_text}", file=sys.stderr)
            return 1

        if scripted.get("beforeAnswer") and not scripted.get("_beforeAnswerRan"):
            scripted["_beforeAnswerRan"] = True
            ba = scripted["beforeAnswer"]
            cmd = ba["cmd"] if isinstance(ba["cmd"], list) else ["bash", "-c", ba["cmd"]]
            subprocess.run(cmd, cwd=ba.get("cwd") or os.getcwd(), check=True)

        # Optional spoofed/stale messages injected on the thread.
        for extra in scripted.get("extraMessages", []):
            extra_q = extra.get("questionText")
            if extra.get("usePreviousCardIndex") is not None:
                prev_idx = extra["usePreviousCardIndex"]
                extra_q = state["sentCards"][prev_idx]["questionText"]
            if extra_q is None:
                extra_q = q_text
            state["messages"].append(
                make_message(
                    extra.get("role", "user"),
                    format_reply(extra_q, extra["text"]),
                    extra.get("createdBy", "user"),
                    extra.get("creationSource", "web"),
                    run_id=f"extra-{card_index}",
                    sender_thread_id=extra.get("senderThreadId"),
                )
            )

        if not scripted.get("timeout") and not scripted.get("withdrawn") and scripted.get("text") is not None:
            target_q = q_text
            if scripted.get("wrongQuestionText") is not None:
                target_q = scripted["wrongQuestionText"]
            elif scripted.get("usePreviousCardIndex") is not None:
                target_q = state["sentCards"][scripted["usePreviousCardIndex"]]["questionText"]

            reply_text = format_reply(target_q, scripted["text"])
            state["messages"].append(
                make_message(
                    scripted.get("role", "user"),
                    reply_text,
                    scripted.get("createdBy", "user"),
                    scripted.get("creationSource", "web"),
                    run_id=f"reply-{card_index}",
                    sender_thread_id=scripted.get("senderThreadId"),
                )
            )
            log_timeline({
                "kind": "t3_reply",
                "cardIndex": card_index,
                "text": scripted["text"],
                "createdBy": scripted.get("createdBy", "user"),
            })

        save_state(state)
        print(json.dumps({"ok": True, "threadId": thread_id, "error": None}))
        return 0

    print(f"fake t3: unsupported thread subcommand: {sub}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
"""


class ThreadQuestionHelper:
    """Single helper mediating all main-thread question asking and answering via fake `t3`."""

    def __init__(self, root, local_bin, thread_id=OWNER_THREAD_ID):
        self.thread_id = thread_id
        self.state_file = root / "t3_state.json"
        self.log_file = root / "t3_calls.jsonl"
        self.timeline_file = root / "timeline.jsonl"
        self.bin_path = local_bin / "t3"
        _make_executable(self.bin_path, FAKE_T3_SCRIPT.replace("{python}", sys.executable))

    def configure(self, answers, *, pending_count=0, pending_polls=0):
        state = {
            "thread_id": self.thread_id,
            "pendingRequestCount": pending_count,
            "pendingPollsRemaining": pending_polls,
            "messages": [],
            "sentCards": [],
            "scriptedAnswers": [dict(a, used=False) for a in answers],
        }
        self.state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def env(self):
        return {
            "T3_STATE_FILE": str(self.state_file),
            "T3_LOG_FILE": str(self.log_file),
            "CREW_TIMELINE_FILE": str(self.timeline_file),
        }

    def calls(self):
        if not self.log_file.exists():
            return []
        return [json.loads(l) for l in self.log_file.read_text(encoding="utf-8").splitlines() if l.strip()]

    def sent_cards(self):
        if not self.state_file.exists():
            return []
        return json.loads(self.state_file.read_text(encoding="utf-8")).get("sentCards", [])

    def update_state(self, **changes):
        state = json.loads(self.state_file.read_text(encoding="utf-8"))
        state.update(changes)
        self.state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def notices(self):
        return json.loads(self.state_file.read_text(encoding="utf-8")).get("sentNotices", [])

    def timeline(self):
        if not self.timeline_file.exists():
            return []
        return [json.loads(l) for l in self.timeline_file.read_text(encoding="utf-8").splitlines() if l.strip()]

    def merge_cards(self):
        return [
            c for c in self.sent_cards()
            if "Merge" in c["message"] and "Send back" in c["message"] and "Hold" in c["message"]
        ]

    @staticmethod
    def answer(text, *, created_by="user", creation_source="web", before_answer=None):
        return {
            "text": text,
            "createdBy": created_by,
            "creationSource": creation_source,
            "beforeAnswer": before_answer,
        }

    @staticmethod
    def timeout():
        return {"timeout": True, "allowRepeat": True}

    @staticmethod
    def withdrawn():
        return {"withdrawn": True, "allowRepeat": True}

    @staticmethod
    def agent_answer(text, *, creation_source="web"):
        return {
            "text": text,
            "createdBy": "agent",
            "creationSource": creation_source,
            "senderThreadId": "thread-other-agent",
            "allowRepeat": True,
        }

    @staticmethod
    def wrong_question_answers(text, *, previous_card_index=0, other_question_text="Unrelated question from another run?"):
        return {
            "timeout": True,
            "allowRepeat": True,
            "extraMessages": [
                {
                    "text": text,
                    "usePreviousCardIndex": previous_card_index,
                    "createdBy": "user",
                    "creationSource": "web",
                },
                {
                    "text": text,
                    "questionText": other_question_text,
                    "createdBy": "user",
                    "creationSource": "web",
                },
            ],
        }


FAKE_GH_SCRIPT = r"""#!{python}
import json
import os
import subprocess
import sys
from pathlib import Path

STATE_FILE = Path(os.environ["GH_STATE_FILE"])
LOG_FILE = Path(os.environ["GH_LOG_FILE"])
BARE_REMOTE = os.environ["GH_BARE_REMOTE"]
CUTOFF_FILE = os.environ.get("GH_CUTOFF_FILE", "")
CUTOFF_ONCE = os.environ.get("GH_CUTOFF_ONCE", "")


def log_call(argv):
    with LOG_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"argv": argv, "cwd": os.getcwd()}) + "\n")


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"next_number": 1, "prs": []}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def git_out(args, cwd=None):
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def remote_head_oid(branch):
    rc, out, _ = git_out(["--git-dir", BARE_REMOTE, "rev-parse", f"refs/heads/{branch}"])
    if rc == 0 and out:
        return out
    rc2, out2, _ = git_out(["rev-parse", "HEAD"])
    return out2 if rc2 == 0 else ""


def current_branch():
    rc, out, _ = git_out(["rev-parse", "--abbrev-ref", "HEAD"])
    return out if rc == 0 else ""


def refresh_pr(pr):
    if pr.get("state") == "OPEN" and pr.get("headRefName"):
        oid = remote_head_oid(pr["headRefName"])
        if oid:
            pr["headRefOid"] = oid
    return pr


def find_pr(state, selector):
    if selector:
        for pr in state["prs"]:
            if str(pr["number"]) == selector or pr["url"] == selector or pr["headRefName"] == selector:
                return refresh_pr(pr)
    br = current_branch()
    for pr in reversed(state["prs"]):
        if pr["headRefName"] == br:
            return refresh_pr(pr)
    return refresh_pr(state["prs"][-1]) if state["prs"] else None


def get_flag(args, name):
    for i, tok in enumerate(args):
        if tok == name and i + 1 < len(args):
            return args[i + 1]
        if tok.startswith(name + "="):
            return tok.split("=", 1)[1]
    return None


def positional_args(args, value_flags):
    pos = []
    i = 0
    while i < len(args):
        tok = args[i]
        if tok in value_flags:
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        pos.append(tok)
        i += 1
    return pos


def project_fields(pr, fields_csv):
    if not fields_csv:
        return pr
    fields = [f.strip() for f in fields_csv.split(",") if f.strip()]
    return {f: pr.get(f) for f in fields}


def main():
    argv = sys.argv[1:]
    log_call(argv)
    if len(argv) >= 2 and argv[0] == "repo" and argv[1] == "view":
        print(json.dumps({"defaultBranchRef": {"name": "main"}, "name": "repo"}))
        return 0

    if len(argv) < 2 or argv[0] != "pr":
        print(f"fake gh: unsupported command: {argv}", file=sys.stderr)
        return 1

    sub = argv[1]
    rest = argv[2:]
    state = load_state()

    if sub == "create":
        branch = get_flag(rest, "--head") or get_flag(rest, "-H") or current_branch()
        title = get_flag(rest, "--title") or get_flag(rest, "-t") or "PR"
        body = get_flag(rest, "--body") or get_flag(rest, "-b") or ""
        body_file = get_flag(rest, "--body-file") or get_flag(rest, "-F")
        if body_file and Path(body_file).exists():
            body = Path(body_file).read_text(encoding="utf-8")
        num = state["next_number"]
        state["next_number"] = num + 1
        url = f"https://github.com/example/repo/pull/{num}"
        oid = remote_head_oid(branch)
        pr = {
            "number": num,
            "url": url,
            "state": "OPEN",
            "headRefName": branch,
            "headRefOid": oid,
            "title": title,
            "body": body,
            "mergeStateStatus": "CLEAN",
        }
        state["prs"].append(pr)
        save_state(state)
        if CUTOFF_FILE and CUTOFF_ONCE and not Path(CUTOFF_ONCE).exists():
            Path(CUTOFF_ONCE).write_text("cut", encoding="utf-8")
            Path(CUTOFF_FILE).write_text("cut", encoding="utf-8")
        print(url)
        return 0

    if sub == "list":
        head = get_flag(rest, "--head") or get_flag(rest, "-H")
        wanted_state = (get_flag(rest, "--state") or get_flag(rest, "-s") or "open").upper()
        fields = get_flag(rest, "--json")
        out = []
        for pr in state["prs"]:
            refresh_pr(pr)
            if head and pr["headRefName"] != head:
                continue
            if wanted_state != "ALL" and pr["state"] != wanted_state:
                continue
            out.append(project_fields(pr, fields))
        print(json.dumps(out))
        return 0

    if sub == "view":
        fields = get_flag(rest, "--json")
        pos = positional_args(rest, {"--json", "--jq", "-q", "-R", "--repo"})
        pr = find_pr(state, pos[0] if pos else None)
        if not pr:
            print("no pull requests found", file=sys.stderr)
            return 1
        print(json.dumps(project_fields(pr, fields)))
        return 0

    if sub == "merge":
        expected_sha = get_flag(rest, "--match-head-commit")
        pos = positional_args(
            rest,
            {"--match-head-commit", "--subject", "-t", "--body", "-b", "--body-file", "-F", "--author-email", "-R", "--repo"},
        )
        pr = find_pr(state, pos[0] if pos else None)
        if not pr:
            print("no pull request found to merge", file=sys.stderr)
            return 1
        if pr["state"] != "OPEN":
            print(f"PR #{pr['number']} is not open (state={pr['state']})", file=sys.stderr)
            return 1
        live_oid = remote_head_oid(pr["headRefName"])
        if expected_sha and live_oid and expected_sha != live_oid:
            print(f"Head branch commit {live_oid} does not match expected {expected_sha}", file=sys.stderr)
            return 1
        if STATE_FILE.with_name("gh_merge_refused").exists():
            print("the base branch policy prohibits the merge", file=sys.stderr)
            return 1
        pr["state"] = "MERGED"
        pr["mergedHeadOid"] = live_oid
        pr["matchedHeadCommit"] = expected_sha
        save_state(state)
        print(f"Merged pull request #{pr['number']}")
        return 0

    if sub == "checks":
        # Each call sees the next scripted list of checks; the last one stays. By default one check passes.
        script = STATE_FILE.with_name("gh_checks.json")
        lists = json.loads(script.read_text(encoding="utf-8")) if script.exists() else [[{"name": "test", "bucket": "pass"}]]
        if len(lists) > 1:
            script.write_text(json.dumps(lists[1:]), encoding="utf-8")
        required = "--required" in rest
        checks = [c for c in lists[0] if c.get("required") or not required]
        if not checks:
            print(f"no {'required ' if required else ''}checks reported on the 'x' branch", file=sys.stderr)
            return 1
        fields = get_flag(rest, "--json")
        if fields:
            print(json.dumps([project_fields({"link": f"https://ci.example/{c['name']}", **c}, fields) for c in checks]))
            return 0
        buckets = [c["bucket"] for c in checks]
        return 1 if "fail" in buckets or "cancel" in buckets else 8 if "pending" in buckets else 0

    if sub in ("edit", "comment"):
        return 0

    print(f"fake gh: unsupported pr subcommand: {sub}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
"""


FAKE_PLAN_WORKERS_SCRIPT = r"""#!{python}
import json
import os
import sys
from pathlib import Path

LOG_FILE = Path(os.environ["PLAN_WORKERS_LOG"])
TASK_COPY = Path(os.environ["PLAN_WORKERS_TASK_COPY"])

argv = sys.argv[1:]
task_path = None
for i, tok in enumerate(argv):
    if tok == "--task" and i + 1 < len(argv):
        task_path = argv[i + 1]
        break

if task_path and Path(task_path).exists():
    TASK_COPY.write_text(Path(task_path).read_text(encoding="utf-8"), encoding="utf-8")

with LOG_FILE.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({"argv": argv, "task_path": task_path}) + "\n")

plan = {
    "workers": [
        {
            "role": "test-writer",
            "model": "test-model-a",
            "effort": "medium",
            "route": "claude",
            "account": "claude-main",
            "quotaRemaining": 80,
        },
        {
            "role": "implementer-routine",
            "model": "impl-model-b",
            "effort": "high",
            "route": "codex",
            "account": "codex-main",
            "quotaRemaining": 75,
        },
    ],
    "review": {"decision": "required"},
    "unknownQuota": [],
    "notes": [],
}
print(json.dumps(plan))
"""


FAKE_REVIEW_CHANGE_SCRIPT = r"""#!{python}
import json
import os
import sys
from pathlib import Path

LOG_FILE = Path(os.environ["REVIEW_CHANGE_LOG"])
BRIEF_FILE = Path(os.environ["REVIEW_BRIEF_FILE"])

argv = sys.argv[1:]
with LOG_FILE.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({"argv": argv, "cwd": os.getcwd()}) + "\n")

BRIEF_FILE.write_text("Review the diff carefully against the task spec.\n", encoding="utf-8")

result = {
    "reviewer": {
        "role": "reviewer",
        "model": "review-model-c",
        "effort": "high",
        "route": "agy",
        "account": "agy-main",
        "quotaRemaining": 90,
    },
    "brief": str(BRIEF_FILE),
}
print(json.dumps(result))
"""


def _merge_sha_from_argv(argv):
    for i, tok in enumerate(argv):
        if tok == "--match-head-commit" and i + 1 < len(argv):
            return argv[i + 1]
        if tok.startswith("--match-head-commit="):
            return tok.split("=", 1)[1]
    return None


class NodeVersionCheckTest(unittest.TestCase):
    def test_require_node_fails_with_clear_message_when_missing(self):
        with self.assertRaises(AssertionError) as ctx:
            require_node("/nonexistent/path/to/node-binary")
        self.assertIn("22.18", str(ctx.exception))
        self.assertIn("not found", str(ctx.exception))

    def test_require_node_fails_with_clear_message_when_too_old(self):
        with tempfile.TemporaryDirectory() as tmp:
            for old_ver in ("v20.11.0", "v22.17.9"):
                fake = Path(tmp) / f"node-{old_ver}"
                _make_executable(fake, f"#!/bin/sh\necho {old_ver}\n")
                with self.assertRaises(AssertionError) as ctx:
                    require_node(str(fake))
                self.assertIn("22.18", str(ctx.exception))
                self.assertIn(old_ver, str(ctx.exception))

    def test_require_node_accepts_22_18_and_newer(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "node-ok"
            _make_executable(fake, "#!/bin/sh\necho v22.18.0\n")
            self.assertEqual(require_node(str(fake)), (22, 18, 0))


class CrewWorkflowTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require_node()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()

        self.home = self.root / "home"
        self.local_bin = self.home / ".local" / "bin"
        self.scripts_dir = self.home / ".agents" / "skills" / "multi-llm-default" / "scripts"
        self.bare = self.root / "remote.git"
        self.repo = self.root / "repo"
        self.worktrees = self.root / "worktrees"
        self.worktrees.mkdir()

        self.gh_state = self.root / "gh_state.json"
        self.gh_log = self.root / "gh_calls.jsonl"
        self.plan_log = self.root / "plan_workers.jsonl"
        self.plan_task_copy = self.root / "captured_task.md"
        self.review_log = self.root / "review_change.jsonl"
        self.review_brief = self.root / "review_brief.md"
        self.check_log = self.root / "check_runs.log"
        self.extra_env = {}

        self._init_git_repo()
        self._install_fakes()
        self.q = ThreadQuestionHelper(self.root, self.local_bin, thread_id=OWNER_THREAD_ID)

    def _git(self, args, cwd=None):
        return subprocess.run(
            ["git", *args],
            cwd=cwd or self.repo,
            capture_output=True,
            text=True,
            check=True,
        )

    def _init_git_repo(self):
        self.bare.mkdir()
        self._git(["init", "--bare", "-b", "main"], cwd=self.bare)
        self._git(["clone", str(self.bare), str(self.repo)], cwd=self.root)
        self._git(["config", "user.name", "Test User"])
        self._git(["config", "user.email", "test@example.com"])
        (self.repo / "AGENTS.md").write_text(
            "# Demo Repo\n\n## Gate\n\n`python3 check.py` is the check command.\n",
            encoding="utf-8",
        )
        (self.repo / "check.py").write_text(
            "import pathlib, subprocess, sys\n"
            f"with open({str(self.check_log)!r}, 'a', encoding='utf-8') as fh:\n"
            "    fh.write('run\\n')\n"
            "test_file = pathlib.Path('test_feature.py')\n"
            "if test_file.exists():\n"
            "    raise SystemExit(subprocess.call([sys.executable, str(test_file)]))\n",
            encoding="utf-8",
        )
        (self.repo / "README.md").write_text("# Demo\n", encoding="utf-8")
        self._git(["add", "AGENTS.md", "check.py", "README.md"])
        self._git(["commit", "-m", "Initial commit"])
        self._git(["push", "-u", "origin", "main"])
        self.initial_main_sha = self._git(["rev-parse", "HEAD"]).stdout.strip()

    def _install_fakes(self):
        py = sys.executable
        _make_executable(self.local_bin / "gh", FAKE_GH_SCRIPT.replace("{python}", py))
        plan_body = FAKE_PLAN_WORKERS_SCRIPT.replace("{python}", py)
        review_body = FAKE_REVIEW_CHANGE_SCRIPT.replace("{python}", py)
        for directory in (self.local_bin, self.scripts_dir):
            _make_executable(directory / "plan-workers", plan_body)
            _make_executable(directory / "review-change", review_body)

    def _timeline_cmd(self, kind, label):
        return [
            sys.executable,
            "-c",
            "import json, pathlib, sys; "
            "p = pathlib.Path(sys.argv[1]); "
            "p.open('a', encoding='utf-8').write(json.dumps({'kind': sys.argv[2], 'label': sys.argv[3]}) + '\\n')",
            str(self.q.timeline_file),
            kind,
            label,
        ]

    def _default_specify(self, questions=None):
        return {
            "prefix": "specify",
            "value": {
                "spec": "Write feature.txt containing the word implemented.",
                "check": "python3 check.py",
                "questions": questions or [],
            },
        }

    def _default_write_tests(self):
        return {
            "prefix": "write-tests",
            "edits": {
                "test_feature.py": (
                    "import pathlib, sys\n"
                    "p = pathlib.Path('feature.txt')\n"
                    "if not p.exists() or 'implemented' not in p.read_text(encoding='utf-8'):\n"
                    "    sys.exit(1)\n"
                ),
            },
            "value": {
                "summary": "Added failing test for feature.txt",
                "files": ["test_feature.py"],
                "checks": [{"command": "python3 check.py", "exitCode": 1}],
                "deviations": [],
                "blockedOn": "",
            },
        }

    def _default_implement(self, *, record_timeline=False):
        entry = {
            "prefix": "implement",
            "continued": False,
            "edits": {"feature.txt": "implemented\n"},
            "value": {
                "summary": "Created feature.txt",
                "files": ["feature.txt"],
                "checks": [{"command": "python3 check.py", "exitCode": 0}],
                "deviations": [],
                "blockedOn": "",
            },
        }
        if record_timeline:
            entry["command"] = self._timeline_cmd("agent", "implement")
        return entry

    def _default_review(self, not_verified=None, *, record_timeline=False):
        entry = {
            "prefix": "review",
            "value": {
                "findings": [],
                "notVerified": [] if not_verified is None else not_verified,
            },
        }
        if record_timeline:
            entry["command"] = self._timeline_cmd("agent", "review")
        return entry

    def run_crew(
        self,
        *,
        request="Add feature.txt so the check passes.",
        facts=None,
        agents=None,
        thread_answers=None,
        pending_count=0,
        pending_polls=0,
        pr_waits=None,
        journal=None,
        run_id="run-crew-1",
        cutoff_file=None,
        cutoff_once=None,
        preserve_t3_state=False,
        workflow_name="crew",
        payload=None,
        fail_start=None,
        extra_env=None,
    ):
        if not WORKFLOW_FILE.is_file():
            self.fail(f"workflows/crew.ts is missing: {WORKFLOW_FILE}")

        if not preserve_t3_state:
            self.q.configure(
                thread_answers or [],
                pending_count=pending_count,
                pending_polls=pending_polls,
            )

        if payload is None:
            payload = {
                "project": str(self.repo),
                "request": request,
                "thread": self.q.thread_id,
            }
            if facts is not None:
                payload["facts"] = facts

        cfg = {
            "workflowFile": str(WORKFLOW_FILE),
            "workflowName": workflow_name,
            "failStart": fail_start,
            "runId": run_id,
            "payload": payload,
            "worktreeRoot": str(self.worktrees),
            "journal": journal or {},
            "agents": agents or [],
            # Workflow ask() is not used; leaving this empty ensures any stray ask() fails strictly.
            "questions": [],
            "prWaits": pr_waits or [],
            "cutOffWhenFileExists": str(cutoff_file) if cutoff_file else None,
        }
        cfg_path = self.root / f"config-{run_id}-{len(journal or {})}.json"
        cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

        env = dict(os.environ)
        env["HOME"] = str(self.home)
        env["PATH"] = f"{self.local_bin}:{env.get('PATH', '')}"
        env["GH_STATE_FILE"] = str(self.gh_state)
        env["GH_LOG_FILE"] = str(self.gh_log)
        env["GH_BARE_REMOTE"] = str(self.bare)
        env["PLAN_WORKERS_LOG"] = str(self.plan_log)
        env["PLAN_WORKERS_TASK_COPY"] = str(self.plan_task_copy)
        env["REVIEW_CHANGE_LOG"] = str(self.review_log)
        env["REVIEW_BRIEF_FILE"] = str(self.review_brief)
        env.update(self.q.env())
        env.update(self.extra_env)
        if extra_env:
            env.update(extra_env)
        if cutoff_file and cutoff_once:
            env["GH_CUTOFF_FILE"] = str(cutoff_file)
            env["GH_CUTOFF_ONCE"] = str(cutoff_once)
        else:
            env.pop("GH_CUTOFF_FILE", None)
            env.pop("GH_CUTOFF_ONCE", None)

        proc = subprocess.run(
            ["node", str(HARNESS), str(cfg_path)],
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            self.fail(
                f"Harness exited {proc.returncode} with non-JSON output:\n"
                f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}\n({exc})"
            )
        if data.get("outcome") in ("harness_error", "load_error"):
            self.fail(f"Harness/load error: {data.get('error')}")
        return data

    def gh_calls(self):
        if not self.gh_log.exists():
            return []
        return [json.loads(line) for line in self.gh_log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def gh_prs(self):
        if not self.gh_state.exists():
            return []
        return json.loads(self.gh_state.read_text(encoding="utf-8")).get("prs", [])

    def remote_branches(self):
        out = self._git(["--git-dir", str(self.bare), "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads"]).stdout
        result = {}
        for line in out.splitlines():
            if line.strip():
                name, sha = line.split(" ", 1)
                result[name] = sha
        return result

    def check_run_count(self):
        if not self.check_log.exists():
            return 0
        return len([l for l in self.check_log.read_text(encoding="utf-8").splitlines() if l.strip()])

    def _push_external_commit_script(self, marker_file):
        """Return a command that clones bare, commits to the PR branch, and pushes it."""
        script = self.root / "push_external.py"
        script.write_text(
            "import json, pathlib, subprocess, tempfile\n"
            f"bare = {str(self.bare)!r}\n"
            f"gh_state = pathlib.Path({str(self.gh_state)!r})\n"
            f"marker = pathlib.Path({str(marker_file)!r})\n"
            "prs = json.loads(gh_state.read_text(encoding='utf-8'))['prs']\n"
            "branch = prs[0]['headRefName']\n"
            "with tempfile.TemporaryDirectory() as d:\n"
            "    subprocess.run(['git', 'clone', '-b', branch, bare, d], check=True)\n"
            "    subprocess.run(['git', 'config', 'user.name', 'Other Author'], cwd=d, check=True)\n"
            "    subprocess.run(['git', 'config', 'user.email', 'other@example.com'], cwd=d, check=True)\n"
            "    pathlib.Path(d, 'external.txt').write_text('new commit\\n', encoding='utf-8')\n"
            "    subprocess.run(['git', 'add', 'external.txt'], cwd=d, check=True)\n"
            "    subprocess.run(['git', 'commit', '-m', 'External update'], cwd=d, check=True)\n"
            "    sha = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=d, capture_output=True, text=True, check=True).stdout.strip()\n"
            "    subprocess.run(['git', 'push', 'origin', branch], cwd=d, check=True)\n"
            "    marker.write_text(sha, encoding='utf-8')\n",
            encoding="utf-8",
        )
        return [sys.executable, str(script)]


class CrewWorkflowTest(CrewWorkflowTestBase):
    # 1. Answering Merge merges once, with the head commit the question showed.
    def test_01_merge_merges_once_with_shown_head_commit(self):
        result = self.run_crew(
            agents=[
                self._default_specify(),
                self._default_write_tests(),
                self._default_implement(),
                self._default_review(),
            ],
            thread_answers=[
                self.q.answer("Approve"),
                self.q.answer("Merge"),
            ],
            pr_waits=[{"state": "open", "checks": "passing"}],
        )
        self.assertEqual(result["outcome"], "completed", result)
        # Lists of runs show only the title, so it says which project the run is about.
        self.assertRegex(result["titles"][0], r"\ACrew: repo: \S")
        merge_cards = self.q.merge_cards()
        self.assertEqual(len(merge_cards), 1, self.q.sent_cards())

        prs = self.gh_prs()
        self.assertEqual(len(prs), 1)
        head_sha = prs[0]["headRefOid"]
        self.assertTrue(head_sha)
        self.assertIn(head_sha[:7], merge_cards[0]["message"])

        merge_calls = [c["argv"] for c in self.gh_calls() if c["argv"][:2] == ["pr", "merge"]]
        self.assertEqual(len(merge_calls), 1)
        self.assertEqual(_merge_sha_from_argv(merge_calls[0]), head_sha)
        self.assertEqual(prs[0]["state"], "MERGED")

    # 2. Hold, a timed out question, and a withdrawn question never merge, and leave the PR open.
    def test_02a_hold_never_merges_and_leaves_pr_open(self):
        result = self.run_crew(
            agents=[
                self._default_specify(),
                self._default_write_tests(),
                self._default_implement(),
                self._default_review(),
            ],
            thread_answers=[
                self.q.answer("Approve"),
                self.q.answer("Hold"),
            ],
            pr_waits=[{"state": "open", "checks": "passing"}],
        )
        self.assertIn(result["outcome"], ("completed", "stopped"), result)
        merge_calls = [c for c in self.gh_calls() if c["argv"][:2] == ["pr", "merge"]]
        self.assertEqual(merge_calls, [])
        self.assertEqual(len(self.gh_prs()), 1)
        self.assertEqual(self.gh_prs()[0]["state"], "OPEN")

    def test_02b_timed_out_merge_question_never_merges_and_leaves_pr_open(self):
        result = self.run_crew(
            agents=[
                self._default_specify(),
                self._default_write_tests(),
                self._default_implement(),
                self._default_review(),
            ],
            thread_answers=[
                self.q.answer("Approve"),
                self.q.timeout(),
            ],
            pr_waits=[{"state": "open", "checks": "passing"}],
        )
        self.assertIn(result["outcome"], ("completed", "stopped"), result)
        merge_calls = [c for c in self.gh_calls() if c["argv"][:2] == ["pr", "merge"]]
        self.assertEqual(merge_calls, [])
        self.assertEqual(len(self.gh_prs()), 1)
        self.assertEqual(self.gh_prs()[0]["state"], "OPEN")

    def test_02c_withdrawn_merge_question_never_merges_and_leaves_pr_open(self):
        result = self.run_crew(
            agents=[
                self._default_specify(),
                self._default_write_tests(),
                self._default_implement(),
                self._default_review(),
            ],
            thread_answers=[
                self.q.answer("Approve"),
                self.q.withdrawn(),
            ],
            pr_waits=[{"state": "open", "checks": "passing"}],
        )
        self.assertIn(result["outcome"], ("completed", "stopped"), result)
        merge_calls = [c for c in self.gh_calls() if c["argv"][:2] == ["pr", "merge"]]
        self.assertEqual(merge_calls, [])
        self.assertEqual(len(self.gh_prs()), 1)
        self.assertEqual(self.gh_prs()[0]["state"], "OPEN")

    # 3. When the PR head changes between the question and the answer, nothing is merged and a new question shows the new commit.
    def test_03_head_change_between_question_and_answer_reasks_without_merging(self):
        new_sha_marker = self.root / "new_sha.txt"
        push_cmd = self._push_external_commit_script(new_sha_marker)
        result = self.run_crew(
            agents=[
                self._default_specify(),
                self._default_write_tests(),
                self._default_implement(),
                self._default_review(),
                self._default_review(),
            ],
            thread_answers=[
                self.q.answer("Approve"),
                self.q.answer("Merge", before_answer={"cmd": push_cmd, "cwd": str(self.root)}),
                self.q.answer("Hold"),
            ],
            pr_waits=[
                {"state": "open", "checks": "passing"},
                {"state": "open", "checks": "passing"},
            ],
        )
        self.assertIn(result["outcome"], ("completed", "stopped"), result)
        self.assertTrue(new_sha_marker.exists(), "External push did not run")
        new_sha = new_sha_marker.read_text(encoding="utf-8").strip()

        merge_cards = self.q.merge_cards()
        self.assertEqual(len(merge_cards), 2, self.q.sent_cards())
        self.assertNotIn(new_sha[:7], merge_cards[0]["message"])
        self.assertIn(new_sha[:7], merge_cards[1]["message"])
        self.assertNotIn("External update", merge_cards[0]["message"])
        self.assertIn(f"{new_sha[:7]} External update (Other Author)", merge_cards[1]["message"])

        self.assertEqual(len(self.gh_prs()), 1)
        self.assertEqual(self.gh_prs()[0]["state"], "OPEN")

    # 4. Failing PR checks never lead to a merge.
    def test_04_failing_pr_checks_never_merge(self):
        result = self.run_crew(
            agents=[
                self._default_specify(),
                self._default_write_tests(),
                self._default_implement(),
                self._default_review(),
            ],
            thread_answers=[
                self.q.answer("Approve"),
                self.q.answer("Leave the PR open"),
            ],
            pr_waits=[{"state": "open", "checks": "failing"}],
        )
        self.assertEqual(result["outcome"], "stopped", result)
        self.assertEqual(self.q.merge_cards(), [])
        merge_calls = [c for c in self.gh_calls() if c["argv"][:2] == ["pr", "merge"]]
        self.assertEqual(merge_calls, [])
        self.assertEqual(len(self.gh_prs()), 1)
        self.assertEqual(self.gh_prs()[0]["state"], "OPEN")

    # 5a. Send back (custom text reason) passes the reason to the implementer's thread,
    #     then check, review and PR checks run again before the next question.
    def test_05a_send_back_custom_reason_continues_implementer_then_rechecks_reviews_and_waits(self):
        send_back_reason = "Handle empty input without crashing"
        result = self.run_crew(
            agents=[
                self._default_specify(),
                self._default_write_tests(),
                self._default_implement(record_timeline=True),
                self._default_review(record_timeline=True),
                {
                    "match": "^(fix|implement)",
                    "continued": True,
                    "edits": {"feature.txt": "implemented after send back\n"},
                    "command": self._timeline_cmd("agent", "send-back-fix"),
                    "value": {
                        "summary": "Handled empty input",
                        "files": ["feature.txt"],
                        "checks": [{"command": "python3 check.py", "exitCode": 0}],
                        "deviations": [],
                        "blockedOn": "",
                    },
                },
                self._default_review(record_timeline=True),
            ],
            thread_answers=[
                self.q.answer("Approve"),
                # Custom text instead of an option label is treated as Send back with that reason.
                self.q.answer(send_back_reason),
                self.q.answer("Merge"),
            ],
            pr_waits=[
                {"state": "open", "checks": "passing"},
                {"state": "open", "checks": "passing"},
            ],
        )
        self.assertEqual(result["outcome"], "completed", result)

        merge_cards = self.q.merge_cards()
        self.assertEqual(len(merge_cards), 2, self.q.sent_cards())

        impl_events = [e for e in result["agents"] if e["name"].startswith("implement") and not e["continued"]]
        self.assertEqual(len(impl_events), 1)
        impl_thread = impl_events[0]["thread"]

        continued_agents = [e for e in result["agents"] if e["continued"]]
        self.assertGreaterEqual(len(continued_agents), 1, result["agents"])
        self.assertEqual(continued_agents[0]["thread"], impl_thread)
        self.assertIn(send_back_reason, continued_agents[0]["brief"])

        tl = self.q.timeline()
        first_merge_idx = next(i for i, e in enumerate(tl) if e["kind"] == "t3_send" and e["cardIndex"] == merge_cards[0]["index"])
        second_merge_idx = next(i for i, e in enumerate(tl) if e["kind"] == "t3_send" and e["cardIndex"] == merge_cards[1]["index"])
        between = tl[first_merge_idx + 1 : second_merge_idx]
        self.assertTrue(any(e["kind"] == "agent" and e["label"] == "send-back-fix" for e in between), between)
        self.assertTrue(any(e["kind"] == "agent" and e["label"] == "review" for e in between), between)

        self.assertGreaterEqual(len(result["prWaits"]), 2)
        self.assertGreaterEqual(self.check_run_count(), 3)

        merge_calls = [c["argv"] for c in self.gh_calls() if c["argv"][:2] == ["pr", "merge"]]
        self.assertEqual(len(merge_calls), 1)
        self.assertEqual(self.gh_prs()[0]["state"], "MERGED")

    # 5b. A bare "Send back" leads to a follow-up question for the reason, then continues the implementer.
    def test_05b_bare_send_back_asks_for_reason_then_continues_implementer(self):
        reason_text = "Fix the empty input crash"
        result = self.run_crew(
            agents=[
                self._default_specify(),
                self._default_write_tests(),
                self._default_implement(record_timeline=True),
                self._default_review(record_timeline=True),
                {
                    "match": "^(fix|implement)",
                    "continued": True,
                    "edits": {"feature.txt": "implemented after bare send back\n"},
                    "command": self._timeline_cmd("agent", "send-back-fix"),
                    "value": {
                        "summary": "Fixed empty input crash",
                        "files": ["feature.txt"],
                        "checks": [{"command": "python3 check.py", "exitCode": 0}],
                        "deviations": [],
                        "blockedOn": "",
                    },
                },
                self._default_review(record_timeline=True),
            ],
            thread_answers=[
                self.q.answer("Approve"),
                self.q.answer("Send back"),
                self.q.answer(reason_text),
                self.q.answer("Merge"),
            ],
            pr_waits=[
                {"state": "open", "checks": "passing"},
                {"state": "open", "checks": "passing"},
            ],
        )
        self.assertEqual(result["outcome"], "completed", result)
        # Expect 4 cards: plan, merge #1, reason follow-up, merge #2.
        self.assertEqual(len(self.q.sent_cards()), 4, self.q.sent_cards())
        continued_agents = [e for e in result["agents"] if e["continued"]]
        self.assertGreaterEqual(len(continued_agents), 1, result["agents"])
        self.assertIn(reason_text, continued_agents[0]["brief"])
        self.assertEqual(self.gh_prs()[0]["state"], "MERGED")

    # 6. Replaying after the PR step was cut off between its effect and its journal entry opens no second PR and makes no second commit.
    def test_06_replay_after_pr_step_cutoff_opens_no_second_pr_or_commit(self):
        cutoff_file = self.root / "pr_cutoff.marker"
        cutoff_once = self.root / "pr_cutoff.once"

        first = self.run_crew(
            run_id="run-replay-1",
            agents=[
                self._default_specify(),
                self._default_write_tests(),
                self._default_implement(),
                self._default_review(),
            ],
            thread_answers=[
                self.q.answer("Approve"),
                self.q.answer("Merge"),
            ],
            pr_waits=[],
            cutoff_file=cutoff_file,
            cutoff_once=cutoff_once,
        )
        self.assertEqual(first["outcome"], "cut_off", first)
        self.assertEqual(len(self.gh_prs()), 1)
        branches_before = {k: v for k, v in self.remote_branches().items() if k != "main"}
        self.assertEqual(len(branches_before), 1)
        pr_branch = next(iter(branches_before))
        commits_before = int(
            self._git(["--git-dir", str(self.bare), "rev-list", "--count", f"main..{pr_branch}"]).stdout.strip()
        )
        self.assertEqual(commits_before, 1)

        # Replay with the journal saved before the PR step was journaled, preserving T3 thread state.
        second = self.run_crew(
            run_id="run-replay-1",
            journal=first["journal"],
            agents=[],
            pr_waits=[{"state": "open", "checks": "passing"}],
            preserve_t3_state=True,
        )
        self.assertEqual(second["outcome"], "completed", second)

        create_calls = [c for c in self.gh_calls() if c["argv"][:2] == ["pr", "create"]]
        self.assertEqual(len(create_calls), 1, f"Expected 1 gh pr create call, got {create_calls}")
        self.assertEqual(len(self.gh_prs()), 1)

        commits_after = int(
            self._git(["--git-dir", str(self.bare), "rev-list", "--count", f"main..{pr_branch}"]).stdout.strip()
        )
        self.assertEqual(commits_after, 1)
        self.assertEqual(self.gh_prs()[0]["state"], "MERGED")

    # 7. The commit has no Co-authored-by trailer, and nothing is pushed to the default branch.
    def test_07_no_coauthored_trailer_and_default_branch_untouched(self):
        result = self.run_crew(
            agents=[
                self._default_specify(),
                self._default_write_tests(),
                self._default_implement(),
                self._default_review(),
            ],
            thread_answers=[
                self.q.answer("Approve"),
                self.q.answer("Hold"),
            ],
            pr_waits=[{"state": "open", "checks": "passing"}],
        )
        self.assertIn(result["outcome"], ("completed", "stopped"), result)

        branches = self.remote_branches()
        self.assertEqual(branches["main"], self.initial_main_sha)
        feature_branches = [b for b in branches if b != "main"]
        self.assertEqual(len(feature_branches), 1)

        log_body = self._git(
            ["--git-dir", str(self.bare), "log", "--format=%B", f"{self.initial_main_sha}..{feature_branches[0]}"]
        ).stdout
        self.assertTrue(log_body.strip(), "Expected at least one commit on feature branch")
        self.assertNotIn("co-authored-by", log_body.lower())

    # 8. The question's text always has a "Not verified" part, also when the list is empty.
    def test_08_merge_question_always_has_not_verified_section(self):
        for label, not_verified in (("empty", []), ("non-empty", ["Manual UI smoke test"])):
            with self.subTest(not_verified=label):
                self.setUp()
                self.run_crew(
                    agents=[
                        self._default_specify(),
                        self._default_write_tests(),
                        self._default_implement(),
                        self._default_review(not_verified=not_verified),
                    ],
                    thread_answers=[
                        self.q.answer("Approve"),
                        self.q.answer("Hold"),
                    ],
                    pr_waits=[{"state": "open", "checks": "passing"}],
                )
                merge_cards = self.q.merge_cards()
                self.assertEqual(len(merge_cards), 1, self.q.sent_cards())
                body = merge_cards[0]["message"]
                self.assertIn("not verified", body.lower(), body)
                for item in not_verified:
                    self.assertIn(item, body)

    # 9. A question from specify stops for the owner's answer before any implementer starts,
    #    and the owner's words reach the task file verbatim.
    def test_09_specify_question_waits_for_owner_and_reaches_task_file_verbatim(self):
        owner_request = "Add structured logging to the demo tool."
        owner_answer = "JSON lines with UTC timestamps"
        result = self.run_crew(
            request=owner_request,
            agents=[
                self._default_specify(
                    questions=[
                        {
                            "title": "Which output format should the logger use?",
                            "choices": [owner_answer, "Plain text"],
                        }
                    ]
                ),
                self._default_write_tests(),
                self._default_implement(record_timeline=True),
                self._default_review(),
            ],
            thread_answers=[
                self.q.answer(owner_answer),
                self.q.answer("Approve"),
                self.q.answer("Hold"),
            ],
            pr_waits=[{"state": "open", "checks": "passing"}],
        )
        self.assertIn(result["outcome"], ("completed", "stopped"), result)

        tl = self.q.timeline()
        first_reply_idx = next(i for i, e in enumerate(tl) if e["kind"] == "t3_reply" and e["cardIndex"] == 0)
        impl_idx = next(i for i, e in enumerate(tl) if e["kind"] == "agent" and e["label"] == "implement")
        self.assertLess(first_reply_idx, impl_idx)

        self.assertTrue(self.plan_log.exists(), "plan-workers was never called")
        plan_calls = [json.loads(line) for line in self.plan_log.read_text(encoding="utf-8").splitlines() if line.strip()]
        task_path_str = plan_calls[0].get("task_path")
        self.assertTrue(task_path_str, "plan-workers was not passed --task")
        task_path = Path(task_path_str).resolve()
        self.assertFalse(task_path.is_relative_to(self.repo), f"Task file must be outside repo: {task_path}")

        self.assertTrue(self.plan_task_copy.exists(), "Captured task file missing")
        task_text = self.plan_task_copy.read_text(encoding="utf-8")
        self.assertIn(owner_request, task_text)
        self.assertIn(owner_answer, task_text)

    # 10. Rejecting the launch plan starts no implementer.
    def test_10_rejecting_launch_plan_starts_no_implementer(self):
        result = self.run_crew(
            agents=[
                self._default_specify(),
            ],
            thread_answers=[
                self.q.answer("Reject"),
            ],
            pr_waits=[],
        )
        self.assertEqual(result["outcome"], "stopped", result)
        started_impl = [a for a in result["agents"] if a["name"].startswith(("implement", "write-tests"))]
        self.assertEqual(started_impl, [])
        self.assertEqual(self.gh_prs(), [])
        self.assertEqual(list(self.remote_branches().keys()), ["main"])

    # 11. An answer created by an agent never merges.
    def test_11_agent_created_answer_never_merges(self):
        result = self.run_crew(
            agents=[
                self._default_specify(),
                self._default_write_tests(),
                self._default_implement(),
                self._default_review(),
            ],
            thread_answers=[
                self.q.answer("Approve"),
                self.q.agent_answer("Merge"),
            ],
            pr_waits=[{"state": "open", "checks": "passing"}],
        )
        self.assertIn(result["outcome"], ("completed", "stopped"), result)
        merge_calls = [c for c in self.gh_calls() if c["argv"][:2] == ["pr", "merge"]]
        self.assertEqual(merge_calls, [])
        self.assertEqual(len(self.gh_prs()), 1)
        self.assertEqual(self.gh_prs()[0]["state"], "OPEN")

    # 12. An answer to another or older question never merges.
    def test_12_answer_to_other_or_older_question_never_merges(self):
        result = self.run_crew(
            agents=[
                self._default_specify(),
                self._default_write_tests(),
                self._default_implement(),
                self._default_review(),
            ],
            thread_answers=[
                self.q.answer("Approve"),
                self.q.wrong_question_answers("Merge", previous_card_index=0),
            ],
            pr_waits=[{"state": "open", "checks": "passing"}],
        )
        self.assertIn(result["outcome"], ("completed", "stopped"), result)
        merge_calls = [c for c in self.gh_calls() if c["argv"][:2] == ["pr", "merge"]]
        self.assertEqual(merge_calls, [])
        self.assertEqual(len(self.gh_prs()), 1)
        self.assertEqual(self.gh_prs()[0]["state"], "OPEN")

    # 13. Nothing is sent while the thread has an open question.
    def test_13_nothing_sent_while_thread_has_open_question(self):
        result = self.run_crew(
            agents=[
                self._default_specify(),
            ],
            thread_answers=[
                self.q.answer("Reject"),
            ],
            pending_count=1,
            pending_polls=2,
            pr_waits=[],
        )
        self.assertEqual(result["outcome"], "stopped", result)
        calls = self.q.calls()
        send_indices = [i for i, c in enumerate(calls) if c.get("cmd") == "thread_send"]
        self.assertGreaterEqual(len(send_indices), 1, calls)
        first_send = send_indices[0]
        shows_before_send = [c for c in calls[:first_send] if c.get("cmd") == "thread_show"]
        self.assertGreaterEqual(len(shows_before_send), 3, calls[:first_send])
        self.assertTrue(any(c["pendingRequestCount"] > 0 for c in shows_before_send), shows_before_send)
        self.assertEqual(shows_before_send[-1]["pendingRequestCount"], 0, shows_before_send)
        # Ensure no thread_send ever occurred while pendingRequestCount was > 0.
        last_pending = None
        for c in calls:
            if c.get("cmd") == "thread_show":
                last_pending = c["pendingRequestCount"]
            elif c.get("cmd") == "thread_send":
                self.assertEqual(last_pending, 0, f"Sent card while pendingRequestCount={last_pending}: {calls}")

    # --- crew-watch: the main thread hears how a run ended, and when it is stuck ---

    CREW_RUN = "run-crew-1"
    PR_URL = "https://github.com/example/repo/pull/1"

    def _shown(self, status, *, detail=None, result=None, resumes_at=None, updated_at="2026-01-01T00:00:00.000Z", steps=()):
        ended = status in ("completed", "stopped", "skipped", "cancelled")
        return {
            "run": {
                "runId": self.CREW_RUN, "workflow": "crew", "status": status, "detail": detail, "result": result,
                "resumesAt": resumes_at, "updatedAt": updated_at, "endedAt": updated_at if ended else None,
            },
            "steps": [
                {"name": name, "kind": "step", "status": step_status, "detail": None, "result": value}
                for name, step_status, value in steps
            ],
        }

    def _watch(self, shows, *, journal=None, payload=None, configure=True, cutoff_file=None, pending_polls=0):
        if configure:
            self.q.configure([], pending_count=1 if pending_polls else 0, pending_polls=pending_polls)
            self.q.update_state(workflowShows=shows, noticeCutoffFile=str(cutoff_file) if cutoff_file else None)
        return self.run_crew(
            workflow_name="crew-watch",
            payload={"run": self.CREW_RUN, "thread": self.q.thread_id, "about": "Add feature.txt", **(payload or {})},
            run_id="run-watch-1",
            journal=journal,
            cutoff_file=cutoff_file,
            preserve_t3_state=True,
        )

    # 14. A merged run starts one watcher, whose one notice says so and links the PR.
    def test_14_merged_run_gives_one_notice_with_the_pr(self):
        crew = self.run_crew(
            agents=[self._default_specify(), self._default_write_tests(), self._default_implement(), self._default_review()],
            thread_answers=[self.q.answer("Approve"), self.q.answer("Merge")],
            pr_waits=[{"state": "open", "checks": "passing"}],
        )
        self.assertEqual(crew["outcome"], "completed", crew)
        self.assertEqual([s["workflow"] for s in crew["started"]], ["crew-watch"])
        self.assertIn(self.CREW_RUN, crew["started"][0]["key"])
        first_step = next(e for e in crew["events"] if e["type"] in ("step", "agent"))
        self.assertIn("watch", first_step["name"])
        self.assertEqual(crew["started"][0]["payload"]["run"], self.CREW_RUN)

        steps = [(n, "completed", j.get("value")) for n, j in crew["journal"].items() if isinstance(j, dict) and j.get("kind") == "step"]
        result = self._watch(
            [self._shown("running"), self._shown("completed", result=crew["value"], steps=steps)],
            payload=crew["started"][0]["payload"],
        )
        self.assertEqual(result["outcome"], "completed", result)
        notices = self.q.notices()
        self.assertEqual(len(notices), 1, notices)
        self.assertIn("Merged", notices[0])
        self.assertNotIn("Not merged", notices[0])
        self.assertIn(self.PR_URL, notices[0])
        self.assertEqual(self.q.sent_cards(), [])

    # 15. A run that ended without a merge gives one notice with the reason, and the PR when there is one.
    def test_15_unmerged_endings_give_one_notice_with_the_reason(self):
        pr = [("open-pr", "completed", self.PR_URL)]
        cases = {
            "stopped": (self._shown("stopped", detail="The checks are red"), "The checks are red", False),
            "stopped with a PR": (self._shown("stopped", detail="The checks are red", steps=pr), "The checks are red", True),
            "cancelled": (self._shown("cancelled", detail="Not needed any more", steps=pr), "Not needed any more", True),
            "held": (self._shown("completed", result={"result": "open", "why": "the answer was Hold", "pr": self.PR_URL}, steps=pr),
                     "the answer was Hold", True),
        }
        for label, (shown, reason, has_pr) in cases.items():
            with self.subTest(label):
                result = self._watch([shown])
                self.assertEqual(result["outcome"], "completed", result)
                notices = self.q.notices()
                self.assertEqual(len(notices), 1, notices)
                self.assertIn(reason, notices[0])
                self.assertIn("Not merged", notices[0])
                self.assertEqual(self.PR_URL in notices[0], has_pr, notices[0])

    # 15b. A run cancelled right after its merge is still reported as merged.
    def test_15b_cancelled_after_the_merge_says_merged(self):
        self._watch([self._shown("cancelled", detail="late", steps=[
            ("open-pr", "completed", self.PR_URL), ("merge-pr-1", "completed", {"state": "merged", "detail": ""})])])
        self.assertEqual(len(self.q.notices()), 1)
        self.assertNotIn("Not merged", self.q.notices()[0])

    # 16. Each pause that needs a person gives one notice, and the watcher goes on to the end.
    def test_16_pause_for_a_person_gives_one_notice_per_pause(self):
        def paused(at):
            return self._shown("paused", detail="git push exited 1", updated_at=at, steps=[("push-1", "failed", None)])
        first, second = "2026-01-01T01:00:00.000Z", "2026-01-01T02:00:00.000Z"
        # Every pause is seen several times: by the looks, and once more right before its notice is sent.
        result = self._watch([paused(first)] * 5 + [self._shown("running")] + [paused(second)] * 5 + [self._shown("stopped", detail="gone")])
        self.assertEqual(result["outcome"], "completed", result)
        notices = self.q.notices()
        self.assertEqual(len(notices), 3, notices)
        for notice in notices[:2]:
            self.assertIn("git push exited 1", notice)
            self.assertIn("push-1", notice)
            self.assertIn(f"t3 workflow resume {self.CREW_RUN}", notice)
        self.assertIn("gone", notices[2])

    # 17. A pause that T3 ends by itself gives no notice, and neither does ordinary progress.
    def test_17_pause_with_a_planned_resume_gives_no_notice(self):
        planned = self._shown("paused", detail="flaky", resumes_at="2026-01-01T00:05:00.000Z")
        self._watch([self._shown("running"), planned, planned, self._shown("waiting"), self._shown("stopped", detail="the end")])
        notices = self.q.notices()
        self.assertEqual(len(notices), 1, notices)
        self.assertIn("the end", notices[0])

    # 17b. A pause that ended while its notice waited for the thread is old news.
    def test_17b_pause_that_is_over_before_the_thread_is_free_gives_no_notice(self):
        self._watch(
            [self._shown("paused", detail="old news"), self._shown("running"), self._shown("stopped", detail="the end")],
            pending_polls=2,
        )
        notices = self.q.notices()
        self.assertEqual(len(notices), 1, notices)
        self.assertNotIn("old news", notices[0])

    # 18. No notice is sent while a question is open.
    def test_18_no_notice_while_a_question_is_open(self):
        self._watch([self._shown("stopped", detail="x")], pending_polls=3)
        self.assertEqual(len(self.q.notices()), 1)
        last_pending, busy_looks = None, 0
        for call in self.q.calls():
            if call["cmd"] == "thread_show":
                last_pending = call["pendingRequestCount"]
                busy_looks += last_pending > 0
            elif call["cmd"] == "thread_send":
                self.assertEqual(last_pending, 0)
        self.assertGreaterEqual(busy_looks, 2)

    # 19. A cut-off between sending a notice and its journal entry does not send it twice.
    def test_19_cutoff_after_sending_a_notice_sends_no_second_one(self):
        shows = [self._shown("stopped", detail="x")]
        first = self._watch(shows, cutoff_file=self.root / "notice.cut")
        self.assertEqual(first["outcome"], "cut_off", first)
        self.assertEqual(len(self.q.notices()), 1)
        second = self._watch(shows, journal=first["journal"], configure=False)
        self.assertEqual(second["outcome"], "completed", second)
        self.assertEqual(len(self.q.notices()), 1)

    # 20. A watcher that cannot start does not stop the change, and the owner is told that nobody watches.
    def test_20_change_goes_on_without_a_watcher(self):
        result = self.run_crew(
            agents=[self._default_specify(), self._default_write_tests(), self._default_implement(), self._default_review()],
            thread_answers=[self.q.answer("Approve"), self.q.answer("Merge")],
            pr_waits=[{"state": "open", "checks": "passing"}],
            fail_start="no such workflow",
        )
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(result["started"], [])
        self.assertEqual(self.gh_prs()[0]["state"], "MERGED")
        self.assertIn("no watcher", self.q.sent_cards()[0]["message"].lower())

    def _quick_t3(self, shown):
        """A shell stand-in for `t3`: these tests look thousands of times."""
        run, thread, sent = self.root / "run.json", self.root / "thread.json", self.root / "sent.txt"
        run.write_text(json.dumps(shown), encoding="utf-8")
        thread.write_text(json.dumps({"thread": {"status": "idle", "pendingRequestCount": 0}, "messages": []}), encoding="utf-8")
        _make_executable(self.q.bin_path, f"""#!/bin/sh
case "$1 $2" in
  "workflow show") [ -s '{run}' ] && exec cat '{run}'; echo "no such run" >&2; exit 1 ;;
  "thread show") exec cat '{thread}' ;;
  "thread send") for last; do :; done; printf '%s\\n@@' "$last" >> '{sent}'; echo '{{}}' ;;
esac
""")
        return run, lambda: sent.read_text(encoding="utf-8").split("@@")[:-1] if sent.exists() else []

    # 21. A watcher hands over to the next one, which knows the pause that was already reported.
    # 22. A watcher that gives up says so: after its last turn, or when it cannot read the run.
    # Both need a week of looks, so the last watcher replays the looks of the first one from its journal.
    def test_21_22_long_run_is_handed_over_and_the_last_watcher_says_it_gives_up(self):
        _, sent = self._quick_t3(self._shown("paused", detail="stuck", updated_at="2026-01-01T01:00:00.000Z"))
        result = self._watch([])
        self.assertEqual(len(sent()), 1, sent())
        self.assertEqual(len(result["started"]), 1)
        follower = result["started"][0]
        self.assertEqual(follower["workflow"], "crew-watch")
        self.assertIn(self.CREW_RUN, follower["key"])
        delays = [e["duration"] for e in result["events"] if e["type"] == "sleep"]
        self.assertEqual((delays[0], delays[-1]), ("15 seconds", "5 minutes"))

        (self.root / "sent.txt").unlink()
        looks = {name: entry for name, entry in result["journal"].items() if name != "hand-over"}
        last = self._watch([], journal=looks, payload={"part": 1000000})
        self.assertEqual(last["started"], [])
        self.assertEqual(len(sent()), 1, sent())
        self.assertIn(f"t3 workflow show {self.CREW_RUN}", sent()[0])

        self._quick_t3(self._shown("stopped", detail="gone"))
        (self.root / "sent.txt").unlink()
        self._watch([], payload=follower["payload"])
        self.assertEqual(len(sent()), 1, sent())
        self.assertNotEqual(follower["payload"].get("noticed"), None)

    def test_22b_watcher_that_cannot_read_the_run_says_so(self):
        run, sent = self._quick_t3(self._shown("running"))
        run.write_text("", encoding="utf-8")
        self._watch([])
        self.assertEqual(len(sent()), 1, sent())
        self.assertIn("no such run", sent()[0])

    # --- fixes after the cross-family review ---

    def _fix(self, *, edits=None, command=None, **value):
        """What the implementer does when its thread is continued."""
        return {
            "match": "^(fix|resolve)",
            "continued": True,
            "edits": edits or {},
            **({"command": command} if command else {}),
            "value": {"summary": "Fixed it", "files": ["feature.txt"], "checks": [], "deviations": [], "blockedOn": "", **value},
        }

    def _bad_review(self):
        entry = self._default_review()
        entry["value"]["findings"] = [{"location": "feature.txt:1", "severity": "should-fix", "problem": "The word is wrong"}]
        return entry

    def _change(self, *more, answers, waits=("passing",), implement=None, review=None):
        """One run through the default agents, then `more`. The launch plan is approved."""
        return self.run_crew(
            agents=[
                self._default_specify(), self._default_write_tests(), implement or self._default_implement(),
                *([self._default_review()] if review is None else review), *more,
            ],
            thread_answers=[self.q.answer("Approve"), *(self.q.answer(a) for a in answers)],
            pr_waits=[{"timeout": True} if w == "timeout" else {"state": "open", "checks": w} for w in waits],
        )

    def _script_checks(self, *lists):
        (self.root / "gh_checks.json").write_text(json.dumps(lists), encoding="utf-8")

    def _push_main_cmd(self, name, content):
        """Somebody else merges a change into the default branch."""
        script = self.root / "push_main.sh"
        script.write_text(
            f"set -e; d=$(mktemp -d); git clone -q '{self.bare}' $d; cd $d; printf '{content}' > {name}; git add {name}\n"
            "git -c user.name=Other -c user.email=other@example.com commit -qm 'Other change'; git push -q origin main; rm -rf $d\n",
            encoding="utf-8",
        )
        return ["bash", str(script)]

    def _bare_git(self, *args):
        return self._git(["--git-dir", str(self.bare), *args]).stdout.strip()

    def _pr_branch(self):
        return next(b for b in self.remote_branches() if b != "main")

    def _merge_calls(self):
        return [c for c in self.gh_calls() if c["argv"][:2] == ["pr", "merge"]]

    def _review_bases(self):
        calls = [json.loads(l)["argv"] for l in self.review_log.read_text(encoding="utf-8").splitlines()]
        return [argv[argv.index("--base") + 1] for argv in calls]

    # 23. Findings that remain after the automatic fixes are the owner's decision, before delivery.
    def test_23a_open_findings_ask_before_delivery_and_lead_the_merge_card(self):
        rounds = [self._bad_review(), self._fix(), self._bad_review(), self._fix(), self._bad_review()]
        result = self._change(review=rounds, answers=["Open the PR anyway", "Hold"])
        self.assertEqual(result["outcome"], "completed", result)
        asked = self.q.sent_cards()[1]["message"]
        for text in ("Fix again", "Open the PR anyway", "Stop", "The word is wrong"):
            self.assertIn(text, asked)
        card = self.q.merge_cards()[0]["message"]
        self.assertIn("The word is wrong", card)
        self.assertLess(card.index("The word is wrong"), card.index("## What changed"))

    def test_23b_fix_again_and_typed_text_go_to_the_implementer(self):
        for answer in ("Fix again", "Use the word of the request"):
            with self.subTest(answer):
                self.setUp()
                rounds = [self._bad_review(), self._fix(), self._bad_review(), self._fix(), self._bad_review(), self._fix(), self._default_review()]
                result = self._change(review=rounds, answers=[answer, "Hold"])
                self.assertEqual(result["outcome"], "completed", result)
                last = [a for a in result["agents"] if a["continued"]][-1]
                self.assertIn("The word is wrong", last["brief"])
                self.assertNotIn("The word is wrong", self.q.merge_cards()[0]["message"])
                if answer != "Fix again":
                    self.assertIn(answer, last["brief"])
                    # The next reviewer must know the owner's words too.
                    task = next((self.home / ".local/state/coding-rules/crew").glob("*/task.md"))
                    self.assertIn(answer, task.read_text(encoding="utf-8"))

    def test_23c_stop_opens_no_pr(self):
        rounds = [self._bad_review(), self._fix(), self._bad_review(), self._fix(), self._bad_review()]
        result = self._change(review=rounds, answers=["Stop"], waits=())
        self.assertEqual(result["outcome"], "stopped", result)
        self.assertEqual(self.gh_prs(), [])

    # 24. A reviewer that fails after it edited files stops the run.
    def test_24_failed_reviewer_that_changed_files_stops_the_run(self):
        broken = {"prefix": "review", "outcome": "failed", "reason": "login refused", "edits": {"feature.txt": "implemented by the reviewer\n"}}
        result = self._change(review=[broken, self._default_review()], answers=["Hold"])
        self.assertEqual(result["outcome"], "stopped", result)
        self.assertIn("changed files", result["reason"])
        self.assertEqual(self.gh_prs(), [])

    # 25. The check and the review see the change on top of the current default branch.
    def test_25a_moved_base_is_merged_in_before_check_and_review(self):
        implement = self._default_implement()
        implement["command"] = self._push_main_cmd("other.txt", "other")
        result = self._change(implement=implement, answers=["Hold"])
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual([a for a in result["agents"] if a["continued"]], [])
        main = self.remote_branches()["main"]
        self.assertNotEqual(main, self.initial_main_sha)
        self.assertEqual(self._review_bases(), [main])
        self._bare_git("merge-base", "--is-ancestor", main, self._pr_branch())
        self.assertEqual(self._bare_git("diff", "--name-only", main, self._pr_branch()).splitlines(), ["feature.txt", "test_feature.py"])
        # One red run of the new tests and one check: the merge costs no extra round.
        self.assertEqual(self.check_run_count(), 2)

    def test_25b_conflicts_go_to_the_implementer_and_survive_a_replay(self):
        implement = self._default_implement()
        implement["command"] = self._push_main_cmd("feature.txt", "their word\\n")
        unresolved = self._change(self._fix(), implement=implement, review=[], answers=[], waits=())
        self.assertEqual(unresolved["outcome"], "stopped", unresolved)
        self.assertIn("feature.txt", unresolved["reason"])
        brief = [a for a in unresolved["agents"] if a["continued"]][0]["brief"]
        self.assertIn("feature.txt", brief)

        # As after a cut-off right after the merge: the worktree has the conflict, the journal does not.
        names = list(unresolved["journal"])
        cut = next(i for i, name in enumerate(names) if name.startswith("update-base"))
        journal = {n: unresolved["journal"][n] for n in names[:cut] + ["__threads__"]}
        self.q.update_state(scriptedAnswers=[self.q.answer("Hold")])
        result = self.run_crew(
            agents=[self._fix(edits={"feature.txt": "implemented and their word\n"}, command="git add feature.txt"), self._default_review()],
            pr_waits=[{"state": "open", "checks": "passing"}],
            journal=journal,
            preserve_t3_state=True,
        )
        self.assertEqual(result["outcome"], "completed", result)
        main = self.remote_branches()["main"]
        self._bare_git("merge-base", "--is-ancestor", main, self._pr_branch())
        self.assertEqual(self._bare_git("show", f"{self._pr_branch()}:feature.txt"), "implemented and their word")
        self.assertEqual(self._review_bases(), [main])

    # 26. Checks that do not pass are the owner's decision, not the end of the run.
    FAILED = [{"name": "unit", "bucket": "pass", "required": True}, {"name": "lint", "bucket": "fail", "required": True}]
    PASSED = [{"name": "unit", "bucket": "pass", "required": True}, {"name": "lint", "bucket": "skipping", "required": True}]

    def test_26a_fix_the_checks_goes_through_check_review_and_delivery(self):
        for answer in ("Fix the checks", "Only the lint rule is wrong"):
            with self.subTest(answer):
                self.setUp()
                self._script_checks(self.FAILED, self.PASSED)
                result = self._change(
                    self._fix(edits={"feature.txt": "implemented, linted\n"}), self._default_review(),
                    answers=[answer, "Merge"], waits=("failing", "passing"),
                )
                self.assertEqual(result["outcome"], "completed", result)
                asked = self.q.sent_cards()[1]["message"]
                for text in ("Fix the checks", "Look again", "Leave the PR open", "lint", "https://ci.example/lint"):
                    self.assertIn(text, asked)
                self.assertNotIn("https://ci.example/unit", asked)
                brief = [a for a in result["agents"] if a["continued"]][0]["brief"]
                self.assertIn("https://ci.example/lint", brief)
                if answer != "Fix the checks":
                    self.assertIn(answer, brief)
                self.assertEqual(len(self._review_bases()), 2)
                self.assertEqual(self.check_run_count(), 3)
                self.assertEqual(self.gh_prs()[0]["state"], "MERGED")

    def test_26b_look_again_after_a_timeout(self):
        self._script_checks([{"name": "slow", "bucket": "pending", "required": True}], self.PASSED)
        result = self._change(answers=["Look again", "Merge"], waits=("timeout", "passing"))
        self.assertEqual(result["outcome"], "completed", result)
        self.assertIn("slow", self.q.sent_cards()[1]["message"])
        self.assertEqual(self.gh_prs()[0]["state"], "MERGED")

    def test_26c_checks_that_turn_red_after_merge_was_pressed_ask_again(self):
        self._script_checks(self.PASSED, self.FAILED)
        result = self._change(answers=["Merge", "Leave the PR open"], waits=("passing", "failing"))
        self.assertEqual(result["outcome"], "stopped", result)
        self.assertEqual(len(self.q.sent_cards()), 3)
        self.assertIn("lint", self.q.sent_cards()[2]["message"])
        self.assertEqual(self._merge_calls(), [])

    def test_26d_pr_without_checks_is_never_merged(self):
        self._script_checks([])
        result = self._change(answers=[], waits=("none",))
        self.assertEqual(result["outcome"], "stopped", result)
        self.assertIn("no checks", result["reason"])
        self.assertEqual(self.gh_prs()[0]["state"], "OPEN")

    def _plan_without_review(self):
        """A plan for a small documentation change: no review, and no test writer."""
        for directory in (self.local_bin, self.scripts_dir):
            path = directory / "plan-workers"
            text = path.read_text(encoding="utf-8").replace('"decision": "required"', '"decision": "none"')
            path.write_text(text.replace("print(json.dumps(plan))", "plan['workers'].pop(0)\nprint(json.dumps(plan))"), encoding="utf-8")

    # 27. A plan without a review covers the approved change only, not what is changed after it.
    def test_27_change_after_a_send_back_is_reviewed_even_when_the_plan_needs_no_review(self):
        self._plan_without_review()
        result = self._change(
            self._fix(edits={"feature.txt": "implemented again\n"}), self._default_review(),
            review=[], answers=["Say it again", "Hold"], waits=("passing", "passing"),
        )
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(len(self._review_bases()), 1)
        first, second = self.q.merge_cards()
        self.assertIn("no review", first["message"])
        self.assertNotIn("no review", second["message"])

    # 28. The merge card has the newest picture of every view, and says what is missing.
    def test_28_pictures_of_all_reports_are_merged_per_view(self):
        implement = self._default_implement()
        implement["value"]["pictures"] = [
            {"view": "Home", "before": "/p/home-before.png", "after": "/p/home-1.png"},
            {"view": "Settings", "after": "/p/settings-1.png"},
        ]
        fix = self._fix(edits={"feature.txt": "implemented 2\n"}, pictures=[{"view": "Home", "after": "/p/home-2.png"}])
        self._change(fix, self._default_review(), implement=implement, answers=["Again", "Hold"], waits=("passing", "passing"))
        card = self.q.merge_cards()[1]["message"]
        for text in ("/p/home-2.png", "/p/home-before.png", "/p/settings-1.png", "none was given"):
            self.assertIn(text, card)
        self.assertNotIn("/p/home-1.png", card)
        self.assertNotIn("new view", card)

    def test_28b_card_says_when_there_are_no_pictures(self):
        self._change(answers=["Hold"])
        self.assertIn("No pictures were returned", self.q.merge_cards()[0]["message"])

    # 29. Optional checks count too, before the question and at the merge itself.
    def test_29_optional_checks_must_pass_or_be_skipped(self):
        required = {"name": "unit", "bucket": "pass", "required": True}
        red = [required, {"name": "optional", "bucket": "fail"}]
        self._script_checks(red)
        result = self._change(answers=["Leave the PR open"])
        self.assertEqual(result["outcome"], "stopped", result)
        self.assertEqual(self.q.merge_cards(), [])
        self.assertIn("optional", self.q.sent_cards()[1]["message"])

        self.setUp()
        # Still running at first: wait for it. Red again at the merge: do not merge, and ask.
        self._script_checks([required, {"name": "optional", "bucket": "pending"}], [required, {"name": "optional", "bucket": "pass"}], red)
        result = self._change(answers=["Merge", "Leave the PR open"], waits=("passing", "passing"))
        self.assertEqual(result["outcome"], "stopped", result)
        self.assertEqual(len(self.q.merge_cards()), 1)
        self.assertEqual(self._merge_calls(), [])

    # 30. A reproduction is run again, and the card shows the checks that the workers reported.
    def test_30_reported_checks_are_on_the_merge_card(self):
        implement = self._default_implement()
        implement["value"]["checks"].append({"command": "sh reproduce.sh", "exitCode": 7})
        result = self._change(implement=implement, answers=["Hold"])
        self.assertIn("reproduction", next(a for a in result["agents"] if a["name"] == "implement")["brief"])
        line = next(l for l in self.q.merge_cards()[0]["message"].splitlines() if "sh reproduce.sh" in l)
        self.assertIn("exit 7", line)
        self.assertIn("reported by the worker", line.lower())

    # --- fixes after the second review ---

    # 31. A commit from somebody else is checked and reviewed before the owner is asked about it.
    def test_31a_foreign_commit_is_merged_only_after_a_new_check_and_review(self):
        marker = self.root / "new_sha.txt"
        result = self.run_crew(
            agents=[
                self._default_specify(), self._default_write_tests(), self._default_implement(),
                self._default_review(record_timeline=True), self._default_review(record_timeline=True),
            ],
            thread_answers=[
                self.q.answer("Approve"),
                self.q.answer("Merge", before_answer={"cmd": self._push_external_commit_script(marker), "cwd": str(self.root)}),
                self.q.answer("Merge"),
            ],
            pr_waits=[{"state": "open", "checks": "passing"}] * 2,
        )
        self.assertEqual(result["outcome"], "completed", result)
        new_sha = marker.read_text(encoding="utf-8").strip()
        first, second = self.q.merge_cards()
        self.assertNotIn(new_sha[:7], first["message"])
        self.assertIn(new_sha[:7], second["message"])
        self.assertNotIn("not from this run", second["message"])
        timeline = self.q.timeline()
        sent = [i for i, e in enumerate(timeline) if e["kind"] == "t3_send" and e["cardIndex"] in (first["index"], second["index"])]
        self.assertIn("review", [e.get("label") for e in timeline[sent[0]:sent[1]]])
        self.assertEqual(self.check_run_count(), 3)
        self.assertEqual([_merge_sha_from_argv(c["argv"]) for c in self._merge_calls()], [new_sha])
        self.assertEqual(self.gh_prs()[0]["mergedHeadOid"], new_sha)

    def test_31b_rewritten_branch_stops_the_run(self):
        script = self.root / "rewrite.sh"
        script.write_text(
            f"set -e; d=$(mktemp -d); git clone -q '{self.bare}' $d; cd $d; echo other > other.txt; git add other.txt\n"
            "git -c user.name=Other -c user.email=other@example.com commit -qm 'Rewritten'\n"
            "b=$(git for-each-ref --format='%(refname:lstrip=3)' refs/remotes/origin/crew); git push -qf origin HEAD:refs/heads/$b; rm -rf $d\n",
            encoding="utf-8",
        )
        result = self.run_crew(
            agents=[self._default_specify(), self._default_write_tests(), self._default_implement(), self._default_review()],
            thread_answers=[
                self.q.answer("Approve"),
                self.q.answer("Merge", before_answer={"cmd": ["bash", str(script)], "cwd": str(self.root)}),
            ],
            pr_waits=[{"state": "open", "checks": "passing"}],
        )
        self.assertEqual(result["outcome"], "stopped", result)
        self.assertIn("rewr", result["reason"])
        self.assertIn(self.PR_URL, result["reason"])
        self.assertEqual(self._merge_calls(), [])
        self.assertEqual(self.gh_prs()[0]["state"], "OPEN")
        self.assertEqual(self._bare_git("log", "-1", "--format=%s", self._pr_branch()), "Rewritten")

    def test_31c_push_that_crossed_with_a_foreign_commit_stops_the_run(self):
        review = self._default_review()
        review["command"] = self._push_external_commit_script(self.root / "new_sha.txt")
        result = self._change(self._fix(edits={"feature.txt": "implemented 2\n"}), review, answers=["Again"])
        self.assertEqual(result["outcome"], "stopped", result)
        self.assertIn(self.PR_URL, result["reason"])
        self.assertEqual(self._bare_git("log", "-1", "--format=%s", self._pr_branch()), "External update")

    # 32. Only a change of documentation goes without a review.
    def test_32_no_review_holds_for_documentation_only(self):
        cases = {"docs": ({"README.md": "# New\n", "docs/a.txt": "a\n"}, 0), "code": ({"README.md": "# New\n", "docs/tool.py": "pass\n"}, 1)}
        for label, (edits, reviews) in cases.items():
            with self.subTest(label):
                self.setUp()
                self._plan_without_review()
                implement = self._default_implement()
                implement["edits"] = edits
                result = self._change(implement=implement, answers=["Hold"])
                self.assertEqual(result["outcome"], "completed", result)
                self.assertEqual(len([a for a in result["agents"] if a["name"].startswith("review")]), reviews)
                self.assertEqual("no review" in self.q.merge_cards()[0]["message"], reviews == 0)

    # 33. A conflict without markers in a file is not resolved by leaving it alone.
    def test_33_modify_delete_conflict_left_alone_stops_the_run(self):
        script = self.root / "delete_main.sh"
        script.write_text(
            f"set -e; d=$(mktemp -d); git clone -q '{self.bare}' $d; cd $d; git rm -q README.md\n"
            "git -c user.name=Other -c user.email=other@example.com commit -qm 'Remove README'; git push -q origin main; rm -rf $d\n",
            encoding="utf-8",
        )
        implement = self._default_implement()
        implement["edits"]["README.md"] = "# Changed\n"
        implement["command"] = ["bash", str(script)]
        result = self._change(self._fix(), implement=implement, review=[self._default_review()], answers=["Hold"])
        self.assertEqual(result["outcome"], "stopped", result)
        self.assertIn("README.md", result["reason"])
        self.assertEqual(self.gh_prs(), [])
        self.assertIn("git add", [a for a in result["agents"] if a["continued"]][0]["brief"])

    # 34. A merge that GitHub refuses because a check turned red leads to the checks question.
    def test_34_refused_merge_with_red_checks_asks_about_the_checks(self):
        (self.root / "gh_merge_refused").write_text("", encoding="utf-8")
        self._script_checks(self.PASSED, self.PASSED, self.FAILED)
        result = self._change(answers=["Merge", "Leave the PR open"], waits=("passing", "failing"))
        self.assertEqual(result["outcome"], "stopped", result)
        self.assertEqual(len(self._merge_calls()), 1)
        self.assertIn("Fix the checks", self.q.sent_cards()[2]["message"])
        self.assertIn("lint", self.q.sent_cards()[2]["message"])

    def test_34b_refused_merge_with_passing_checks_ends_with_the_reason(self):
        (self.root / "gh_merge_refused").write_text("", encoding="utf-8")
        result = self._change(answers=["Merge"])
        self.assertEqual(result["outcome"], "completed", result)
        self.assertIn("policy prohibits", result["value"]["why"])

    # 35. A picture that is not there is named, not shown.
    def test_35_missing_pictures_are_named_on_the_card(self):
        real = self.root / "after.png"
        real.write_bytes(b"png")
        implement = self._default_implement()
        implement["value"]["pictures"] = [
            {"view": "Home", "before": str(self.root / "gone.png"), "after": str(real)},
            {"view": "Settings", "after": "pictures/relative.png"},
        ]
        self._change(implement=implement, answers=["Hold"])
        lines = self.q.merge_cards()[0]["message"].splitlines()
        home = next(l for l in lines if l.startswith("Picture of Home"))
        self.assertIn(f"missing: {self.root / 'gone.png'}", home)
        self.assertIn(f"after {real}", home)
        settings = next(l for l in lines if l.startswith("Picture of Settings"))
        self.assertIn("missing: pictures/relative.png", settings)


if __name__ == "__main__":
    unittest.main()
