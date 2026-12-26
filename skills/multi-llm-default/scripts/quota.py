"""Read each worker account's raw limits, rate a model on them, and explain unknown quota.

Used by plan-workers and review-change; it has no command.

A live reading (read_live) is T3's (`t3 usage limits`) when that is valid, else quota-axi's; the two are never mixed
within one account. T3's counts only when it is at most 30 minutes old, no limit that counts for a candidate has reset
since, and it belongs to the login the worker will use.

All logins of one provider are one account pool (pool_logins), with one reading that holds a reading of each login. A
login behind CLIProxyAPI (CPA), which accounts.cpa_endpoint finds, holds a reading of each account behind that CPA in
turn, as CPA picks the account for each request. Only T3 can read those, from the usage source with the CPA's address.
rate() combines the ratings of all accounts.

A Gemini account of T3 is read by quota-axi in a private home folder with a copy of its stored login (agy_home.py). The
terminal's agy login is read only when T3 has no account with a usable stored login, and never from T3.

A reading can also come from a file in this format (read_file):
  {"providers": [{"provider": "codex", "account": "codex", "main": true, "readAt": "2026-12-24T12:00:00Z",
                  "limits": [{"name": "weekly", "left": 81, "resetsAt": "2026-12-28T00:00:00.000Z",
                              "seconds": 604800}]}],
   "notes": []}
account, main, readAt, resetsAt, seconds and notes are optional, except that a row that is not its provider's main
login (by default the first row is) needs an account; empty limits means unknown quota. Rows of one provider are its
logins, so several of them are an account pool too.

Only raw values are taken from quota-axi: never its pace, scopes, selection or runway. No email, account id,
locator, attempt or key of a T3 usage source leaves this module, and nothing from T3's id, displayName or notices,
except an HTTP status in a notice. T3's output has no version, so whatever is not recognised counts as a failed source.
"""
import calendar
import json
import math
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Tuple

import accounts
import agy_home

DAY = 24 * 3600
# A limit passes the capacity check when what is left lasts this long, or until its reset.
LASTS = 30 * 60
T3_TIMEOUT = 30  # it takes 1.4 seconds on an idle machine, and took 17 on a CPU shared with 8 busy processes
T3_MAX_AGE = timedelta(minutes=30)
USAGE_PAGE = "Open T3's Usage page, then plan again."
SIGN_IN_T3 = "Sign in to that account again in T3, then plan again."
HTTP_STATUS = re.compile(r"\bHTTP ([1-5]\d\d)\b")
# T3 can show a proxy's Grok quota under the Cursor id. Only these limits are Cursor's own.
CURSOR_LIMITS = {"totalPercentUsed", "autoPercentUsed", "apiPercentUsed"}
REASON_TEXTS = {
    "no_source": "neither T3 nor quota-axi can read this {what}",
    "sign_in_required": "{source}: sign-in required",
    "source_failed": "{source}: failed ({detail})",
    "old_number": "{source}'s number is {detail}",
    "login_not_matched": "{source} shows no number for the login {detail}",
    "t3_not_running": "T3 is not running ({detail})",
    "cpa_not_a_source": "this CPA is not an enabled source in T3",
    "cpa_not_readable": "T3 cannot read this CPA ({detail})",
    "account_not_readable": "{detail} could not be read",
    "login_not_found": agy_home.LOGIN_NOT_FOUND,
}
STATUS_DETAILS = {
    "error": "reported an error",
    "rate_limited": "rate limited",
    "stale": "only an old number",
    "unavailable": "unavailable",
}
# Notes quote a limit's name, so that an unlisted one cannot be missed. Anything but a plain identifier could hold
# free text, such as an email.
LIMIT_NAME = re.compile(r"[A-Za-z0-9_.:/-]{1,80}")
TIME = re.compile(r"(\d{4}-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d)?)(?:\.(\d+))?(Z|[+-]\d\d:?\d\d)?")


@dataclass(frozen=True)
class Limit:
    name: str
    left: float
    resets_at: Optional[datetime] = None
    seconds: Optional[float] = None


@dataclass(frozen=True)
class Reason:
    source: Optional[str]
    code: str
    detail: Optional[str] = None
    action: Optional[str] = None  # wins over the action that explain_unknown derives from the code


NO_SOURCE = Reason(None, "no_source")
EMPTY_FILE = Reason("quota file", "source_failed", "no limits in the file")


