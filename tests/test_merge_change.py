import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "skills/multi-llm-default/scripts/merge-change"
GIT = ["git", "-c", "user.name=Test User", "-c", "user.email=test@example.com"]
OPT_OUT_LINE = "Captain-run changes merge without asking the user."


FAKE_GH_SCRIPT = r"""#!{python}
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

STATE_FILE = Path(os.environ["GH_STATE_FILE"])
LOG_FILE = Path(os.environ["GH_LOG_FILE"])

PR_VIEW_FIELDS = {
    "state",
    "headRefOid",
    "baseRefName",
    "isDraft",
    "mergeable",
    "mergeStateStatus",
    "isInMergeQueue",
    "url",
    "number",
}
PR_CHECKS_FIELDS = {"name", "bucket", "link", "state"}
REPO_VIEW_FIELDS = {
    "nameWithOwner",
    "defaultBranchRef",
    "squashMergeAllowed",
    "mergeCommitAllowed",
    "rebaseMergeAllowed",
}


def log_call(entry):
    with LOG_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def load_state():
    return json.loads(STATE_FILE.read_text(encoding="utf-8"))


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def parse_json_fields(raw, allowed):
    fields = [f.strip() for f in raw.split(",") if f.strip()]
    if not fields:
        raise ValueError("fake gh: --json requires at least one field")
    unknown = [f for f in fields if f not in allowed]
    if unknown:
        raise ValueError(f"fake gh: unknown --json fields: {unknown}")
    return fields


def fail(argv, msg):
    log_call({"argv": argv, "error": msg})
    print(msg, file=sys.stderr)
    return 1


def main():
    argv = sys.argv[1:]
    state = load_state()
    if len(argv) < 2:
        return fail(argv, f"fake gh: unsupported command: {argv}")
    cmd = f"{argv[0]} {argv[1]}"
    rest = argv[2:]

    if cmd == state.get("fail_on"):
        log_call({"argv": argv, "cmd": cmd, "injected": "fail"})
        print(f"fake gh: {cmd} failed", file=sys.stderr)
        return 1
    if cmd == state.get("bad_json_on"):
        log_call({"argv": argv, "cmd": cmd, "injected": "bad_json"})
        print("{not valid json")
        return 0

    if cmd == "api graphql":
        args = {}
        for flag, value in zip(rest[::2], rest[1::2]):
            if flag != "-f" or "=" not in value:
                return fail(argv, f"fake gh: api graphql expects only -f NAME=VALUE, got {rest}")
            name, text = value.split("=", 1)
            args[name] = text
        if set(args) != {"query", "url"} or len(rest) != 4:
            return fail(argv, f"fake gh: api graphql expects a query and a url, got {rest}")
        shape = re.fullmatch(r"query\(\$url: ?URI!\) ?\{ ?resource\(url: ?\$url\) ?\{ ?\.\.\. on PullRequest ?"
                             r"\{([\w ]+)\} ?\} ?\}", args["query"])
        fields = shape.group(1).split() if shape else []
        if not fields or not set(fields) <= PR_VIEW_FIELDS:
            return fail(argv, f"fake gh: unsupported query {args['query']!r}")
        url = args["url"]
        if state.get("expected_pr_url") and url != state["expected_pr_url"]:
            return fail(argv, f"fake gh: unexpected PR URL {url!r}")
        seq = state.get("pr_views")
        if seq:
            pr = seq[0]
            if len(seq) > 1:
                seq.pop(0)
            save_state(state)
            # What happens elsewhere during this look.
            if pr.get("meanwhile"):
                subprocess.run(pr["meanwhile"], check=True)
        else:
            pr = state["pr"]
        log_call({"argv": argv, "cmd": cmd, "url": url, "fields": fields})
        pr = {"isInMergeQueue": False, **pr}
        print(json.dumps({"data": {"resource": {k: pr[k] for k in fields}}}))
        return 0

    if cmd == "pr checks":
        fields_raw = None
        positional = []
        i = 0
        while i < len(rest):
            tok = rest[i]
            if tok == "--json":
                if i + 1 >= len(rest):
                    return fail(argv, "fake gh: --json requires a value")
                fields_raw = rest[i + 1]
                i += 2
            elif tok.startswith("--json="):
                fields_raw = tok.split("=", 1)[1]
                i += 1
            elif tok.startswith("-"):
                return fail(argv, f"fake gh: unsupported flag for pr checks: {tok}")
            else:
                positional.append(tok)
                i += 1
        if len(positional) != 1 or fields_raw is None:
            return fail(argv, f"fake gh: pr checks expects URL and --json FIELDS, got {rest}")
        try:
            fields = parse_json_fields(fields_raw, PR_CHECKS_FIELDS)
        except ValueError as exc:
            return fail(argv, str(exc))
        url = positional[0]
        if state.get("expected_pr_url") and url != state["expected_pr_url"]:
            return fail(argv, f"fake gh: unexpected PR URL {url!r}")
        log_call({"argv": argv, "cmd": cmd, "url": url, "fields": fields})
        later = state.get("checks_later")
        checks = state.get("checks")
        if later is not None:
            state["checks"] = later
            state["checks_later"] = None
            save_state(state)
        if checks is None:
            print("no checks reported on the 'x' branch", file=sys.stderr)
            return 1
        print(json.dumps([{k: c[k] for k in fields} for c in checks]))
        return 0

    if cmd == "repo view":
        fields_raw = None
        positional = []
        i = 0
        while i < len(rest):
            tok = rest[i]
            if tok == "--json":
                if i + 1 >= len(rest):
                    return fail(argv, "fake gh: --json requires a value")
                fields_raw = rest[i + 1]
                i += 2
            elif tok.startswith("--json="):
                fields_raw = tok.split("=", 1)[1]
                i += 1
            elif tok.startswith("-"):
                return fail(argv, f"fake gh: unsupported flag for repo view: {tok}")
            else:
                positional.append(tok)
                i += 1
        if len(positional) != 1 or fields_raw is None:
            return fail(argv, f"fake gh: repo view expects OWNER/REPO and --json FIELDS, got {rest}")
        try:
            fields = parse_json_fields(fields_raw, REPO_VIEW_FIELDS)
        except ValueError as exc:
            return fail(argv, str(exc))
        repo_name = positional[0]
        expected_repo = state.get("expected_repo")
        if expected_repo and repo_name.lower() != expected_repo.lower():
            return fail(argv, f"fake gh: unexpected repo {repo_name!r}, expected {expected_repo!r}")
        log_call({"argv": argv, "cmd": cmd, "repo": repo_name, "fields": fields})
        repo_obj = state["repo"]
        print(json.dumps({k: repo_obj[k] for k in fields}))
        return 0

    if cmd == "pr merge":
        method = None
        match_sha = None
        positional = []
        i = 0
        while i < len(rest):
            tok = rest[i]
            if tok in ("--squash", "--merge", "--rebase"):
                if method is not None:
                    return fail(argv, f"fake gh: multiple merge methods: {method}, {tok}")
                method = tok
                i += 1
            elif tok == "--match-head-commit":
                if i + 1 >= len(rest):
                    return fail(argv, "fake gh: --match-head-commit requires a value")
                match_sha = rest[i + 1]
                i += 2
            elif tok.startswith("--match-head-commit="):
                match_sha = tok.split("=", 1)[1]
                i += 1
            elif tok.startswith("-"):
                return fail(argv, f"fake gh: unsupported flag for pr merge: {tok}")
            else:
                positional.append(tok)
                i += 1
        if len(positional) != 1 or method is None or match_sha is None:
            return fail(argv, f"fake gh: pr merge expects URL METHOD --match-head-commit SHA, got {rest}")
        url = positional[0]
        if state.get("expected_pr_url") and url != state["expected_pr_url"]:
            return fail(argv, f"fake gh: unexpected PR URL {url!r}")
        behavior = state.get("merge_behavior", "ok")
        log_call({
            "argv": argv,
            "cmd": cmd,
            "url": url,
            "method": method,
            "match_head_commit": match_sha,
            "behavior": behavior,
        })
        if behavior == "ok":
            state["pr"]["state"] = "MERGED"
            save_state(state)
            print(f"Merged pull request {url}")
            return 0
        if behavior == "hang":
            time.sleep(30)
        if behavior.startswith("says "):
            print(behavior[len("says "):], file=sys.stderr)
            return 1
        if behavior == "merge queue":
            state["pr"]["isInMergeQueue"] = True
            save_state(state)
            return 0
        if behavior == "queued":
            print(f"Accepted merge for {url}")
            return 0
        if behavior == "fail_merged":
            state["pr"]["state"] = "MERGED"
            save_state(state)
            print("GraphQL: Pull Request was already merged", file=sys.stderr)
            return 1
        if behavior == "fail_open":
            print("GraphQL: Pull Request is not mergeable", file=sys.stderr)
            return 1
        return fail(argv, f"fake gh: unknown merge_behavior {behavior!r}")

    return fail(argv, f"fake gh: unsupported command: {argv}")


if __name__ == "__main__":
    sys.exit(main())
"""


