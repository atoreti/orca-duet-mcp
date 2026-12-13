#!/usr/bin/env python3
"""Start the orca-duet MCP server when nothing listens on its port.

Meant to be run again and again by the scheduler of the operating system (Task Scheduler on Windows,
launchd on macOS; see windows-task.ps1 and the plist next to this file). Each run does one thing:

  1. connect to the port over TCP. Something answers: exit, nothing is done.
  2. nothing answers: start the server once, in a new terminal tab inside Orca (so that the server can send),
     and exit. The server is not watched after that; the next run looks at the port again.

Where the server listens is read from the settings the server itself will read (its config file and the
ORCA_DUET_* variables), so the keeper watches the port the server it starts will open. `--host` and `--port`
are not needed; when one is given and the settings of the server say something else, the keeper says so and
does nothing. `--where` prints the address and ends.

The server is started in another place than the keeper runs in (a terminal tab of Orca has its own folder
and its own environment). So the keeper hands over what it read: the config file as a full path, the
ORCA_DUET_HOST, ORCA_DUET_PORT and ORCA_DUET_STATE_DIR of its own environment, and the address it watches
(`--expect-listen`): a server that would listen somewhere else says so and does not start. Other ORCA_DUET_*
variables of the keeper's environment are not handed over: write those settings into the config file.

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

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None

HERE = Path(__file__).resolve().parent
ENV_PREFIX = "ORCA_DUET_"
TITLE = "orca-duet-mcp"
# After a start was tried, no other start is tried for this long: the server needs a moment before it listens.
WAIT_SEC = 180
LOG_MAX_BYTES = 200_000


class SettingsError(Exception):
    """Where the server will listen cannot be told. The keeper then does nothing."""


def server_settings(config: str = "", env=None) -> dict:
    """host, port and state_dir as the server will read them: built-in defaults < config file < ORCA_DUET_*
    variables (server.py, load_config(); test_autostart.py holds the two against each other). `config` is
    what the server gets as --config. Only these three keys are looked at; the key file is never opened.

    Also "config": the full path of the config file that was named (by --config or ORCA_DUET_CONFIG; "" when
    none was named), and "env": the ORCA_DUET_HOST, _PORT and _STATE_DIR of this environment, as they are.
    Both are handed to the server that is started, which runs in another folder and another environment."""
    env = os.environ if env is None else env
    home = Path.home() / ".config" / "orca-duet-mcp"
    explicit = config or env.get(ENV_PREFIX + "CONFIG")
    path = Path(os.path.abspath(Path(explicit).expanduser())) if explicit else home / "config.toml"
    values = {"host": "127.0.0.1", "port": 8791, "state_dir": ""}
    handed = {}
    try:
        text = path.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        if explicit or os.path.lexists(path):
            raise SettingsError(f"the config file {path} is not there") from None
        text = None
    except (OSError, UnicodeDecodeError) as e:
        raise SettingsError(f"the config file {path} cannot be read ({type(e).__name__})") from None
    if text is not None:
        if tomllib is None:
            raise SettingsError("reading the config file needs Python 3.11 or newer")
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            raise SettingsError(f"the config file {path} is not valid TOML") from None
        values.update({k: data[k] for k in values if k in data})
    for key in values:
        raw = env.get(ENV_PREFIX + key.upper())
        if raw is not None:
            handed[ENV_PREFIX + key.upper()] = raw
            try:
                values[key] = int(raw) if key == "port" else raw
            except ValueError:
                raise SettingsError(f"{ENV_PREFIX}PORT is not a number") from None
    port = values["port"]
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535 \
            or not isinstance(values["host"], str) or not values["host"] or not isinstance(values["state_dir"], str):
        raise SettingsError("host, port or state_dir of the server's settings has a value the server does not take")
    # A state_dir that is not a full path is read from the folder of the config file (server.py,
    # state_dir_of(), holds the same rule). "state_named": the settings name a state folder; the server that
    # is started is then told which one (--expect-state) and does not start with another.
    values["state_named"] = bool(values["state_dir"])
    if values["state_dir"]:
        named = Path(values["state_dir"]).expanduser()
        values["state_dir"] = os.path.abspath(named if named.is_absolute() else path.parent / named)
    else:
        values["state_dir"] = str(home)
    values["config"] = str(path) if explicit else ""
    values["env"] = handed
    return values


def resolve(ns, env=None) -> None:
    """Fill ns.host, ns.port and ns.state_dir from the settings of the server. A --host or --port that says
    something else than those settings is an error: the keeper would watch one port and start a server on
    another."""
    s = server_settings(ns.config, env)
    for key in ("host", "port"):
        given = getattr(ns, key)
        if given is not None and given != s[key]:
            raise SettingsError(f"--{key} {given} was given, but the server will read {key} = {s[key]} from its "
                                f"settings (config file and {ENV_PREFIX}* variables). Change the settings of the "
                                f"server, or leave --{key} out")
        setattr(ns, key, s[key])
    if not ns.state_dir:
        ns.state_dir = s["state_dir"]
    ns.server_state = s["state_dir"] if s["state_named"] else ""
    ns.config = s["config"]             # a full path from here on: the server is started in another folder
    ns.hand_env = s["env"]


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


def server_argv(python: str, server: str, config: str = "", listen: str = "", state: str = "") -> list:
    """Program and arguments that start the server. `listen` ("host:port") is the address the keeper watches:
    the server gets it as --expect-listen and does not start when its own settings name another one.
    `state` is the state folder the settings name, as a full path (--expect-state, in the same way)."""
    argv = [_plain(python, "the path of python"), _plain(server, "the path of server.py")]
    if config:
        argv += ["--config", _plain(config, "the path of the config file")]
    if listen:
        argv += ["--expect-listen", _plain(listen, "the address")]
    if state:
        argv += ["--expect-state", _plain(state, "the path of the state folder")]
    return argv


def shell_line(argv: list, windows: bool, env=None) -> str:
    """The line that is typed into the new terminal. On Windows the terminal is PowerShell: every word in
    single quotes (a quote inside is doubled), run with the call operator. Elsewhere: a POSIX shell line.
    `env` (name -> value) is set for that line first: the terminal does not have the keeper's environment."""
    env = env or {}
    for name, value in env.items():
        if not name.startswith(ENV_PREFIX) or not name.replace("_", "").isalnum() or not name.isascii():
            raise ValueError("a variable that is not one of the server's")
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError(f"{name} holds a control character")
    if windows:
        for a in [*argv, *env.values()]:
            # A typographic quote ends a PowerShell string like the plain one does.
            if any(c in a for c in "\u2018\u2019\u201a\u201b"):
                raise ValueError("a path holds a typographic quote, which PowerShell reads as a quote")
        sets = "".join(f"$env:{name} = '" + value.replace("'", "''") + "'; " for name, value in env.items())
        return sets + "& " + " ".join("'" + a.replace("'", "''") + "'" for a in argv)
    return shlex.join(["env", *(f"{name}={value}" for name, value in env.items()), *argv] if env else argv)