@dataclass(frozen=True)
class Reading:
    """One login's limits at read_at; no limits means its quota is unknown.

    reasons has one entry per source that was tried and gave no valid number. `login` names a login that is no T3
    account. No worker can start on a login that is not `startable`.

    A login behind a CPA has the CPA's address in `cpa` and a reading of each account there in `accounts`; its own
    `limits` stay empty, and it has a reason when an account could not be read. A `shared` account is also another login
    of the provider, which counts instead of it in the pool.
    An account pool has its name in `pool` and its logins in `accounts`; only its provider is set besides.

    `identities` tell whether two readings are of the same login. They hold emails, so they stay in this module.
    """
    provider: Optional[str]
    account: Optional[str]
    main: bool
    read_at: Optional[datetime] = None
    limits: Tuple[Limit, ...] = ()
    source: Optional[str] = None
    reasons: Tuple[Reason, ...] = ()
    home: Optional[str] = None
    pool: Optional[str] = None
    accounts: Tuple["Reading", ...] = ()
    login: Optional[str] = None
    startable: bool = True
    cpa: Optional[Tuple[str, int]] = None
    shared: bool = False
    identities: Tuple[tuple, ...] = field(default=(), repr=False)

    @property
    def logins(self):
        """The logins a worker can be planned on: those of the pool, or this one."""
        return self.accounts if self.pool else (self,)

    @property
    def counted(self):
        """The accounts that the rating rests on, each one once. A CPA that shows none stands for itself."""
        if not self.pool:
            return self.accounts or (self,)
        return tuple(account for login in self.accounts for account in login.counted if not account.shared)


@dataclass(frozen=True)
class Usage:
    """What T3 printed, or in `failed` why there is nothing. `exited`: with an error, as when T3 does not run."""
    rows: Tuple[dict, ...] = ()
    notices: Tuple[str, ...] = ()
    failed: Optional[Reason] = None
    exited: bool = False


@dataclass(frozen=True)
class Failure:
    limit: str
    left: float
    reason: str  # below_quota_floor or runs_out


@dataclass(frozen=True)
class Rating:
    """A model on one account or account pool. left is None when the quota is unknown."""
    left: Optional[float] = None
    spend_priority: Optional[float] = None
    failed: Tuple[Failure, ...] = ()
    spent: Optional[str] = None  # a limit at 0%
    unrated: Optional[str] = None  # the limit that leaves the account without a spend priority


def parse_time(value):
    """An ISO 8601 time as an aware datetime (UTC without an offset), or None when it is not one."""
    match = TIME.fullmatch(value) if isinstance(value, str) else None
    if not match:
        return None
    base, fraction, zone = match.groups()
    # Python 3.9's fromisoformat takes neither "Z" nor a fraction of another length than 3 or 6.
    text = base + (f".{fraction[:6].ljust(6, '0')}" if fraction else "")
    text += "+00:00" if zone in (None, "Z") else zone if ":" in zone else f"{zone[:3]}:{zone[3:]}"
    try:
        return datetime.fromisoformat(text).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def is_number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def month_before(moment):
    """The same moment a calendar month earlier, its day cut to that month's length."""
    if moment.year == 1 and moment.month == 1:
        return None
    year, month = (moment.year, moment.month - 1) if moment.month > 1 else (moment.year - 1, 12)
    return moment.replace(year=year, month=month, day=min(moment.day, calendar.monthrange(year, month)[1]))


def limit_name(name):
    return name if isinstance(name, str) and LIMIT_NAME.fullmatch(name) else "unnamed"


def window_limit(window):
    """quota-axi's window as a Limit, or None when it has no percentage left."""
    if not isinstance(window, dict) or not is_number(window.get("percentRemaining")):
        return None
    resets_at, starts_at = parse_time(window.get("resetsAt")), parse_time(window.get("startsAt"))
    seconds = window.get("windowSeconds")
    if not (is_number(seconds) and seconds > 0):
        start = starts_at
        if not (resets_at and start) and resets_at and window.get("kind") == "monthly":
            start = month_before(resets_at)
        length = (resets_at - start) if resets_at and start else timedelta()
        seconds = length.total_seconds() if length > timedelta() else None
    return Limit(limit_name(window.get("id")), window["percentRemaining"], resets_at, seconds)


