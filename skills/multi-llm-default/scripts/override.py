"""A project's .agents/roles.json and a machine's ~/.config/coding-rules/machine.json: checked against the global
role table, then applied to it.

plan-workers reads the machine's file first and the project's next, before it plans anything or asks Jev. The
machine's file may only restrict the allowed families. The project's may replace roles with models the global
table lists, restrict the allowed families and tighten the limits, and nothing else: the table decides which
vendor may see a project's code and how much it may work. Anything else raises ValueError naming the offending
key, model, family or value.
"""
import json
import os
from pathlib import Path

EFFORTS = ["none", "minimal", "low", "medium", "high", "xhigh", "max"]
KEYS = ("families", "limits", "roles")
RULE_KEYS = ("tierRules", "reviewRules", "testRules")
LIMIT_KEYS = ("maxWorkers", "quotaFloor", "excludeFamilies", "effortCaps")
ENTRY_KEYS = ("model", "effort")
# A role entry takes these from the global table's entries for its model, so it cannot give them.
FROM_TABLE = ("family", "quota", "testsFirst")
DEFAULT_LIMITS = {"maxWorkers": 4, "quotaFloor": 0}
KINDS = ((bool, "a boolean"), (int, "a number"), (float, "a number"), (str, "a string"), (list, "an array"),
         (dict, "an object"))
MACHINE_FILE = Path.home() / ".config" / "coding-rules" / "machine.json"


def apply(doc, table):
    """The global role table with a project's override `doc` applied to it, or ValueError.

    A role of the override replaces the global one: each entry names a model of the global table, with an effort
    no higher than the cap that applies to it, and takes the model's family, quota and testsFirst from the
    table. `families` restricts the families allowed, and `limits` may only tighten the global ones.
    """
    for key in RULE_KEYS:
        if key in doc:
            raise ValueError(f"project overrides cannot change {key}")
    unknown = sorted(set(doc) - set(KEYS))
    if unknown:
        raise ValueError(f"unknown key {unknown[0]}: a project override has only {', '.join(KEYS)}")
    if "families" in doc:
        check_families(doc["families"], table)
    limits = check_limits(doc.get("limits", {}), table)
    roles = check_roles(doc.get("roles", {}), table, limits["effortCaps"])
    merged = {**table, "limits": limits, "roles": {**table["roles"], **roles}}
    return restrict(merged, doc["families"]) if "families" in doc else merged


def machine_families(path, table):
    """The families the machine's file at `path` allows, None without a file, or ValueError for a wrong one.

    The file holds only {"families": [...]}, which means what `families` of a project override means.
    """
    if not present(path):
        return None
    doc = read(path)
    unknown = sorted(set(doc) - {"families"})
    if unknown:
        raise ValueError(f"unknown key {unknown[0]}: the machine's file has only families")
    if "families" not in doc:
        raise ValueError("the machine's file needs families, the model families allowed on this machine")
    check_families(doc["families"], table)
    return doc["families"]


def present(path):
    """False only when nothing is at `path`. A file that cannot be reached counts as present, so that read() stops on
    it instead of a restriction being skipped."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        pass
    return True


def restrict(table, families):
    """The table with `families` the only allowed ones, cut to the ones the table allows already, so that a
    later restriction can only narrow the list."""
    allowed = set(families)
    return {**table, "families": sorted(allowed & set(table["families"])) if "families" in table else sorted(allowed)}


def read(path):
    """A project's override or the machine's file as a JSON object, or ValueError when it cannot be read, is not
    JSON, repeats a key at any level, or is not an object."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    except OSError as exc:
        raise ValueError(f"cannot be read ({exc.strerror or exc})") from None
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"not valid JSON ({exc})") from None
    if not isinstance(doc, dict):
        raise ValueError(f"the file must hold a JSON object, not {kind(doc)}")
    return doc


