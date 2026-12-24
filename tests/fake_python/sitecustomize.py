"""Test-only changes to Python itself, loaded through PYTHONPATH by the T3 quota tests.

FAKE_NOW freezes datetime.now, so that a number can be exactly 30 minutes old. With FAKE_T3_WAIT set, waiting for `t3`
takes that many seconds instead of the timeout the script asked for, which goes to $FAKE_QUOTA_DIR/t3.timeout.
"""
import datetime
import os
import subprocess
from pathlib import Path

if os.environ.get("FAKE_NOW"):
    class FrozenDatetime(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            moment = cls.fromisoformat(os.environ["FAKE_NOW"])
            return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)

    datetime.datetime = FrozenDatetime

if os.environ.get("FAKE_T3_WAIT"):
    communicate = subprocess.Popen.communicate

    def short_communicate(self, input=None, timeout=None):
        if self.args[0] == "t3" and timeout is not None:
            Path(os.environ["FAKE_QUOTA_DIR"], "t3.timeout").write_text(str(timeout))
            timeout = float(os.environ["FAKE_T3_WAIT"])
        return communicate(self, input, timeout)

    subprocess.Popen.communicate = short_communicate
