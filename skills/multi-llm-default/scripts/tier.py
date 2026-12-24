"""Jev (typesafe.ai) picks a task's tier and says whether the change needs a review and has behavior a test can
check, all from the task file; code picks the worker and its account (ADR 0009, ADR 0010).

The key is read from ~/.config/coding-rules/env (mode 600) and goes only into the request's Authorization header:
never on argv, into a child process's environment, or into any output.
"""
# Ported from Firstmate bin/fm-dispatch-resolve.sh (MIT, Kun Chen).
import http.client
import json
import os
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

MODEL = "jev-latest"
CONFIDENCE_FLOOR = 0.6
NONE_FLOOR = 0.9
TIMEOUT = 5
ENDPOINT = "https://api.typesafe.ai"
NONE_WHEN = "No listed rule applies to this task."
TIERS = ["tiny", "implementer-routine", "implementer-hard"]
DECISIONS = ["none", "required"]
INSTRUCTIONS = ("Which ONE tier rule best fits `task` (read `task.brief`)? Each option is the rule's own matching "
                "condition; pick `default` when no rule's condition is met, including when a rule's own exemption "
                "text excludes this task.")
REVIEW_INSTRUCTIONS = ("Which ONE review rule best fits `task` (read `task.brief`)? Each option is the rule's own "
                       "matching condition; pick `default` when no rule's condition is met.")
TESTS_INSTRUCTIONS = ("Which ONE tests rule best fits `task` (read `task.brief`)? Each option is the rule's own "
                      "matching condition; pick `default` when no rule's condition is met.")
# What Jev decides beside the tier: each question is named as the key its rules carry, and asked only when the
# role table has them.
SECTIONS = {
    "review": {
        "rules": "reviewRules",
        "instructions": REVIEW_INSTRUCTIONS,
        "about": "whether the change needs a review",
        "hint": "when in doubt, it does",
    },
    "tests": {
        "rules": "testRules",
        "instructions": TESTS_INSTRUCTIONS,
        "about": "whether the change has behavior a test can check",
        "hint": 'to plan no test writer, pass --no-tests "<why>"',
    },
}
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an error: following it would send the key to another URL."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def read_task(path):
    """The Request and Spec sections of a task file, the only text sent to Jev.

    The Request runs to the `## Spec` heading, so headings inside a pasted request stay in it.
    The Spec runs to the next `## ` heading outside a code fence; nothing after it is sent, even a second
    `## Request`. Raises ValueError when either section is missing or empty.
    """
    sections, current, fenced = {}, None, False
    for line in Path(path).read_text().splitlines():
        heading = not fenced and line.startswith("## ")
        if heading and line in ("## Request", "## Spec") and line[3:] not in sections and "Spec" not in sections:
            current = line[3:]
            sections[current] = []
        elif heading and current == "Spec":
            current = None
        elif current:
            sections[current].append(line)
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
    for name in ("Request", "Spec"):
        if not "\n".join(sections.get(name, [])).strip():
            raise ValueError(f"task file: missing or empty {name} section")
    return "\n\n".join(f"## {name}\n" + "\n".join(sections[name]).strip() for name in ("Request", "Spec")) + "\n"


def check_rules(rules, section="tierRules", key="tier", allowed=TIERS):
    """Raise ValueError naming the problem when a rule section of the role table is malformed.

    tierRules map each tier to its condition, reviewRules and testRules each a decision: a list where every rule
    names one of `allowed` under `key`, at most once, with a non-empty when and a min_confidence from 0 through 1.
    The table may raise the 0.9 floor of a `none` rule, never lower it (ADR 0010).
    """
    if not isinstance(rules, list):
        raise ValueError(f"{section} must be a list")
    seen = set()
    for rule in rules:
        if not isinstance(rule, dict) or rule.get(key) not in allowed:
            raise ValueError(f"each of {section} needs a {key}, one of {', '.join(allowed)}")
        if rule[key] in seen:
            raise ValueError(f"{section} lists {rule[key]} twice")
        seen.add(rule[key])
        if not (isinstance(rule.get("when"), str) and rule["when"].strip()):
            raise ValueError(f"{section}: {rule[key]} needs a non-empty when")
        lowest = NONE_FLOOR if rule[key] == "none" else 0
        floor = rule.get("min_confidence", lowest)
        if type(floor) not in (int, float) or not lowest <= floor <= 1:
            raise ValueError(f"{section}: {rule[key]} min_confidence must be a number from {lowest} through 1")