FAKE_GLAB_SCRIPT = r"""#!{python}
import json
import os
import re
import sys
import urllib.parse
from pathlib import Path

STATE_FILE = Path(os.environ["GLAB_STATE_FILE"])
LOG_FILE = Path(os.environ["GLAB_LOG_FILE"])


def log_call(entry):
    with LOG_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def load_state():
    return json.loads(STATE_FILE.read_text(encoding="utf-8"))


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def parse_typed_value(raw):
    if raw == "true":
        return True
    if raw == "false":
        return False
    if raw == "null":
        return None
    if re.fullmatch(r"-?\d+", raw):
        return int(raw)
    return raw


def parse_glab_api_args(argv):
    if not argv or argv[0] != "api":
        raise ValueError(f"fake glab: only 'glab api' is supported, got: {argv}")
    rest = argv[1:]
    host = None
    method = None
    raw_fields = {}
    typed_fields = {}
    paginate = False
    output_fmt = "json"
    positional = []

    def take_kv(tok, target, typed):
        if "=" not in tok:
            raise ValueError(f"fake glab: field requires key=value, got: {tok!r}")
        k, v = tok.split("=", 1)
        target[k] = parse_typed_value(v) if typed else v

    i = 0
    while i < len(rest):
        tok = rest[i]
        if tok == "--hostname":
            if i + 1 >= len(rest):
                raise ValueError("fake glab: --hostname requires a value")
            host = rest[i + 1]
            i += 2
        elif tok.startswith("--hostname="):
            host = tok.split("=", 1)[1]
            i += 1
        elif tok in ("-X", "--method"):
            if i + 1 >= len(rest):
                raise ValueError(f"fake glab: {tok} requires a value")
            method = rest[i + 1].upper()
            i += 2
        elif tok.startswith("--method="):
            method = tok.split("=", 1)[1].upper()
            i += 1
        elif tok in ("-f", "--raw-field"):
            if i + 1 >= len(rest):
                raise ValueError(f"fake glab: {tok} requires key=value")
            take_kv(rest[i + 1], raw_fields, typed=False)
            i += 2
        elif tok.startswith("--raw-field="):
            take_kv(tok.split("=", 1)[1], raw_fields, typed=False)
            i += 1
        elif tok in ("-F", "--field"):
            if i + 1 >= len(rest):
                raise ValueError(f"fake glab: {tok} requires key=value")
            take_kv(rest[i + 1], typed_fields, typed=True)
            i += 2
        elif tok.startswith("--field="):
            take_kv(tok.split("=", 1)[1], typed_fields, typed=True)
            i += 1
        elif tok == "--paginate":
            paginate = True
            i += 1
        elif tok == "--output":
            if i + 1 >= len(rest):
                raise ValueError("fake glab: --output requires a value")
            output_fmt = rest[i + 1]
            i += 2
        elif tok.startswith("--output="):
            output_fmt = tok.split("=", 1)[1]
            i += 1
        elif tok.startswith("-"):
            raise ValueError(f"fake glab: unsupported flag: {tok}")
        else:
            positional.append(tok)
            i += 1

    if output_fmt not in ("json", "ndjson"):
        raise ValueError(f"fake glab: unsupported --output format: {output_fmt}")
    if len(positional) != 1:
        raise ValueError(f"fake glab: expected exactly 1 endpoint argument, got: {positional}")
    endpoint = positional[0]
    if method is None:
        method = "POST" if (raw_fields or typed_fields) else "GET"
    return {
        "host": host,
        "method": method,
        "endpoint": endpoint,
        "raw_fields": raw_fields,
        "typed_fields": typed_fields,
        "fields": {**raw_fields, **typed_fields},
        "paginate": paginate,
        "output": output_fmt,
    }


def expected_path_prefix(state):
    return "projects/" + urllib.parse.quote(state["expected_path"], safe="")


def http_error(code, reason, body):
    print(json.dumps(body))
    print(f"glab: {code} {reason} (HTTP {code})", file=sys.stderr)
    return 1


def main():
    argv = sys.argv[1:]
    state = load_state()
    try:
        parsed = parse_glab_api_args(argv)
    except ValueError as exc:
        log_call({"argv": argv, "error": str(exc)})
        print(str(exc), file=sys.stderr)
        return 1

    log_entry = {
        "argv": argv,
        "host": parsed["host"],
        "method": parsed["method"],
        "endpoint": parsed["endpoint"],
        "raw_fields": parsed["raw_fields"],
        "typed_fields": parsed["typed_fields"],
        "fields": parsed["fields"],
        "paginate": parsed["paginate"],
        "output": parsed["output"],
    }

    if not parsed["host"]:
        log_entry["error"] = "missing --hostname"
        log_call(log_entry)
        print("fake glab: --hostname is required", file=sys.stderr)
        return 1
    if parsed["host"] != state["expected_host"]:
        msg = f"fake glab: wrong --hostname {parsed['host']!r}, expected {state['expected_host']!r}"
        log_entry["error"] = msg
        log_call(log_entry)
        print(msg, file=sys.stderr)
        return 1

    endpoint = parsed["endpoint"]
    if endpoint.startswith("/"):
        msg = f"fake glab: endpoint must not have a leading slash: {endpoint!r}"
        log_entry["error"] = msg
        log_call(log_entry)
        print(msg, file=sys.stderr)
        return 1

    expected_prefix = expected_path_prefix(state)
    split = urllib.parse.urlsplit(endpoint)
    path_part = split.path
    # A pipeline is found only under the project that owns it, which is the fork for a pipeline that ran there.
    owner = (state["mr"]["head_pipeline"] or {}).get("project_id")
    m_owner = re.match(r"projects/(\d+)(?=/pipelines/)", path_part)
    if m_owner and int(m_owner.group(1)) == owner:
        path_part = expected_path_prefix(state) + path_part[m_owner.end():]
    elif owner != state["project"]["id"] and "/pipelines/" in path_part:
        log_call(log_entry)
        return http_error(404, "Not Found", {"message": "404 Not found"})
    qs = urllib.parse.parse_qs(split.query, keep_blank_values=True)
    if path_part != expected_prefix and not path_part.startswith(expected_prefix + "/"):
        msg = f"fake glab: wrong project path in endpoint {endpoint!r}, expected prefix {expected_prefix!r}"
        log_entry["error"] = msg
        log_call(log_entry)
        print(msg, file=sys.stderr)
        return 1

    rel = path_part[len(expected_prefix):]
    method = parsed["method"]
    fields = parsed["fields"]

    # 1. GET <P>
    if method == "GET" and rel == "":
        if qs:
            log_entry["error"] = f"unexpected query params: {qs}"
            log_call(log_entry)
            print(f"fake glab: unexpected query params on project endpoint: {qs}", file=sys.stderr)
            return 1
        log_call(log_entry)
        if state.get("fail_on") == "project":
            return http_error(500, "Internal Server Error", {"message": "project error"})
        if state.get("bad_json_on") == "project":
            print("{bad json")
            return 0
        print(json.dumps(state["project"]))
        return 0

    # 2. GET <P>/merge_requests/<iid>
    m_mr = re.fullmatch(r"/merge_requests/(\d+)", rel)
    if method == "GET" and m_mr:
        iid = int(m_mr.group(1))
        mr = state["mr"]
        if mr["iid"] != iid:
            log_call(log_entry)
            return http_error(404, "Not Found", {"message": "404 Not found"})
        if state.get("fail_on") == "mr":
            log_call(log_entry)
            return http_error(500, "Internal Server Error", {"message": "mr error"})
        if state.get("bad_json_on") == "mr":
            log_call(log_entry)
            print("{bad json")
            return 0
        seq = state.get("detailed_merge_status_sequence")
        if seq:
            status = seq[0]
            if len(seq) > 1:
                seq.pop(0)
            mr = {**mr, "detailed_merge_status": status}
            save_state(state)
        log_entry["returned_merge_status"] = mr["detailed_merge_status"]
        log_call(log_entry)
        print(json.dumps(mr))
        return 0

    # 3. GET <P>/pipelines/<id>/jobs
    m_jobs = re.fullmatch(r"/pipelines/(\d+)/jobs", rel)
    if method == "GET" and m_jobs:
        pid = m_jobs.group(1)
        log_call(log_entry)
        if state.get("fail_on") == "jobs":
            return http_error(500, "Internal Server Error", {"message": "jobs error"})
        if state.get("bad_json_on") == "jobs":
            print("{bad json")
            return 0
        pipelines = state.get("pipelines", {})
        if pid not in pipelines:
            return http_error(404, "Not Found", {"message": "404 Pipeline Not Found"})
        jobs = pipelines[pid]
        if parsed["output"] == "ndjson":
            if jobs:
                print("\n".join(json.dumps(j) for j in jobs))
        else:
            print(json.dumps(jobs))
        return 0

    # 4. PUT <P>/merge_requests/<iid>/merge
    m_merge = re.fullmatch(r"/merge_requests/(\d+)/merge", rel)
    if method == "PUT" and m_merge:
        allowed_fields = {"sha", "squash"}
        extra_fields = set(fields) - allowed_fields
        if extra_fields:
            msg = f"fake glab: unsupported fields for merge MR: {sorted(extra_fields)}"
            log_entry["error"] = msg
            log_call(log_entry)
            print(msg, file=sys.stderr)
            return 1
        iid = int(m_merge.group(1))
        mr = state["mr"]
        if mr["iid"] != iid:
            log_call(log_entry)
            return http_error(404, "Not Found", {"message": "404 Not found"})
        behavior = state.get("merge_behavior", "ok")
        log_entry["behavior"] = behavior
        log_call(log_entry)
        if behavior == "ok":
            state["mr"]["state"] = "merged"
            save_state(state)
            print(json.dumps({"iid": mr["iid"], "state": "merged", "sha": mr["sha"], "web_url": mr["web_url"]}))
            return 0
        if behavior == "queued":
            print(json.dumps({"iid": mr["iid"], "state": mr["state"], "sha": mr["sha"], "web_url": mr["web_url"]}))
            return 0
        if behavior.startswith("becomes "):
            state["mr"]["state"] = behavior[len("becomes "):]
            save_state(state)
            print(json.dumps({"iid": mr["iid"], "state": state["mr"]["state"], "sha": mr["sha"]}))
            return 0
        if behavior == "fail_merged":
            state["mr"]["state"] = "merged"
            save_state(state)
            return http_error(405, "Method Not Allowed", {"message": "Already merged"})
        if behavior == "bad gateway":
            return http_error(502, "Bad Gateway", {"message": "502 Bad Gateway"})
        if behavior == "fail_open":
            return http_error(422, "Unprocessable Entity", {"message": "Merge request cannot be merged"})
        return http_error(500, "Internal Server Error", {"message": f"unknown behavior {behavior}"})

    msg = f"fake glab: unsupported endpoint: {method} {endpoint}"
    log_entry["error"] = msg
    log_call(log_entry)
    print(msg, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
"""


FAKE_T3_SCRIPT = r"""#!{python}
import json
import os
import sys
from pathlib import Path

STATE_FILE = Path(os.environ["T3_STATE_FILE"])
LOG_FILE = Path(os.environ["T3_LOG_FILE"])


def log_call(entry):
    with LOG_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def fail(argv, msg):
    log_call({"argv": argv, "error": msg})
    print(msg, file=sys.stderr)
    return 1


def main():
    argv = sys.argv[1:]
    state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    if len(argv) < 2 or argv[:2] != ["thread", "show"]:
        return fail(argv, f"fake t3: only 'thread show' is supported, got: {argv}")
    rest = argv[2:]
    want_json = False
    messages_n = None
    positional = []
    i = 0
    while i < len(rest):
        tok = rest[i]
        if tok == "--json":
            want_json = True
            i += 1
        elif tok == "--messages":
            if i + 1 >= len(rest):
                return fail(argv, "fake t3: --messages requires a value")
            messages_n = rest[i + 1]
            i += 2
        elif tok.startswith("--messages="):
            messages_n = tok.split("=", 1)[1]
            i += 1
        elif tok.startswith("-"):
            return fail(argv, f"fake t3: unsupported flag: {tok}")
        else:
            positional.append(tok)
            i += 1
    if not want_json or messages_n is None or not messages_n.isdigit() or len(positional) != 1:
        return fail(argv, f"fake t3: expected --json --messages N THREAD, got: {rest}")
    thread_id = positional[0]
    log_call({"argv": argv, "thread": thread_id, "messages": int(messages_n)})
    if state.get("fail"):
        print("fake t3: thread show failed", file=sys.stderr)
        return 1
    if state.get("bad_json"):
        print("{not valid json")
        return 0
    if state.get("expected_thread") and thread_id != state["expected_thread"]:
        return fail(argv, f"fake t3: unexpected thread {thread_id!r}")
    messages = state.get("messages", [])
    limit = int(messages_n)
    if limit < len(messages):
        messages = messages[-limit:]
    print(json.dumps({
        "thread": state.get("thread", {"id": thread_id, "status": "waiting"}),
        "messages": messages,
        "error": None,
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
"""


