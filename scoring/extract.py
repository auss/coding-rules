#!/usr/bin/env python3
"""Extract worker results from T3's local database for judging.

For every agent-created child thread that received a delegated result in the
window, writes one item: worker model and effort, brief, final report, and the
orchestrator's reaction from the last parent delivery (with earlier deliveries
summarized when the child was delivered more than once).
Output: <out>/items.json and <out>/batch-<n>.json files for the judges.
"""
import argparse
import collections
import datetime
import json
import re
import sqlite3
from pathlib import Path

DB = Path.home() / ".t3/userdata/statev2.sqlite"


def model_name(selection, instance):
    model = selection.get("model") or "?"
    return f"default@{instance}" if model == "default" else re.sub(r"-(low|medium|high)$", "", model)


def effort_of(selection):
    opts = {o["id"]: o["value"] for o in selection.get("options", [])}
    for key in ("reasoningEffort", "effort", "thinking", "variant", "thinking_level", "reasoning_effort", "reasoning"):
        if key in opts:
            return opts[key]
    return None


def format_parent_reaction(reactions):
    if len(reactions) == 1:
        return reactions[0][:1800]
    earlier = reactions[:-1]
    last = reactions[-1]
    earlier_part = " | ".join(r[:300] for r in earlier[-3:])
    return f"Earlier: {earlier_part}\nFinal: {last[:1800]}"


def extract(db, since):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    agent_threads = {tid for tid, pj in c.execute(
        "select thread_id, payload_json from orchestration_v2_projection_threads where deleted_at is null")
        if json.loads(pj).get("createdBy") == "agent"}
    msgs = collections.defaultdict(list)
    for rid, role, pj in c.execute(
            "select run_id, role, payload_json from orchestration_v2_projection_messages where streaming = 0 order by created_at"):
        msgs[rid].append((role, json.loads(pj).get("text") or ""))
    runs = collections.defaultdict(list)
    for rid, tid, ordinal, inst, req, pj in c.execute(
            "select run_id, thread_id, ordinal, provider, requested_at, payload_json from orchestration_v2_projection_runs"):
        sel = json.loads(pj).get("modelSelection") or {}
        m = msgs.get(rid, [])
        runs[tid].append({"ord": ordinal, "req": req, "model": model_name(sel, inst), "effort": effort_of(sel),
                          "user": [t for r, t in m if r == "user"], "asst": [t for r, t in m if r == "assistant"]})
    node_to_child = dict(c.execute("select subagent_id, child_thread_id from orchestration_v2_projection_subagents"))

    deliveries = collections.defaultdict(list)
    for tid, thread_runs in runs.items():
        for run in thread_runs:
            if run["req"] < since:
                continue
            for text in run["user"]:
                if not text.startswith("Delegated task node:"):
                    continue
                child = node_to_child.get(text.split()[2].rstrip(".:,"))
                if child not in agent_threads or child not in runs:
                    continue
                reaction = " ".join(run["asst"])
                deliveries[child].append({"req": run["req"], "model": run["model"], "reaction": reaction})

    keyed = []
    for child, dels in deliveries.items():
        dels.sort(key=lambda d: d["req"])
        child_runs = sorted(runs[child], key=lambda r: r["ord"])
        last_req = dels[-1]["req"]
        keyed.append((last_req, child, dels, child_runs))

    keyed.sort(key=lambda x: x[0])
    items = []
    for _last_req, child, dels, child_runs in keyed:
        reactions = [d["reaction"] for d in dels]
        items.append({
            "id": len(items),
            "childThreadId": child,
            "childModel": child_runs[0]["model"],
            "effort": child_runs[0]["effort"],
            "parentModel": dels[-1]["model"],
            "brief": (child_runs[0]["user"] or [""])[0][:900],
            "childFinal": " ".join(child_runs[-1]["asst"])[-1500:],
            "parentReaction": format_parent_reaction(reactions),
        })
    return items


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True)
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--batch-size", type=int, default=120)
    ap.add_argument("--db", default=str(DB))
    args = ap.parse_args()
    since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=args.days)).strftime("%Y-%m-%dT%H:%M:%S")
    items = extract(args.db, since)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "items.json").write_text(json.dumps(items, ensure_ascii=False))
    batches = [items[i:i + args.batch_size] for i in range(0, len(items), args.batch_size)]
    for n, batch in enumerate(batches):
        (out / f"batch-{n}.json").write_text(json.dumps(batch, ensure_ascii=False, indent=0))
    print(f"{len(items)} worker results since {since}Z in {len(batches)} batches under {out}")


if __name__ == "__main__":
    main()