def start_command(how: str, argv: list, orca: str, worktree: str, windows: bool, env=None) -> list:
    """What is run to start the server: a list (program and arguments), never a shell line of our own.
    how = "orca": `orca terminal create`, so the server runs in a terminal tab inside Orca and can send.
    how = "plain": the server itself, without Orca around it (reading works, sending is off); it is a child
    of the keeper and has the keeper's environment, so `env` is not needed there."""
    if how == "plain":
        return list(argv)
    cmd = [_plain(orca, "the path of orca"), "terminal", "create"]
    if worktree:
        cmd += ["--worktree", _plain(worktree, "the worktree")]
    return cmd + ["--title", TITLE, "--command", shell_line(argv, windows, env), "--json"]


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


def note_file(state: Path, port: int) -> Path:
    """The note of the last start that was tried, one for each port: two keepers that share a state folder
    (two servers on two ports) do not hold each other back."""
    return state / f"autostart-{port}.json"


def tried_recently(state: Path, now: float, wait: float) -> float:
    """Seconds since the last start was tried, when that is less than `wait`; otherwise -1. `state` is the
    note file of the port (note_file())."""
    try:
        at = float(json.loads(state.read_text(encoding="utf-8"))["at"])
    except (OSError, ValueError, KeyError, TypeError):
        return -1
    age = now - at
    return age if 0 <= age < wait else -1


