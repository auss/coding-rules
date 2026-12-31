import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from test_repo import GATE_COMMAND
from test_t3_quota import running

GATE = Path(__file__).resolve().parent.parent / "bin/gate"
PASS = "def test_it(self):\n        pass"


class Gate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / "tests").mkdir()

    def add(self, name, body=PASS, top=""):
        (self.root / "tests" / name).write_text(
            f"import os, pathlib, signal, subprocess, sys, time, unittest\n{top}\n\n"
            f"class T(unittest.TestCase):\n    {body}\n")

    def start(self, *args, **env):
        # Always on the temporary root: on the real one the gate would run this file again, without end.
        return subprocess.Popen([sys.executable, str(GATE), "--root", str(self.root), *args], text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={**os.environ, **env})

    def gate(self, *args, **env):
        with self.start(*args, **env) as process:
            try:
                process.out, process.err = process.communicate(timeout=20)
            finally:
                process.kill()
        return process

    def test_the_machines_git_hooks_and_python_cache_stay_out_of_the_tests(self):
        config = self.root / "gitconfig"
        config.write_text("[core]\n\thooksPath = /machine/hooks\n")
        self.add("test_env.py", body="""def test_it(self):
        got = subprocess.run(["git", "config", "--global", "core.hooksPath"], capture_output=True, text=True)
        self.assertEqual((got.stdout, sys.dont_write_bytecode), ("", True))""")
        gate = self.gate(GIT_CONFIG_GLOBAL=str(config), PYTHONDONTWRITEBYTECODE="")
        self.assertEqual(gate.returncode, 0, gate.out)

    def pids(self, count):
        """The process ids that the fake tests wrote to *.pid files, once there are `count` of them."""
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            found = [path.read_text() for path in self.root.glob("*.pid")]
            if len(found) == count and all(text.endswith("\n") for text in found):
                for text in found:
                    self.addCleanup(self.kill, int(text))
                return [int(text) for text in found]
            time.sleep(0.02)
        self.fail(f"{count} processes did not start")

    @staticmethod
    def kill(pid):
        if running(pid):
            os.kill(pid, signal.SIGKILL)

    def assert_failed(self, out, name, tests):
        self.assertEqual(out.returncode, 1, out.out + out.err)
        self.assertRegex(out.out, rf"(?m)^FAIL {re.escape(name)}\s+{tests} tests?\s+\d+\.\d s")
        self.assertRegex(out.out.splitlines()[-1], rf"^Failed: .*{re.escape(name)}")

    def test_passes_and_counts_the_tests_of_every_file(self):
        self.add("test_one.py", f"def test_it(self):\n        self.assertEqual(os.getcwd(), {str(self.root)!r})")
        self.add("test_two.py", f"{PASS}\n    def test_more(self):\n        print('quiet')")
        out = self.gate()
        self.assertEqual(out.returncode, 0, out.out + out.err)
        self.assertRegex(out.out, r"(?m)^ok   test_one\.py\s+1 test\s+\d+\.\d s$")
        self.assertRegex(out.out, r"(?m)^ok   test_two\.py\s+2 tests\s+\d+\.\d s$")
        self.assertRegex(out.out.splitlines()[-1], r"^3 tests in 2 files, \d+\.\d s, \d+ jobs?$")
        # Without --jobs: at most 4, and at most half of the CPUs.
        self.assertEqual(int(out.out.split()[-2]), max(1, min(4, (os.cpu_count() or 1) // 2)))
        self.assertNotIn("quiet", out.out)

    def test_a_failing_file_fails_the_gate_and_shows_its_whole_output(self):
        self.add("test_good.py")
        self.add("test_bad.py", "def test_it(self):\n        print('on stdout')\n"
                                "        print('on stderr', file=sys.stderr)\n        self.fail('the reason')")
        out = self.gate()
        self.assert_failed(out, "test_bad.py", 1)
        for text in ("on stdout", "on stderr", "the reason", "FAILED (failures=1)"):
            self.assertIn(text, out.out)
        self.assertRegex(out.out, r"(?m)^2 tests in 2 files, ")
        self.assertNotIn("test_good.py", out.out.splitlines()[-1])

    def test_an_import_error_fails_the_gate(self):
        self.add("test_import.py", top="import no_such_module")
        out = self.gate()
        self.assert_failed(out, "test_import.py", r"\d+")
        self.assertIn("No module named 'no_such_module'", out.out)

    def test_a_file_without_tests_fails_the_gate(self):
        self.add("test_good.py")
        self.add("test_empty.py", "pass")
        self.add("test_exit.py", "def test_it(self):\n        os._exit(0)")
        out = self.gate()
        self.assert_failed(out, "test_exit.py", 0)
        self.assert_failed(out, "test_empty.py", 0)
        self.assertIn("ran no test", out.out)

    def test_a_file_that_ends_before_its_result_fails_the_gate(self):
        self.add("test_early.py", "def test_it(self):\n        print('Ran 1 test in 0.001s', flush=True)\n"
                                  "        os._exit(0)")
        out = self.gate()
        self.assert_failed(out, "test_early.py", 1)
        self.assertIn("ended without a result", out.out)

    def test_a_file_killed_by_a_signal_fails_the_gate(self):
        self.add("test_killed.py", "def test_it(self):\n        os.kill(os.getpid(), signal.SIGKILL)")
        out = self.gate()
        self.assert_failed(out, "test_killed.py", 0)
        self.assertIn("killed by signal 9", out.out)

    def test_no_test_files_fails_the_gate(self):
        out = self.gate()
        self.assertEqual(out.returncode, 1)
        self.assertIn("No test files", out.err)

    def test_wrong_jobs_are_refused_before_anything_runs(self):
        self.add("test_mark.py", top="pathlib.Path('ran').touch()")
        for jobs in ("0", "-1", "two"):
            with self.subTest(jobs=jobs):
                out = self.gate(f"--jobs={jobs}")
                self.assertEqual(out.returncode, 2)
                self.assertIn("--jobs", out.err)
        self.assertFalse((self.root / "ran").exists())

    def test_a_missing_package_is_refused_before_anything_runs(self):
        self.add("test_mark.py", top="pathlib.Path('ran').touch()")
        for package in ("yaml", "jsonschema"):
            with self.subTest(package=package):
                hidden = self.root / f"without-{package}"
                hidden.mkdir()
                (hidden / f"{package}.py").write_text("raise ImportError('not installed')\n")
                out = self.gate(PYTHONPATH=str(hidden))
                self.assertEqual(out.returncode, 2)
                self.assertIn(GATE_COMMAND, out.err)
        self.assertFalse((self.root / "ran").exists())

    def test_more_files_than_jobs_all_run_the_largest_first(self):
        note = "def test_it(self):\n        with open('order', 'a') as f:\n            f.write(__name__ + ' ')"
        for name, size in (("a", 10), ("b", 3000), ("c", 1000), ("d", 2000)):
            self.add(f"test_{name}.py", note, top="#" * size)
        out = self.gate("--jobs", "1")
        self.assertEqual(out.returncode, 0, out.out + out.err)
        self.assertEqual((self.root / "order").read_text().split(), ["test_b", "test_d", "test_c", "test_a"])
        self.assertRegex(out.out.splitlines()[-1], r"^4 tests in 4 files, .* 1 job$")

    def test_jobs_run_at_the_same_time(self):
        # Each file passes only while the other one is running too.
        for me, other in (("a", "b"), ("b", "a")):
            self.add(f"test_{me}.py", f"def test_it(self):\n        pathlib.Path('{me}').touch()\n"
                                      f"        end = time.monotonic() + 10\n"
                                      f"        while not pathlib.Path('{other}').exists():\n"
                                      f"            self.assertLess(time.monotonic(), end)\n"
                                      f"            time.sleep(0.01)")
        out = self.gate("--jobs", "2")
        self.assertEqual(out.returncode, 0, out.out + out.err)

    # Two sleeping processes that hold the output open, one of them outside the process group of its test file.
    CHILDREN = ("for own in (False, True):\n"
                "            child = subprocess.Popen(['sleep', '60'], start_new_session=own)\n"
                "            pathlib.Path(f'{child.pid}.pid').write_text(f'{child.pid}\\n')\n")

    def test_a_process_left_behind_does_not_hold_up_the_gate(self):
        self.add("test_leaves.py", f"def test_it(self):\n        {self.CHILDREN}")
        started = time.monotonic()
        out = self.gate()
        self.assertEqual(out.returncode, 0, out.out + out.err)
        self.assertLess(time.monotonic() - started, 15)
        left = [pid for pid in self.pids(2) if running(pid)]
        # Only Linux lets the gate find a process that left its group and lost its parent.
        self.assertLessEqual(len(left), 0 if sys.platform == "linux" else 1)

    def test_an_interruption_leaves_nothing_running(self):
        self.add("test_sleeps.py", f"def test_it(self):\n        {self.CHILDREN}"
                                   "        pathlib.Path('self.pid').write_text(f'{os.getpid()}\\n')\n"
                                   "        time.sleep(60)")
        self.add("test_waits.py")
        for number in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=number):
                process = self.start("--jobs", "1")
                try:
                    pids = self.pids(3)
                    process.send_signal(number)
                    out, err = process.communicate(timeout=20)
                finally:
                    process.kill()
                    process.communicate()
                self.assertEqual(process.returncode, 128 + number, out + err)
                self.assertIn("Interrupted", err)
                self.assertNotIn("test_waits.py", out)
                self.assertEqual([pid for pid in pids if running(pid)], [])
                for path in self.root.glob("*.pid"):
                    path.unlink()


if __name__ == "__main__":
    unittest.main()
