#!/usr/bin/env python3
"""A stand-in for quota-axi, used by the plan-workers tests.

Installed on PATH as quota-axi by symlink. It appends one JSON line to $FAKE_QUOTA_DIR/calls.jsonl,
and prints either $FAKE_QUOTA_DIR/profile-<basename>.json (with --profile-only) or $FAKE_QUOTA_DIR/main.json. In the
private home folder of a Gemini account it prints login-<first 12 hex characters of the login's SHA-256>.json, and then
runs the Python code in FAKE_AXI_DO.
With a `meet` file it answers only when t3 runs at the same time (see fake_t3.py).
"""
import hashlib
import json
import os
import stat
import sys
from pathlib import Path

from fake_t3 import meet

args = sys.argv[1:]
qdir = Path(os.environ["FAKE_QUOTA_DIR"])
home_folder = Path(os.environ["HOME"])
login = home_folder / ".gemini/antigravity-cli/antigravity-oauth-token"
private = home_folder.name.startswith("run-")
call = {
    "argv": args,
    "HOME": str(home_folder),
    "homeMode": oct(stat.S_IMODE(home_folder.stat().st_mode)) if home_folder.is_dir() else None,
    "login": hashlib.sha256(login.read_bytes()).hexdigest()[:12] if login.is_file() else None,
    "loginMode": oct(stat.S_IMODE(login.stat().st_mode)) if login.is_file() else None,
    "CODEX_HOME": os.environ.get("CODEX_HOME"),
    "CLAUDE_CONFIG_DIR": os.environ.get("CLAUDE_CONFIG_DIR"),
    "TYPESAFE_API_KEY": "TYPESAFE_API_KEY" in os.environ,
}
with open(qdir / "calls.jsonl", "a") as f:
    f.write(json.dumps(call) + "\n")

meet(qdir, "quota-axi", "t3")

if "--profile-only" in args:
    home = os.environ.get("CODEX_HOME") or os.environ.get("CLAUDE_CONFIG_DIR") or ""
    target = qdir / f"profile-{Path(home).name}.json"
elif private:
    target = qdir / f"login-{call['login']}.json"
    exec(os.environ.get("FAKE_AXI_DO", ""))
else:
    target = qdir / "main.json"

stderr_file = target.with_suffix(".stderr")
if stderr_file.is_file():
    print(stderr_file.read_text(), end="", file=sys.stderr)

exit_file = target.with_suffix(".exit")
exit_code = int(exit_file.read_text().strip()) if exit_file.is_file() else None

if not target.is_file():
    sys.exit(exit_code if exit_code is not None else 1)
print(target.read_text(), end="")
if exit_code is not None:
    sys.exit(exit_code)
