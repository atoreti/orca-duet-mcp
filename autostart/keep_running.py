#!/usr/bin/env python3
"""Start the orca-duet MCP server when nothing listens on its port.

Meant to be run again and again by the scheduler of the operating system (Task Scheduler on Windows,
launchd on macOS; see windows-task.ps1 and the plist next to this file). Each run does one thing:

  1. connect to the port over TCP. Something answers: exit, nothing is done.
  2. nothing answers: start the server once, in a new terminal tab inside Orca (so that the server can send),
     and exit. The server is not watched after that; the next run looks at the port again.

Needs only what comes with Python. It never stops a server, never changes a setting and reads no key.
`--dry-run` prints what a run would do and does nothing (no file is written either).

Do not let two keepers look after the same port. If this computer already has something that starts the
server again, use that one or this one, not both.
"""
import argparse
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV_PREFIX = "ORCA_DUET_"
TITLE = "orca-duet-mcp"
# After a start was tried, no other start is tried for this long: the server needs a moment before it listens.
WAIT_SEC = 180
LOG_MAX_BYTES = 200_000


def default_state_dir() -> Path:
    """The same folder the server uses when nothing else is set."""
    return Path(os.environ.get(ENV_PREFIX + "STATE_DIR") or Path.home() / ".config" / "orca-duet-mcp")


def default_orca_exe() -> str:
    found = shutil.which("orca")
    if found:
        return found
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
        return str(Path(base) / "Programs" / "orca" / "resources" / "bin" / "orca.exe")
    return "orca"