def _make_executable(path, content):
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _t3_msg(
    text,
    *,
    role="user",
    created_by="user",
    creation_source="web",
    run_id=None,
    sender_thread_id=None,
):
    return {
        "role": role,
        "runId": run_id,
        "createdBy": created_by,
        "creationSource": creation_source,
        "senderThreadId": sender_thread_id,
        "text": text,
    }


class MergeChangeTestBase(unittest.TestCase):
    DEFAULT_BRANCH = "main"
    GITHUB_OWNER = "owner"
    GITHUB_REPO = "project"
    GITLAB_HOST = "gitlab.example"
    GITLAB_PATH = "owner/project"
    THREAD_ID = "thread-123"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._tpl_tmp = tempfile.TemporaryDirectory()
        tpl_root = Path(cls._tpl_tmp.name)
        cls._tpl_bare = tpl_root / "bare.git"
        cls._tpl_repo = tpl_root / "repo"
        subprocess.run([*GIT, "init", "--bare", "-b", cls.DEFAULT_BRANCH, str(cls._tpl_bare)],
                       cwd=tpl_root, capture_output=True, text=True, check=True)
        subprocess.run([*GIT, "clone", "-q", str(cls._tpl_bare), str(cls._tpl_repo)],
                       cwd=tpl_root, capture_output=True, text=True, check=True)
        (cls._tpl_repo / "AGENTS.md").write_text("# Project\n\n## Gate\n\n`pytest`\n", encoding="utf-8")
        (cls._tpl_repo / "README.md").write_text("# Project\n", encoding="utf-8")
        (cls._tpl_repo / "app.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run([*GIT, "add", "."], cwd=cls._tpl_repo, capture_output=True, text=True, check=True)
        subprocess.run([*GIT, "commit", "-qm", "Initial commit"], cwd=cls._tpl_repo, capture_output=True, text=True, check=True)
        subprocess.run([*GIT, "push", "-q", "-u", "origin", cls.DEFAULT_BRANCH], cwd=cls._tpl_repo, capture_output=True, text=True, check=True)
        cls._tpl_base_sha = subprocess.run(
            [*GIT, "rev-parse", "HEAD"], cwd=cls._tpl_repo, capture_output=True, text=True, check=True
        ).stdout.strip()
        subprocess.run([*GIT, "checkout", "-q", "-b", "feature"], cwd=cls._tpl_repo, capture_output=True, text=True, check=True)
        (cls._tpl_repo / "app.py").write_text("x = 2\n", encoding="utf-8")
        subprocess.run([*GIT, "add", "-A"], cwd=cls._tpl_repo, capture_output=True, text=True, check=True)
        subprocess.run([*GIT, "commit", "-qm", "Update app"], cwd=cls._tpl_repo, capture_output=True, text=True, check=True)
        subprocess.run([*GIT, "push", "-q", "-u", "origin", "feature"], cwd=cls._tpl_repo, capture_output=True, text=True, check=True)
        cls._tpl_commit_sha = subprocess.run(
            [*GIT, "rev-parse", "HEAD"], cwd=cls._tpl_repo, capture_output=True, text=True, check=True
        ).stdout.strip()
        cls._tpl_commit_tree = subprocess.run(
            [*GIT, "rev-parse", f"{cls._tpl_commit_sha}^{{tree}}"], cwd=cls._tpl_repo, capture_output=True, text=True, check=True
        ).stdout.strip()

    @classmethod
    def tearDownClass(cls):
        cls._tpl_tmp.cleanup()
        super().tearDownClass()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        self.bare = self.root / "remotes" / self.GITHUB_OWNER / f"{self.GITHUB_REPO}.git"
        self.bare.parent.mkdir(parents=True, exist_ok=True)
        self.repo = self.root / "repo"

        self.gh_state = self.root / "gh_state.json"
        self.gh_log = self.root / "gh_calls.jsonl"
        self.glab_state = self.root / "glab_state.json"
        self.glab_log = self.root / "glab_calls.jsonl"
        self.t3_state = self.root / "t3_state.json"
        self.t3_log = self.root / "t3_calls.jsonl"

        self._install_fakes()
        shutil.copytree(self._tpl_bare, self.bare)
        shutil.copytree(self._tpl_repo, self.repo)
        self.base_sha = self._tpl_base_sha
        self.commit_sha = self._tpl_commit_sha
        self._set_origin_url(f"https://github.com/{self.GITHUB_OWNER}/{self.GITHUB_REPO}.git")
        self.pr_url = f"https://github.com/{self.GITHUB_OWNER}/{self.GITHUB_REPO}/pull/42"
        self.mr_url = f"https://{self.GITLAB_HOST}/{self.GITLAB_PATH}/-/merge_requests/7"
        self._record_review(self.commit_sha, tree=self._tpl_commit_tree)
        self._configure_gh()
        self._configure_glab()
        self._configure_t3(messages=[self._approval_message(self.pr_url, self.commit_sha)])

    def tearDown(self):
        self.tmp.cleanup()

    def _install_fakes(self, *, include=("gh", "glab", "t3"), bin_dir=None):
        target = bin_dir or self.bin_dir
        target.mkdir(parents=True, exist_ok=True)
        py = sys.executable
        if "gh" in include:
            _make_executable(target / "gh", FAKE_GH_SCRIPT.replace("{python}", py))
        if "glab" in include:
            _make_executable(target / "glab", FAKE_GLAB_SCRIPT.replace("{python}", py))
        if "t3" in include:
            _make_executable(target / "t3", FAKE_T3_SCRIPT.replace("{python}", py))

    def _git(self, args, cwd=None):
        return subprocess.run(
            [*GIT, *args],
            cwd=cwd or self.repo,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def _set_origin_url(self, origin_url):
        self._git(["remote", "set-url", "origin", origin_url])
        self._git(["config", "--unset-all", f"url.{self.bare}.insteadOf"]) if self._has_instead_of() else None
        self._git(["config", f"url.{self.bare}.insteadOf", origin_url])

    def _has_instead_of(self):
        proc = subprocess.run(
            ["git", "config", "--get-all", f"url.{self.bare}.insteadOf"],
            cwd=self.repo,
            capture_output=True,
            text=True,
        )
        return proc.returncode == 0

    def _make_feature_commit(self, files, *, delete=(), message="Feature change", push=True):
        for rel, content in files.items():
            path = self.repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        for rel in delete:
            path = self.repo / rel
            if path.exists():
                path.unlink()
        self._git(["add", "-A"])
        self._git(["commit", "-qm", message])
        sha = self._git(["rev-parse", "HEAD"])
        if push:
            self._git(["push", "-q", "-u", "origin", "feature"])
        return sha

    def _push_to_bare_branch(self, branch, files, *, message="Remote update"):
        other = self.root / f"clone-{len(list(self.root.glob('clone-*')))}"
        self._git(["clone", "-q", "-b", branch, str(self.bare), str(other)], cwd=self.root)
        for rel, content in files.items():
            path = other / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        self._git(["add", "-A"], cwd=other)
        self._git(["commit", "-qm", message], cwd=other)
        sha = self._git(["rev-parse", "HEAD"], cwd=other)
        self._git(["push", "-q", "origin", branch], cwd=other)
        return sha

    def _review_root(self):
        git_dir = Path(self._git(["rev-parse", "--absolute-git-dir"]))
        return git_dir / "multi-llm"

    def _clear_reviews(self):
        root = self._review_root()
        if root.exists():
            for child in root.iterdir():
                if child.is_dir():
                    for item in child.iterdir():
                        item.unlink()
                    child.rmdir()

    def _record_review(
        self,
        commit_sha,
        *,
        name="review-20260101-120000-1",
        report="No findings.\n",
        write_change=True,
        change_data=None,
        tree=None,
    ):
        folder = self._review_root() / name
        folder.mkdir(parents=True, exist_ok=True)
        if write_change:
            tree_oid = tree or self._git(["rev-parse", f"{commit_sha}^{{tree}}"])
            payload = change_data if change_data is not None else {"head": commit_sha, "tree": tree_oid}
            if isinstance(payload, str):
                (folder / "change.json").write_text(payload, encoding="utf-8")
            else:
                (folder / "change.json").write_text(json.dumps(payload), encoding="utf-8")
        if report is not None:
            (folder / "reviewed.md").write_text(report, encoding="utf-8")
        return folder

    def _question_line(self, url, sha):
        return f"Merge {url} at commit {sha}?"

    def _approval_message(self, url, sha, answer="Merge", *, prefix="", **kwargs):
        q = self._question_line(url, sha)
        text = f"{prefix}{q}\n{answer}"
        return _t3_msg(text, **kwargs)

    def _configure_gh(
        self,
        *,
        pr=None,
        pr_views=None,
        checks=...,
        checks_later=None,
        repo=None,
        merge_behavior="ok",
        fail_on=None,
        bad_json_on=None,
    ):
        pr_obj = {
            "state": "OPEN",
            "headRefOid": self.commit_sha,
            "baseRefName": self.DEFAULT_BRANCH,
            "isDraft": False,
            "mergeable": "MERGEABLE",
            "mergeStateStatus": "CLEAN",
            "url": self.pr_url,
            "number": 42,
        }
        if pr:
            pr_obj.update(pr)
        repo_obj = {
            "nameWithOwner": f"{self.GITHUB_OWNER}/{self.GITHUB_REPO}",
            "defaultBranchRef": {"name": self.DEFAULT_BRANCH},
            "squashMergeAllowed": True,
            "mergeCommitAllowed": True,
            "rebaseMergeAllowed": True,
        }
        if repo:
            repo_obj.update(repo)
        if checks is ...:
            checks = [{"name": "ci/test", "bucket": "pass", "link": "https://ci.example/1", "state": "SUCCESS"}]
        state = {
            "expected_pr_url": self.pr_url,
            "expected_repo": f"{self.GITHUB_OWNER}/{self.GITHUB_REPO}",
            "pr": pr_obj,
            "checks": checks,
            "checks_later": checks_later,
            "repo": repo_obj,
            "merge_behavior": merge_behavior,
            "fail_on": fail_on,
            "bad_json_on": bad_json_on,
        }
        if pr_views is not None:
            state["pr_views"] = pr_views
        self.gh_state.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def _switch_default_branch(self, name):
        """A command that makes another branch the default one on the fake GitHub."""
        code = ("import json, sys; p = sys.argv[1]; s = json.load(open(p)); "
                "s['repo']['defaultBranchRef'] = {'name': sys.argv[2]}; json.dump(s, open(p, 'w'))")
        return [sys.executable, "-c", code, str(self.gh_state), name]

    def _views_with_a_slow_last_look(self, meanwhile):
        """The answers to the looks at a PR: ready, then not known yet while the command runs, then ready again."""
        ready = {"state": "OPEN", "headRefOid": self.commit_sha, "isDraft": False, "mergeable": "MERGEABLE",
                 "mergeStateStatus": "CLEAN"}
        return [ready, {**ready, "mergeStateStatus": "UNKNOWN", "meanwhile": meanwhile}, ready]

    def _configure_glab(
        self,
        *,
        mr=None,
        project=None,
        pipelines=None,
        detailed_merge_status_sequence=None,
        merge_behavior="ok",
        fail_on=None,
        bad_json_on=None,
    ):
        mr_obj = {
            "iid": 7,
            "state": "opened",
            "sha": self.commit_sha,
            "web_url": self.mr_url,
            "draft": False,
            "has_conflicts": False,
            "detailed_merge_status": "mergeable",
            "head_pipeline": {
                "id": 100, "project_id": 11,
                "sha": self.commit_sha,
                "status": "success",
                "web_url": f"https://{self.GITLAB_HOST}/{self.GITLAB_PATH}/-/pipelines/100",
            },
        }
        if mr:
            mr_obj.update(mr)
        proj_obj = {
            "id": 11,
            "default_branch": self.DEFAULT_BRANCH,
            "squash_option": "default_on",
            "remove_source_branch_after_merge": True,
        }
        if project:
            proj_obj.update(project)
        if pipelines is None:
            pipelines = {
                "100": [
                    {
                        "name": "test",
                        "status": "success",
                        "allow_failure": False,
                        "web_url": f"https://{self.GITLAB_HOST}/{self.GITLAB_PATH}/-/jobs/1",
                    }
                ]
            }
        state = {
            "expected_host": self.GITLAB_HOST,
            "expected_path": self.GITLAB_PATH,
            "project": proj_obj,
            "mr": mr_obj,
            "pipelines": pipelines,
            "merge_behavior": merge_behavior,
            "fail_on": fail_on,
            "bad_json_on": bad_json_on,
        }
        if detailed_merge_status_sequence is not None:
            state["detailed_merge_status_sequence"] = list(detailed_merge_status_sequence)
        self.glab_state.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def _configure_t3(self, *, messages=None, fail=False, bad_json=False, expected_thread=None):
        state = {
            "expected_thread": expected_thread if expected_thread is not None else self.THREAD_ID,
            "thread": {"id": self.THREAD_ID, "status": "waiting"},
            "messages": messages if messages is not None else [],
            "fail": fail,
            "bad_json": bad_json,
        }
        self.t3_state.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def _switch_to_gitlab(self):
        self._set_origin_url(f"https://{self.GITLAB_HOST}/{self.GITLAB_PATH}.git")
        self._configure_t3(messages=[self._approval_message(self.mr_url, self.commit_sha)])

    def _read_jsonl(self, path):
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def gh_calls(self):
        return self._read_jsonl(self.gh_log)

    def gh_merge_calls(self):
        return [c for c in self.gh_calls() if c.get("cmd") == "pr merge"]

    def glab_calls(self):
        return self._read_jsonl(self.glab_log)

    def glab_merge_calls(self):
        return [c for c in self.glab_calls() if c.get("method") == "PUT" and c.get("endpoint", "").endswith("/merge")]

    def t3_calls(self):
        return self._read_jsonl(self.t3_log)

    def run_merge(
        self,
        *,
        pr=...,
        commit=...,
        thread=...,
        question=...,
        extra_args=(),
        env_overrides=None,
        bin_dir=None,
        cwd=None,
        script=SCRIPT,
    ):
        argv = [sys.executable, str(script)]
        if pr is ...:
            pr = self.pr_url
        if pr is not None:
            argv += ["--pr", pr]
        if commit is ...:
            commit = self.commit_sha
        if commit is not None:
            argv += ["--commit", commit]
        if thread is ...:
            thread = self.THREAD_ID
        if thread is not None:
            argv += ["--thread", thread]
        if question is ...:
            question = self._question_line(pr, commit)
        if question is not None:
            question_file = self.root / "question.md"
            question_file.write_text(question, encoding="utf-8")
            argv += ["--question", str(question_file)]
        argv += list(extra_args)

        path_bin = bin_dir or self.bin_dir
        # Keep system dirs for git, but put our fake bin first.
        env = {
            **os.environ,
            "HOME": str(self.home),
            "PATH": f"{path_bin}:{os.environ['PATH']}",
            "GH_STATE_FILE": str(self.gh_state),
            "GH_LOG_FILE": str(self.gh_log),
            "GLAB_STATE_FILE": str(self.glab_state),
            "GLAB_LOG_FILE": str(self.glab_log),
            "T3_STATE_FILE": str(self.t3_state),
            "T3_LOG_FILE": str(self.t3_log),
            "MERGE_CHANGE_LOOK_MS": "5",
        }
        env.pop("T3CODE_THREAD_ID", None)
        if env_overrides:
            for k, v in env_overrides.items():
                if v is None:
                    env.pop(k, None)
                else:
                    env[k] = v
        return subprocess.run(argv, cwd=cwd or self.repo, capture_output=True, text=True, env=env)

    def assert_refused(self, res, *keywords):
        self.assertEqual(res.returncode, 3, f"expected exit 3, got {res.returncode}; stderr={res.stderr!r}")
        self.assertTrue(res.stderr.strip(), "expected a reason on stderr")
        lower = res.stderr.lower()
        if keywords:
            self.assertTrue(
                any(k.lower() in lower for k in keywords),
                f"expected one of {keywords!r} in stderr: {res.stderr!r}",
            )
        self.assertEqual(self.gh_merge_calls(), [], "no GitHub merge call may be made on refusal")
        self.assertEqual(self.glab_merge_calls(), [], "no GitLab merge call may be made on refusal")

    def assert_error_exit_2(self, res, *keywords):
        self.assertTrue(SCRIPT.is_file(), f"missing script {SCRIPT}")
        self.assertEqual(res.returncode, 2, f"expected exit 2, got {res.returncode}; stderr={res.stderr!r}")
        self.assertTrue(res.stderr.strip(), "expected a reason on stderr")
        lower = res.stderr.lower()
        if keywords:
            self.assertTrue(
                any(k.lower() in lower for k in keywords),
                f"expected one of {keywords!r} in stderr: {res.stderr!r}",
            )
        self.assertEqual(self.gh_merge_calls(), [], "no GitHub merge call may be made on error")
        self.assertEqual(self.glab_merge_calls(), [], "no GitLab merge call may be made on error")


class MergeChangeUsageAndToolErrorsTest(MergeChangeTestBase):
    def test_usage_error_missing_pr_or_commit(self):
        self.assert_error_exit_2(self.run_merge(pr=None), "pr")
        self.assert_error_exit_2(self.run_merge(commit=None), "commit")

    def test_usage_error_invalid_pr_url(self):
        for bad in (
            "https://github.com/owner/project/issues/1",
            "https://github.com/owner/project",
            "not-a-url",
        ):
            with self.subTest(bad=bad):
                self.assert_error_exit_2(self.run_merge(pr=bad), "url", "pr", "forge")

    def test_usage_error_invalid_commit_sha(self):
        for bad in (
            self.commit_sha[:7],
            "a" * 39,
            "a" * 41,
            "z" * 40,
        ):
            with self.subTest(bad=bad):
                self.assert_error_exit_2(self.run_merge(commit=bad), "commit", "sha", "hex")

    def test_usage_error_unknown_flag(self):
        for flag in ("--skip-review", "--admin", "--auto"):
            with self.subTest(flag=flag):
                self.assert_error_exit_2(self.run_merge(extra_args=(flag,)), "unrecognized", "unknown", "flag", flag)

    def _path_without(self, excluded_tool):
        """A PATH with git and fake tools except `excluded_tool`, and without any real copy of it."""
        narrow = self.root / f"bin-no-{excluded_tool}"
        keep = tuple(t for t in ("gh", "glab", "t3") if t != excluded_tool)
        self._install_fakes(include=keep, bin_dir=narrow)
        git_bin = subprocess.run(["which", "git"], capture_output=True, text=True, check=True).stdout.strip()
        (narrow / "git").symlink_to(git_bin)
        return narrow

    def test_missing_gh_exits_2(self):
        narrow = self._path_without("gh")
        res = self.run_merge(env_overrides={"PATH": str(narrow)})
        self.assert_error_exit_2(res, "gh")

    def test_missing_glab_exits_2(self):
        self._switch_to_gitlab()
        narrow = self._path_without("glab")
        res = self.run_merge(pr=self.mr_url, env_overrides={"PATH": str(narrow)})
        self.assert_error_exit_2(res, "glab")

    def test_missing_t3_exits_2(self):
        narrow = self._path_without("t3")
        res = self.run_merge(env_overrides={"PATH": str(narrow)})
        self.assert_error_exit_2(res, "t3")

    def test_failing_gh_exits_2(self):
        self._configure_gh(fail_on="api graphql")
        self.assert_error_exit_2(self.run_merge(), "gh")

    def test_failing_glab_exits_2(self):
        self._switch_to_gitlab()
        self._configure_glab(fail_on="mr")
        self.assert_error_exit_2(self.run_merge(pr=self.mr_url), "glab")

    def test_failing_t3_exits_2(self):
        self._configure_t3(fail=True)
        self.assert_error_exit_2(self.run_merge(), "t3")

    def test_unreadable_json_from_gh_exits_2(self):
        self._configure_gh(bad_json_on="api graphql")
        self.assert_error_exit_2(self.run_merge(), "json", "gh")

    def test_unreadable_json_from_glab_exits_2(self):
        self._switch_to_gitlab()
        self._configure_glab(bad_json_on="mr")
        self.assert_error_exit_2(self.run_merge(pr=self.mr_url), "json", "glab")

    def test_unreadable_json_from_t3_exits_2(self):
        self._configure_t3(bad_json=True)
        self.assert_error_exit_2(self.run_merge(), "json", "t3")


class MergeChangeGitHubTest(MergeChangeTestBase):
    def test_github_good_merge_squash_and_exact_args(self):
        res = self.run_merge()
        self.assertEqual(res.returncode, 0, res.stderr)
        merges = self.gh_merge_calls()
        self.assertEqual(len(merges), 1, self.gh_calls())
        self.assertEqual(merges[0]["url"], self.pr_url)
        self.assertEqual(merges[0]["method"], "--squash")
        self.assertEqual(merges[0]["match_head_commit"], self.commit_sha)
        self.assertNotIn("--admin", merges[0]["argv"])
        self.assertNotIn("--auto", merges[0]["argv"])
        self.assertEqual(self.glab_calls(), [])

    def test_github_merge_method_merge_commit_when_squash_disallowed(self):
        self._configure_gh(repo={"squashMergeAllowed": False, "mergeCommitAllowed": True, "rebaseMergeAllowed": True})
        res = self.run_merge()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.gh_merge_calls()[0]["method"], "--merge")

    def test_github_merge_method_rebase_when_only_rebase_allowed(self):
        self._configure_gh(repo={"squashMergeAllowed": False, "mergeCommitAllowed": False, "rebaseMergeAllowed": True})
        res = self.run_merge()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.gh_merge_calls()[0]["method"], "--rebase")

    def test_github_already_merged_at_this_commit_exits_0_without_merge_call(self):
        self._configure_gh(pr={"state": "MERGED", "headRefOid": self.commit_sha})
        res = self.run_merge()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.gh_merge_calls(), [])

    def test_github_already_merged_at_other_commit_refused(self):
        self._configure_gh(pr={"state": "MERGED", "headRefOid": self.base_sha})
        self.assert_refused(self.run_merge(), "commit", "head", "merged")

    def test_github_closed_pr_refused(self):
        self._configure_gh(pr={"state": "CLOSED"})
        self.assert_refused(self.run_merge(), "closed", "open", "state")

    def test_github_wrong_head_commit_refused(self):
        self._configure_gh(pr={"headRefOid": self.base_sha})
        self.assert_refused(self.run_merge(), "commit", "head")

    def test_github_draft_pr_refused(self):
        self._configure_gh(pr={"isDraft": True})
        self.assert_refused(self.run_merge(), "draft")

    def test_github_conflicting_pr_refused(self):
        self._configure_gh(pr={"mergeable": "CONFLICTING", "mergeStateStatus": "DIRTY"})
        self.assert_refused(self.run_merge(), "conflict")

    def test_github_accepted_but_not_finished_exits_4(self):
        self._configure_gh(merge_behavior="queued")
        res = self.run_merge()
        self.assertEqual(res.returncode, 4, res.stderr)
        self.assertTrue(res.stderr.strip())
        self.assertEqual(len(self.gh_merge_calls()), 1)

    def test_github_merge_call_fails_while_open_exits_2(self):
        self._configure_gh(merge_behavior="fail_open")
        res = self.run_merge()
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertIn("not known", res.stderr)
        self.assertIn("is not mergeable", res.stderr)
        self.assertEqual(len(self.gh_merge_calls()), 1)

    def test_github_run_again_while_the_pr_is_in_the_merge_queue_exits_4(self):
        self._configure_gh(merge_behavior="merge queue")
        for _ in range(2):
            res = self.run_merge()
            self.assertEqual(res.returncode, 4, res.stderr)
        self.assertEqual(len(self.gh_merge_calls()), 1)

    def test_github_merge_call_that_fails_on_the_way_exits_2(self):
        for said in ("error connecting to api.github.com", "HTTP 502: Bad Gateway (https://api.github.com/graphql)",
                     "GraphQL: Internal server error (mergePullRequest)", ""):
            with self.subTest(said=said):
                self._configure_gh(merge_behavior=f"says {said}")
                res = self.run_merge()
                self.assertEqual(res.returncode, 2, res.stderr)
                self.assertIn("not known", res.stderr)

    def test_github_merge_call_that_never_answers_exits_2(self):
        impatient = self.root / "merge-change"
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertEqual(text.count("MERGE_TIMEOUT = 15 * 60\n"), 1)
        impatient.write_text(text.replace("MERGE_TIMEOUT = 15 * 60\n", "MERGE_TIMEOUT = 1\n"), encoding="utf-8")
        self._configure_gh(merge_behavior="hang")
        res = self.run_merge(script=impatient)
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertIn("no answer after 1 seconds", res.stderr)

    def test_github_merge_call_fails_but_pr_is_merged_exits_0(self):
        self._configure_gh(merge_behavior="fail_merged")
        res = self.run_merge()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.gh_merge_calls()), 1)

    def test_github_no_checks_reported_refused(self):
        self._configure_gh(checks=None)
        self.assert_refused(self.run_merge(), "check")

    def test_github_pending_check_refused(self):
        self._configure_gh(checks=[{"name": "ci", "bucket": "pending", "link": "", "state": "PENDING"}])
        self.assert_refused(self.run_merge(), "check", "pending")

    def test_github_failing_check_refused(self):
        self._configure_gh(checks=[{"name": "ci", "bucket": "fail", "link": "", "state": "FAILURE"}])
        self.assert_refused(self.run_merge(), "check", "fail")

    def test_github_canceled_check_refused(self):
        self._configure_gh(checks=[{"name": "ci", "bucket": "cancel", "link": "", "state": "CANCELLED"}])
        self.assert_refused(self.run_merge(), "check", "cancel")

    def test_github_check_that_starts_again_before_the_merge_refused(self):
        self._configure_gh(checks_later=[{"name": "ci", "bucket": "pending", "link": "", "state": "PENDING"}])
        self.assert_refused(self.run_merge(), "pending")

    def test_github_blocked_by_a_branch_rule_refused(self):
        # For example a required check that has not reported: `gh pr checks` does not list it, and with a merge queue
        # `gh pr merge` would turn on auto-merge.
        self._configure_gh(pr={"mergeStateStatus": "BLOCKED"})
        self.assert_refused(self.run_merge(), "block")

    def test_github_merge_state_that_is_no_clear_yes_refused(self):
        for status, word in (("UNKNOWN", "unknown"), ("BEHIND", "behind"), ("SOMETHING_NEW", "something_new")):
            with self.subTest(status=status):
                self._configure_gh(pr={"mergeStateStatus": status})
                self.assert_refused(self.run_merge(), word)

    def test_github_merge_state_unknown_at_first_then_clean_passes(self):
        pr = {"state": "OPEN", "headRefOid": self.commit_sha, "isDraft": False, "mergeable": "MERGEABLE"}
        merged = {**pr, "state": "MERGED", "mergeable": "UNKNOWN", "mergeStateStatus": "UNKNOWN"}
        # The looks: twice before the other rules, once right before the merge, once after it.
        self._configure_gh(pr_views=[{**pr, "mergeStateStatus": "UNKNOWN"}, {**pr, "mergeStateStatus": "CLEAN"},
                                     {**pr, "mergeStateStatus": "HAS_HOOKS"}, merged])
        res = self.run_merge()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.gh_merge_calls()), 1)

    def test_github_merged_by_somebody_else_during_the_looks_exits_0_without_merge_call(self):
        pr = {"state": "OPEN", "headRefOid": self.commit_sha, "isDraft": False, "mergeable": "MERGEABLE",
              "mergeStateStatus": "CLEAN"}
        self._configure_gh(pr_views=[pr, {**pr, "state": "MERGED", "mergeable": "UNKNOWN",
                                          "mergeStateStatus": "UNKNOWN"}])
        res = self.run_merge()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("already merged", res.stdout)
        self.assertEqual(self.gh_merge_calls(), [])

    def test_github_merged_at_another_commit_during_the_looks_refused(self):
        pr = {"state": "OPEN", "headRefOid": self.commit_sha, "isDraft": False, "mergeable": "MERGEABLE",
              "mergeStateStatus": "CLEAN"}
        self._configure_gh(pr_views=[pr, {**pr, "state": "MERGED", "headRefOid": self.base_sha}])
        self.assert_refused(self.run_merge(), "merged", self.base_sha)

    def test_github_closed_after_a_push_right_after_the_merge_call_exits_2(self):
        pr = {"state": "OPEN", "headRefOid": self.commit_sha, "isDraft": False, "mergeable": "MERGEABLE",
              "mergeStateStatus": "CLEAN"}
        self._configure_gh(pr_views=[pr, pr, {**pr, "state": "CLOSED", "headRefOid": self.base_sha}])
        res = self.run_merge()
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertIn("closed", res.stderr)

    def test_github_failed_merge_call_followed_by_a_push_exits_2(self):
        pr = {"state": "OPEN", "headRefOid": self.commit_sha, "isDraft": False, "mergeable": "MERGEABLE",
              "mergeStateStatus": "CLEAN"}
        for name, extra in (("open", {}), ("merge queue", {"isInMergeQueue": True})):
            with self.subTest(after=name):
                before = len(self.gh_merge_calls())
                self._configure_gh(
                    pr_views=[pr, pr, {**pr, "headRefOid": self.base_sha, **extra}],
                    merge_behavior="says HTTP 502: Bad Gateway",
                )
                res = self.run_merge()
                self.assertEqual(res.returncode, 2, res.stderr)
                self.assertIn("not known", res.stderr)
                self.assertIn("502", res.stderr)
                self.assertEqual(len(self.gh_merge_calls()) - before, 1)

    def test_github_failed_merge_call_followed_by_merged_at_another_commit_exits_3(self):
        pr = {"state": "OPEN", "headRefOid": self.commit_sha, "isDraft": False, "mergeable": "MERGEABLE",
              "mergeStateStatus": "CLEAN"}
        self._configure_gh(
            pr_views=[pr, pr, {**pr, "state": "MERGED", "headRefOid": self.base_sha}],
            merge_behavior="fail_open",
        )
        res = self.run_merge()
        self.assertEqual(res.returncode, 3, res.stderr)
        self.assertIn(self.base_sha, res.stderr)

    def test_github_accepted_merge_call_followed_by_a_push_exits_3(self):
        pr = {"state": "OPEN", "headRefOid": self.commit_sha, "isDraft": False, "mergeable": "MERGEABLE",
              "mergeStateStatus": "CLEAN"}
        self._configure_gh(
            pr_views=[pr, pr, {**pr, "headRefOid": self.base_sha}],
            merge_behavior="queued",
        )
        res = self.run_merge()
        self.assertEqual(res.returncode, 3, res.stderr)
        self.assertIn(self.base_sha, res.stderr)

    def test_github_push_before_the_merge_refused(self):
        pr = {"state": "OPEN", "headRefOid": self.commit_sha, "isDraft": False, "mergeable": "MERGEABLE",
              "mergeStateStatus": "CLEAN"}
        self._configure_gh(pr_views=[pr, {**pr, "headRefOid": self.base_sha}])
        self.assert_refused(self.run_merge(), "head of the PR")

    def test_github_check_result_that_gh_does_not_document_refused(self):
        for bucket in ("allowed", "manual", "PASS", ""):
            with self.subTest(bucket=bucket):
                self._configure_gh(checks=[{"name": "ci/odd", "bucket": bucket, "link": "", "state": ""}])
                self.assert_refused(self.run_merge(), "ci/odd")

    def test_github_pass_and_skipping_checks_allowed(self):
        self._configure_gh(checks=[
            {"name": "ci/test", "bucket": "pass", "link": "", "state": "SUCCESS"},
            {"name": "ci/optional", "bucket": "skipping", "link": "", "state": "SKIPPED"},
        ])
        res = self.run_merge()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.gh_merge_calls()), 1)

    def test_origin_mismatch_refused(self):
        self._set_origin_url("https://github.com/other/project.git")
        self.assert_refused(self.run_merge(), "origin", "repository", "repo")

    def test_origin_with_the_same_path_on_another_host_refused(self):
        for url in ("https://gitlab.example/owner/project.git", "git@gitlab.example:owner/project.git",
                    "https://github.com.example/owner/project.git", "/srv/git/owner/project.git"):
            with self.subTest(origin=url):
                self._set_origin_url(url)
                self.assert_refused(self.run_merge(), "origin")

    def test_origin_url_forms_accepted(self):
        forms = [
            f"https://github.com/{self.GITHUB_OWNER}/{self.GITHUB_REPO}",
            f"https://github.com/{self.GITHUB_OWNER.upper()}/{self.GITHUB_REPO.upper()}.git",
            f"git@github.com:{self.GITHUB_OWNER}/{self.GITHUB_REPO}.git",
            f"ssh://git@github.com:22/{self.GITHUB_OWNER}/{self.GITHUB_REPO}.git",
            f"ssh://git@ssh.github.com:443/{self.GITHUB_OWNER}/{self.GITHUB_REPO}.git",
        ]
        for url in forms:
            with self.subTest(origin=url):
                self._configure_gh()
                self.gh_log.unlink(missing_ok=True)
                self._set_origin_url(url)
                res = self.run_merge()
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(len(self.gh_merge_calls()), 1)


