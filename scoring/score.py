#!/usr/bin/env python3
"""Turn judged worker results into a per-model, per-role scorecard.

Infrastructure failures (quota, rate limits, provider errors) are counted
separately and excluded from quality numbers.
"""
import argparse
import collections
import json
import re
from pathlib import Path

INFRA = re.compile(
    r"usage limit|quota|rate.?limit|limit reached|balance exhausted|\b402\b|\b429\b|out of credits|"
    r"provider (failure|error)|interrupted|crash|stalled|did not run|never ran|no work (done|produced)|before doing any work",
    re.I)


def is_infrastructure_failure(item, verdict):
    if verdict["outcome"] == "accepted":
        return False
    if isinstance(verdict.get("infra_failure"), bool):
        return verdict["infra_failure"]
    text = " ".join([verdict.get("note", ""), verdict.get("evidence", ""), item.get("childFinal", "")[-300:]])
    return bool(INFRA.search(text))


def pct(part, whole):
    return round(100 * part / whole) if whole else None


TEMPLATE = re.compile(r"Brief template: (v\d+)")
# T3 puts this line and a blank one above every brief it delegates.
T3_OPENING = re.compile(r"\AAct as the [\w-]+ sub-agent for this task\.\n\n")


def written_brief(item):
    """The brief as the orchestrator wrote it, without T3's opening line."""
    return T3_OPENING.sub("", item.get("brief", ""))


def brief_template(item):
    first_line = written_brief(item).split("\n", 1)[0].strip()
    m = TEMPLATE.fullmatch(first_line)
    return m.group(1) if m else "none"


def tally(c, item, verdict):
    c["results"] += 1
    if is_infrastructure_failure(item, verdict):
        c["infra"] += 1
        return
    if verdict["outcome"] == "unclear":
        return
    c["judged"] += 1
    c[verdict["outcome"]] += 1
    c["brief_broken"] += verdict["brief_following"] in ("partial", "skipped")
    c["overclaims"] += bool(verdict.get("overclaim"))


def card(c):
    return {
        "results": c["results"],
        "infrastructureFailures": c["infra"],
        "judged": c["judged"],
        "acceptedPct": pct(c["accepted"], c["judged"]),
        "fixedPct": pct(c["accepted_with_fixes"], c["judged"]),
        "redonePct": pct(c["redone_or_rejected"], c["judged"]),
        "briefBrokenPct": pct(c["brief_broken"], c["judged"]),
        "overclaims": c["overclaims"],
    }


def scorecard(items, verdicts):
    counts = collections.defaultdict(collections.Counter)
    by_template = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
    for v in verdicts:
        it = items.get(v["id"])
        if it is None:
            continue
        key = (normalized_model(it["childModel"]), v["role"])
        tally(counts[key], it, v)
        tally(by_template[key][brief_template(it)], it, v)
    scores = collections.defaultdict(dict)
    for (model, role), c in counts.items():
        scores[model][role] = {**card(c), "byBriefTemplate": {t: card(tc) for t, tc in by_template[(model, role)].items()}}
    return scores


# judge role -> role table keys
TABLE_ROLES = {"implementer": ["implementer-hard", "implementer-routine"], "test_writer": ["test-writer"],
               "reviewer": ["reviewer"], "scout": ["scout"]}
MIN_JUDGED_ADD = 15
MIN_JUDGED_REMOVE = 10


def normalized_model(model):
    return re.sub(r"-(low|medium|high)$", "", model.split("/")[-1])


def excluded_family(model, table):
    norm = normalized_model(model)
    for family in table.get("limits", {}).get("excludeFamilies", []):
        if norm == family or norm.startswith(family + "-"):
            return True
    return False


def suggest(scores, table):
    out = []
    for model, by_role in sorted(scores.items()):
        for role, c in sorted(by_role.items()):
            if c["judged"] < min(MIN_JUDGED_ADD, MIN_JUDGED_REMOVE):
                continue
            for key in TABLE_ROLES.get(role, []):
                listed = any(normalized_model(x["model"]) == normalized_model(model) for x in table["roles"].get(key, []))
                # Work used after fixes is not a failure, so "weak" ignores accepted%.
                weak = c["redonePct"] >= 25 or c["briefBrokenPct"] > 40
                strong = c["acceptedPct"] >= 80 and c["briefBrokenPct"] <= 15
                brief_and_n = f"{c['briefBrokenPct']}% brief broken, n={c['judged']}"
                if listed and weak and c["judged"] >= MIN_JUDGED_REMOVE:
                    out.append(f"{key}: consider removing {model} ({c['redonePct']}% redone, {brief_and_n})")
                elif not listed and strong and key in table["roles"] and c["judged"] >= MIN_JUDGED_ADD:
                    if not excluded_family(model, table):
                        out.append(f"{key}: consider adding {model} ({c['acceptedPct']}% accepted, {brief_and_n})")
    return out


def render(result):
    lines = ["| Model | Role | Judged | Accepted | Fixed | Redone | Brief broken | Overclaims | Infra failures |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    rows = [(role, model, c) for model, by_role in result["scores"].items() for role, c in by_role.items() if c["judged"]]
    for role, model, c in sorted(rows, key=lambda r: (r[0], -r[2]["judged"])):
        lines.append(f"| {model} | {role} | {c['judged']} | {c['acceptedPct']}% | {c['fixedPct']}% | {c['redonePct']}% | "
                     f"{c['briefBrokenPct']}% | {c['overclaims']} | {c['infrastructureFailures']} |")
    compare = [(model, role, t, tc) for model, by_role in result["scores"].items() for role, c in by_role.items()
               if len(c["byBriefTemplate"]) > 1 for t, tc in sorted(c["byBriefTemplate"].items()) if tc["judged"]]
    if compare:
        lines += ["", "## By brief template", "", "| Model | Role | Template | Judged | Accepted | Brief broken | Overclaims |",
                  "| --- | --- | --- | --- | --- | --- | --- |"]
        lines += [f"| {m} | {r} | {t} | {c['judged']} | {c['acceptedPct']}% | {c['briefBrokenPct']}% | {c['overclaims']} |"
                  for m, r, t, c in compare]
    if "suggestions" in result:
        lines += ["", "## Suggested role table changes", ""]
        lines += [f"- {s}" for s in result["suggestions"]] or ["- none"]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--items", required=True, help="JSON list written by extract.py")
    ap.add_argument("--judged", required=True, nargs="+", help="JSONL verdict files written by the judges")
    ap.add_argument("--roles", help="role table, to flag weak candidates")
    ap.add_argument("--format", choices=["text", "json"], default="text")
    args = ap.parse_args()
    items = {i["id"]: i for i in json.loads(Path(args.items).read_text())}
    verdicts = [json.loads(line) for f in args.judged for line in Path(f).read_text().splitlines() if line.strip()]
    result = {"scores": scorecard(items, verdicts)}
    if args.roles:
        result["suggestions"] = suggest(result["scores"], json.loads(Path(args.roles).read_text()))
    print(json.dumps(result, indent=2) if args.format == "json" else render(result))


if __name__ == "__main__":
    main()
