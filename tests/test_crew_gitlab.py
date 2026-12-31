import json
import os
import re
import subprocess
import sys
import unittest
import urllib.parse
from pathlib import Path

import test_crew_workflow as crew


FAKE_FORBIDDEN_GH_SCRIPT = r"""#!{python}
import json
import os
import sys
from pathlib import Path

log_file = os.environ.get("GH_LOG_FILE")
if log_file:
    with Path(log_file).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd()}) + "\n")
print(f"fake gh: gh must not be called in a GitLab run (argv={sys.argv[1:]})", file=sys.stderr)
sys.exit(1)
"""


FAKE_GLAB_SCRIPT = r"""#!{python}
import json
import os
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

STATE_FILE = Path(os.environ["GLAB_STATE_FILE"])
LOG_FILE = Path(os.environ["GLAB_LOG_FILE"])
BARE_REMOTE = os.environ["GLAB_BARE_REMOTE"]
CUTOFF_FILE = os.environ.get("GLAB_CUTOFF_FILE", "")
CUTOFF_ONCE = os.environ.get("GLAB_CUTOFF_ONCE", "")
CUTOFF_ON = os.environ.get("GLAB_CUTOFF_ON", "create")


def log_call(entry):
    with LOG_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def load_state():
    return json.loads(STATE_FILE.read_text(encoding="utf-8"))


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def git_out(args):
    proc = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def remote_head_oid(branch):
    rc, out, _ = git_out(["--git-dir", BARE_REMOTE, "rev-parse", f"refs/heads/{branch}"])
    return out if rc == 0 else ""


def is_ancestor(ancestor_branch, descendant_branch):
    rc, _, _ = git_out([
        "--git-dir",
        BARE_REMOTE,
        "merge-base",
        "--is-ancestor",
        f"refs/heads/{ancestor_branch}",
        f"refs/heads/{descendant_branch}",
    ])
    return rc == 0


def parse_typed_value(raw):
    if raw.startswith("@"):
        path = Path(raw[1:])
        if not path.is_file():
            raise ValueError(f"glab: open {raw[1:]}: no such file or directory")
        return path.read_text(encoding="utf-8")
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
            continue
        if tok.startswith("--hostname="):
            host = tok.split("=", 1)[1]
            i += 1
            continue
        if tok in ("-X", "--method"):
            if i + 1 >= len(rest):
                raise ValueError(f"fake glab: {tok} requires a value")
            method = rest[i + 1].upper()
            i += 2
            continue
        if tok.startswith("--method="):
            method = tok.split("=", 1)[1].upper()
            i += 1
            continue
        if tok in ("-f", "--raw-field"):
            if i + 1 >= len(rest):
                raise ValueError(f"fake glab: {tok} requires key=value")
            take_kv(rest[i + 1], raw_fields, typed=False)
            i += 2
            continue
        if tok.startswith("--raw-field="):
            take_kv(tok.split("=", 1)[1], raw_fields, typed=False)
            i += 1
            continue
        if tok in ("-F", "--field"):
            if i + 1 >= len(rest):
                raise ValueError(f"fake glab: {tok} requires key=value")
            take_kv(rest[i + 1], typed_fields, typed=True)
            i += 2
            continue
        if tok.startswith("--field="):
            take_kv(tok.split("=", 1)[1], typed_fields, typed=True)
            i += 1
            continue
        if tok == "--paginate":
            paginate = True
            i += 1
            continue
        if tok == "--output":
            if i + 1 >= len(rest):
                raise ValueError("fake glab: --output requires a value")
            output_fmt = rest[i + 1]
            i += 2
            continue
        if tok.startswith("--output="):
            output_fmt = tok.split("=", 1)[1]
            i += 1
            continue
        if tok.startswith("-"):
            raise ValueError(f"fake glab: unsupported flag: {tok}")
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


def trigger_cutoff(kind):
    if CUTOFF_FILE and CUTOFF_ONCE and CUTOFF_ON == kind and not Path(CUTOFF_ONCE).exists():
        Path(CUTOFF_ONCE).write_text("cut", encoding="utf-8")
        Path(CUTOFF_FILE).write_text("cut", encoding="utf-8")


def refresh_mr(mr):
    if mr["state"] == "opened":
        sha = remote_head_oid(mr["source_branch"])
        if sha:
            mr["sha"] = sha
            seen = mr.setdefault("seen_shas", [])
            if sha not in seen:
                seen.append(sha)
    return mr


def current_merge_status(state, mr, consume_sequence=False):
    seq = state.get("detailed_merge_status_sequence")
    if seq:
        status = seq[0]
        if consume_sequence and len(seq) > 1:
            seq.pop(0)
        return status
    if state.get("auto_need_rebase") and mr["state"] == "opened":
        if not is_ancestor(mr["target_branch"], mr["source_branch"]):
            return "need_rebase"
        return "mergeable"
    return mr.get("detailed_merge_status", "mergeable")


def current_head_pipeline(state, mr, host):
    if state.get("pipeline_views"):
        views = state["pipeline_views"]
        pipe = views[0]
        if len(views) > 1:
            views.pop(0)
    elif state.get("push_pipelines"):
        pipes = state["push_pipelines"]
        idx = max(0, len(mr.get("seen_shas", [])) - 1)
        pipe = pipes[min(idx, len(pipes) - 1)]
    elif "head_pipeline" in state:
        pipe = state["head_pipeline"]
    else:
        pipe = {
            "id": 100,
            "sha": "<HEAD>",
            "status": "success",
            "web_url": f"https://{host}/{state['expected_path']}/-/pipelines/100",
        }
    if isinstance(pipe, dict):
        pipe = dict(pipe)
        if pipe.get("sha") == "<HEAD>":
            pipe["sha"] = mr["sha"]
    return pipe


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
        "cwd": os.getcwd(),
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

    expected_prefix = "projects/" + urllib.parse.quote(state["expected_path"], safe="")
    split = urllib.parse.urlsplit(endpoint)
    path_part = split.path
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

    # 1. GET <P> (project)
    if method == "GET" and rel == "":
        if qs:
            log_entry["error"] = f"unexpected query params: {qs}"
            log_call(log_entry)
            print(f"fake glab: unexpected query params on project endpoint: {qs}", file=sys.stderr)
            return 1
        log_call(log_entry)
        print(json.dumps(state["project"]))
        return 0

    # 2. GET <P>/merge_requests (find MR)
    if method == "GET" and rel == "/merge_requests":
        allowed_qs = {"source_branch", "state", "per_page"}
        extra_qs = set(qs) - allowed_qs
        if extra_qs:
            log_entry["error"] = f"unexpected query params: {sorted(extra_qs)}"
            log_call(log_entry)
            print(f"fake glab: unexpected query params on merge_requests: {sorted(extra_qs)}", file=sys.stderr)
            return 1
        wanted_branch = qs.get("source_branch", [None])[0]
        wanted_state = qs.get("state", ["opened"])[0]
        if state.get("same_branch_mrs"):
            for mr in state["mrs"]:
                if mr["title"] == "Not ours":
                    mr["source_branch"] = wanted_branch
        out = []
        for mr in state["mrs"]:
            refresh_mr(mr)
            if wanted_branch is not None and mr["source_branch"] != wanted_branch:
                continue
            if wanted_state != "all" and mr["state"] != wanted_state:
                continue
            out.append({
                "iid": mr["iid"],
                "web_url": mr["web_url"],
                "state": mr["state"],
                "source_branch": mr["source_branch"],
                "target_branch": mr["target_branch"],
                "source_project_id": mr.get("source_project_id", 7),
                "target_project_id": 7,
                "sha": mr["sha"],
            })
        save_state(state)
        log_call(log_entry)
        print(json.dumps(out))
        return 0

    # 3. POST <P>/merge_requests (create MR)
    if method == "POST" and rel == "/merge_requests":
        allowed_fields = {"source_branch", "target_branch", "title", "description", "remove_source_branch"}
        extra_fields = set(fields) - allowed_fields
        if extra_fields:
            log_entry["error"] = f"unsupported fields: {sorted(extra_fields)}"
            log_call(log_entry)
            print(f"fake glab: unsupported fields for create MR: {sorted(extra_fields)}", file=sys.stderr)
            return 1
        for req in ("source_branch", "target_branch", "title"):
            if req not in fields:
                log_entry["error"] = f"missing required field {req}"
                log_call(log_entry)
                print(f"fake glab: missing required field {req!r}", file=sys.stderr)
                return 1
        iid = state["next_iid"]
        state["next_iid"] = iid + 1
        sha = remote_head_oid(fields["source_branch"])
        mr = {
            "iid": iid,
            "web_url": f"https://{parsed['host']}/{state['expected_path']}/-/merge_requests/{iid}",
            "state": "opened",
            "source_branch": fields["source_branch"],
            "target_branch": fields["target_branch"],
            "title": fields["title"],
            "description": fields.get("description", ""),
            "remove_source_branch": fields.get("remove_source_branch"),
            "sha": sha,
            "draft": state.get("mr_draft", False),
            "has_conflicts": state.get("mr_has_conflicts", False),
            "detailed_merge_status": state.get("detailed_merge_status", "mergeable"),
            "seen_shas": [sha] if sha else [],
        }
        state["mrs"].append(mr)
        save_state(state)
        log_call(log_entry)
        trigger_cutoff("create")
        print(json.dumps({
            "iid": mr["iid"],
            "web_url": mr["web_url"],
            "state": mr["state"],
            "sha": mr["sha"],
        }))
        return 0

    # 4. GET <P>/merge_requests/<iid> (one MR)
    m_mr = re.fullmatch(r"/merge_requests/(\d+)", rel)
    if method == "GET" and m_mr:
        iid = int(m_mr.group(1))
        mr = next((x for x in state["mrs"] if x["iid"] == iid), None)
        if mr is None:
            log_call(log_entry)
            return http_error(404, "Not Found", {"message": "404 Not found"})
        refresh_mr(mr)
        status = current_merge_status(state, mr, consume_sequence=True)
        # `moved_view`: in these looks, counted from now, the MR and its pipeline are at another commit.
        shown = mr
        moved = state.get("moved_view")
        if moved:
            moved["looks"] = moved.get("looks", 0) + 1
            if moved["looks"] in moved["views"]:
                shown = {**mr, "sha": moved["sha"]}
        pipe = current_head_pipeline(state, shown, parsed["host"])
        save_state(state)
        log_entry["returned_merge_status"] = status
        log_entry["returned_pipeline"] = pipe
        log_call(log_entry)
        print(json.dumps({
            "iid": mr["iid"],
            "state": mr["state"],
            "sha": shown["sha"],
            "web_url": mr["web_url"],
            "draft": mr["draft"],
            "has_conflicts": mr["has_conflicts"],
            "detailed_merge_status": status,
            "head_pipeline": pipe,
        }))
        return 0

    # 5. GET <P>/pipelines/<id>/jobs
    m_jobs = re.fullmatch(r"/pipelines/(\d+)/jobs", rel)
    if method == "GET" and m_jobs:
        pid = m_jobs.group(1)
        pipelines = state.get("pipelines", {})
        if pid in pipelines:
            jobs = pipelines[pid]
        elif pid == "100":
            jobs = [{
                "name": "test",
                "status": "success",
                "allow_failure": False,
                "web_url": f"https://{parsed['host']}/{state['expected_path']}/-/jobs/1",
            }]
        else:
            log_call(log_entry)
            return http_error(404, "Not Found", {"message": "404 Pipeline Not Found"})
        log_call(log_entry)
        if parsed["output"] == "ndjson":
            if jobs:
                print("\n".join(json.dumps(j) for j in jobs))
        else:
            print(json.dumps(jobs))
        return 0

    # 6. PUT <P>/merge_requests/<iid>/merge
    m_merge = re.fullmatch(r"/merge_requests/(\d+)/merge", rel)
    if method == "PUT" and m_merge:
        allowed_fields = {"sha", "squash"}
        extra_fields = set(fields) - allowed_fields
        if extra_fields:
            log_entry["error"] = f"unsupported merge fields: {sorted(extra_fields)}"
            log_call(log_entry)
            print(f"fake glab: unsupported fields for merge MR: {sorted(extra_fields)}", file=sys.stderr)
            return 1
        iid = int(m_merge.group(1))
        mr = next((x for x in state["mrs"] if x["iid"] == iid), None)
        if mr is None:
            log_call(log_entry)
            return http_error(404, "Not Found", {"message": "404 Not found"})
        if mr["state"] != "opened":
            log_call(log_entry)
            return http_error(405, "Method Not Allowed", {"message": f"MR !{iid} is {mr['state']}"})
        live_oid = remote_head_oid(mr["source_branch"])
        sent_sha = fields.get("sha")
        if not sent_sha or sent_sha != live_oid:
            log_entry["error"] = f"sha mismatch: sent={sent_sha} live={live_oid}"
            log_call(log_entry)
            return http_error(409, "Conflict", {"message": f"SHA does not match HEAD of source branch ({live_oid})"})
        status = current_merge_status(state, mr, consume_sequence=False)
        if status not in ("mergeable", "ci_still_running", "ci_must_pass") or state.get("merge_refused"):
            reason = state.get("merge_refuse_message") or (
                "Branch cannot be merged" if status == "need_rebase" else f"Merge request cannot be merged ({status})"
            )
            log_entry["error"] = f"refused: {reason}"
            log_call(log_entry)
            return http_error(422, "Unprocessable Entity", {"message": reason})
        mr["state"] = "merged"
        mr["merged_sha"] = live_oid
        mr["merge_squash"] = fields.get("squash")
        save_state(state)
        log_call(log_entry)
        trigger_cutoff("merge")
        print(json.dumps({
            "iid": mr["iid"],
            "state": mr["state"],
            "sha": mr["sha"],
            "web_url": mr["web_url"],
        }))
        return 0

    msg = f"fake glab: unsupported endpoint: {method} {endpoint}"
    log_entry["error"] = msg
    log_call(log_entry)
    print(msg, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
"""