class MergeChangeGitLabTest(MergeChangeTestBase):
    def setUp(self):
        super().setUp()
        self._switch_to_gitlab()

    def test_gitlab_good_merge_and_exact_args_with_squash_setting(self):
        for squash_option, expected_squash in (("default_on", True), ("always", True), ("default_off", False)):
            with self.subTest(squash_option=squash_option):
                self.glab_log.unlink(missing_ok=True)
                self._configure_glab(project={"squash_option": squash_option})
                res = self.run_merge(pr=self.mr_url)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(self.gh_calls(), [])
                merges = self.glab_merge_calls()
                self.assertEqual(len(merges), 1, self.glab_calls())
                self.assertEqual(merges[0]["host"], self.GITLAB_HOST)
                self.assertEqual(merges[0]["fields"]["sha"], self.commit_sha)
                self.assertIs(merges[0]["fields"]["squash"], expected_squash)
                self.assertNotIn("auto_merge", merges[0]["fields"])
                self.assertNotIn("merge_when_pipeline_succeeds", merges[0]["fields"])

    def test_gitlab_already_merged_at_this_commit_exits_0_without_merge_call(self):
        self._configure_glab(mr={"state": "merged", "sha": self.commit_sha})
        res = self.run_merge(pr=self.mr_url)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.glab_merge_calls(), [])

    def test_gitlab_already_merged_at_other_commit_refused(self):
        self._configure_glab(mr={"state": "merged", "sha": self.base_sha})
        self.assert_refused(self.run_merge(pr=self.mr_url), "commit", "head", "merged")

    def test_gitlab_closed_mr_refused(self):
        self._configure_glab(mr={"state": "closed"})
        self.assert_refused(self.run_merge(pr=self.mr_url), "closed", "open", "state")

    def test_gitlab_state_that_gitlab_does_not_document_refused(self):
        for state in ("open", "OPENED", "merged ", "MERGED"):
            with self.subTest(state=state):
                self._configure_glab(mr={"state": state})
                self.assert_refused(self.run_merge(pr=self.mr_url), "unknown state")

    def test_gitlab_wrong_head_commit_refused(self):
        self._configure_glab(mr={"sha": self.base_sha})
        self.assert_refused(self.run_merge(pr=self.mr_url), "commit", "head")

    def test_gitlab_draft_mr_refused(self):
        self._configure_glab(mr={"draft": True, "detailed_merge_status": "draft_status"})
        self.assert_refused(self.run_merge(pr=self.mr_url), "draft")

    def test_gitlab_conflicting_mr_refused(self):
        self._configure_glab(mr={"has_conflicts": True, "detailed_merge_status": "conflict"})
        self.assert_refused(self.run_merge(pr=self.mr_url), "conflict")

    def test_gitlab_accepted_but_not_finished_exits_4(self):
        self._configure_glab(merge_behavior="queued")
        res = self.run_merge(pr=self.mr_url)
        self.assertEqual(res.returncode, 4, res.stderr)
        self.assertTrue(res.stderr.strip())
        self.assertEqual(len(self.glab_merge_calls()), 1)

    def test_gitlab_neither_open_nor_merged_after_the_merge_call_exits_2(self):
        for state in ("closed", "archived"):
            with self.subTest(state=state):
                self._configure_glab(merge_behavior=f"becomes {state}")
                res = self.run_merge(pr=self.mr_url)
                self.assertEqual(res.returncode, 2, res.stderr)
                self.assertIn(state, res.stderr)

    def test_gitlab_still_merging_from_an_earlier_run_exits_4_without_merge_call(self):
        self._configure_glab(mr={"state": "locked"})
        res = self.run_merge(pr=self.mr_url)
        self.assertEqual(res.returncode, 4, res.stderr)
        self.assertTrue(res.stderr.strip())
        self.assertEqual(self.glab_merge_calls(), [])

    def test_gitlab_merging_another_commit_refused(self):
        self._configure_glab(mr={"state": "locked", "sha": self.base_sha})
        self.assert_refused(self.run_merge(pr=self.mr_url), "commit")

    def test_gitlab_merge_call_fails_while_open_exits_2(self):
        self._configure_glab(merge_behavior="fail_open")
        res = self.run_merge(pr=self.mr_url)
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertIn("not known", res.stderr)
        self.assertIn("cannot be merged", res.stderr)
        self.assertEqual(len(self.glab_merge_calls()), 1)

    def test_gitlab_merge_call_that_fails_on_the_way_exits_2(self):
        self._configure_glab(merge_behavior="bad gateway")
        res = self.run_merge(pr=self.mr_url)
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertIn("not known", res.stderr)

    def test_gitlab_merge_call_fails_but_mr_is_merged_exits_0(self):
        self._configure_glab(merge_behavior="fail_merged")
        res = self.run_merge(pr=self.mr_url)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.glab_merge_calls()), 1)

    def test_gitlab_blocker_not_approved_refused(self):
        self._configure_glab(mr={"detailed_merge_status": "not_approved"})
        self.assert_refused(self.run_merge(pr=self.mr_url), "approv")

    def test_gitlab_blocker_discussions_not_resolved_refused(self):
        self._configure_glab(mr={"detailed_merge_status": "discussions_not_resolved"})
        self.assert_refused(self.run_merge(pr=self.mr_url), "discussion")

    def test_gitlab_blocker_draft_status_refused(self):
        self._configure_glab(mr={"detailed_merge_status": "draft_status"})
        self.assert_refused(self.run_merge(pr=self.mr_url), "draft")

    def test_gitlab_blocker_requested_changes_refused(self):
        self._configure_glab(mr={"detailed_merge_status": "requested_changes"})
        self.assert_refused(self.run_merge(pr=self.mr_url), "change")

    def test_gitlab_blocker_need_rebase_refused(self):
        self._configure_glab(mr={"detailed_merge_status": "need_rebase"})
        self.assert_refused(self.run_merge(pr=self.mr_url), "rebase", "behind", "default branch")

    def test_gitlab_unknown_merge_status_refused(self):
        self._configure_glab(mr={"detailed_merge_status": "policies_denied"})
        self.assert_refused(self.run_merge(pr=self.mr_url), "policies")

    def test_gitlab_status_that_contradicts_the_rest_refused(self):
        # The MR is open and its pipeline passes, but GitLab says otherwise.
        for status, word in (("not_open", "not open"), ("ci_must_pass", "pipeline"), ("ci_still_running", "pipeline")):
            with self.subTest(status=status):
                self._configure_glab(mr={"detailed_merge_status": status})
                self.assert_refused(self.run_merge(pr=self.mr_url), word)

    def test_gitlab_still_computing_then_mergeable_passes(self):
        self._configure_glab(
            detailed_merge_status_sequence=["unchecked", "checking", "preparing", "approvals_syncing", "mergeable"]
        )
        res = self.run_merge(pr=self.mr_url)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.glab_merge_calls()), 1)

    def test_gitlab_approval_withdrawn_before_the_merge_refused(self):
        # The first look reads the MR twice: for its state and for its pipeline.
        self._configure_glab(detailed_merge_status_sequence=["mergeable", "mergeable", "not_approved"])
        self.assert_refused(self.run_merge(pr=self.mr_url), "approv")

    def test_gitlab_no_pipeline_refused(self):
        self._configure_glab(mr={"head_pipeline": None})
        self.assert_refused(self.run_merge(pr=self.mr_url), "check", "pipeline")

    def test_gitlab_skipped_pipeline_refused(self):
        self._configure_glab(
            mr={"head_pipeline": {"id": 100, "project_id": 11, "sha": self.commit_sha, "status": "skipped", "web_url": ""}}
        )
        self.assert_refused(self.run_merge(pr=self.mr_url), "check", "pipeline")

    def test_gitlab_pipeline_of_another_commit_refused(self):
        self._configure_glab(
            mr={"head_pipeline": {"id": 100, "project_id": 11, "sha": self.base_sha, "status": "success", "web_url": ""}}
        )
        self.assert_refused(self.run_merge(pr=self.mr_url), "check", "pending", "pipeline")

    def test_gitlab_failed_child_pipeline_only_in_pipeline_status_refused(self):
        self._configure_glab(
            mr={"head_pipeline": {"id": 100, "project_id": 11, "sha": self.commit_sha, "status": "failed", "web_url": ""}},
            pipelines={"100": [{"name": "parent-ok", "status": "success", "allow_failure": False, "web_url": ""}]},
        )
        self.assert_refused(self.run_merge(pr=self.mr_url), "check", "fail", "pipeline")

    def test_gitlab_failed_job_without_allow_failure_refused(self):
        self._configure_glab(
            pipelines={"100": [{"name": "unit", "status": "failed", "allow_failure": False, "web_url": ""}]}
        )
        self.assert_refused(self.run_merge(pr=self.mr_url), "check", "fail")

    def test_gitlab_optional_job_that_is_still_canceling_refused(self):
        self._configure_glab(
            pipelines={"100": [{"name": "deploy", "status": "canceling", "allow_failure": True, "web_url": ""}]}
        )
        self.assert_refused(self.run_merge(pr=self.mr_url), "deploy", "pending")

    def test_gitlab_pipeline_that_ran_in_the_fork_is_read_there(self):
        fork = {"id": 100, "project_id": 99, "sha": self.commit_sha, "status": "success"}
        self._configure_glab(mr={"head_pipeline": fork})
        res = self.run_merge(pr=self.mr_url)
        self.assertEqual(res.returncode, 0, res.stderr)
        self._configure_glab(
            mr={"head_pipeline": fork},
            pipelines={"100": [{"name": "unit", "status": "running", "allow_failure": False, "web_url": ""}]},
        )
        self.glab_log.unlink()
        self.assert_refused(self.run_merge(pr=self.mr_url), "unit")

    def test_gitlab_unknown_job_status_refused(self):
        self._configure_glab(
            pipelines={"100": [{"name": "unit", "status": "quarantined", "allow_failure": False, "web_url": ""}]}
        )
        self.assert_refused(self.run_merge(pr=self.mr_url), "quarantined")

    def test_gitlab_job_that_runs_again_after_the_pipeline_passed_refused(self):
        for status in ("running", "pending", "preparing", "waiting_for_resource", "waiting_for_callback"):
            with self.subTest(status=status):
                self._configure_glab(
                    pipelines={"100": [{"name": "unit", "status": status, "allow_failure": False, "web_url": ""}]}
                )
                self.assert_refused(self.run_merge(pr=self.mr_url), "pending")

    def test_gitlab_job_that_an_ended_pipeline_never_started_passes(self):
        self._configure_glab(
            pipelines={"100": [{"name": "later", "status": "created", "allow_failure": False, "web_url": ""}]}
        )
        res = self.run_merge(pr=self.mr_url)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_gitlab_failed_job_with_allow_failure_passes(self):
        self._configure_glab(
            pipelines={
                "100": [
                    {"name": "unit", "status": "success", "allow_failure": False, "web_url": ""},
                    {"name": "flaky", "status": "failed", "allow_failure": True, "web_url": ""},
                ]
            }
        )
        res = self.run_merge(pr=self.mr_url)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.glab_merge_calls()), 1)

    def test_gitlab_optional_manual_job_passes(self):
        self._configure_glab(
            pipelines={
                "100": [
                    {"name": "unit", "status": "success", "allow_failure": False, "web_url": ""},
                    {"name": "deploy", "status": "manual", "allow_failure": True, "web_url": ""},
                ]
            }
        )
        res = self.run_merge(pr=self.mr_url)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.glab_merge_calls()), 1)

    def test_gitlab_required_manual_job_refused(self):
        self._configure_glab(
            pipelines={
                "100": [
                    {"name": "unit", "status": "success", "allow_failure": False, "web_url": ""},
                    {"name": "gate", "status": "manual", "allow_failure": False, "web_url": ""},
                ]
            }
        )
        self.assert_refused(self.run_merge(pr=self.mr_url), "check", "manual")


