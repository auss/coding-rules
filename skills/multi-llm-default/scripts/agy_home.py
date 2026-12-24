"""Run a command on T3's stored login of one Antigravity account, in a private home folder made for that run.

Used by launch-worker (for agy) and quota.py (for quota-axi); it has no command. agy finds its login only through HOME,
so each run gets a folder of its own, readable only by the user, below ~/.local/state/coding-rules/agy-homes:
- links to every entry of the real home folder except .gemini;
- its own .gemini with links to AGENTS.md, skills and config, and in antigravity-cli/ a private copy of the login.
T3's stored login is only read, as bytes: its content is never parsed, printed or logged.

When the command ends, on a timeout and on SIGINT, SIGTERM or SIGHUP, everything it started is stopped first. Then our
links and the whole .gemini are removed, with the login copy and agy's own state. What a worker made directly in its
home folder stays there. A run holds a lock on its folder, and so does its worker. remove_leftovers() cleans every
folder that nobody holds, as after SIGKILL.

The folder is full of links to the real home, so the cleanup trusts no name or path in it. It works relative to folders
it holds open, enters an entry only when that is a real folder (O_NOFOLLOW), and unlinks everything else, which removes
a link and never what it points to.
"""
import contextlib
import ctypes
import fcntl
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HOMES = ".local/state/coding-rules/agy-homes"
PREFIX = "run-"
LOGIN = "antigravity-oauth-token"
UNIFIED = "antigravity-oauth-token-unified-session"  # with this marker T3 uses another login file
SHARED = ("AGENTS.md", "skills", "config")
# With one of these agy can use another login than the saved one.
OTHER_LOGINS = ("AGY_ADC_AUTH", "GEMINI_API_KEY")
FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
LOGIN_NOT_FOUND = "T3's stored login for this account was not found"
PR_SET_CHILD_SUBREAPER = 36


class NoHome(Exception):
    """The private home folder could not be made. The text says why and holds nothing secret."""