def choice_question(rules, instructions):
    """A rule section as Jev is asked it: a choice question whose every option is a rule's own condition, plus
    `default` for when none of them applies."""
    criteria = {f"rule_{i}": rule["when"] for i, rule in enumerate(rules, 1)}
    criteria["default"] = NONE_WHEN
    return {"type": "choice", "instructions": instructions, "criteria": criteria}


def choice_answer(answers, name, criteria):
    """Jev's valid Choice answer to the question `name`, else None: missing, or not a chosen option of `criteria`
    with a confidence and probabilities that are each 0 through 1, the probabilities covering exactly `criteria`
    and summing to about 1."""
    def unit(n):
        return type(n) in (int, float) and 0 <= n <= 1

    try:
        answer = answers[name]
        probs = answer["probabilities"]
        valid = (isinstance(answer["choice"], str) and answer["choice"] in criteria
                 and unit(answer["confidence"]) and isinstance(probs, dict)
                 and probs.keys() == criteria.keys() and all(unit(p) for p in probs.values())
                 and 0.99 <= sum(probs.values()) <= 1.01)
    except (KeyError, TypeError):
        return None
    return answer if valid else None


def read_key():
    """(key, None), or (None, reason) when the key file is missing, has no key, or is readable by others."""
    path = Path.home() / ".config/coding-rules/env"
    absent = "no TYPESAFE_API_KEY in ~/.config/coding-rules/env"
    try:
        if path.stat().st_mode & 0o077:
            return None, "~/.config/coding-rules/env is not mode 600"
        for line in path.read_text().splitlines():
            if line.startswith("TYPESAFE_API_KEY="):
                key = line.split("=", 1)[1].strip()
                if len(key) >= 2 and key[0] == key[-1] and key[0] in "\"'":
                    key = key[1:-1]
                return (key, None) if key else (None, absent)
    except (OSError, UnicodeError):
        pass
    return None, absent


def endpoint():
    """(url, None), or (None, reason). CODING_RULES_TYPESAFE_URL, a test seam, is honored only on loopback."""
    override = os.environ.get("CODING_RULES_TYPESAFE_URL")
    if not override:
        return ENDPOINT, None
    if urllib.parse.urlsplit(override).hostname in LOOPBACK:
        return override, None
    return None, "CODING_RULES_TYPESAFE_URL is not a loopback URL"


def decide(answer, rules):
    """Apply the confidence floors to Jev's answer, exactly as Firstmate does.

    Without a declared min_confidence on the pick, its confidence must reach 0.6. With one, the pick's probability
    must reach it, else the most probable other option that clears its own floor is taken; none, or a tie, is
    ambiguous. A clear `default` (no listed rule applies) is reported as no-rule.
    """
    options = {f"rule_{i}": rule for i, rule in enumerate(rules, 1)}
    pick, confidence, probs = answer["choice"], answer["confidence"], answer["probabilities"]
    result = dict(status="clear", tier=None, rule=pick, confidence=confidence,
                  probabilities=probs, fallback=None, reason=None)

    def floor_of(option):
        return options.get(option, {}).get("min_confidence", CONFIDENCE_FLOOR)

    floor = floor_of(pick)
    if "min_confidence" not in options.get(pick, {}):
        if confidence < floor:
            result.update(status="ambiguous", reason=f"confidence {confidence} below floor {floor}")
    elif probs[pick] < floor:
        others = sorted((p, name) for name, p in probs.items() if name != pick and p >= floor_of(name))
        prefix = f"{pick} probability {probs[pick]} below its floor {floor}; "
        if not others:
            result.update(status="ambiguous", reason=prefix + "no other option clears its own floor")
        elif len(others) > 1 and others[-1][0] == others[-2][0]:
            result.update(status="ambiguous", reason=prefix + "runner-up tie")
        else:
            p, final = others[-1]
            when = options.get(final, {}).get("when", NONE_WHEN)[:60]
            result["fallback"] = (f"{final} ({when}) probability {p} clears its floor {floor_of(final)}; "
                                  f"{pick} probability {probs[pick]} is below its floor {floor}")
            result["rule"] = final
    if result["status"] == "clear":
        if result["rule"] == "default":
            result.update(status="no-rule", reason="Jev found no listed tier")
        else:
            result["tier"] = options[result["rule"]]["tier"]
    return result


