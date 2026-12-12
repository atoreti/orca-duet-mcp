"""Tests of the files in autostart/: the keeper (keep_running.py), the Windows script that puts it into the
Task Scheduler, and the launchd file for macOS.

Nothing here registers a task, loads a launchd agent or starts the real server. The Windows script is run
for real only with -DryRun (and only on Windows); the launchd file is only parsed.

No test reaches the real Orca or the real home folder, also when the keeper is changed for the worse: every
process a test starts gets a home folder made for the test, a PATH without orca, and a stand-in for the orca
command that only writes down that it was called.
"""
import importlib.util
import json
import os
import plistlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="orca-duet-test-auto-all-")
# (before server.py is imported: it must never read the settings of the person who runs the tests)
for _k in [k for k in os.environ if k.upper().startswith("ORCA_DUET_")]:
    del os.environ[_k]
_EMPTY = Path(_TMP) / "empty.toml"
_EMPTY.write_text("", encoding="utf-8")
os.environ["ORCA_DUET_CONFIG"] = str(_EMPTY)
os.environ["ORCA_DUET_STATE_DIR"] = str(Path(_TMP) / "state")

ROOT = Path(__file__).resolve().parent
AUTO = ROOT / "autostart"
KEEPER = AUTO / "keep_running.py"
PS1 = AUTO / "windows-task.ps1"
PLIST = AUTO / "com.orca-duet-mcp.keep-running.plist"

_spec = importlib.util.spec_from_file_location("keep_running", KEEPER)
keeper = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(keeper)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _Listener:
    """Something that listens on a port of this computer and answers nothing."""

    def __enter__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        return self

    def __exit__(self, *exc):
        self.sock.close()


def child_env(home: Path) -> dict:
    """The environment of a process a test starts: a home folder of the test, no ORCA_* variable, and a PATH
    on which there is no orca (the folder of this Python, and the system folder on Windows)."""
    keep = {k: v for k, v in os.environ.items() if not k.upper().startswith("ORCA")
            and k.upper() not in ("PATH", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "HOMEDRIVE", "HOMEPATH")}
    path = [str(Path(sys.executable).parent)]
    if os.name == "nt":
        root = os.environ.get("SystemRoot", r"C:\Windows")
        path += [str(Path(root) / "System32"), str(Path(root) / "System32" / "WindowsPowerShell" / "v1.0")]
    else:
        path += ["/usr/bin", "/bin"]
    home.mkdir(parents=True, exist_ok=True)
    return {**keep, "PATH": os.pathsep.join(path), "HOME": str(home), "USERPROFILE": str(home),
            "LOCALAPPDATA": str(home / "local"), "APPDATA": str(home / "roaming")}