@contextlib.contextmanager
def opened(name, flags, parent=None):
    """An open file or folder, relative to the folder open at `parent`. A file it creates is private from the start."""
    fd = os.open(name, flags, 0o600, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextlib.contextmanager
def stored_login(folder):
    """The stored login in T3's folder of an account, open for reading. OSError when it is missing, a link or not a
    regular file, or when T3 uses its unified login."""
    with opened(folder, FOLDER) as parent:
        if UNIFIED in os.listdir(parent):
            raise FileNotFoundError(UNIFIED)
        # O_NONBLOCK: a named pipe must not keep us waiting.
        with opened(LOGIN, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, parent) as login:
            if not stat.S_ISREG(os.fstat(login).st_mode):
                raise FileNotFoundError(LOGIN)
            yield login


def owner_settings():
    """The settings file of agy in the terminal, or None. A private home folder has no link to it, because agy saves
    settings there; agy only reads a file it gets with --settings."""
    path = Path.home() / ".gemini/antigravity-cli/settings.json"
    return path if path.is_file() else None


def has_login(folder):
    try:
        with stored_login(folder):
            return True
    except OSError:
        return False


@contextlib.contextmanager
def locked_homes(create):
    """(path, open folder) of the private folder that holds every run's home folder. Its lock keeps a new home folder
    that is not locked yet from being taken for a leftover."""
    path = Path.home().absolute() / HOMES
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(FileExistsError):
            path.mkdir(mode=0o700)
    with opened(path, FOLDER) as homes:
        info = os.fstat(homes)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise PermissionError(None, f"{path} must be yours and readable only by you")
        fcntl.flock(homes, fcntl.LOCK_EX)
        yield path, homes


def fill(home, stored):
    """Put the links and the login copy into the new, empty folder open at `home`."""
    real = Path.home().absolute()
    for name in os.listdir(real):
        if name != ".gemini":
            os.symlink(real / name, name, dir_fd=home)
    os.mkdir(".gemini", 0o700, dir_fd=home)
    with opened(".gemini", FOLDER, home) as gemini:
        for name in SHARED:
            if (real / ".gemini" / name).exists():
                os.symlink(real / ".gemini" / name, name, dir_fd=gemini)
        os.mkdir("antigravity-cli", 0o700, dir_fd=gemini)
        with opened("antigravity-cli", FOLDER, gemini) as cli:
            with opened(LOGIN, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, cli) as copy:
                with open(stored, "rb", closefd=False) as source, open(copy, "wb", closefd=False) as target:
                    shutil.copyfileobj(source, target)


def remove(name, parent, only_logins=False):
    """Remove an entry of the folder open at `parent`, or only the login files in it. A link is unlinked, never
    followed. OSError when something is left; the rest is removed all the same."""
    try:
        folder = os.open(name, FOLDER, dir_fd=parent)
    except OSError:  # not a real folder
        if not only_logins or name.startswith(LOGIN):
            os.unlink(name, dir_fd=parent)
        return
    try:
        if not only_logins:
            os.fchmod(folder, 0o700)  # agy can leave a folder in which nothing can be removed
        for entry in os.listdir(folder):
            with contextlib.suppress(OSError, RecursionError):
                remove(entry, folder, only_logins)
    finally:
        os.close(folder)
    if not only_logins:
        os.rmdir(name, dir_fd=parent)


def clean(home, name, homes, keep_files=True):
    """Remove .gemini and our links from the home folder open at `home`, and then the folder itself, `name` in `homes`,
    when it is empty. With keep_files the worker's own files stay, except login files. Returns what is left."""
    real = Path.home().absolute()
    with contextlib.suppress(OSError):
        os.fchmod(home, 0o700)
    for entry in os.listdir(home):
        try:
            ours = entry == ".gemini" or os.readlink(entry, dir_fd=home) == str(real / entry)
        except OSError:  # not a link
            ours = False
        with contextlib.suppress(OSError, RecursionError):
            remove(entry, home, only_logins=keep_files and not ours)
    with contextlib.suppress(OSError):
        os.rmdir(name, dir_fd=homes)
    return os.listdir(home)


def remove_leftovers():
    """Clean the home folder of every run that ended without doing so. One that is still going holds its lock."""
    with contextlib.suppress(OSError), locked_homes(create=False) as (_, homes):
        for name in os.listdir(homes):
            with contextlib.suppress(OSError):  # not a folder, or still locked
                if name.startswith(PREFIX):
                    with opened(name, FOLDER, homes) as home:
                        fcntl.flock(home, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        clean(home, name, homes)


@contextlib.contextmanager
def caught_signals():
    """Collect the signals that would end this process, so that none interrupts the cleanup. An ignored one stays so."""
    caught = []
    previous = {number: signal.signal(number, lambda received, _: caught.append(received))
                for number in SIGNALS if signal.getsignal(number) != signal.SIG_IGN}
    try:
        yield caught
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def adopt_orphans():
    """Become the parent of processes whose own parent ends, so that descendants() still finds them. Linux only:
    elsewhere a process that left the worker's process group and lost its parent is not found."""
    if sys.platform == "linux":
        ctypes.CDLL(None).prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)


def descendants():
    """The ids of all processes running below this one. Empty when there is no ps."""
    try:
        with subprocess.Popen(["/bin/ps", "-A", "-o", "pid=,ppid=,stat="], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as ps:
            rows = [line.split() for line in ps.communicate()[0].splitlines()]
    except OSError:
        return set()
    children = {}
    for pid, parent, state in rows:
        if not state.startswith("Z") and int(pid) != ps.pid:
            children.setdefault(int(parent), set()).add(int(pid))
    found, waiting = set(), [os.getpid()]
    while waiting:
        below = children.get(waiting.pop(), set()) - found
        found |= below
        waiting += below
    return found


def stop(process, others):
    """Kill the command and everything it started, and wait until they are gone (5 seconds at most). `others` are the
    processes that were already running below this one."""
    deadline = time.monotonic() + 5
    while True:
        running = descendants() - others
        with contextlib.suppress(ProcessLookupError, PermissionError):  # macOS: PermissionError when it has just ended
            os.killpg(process.pid, signal.SIGKILL)
        for pid in running:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGKILL)
        process.wait()
        if not running or time.monotonic() > deadline:
            return
        time.sleep(0.02)


def execute(argv, timeout, caught, home, path, **options):
    """The command's exit code, or None after a signal. TimeoutExpired when it takes too long."""
    env = {key: value for key, value in os.environ.items() if key not in OTHER_LOGINS}
    adopt_orphans()
    others = descendants()
    deadline = time.monotonic() + timeout
    # The command inherits the lock, so its login stays when it outlives this process.
    process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, env={**env, "HOME": str(path)}, start_new_session=True,
                               pass_fds=(home,), **options)
    try:
        while not caught:
            left = deadline - time.monotonic()
            if left <= 0:
                raise subprocess.TimeoutExpired(argv[0], timeout)
            with contextlib.suppress(subprocess.TimeoutExpired):
                return process.wait(min(left, 0.2))
    finally:
        stop(process, others)
    return None


def finish(home, path, keep_files):
    """Clean the home folder after its run, and say what is left."""
    try:
        with opened(path.parent, FOLDER) as homes:
            left = clean(home, path.name, homes, keep_files)
    except OSError:
        left = [".gemini"]
    if ".gemini" in left:
        print(f"The login copy may still be in {path}: it could not be removed", file=sys.stderr)
    elif left:
        print(f"Files made in the worker's home folder stay in {path}", file=sys.stderr)


def run(login_folder, argv, timeout, keep_files=True, **options):
    """Run argv on the login in T3's folder `login_folder` and return its exit code. `options` go to Popen.

    NoHome when the login or the home folder cannot be used, FileNotFoundError when the command is not installed,
    TimeoutExpired after `timeout` seconds, and SystemExit after a signal. The home folder is cleaned in every case.
    """
    if shutil.which(argv[0]) is None:
        raise FileNotFoundError(argv[0])
    code = None
    with caught_signals() as caught, contextlib.ExitStack() as cleanup:
        try:
            with stored_login(login_folder) as stored:
                with locked_homes(create=True) as (parent, homes):
                    path = Path(tempfile.mkdtemp(prefix=PREFIX, dir=parent))
                    home = os.open(path.name, FOLDER, dir_fd=homes)
                    cleanup.callback(os.close, home)
                    cleanup.callback(finish, home, path, keep_files)
                    fcntl.flock(home, fcntl.LOCK_EX)
                fill(home, stored)
        except OSError as exc:
            raise NoHome(f"its private home folder could not be made ({exc.strerror})" if has_login(login_folder)
                         else LOGIN_NOT_FOUND) from None
        if not caught:
            code = execute(argv, timeout, caught, home, path, **options)
    if caught:
        raise SystemExit(128 + caught[0])
    return code