class MergeChangeApprovalTest(MergeChangeTestBase):
    def test_approval_source_web_passes(self):
        self._configure_t3(messages=[self._approval_message(self.pr_url, self.commit_sha, creation_source="web")])
        res = self.run_merge()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.gh_merge_calls()), 1)

    def test_approval_source_mobile_passes(self):
        self._configure_t3(messages=[self._approval_message(self.pr_url, self.commit_sha, creation_source="mobile")])
        res = self.run_merge()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.gh_merge_calls()), 1)

    def test_approval_from_env_t3code_thread_id_passes(self):
        self._configure_t3(messages=[self._approval_message(self.pr_url, self.commit_sha)])
        res = self.run_merge(thread=None, env_overrides={"T3CODE_THREAD_ID": self.THREAD_ID})
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.gh_merge_calls()), 1)

    def test_approval_source_server_refused(self):
        self._configure_t3(messages=[self._approval_message(self.pr_url, self.commit_sha, creation_source="server")])
        self.assert_refused(self.run_merge(), "approv")

    def test_approval_source_mcp_refused(self):
        self._configure_t3(messages=[self._approval_message(self.pr_url, self.commit_sha, creation_source="mcp")])
        self.assert_refused(self.run_merge(), "approv")

    def test_approval_created_by_agent_refused(self):
        self._configure_t3(messages=[self._approval_message(self.pr_url, self.commit_sha, created_by="agent")])
        self.assert_refused(self.run_merge(), "approv")

    def test_approval_role_assistant_refused(self):
        self._configure_t3(messages=[self._approval_message(self.pr_url, self.commit_sha, role="assistant")])
        self.assert_refused(self.run_merge(), "approv")

    def test_approval_another_pr_refused(self):
        other_pr = f"https://github.com/{self.GITHUB_OWNER}/{self.GITHUB_REPO}/pull/99"
        self._configure_t3(messages=[self._approval_message(other_pr, self.commit_sha)])
        self.assert_refused(self.run_merge(), "approv")

    def test_approval_another_commit_refused(self):
        self._configure_t3(messages=[self._approval_message(self.pr_url, self.base_sha)])
        self.assert_refused(self.run_merge(), "approv")

    def test_approval_short_commit_refused(self):
        self._configure_t3(messages=[self._approval_message(self.pr_url, self.commit_sha[:7])])
        self.assert_refused(self.run_merge(), "approv")

    def test_approval_extra_option_text_refused(self):
        self._configure_t3(messages=[self._approval_message(self.pr_url, self.commit_sha, answer="Merge now")])
        self.assert_refused(self.run_merge(), "approv")

    def test_approval_free_text_ending_with_merge_refused(self):
        question = self._question_line(self.pr_url, self.commit_sha)
        for text in ("Looks good to me.\nMerge", f"{question}\nNot yet, first fix the title.\nMerge"):
            with self.subTest(text=text):
                self._configure_t3(messages=[_t3_msg(text)])
                self.assert_refused(self.run_merge(), "approv")

    def test_approval_later_hold_after_merge_refused(self):
        self._configure_t3(
            messages=[
                self._approval_message(self.pr_url, self.commit_sha, answer="Merge"),
                self._approval_message(self.pr_url, self.commit_sha, answer="Hold"),
            ]
        )
        self.assert_refused(self.run_merge(), "approv", "hold")

    def test_approval_hold_during_the_last_look_refused(self):
        self._configure_t3(messages=[self._approval_message(self.pr_url, self.commit_sha),
                                     self._approval_message(self.pr_url, self.commit_sha, answer="Hold")])
        hold = self.t3_state.rename(self.root / "hold.json")
        self._configure_t3(messages=[self._approval_message(self.pr_url, self.commit_sha)])
        self._configure_gh(pr_views=self._views_with_a_slow_last_look(["cp", str(hold), str(self.t3_state)]))
        self.assert_refused(self.run_merge(), "approv")

    def test_approval_later_merge_after_hold_passes(self):
        self._configure_t3(
            messages=[
                self._approval_message(self.pr_url, self.commit_sha, answer="Hold"),
                self._approval_message(self.pr_url, self.commit_sha, answer="Merge"),
            ]
        )
        res = self.run_merge()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.gh_merge_calls()), 1)

    def test_approval_no_record_refused(self):
        self._configure_t3(messages=[])
        self.assert_refused(self.run_merge(), "approv")

    def test_approval_question_with_long_prefix_before_last_line_passes(self):
        prefix = "Review findings:\n- Fixed bug A\n- Fixed bug B\n\nCommits since last review:\n- none\n\n"
        self._configure_t3(
            messages=[self._approval_message(self.pr_url, self.commit_sha, prefix=prefix, answer="Merge  \n")]
        )
        # An editor ends the file with a newline, which is not part of the question.
        res = self.run_merge(question=f"{prefix}{self._question_line(self.pr_url, self.commit_sha)}\n")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.gh_merge_calls()), 1)

    def test_approval_chat_that_quotes_the_question_and_answer_refused(self):
        quoted = self._approval_message(self.pr_url, self.commit_sha, prefix="I did not choose this:\n")
        for messages in ([quoted], [self._approval_message(self.pr_url, self.commit_sha), quoted]):
            with self.subTest(messages=len(messages)):
                self._configure_t3(messages=messages)
                self.assert_refused(self.run_merge(), "approv")

    def test_approval_of_another_question_text_refused(self):
        line = self._question_line(self.pr_url, self.commit_sha)
        self.assert_refused(self.run_merge(question=f"Open finding: data loss.\n{line}"), "approv")

    def test_question_file_missing_or_without_the_fixed_last_line_exits_2(self):
        line = self._question_line(self.pr_url, self.commit_sha)
        for question in (None, "", "Merge it?", f"{line}\nOr not?", f"Or: {line}"):
            with self.subTest(question=question):
                self.assert_error_exit_2(self.run_merge(question=question), "question")
        res = self.run_merge(question=None, extra_args=("--question", str(self.root / "absent.md")))
        self.assert_error_exit_2(res, "question")