class KeeperTest(unittest.TestCase):
    def setUp(self):
        self.state = Path(tempfile.mkdtemp(prefix="orca-duet-test-auto-"))
        self.addCleanup(shutil.rmtree, self.state, True)
        self.said = []
        self.clock = [1000.0]
        # the settings of the server are looked for in a home folder of the test, never in the real one
        self.home = self.state / "home"
        self.home.mkdir()
        for m in (mock.patch.object(Path, "home", return_value=self.home),
                  mock.patch.dict(os.environ, {k: v for k, v in os.environ.items()
                                               if not k.upper().startswith("ORCA")}, clear=True)):
            m.start()
            self.addCleanup(m.stop)

    def config(self, port, more=""):
        path = self.state / f"config-{port}.toml"
        path.write_text(f"port = {port}\n{more}", encoding="utf-8", newline="\n")
        return str(path)

    def ns(self, port, *more):
        """A run for a server whose config file names `port` (the keeper reads it from there)."""
        return keeper.parse(["--config", self.config(port), "--state-dir", str(self.state / "st"), "--python", "PY",
                             "--server", "SERVER.py", "--orca", "ORCA", *more])

    def run_keeper(self, ns):
        return keeper.run(ns, out=self.said.append, now=lambda: self.clock[0])

    def files(self):
        return sorted(p.name for p in (self.state / "st").iterdir()) if (self.state / "st").exists() else []

    def test_a_port_that_answers_starts_nothing_and_writes_nothing(self):
        with _Listener() as up, mock.patch("subprocess.run") as run, mock.patch("subprocess.Popen") as popen:
            self.assertEqual(self.run_keeper(self.ns(up.port)), 0)
        run.assert_not_called()
        popen.assert_not_called()
        self.assertEqual(self.files(), [])
        self.assertEqual(self.said, [f"up: something listens on 127.0.0.1:{up.port}. Nothing was done."])

    def test_a_silent_port_asks_orca_for_one_terminal_tab(self):
        port = _free_port()
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)) as run, \
                mock.patch("subprocess.Popen") as popen:
            self.assertEqual(self.run_keeper(self.ns(port, "--worktree", "path:C:/src/app")), 0)
        popen.assert_not_called()
        run.assert_called_once()
        cmd = run.call_args.args[0]
        cfg = self.config(port)
        line = (f"& 'PY' 'SERVER.py' '--config' '{cfg}' '--expect-listen' '127.0.0.1:{port}'" if os.name == "nt"
                else f"PY SERVER.py --config {cfg} --expect-listen 127.0.0.1:{port}")
        self.assertEqual(cmd, ["ORCA", "terminal", "create", "--worktree", "path:C:/src/app", "--title",
                               "orca-duet-mcp", "--command", line, "--json"])
        self.assertNotIn("shell", run.call_args.kwargs)             # a list, never a shell line of our own
        self.assertEqual(self.files(), [f"autostart-{port}.json", "autostart.log"])
        self.assertIn("asked Orca for a terminal tab",
                      (self.state / "st" / "autostart.log").read_text(encoding="utf-8"))

    def test_after_a_start_no_other_start_is_tried_until_the_wait_is_over(self):
        port = _free_port()
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)) as run:
            self.run_keeper(self.ns(port))
            self.clock[0] += keeper.WAIT_SEC - 1
            self.assertEqual(self.run_keeper(self.ns(port)), 0)
            self.assertEqual(run.call_count, 1)
            self.assertIn("a start was tried 179 s ago. Waiting.", self.said[-1])
            self.clock[0] += 1
            self.run_keeper(self.ns(port))
            self.assertEqual(run.call_count, 2)

    def test_a_note_of_a_start_from_the_future_or_broken_does_not_block(self):
        port = _free_port()
        for text in ('{"at": 99999999999}', "{", '{"at": "x"}', "[]"):
            with self.subTest(text):
                (self.state / "st").mkdir(exist_ok=True)
                (self.state / "st" / f"autostart-{port}.json").write_text(text, encoding="utf-8")
                with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)) as run:
                    self.run_keeper(self.ns(port))
                run.assert_called_once()

    def test_dry_run_starts_nothing_and_writes_nothing(self):
        port = _free_port()
        with mock.patch("subprocess.run") as run, mock.patch("subprocess.Popen") as popen:
            self.assertEqual(self.run_keeper(self.ns(port, "--dry-run")), 0)
        run.assert_not_called()
        popen.assert_not_called()
        self.assertEqual(self.files(), [])
        self.assertEqual(self.said[-1], "dry run: nothing was started and nothing was written.")
        self.assertEqual(json.loads(self.said[1])[:3], ["ORCA", "terminal", "create"])

    def test_a_start_that_fails_is_said_and_logged(self):
        port = _free_port()
        for result in (mock.Mock(returncode=1), FileNotFoundError("no orca"), subprocess.TimeoutExpired("orca", 60)):
            with self.subTest(str(result)[:20]):
                (self.state / "st" / f"autostart-{port}.json").unlink(missing_ok=True)
                side = {"side_effect": result} if isinstance(result, BaseException) else {"return_value": result}
                with mock.patch("subprocess.run", **side):
                    self.assertEqual(self.run_keeper(self.ns(port)), 1)
                self.assertTrue(self.said[-1].startswith("start failed: "))
        self.assertEqual((self.state / "st" / "autostart.log").read_text(encoding="utf-8").count("start failed"), 3)

    def test_plain_starts_the_server_itself_without_orca(self):
        port = _free_port()
        with mock.patch("subprocess.run") as run, mock.patch("subprocess.Popen") as popen:
            self.assertEqual(self.run_keeper(self.ns(port, "--start-in", "plain")), 0)
        run.assert_not_called()
        self.assertEqual(popen.call_args.args[0], ["PY", "SERVER.py", "--config", self.config(port),
                                                   "--expect-listen", f"127.0.0.1:{port}"])
        self.assertNotIn("shell", popen.call_args.kwargs)

    def test_the_line_typed_into_the_terminal_keeps_every_path_one_word(self):
        argv = ["C:/Program Files/py thon.exe", "D:/it's here/server.py", "--config", "a;b & c $(x) `y`.toml"]
        self.assertEqual(keeper.shell_line(argv, windows=True),
                         "& 'C:/Program Files/py thon.exe' 'D:/it''s here/server.py' '--config' "
                         "'a;b & c $(x) `y`.toml'")
        import shlex
        self.assertEqual(shlex.split(keeper.shell_line(argv, windows=False)), argv)
        with self.assertRaises(ValueError):
            keeper.shell_line(["a\u2019b"], windows=True)

    def test_a_config_named_by_a_relative_path_is_handed_over_as_a_full_path(self):
        """The terminal tab the server is started in has another folder than the keeper: a relative path
        would name another file there (or none)."""
        port = _free_port()
        folder = self.state / "here"
        folder.mkdir()
        (folder / "my.toml").write_text(f"port = {port}\n", encoding="utf-8", newline="\n")
        back = os.getcwd()
        os.chdir(folder)
        self.addCleanup(os.chdir, back)
        for how in ("--config", "ORCA_DUET_CONFIG"):
            with self.subTest(how=how):
                args = ["--state-dir", str(self.state / "st"), "--python", "PY", "--server", "SERVER.py",
                        "--orca", "ORCA", "--dry-run"]
                env = {}
                if how == "--config":
                    args += ["--config", "my.toml"]
                else:
                    env = {"ORCA_DUET_CONFIG": os.path.join(".", "my.toml")}
                del self.said[:]
                with mock.patch.dict(os.environ, env):
                    self.assertEqual(self.run_keeper(keeper.parse(args)), 0)
                cmd = json.loads(self.said[1])
                line = cmd[cmd.index("--command") + 1]
                full = str(folder / "my.toml")
                self.assertTrue(os.path.isabs(full))
                self.assertIn(f"'--config' '{full}'" if os.name == "nt" else f"--config {full}", line)
                self.assertNotIn("'my.toml'", line)
                self.assertIn(f"127.0.0.1:{port}", line)

    def test_what_only_the_environment_of_the_keeper_says_is_handed_to_the_server(self):
        port = _free_port()
        folder = self.state / "state of the server"
        env = {"ORCA_DUET_PORT": str(port), "ORCA_DUET_HOST": "127.0.0.1", "ORCA_DUET_STATE_DIR": str(folder),
               "ORCA_DUET_ORCHESTRATOR": "not handed over"}
        args = ["--python", "PY", "--server", "SERVER.py", "--orca", "ORCA", "--dry-run"]
        with mock.patch.dict(os.environ, env):
            self.assertEqual(self.run_keeper(keeper.parse(args)), 0)
        cmd = json.loads(self.said[1])
        line = cmd[cmd.index("--command") + 1]
        self.assertEqual(line, keeper.shell_line(["PY", "SERVER.py", "--expect-listen", f"127.0.0.1:{port}"],
                                                 os.name == "nt",
                                                 {"ORCA_DUET_HOST": "127.0.0.1", "ORCA_DUET_PORT": str(port),
                                                  "ORCA_DUET_STATE_DIR": str(folder)}))
        self.assertNotIn("ORCHESTRATOR", line)
        # the two forms of the line
        env = {"ORCA_DUET_PORT": "8200", "ORCA_DUET_STATE_DIR": "C:/it's here/st $(x)"}
        self.assertEqual(keeper.shell_line(["py", "s.py"], True, env),
                         "$env:ORCA_DUET_PORT = '8200'; $env:ORCA_DUET_STATE_DIR = 'C:/it''s here/st $(x)'; "
                         "& 'py' 's.py'")
        import shlex
        self.assertEqual(shlex.split(keeper.shell_line(["py", "s.py"], False, env)),
                         ["env", "ORCA_DUET_PORT=8200", "ORCA_DUET_STATE_DIR=C:/it's here/st $(x)", "py", "s.py"])
        for bad in ({"PATH": "x"}, {"ORCA_DUET_PORT": "1\n2"}, {"ORCA_DUET_X; rm": "1"}, {"ORCA_DUET_HOST": "a\u2019b"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                keeper.shell_line(["py"], True, bad)
        # without Orca the server is a child of the keeper: the plain words, and its environment as it is
        self.assertEqual(keeper.start_command("plain", ["py", "s.py"], "ORCA", "", True, env), ["py", "s.py"])

    def test_a_server_that_would_listen_somewhere_else_than_its_keeper_watches_does_not_start(self):
        """The started side checks it too: server.py with --expect-listen and settings that name another
        address ends with an error before anything is opened."""
        port, other = _free_port(), _free_port()
        cfg = self.state / "srv.toml"
        cfg.write_text(f"port = {port}\nstate_dir = \"{(self.state / 'srvstate').as_posix()}\"\n",
                       encoding="utf-8", newline="\n")
        env = child_env(self.state / "home2")
        r = subprocess.run([sys.executable, str(AUTO.parent / "server.py"), "--config", str(cfg),
                            "--expect-listen", f"127.0.0.1:{other}"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, env=env)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("Not started: the keeper that started this server watches", r.stderr)
        self.assertIn(f"name 127.0.0.1:{port}", r.stderr)
        self.assertFalse(keeper.listening("127.0.0.1", port, 0.2))
        self.assertFalse((self.state / "srvstate").exists())           # nothing was written either
        # the same address: that check passes (--check reads only and ends; the server is not started here)
        r = subprocess.run([sys.executable, str(AUTO.parent / "server.py"), "--config", str(cfg),
                            "--expect-listen", f"127.0.0.1:{port}", "--show-config"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_path_with_a_control_character_starts_nothing(self):
        port = _free_port()
        with mock.patch("subprocess.run") as run:
            self.assertEqual(self.run_keeper(self.ns(port, "--python", "a\nb")), 1)
        run.assert_not_called()
        self.assertEqual(self.files(), [])

    # ---- one port for the keeper and the server it starts

    def test_the_keeper_looks_where_the_server_of_these_settings_listens(self):
        """The keeper and server.py read the same settings and must come to the same address: every case is
        put to both (server.load_config is the product's own code)."""
        import server
        folder = self.state / "elsewhere"
        files = {"none": None, "empty": "", "port": "port = 8123\n", "all": f'host = "127.0.0.2"\nport = 8124\n'
                 f'state_dir = "{folder.as_posix()}"\n', "other keys": 'orchestrator = "X"\nsend_limit_per_hour = 3\n'}
        envs = ({}, {"ORCA_DUET_PORT": "8200"}, {"ORCA_DUET_HOST": "127.0.0.3", "ORCA_DUET_STATE_DIR": str(folder)},
                {"ORCA_DUET_STATE_DIR": ""})
        seen = set()
        for name, text in files.items():
            for env in envs:
                for how in ("--config", "ORCA_DUET_CONFIG", "the default place"):
                    path, env2, arg = self.state / f"s-{name}.toml", dict(env), ""
                    if how == "the default place":
                        path = self.home / ".config" / "orca-duet-mcp" / "config.toml"
                        path.parent.mkdir(parents=True, exist_ok=True)
                    path.unlink(missing_ok=True)
                    if text is None and how != "the default place":
                        continue                    # (a named file that is not there: both refuse, see below)
                    if text is not None:
                        path.write_text(text, encoding="utf-8", newline="\n")
                    if how == "--config":
                        arg = str(path)
                    elif how == "ORCA_DUET_CONFIG":
                        env2["ORCA_DUET_CONFIG"] = str(path)
                    with self.subTest(file=name, env=sorted(env), how=how):
                        want = server.load_config(arg or None, env=env2)
                        got = keeper.server_settings(arg, env2)
                        self.assertEqual((got["host"], got["port"], Path(got["state_dir"])),
                                         (want.host, want.port, want.state_path))
                        seen.add((got["host"], got["port"]))
                    path.unlink(missing_ok=True)
        self.assertEqual(seen, {("127.0.0.1", 8791), ("127.0.0.1", 8123), ("127.0.0.2", 8124), ("127.0.0.1", 8200), ("127.0.0.2", 8200),
                                ("127.0.0.3", 8791), ("127.0.0.3", 8123), ("127.0.0.3", 8124)})

    def test_settings_the_server_would_not_start_with_start_nothing(self):
        import server
        bad = {"not toml": "port = = 1\n", "a port that is no port": "port = 70000\n", "a word": 'port = "x"\n',
               "true": "port = true\n", "no host": 'host = ""\n'}
        for name, text in bad.items():
            path = self.state / "bad.toml"
            path.write_text(text, encoding="utf-8", newline="\n")
            with self.subTest(name), mock.patch("subprocess.run") as run, mock.patch("subprocess.Popen") as popen:
                if name != "no host":               # (the server takes any text for host and fails when it listens)
                    with self.assertRaises(server.ConfigError):
                        server.load_config(str(path), env={}).validate()
                ns = keeper.parse(["--config", str(path), "--state-dir", str(self.state / "st"), "--orca", "ORCA"])
                self.assertEqual(self.run_keeper(ns), 2)
                self.assertTrue(self.said[-1].startswith("cannot tell which port to look at: "), self.said[-1])
                self.assertTrue(self.said[-1].endswith("Nothing was done."))
                run.assert_not_called()
                popen.assert_not_called()
        for env in ({"ORCA_DUET_PORT": "eighty"}, {"ORCA_DUET_PORT": ""}, {"ORCA_DUET_CONFIG": str(self.state / "no.toml")}):
            with self.subTest(env=env), self.assertRaises(keeper.SettingsError):
                keeper.server_settings("", env)
            with self.assertRaises(server.ConfigError):
                server.load_config(env=env).validate()
        with self.assertRaises(keeper.SettingsError):
            keeper.server_settings(str(self.state / "no-such.toml"), {})
        self.assertEqual(self.files(), [])

    def test_a_port_given_to_the_keeper_that_is_not_the_port_of_the_server_starts_nothing(self):
        """`--port 8792` for a server whose settings say 8791 would start that server again and again and
        never see it: the keeper says so and does nothing."""
        port, other = _free_port(), _free_port()
        for more in (["--port", str(other)], ["--host", "127.0.0.9"], ["--port", str(other), "--dry-run"],
                     ["--port", str(other), "--where"]):
            with self.subTest(more), mock.patch("subprocess.run") as run, mock.patch("subprocess.Popen") as popen:
                self.assertEqual(self.run_keeper(self.ns(port, *more)), 2)
                self.assertIn("but the server will read", self.said[-1])
                self.assertTrue(self.said[-1].endswith("Nothing was done."))
                run.assert_not_called()
                popen.assert_not_called()
        self.assertEqual(self.files(), [])
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)) as run:     # the same port: fine
            self.assertEqual(self.run_keeper(self.ns(port, "--port", str(port), "--host", "127.0.0.1")), 0)
        run.assert_called_once()

    def test_where_prints_the_address_and_does_nothing(self):
        port = _free_port()
        with mock.patch("subprocess.run") as run, mock.patch("subprocess.Popen") as popen:
            self.assertEqual(self.run_keeper(self.ns(port, "--where")), 0)
        self.assertEqual(self.said, [f"127.0.0.1:{port}"])
        run.assert_not_called()
        popen.assert_not_called()
        self.assertEqual(self.files(), [])

    def test_two_ports_in_one_state_folder_do_not_hold_each_other_back(self):
        a, b = _free_port(), _free_port()
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)) as run:
            self.run_keeper(self.ns(a))
            self.run_keeper(self.ns(b))                         # right after: its own note, so it starts too
            self.run_keeper(self.ns(a))                         # ... and the first one waits for its own
        self.assertEqual(run.call_count, 2)
        self.assertEqual(self.files(), sorted([f"autostart-{a}.json", f"autostart-{b}.json", "autostart.log"]))

    def test_the_defaults_come_from_the_settings_of_the_server(self):
        ns = keeper.parse([])
        self.assertEqual((ns.host, ns.port, ns.state_dir, ns.start_in, ns.dry_run), (None, None, "", "orca", False))
        self.assertEqual(Path(ns.server), ROOT / "server.py")
        keeper.resolve(ns, {})                                  # no config file in the home of the test
        self.assertEqual((ns.host, ns.port, Path(ns.state_dir)),
                         ("127.0.0.1", 8791, self.home / ".config" / "orca-duet-mcp"))

    def test_it_needs_nothing_but_what_comes_with_python(self):
        text = KEEPER.read_text(encoding="utf-8")
        names = set(re.findall(r"^[ ]*(?:import|from) ([a-z_]+)", text, re.M))
        self.assertEqual(names, {"argparse", "json", "os", "shlex", "shutil", "socket", "subprocess", "sys",
                                 "time", "pathlib", "tomllib"})

    def test_the_script_itself_runs_and_starts_a_stand_in_when_the_port_is_silent(self):
        """The real file, unchanged, as the scheduler would run it: first against a silent port, with a
        stand-in for the server that reads its port from the config file the way the server does; then again
        while the stand-in listens. The port is named in the config file only."""
        port = _free_port()
        work = self.state / "work"
        work.mkdir()
        stand_in = work / "stand_in.py"
        stand_in.write_text(
            "import socket, sys, time, tomllib\n"
            "assert sys.argv[1] == '--config', sys.argv\n"
            "port = tomllib.loads(open(sys.argv[2], encoding='utf-8').read())['port']\n"
            "s = socket.socket()\ns.bind(('127.0.0.1', port))\ns.listen(5)\ntime.sleep(20)\n",
            encoding="utf-8", newline="\n")
        # The stand-in for orca: `<python> terminal create ...` runs the file "terminal" of the working folder.
        called = work / "orca-was-called.txt"
        (work / "terminal").write_text(
            f"import sys\nopen({str(called)!r}, 'a', encoding='utf-8').write(' '.join(sys.argv) + '\\n')\nsys.exit(3)\n",
            encoding="utf-8", newline="\n")
        base = [sys.executable, str(KEEPER), "--config", self.config(port), "--start-in", "plain",
                "--server", str(stand_in), "--orca", sys.executable]
        env = child_env(self.state / "child-home")
        first = subprocess.run(base, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, env=env, cwd=str(work))
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertIn(f"down: nothing listened on 127.0.0.1:{port}; started without Orca", first.stdout)
        for _ in range(100):
            if keeper.listening("127.0.0.1", port, 0.2):
                break
            time.sleep(0.1)
        else:
            self.fail("the stand-in did not start to listen")
        again = subprocess.run(base, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, env=env, cwd=str(work))
        self.assertEqual(again.returncode, 0)
        self.assertIn(f"up: something listens on 127.0.0.1:{port}. Nothing was done.", again.stdout)
        self.assertFalse(called.exists())                       # a plain start asks orca for nothing
        # the state of the keeper went to the home folder of the child, not to the real one
        self.assertEqual(sorted(p.name for p in (self.state / "child-home" / ".config" / "orca-duet-mcp").iterdir()),
                         [f"autostart-{port}.json", "autostart.log"])
        # the stand-in ends by itself after 20 seconds; nothing else was started

    def test_a_start_through_orca_reaches_only_the_stand_in_of_the_test(self):
        """The same real file with --start-in orca: the orca it runs is the stand-in, and the process could
        not find another one (no orca on its PATH, a home folder of its own)."""
        port = _free_port()
        work = self.state / "work"
        work.mkdir()
        called = work / "orca-was-called.txt"
        (work / "terminal").write_text(
            f"import json, sys\nopen({str(called)!r}, 'a', encoding='utf-8').write(json.dumps(sys.argv[1:]) + '\\n')\n",
            encoding="utf-8", newline="\n")
        env = child_env(self.state / "child-home")
        base = [sys.executable, str(KEEPER), "--config", self.config(port), "--server", "SERVER.py", "--python", "PY"]
        r = subprocess.run([*base, "--orca", sys.executable], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, env=env,
                           cwd=str(work))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        (line,) = called.read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(line)[:3], ["create", "--title", "orca-duet-mcp"])
        # without --orca the process finds no orca at all: the start fails, and nothing of this computer ran
        (self.state / "child-home" / ".config" / "orca-duet-mcp" / f"autostart-{port}.json").unlink()
        r = subprocess.run(base, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, env=env, cwd=str(work))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("start failed: ", r.stdout)
        self.assertEqual(len(called.read_text(encoding="utf-8").splitlines()), 1)
        self.assertIsNone(shutil.which("orca", path=env["PATH"]))