def decide_needed(answer, rules, name):
    """The plan's `review` or `tests` entry for Jev's valid answer to that question (ADR 0010); `name` is the key
    the rules carry.

    Only a `none` rule picked with a confidence at or above its min_confidence (0.9 unless declared) needs no
    review, or no tests. Any other pick, `default` included, requires them, and a `none` below its floor is
    ambiguous and requires them too. The floor is met by the answer's confidence, never by a probability.
    """
    options = {f"rule_{i}": rule for i, rule in enumerate(rules, 1)}
    confidence = answer["confidence"]
    picked = options.get(answer["choice"], {})
    if picked.get(name) == "none":
        floor = picked.get("min_confidence", NONE_FLOOR)
        if confidence >= floor:
            return {"decision": "none", "status": "clear", "confidence": confidence, "source": "jev", "reason": None}
        return {"decision": "required", "status": "ambiguous", "confidence": confidence, "source": "jev",
                "reason": f"Jev picked none with confidence {confidence}, below its floor {floor}"}
    return {"decision": "required", "status": "clear", "confidence": confidence, "source": "jev", "reason": None}


def _post(request, timeout, outcome):
    """Send the request; put the body, or an error reason, in outcome. Run in a thread so the timeout bounds the
    whole call (DNS, connect, every read), not each socket operation."""
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            outcome["body"] = response.read()
    except urllib.error.HTTPError as exc:
        exc.close()
        outcome["error"] = f"http {exc.code}"
    except (TimeoutError, socket.timeout):
        outcome["error"] = "timeout"
    except urllib.error.URLError as exc:
        outcome["error"] = "timeout" if isinstance(exc.reason, (TimeoutError, socket.timeout)) else "network error"
    except (OSError, ValueError, http.client.HTTPException):
        outcome["error"] = "network error"