def t3_limit(window):
    """T3's window as a Limit, or None when any of its values is not what T3 is known to give."""
    if not isinstance(window, dict):
        return None
    left, minutes, resets_at = window.get("remainingPercent"), window.get("windowDurationMins"), window.get("resetsAt")
    if not (is_number(left) and 0 <= left <= 100):
        return None
    # No limit is longer than a year; a much larger number would make the spend priority infinite.
    if minutes is not None and not (is_number(minutes) and 0 < minutes <= 366 * 24 * 60):
        return None
    reset = parse_time(resets_at)
    if resets_at is not None and reset is None:
        return None
    seconds = minutes * 60 if minutes is not None else None
    if seconds is None and reset and window.get("kind") == "monthly" and month_before(reset):
        seconds = (reset - month_before(reset)).total_seconds()
    return Limit(limit_name(window.get("id")), left, reset, seconds)


def live_reading(provider, row, generated_at, account, main, problem=None, home=None):
    """Build a reading from the raw windows, or record what made them unusable."""
    state = row.get("state") if row else None
    state = state if isinstance(state, dict) else {}
    status = state.get("status")
    if state.get("stale") is True and status != "auth_required":
        status = "stale"
    if problem or row is None:
        reason = Reason("quota-axi", "source_failed", problem or "no row for this provider")
    elif status == "auth_required":
        reason = Reason("quota-axi", "sign_in_required")
    elif status != "fresh":
        detail = STATUS_DETAILS.get(status, "unexpected status") if isinstance(status, str) else "unexpected status"
        reason = Reason("quota-axi", "source_failed", detail)
    else:
        reason = None
    windows = row.get("windows") if row else None
    limits = tuple(filter(None, map(window_limit, windows))) if reason is None and isinstance(windows, list) else ()
    read_at = parse_time(state.get("refreshedAt")) or parse_time(generated_at)
    return Reading(provider, account, main, read_at, limits, "quota-axi", (reason,) if reason else (), home,
                   identities=identities(row) if reason is None else ())


def run(argv, timeout, env=None):
    """(exit code, stdout) of a command. On a timeout its children are stopped too, as one that still holds stdout
    would keep us waiting."""
    with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                          start_new_session=True) as process:
        try:
            stdout, _ = process.communicate(timeout=timeout)
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):  # macOS: PermissionError when it has just ended
                process.kill()
            raise
    return process.returncode, stdout


def run_on_login(login_folder, argv, timeout):
    """(exit code, stdout) of a command that runs on T3's stored login in this folder."""
    agy_home.remove_leftovers()
    with tempfile.TemporaryFile() as stdout:
        exit_code = agy_home.run(login_folder, argv, timeout, keep_files=False, stdout=stdout,
                                 stderr=subprocess.DEVNULL)
        stdout.seek(0)
        return exit_code, stdout.read()


def call(argv, rows_key, timeout=90, env=None, login_folder=None):
    """Return the document, which has a list at `rows_key`, and a fixed failure detail, with no text from the
    subprocess."""
    try:
        exit_code, stdout = run_on_login(login_folder, argv, timeout) if login_folder else run(argv, timeout, env)
    except agy_home.NoHome:
        return {}, "no private home folder for it"
    except FileNotFoundError:
        return {}, "not found on the PATH"
    except subprocess.TimeoutExpired:
        return {}, "timed out"
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}, "unexpected output"
    try:
        doc = json.loads(stdout)
        if isinstance(doc, dict) and isinstance(doc.get(rows_key), list):
            # quota-axi also exits 1 when every provider asked for failed; the rows then say why.
            return doc, None
    except (ValueError, RecursionError):
        pass
    return {}, f"exit code {exit_code}" if exit_code else "unexpected output"


def rows_of(doc, providers):
    return (row for row in doc.get("providers", []) if isinstance(row, dict)
            and isinstance(row.get("provider"), str) and row["provider"] in providers)


def identities(row):
    """((provider, accountId or email),) from a --full row, or () when it has neither."""
    who = row.get("account")
    if isinstance(who, dict):
        for key in ("accountId", "email"):
            ident = who.get(key)
            if isinstance(ident, str) and ident:
                return ((row["provider"], ident),)
    return ()


def has_source(provider, table):
    """Whether quota-axi can read this provider, according to the role table."""
    sources = table.get("quotaSources")
    return (provider is not None and not table.get("providers", {}).get(provider, {}).get("noSource")
            and (sources is None or provider in sources["quota-axi"]))


def t3_driver(provider, table):
    """T3's name for this provider, or None when T3 cannot give its number."""
    entry = table.get("providers", {}).get(provider, {})
    if provider is None or entry.get("noSource"):
        return None
    driver, sources = entry.get("t3", provider), table.get("quotaSources")
    return driver if sources is None or driver in sources.get("t3", []) else None