class MergeChangeReviewTest(MergeChangeTestBase):
    def _approve_current(self):
        self._configure_gh(pr={"headRefOid": self.commit_sha})
        self._configure_t3(messages=[self._approval_message(self.pr_url, self.commit_sha)])

    def test_review_missing_refused(self):
        self._clear_reviews()
        self.assert_refused(self.run_merge(), "review", "app.py")

    def test_review_without_reviewed_md_ignored(self):
        self._clear_reviews()
        self._record_review(self.commit_sha, report=None)
        self.assert_refused(self.run_merge(), "review")

    def test_review_with_empty_reviewed_md_ignored(self):
        self._clear_reviews()
        self._record_review(self.commit_sha, report="   \n\t\n")
        self.assert_refused(self.run_merge(), "review")

    def test_review_without_change_json_ignored(self):
        self._clear_reviews()
        self._record_review(self.commit_sha, write_change=False)
        self.assert_refused(self.run_merge(), "review")

    def test_review_newest_complete_counts_not_older(self):
        self._clear_reviews()
        # Older review recorded base_sha (stale), newer complete review recorded commit_sha.
        self._record_review(self.base_sha, name="review-20260101-100000-1")
        self._record_review(self.commit_sha, name="review-20260101-120000-1")
        # Even newer incomplete folder must be ignored.
        self._record_review(self.base_sha, name="review-20260101-130000-1", report=None)
        res = self.run_merge()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.gh_merge_calls()), 1)

    def test_review_older_matching_ignored_when_newer_complete_mismatches(self):
        self._clear_reviews()
        self._record_review(self.commit_sha, name="review-20260101-100000-1")
        self._record_review(self.base_sha, name="review-20260101-120000-1")
        self.assert_refused(self.run_merge(), "review", "app.py")

    def test_review_only_docs_changed_after_review_passes(self):
        self.commit_sha = self._make_feature_commit(
            {
                "README.md": "# Updated\n",
                "sub/README.md": "# Sub\n",
                "GLOSSARY.md": "# Glossary\n",
                "CHANGELOG.md": "# Changelog\n",
                "docs/adr/0021-captain.md": "# ADR\n",
                "docs/research/notes.md": "# Notes\n",
            },
            message="Docs only after review",
        )
        self._approve_current()
        res = self.run_merge()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.gh_merge_calls()), 1)

    def test_review_skill_md_changed_after_review_refused(self):
        self.commit_sha = self._make_feature_commit({"skills/demo/SKILL.md": "# Skill\n"}, message="Add skill")
        self._approve_current()
        self.assert_refused(self.run_merge(), "skills/demo/SKILL.md", "review")

    def test_review_agents_md_changed_after_review_refused(self):
        self.commit_sha = self._make_feature_commit({"AGENTS.md": "# Updated\n"}, message="Edit AGENTS")
        self._approve_current()
        self.assert_refused(self.run_merge(), "AGENTS.md", "review")

    def test_review_script_changed_after_review_refused(self):
        self.commit_sha = self._make_feature_commit({"bin/tool": "#!/bin/sh\n"}, message="Add script")
        self._approve_current()
        self.assert_refused(self.run_merge(), "bin/tool", "review")

    def test_review_deleted_code_file_after_review_refused(self):
        self.commit_sha = self._make_feature_commit({}, delete=("app.py",), message="Delete app.py")
        self._approve_current()
        self.assert_refused(self.run_merge(), "app.py", "review")

    def test_review_code_file_renamed_into_docs_adr_refused(self):
        # Renaming a code file into docs/adr/ removes the code file, so it must be refused.
        content = (self.repo / "app.py").read_text(encoding="utf-8")
        self.commit_sha = self._make_feature_commit(
            {"docs/adr/0099-app.md": content},
            delete=("app.py",),
            message="Rename app.py to docs/adr",
        )
        self._approve_current()
        self.assert_refused(self.run_merge(), "app.py", "review")

    def test_review_docs_only_pr_without_review_passes(self):
        self._clear_reviews()
        self._git(["checkout", "-q", "-B", "feature", self.base_sha])
        self.commit_sha = self._make_feature_commit(
            {"README.md": "# Docs only PR\n", "docs/adr/0001-doc.md": "# Doc\n"},
            message="Docs only",
            push=False,
        )
        self._git(["push", "-q", "-f", "origin", "feature"])
        self._approve_current()
        res = self.run_merge()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.gh_merge_calls()), 1)

    def test_review_needed_once_another_branch_is_the_default_during_the_last_look(self):
        # The code is on the default branch already and the PR adds only documentation, until the default is a branch
        # without that code.
        self._clear_reviews()
        self._git(["branch", "release", self.DEFAULT_BRANCH], cwd=self.bare)
        self._git(["push", "-q", "origin", f"{self.commit_sha}:refs/heads/{self.DEFAULT_BRANCH}"])
        self.commit_sha = self._make_feature_commit({"README.md": "# Only documentation\n"})
        self._approve_current()
        res = self.run_merge()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.gh_log.unlink()
        self._configure_gh(pr_views=self._views_with_a_slow_last_look(self._switch_default_branch("release")))
        self.assert_refused(self.run_merge(), "no finished review")

    def test_review_fetches_commit_from_origin_when_missing_locally(self):
        # Push a doc-only commit onto origin/feature from another clone so local repo lacks it.
        remote_sha = self._push_to_bare_branch("feature", {"README.md": "# Remote doc update\n"})
        check = subprocess.run(
            ["git", "cat-file", "-e", remote_sha],
            cwd=self.repo,
            capture_output=True,
        )
        self.assertNotEqual(check.returncode, 0, "commit must not exist locally before merge-change runs")
        self.commit_sha = remote_sha
        self._approve_current()
        res = self.run_merge()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.gh_merge_calls()), 1)