def listening(host: str, port: int, timeout: float = 3.0) -> bool:
    """True when a TCP connection to host:port can be opened. Nothing is sent."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _plain(text: str, what: str) -> str:
    if not text or any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ValueError(f"{what} is empty or holds a control character")
    return text


def server_argv(python: str, server: str, config: str = "") -> list:
    """Program and arguments that start the server."""
    argv = [_plain(python, "the path of python"), _plain(server, "the path of server.py")]
    if config:
        argv += ["--config", _plain(config, "the path of the config file")]
    return argv


def shell_line(argv: list, windows: bool) -> str:
    """The line that is typed into the new terminal. On Windows the terminal is PowerShell: every word in
    single quotes (a quote inside is doubled), run with the call operator. Elsewhere: a POSIX shell line."""
    if windows:
        for a in argv:
            # A typographic quote ends a PowerShell string like the plain one does.
            if any(c in a for c in "\u2018\u2019\u201a\u201b"):
                raise ValueError("a path holds a typographic quote, which PowerShell reads as a quote")
        return "& " + " ".join("'" + a.replace("'", "''") + "'" for a in argv)
    return shlex.join(argv)


def start_command(how: str, argv: list, orca: str, worktree: str, windows: bool) -> list:
    """What is run to start the server: a list (program and arguments), never a shell line of our own.
    how = "orca": `orca terminal create`, so the server runs in a terminal tab inside Orca and can send.
    how = "plain": the server itself, without Orca around it (reading works, sending is off)."""
    if how == "plain":
        return list(argv)
    cmd = [_plain(orca, "the path of orca"), "terminal", "create"]
    if worktree:
        cmd += ["--worktree", _plain(worktree, "the worktree")]
    return cmd + ["--title", TITLE, "--command", shell_line(argv, windows), "--json"]


def _log(state: Path, text: str) -> None:
    try:
        state.mkdir(parents=True, exist_ok=True)
        path = state / "autostart.log"
        if path.exists() and path.stat().st_size > LOG_MAX_BYTES:
            os.replace(path, path.with_name("autostart.log.1"))
        with path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + text + "\n")
    except OSError:
        pass                    # the log is a help, not a condition


def tried_recently(state: Path, now: float, wait: float) -> float:
    """Seconds since the last start was tried, when that is less than `wait`; otherwise -1."""
    try:
        at = float(json.loads((state / "autostart.json").read_text(encoding="utf-8"))["at"])
    except (OSError, ValueError, KeyError, TypeError):
        return -1
    age = now - at
    return age if 0 <= age < wait else -1


def run(ns, out=print, now=time.time) -> int:
    """One run. Returns 0 when the server listens or a start was made (or would be), 1 when a start failed."""
    if listening(ns.host, ns.port):
        out(f"up: something listens on {ns.host}:{ns.port}. Nothing was done.")
        return 0
    try:
        argv = server_argv(ns.python, ns.server, ns.config)
        cmd = start_command(ns.start_in, argv, ns.orca, ns.worktree, os.name == "nt")
    except ValueError as e:
        out(f"cannot start: {e}. Nothing was done.")
        return 1
    state = Path(ns.state_dir)
    if ns.dry_run:
        out(f"down: nothing listens on {ns.host}:{ns.port}. A run without --dry-run would start the server with:")
        out("  " + json.dumps(cmd, ensure_ascii=False))
        out("dry run: nothing was started and nothing was written.")
        return 0
    age = tried_recently(state, now(), ns.wait)
    if age >= 0:
        out(f"down: nothing listens on {ns.host}:{ns.port}, but a start was tried {int(age)} s ago. Waiting.")
        return 0
    try:
        state.mkdir(parents=True, exist_ok=True)
        (state / "autostart.json").write_text(json.dumps({"at": now()}), encoding="utf-8", newline="\n")
    except OSError as e:
        out(f"cannot start: the folder {state} cannot be written ({type(e).__name__}). Nothing was done.")
        return 1
    try:
        if ns.start_in == "plain":
            flags = {"creationflags": 0x00000008 | 0x00000200} if os.name == "nt" else {"start_new_session": True}
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             close_fds=True, **flags)
            said = "started without Orca"
        else:
            r = subprocess.run(cmd, capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
            if r.returncode != 0:
                raise OSError(f"orca terminal create ended with code {r.returncode}")
            said = "asked Orca for a terminal tab that runs the server"
    except (OSError, subprocess.SubprocessError) as e:
        text = f"start failed: {type(e).__name__}: {e}"
        _log(state, text)
        out(text)
        return 1
    _log(state, f"nothing listened on {ns.host}:{ns.port}; {said}")
    out(f"down: nothing listened on {ns.host}:{ns.port}; {said}.")
    return 0


def build_parser():
    ap = argparse.ArgumentParser(description="start the orca-duet MCP server when its port is silent")
    ap.add_argument("--host", default="127.0.0.1", help="where the server listens (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=8791, help="the port of the server (default 8791)")
    ap.add_argument("--python", default=sys.executable,
                    help="the Python that has the pinned packages (default: the one that runs this script)")
    ap.add_argument("--server", default=str(HERE.parent / "server.py"), help="path of server.py")
    ap.add_argument("--config", default="", help="passed on to the server as --config")
    ap.add_argument("--start-in", choices=("orca", "plain"), default="orca",
                    help="orca (default): in a new terminal tab inside Orca, so the server can send. "
                         "plain: without Orca; the read tools work, sending is off")
    ap.add_argument("--orca", default=default_orca_exe(), help="path of the orca command")
    ap.add_argument("--worktree", default="",
                    help="for --start-in orca: the Orca worktree the tab is made in, as `orca terminal create "
                         "--worktree` takes it (for example path:C:/src/app). Needed when this script does "
                         "not run inside Orca")
    ap.add_argument("--state-dir", default=str(default_state_dir()),
                    help="where autostart.json and autostart.log are kept (default: the state folder of the server)")
    ap.add_argument("--wait", type=float, default=WAIT_SEC,
                    help=f"seconds after a start in which no other start is tried (default {WAIT_SEC})")
    ap.add_argument("--dry-run", action="store_true", help="say what would be done; start and write nothing")
    return ap


def parse(argv=None):
    ap = build_parser()
    ns = ap.parse_args(argv)
    if not 1 <= ns.port <= 65535:
        ap.error("--port must be 1 to 65535")
    return ns


def main(argv=None) -> int:
    for s in (sys.stdout, sys.stderr):
        if s is not None and hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    out = print if sys.stdout is not None else (lambda *_: None)      # pythonw.exe has no screen
    return run(parse(argv), out=out)


if __name__ == "__main__":
    sys.exit(main())
