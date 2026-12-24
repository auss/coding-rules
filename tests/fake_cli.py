#!/usr/bin/env python3
"""A stand-in for every worker CLI, used by the launch-worker and review-change tests.

Installed under each CLI's name in a temporary bin directory. It records how it was started in
$FAKE_RECORD/<name>.json, prints a report, and honours FAKE_EXIT, FAKE_SLEEP and FAKE_SILENT (an empty report).
agy also records its home folder, and then runs the Python code in FAKE_DO, as a worker that changes things there.
"""
import hashlib
import json
import os
import stat
import sys
import time
from pathlib import Path

CLAUDE_SHED = [
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "CLAUDE_CODE_USE_ANTHROPIC_AWS",
    "CLAUDE_CODE_USE_MANTLE",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_API_KEY",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "ANTHROPIC_PROFILE",
    "ANTHROPIC_FEDERATION_RULE_ID",
]

def listing(folder):
    """{name: [type, mode, link target or SHA-256 of a file]} of the entries in a folder, links not followed."""
    found = {}
    for path in Path(folder).iterdir():
        info = path.lstat()
        kind, detail = "folder", None
        if stat.S_ISLNK(info.st_mode):
            kind, detail = "link", os.readlink(path)
        elif stat.S_ISREG(info.st_mode):
            kind, detail = "file", hashlib.sha256(path.read_bytes()).hexdigest()
        found[path.name] = [kind, oct(stat.S_IMODE(info.st_mode)), detail]
    return found


def stdin_target():
    """Return "/dev/null" when stdin is the null device, else "other". Portable: /proc is Linux-only."""
    try:
        st = os.fstat(0)
    except OSError:
        return "closed"
    null = os.stat("/dev/null")
    return "/dev/null" if (st.st_dev, st.st_ino) == (null.st_dev, null.st_ino) else "other"


name = Path(sys.argv[0]).name
args = sys.argv[1:]
if (name == "codex" and args == ["login", "status"]) or (name == "claude" and args == ["auth", "status"]):
    var = "CODEX_HOME" if name == "codex" else "CLAUDE_CONFIG_DIR"
    home = os.environ.get(var)
    if not home or (Path(home) / "signed-in").is_file():
        sys.exit(0)
    sys.exit(1)

record = {
    "argv": args,
    "cwd": os.getcwd(),
    "stdin": stdin_target(),
    "CODEX_HOME": os.environ.get("CODEX_HOME"),
    "CLAUDE_CONFIG_DIR": os.environ.get("CLAUDE_CONFIG_DIR"),
    "CLAUDE_SHED": [k for k in CLAUDE_SHED if k in os.environ],
}
if name == "agy":
    home = Path(os.environ["HOME"])
    record.update(HOME=str(home), homeMode=oct(stat.S_IMODE(home.stat().st_mode)), home=listing(home),
                  loginVariables=[k for k in ("AGY_ADC_AUTH", "GEMINI_API_KEY") if k in os.environ])
    for key, folder in (("gemini", ".gemini"), ("cli", ".gemini/antigravity-cli")):
        record[key] = listing(home / folder) if (home / folder).is_dir() else None
    exec(os.environ.get("FAKE_DO", ""))
record_file = Path(os.environ["FAKE_RECORD"], f"{name}.json")
record_file.with_suffix(".tmp").write_text(json.dumps(record))
record_file.with_suffix(".tmp").replace(record_file)  # a test that waits for it never reads half of it
time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))
report = "" if os.environ.get("FAKE_SILENT") else f"REPORT from {name}: no findings"
if name == "codex" and "-o" in args:
    Path(args[args.index("-o") + 1]).write_text(report + "\n")
    print("codex progress noise")
else:
    print(report)
print("some diagnostics", file=sys.stderr)
sys.exit(int(os.environ.get("FAKE_EXIT", "0")))