class MergeChangeOptOutTest(MergeChangeTestBase):
    def setUp(self):
        super().setUp()
        # No approval in T3 by default in opt-out tests.
        self._configure_t3(messages=[])

    def test_opt_out_exact_line_on_origin_default_branch_merges_without_approval(self):
        for line in (OPT_OUT_LINE, f"- {OPT_OUT_LINE}"):
            with self.subTest(line=line):
                self.gh_log.unlink(missing_ok=True)
                self._configure_gh()
                self._push_to_bare_branch(self.DEFAULT_BRANCH, {"AGENTS.md": f"# Project\n\n{line}\n"})
                res = self.run_merge(question=None, thread=None)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(len(self.gh_merge_calls()), 1)

    def test_opt_out_still_requires_checks_and_review(self):
        self._push_to_bare_branch(self.DEFAULT_BRANCH, {"AGENTS.md": f"# Project\n\n{OPT_OUT_LINE}\n"})

        # Failing checks still refused.
        self._configure_gh(checks=[{"name": "ci", "bucket": "fail", "link": "", "state": "FAILURE"}])
        self.assert_refused(self.run_merge(), "check", "fail")

        # Missing review still refused.
        self._configure_gh()
        self._clear_reviews()
        self.assert_refused(self.run_merge(), "review")

    def test_opt_out_only_on_pr_branch_refused(self):
        self.commit_sha = self._make_feature_commit(
            {"AGENTS.md": f"# Project\n\n{OPT_OUT_LINE}\n"},
            message="Attempt opt-out on PR branch",
        )
        self._record_review(self.commit_sha, name="review-20260101-130000-1")
        self._configure_gh(pr={"headRefOid": self.commit_sha})
        self.assert_refused(self.run_merge(), "approv")

    def test_opt_out_on_pr_branch_refused_when_another_fetch_runs_at_the_same_time(self):
        self.commit_sha = self._make_feature_commit({"AGENTS.md": f"# Project\n\n{OPT_OUT_LINE}\n"})
        self._record_review(self.commit_sha, name="review-20260101-130000-1")
        self._configure_gh(pr={"headRefOid": self.commit_sha})
        # The default branch has moved on, so that it must be fetched.
        self._push_to_bare_branch(self.DEFAULT_BRANCH, {"other.py": "o = 1\n"})
        fetched = self.root / "fetched"
        # A git that, right after each fetch, has fetched the PR's branch too, as another process could.
        _make_executable(self.bin_dir / "git", f"""#!{sys.executable}
import subprocess, sys
code = subprocess.run([{shutil.which("git")!r}, *sys.argv[1:]]).returncode
if "fetch" in sys.argv:
    with open({str(self.repo / ".git/FETCH_HEAD")!r}, "w") as f:
        f.write("{self.commit_sha}\\t\\tbranch 'feature' of origin\\n")
    open({str(fetched)!r}, "w").close()
sys.exit(code)
""")
        self.assert_refused(self.run_merge(), "approv")
        self.assertTrue(fetched.exists(), "the default branch was not fetched")

    def test_opt_out_only_in_local_checkout_refused(self):
        (self.repo / "AGENTS.md").write_text(f"# Project\n\n{OPT_OUT_LINE}\n", encoding="utf-8")
        self.assert_refused(self.run_merge(), "approv")

    def test_opt_out_stale_local_default_branch_refused(self):
        # Put opt-out on origin/main and fetch it so local origin/main has it.
        self._push_to_bare_branch(self.DEFAULT_BRANCH, {"AGENTS.md": f"# Project\n\n{OPT_OUT_LINE}\n"})
        self._git(["fetch", "-q", "origin", self.DEFAULT_BRANCH])
        # Now remove opt-out on origin/main without fetching locally.
        self._push_to_bare_branch(self.DEFAULT_BRANCH, {"AGENTS.md": "# Project\n"})
        self.assert_refused(self.run_merge(), "approv")

    def test_opt_out_removed_during_the_last_look_refused(self):
        self._push_to_bare_branch(self.DEFAULT_BRANCH, {"AGENTS.md": f"# Project\n\n{OPT_OUT_LINE}\n"})
        opted_out = self._git(["rev-parse", self.DEFAULT_BRANCH], cwd=self.bare)
        removed = self._push_to_bare_branch(self.DEFAULT_BRANCH, {"AGENTS.md": "# Project\n"})
        ref = ["git", "-C", str(self.bare), "update-ref", f"refs/heads/{self.DEFAULT_BRANCH}"]
        subprocess.run([*ref, opted_out], check=True)
        self._configure_gh(pr_views=self._views_with_a_slow_last_look([*ref, removed]))
        self.assert_refused(self.run_merge(), "approv")

    def test_opt_out_of_a_branch_that_stops_being_the_default_during_the_last_look_refused(self):
        self._git(["branch", "release", self.DEFAULT_BRANCH], cwd=self.bare)
        self._push_to_bare_branch(self.DEFAULT_BRANCH, {"AGENTS.md": f"# Project\n\n{OPT_OUT_LINE}\n"})
        self._configure_gh(pr_views=self._views_with_a_slow_last_look(self._switch_default_branch("release")))
        self.assert_refused(self.run_merge(), "approv")

    def test_opt_out_similar_line_refused(self):
        for line in (
            "Captain-run changes merge without asking.",
            f"Note: {OPT_OUT_LINE}",
            f"{OPT_OUT_LINE} Always.",
        ):
            with self.subTest(line=line):
                self._push_to_bare_branch(self.DEFAULT_BRANCH, {"AGENTS.md": f"# Project\n\n{line}\n"})
                self.assert_refused(self.run_merge(), "approv")


if __name__ == "__main__":
    unittest.main()