def unique_keys(pairs):
    """json.loads' object_pairs_hook: the object, or ValueError when one of its keys repeats."""
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f'duplicate key "{key}"')
        out[key] = value
    return out


def check_families(families, table, key="families", allow_empty=False):
    """Raise ValueError naming the problem unless `families` is a list of the global table's known family names,
    and not empty unless `allow_empty`. `key` is the name the file gives the list."""
    if not isinstance(families, list):
        raise ValueError(f"{key} must be a list of family names, not {kind(families)}")
    if not families and not allow_empty:
        raise ValueError(f"{key} must name at least one family")
    known = known_families(table)
    for family in families:
        if not isinstance(family, str):
            raise ValueError(f"{key} must list family names: {show(family)} is not a string")
        if family not in known:
            raise ValueError(f"{key} names unknown family {family}: known families are {', '.join(sorted(known))}")


def known_families(table):
    """Every family the global table names: of a candidate, of a route, or in limits.excludeFamilies."""
    limits = table.get("limits", {})
    return ({c["family"] for candidates in table["roles"].values() for c in candidates}
            | set(table.get("routes", {})) | set(limits.get("excludeFamilies", [])))


def check_limits(limits, table):
    """The global limits with the project's applied to them, or ValueError: a project may set only the four
    limits, each in range and never looser than the global one."""
    if not isinstance(limits, dict):
        raise ValueError(f"limits must be an object, not {kind(limits)}")
    unknown = sorted(set(limits) - set(LIMIT_KEYS))
    if unknown:
        raise ValueError(f"unknown key {unknown[0]} in limits: a project may set only {', '.join(LIMIT_KEYS)}")
    global_limits = table.get("limits", {})
    if "maxWorkers" in limits:
        workers, top = limits["maxWorkers"], global_limits.get("maxWorkers", DEFAULT_LIMITS["maxWorkers"])
        if type(workers) is not int or workers < 1:
            raise ValueError(f"limits.maxWorkers must be a whole number from 1 up, not {show(workers)}")
        if workers > top:
            raise ValueError(f"cannot relax maxWorkers: {workers} is above the global {top}")
    if "quotaFloor" in limits:
        floor, lowest = limits["quotaFloor"], global_limits.get("quotaFloor", DEFAULT_LIMITS["quotaFloor"])
        if type(floor) not in (int, float) or not 0 <= floor <= 100:
            raise ValueError(f"limits.quotaFloor must be a number from 0 through 100, not {show(floor)}")
        if floor < lowest:
            raise ValueError(f"cannot relax quotaFloor: {floor} is below the global {lowest}")
    if "excludeFamilies" in limits:
        check_families(limits["excludeFamilies"], table, "excludeFamilies", allow_empty=True)
    caps = check_caps(limits["effortCaps"], table) if "effortCaps" in limits else {}
    excluded = sorted(set(global_limits.get("excludeFamilies", [])) | set(limits.get("excludeFamilies", [])))
    return {**global_limits, **limits, "excludeFamilies": excluded,
            "effortCaps": {**global_limits.get("effortCaps", {}), **caps}}


def check_caps(caps, table):
    """The project's effort caps, or ValueError: each must be an effort, and no higher than the global cap that
    applies to any model its key matches."""
    if not isinstance(caps, dict):
        raise ValueError(f"limits.effortCaps must be an object, not {kind(caps)}")
    global_caps = table.get("limits", {}).get("effortCaps", {})
    models = list(dict.fromkeys(c["model"] for candidates in table["roles"].values() for c in candidates))
    for key, cap in caps.items():
        if not key.strip():  # "" is part of every model id, so it would cap them all
            raise ValueError("limits.effortCaps has an empty key: name the model it caps")
        matched = [model for model in models if key in model]
        if not matched:
            raise ValueError(f"limits.effortCaps key {key} matches no model of the global table")
        if cap not in EFFORTS:
            raise ValueError(f"limits.effortCaps: the cap {show(cap)} for {key} is not an effort, one of "
                             f"{', '.join(EFFORTS)}")
        for model in matched:
            current = cap_for(model, global_caps)
            if current and EFFORTS.index(cap) > EFFORTS.index(current):
                raise ValueError(f"cannot relax effortCaps: the {key} cap would let {model} run at {cap}, above "
                                 f"its {current} cap")
    return caps