def run(ns, out=print, now=time.time) -> int:
    """One run. Returns 0 when the server listens or a start was made (or would be), 1 when a start failed,
    2 when it cannot be told where the server will listen."""
    try:
        resolve(ns)
    except SettingsError as e:
        out(f"cannot tell which port to look at: {e}. Nothing was done.")
        return 2
    if ns.where:
        out(f"{ns.host}:{ns.port}")
        return 0
    if listening(ns.host, ns.port):
        out(f"up: something listens on {ns.host}:{ns.port}. Nothing was done.")
        return 0
    try:
        argv = server_argv(ns.python, ns.server, ns.config, f"{ns.host}:{ns.port}",
                           getattr(ns, "server_state", ""))
        cmd = start_command(ns.start_in, argv, ns.orca, ns.worktree, os.name == "nt", ns.hand_env)
    except ValueError as e:
        out(f"cannot start: {e}. Nothing was done.")
        return 1
    state = Path(ns.state_dir)
    if ns.dry_run:
        out(f"down: nothing listens on {ns.host}:{ns.port}. A run without --dry-run would start the server with:")
        out("  " + json.dumps(cmd, ensure_ascii=False))
        out("dry run: nothing was started and nothing was written.")
        return 0
    note = note_file(state, ns.port)
    age = tried_recently(note, now(), ns.wait)
    if age >= 0:
        out(f"down: nothing listens on {ns.host}:{ns.port}, but a start was tried {int(age)} s ago. Waiting.")
        return 0
    try:
        state.mkdir(parents=True, exist_ok=True)
        note.write_text(json.dumps({"at": now()}), encoding="utf-8", newline="\n")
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
    ap.add_argument("--host", default=None,
                    help="not needed: the address is read from the settings of the server. When given, it must "
                         "be the host of those settings")
    ap.add_argument("--port", type=int, default=None,
                    help="not needed: the port is read from the settings of the server. When given, it must be "
                         "the port of those settings")
    ap.add_argument("--where", action="store_true",
                    help="print host:port as the settings of the server say it, and do nothing else")
    ap.add_argument("--python", default=sys.executable,
                    help="the Python that has the pinned packages (default: the one that runs this script)")
    ap.add_argument("--server", default=str(HERE.parent / "server.py"), help="path of server.py")
    ap.add_argument("--config", default="",
                    help="the config file of the server; passed on to it as --config, as a full path")
    ap.add_argument("--start-in", choices=("orca", "plain"), default="orca",
                    help="orca (default): in a new terminal tab inside Orca, so the server can send. "
                         "plain: without Orca; the read tools work, sending is off")
    ap.add_argument("--orca", default=default_orca_exe(), help="path of the orca command")
    ap.add_argument("--worktree", default="",
                    help="for --start-in orca: the Orca worktree the tab is made in, as `orca terminal create "
                         "--worktree` takes it (for example path:C:/src/app). Needed when this script does "
                         "not run inside Orca")
    ap.add_argument("--state-dir", default="",
                    help="where autostart-<port>.json and autostart.log are kept (default: the state folder of "
                         "the server, from its settings)")
    ap.add_argument("--wait", type=float, default=WAIT_SEC,
                    help=f"seconds after a start in which no other start is tried (default {WAIT_SEC})")
    ap.add_argument("--dry-run", action="store_true", help="say what would be done; start and write nothing")
    return ap


def parse(argv=None):
    ap = build_parser()
    ns = ap.parse_args(argv)
    if ns.port is not None and not 1 <= ns.port <= 65535:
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
