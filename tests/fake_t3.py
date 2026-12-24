#!/usr/bin/env python3
"""A stand-in for T3's command line, used by the plan-workers and review-change tests.

Installed on PATH as t3 by symlink. It appends one JSON line to $FAKE_QUOTA_DIR/t3-calls.jsonl, prints
$FAKE_QUOTA_DIR/t3.json if there is one, and exits with the code in t3.exit, or 1 when it printed nothing, as T3 does
when it is not running. t3.stderr goes to stderr. With t3.hang it never answers, and neither does a child process that
holds the same stdout. With a `meet` file it answers only when quota-axi runs at the same time (see meet()).
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def meet(qdir, name, other):
    """With a `meet` file, wait until `other` has started too, and exit 9 when it does not start meanwhile."""
    if not (qdir / "meet").exists():
        return
    (qdir / f"met-{name}").touch()
    for _ in range(500):
        if (qdir / f"met-{other}").exists():
            return
        time.sleep(0.01)
    sys.exit(9)


def main():
    qdir = Path(os.environ["FAKE_QUOTA_DIR"])
    call = {"argv": sys.argv[1:], "TYPESAFE_API_KEY": "TYPESAFE_API_KEY" in os.environ}
    with open(qdir / "t3-calls.jsonl", "a") as f:
        f.write(json.dumps(call) + "\n")
    if (qdir / "t3.stderr").is_file():
        print((qdir / "t3.stderr").read_text(), end="", file=sys.stderr)
    if (qdir / "t3.hang").exists():
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        (qdir / "t3.hang").write_text(str(child.pid))
        time.sleep(60)
    meet(qdir, "t3", "quota-axi")
    printed = (qdir / "t3.json").is_file()
    if printed:
        print((qdir / "t3.json").read_text(), end="")
    exit_file = qdir / "t3.exit"
    sys.exit(int(exit_file.read_text()) if exit_file.is_file() else 0 if printed else 1)


if __name__ == "__main__":
    main()