def check_roles(roles, table, caps):
    """The project's roles as candidates of the global table, or ValueError. `caps` are the effort caps in force
    then, the global ones and the project's together."""
    if not isinstance(roles, dict):
        raise ValueError(f"roles must be an object, not {kind(roles)}")
    excluded = set(table.get("limits", {}).get("excludeFamilies", []))
    out = {}
    for role, entries in roles.items():
        if role not in table["roles"]:
            raise ValueError(f"roles names unknown role {role}: the global table has {', '.join(table['roles'])}")
        if not isinstance(entries, list):
            raise ValueError(f"roles.{role} must be a non-empty list of role entries, not {kind(entries)}")
        if not entries:
            raise ValueError(f"roles.{role} must list at least one role entry")
        out[role] = [candidate(role, entry, table, caps, excluded) for entry in entries]
    return out


def candidate(role, entry, table, caps, excluded):
    """One role entry as a candidate of the global table, or ValueError.

    The candidate is the model's global entry under the same role, or else its first entry under another role,
    with the effort of the role entry. Taken from other roles, it has testsFirst when any of them does.
    """
    if not isinstance(entry, dict):
        raise ValueError(f"each entry of roles.{role} must be an object, not {kind(entry)}")
    for key in entry:
        if key in FROM_TABLE:
            raise ValueError(f"roles.{role}: {key} comes from the global table, so a role entry cannot give it")
        if key not in ENTRY_KEYS:
            raise ValueError(f"unknown key {key} in a roles.{role} entry: a role entry has only "
                             f"{', '.join(ENTRY_KEYS)}")
    if "model" not in entry:
        raise ValueError(f"roles.{role}: a role entry needs a model")
    model, effort = entry["model"], entry.get("effort")
    if not (isinstance(model, str) and model.strip()):
        raise ValueError(f"roles.{role}: model must be a non-empty string, not {show(model)}")
    if "effort" in entry and effort not in EFFORTS:
        raise ValueError(f"roles.{role}: effort {show(effort)} is not an effort, one of {', '.join(EFFORTS)}")
    listed = [(r, c) for r, candidates in table["roles"].items() for c in candidates
              if c.get("model") == model]
    if not listed:
        raise ValueError(f"roles.{role}: {model} is in no role of the global table")
    listed = [c for r, c in listed if r == role] or [c for _, c in listed]
    source = listed[0]
    if source["family"] in excluded:
        raise ValueError(f"roles.{role}: cannot relax excludeFamilies: {model} belongs to the excluded family "
                         f"{source['family']}")
    cap = cap_for(model, caps)
    if cap and effort is not None and EFFORTS.index(effort) > EFFORTS.index(cap):
        raise ValueError(f"roles.{role}: cannot relax effortCaps: {model} at {effort} is above its {cap} cap")
    out = {k: v for k, v in source.items() if k not in ("effort", "testsFirst")}
    if effort is not None:
        out["effort"] = effort
    if any(c.get("testsFirst") for c in listed):
        out["testsFirst"] = True
    return out


def cap_for(model, caps):
    """The strictest cap whose key appears in the model id, or None when no cap does."""
    levels = [EFFORTS.index(cap) for key, cap in caps.items() if key in model]
    return EFFORTS[min(levels)] if levels else None


def kind(value):
    """The JSON type of a value, for a message: a boolean, a number, a string, an array, an object or null."""
    return next((name for types, name in KINDS if isinstance(value, types)), "null")


def show(value):
    """The value as JSON writes it, for a message."""
    return json.dumps(value)