class WindowsTaskScriptTest(unittest.TestCase):
    def setUp(self):
        self.text = PS1.read_text(encoding="utf-8")

    def test_it_is_plain_ascii(self):
        PS1.read_bytes().decode("ascii")

    def test_the_only_register_call_comes_after_the_exit_of_a_run_without_install(self):
        self.assertEqual(self.text.count("Register-ScheduledTask "), 1)
        guard = self.text.index("if ($DryRun -or -not $Install) {")
        ends = self.text.index("exit 0", guard)
        self.assertLess(ends, self.text.index("Register-ScheduledTask "))
        # and the only removal is inside the -Uninstall branch, after its own dry-run exit
        self.assertEqual(self.text.count("Unregister-ScheduledTask "), 1)
        branch = self.text.index("if ($Uninstall) {")
        self.assertLess(self.text.index("exit 0", self.text.index("if ($DryRun) {", branch)),
                        self.text.index("Unregister-ScheduledTask "))

    def test_it_asks_for_no_administrator_rights_and_touches_nothing_else(self):
        self.assertIn("-RunLevel Limited", self.text)
        for word in ("Highest", "Start-Process", "Invoke-Expression", "iex ", "Set-ExecutionPolicy", "schtasks",
                     "Stop-Process", "Remove-Item", "tailscale", "8792"):
            self.assertNotIn(word, self.text)

    def test_the_task_has_a_folder_and_a_name_of_its_own_that_cannot_be_given(self):
        """-Uninstall can only reach \orca-duet-mcp\keep-running-<port>: there is no parameter that names
        another task, and a task is removed only when it runs this keeper."""
        self.assertIn('$TaskPath = "\\orca-duet-mcp\\"', self.text)
        self.assertIn('$TaskName = "keep-running-$watched"', self.text)
        params = self.text[self.text.index("param("):self.text.index('$ErrorActionPreference')]
        self.assertEqual(re.findall(r"\$([A-Za-z]+)(?: = [^,\n]+)?,?\n", params),
                         ["Install", "Uninstall", "DryRun", "Port", "Python", "Config", "Worktree", "StartIn"])
        removal = self.text.index("Unregister-ScheduledTask ")
        check = self.text.index("if (-not $mine) {")
        self.assertLess(check, removal)
        self.assertLess(self.text.index("exit 1", check), removal)
        self.assertIn("-TaskPath $TaskPath -TaskName $TaskName", self.text[removal:removal + 120])

    def _shell(self):
        shell = shutil.which("powershell") or shutil.which("pwsh")
        if not shell:
            self.skipTest("no PowerShell found")
        return shell

    def _run(self, *more, port=None, config=True, python=sys.executable):
        """The script as a person would run it, in a process that has a home folder of the test. The port is
        named in a config file of the test (never the one of the person who runs the tests)."""
        tmp = Path(tempfile.mkdtemp(prefix="orca-duet-test-ps1-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.port = port or _free_port()
        if not getattr(self, "_made", None):
            self._made = []
            self.addCleanup(self._leave_no_task)
        self._made.append((self.port, str(tmp)))
        cfg = tmp / "config.toml"
        cfg.write_text(f"port = {self.port}\n", encoding="utf-8", newline="\n")
        self.cfg = str(cfg)
        args = [self._shell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(PS1), *more,
                "-Python", python]
        if config:
            args += ["-Config", self.cfg]
        return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=120, env=child_env(tmp / "home"), cwd=str(tmp))

    def _leave_no_task(self):
        """No test registers a task. Should a changed script do it all the same, the task is taken out again
        here (only one that names the folder of this very test) and the test fails: a task left behind would
        run every minute on the computer of the person who runs the tests."""
        if os.name != "nt":
            return
        checks = "; ".join(
            f"$t = Get-ScheduledTask -TaskPath '\\orca-duet-mcp\\' -TaskName 'keep-running-{port}' "
            f"-ErrorAction SilentlyContinue; if ($t -and ([string]$t.Actions[0].Arguments).Contains('{folder}')) "
            f"{{ Unregister-ScheduledTask -TaskPath '\\orca-duet-mcp\\' -TaskName 'keep-running-{port}' "
            f"-Confirm:$false; 'REMOVED keep-running-{port}' }}" for port, folder in self._made) + "; exit 0"
        r = subprocess.run([self._shell(), "-NoProfile", "-Command", checks], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=120)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, ""), r.stdout + r.stderr)

    def _tasks(self):
        r = subprocess.run([self._shell(), "-NoProfile", "-Command",
                            "(Get-ScheduledTask -TaskPath '\\orca-duet-mcp\\' -ErrorAction SilentlyContinue | "
                            "ForEach-Object { $_.TaskName }) -join ','"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    @unittest.skipUnless(os.name == "nt", "the Task Scheduler is a part of Windows")
    def test_a_real_dry_run_registers_nothing_and_says_so(self):
        before = self._tasks()
        r = self._run("-Uninstall", "-DryRun")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("There is no such task. Nothing was changed.", r.stdout)
        for more in (["-DryRun"], [], ["-Install", "-DryRun"]):
            with self.subTest(more):
                r = self._run(*more, "-Worktree", "path:C:/src/my app")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("Nothing was registered.", r.stdout)
                self.assertIn(f"Task      : \\orca-duet-mcp\\keep-running-{self.port}\n", r.stdout)
                self.assertIn(f"Looks at  : 127.0.0.1:{self.port} (from the settings of the server)", r.stdout)
                self.assertNotIn("--port", r.stdout)            # the keeper reads it; the task does not name it
                self.assertIn(f'--config "{self.cfg}"', r.stdout)
                self.assertIn('--worktree "path:C:/src/my app"', r.stdout)
                self.assertNotIn("Registered.", r.stdout)
                self.assertNotIn(f"keep-running-{self.port}", self._tasks())
        self.assertEqual(self._tasks(), before)

    @unittest.skipUnless(os.name == "nt", "the Task Scheduler is a part of Windows")
    def test_a_port_that_is_not_the_port_of_the_server_registers_nothing(self):
        before = self._tasks()
        other = _free_port()
        for more in (["-Install"], []):
            with self.subTest(more):
                r = self._run(*more, "-Port", str(other))
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("but the server will read", r.stdout)
                self.assertIn("The port could not be settled. Nothing was changed.", r.stdout)
                self.assertNotIn("Task      :", r.stdout)
        self.assertEqual(self._tasks(), before)
        r = self._run("-Port", "0")                              # not given
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        port = _free_port()
        r = self._run("-Port", str(port), port=port)             # the same port: fine
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"keep-running-{port}\n", r.stdout)

    @unittest.skipUnless(os.name == "nt", "the Task Scheduler is a part of Windows")
    def test_removing_a_task_that_is_not_there_changes_nothing(self):
        before = self._tasks()
        for more in ([], ["-Port", str(_free_port())], ["-DryRun"]):
            with self.subTest(more):
                r = self._run("-Uninstall", *more)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("There is no such task. Nothing was changed.", r.stdout)
        self.assertEqual(self._tasks(), before)

    @unittest.skipUnless(os.name == "nt", "the Task Scheduler is a part of Windows")
    def test_uninstall_does_not_need_the_settings_of_the_server(self):
        """The config file the task was made with may be gone or name another port by now. -Uninstall looks
        at what is registered and never asks the keeper where the server listens."""
        before = self._tasks()
        r = self._run("-Uninstall", "-Config", str(Path(tempfile.gettempdir()) / "orca-duet-no-such-file.toml"),
                      config=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("There is no such task. Nothing was changed.", r.stdout)
        self.assertNotIn("could not be settled", r.stdout)
        r = self._run("-Uninstall", python=str(Path(tempfile.gettempdir()) / "no-such-python.exe"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self._tasks(), before)
        # in the script: the whole -Uninstall branch ends before the keeper is asked
        branch = self.text.index("if ($Uninstall) {")
        asks = self.text.index('$ask = @($keeper, "--where")')
        self.assertLess(branch, self.text.index("Unregister-ScheduledTask "))
        self.assertLess(self.text.index("Unregister-ScheduledTask "), asks)
        self.assertEqual(self.text[branch:asks].count("& $Python"), 0)
        self.assertEqual(self.text.count("if ($Uninstall) {"), 1)

    @unittest.skipUnless(os.name == "nt", "a Windows command line")
    def test_a_relative_config_becomes_a_full_path_in_the_task(self):
        r = self._run("-Config", "config.toml", config=False)           # (the test runs the script in that folder)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f'--config "{self.cfg}"', r.stdout)
        self.assertIn(f"keep-running-{self.port}\n", r.stdout)
        r = self._run("-Config", ".\\config.toml", config=False)
        self.assertIn(f'--config "{self.cfg}"', r.stdout)

    @unittest.skipUnless(os.name == "nt", "a Windows command line")
    def test_the_arguments_of_the_task_come_back_as_they_were_given(self):
        """The line the scheduler will run is given to a real program as a Windows command line: every
        value arrives whole, also one that ends in backslashes (which would swallow the closing quote)."""
        for tree in ("path:C:\\src\\my app\\", "path:C:\\src\\my app\\\\", "C:\\a b\\c", "plain", "a\\ b"):
            with self.subTest(tree):
                r = self._run("-Worktree", tree, "-StartIn", "plain")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                (line,) = [x for x in r.stdout.splitlines() if x.startswith("Arguments : ")]
                show = "import json, sys; print(json.dumps(sys.argv[1:]))"
                back = subprocess.run(f'"{sys.executable}" -c "{show}" ' + line[len("Arguments : "):],
                                      capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
                self.assertEqual(back.returncode, 0, back.stderr)
                self.assertEqual(json.loads(back.stdout),
                                 [str(PS1.parent / "keep_running.py"), "--python", sys.executable, "--start-in",
                                  "plain", "--config", self.cfg, "--worktree", tree])
                # ... and the keeper takes exactly these words
                ns = keeper.parse(json.loads(back.stdout)[1:])
                self.assertEqual((ns.worktree, ns.config), (tree, self.cfg))
        r = self._run("-Worktree", 'a"b')
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("Arguments :", r.stdout)

    @unittest.skipUnless(os.name == "nt", "the Task Scheduler is a part of Windows")
    def test_install_and_uninstall_together_change_nothing(self):
        r = self._run("-Install", "-Uninstall")
        self.assertEqual(r.returncode, 2)
        self.assertIn("Nothing was changed.", r.stdout + r.stderr)
        self.assertNotIn("Task      :", r.stdout)


class LaunchdFileTest(unittest.TestCase):
    def test_it_is_a_property_list_that_runs_the_keeper_every_minute(self):
        data = plistlib.loads(PLIST.read_bytes())
        self.assertEqual(data["Label"], PLIST.name[:-len(".plist")])
        self.assertEqual(data["StartInterval"], 60)
        self.assertIs(data["RunAtLoad"], True)
        args = data["ProgramArguments"]
        self.assertTrue(args[1].endswith("/autostart/keep_running.py"))
        # the port is not named here: the keeper reads it from the settings of the server
        self.assertNotIn("--port", args)
        self.assertNotIn("--host", args)
        self.assertNotIn("8791", PLIST.read_text(encoding="utf-8"))
        self.assertNotIn("KeepAlive", data)             # the keeper ends after each look; it is not kept alive
        known = {a.option_strings[0] for a in self._options()}
        self.assertTrue({a for a in args if a.startswith("--")} <= known)

    def _options(self):
        return [a for a in keeper.build_parser()._actions if a.option_strings]

    def test_it_says_that_it_was_not_run_on_a_mac(self):
        self.assertIn("THIS FILE HAS NOT BEEN RUN ON A MAC", PLIST.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