def ask(task_text, rules, review_rules=(), timeout=TIMEOUT, tests_rules=()):
    """Ask Jev once, in one request, which rule of each section fits the task. Never raises for a missing key,
    network, or response problem.

    Returns {"rule": what resolve() returns, "review": the plan's review entry, "tests": its tests entry}. Each
    answer is checked on its own, so a malformed answer to one question leaves the others standing. Without a
    section's rules its question is not sent and a review, or tests, are required; when Jev is not asked or does
    not answer, the orchestrator decides.
    """
    given = {"review": review_rules, "tests": tests_rules}
    outcomes = {name: ({"decision": "orchestrator", "status": "off", "confidence": None, "source": "jev-skipped",
                        "reason": None} if given[name] else
                       {"decision": "required", "status": "off", "confidence": None, "source": "role-table",
                        "reason": f"no {section['rules']} in the role table"})
                for name, section in SECTIONS.items()}
    asked = [name for name in SECTIONS if given[name]]

    def skipped(status, reason):
        outcomes["rule"] = {"status": status, "reason": reason}
        for name in asked:
            outcomes[name].update(status=status, reason=reason)
        return outcomes

    if not rules:
        return skipped("off", "no tierRules in the role table")
    key, reason = read_key()
    if not key:
        return skipped("off", reason)
    url, reason = endpoint()
    if not url:
        return skipped("error", reason)
    questions = {"rule": choice_question(rules, INSTRUCTIONS)}
    for name in asked:
        questions[name] = choice_question(given[name], SECTIONS[name]["instructions"])
    body = {"model": MODEL, "state": {"task": {"brief": task_text}}, "questions": questions}
    request = urllib.request.Request(url.rstrip("/") + "/v1/systemone", json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    outcome = {}
    thread = threading.Thread(target=_post, args=(request, timeout, outcome), daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive() or outcome.get("error") == "timeout":
        return skipped("error", f"timeout after {timeout} s")
    if "error" in outcome:
        return skipped("error", outcome["error"])
    try:
        answers = json.loads(outcome["body"])["answers"]
    except (ValueError, KeyError, TypeError):
        answers = None
    answer = choice_answer(answers, "rule", questions["rule"]["criteria"])
    outcomes["rule"] = (decide(answer, rules) if answer is not None
                        else {"status": "error", "reason": "response is not a rule Choice answer"})
    for name in asked:
        answer = choice_answer(answers, name, questions[name]["criteria"])
        outcomes[name].update(decide_needed(answer, given[name], name) if answer is not None else
                              {"decision": "required", "status": "error", "source": "jev",
                               "reason": f"Jev's {name} answer is missing or malformed: "
                                         f"response is not a {name} Choice answer"})
    return outcomes


def resolve(task_text, rules, timeout=TIMEOUT):
    """Ask Jev once which rule fits the task: the tier part of ask(). Never raises for a missing key, network, or
    response problem.

    Returns decide()'s dict, or {"status": "off" | "error", "reason": ...}.
    """
    return ask(task_text, rules, timeout=timeout)["rule"]


def apply(decision, roles, raise_reason):
    """Bind Jev's tier to the requested roles: (roles, note, plan entry). Raises ValueError for a refused move.

    A clear tier binds; the orchestrator may move it up with a reason, never down. Otherwise the orchestrator's
    implementer role stands, and without one there is nothing to plan.
    """
    given = [r for r in roles if r in TIERS[1:]]
    mine = max(given, key=TIERS.index) if given else None
    reason = decision.get("reason")
    if decision["status"] != "clear":
        if mine is None:
            raise ValueError(f"Jev skipped ({reason}): pick the tier yourself and pass an implementer role "
                             "(work alone only on a tiny change; when in doubt, it is not tiny)")
        note = f"tier: Jev skipped ({reason}): the orchestrator's roles stand; when in doubt, not tiny"
        if raise_reason:
            note += f"; the orchestrator's reason: {raise_reason}"
        return roles, note, {"status": decision["status"], "jev": None, "chosen": None,
                             "confidence": decision.get("confidence"), "raisedFrom": None, "reason": reason}
    jev = decision["tier"]
    chosen = mine or jev
    if TIERS.index(chosen) < TIERS.index(jev):
        raise ValueError(f"Jev picked {jev}; the orchestrator may move a task up a tier, never down (got {chosen})")
    note = f"tier: {jev} (Jev, confidence {decision['confidence']})"
    raised = None
    if chosen != jev:
        if not raise_reason:
            raise ValueError(f"moving {jev} up to {chosen} needs --raise-reason")
        raised, reason = jev, raise_reason
        note += f", moved up to {chosen} by the orchestrator: {raise_reason}"
    elif raise_reason:
        raise ValueError(f"--raise-reason given, but {chosen} is already Jev's tier")
    elif jev == "tiny":
        note += ": the orchestrator works alone"
    if mine is None and jev != "tiny":
        roles = [jev, *roles]
    if decision.get("fallback"):
        note += f"; {decision['fallback']}"
    return roles, note, {"status": "clear", "jev": jev, "chosen": chosen, "confidence": decision["confidence"],
                         "raisedFrom": raised, "reason": reason}


def decision_note(entry, name):
    """The plan's `review:` or `tests:` note for an entry from ask(): the decision and, unless it is clear, why."""
    section = SECTIONS[name]
    if entry["source"] == "jev-skipped":
        return (f"{name}: Jev skipped ({entry['reason']}): the orchestrator decides {section['about']}; "
                f"{section['hint']}")
    if entry["status"] == "clear":
        return f"{name}: {entry['decision']} (Jev, confidence {entry['confidence']})"
    return f"{name}: {entry['decision']} ({entry['reason']})"


def none_by_orchestrator(entry, why):
    """(tests entry, tests note) for --no-tests WHY, which stands only on an entry where Jev is skipped: the
    orchestrator decides `none` in Jev's place, and the plan keeps why Jev was skipped (ADR 0010)."""
    note = f"tests: none (orchestrator: {why}; Jev skipped: {entry['reason']})"
    return {**entry, "decision": "none", "source": "orchestrator", "reason": why}, note