class CrewGitLabTest(crew.CrewWorkflowTestBase):
    DEFAULT_BRANCH = "devel"
    DEFAULT_HOST = "gitlab.example"
    DEFAULT_PATH = "acme/web/shop"

    def setUp(self):
        self.default_branch = self.DEFAULT_BRANCH
        self.gitlab_host = self.DEFAULT_HOST
        self.gitlab_path = self.DEFAULT_PATH
        self.origin_url = f"https://{self.gitlab_host}/{self.gitlab_path}.git"
        super().setUp()
        self.glab_state = self.root / "glab_state.json"
        self.glab_log = self.root / "glab_calls.jsonl"
        self.extra_env = {
            "GLAB_STATE_FILE": str(self.glab_state),
            "GLAB_LOG_FILE": str(self.glab_log),
            "GLAB_BARE_REMOTE": str(self.bare),
            "CREW_MERGE_LOOK_MS": "10",
        }
        self._configure_glab()

    def _init_git_repo(self):
        self.bare.mkdir()
        self._git(["init", "--bare", "-b", self.default_branch], cwd=self.bare)
        self._git(["clone", str(self.bare), str(self.repo)], cwd=self.root)
        self._git(["config", "user.name", "Test User"])
        self._git(["config", "user.email", "test@example.com"])
        self._set_origin_url(self.origin_url)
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
        self._git(["push", "-u", "origin", self.default_branch])
        self.initial_base_sha = self._git(["rev-parse", "HEAD"]).stdout.strip()

    def _set_origin_url(self, origin_url):
        self.origin_url = origin_url
        self._git(["remote", "set-url", "origin", origin_url])
        self._git(["config", f"url.{self.bare}.insteadOf", origin_url])
        # Verify git config --get remote.origin.url preserves the GitLab URL while git can still reach bare.
        configured = self._git(["config", "--get", "remote.origin.url"]).stdout.strip()
        self.assertEqual(configured, origin_url)

    def _install_fakes(self):
        super()._install_fakes()
        py = sys.executable
        crew._make_executable(self.local_bin / "gh", FAKE_FORBIDDEN_GH_SCRIPT.replace("{python}", py))
        crew._make_executable(self.local_bin / "glab", FAKE_GLAB_SCRIPT.replace("{python}", py))

    def _configure_glab(
        self,
        *,
        expected_host=None,
        expected_path=None,
        default_branch=None,
        squash_option="default_off",
        remove_source_branch_after_merge=True,
        merge_method="merge",
        detailed_merge_status="mergeable",
        extra=None,
    ):
        state = {
            "expected_host": expected_host or self.gitlab_host,
            "expected_path": expected_path or self.gitlab_path,
            "project": {
                "default_branch": default_branch or self.default_branch,
                "squash_option": squash_option,
                "remove_source_branch_after_merge": remove_source_branch_after_merge,
                "merge_method": merge_method,
            },
            "next_iid": 1,
            "mrs": [],
            "detailed_merge_status": detailed_merge_status,
            "pipelines": {},
        }
        if extra:
            state.update(extra)
        self.glab_state.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def _encoded_project(self, path=None):
        return "projects/" + urllib.parse.quote(path or self.gitlab_path, safe="")

    def _pipeline(self, pid, *, sha="<HEAD>", status="success"):
        return {
            "id": pid,
            "sha": sha,
            "status": status,
            "web_url": f"https://{self.gitlab_host}/{self.gitlab_path}/-/pipelines/{pid}",
        }

    def _job(self, jid, name, status="success", *, allow_failure=False):
        return {
            "name": name,
            "status": status,
            "allow_failure": allow_failure,
            "web_url": f"https://{self.gitlab_host}/{self.gitlab_path}/-/jobs/{jid}",
        }

    def glab_calls(self):
        if not self.glab_log.exists():
            return []
        return [json.loads(line) for line in self.glab_log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def glab_mrs(self):
        if not self.glab_state.exists():
            return []
        return json.loads(self.glab_state.read_text(encoding="utf-8")).get("mrs", [])

    def _glab_merge_calls(self):
        return [c for c in self.glab_calls() if c.get("method") == "PUT" and c.get("endpoint", "").endswith("/merge")]

    def _glab_create_calls(self):
        return [c for c in self.glab_calls() if c.get("method") == "POST" and c.get("endpoint", "").endswith("/merge_requests")]

    def _bare_git(self, *args):
        return self._git(["--git-dir", str(self.bare), *args]).stdout.strip()

    def _mr_branch(self):
        return next(b for b in self.remote_branches() if b != self.default_branch)

    def _review_bases(self):
        calls = [json.loads(l)["argv"] for l in self.review_log.read_text(encoding="utf-8").splitlines()]
        return [argv[argv.index("--base") + 1] for argv in calls]

    def _fix(self, *, edits=None, command=None, **value):
        return {
            "match": "^(fix|resolve)",
            "continued": True,
            "edits": edits or {},
            **({"command": command} if command else {}),
            "value": {
                "summary": "Fixed it",
                "files": ["feature.txt"],
                "checks": [],
                "deviations": [],
                "blockedOn": "",
                **value,
            },
        }

    def _push_base_cmd(self, name, content):
        script = self.root / "push_base.sh"
        script.write_text(
            f"set -e; d=$(mktemp -d); git clone -q -b '{self.default_branch}' '{self.bare}' $d; cd $d\n"
            f"printf '{content}' > {name}; git add {name}\n"
            f"git -c user.name=Other -c user.email=other@example.com commit -qm 'Upstream change'\n"
            f"git push -q origin '{self.default_branch}'; rm -rf $d\n",
            encoding="utf-8",
        )
        return ["bash", str(script)]

    def _mutate_glab_state_cmd(self, updates):
        script = self.root / "mutate_glab_state.py"
        script.write_text(
            "import json, pathlib\n"
            f"p = pathlib.Path({str(self.glab_state)!r})\n"
            "state = json.loads(p.read_text(encoding='utf-8'))\n"
            f"state.update({json.dumps(updates)})\n"
            "p.write_text(json.dumps(state, indent=2), encoding='utf-8')\n",
            encoding="utf-8",
        )
        return [sys.executable, str(script)]

    def _run_change(self, *more, answers, specify=None, implement=None, review=None, extra_env=None, **kwargs):
        return self.run_crew(
            agents=[
                specify or self._default_specify(),
                self._default_write_tests(),
                implement or self._default_implement(),
                *([self._default_review()] if review is None else review),
                *more,
            ],
            thread_answers=[self.q.answer("Approve"), *(a if isinstance(a, dict) else self.q.answer(a) for a in answers)],
            pr_waits=[],
            extra_env=extra_env,
            **kwargs,
        )

    # 1. The whole way to a merged MR: non-main default branch, glab only, host & encoded nested path,
    #    exact sha at merge, no auto-merge field, "MR !" in the merge question.
    def test_01_full_run_to_merged_mr_with_non_main_default_branch(self):
        result = self._run_change(answers=["Merge"])
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(result["value"]["result"], "merged")
        self.assertEqual(self.gh_calls(), [], "gh must not be called on GitLab")

        calls = self.glab_calls()
        self.assertTrue(calls, "Expected glab calls")
        expected_prefix = self._encoded_project()
        for call in calls:
            self.assertEqual(call["host"], self.gitlab_host, call)
            self.assertTrue(call["endpoint"].startswith(expected_prefix), call)
            self.assertNotIn("error", call, call)

        mrs = self.glab_mrs()
        self.assertEqual(len(mrs), 1)
        mr = mrs[0]
        self.assertEqual(mr["state"], "merged")
        self.assertEqual(mr["target_branch"], "devel")
        self.assertEqual(mr["web_url"], f"https://{self.gitlab_host}/{self.gitlab_path}/-/merge_requests/1")

        branch_sha = self.remote_branches()[self._mr_branch()]
        merge_cards = self.q.merge_cards()
        self.assertEqual(len(merge_cards), 1, self.q.sent_cards())
        self.assertIn("MR !1", merge_cards[0]["questionText"])
        self.assertIn(branch_sha[:7], merge_cards[0]["message"])

        merge_calls = self._glab_merge_calls()
        self.assertEqual(len(merge_calls), 1)
        self.assertEqual(merge_calls[0]["fields"].get("sha"), branch_sha)
        self.assertNotIn("merge_when_pipeline_succeeds", merge_calls[0]["fields"])
        self.assertNotIn("auto_merge", merge_calls[0]["fields"])
        self.assertEqual(self.remote_branches()["devel"], self.initial_base_sha)

    # 2. origin URL forms: https, scp-style, ssh:// with port (port is not part of API host),
    #    and a second remote on another GitLab host changes nothing.
    def test_02_origin_url_forms_and_extra_remote(self):
        cases = [
            ("https", "https://gitlab.example/acme/web/shop.git", "gitlab.example", "acme/web/shop"),
            ("scp", "git@gitlab.example:acme/web/shop.git", "gitlab.example", "acme/web/shop"),
            ("ssh_port", "ssh://git@gitlab.example:2222/acme/shop.git", "gitlab.example", "acme/shop"),
        ]
        for label, origin_url, host, path in cases:
            with self.subTest(label):
                self.setUp()
                self.gitlab_host = host
                self.gitlab_path = path
                self._set_origin_url(origin_url)
                self._git(["remote", "add", "upstream", "https://other-gitlab.example/other/repo.git"])
                self._configure_glab(expected_host=host, expected_path=path)

                result = self.run_crew(
                    agents=[self._default_specify()],
                    thread_answers=[self.q.answer("Reject")],
                    pr_waits=[],
                )
                self.assertEqual(result["outcome"], "stopped", result)
                self.assertEqual(self.gh_calls(), [])
                calls = self.glab_calls()
                self.assertTrue(calls, f"Expected glab project call for {label}")
                self.assertEqual(calls[0]["host"], host)
                self.assertEqual(calls[0]["endpoint"], self._encoded_project(path))

    # 3. squash follows squash_option (default_off -> False, default_on -> True),
    #    and remove_source_branch follows remove_source_branch_after_merge.
    def test_03_squash_and_remove_source_branch_follow_project_settings(self):
        cases = [
            ("default_off_keep_branch", "default_off", False, False),
            ("default_on_remove_branch", "default_on", True, True),
        ]
        for label, squash_option, remove_branch, expected_squash in cases:
            with self.subTest(label):
                self.setUp()
                self._configure_glab(
                    squash_option=squash_option,
                    remove_source_branch_after_merge=remove_branch,
                )
                result = self._run_change(answers=["Merge"])
                self.assertEqual(result["outcome"], "completed", result)
                self.assertEqual(self.gh_calls(), [])

                create_calls = self._glab_create_calls()
                self.assertEqual(len(create_calls), 1)
                self.assertIs(create_calls[0]["typed_fields"].get("remove_source_branch"), remove_branch)

                merge_calls = self._glab_merge_calls()
                self.assertEqual(len(merge_calls), 1)
                self.assertIs(merge_calls[0]["typed_fields"].get("squash"), expected_squash)

    # 4. A title or summary that starts with "@" arrives literally.
    def test_04_title_and_summary_starting_with_at_sign_arrive_literally(self):
        specify = self._default_specify()
        specify["value"]["title"] = "@scope/pkg: handle leading at-sign"
        implement = self._default_implement()
        implement["value"]["summary"] = "@owner requested literal summary text"

        result = self._run_change(specify=specify, implement=implement, answers=["Hold"])
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(self.gh_calls(), [])

        mrs = self.glab_mrs()
        self.assertEqual(len(mrs), 1)
        self.assertEqual(mrs[0]["title"], "@scope/pkg: handle leading at-sign")
        self.assertTrue(
            mrs[0]["description"].startswith("@owner requested literal summary text"),
            mrs[0]["description"],
        )
        create_calls = self._glab_create_calls()
        self.assertIn("title", create_calls[0]["raw_fields"])
        self.assertIn("description", create_calls[0]["raw_fields"])

    # 4b. GitLab runs a line such as "/approve" in a description as a command, so a summary must not hold one.
    def test_04b_summary_lines_are_never_gitlab_quick_actions(self):
        implement = self._default_implement()
        implement["value"]["summary"] = "Changed the route\n/approve\n  /merge now\n/usr/bin stays"
        result = self._run_change(implement=implement, answers=["Hold"])
        self.assertEqual(result["outcome"], "completed", result)
        description = self.glab_mrs()[0]["description"]
        self.assertNotRegex(description, r"(?m)^\s*/(approve|merge)")
        self.assertIn("\\/approve", description)
        self.assertIn("\n/usr/bin stays", description)

    # 5. An existing MR for the branch is reused after a cut-off; no second one is created.
    def test_05_existing_mr_reused_after_cutoff_without_creating_second(self):
        cutoff_file = self.root / "mr_cutoff.marker"
        cutoff_once = self.root / "mr_cutoff.once"
        cutoff_env = {
            "GLAB_CUTOFF_FILE": str(cutoff_file),
            "GLAB_CUTOFF_ONCE": str(cutoff_once),
            "GLAB_CUTOFF_ON": "create",
        }
        first = self._run_change(
            run_id="run-gl-replay-1",
            answers=["Merge"],
            cutoff_file=cutoff_file,
            cutoff_once=cutoff_once,
            extra_env=cutoff_env,
        )
        self.assertEqual(first["outcome"], "cut_off", first)
        self.assertEqual(len(self.glab_mrs()), 1)

        second = self.run_crew(
            run_id="run-gl-replay-1",
            journal=first["journal"],
            agents=[],
            pr_waits=[],
            preserve_t3_state=True,
        )
        self.assertEqual(second["outcome"], "completed", second)
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(len(self._glab_create_calls()), 1)
        self.assertEqual(len(self.glab_mrs()), 1)
        self.assertEqual(self.glab_mrs()[0]["state"], "merged")

    # 5b. An MR from a fork, or into another branch, with a branch of the same name is not this run's MR.
    def test_05b_mrs_of_a_fork_or_into_another_branch_are_not_reused(self):
        other = {"state": "opened", "source_branch": "crew/x", "target_branch": "devel", "title": "Not ours", "sha": "0" * 40,
                 "draft": False, "has_conflicts": False, "detailed_merge_status": "mergeable"}
        mrs = [{**other, "iid": 90, "web_url": "https://gitlab.example/acme/web/shop/-/merge_requests/90", "source_project_id": 8},
               {**other, "iid": 91, "web_url": "https://gitlab.example/acme/web/shop/-/merge_requests/91", "target_branch": "release"}]
        self._configure_glab(extra={"mrs": mrs, "same_branch_mrs": True})
        result = self._run_change(answers=["Merge"])
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual({mr["iid"]: mr["state"] for mr in self.glab_mrs()}, {90: "opened", 91: "opened", 1: "merged"})

    # 5c. The launch plan would name another repository than the one the push goes to.
    def test_05c_push_url_of_another_project_stops_the_run_before_any_work(self):
        self._git(["config", "remote.origin.pushurl", "git@gitlab.example:other/shop.git"])
        result = self.run_crew(agents=[self._default_specify()], thread_answers=[self.q.answer("Reject")], pr_waits=[])
        self.assertNotEqual(result["outcome"], "completed", result)
        self.assertIn("other/shop", json.dumps(result))
        self.assertEqual(self.q.sent_cards(), [])

    # 6a. A failed job with allow_failure does not block, and the merge card names it.
    def test_06a_failed_job_with_allow_failure_does_not_block_and_is_named_on_merge_card(self):
        self._configure_glab(
            extra={
                "head_pipeline": self._pipeline(201, status="success"),
                "pipelines": {
                    "201": [
                        self._job(1, "unit", "success", allow_failure=False),
                        self._job(2, "flaky-lint", "failed", allow_failure=True),
                    ],
                },
            },
        )
        result = self._run_change(answers=["Merge"])
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(self.gh_calls(), [])
        merge_cards = self.q.merge_cards()
        self.assertEqual(len(merge_cards), 1, self.q.sent_cards())
        self.assertIn("flaky-lint", merge_cards[0]["message"])
        self.assertEqual(self.glab_mrs()[0]["state"], "merged")

    # 6b. A failed job without allow_failure leads to the checks question, names it, and does not merge.
    def test_06b_failed_job_without_allow_failure_asks_checks_question_and_does_not_merge(self):
        self._configure_glab(
            extra={
                "head_pipeline": self._pipeline(202, status="failed"),
                "pipelines": {
                    "202": [
                        self._job(1, "unit", "success", allow_failure=False),
                        self._job(2, "typecheck", "failed", allow_failure=False),
                    ],
                },
            },
        )
        result = self._run_change(answers=["Leave the MR open"])
        self.assertEqual(result["outcome"], "stopped", result)
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(self.q.merge_cards(), [])
        self.assertEqual(self._glab_merge_calls(), [])
        checks_card = self.q.sent_cards()[1]["message"]
        self.assertIn("typecheck", checks_card)
        self.assertIn("MR !1", checks_card)
        self.assertEqual(self.glab_mrs()[0]["state"], "opened")

    # 7a. An optional manual job does not block.
    def test_07a_optional_manual_job_does_not_block(self):
        self._configure_glab(
            extra={
                "head_pipeline": self._pipeline(203, status="success"),
                "pipelines": {
                    "203": [
                        self._job(1, "unit", "success", allow_failure=False),
                        self._job(2, "deploy-staging", "manual", allow_failure=True),
                    ],
                },
            },
        )
        result = self._run_change(answers=["Merge"])
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(self.glab_mrs()[0]["state"], "merged")

    # 7b. A blocking manual job (pipeline status manual, later jobs "created") leads to the checks question
    #     without 180 looks.
    def test_07b_blocking_manual_job_asks_checks_question_without_180_looks(self):
        self._configure_glab(
            extra={
                "head_pipeline": self._pipeline(204, status="manual"),
                "pipelines": {
                    "204": [
                        self._job(1, "unit", "success", allow_failure=False),
                        self._job(2, "approval-gate", "manual", allow_failure=False),
                        self._job(3, "deploy", "created", allow_failure=False),
                    ],
                },
            },
        )
        result = self._run_change(answers=["Leave the MR open"])
        self.assertEqual(result["outcome"], "stopped", result)
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(self.q.merge_cards(), [])
        self.assertEqual(self._glab_merge_calls(), [])
        checks_card = self.q.sent_cards()[1]["message"]
        self.assertIn("approval-gate", checks_card)
        mr_gets = [
            c for c in self.glab_calls()
            if c.get("method") == "GET" and re.search(r"/merge_requests/\d+$", c.get("endpoint", ""))
        ]
        self.assertLess(len(mr_gets), 10, f"Polled MR too many times ({len(mr_gets)}) on blocking manual job")

    # 8. Pipeline of an older commit with status success is not counted as passing:
    #    crew looks again until the pipeline of the head is there.
    def test_08_pipeline_of_older_commit_is_not_counted_as_passing(self):
        old_pipe = self._pipeline(301, sha=self.initial_base_sha, status="success")
        head_pipe = self._pipeline(302, sha="<HEAD>", status="success")
        self._configure_glab(
            extra={
                "pipeline_views": [old_pipe, old_pipe, head_pipe],
                "pipelines": {
                    "301": [self._job(1, "old-unit", "success")],
                    "302": [self._job(2, "head-unit", "success")],
                },
            },
        )
        result = self._run_change(answers=["Merge"])
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(self.gh_calls(), [])
        job_calls = [c["endpoint"] for c in self.glab_calls() if "/pipelines/" in c.get("endpoint", "")]
        self.assertTrue(any("/pipelines/302/jobs" in ep for ep in job_calls), job_calls)
        self.assertEqual(self.glab_mrs()[0]["state"], "merged")

    # 8b. GitLab creates the pipeline some seconds after the push: its absence at first is not "no checks".
    def test_08b_pipeline_that_appears_late_is_waited_for(self):
        self._configure_glab(
            extra={
                "pipeline_views": [None, None, None, self._pipeline(305, status="running"), self._pipeline(305)],
                "pipelines": {"305": [self._job(1, "unit", "success")]},
            },
        )
        result = self._run_change(answers=["Merge"])
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(self.glab_mrs()[0]["state"], "merged")

    # 8c. The head moves to B and back to A around the look at the merge itself: B's green pipeline is not A's.
    def test_08c_pipeline_of_another_commit_at_the_merge_does_not_count(self):
        swap = self._mutate_glab_state_cmd({"moved_view": {"sha": "b" * 40, "views": [2]}})
        result = self._run_change(answers=[
            self.q.answer("Merge", before_answer={"cmd": swap, "cwd": str(self.root)}),
            self.q.answer("Hold"),
        ])
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(self._glab_merge_calls(), [])
        self.assertEqual(len(self.q.merge_cards()), 2)

    # 9a. No pipeline: not merged, reason says that there are no checks.
    def test_09a_no_pipeline_is_not_merged_with_no_checks_reason(self):
        self._configure_glab(extra={"head_pipeline": None})
        result = self._run_change(answers=[])
        self.assertEqual(result["outcome"], "stopped", result)
        self.assertEqual(self.gh_calls(), [])
        self.assertIn("no checks", result["reason"].lower())
        self.assertEqual(self.q.merge_cards(), [])
        self.assertEqual(self._glab_merge_calls(), [])
        self.assertEqual(self.glab_mrs()[0]["state"], "opened")

    # 9b. Skipped pipeline: not merged, reason says that there are no checks.
    def test_09b_skipped_pipeline_is_not_merged_with_no_checks_reason(self):
        self._configure_glab(
            extra={
                "head_pipeline": self._pipeline(303, status="skipped"),
                "pipelines": {"303": []},
            },
        )
        result = self._run_change(answers=[])
        self.assertEqual(result["outcome"], "stopped", result)
        self.assertEqual(self.gh_calls(), [])
        self.assertIn("no checks", result["reason"].lower())
        self.assertEqual(self.q.merge_cards(), [])
        self.assertEqual(self._glab_merge_calls(), [])
        self.assertEqual(self.glab_mrs()[0]["state"], "opened")

    # 10. Pipeline status failed while all listed jobs pass (child pipeline): no merge question.
    def test_10_failed_pipeline_with_passing_jobs_does_not_ask_merge_question(self):
        self._configure_glab(
            extra={
                "head_pipeline": self._pipeline(304, status="failed"),
                "pipelines": {
                    "304": [self._job(1, "unit", "success", allow_failure=False)],
                },
            },
        )
        result = self._run_change(answers=["Leave the MR open"])
        self.assertEqual(result["outcome"], "stopped", result)
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(self.q.merge_cards(), [])
        self.assertEqual(self._glab_merge_calls(), [])
        self.assertEqual(self.glab_mrs()[0]["state"], "opened")

    # 11. detailed_merge_status not_approved: merge card says approval is missing,
    #     refused merge leaves MR open with that reason, and no approve call is ever made.
    def test_11_not_approved_merge_status_notes_missing_approval_leaves_mr_open_and_never_approves(self):
        self._configure_glab(
            detailed_merge_status="not_approved",
            extra={"merge_refuse_message": "Merge request is not approved"},
        )
        result = self._run_change(answers=["Merge"])
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(result["value"]["result"], "open")
        self.assertIn("approv", result["value"]["why"].lower())

        merge_cards = self.q.merge_cards()
        self.assertEqual(len(merge_cards), 1, self.q.sent_cards())
        self.assertIn("approv", merge_cards[0]["message"].lower())
        self.assertEqual(self.glab_mrs()[0]["state"], "opened")

        approve_calls = [c for c in self.glab_calls() if "approv" in c.get("endpoint", "").lower()]
        self.assertEqual(approve_calls, [], f"crew must never call approve: {approve_calls}")

    # 12. need_rebase after the answer Merge: crew brings the new default branch in,
    #     checks and reviews again, pushes without force, asks again with the new commit, and merges that one.
    def test_12_need_rebase_after_merge_brings_default_branch_in_rechecks_reviews_and_merges_without_force(self):
        self._configure_glab(extra={"auto_need_rebase": True})
        push_base = self._push_base_cmd("other.txt", "upstream change\n")

        result = self._run_change(
            self._default_review(),
            answers=[
                self.q.answer("Merge", before_answer={"cmd": push_base, "cwd": str(self.root)}),
                self.q.answer("Merge"),
            ],
        )
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(result["value"]["result"], "merged")

        merge_cards = self.q.merge_cards()
        self.assertEqual(len(merge_cards), 2, self.q.sent_cards())

        mr = self.glab_mrs()[0]
        self.assertEqual(mr["state"], "merged")
        merged_sha = mr["merged_sha"]
        self.assertNotIn(merged_sha[:7], merge_cards[0]["message"])
        self.assertIn(merged_sha[:7], merge_cards[1]["message"])

        base_tip = self.remote_branches()[self.default_branch]
        self.assertNotEqual(base_tip, self.initial_base_sha)
        # New default branch tip is merged in, and the first commit is still an ancestor (no force push).
        self._bare_git("merge-base", "--is-ancestor", base_tip, merged_sha)
        first_commit = mr["seen_shas"][0]
        self._bare_git("merge-base", "--is-ancestor", first_commit, merged_sha)
        self.assertGreaterEqual(self.check_run_count(), 3)
        self.assertEqual(len(self._review_bases()), 2)

    # 13. detailed_merge_status "checking" first and "mergeable" later: merge happens after the wait.
    def test_13_checking_merge_status_waits_until_mergeable_then_merges(self):
        set_checking = self._mutate_glab_state_cmd(
            {"detailed_merge_status_sequence": ["checking", "checking", "mergeable"]},
        )
        result = self._run_change(
            answers=[
                self.q.answer("Merge", before_answer={"cmd": set_checking, "cwd": str(self.root)}),
            ],
        )
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(result["value"]["result"], "merged")
        self.assertEqual(self.glab_mrs()[0]["state"], "merged")
        checking_views = [c for c in self.glab_calls() if c.get("returned_merge_status") == "checking"]
        self.assertGreaterEqual(len(checking_views), 2, self.glab_calls())

    # 14. The merge is already done when the step runs again after a cut-off: result merged, one merge call.
    def test_14_merge_already_done_after_cutoff_returns_merged_with_one_merge_call(self):
        cutoff_file = self.root / "merge_cutoff.marker"
        cutoff_once = self.root / "merge_cutoff.once"
        cutoff_env = {
            "GLAB_CUTOFF_FILE": str(cutoff_file),
            "GLAB_CUTOFF_ONCE": str(cutoff_once),
            "GLAB_CUTOFF_ON": "merge",
        }
        first = self._run_change(
            run_id="run-gl-merge-replay-1",
            answers=["Merge"],
            cutoff_file=cutoff_file,
            cutoff_once=cutoff_once,
            extra_env=cutoff_env,
        )
        self.assertEqual(first["outcome"], "cut_off", first)
        self.assertEqual(self.glab_mrs()[0]["state"], "merged")
        self.assertEqual(len(self._glab_merge_calls()), 1)

        second = self.run_crew(
            run_id="run-gl-merge-replay-1",
            journal=first["journal"],
            agents=[],
            pr_waits=[],
            preserve_t3_state=True,
        )
        self.assertEqual(second["outcome"], "completed", second)
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(second["value"]["result"], "merged")
        self.assertEqual(len(self._glab_merge_calls()), 1)

    # 15. The launch-plan card names the repo of the MR, and with "Reject" nothing is pushed and no MR is created.
    def test_15_launch_plan_names_mr_repo_and_reject_pushes_nothing_and_creates_no_mr(self):
        result = self.run_crew(
            agents=[self._default_specify()],
            thread_answers=[self.q.answer("Reject")],
            pr_waits=[],
        )
        self.assertEqual(result["outcome"], "stopped", result)
        self.assertEqual(self.gh_calls(), [])
        cards = self.q.sent_cards()
        self.assertEqual(len(cards), 1, cards)
        self.assertIn(f"{self.gitlab_host}/{self.gitlab_path}", cards[0]["message"])
        self.assertIn("MR", cards[0]["message"])
        self.assertEqual(list(self.remote_branches().keys()), [self.default_branch])
        self.assertEqual(self.glab_mrs(), [])

    # 16. The brief for the worker who fixes failing checks names glab with the right --hostname and project path, not gh.
    def test_16_fix_checks_brief_names_glab_with_host_and_project_not_gh(self):
        self._configure_glab(
            extra={
                "push_pipelines": [
                    self._pipeline(401, status="failed"),
                    self._pipeline(402, status="success"),
                ],
                "pipelines": {
                    "401": [
                        self._job(1, "unit", "success", allow_failure=False),
                        self._job(2, "lint", "failed", allow_failure=False),
                    ],
                    "402": [
                        self._job(3, "unit", "success", allow_failure=False),
                        self._job(4, "lint", "success", allow_failure=False),
                    ],
                },
            },
        )
        result = self._run_change(
            self._fix(edits={"feature.txt": "implemented, linted\n"}),
            self._default_review(),
            answers=["Fix the checks", "Merge"],
        )
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(self.gh_calls(), [])
        continued = [a for a in result["agents"] if a["continued"]]
        self.assertEqual(len(continued), 1, result["agents"])
        brief = continued[0]["brief"]
        self.assertIn("glab", brief)
        self.assertIn(f"--hostname {self.gitlab_host}", brief)
        self.assertTrue(
            self._encoded_project() in brief or self.gitlab_path in brief,
            f"Expected project path in brief: {brief}",
        )
        self.assertIsNone(re.search(r"\bgh\b", brief), f"Brief must not mention gh: {brief}")
        self.assertEqual(self.glab_mrs()[0]["state"], "merged")


if __name__ == "__main__":
    unittest.main()