def read_t3():
    """The Usage, or None on a machine without T3."""
    if shutil.which("t3") is None:
        return None
    doc, problem = call(["t3", "usage", "limits"], "accounts", timeout=T3_TIMEOUT)
    accounts_given, notices = doc.get("accounts", []), doc.get("notices")
    rows = tuple(row for row in accounts_given if isinstance(row, dict)
                 and isinstance(row.get("id"), str) and isinstance(row.get("driver"), str))
    if accounts_given and not rows:
        problem = "unexpected output"
    if problem:
        return Usage(failed=Reason("T3", "source_failed", problem), exited=problem.startswith("exit code"))
    return Usage(rows, tuple(n for n in notices if isinstance(n, str)) if isinstance(notices, list) else ())


def age(delta):
    minutes = math.ceil(delta.total_seconds() / 60)
    count, unit = ((minutes, "minute") if minutes < 120 else (minutes // 60, "hour") if minutes < 48 * 60
                   else (minutes // (24 * 60), "day"))
    return f"{count} {unit}{'' if count == 1 else 's'} old"


def t3_windows(row):
    limits = row.get("limits")
    windows = limits.get("windows") if isinstance(limits, dict) else None
    return windows if isinstance(windows, list) else None


def belongs(row, name, provider):
    """Whether T3's row describes the login the worker will use: that of the T3 instance `name`."""
    if provider == "cursor":
        # Nothing shows which login it is, which is accepted for Cursor, but it must be Cursor's quota.
        return any(isinstance(window, dict) and isinstance(window.get("id"), str) and window["id"] in CURSOR_LIMITS
                   for window in t3_windows(row) or [])
    return row.get("sourceLabel") is None and name is not None and row["id"].split(":")[1:2] == [name]


def row_reading(row, empty, entry, models, now):
    """`empty` filled from T3's row: with limits when they are valid for these candidate models, else with a reason."""
    windows = t3_windows(row)
    read_at = parse_time(row["limits"].get("checkedAt")) if windows is not None else None
    limits = tuple(map(t3_limit, windows or []))
    if read_at is None or read_at > now or None in limits:
        return replace(empty, reasons=(Reason("T3", "source_failed", "unexpected row"),))
    counting = [limit for model in models for limit in applying(limits, entry, model)]
    reset = next((limit.name for limit in counting if limit.resets_at and limit.resets_at <= now), None)
    old = now - read_at > T3_MAX_AGE
    if old or reset:
        detail = age(now - read_at) + ("" if old else f", and {reset} has reset since")
        return replace(empty, read_at=read_at, reasons=(Reason("T3", "old_number", detail, USAGE_PAGE),))
    if not counting:
        return replace(empty, reasons=(Reason("T3", "source_failed"),))
    # One email can have several workspaces, so the plan has to be the same too.
    who = (empty.provider, row.get("email"), row.get("plan"))
    return replace(empty, read_at=read_at, limits=limits,
                   identities=(who,) if all(isinstance(part, str) and part for part in who) else ())


def t3_reading(usage, provider, name, main, table, models, now):
    """The login's reading from T3's usage, with limits only when it is valid for these candidate models."""
    empty = Reading(provider, name, main, source="T3")
    if usage.failed:
        hint = ", is T3 running?" if usage.exited else ""
        return replace(empty, reasons=(replace(usage.failed, detail=usage.failed.detail + hint),))
    login = name or provider
    check = f"Check the account {login} in T3, then plan again."
    driver, entry = t3_driver(provider, table), table.get("providers", {}).get(provider, {})
    reasons = []
    for row in usage.rows:
        if row["driver"] != driver or not belongs(row, name, provider):
            continue
        reading = row_reading(row, empty, entry, models, now)
        if reading.limits:
            return reading
        reasons += [replace(reason, action=reason.action or check) for reason in reading.reasons]
    if not reasons:
        # For Cursor no login is matched, and checking the account in T3 would not bring back its own limits.
        reasons = [Reason("T3", "source_failed", "no limits of Cursor's own") if provider == "cursor"
                   else Reason("T3", "login_not_matched", login, check)]
    return replace(empty, reasons=tuple(reasons[:1]))


def cpa_accounts(usage, driver, cpa, sources, empty, entry, models, now):
    """T3's reading of each account of this driver behind the CPA."""
    found = {}
    for row in usage.rows:
        rest = row["id"].partition(":")[2]  # without the environment
        # A key can start with another key and a colon, so the longest one is the row's source.
        key = max((key for key in sources if rest.startswith(f"{key}:")), key=len, default=None)
        if row["driver"] != driver or key is None or sources[key] != cpa:
            continue
        account = rest[len(key) + 1:]  # the same in two sources with this address
        if account not in found or not found[account].limits:
            found[account] = row_reading(row, empty, entry, models, now)
    return tuple(found.values())


def cpa_reading(usage, empty, sources, table, models, now):
    """`empty`, the reading of a login behind a CPA, filled with the accounts there."""
    def unknown(code, detail=None, action=None):
        return replace(empty, reasons=(Reason("T3", code, detail, action),))

    provider, cpa = empty.provider, empty.cpa
    driver, entry = t3_driver(provider, table), table.get("providers", {}).get(provider, {})
    if usage is None or driver is None:
        return replace(empty, reasons=(NO_SOURCE,))
    if usage.exited:
        return unknown("t3_not_running", usage.failed.detail, "Start T3, then plan again.")
    if usage.failed:
        return replace(empty, reasons=(usage.failed,))
    if cpa not in sources.values():
        return unknown("cpa_not_a_source", action="Add it as a source in T3, then plan again.")
    found = cpa_accounts(usage, driver, cpa, sources, Reading(provider, None, False, source="T3"), entry, models, now)
    if not found:
        # T3 names no source in a stable way, so every status in its notices is quoted.
        statuses = sorted({f"HTTP {status}" for notice in usage.notices for status in HTTP_STATUS.findall(notice)})
        action = ("Check the CPA source in T3, and whether CPA was updated to a release without `v0`. Then plan again."
                  if "HTTP 404" in statuses else "Check the CPA source in T3, then plan again.")
        return unknown("cpa_not_readable", ", ".join(statuses) or f"no {provider} account from it", action)
    login = replace(empty, accounts=found)
    unread = [account for account in found if not account.limits]
    if not unread:
        return login
    if len(unread) == len(found) and all(account.read_at for account in unread):
        return replace(login, reasons=max(unread, key=lambda account: account.read_at).reasons)
    # An account that answered minutes ago only had a reset since: its sign-in works.
    recent = all(account.read_at and now - account.read_at <= T3_MAX_AGE for account in unread)
    action = (USAGE_PAGE if recent else "Check that account's sign-in in CPA." if len(unread) == 1
              else "Check those accounts' sign-ins in CPA.")
    detail = f"{len(unread)} of {len(found)} account{'' if len(found) == 1 else 's'}"
    return replace(login, reasons=(Reason("T3", "account_not_readable", detail, action),))


def main_name(provider):
    """What --exclude-account calls the provider's main login, which can be without a T3 instance."""
    return f"{provider}-main"


def pool_logins(readings, excluded=()):
    """{provider: its one candidate}, from the readings of all logins: the account pool `<provider>-pool`, or the
    reading of the only login when that is a direct one. Logins in `excluded` are left out, and so is a provider that
    has its pool's name there or no login left."""
    providers = {}
    for reading in sorted(readings, key=lambda reading: not reading.main):
        provider = reading.provider
        names = {f"{provider}-pool", reading.account, *([main_name(provider)] if reading.main else [])}
        logins = providers.setdefault(provider, [])
        # Two logins behind one CPA use the same accounts, so the first one stands for both.
        if names.isdisjoint(excluded) and not (reading.cpa and any(login.cpa == reading.cpa for login in logins)):
            logins.append(reading)
    return {provider: logins[0] if len(logins) == 1 and not logins[0].cpa else
            Reading(provider, None, False, pool=f"{provider}-pool", accounts=mark_shared(logins))
            for provider, logins in providers.items() if logins}


def mark_shared(logins):
    """The logins, with each account behind a CPA marked that is also a direct login or behind an earlier CPA."""
    seen = {who for login in logins for who in login.identities}
    marked = []
    for login in logins:
        marked.append(replace(login, accounts=tuple(replace(account, shared=not seen.isdisjoint(account.identities))
                                                    for account in login.accounts)))
        seen.update(who for account in login.accounts for who in account.identities)
    return tuple(marked)


def fall_back(first, second):
    """The reading that counts, T3's or else quota-axi's (each None when that source was not tried), with the reasons
    of every source that gave none. Both sources' identities count when both numbers are valid."""
    if first is None or second is None:
        return first or second
    if first.limits:
        return replace(first, identities=first.identities + second.identities)
    return replace(second, reasons=(*first.reasons, *(second.reasons or [Reason(second.source, "source_failed")])))


def read_live(settings_path, models, table):
    """(readings, notes) for the providers in `models`, which maps each to its candidate models: one reading for the
    main login if it has one, also when it is unreadable, and one for each extra T3 instance with another login."""
    found, notes = accounts.load_accounts(settings_path)
    found = found or []
    mains = {provider: accounts.main_login(provider, found) for provider in sorted(models)}
    mains = {provider: login for provider, login in mains.items() if login}
    logins = [*mains.values(), *(login for login in found if not login.main and login.provider in models)]
    # T3 does not show the terminal's agy login.
    in_t3 = {provider for provider in models if t3_driver(provider, table)
             and not (provider == "agy" and "agy" in mains)}
    cpas = {(login.provider, login.name): accounts.cpa_endpoint(login) for login in logins}
    sources = accounts.load_sources(settings_path) if any(cpas.values()) else {}
    # Nothing but T3 can read a login behind a CPA.
    asked = [provider for provider, login in mains.items() if has_source(provider, table)
             and not cpas[provider, login.name]]
    with ThreadPoolExecutor(max_workers=1) as pool:
        t3 = pool.submit(read_t3) if in_t3 else None
        # --full carries the limits' lengths and the reading times.
        doc, problem = (call(["quota-axi", "--provider", ",".join(asked), "--full", "--json"], "providers") if asked
                        else ({}, None))
    usage = t3.result() if t3 else None
    now = datetime.now(timezone.utc)
    main_rows = {}
    for row in rows_of(doc, asked):
        # quota-axi's own extra lanes are unavailable to workers.
        main_rows.setdefault(row["provider"], row)

    def read(login):
        provider, name = login.provider, login.name
        if login.refused:
            return Reading(provider, name, False, source="T3", startable=False,
                           reasons=(Reason("T3", "login_not_found", action=SIGN_IN_T3),))
        if cpas[provider, name]:
            empty = Reading(provider, name, login.main, source="T3", cpa=cpas[provider, name])
            return cpa_reading(usage, empty, sources, table, models[provider], now)
        first = second = None
        if usage and provider in in_t3:
            first = t3_reading(usage, provider, name, login.main, table, models[provider], now)
        if login.main and provider in asked:
            second = live_reading(provider, main_rows.get(provider), doc.get("generatedAt"), name, True, problem)
        elif not login.main and has_source(provider, table) and not (first and first.limits):
            second = extra_reading(login)
        return fall_back(first, second)

    readings, seen = [], {}
    for login in logins:
        reading = read(login)
        if reading is None:
            continue
        same = next((seen[who] for who in reading.identities if who in seen), None)
        if same and not login.main:
            notes.append(f"{login.name}: same login as {same}, merged")
            continue
        if reading.limits:
            for who in reading.identities:
                seen.setdefault(who, login.name or "the main login")
        terminal = login.main and login.provider == "agy"
        readings.append(replace(reading, login=accounts.TERMINAL_LOGIN) if terminal else reading)
    return readings, notes


def extra_reading(login):
    """quota-axi's reading of a login that is not the main one."""
    argv = ["quota-axi", "--provider", login.provider]
    if login.provider == "agy":
        doc, problem = call([*argv, "--full", "--json"], "providers", login_folder=login.home)
    else:
        doc, problem = call([*argv, "--profile-only", "--full", "--json"], "providers",
                            env={**os.environ, accounts.HOME_VARS[login.provider]: login.home})
    row = next(rows_of(doc, [login.provider]), None)
    return live_reading(login.provider, row, doc.get("generatedAt"), login.name, False, problem, login.home)


def expect(condition, problem):
    if not condition:
        raise ValueError(f"not a quota file: {problem}")


def file_time(entry, key):
    if entry.get(key) is None:
        return None
    moment = parse_time(entry[key])
    expect(moment, f"{key} is not an ISO 8601 time")
    return moment


def file_limit(entry):
    expect(isinstance(entry, dict) and isinstance(entry.get("name"), str), "each limit needs a name")
    expect(is_number(entry.get("left")), "each limit needs a number for left")
    seconds = entry.get("seconds")
    expect(seconds is None or is_number(seconds) and seconds > 0, "seconds must be a positive number")
    return Limit(entry["name"], entry["left"], file_time(entry, "resetsAt"), seconds)


def read_file(path, providers=()):
    """(readings, notes) from a quota file, or ValueError when it cannot be read or is not in the format."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"cannot be read ({exc.strerror or exc})") from None
    except ValueError as exc:
        raise ValueError(f"not valid JSON ({exc})") from None
    expect(isinstance(doc, dict) and isinstance(doc.get("providers"), list), "providers must be a list")
    notes = doc.get("notes", [])
    expect(isinstance(notes, list) and all(isinstance(n, str) for n in notes), "notes must be a list of strings")
    readings = []
    for row in doc["providers"]:
        expect(isinstance(row, dict) and isinstance(row.get("provider"), str), "each row needs a provider")
        expect(isinstance(row.get("limits"), list), "each row needs a limits list")
        account = row.get("account")
        expect(account is None or isinstance(account, str), "account must be a string or null")
        main = row.get("main", all(r.provider != row["provider"] for r in readings))
        expect(isinstance(main, bool), "main must be a boolean")
        expect(main or account, "a row that is not the main login needs an account")
        expect(not main or all(not r.main or r.provider != row["provider"] for r in readings),
               "a provider has only one main login")
        limits = tuple(map(file_limit, row["limits"]))
        readings.append(Reading(row["provider"], account, main, file_time(row, "readAt"), limits,
                                "quota file", () if limits else (EMPTY_FILE,)))
    main_providers = {r.provider for r in readings if r.main}
    readings.extend(Reading(p, None, True, source="quota file", reasons=(EMPTY_FILE,)) for p in providers
                    if p not in main_providers)
    return readings, notes


def applying(limits, provider, model):
    """The limits that count for this model, each with its length when that is known.

    `provider` is the role table's entry for the provider: a limit it does not list counts for every model, and its
    hours give a length only when the reading has none.
    """
    for limit in limits:
        rule = next((r for r in provider.get("limits", []) if limit.name in r["names"]), {})
        if "models" in rule and not any(key in model for key in rule["models"]):
            continue
        if any(key in model for key in rule.get("exceptModels", [])):
            continue
        hours = rule.get("hours")
        yield limit if limit.seconds or not hours else replace(limit, seconds=hours * 3600)


def pace(limit, read_at):
    """(seconds until the reset, seconds elapsed) at the reading, or None when the pace cannot be calculated."""
    if not (limit.resets_at and limit.seconds and read_at):
        return None
    until_reset = (limit.resets_at - read_at).total_seconds()
    elapsed = limit.seconds - until_reset
    if until_reset <= 0 or (limit.left < 100 and elapsed <= 0):
        return None
    return until_reset, elapsed


def gap(limit, read_at):
    """How far what is left is ahead of the average pace so far, per time left; None without a pace."""
    times = pace(limit, read_at)
    if times is None:
        return None
    until_reset, elapsed = times
    time_left, time_elapsed = 100 * until_reset / limit.seconds, 100 * elapsed / limit.seconds
    used = 100 - limit.left
    burn = used / time_elapsed if used > 0 else 0
    return (limit.left - burn * time_left) / time_left


def failure(limit, read_at, floor):
    """Why this limit fails the capacity check, or None when it passes."""
    if limit.left < floor:
        return Failure(limit.name, limit.left, "below_quota_floor")
    times = pace(limit, read_at)
    used = 100 - limit.left
    if times and used > 0:
        until_reset, elapsed = times
        if limit.left * elapsed / used < min(LASTS, until_reset):
            return Failure(limit.name, limit.left, "runs_out")
    return None


def spend_priority(limits, read_at):
    """(priority, None), or (None, limit name) when a limit that may be longer than a day has no gap.

    The priority is the mean of the gaps of the limits longer than a day, weighted by length, where of equally long
    limits only the lowest gap counts; 0 when every limit is a day or shorter.
    """
    lowest = {}
    for limit in limits:
        if limit.seconds is not None and limit.seconds <= DAY:
            continue
        value = gap(limit, read_at)
        if value is None:
            return None, limit.name
        lowest[limit.seconds] = min(value, lowest.get(limit.seconds, value))
    if not lowest:
        return 0, None
    mean = sum(seconds * value for seconds, value in lowest.items()) / sum(lowest)
    return round(mean, 4) + 0.0, None  # + 0.0 turns -0.0 into 0.0


def rate(reading, provider, model, floor):
    """The Rating of `model` on the login or account pool of `reading`; reading None means unknown quota."""
    if reading and reading.accounts:
        return rate_pool([rate(account, provider, model, floor) for account in reading.counted])
    limits = list(applying(reading.limits, provider, model)) if reading else []
    if not limits:
        return Rating()
    priority, unrated = spend_priority(limits, reading.read_at)
    failed = (failure(limit, reading.read_at, floor) for limit in limits)
    return Rating(left=min(limit.left for limit in limits), spend_priority=priority,
                  failed=tuple(filter(None, failed)),
                  spent=next((limit.name for limit in limits if limit.left <= 0), None), unrated=unrated)


def rate_pool(ratings):
    """The Rating of several accounts together, from their own ones. Unknown accounts are left out, but together they
    are spent only when every account is known to be."""
    known = [rating for rating in ratings if rating.left is not None]
    usable = [rating for rating in known if not rating.spent]
    if not usable:
        spent = bool(known) and len(known) == len(ratings)
        return Rating(left=max(r.left for r in known), spent="a limit of every account") if spent else Rating()
    best = max(usable, key=lambda rating: rating.left)
    priorities = [rating.spend_priority for rating in usable if rating.spend_priority is not None]
    return Rating(left=best.left,
                  spend_priority=round(sum(priorities) / len(priorities), 4) + 0.0 if priorities else None,
                  failed=() if any(not rating.failed for rating in usable) else best.failed,
                  unrated=None if priorities else best.unrated)


def is_read(reading, provider, model):
    """Whether this account has a limit that counts for the model."""
    return next(applying(reading.limits, provider, model), None) is not None


def unread(reading, provider, models):
    """The logins of `reading` with unknown quota for one of the models, or with an account behind a CPA that has it."""
    def known(login, model):
        return any(is_read(account, provider, model) for account in login.counted)

    return [login for login in reading.logins
            if login.cpa and login.reasons or not all(known(login, model) for model in models)]


def explain_unknown(reading, provider, models):
    """(reasons, action, counts) for the models whose quota is unknown on a login or on part of an account pool.

    With several logins each reason names its login, and the action joins those of the logins. `counts` has the number
    of accounts of a pool and how many of them were read."""
    logins = unread(reading, provider, models)
    reasons, actions = [], []
    for login in logins:
        found, action = explain_login(login, provider, models)
        name = {"login": login.account or login.login or "main login"} if len(reading.logins) > 1 else {}
        reasons += [{**reason, **name} for reason in found]
        actions.append(action)
    if not reading.pool:
        return reasons, actions[0], {}
    accounts_shown = [account for account in reading.counted if not account.cpa]
    read = sum(all(is_read(account, provider, model) for model in models) for account in accounts_shown)
    return (reasons, " ".join(dict.fromkeys(filter(None, actions))) or None,
            {"accounts": len(accounts_shown), "accountsRead": read})


def explain_login(reading, provider, models):
    """The reasons, one per source, and one action for the models whose quota is unknown on this login: T3's when T3
    answered, else that of the last source."""
    reasons = [replace(reason, detail=f"no limit that counts for {', '.join(models)}")
               if reason.code == "source_failed" and reason.detail is None else reason
               for reason in reading.reasons or [Reason(reading.source, "source_failed")]]
    last = reasons[-1]
    action = next((reason.action for reason in reasons if reason.action), None)
    if action is None and last.code == "sign_in_required" and reading.provider == "agy" and not reading.main:
        action = SIGN_IN_T3
    elif action is None and last.code == "sign_in_required":
        command = provider.get("signIn")
        if command and reading.home and not reading.main:
            path = os.path.abspath(reading.home)
            home = f"<folder of {reading.account}>" if "@" in path else shlex.quote(path)
            command = f"{accounts.HOME_VARS[reading.provider]}={home} {command}"
        action = (f"Run `{command}`, then plan again." if command
                  else f"Sign in to {reading.provider} again, then plan again.")
    elif action is None and last.code == "source_failed":
        action = "Plan again later."
    return [{"source": reason.source, "code": reason.code, "detail": reason.detail} for reason in reasons], action


def unknown_lines(entries):
    """Format the same unknown-quota block for the launch plan and the review."""
    if entries:
        yield "  Quota unknown:"
    for entry in entries:
        who = str(entry.get("pool") or entry.get("login") or entry["provider"])
        if "account" in entry:
            who += f", account {entry['account']}"
        roles = ", ".join(entry["chosenFor"])
        choice = f"chosen: {roles}" if roles else "not chosen"
        what = "pool" if "pool" in entry else "provider"
        parts, named = [], None
        for reason in entry["reasons"]:
            text = REASON_TEXTS[reason["code"]].format(what=what, **reason)
            login = reason.get("login")
            parts.append(f"{login}: {text}" if login and login != named else text)
            named = login
        missing = entry.get("accounts", 0) - entry.get("accountsRead", 0)
        if named and missing:
            parts.insert(0, f"{missing} of {entry['accounts']} accounts could not be read")
        action = f" {entry['action']}" if entry["action"] else ""
        yield f"    {who} ({choice}): {'; '.join(parts)}.{action}"
