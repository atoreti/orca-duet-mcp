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


def _real_tmp(prefix=None):
    """A temp folder of the test (a new one when a prefix is given, else the temp folder itself), named by
    its real path. The name the system hands out can be another name of the same folder: on macOS it starts
    with /var, a link to /private/var, and on Windows it can hold a short name (C:\\Users\\RUNNER~1 for
    C:\\Users\\runneradmin). The programs under test give a path back as the system names it: os.getcwd()
    after a chdir gives /private/var, and GetFullPath of Windows PowerShell 5.1 writes the long name. Both
    are the same file, but the tests hold the text of the path against what they gave, so they give the
    real name from the start. What is compared stays the same: the whole path, letter by letter."""
    return Path(tempfile.mkdtemp(prefix=prefix) if prefix else tempfile.gettempdir()).resolve()


_TMP = str(_real_tmp("orca-duet-test-auto-all-"))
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


# A stand-in for every command of the Task Scheduler that windows-task.ps1 calls. Its second line keeps
# PowerShell from loading a module by itself, so in a process that loaded this file the commands of Windows
# for the Task Scheduler do not exist at all: only the functions below do. (Functions with the same names
# would not be enough: when the script calls a command of the real module, PowerShell loads that module,
# and its commands then come before these functions. A test run found that out: it registered a real task.)
# The script, run after this file was loaded, lists, registers and removes "tasks" in a file of the test
# (one JSON object per line) and nowhere else. Every call is written to <file>.log. When <file>.then is
# there, it takes the place of the file right after the first list was read: a task that changes while the
# script looks at it.
FAKE_SCHEDULER = r"""
Import-Module Microsoft.PowerShell.Management, Microsoft.PowerShell.Utility    # (Split-Path, ConvertFrom-Json, ...)
$PSModuleAutoLoadingPreference = "None"
$ErrorActionPreference = "Stop"
$FakeStore = $env:ORCA_DUET_TEST_TASKS
if (-not $FakeStore) { throw "no file for the stand-in of the Task Scheduler" }

function Read-FakeTasks {
    $out = @()
    if (Test-Path -LiteralPath $FakeStore) {
        foreach ($line in [System.IO.File]::ReadAllLines($FakeStore)) {
            if ($line.Trim()) { $out += ($line | ConvertFrom-Json) }
        }
    }
    return ,$out
}

function Write-FakeLog([string]$line) {
    [System.IO.File]::AppendAllText($FakeStore + ".log", $line + "`n")
}

function Get-ScheduledTask {
    param([string]$TaskPath = "", [string]$TaskName = "", $ErrorAction = $null)
    Write-FakeLog "get|$TaskPath|$TaskName"
    $found = @()
    foreach ($t in (Read-FakeTasks)) {
        if ($TaskPath -and ($t.TaskPath -ne $TaskPath)) { continue }
        if ($TaskName -and ($t.TaskName -ne $TaskName)) { continue }
        $found += $t
    }
    $then = $FakeStore + ".then"
    if ((-not $TaskName) -and (Test-Path -LiteralPath $then)) {
        Move-Item -LiteralPath $then -Destination $FakeStore -Force
    }
    foreach ($t in $found) { $t }
}

function New-ScheduledTaskAction {
    param([string]$Execute, [string]$Argument = "", [string]$WorkingDirectory = "")
    [pscustomobject]@{ Execute = $Execute; Arguments = $Argument; WorkingDirectory = $WorkingDirectory }
}

function New-ScheduledTaskTrigger {
    param([switch]$AtLogOn, [string]$User = "", [switch]$Once, $At = $null, $RepetitionInterval = $null)
    [pscustomobject]@{ AtLogOn = [bool]$AtLogOn; Once = [bool]$Once; Every = [string]$RepetitionInterval }
}

function New-ScheduledTaskSettingsSet {
    param($MultipleInstances = $null, [switch]$StartWhenAvailable, [switch]$AllowStartIfOnBatteries,
          [switch]$DontStopIfGoingOnBatteries, $ExecutionTimeLimit = $null)
    [pscustomobject]@{ MultipleInstances = [string]$MultipleInstances }
}

function New-ScheduledTaskPrincipal {
    param([string]$UserId = "", $LogonType = $null, $RunLevel = $null)
    [pscustomobject]@{ UserId = $UserId; LogonType = [string]$LogonType; RunLevel = [string]$RunLevel }
}

function Register-ScheduledTask {
    param([string]$TaskPath, [string]$TaskName, $Action, $Trigger, $Settings, $Principal, [string]$Description = "")
    Write-FakeLog "register|$TaskPath|$TaskName"
    $task = [ordered]@{
        TaskPath = $TaskPath; TaskName = $TaskName; Description = $Description
        Actions = @(@{ Execute = [string]$Action.Execute; Arguments = [string]$Action.Arguments
                       WorkingDirectory = [string]$Action.WorkingDirectory })
        Principal = @{ UserId = ([string]$Principal.UserId -split '\\')[-1] }
        RunLevel = [string]$Principal.RunLevel; LogonType = [string]$Principal.LogonType
        Triggers = @($Trigger | ForEach-Object { if ($_.AtLogOn) { "logon" } else { "every " + $_.Every } })
    }
    [System.IO.File]::AppendAllText($FakeStore, (ConvertTo-Json -InputObject $task -Depth 4 -Compress) + "`n")
}

function Unregister-ScheduledTask {
    param([string]$TaskPath, [string]$TaskName, $Confirm = $null)
    Write-FakeLog "unregister|$TaskPath|$TaskName"
    $keep = @()
    foreach ($line in [System.IO.File]::ReadAllLines($FakeStore)) {
        if (-not $line.Trim()) { continue }
        $t = $line | ConvertFrom-Json
        if (-not (($t.TaskPath -eq $TaskPath) -and ($t.TaskName -eq $TaskName))) { $keep += $line }
    }
    [System.IO.File]::WriteAllLines($FakeStore, [string[]]$keep)
}
"""
PS1_PARAMS = ("Install", "Uninstall", "DryRun", "Port", "Python", "Config", "Worktree", "StartIn")
SCHEDULER_COMMANDS = ("Get-ScheduledTask", "Register-ScheduledTask", "Unregister-ScheduledTask",
                      "New-ScheduledTaskAction", "New-ScheduledTaskTrigger", "New-ScheduledTaskSettingsSet",
                      "New-ScheduledTaskPrincipal")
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
        self.state = _real_tmp("orca-duet-test-auto-")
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
        self.assertEqual(line, keeper.shell_line(["PY", "SERVER.py", "--expect-listen", f"127.0.0.1:{port}",
                                                  "--expect-state", os.path.abspath(folder)],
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

    # ---- one state folder for the keeper and the server it starts

    def in_folder(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        before_it = os.getcwd()
        os.chdir(folder)
        self.addCleanup(os.chdir, before_it)

    def test_a_state_dir_that_is_no_full_path_is_the_same_folder_wherever_the_two_are_started(self):
        """The keeper runs where the task scheduler puts it, the server in a terminal of Orca: a state_dir
        like "state" must be one folder for both. It is read from the folder of the config file."""
        import server
        cfg_folder = self.state / "settings here"
        cfg_folder.mkdir()
        cfg = cfg_folder / "my.toml"
        want = os.path.abspath(cfg_folder / "state")
        cases = (("in the file", 'state_dir = "state"\n', {}),
                 ("in the file, with a dot", 'state_dir = "./state"\n', {}),
                 ("in the environment", "", {"ORCA_DUET_STATE_DIR": "state"}),
                 ("the environment over the file", 'state_dir = "other"\n', {"ORCA_DUET_STATE_DIR": "state"}))
        for name, text, env in cases:
            cfg.write_text(f"port = 8123\n{text}", encoding="utf-8", newline="\n")
            got = []
            for n, how in enumerate(("--config", "ORCA_DUET_CONFIG")):
                self.in_folder(self.state / f"started in {n}")              # two different working folders
                arg, env2 = (str(cfg), dict(env)) if how == "--config" else ("", dict(env, ORCA_DUET_CONFIG=str(cfg)))
                with self.subTest(case=name, how=how):
                    read = keeper.server_settings(arg, env2)
                    loaded = server.load_config(arg or None, env=env2)
                    self.assertEqual((read["state_dir"], str(loaded.state_path), read["state_named"]),
                                     (want, want, True))
                    self.assertEqual(loaded.answered_file, Path(want) / "answered.jsonl")
                    self.assertEqual(loaded.key_file, Path(want) / "key")
                    got.append(read["state_dir"])
            self.assertEqual(len(set(got)), 1, name)
        # a config file named without its folder: the folder it was found in counts, not the one of the state
        self.in_folder(cfg_folder)
        cfg.write_text('state_dir = "state"\n', encoding="utf-8", newline="\n")
        self.assertEqual((keeper.server_settings("my.toml", {})["state_dir"],
                          str(server.load_config("my.toml", env={}).state_path)), (want, want))
        # a full path, and a path from the home folder, stay what they are
        full = self.state / "full"
        for named, where in ((full.as_posix(), os.path.abspath(full)),
                             ("~/st", os.path.abspath(os.path.expanduser("~/st")))):
            cfg.write_text(f'state_dir = "{named}"\n', encoding="utf-8", newline="\n")
            self.assertEqual((keeper.server_settings(str(cfg), {})["state_dir"],
                              str(server.load_config(str(cfg), env={}).state_path)), (where, where))
        # no state_dir at all: the default folder, and nothing for the server to hold against
        cfg.write_text("port = 8123\n", encoding="utf-8", newline="\n")
        read = keeper.server_settings(str(cfg), {})
        self.assertEqual((Path(read["state_dir"]), read["state_named"]),
                         (server.load_config(str(cfg), env={}).state_path, False))

    def test_the_keeper_tells_the_server_which_state_folder_it_read(self):
        port = _free_port()
        cfg = self.state / "named.toml"
        cfg.write_text(f'port = {port}\nstate_dir = "state"\n', encoding="utf-8", newline="\n")
        want = os.path.abspath(self.state / "state")
        ns = keeper.parse(["--config", str(cfg), "--state-dir", str(self.state / "st"), "--python", "PY",
                           "--server", "SERVER.py", "--orca", "ORCA", "--start-in", "plain"])
        with mock.patch("subprocess.run") as run, mock.patch("subprocess.Popen") as popen:
            self.assertEqual(self.run_keeper(ns), 0)
        run.assert_not_called()
        self.assertEqual(popen.call_args.args[0], ["PY", "SERVER.py", "--config", str(cfg), "--expect-listen",
                                                   f"127.0.0.1:{port}", "--expect-state", want])
        self.assertEqual(keeper.server_argv("PY", "S.py", "", "h:1"), ["PY", "S.py", "--expect-listen", "h:1"])
        with self.assertRaises(ValueError):
            keeper.server_argv("PY", "S.py", "", "h:1", "a\nb")

    def test_a_server_that_would_use_another_state_folder_than_its_keeper_read_does_not_start(self):
        port = _free_port()
        cfg = self.state / "srv2.toml"
        cfg.write_text(f'port = {port}\nstate_dir = "srvstate2"\n', encoding="utf-8", newline="\n")
        mine = os.path.abspath(self.state / "srvstate2")
        env = child_env(self.state / "home3")
        (self.state / "cwd3").mkdir()

        def start(*more, **env_more):
            return subprocess.run([sys.executable, str(AUTO.parent / "server.py"), "--config", str(cfg), *more],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                                  env=dict(env, **env_more), cwd=str(self.state / "cwd3"))
        # the environment of the server names another folder than the keeper read from the file
        r = start("--expect-state", mine, ORCA_DUET_STATE_DIR="somewhere else")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("Not started: the keeper that started this server read another state folder", r.stderr)
        self.assertNotIn("somewhere else", r.stderr + r.stdout)
        self.assertFalse(keeper.listening("127.0.0.1", port, 0.2))
        for folder in (mine, self.state / "somewhere else", self.state / "cwd3" / "somewhere else",
                       self.state / "cwd3" / "srvstate2"):
            self.assertFalse(Path(folder).exists(), folder)             # nothing was written anywhere
        # the same folder passes that check, however it is spelled
        import server
        self.assertTrue(server.same_folder(mine, Path(mine)))
        self.assertTrue(server.same_folder(mine + os.sep, mine))
        self.assertFalse(server.same_folder(mine, mine + "x"))
        r = start("--expect-state", mine, "--show-config")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout)["state_dir (in use)"], mine)   # from the folder of the config file, not cwd3

    def test_a_relative_state_dir_of_an_earlier_version_is_not_left_behind_without_a_word(self):
        # (108, 5) Before: the server was started in the folder of the program, with a config file in
        # another folder that says state_dir = "state". Its key and its record of carried answers are in
        # <program folder>/state. Now "state" is read from the folder of the config file.
        import server
        port = _free_port()
        program, settings = self.state / "program", self.state / "settings"
        for folder in (program / "state", settings):
            folder.mkdir(parents=True)
        key = "k" * 64
        (program / "state" / "key").write_text(key, encoding="utf-8", newline="\n")
        ledger = program / "state" / "answered.jsonl"
        ledger.write_text(json.dumps({"at": "2026-12-01T10:00:00+09:00", "step": "made"}) + "\n" + json.dumps(
            {"at": "2026-12-01T10:00:01+09:00", "step": "carried", "key": "e77#1", "bot": "Lead", "item": 7}) + "\n",
            encoding="utf-8", newline="\n")
        (program / "state" / "answered.made").write_text("2026-12-01T10:00:00+09:00\n", encoding="utf-8", newline="\n")
        cfg = settings / "config.toml"
        cfg.write_text(f'port = {port}\nstate_dir = "state"\n', encoding="utf-8", newline="\n")
        env = child_env(self.state / "home5")

        def start(*more, cwd=program):
            return subprocess.run([sys.executable, str(AUTO.parent / "server.py"), "--config", str(cfg), *more],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                                  env=env, cwd=str(cwd))
        # started as before: it does not start, makes nothing, and names the folder to write
        for more in ([], ["--new-key"]):
            r = start(*more)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("Not started: state_dir is not a full path", r.stderr)
            self.assertIn(f'state_dir = "{(program / "state").as_posix()}"', r.stderr)
            self.assertIn("Nothing was made and nothing was moved.", r.stderr)
            self.assertNotIn(key, r.stdout + r.stderr)
        r = start("--check")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("state folder: state_dir is not a full path", r.stdout)
        self.assertFalse((settings / "state").exists())                 # no new key, no new record
        self.assertFalse(keeper.listening("127.0.0.1", port, 0.2))
        self.assertEqual((program / "state" / "key").read_text(encoding="utf-8"), key)
        # the way the upgrade notes say: the full path of the old folder; the key and the record stay
        cfg.write_text(f'port = {port}\nstate_dir = "{(program / "state").as_posix()}"\n', encoding="utf-8",
                       newline="\n")
        r = start("--show-config")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(server.same_folder(json.loads(r.stdout)["state_dir (in use)"], program / "state"))
        r = start("--check")
        self.assertNotIn("state folder:", r.stdout)
        self.assertIn("key file:", r.stdout)
        self.assertIn("exists", [x for x in r.stdout.splitlines() if "key file:" in x][0])
        before = server.CFG
        self.addCleanup(server.configure, before)
        server.configure(server.load_config(str(cfg)))
        self.assertEqual(server.ensure_key(), key)                      # the same key
        self.assertEqual(server.state_moved_problem(str(program)), "")
        taken = server.Answered()
        self.assertEqual([c["key"] for c in taken.carried()], ["e77#1"])   # the question that was answered
        with self.assertRaises(server.Refused):
            taken.take("e77#1", "Lead", 7)                              # is not answered a second time
        self.assertEqual(len(ledger.read_text(encoding="utf-8").splitlines()), 2)
        # nothing to say when the two folders are the same, when both hold a key, and for a full path
        cfg.write_text(f'port = {port}\nstate_dir = "state"\n', encoding="utf-8", newline="\n")
        server.configure(server.load_config(str(cfg)))
        self.assertEqual(server.state_moved_problem(str(settings)), "")
        self.assertIn("state_dir is not a full path", server.state_moved_problem(str(program)))
        (settings / "state").mkdir()
        (settings / "state" / "key").write_text("n" * 64, encoding="utf-8", newline="\n")
        self.assertEqual(server.state_moved_problem(str(program)), "")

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
        # A start that must fail names an orca that is not there. It is never left to the keeper to look for
        # one (on another computer an orca may be in a folder of the PATH above, or under the home folder):
        # here an orca that could be found is even put on the PATH, and it must not be the one that runs.
        (self.state / "child-home" / ".config" / "orca-duet-mcp" / f"autostart-{port}.json").unlink()
        found_dir = self.state / "a-folder-with-an-orca"
        found_dir.mkdir()
        found = found_dir / "this-orca-ran.txt"
        if os.name == "nt":
            (found_dir / "orca.cmd").write_text(f'@echo ran>> "{found}"\r\n', encoding="utf-8", newline="")
        else:
            script = found_dir / "orca"
            script.write_text(f'#!/bin/sh\necho ran >> "{found}"\n', encoding="utf-8", newline="\n")
            script.chmod(0o755)
        env = {**env, "PATH": str(found_dir) + os.pathsep + env["PATH"]}
        self.assertIsNotNone(shutil.which("orca", path=env["PATH"]))    # the search would find it
        missing = work / "no-orca-here" / ("orca.exe" if os.name == "nt" else "orca")
        self.assertFalse(missing.exists())
        r = subprocess.run([*base, "--orca", str(missing)], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60, env=env, cwd=str(work))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("start failed: ", r.stdout)
        self.assertEqual(len(called.read_text(encoding="utf-8").splitlines()), 1)
        self.assertFalse(found.exists())                                # the orca on the PATH was not run

    def test_no_test_starts_the_keeper_without_naming_the_orca_it_runs(self):
        # Every start of the real file in this module gives --orca (a stand-in, or a path that is not
        # there), --start-in plain, --dry-run or --where: none leaves the search to the keeper.
        source = Path(__file__).read_text(encoding="utf-8")
        runs = [m.start() for m in re.finditer(r"subprocess\.run\(", source)]
        self.assertTrue(runs)
        for at in runs:
            call = source[at:source.index("\n", source.index(")", at))]
            head = source[max(0, at - 1200):at] + call
            if "KEEPER" not in head.split("def test_")[-1]:
                continue
            with self.subTest(call=call[:60]):
                self.assertTrue(any(word in head.split("def test_")[-1]
                                    for word in ('"--orca"', '"plain"', '"--dry-run"', '"--where"')), call)

    def test_the_search_for_orca_is_looked_at_with_a_stand_in_and_runs_nothing(self):
        with mock.patch.object(keeper.shutil, "which", return_value="/somewhere/orca") as which, \
                mock.patch("subprocess.run") as run, mock.patch("subprocess.Popen") as popen:
            self.assertEqual(keeper.default_orca_exe(), "/somewhere/orca")
            which.assert_called_once_with("orca")
        with mock.patch.object(keeper.shutil, "which", return_value=None), \
                mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.state / "local")}), \
                mock.patch("subprocess.run") as run2, mock.patch("subprocess.Popen") as popen2:
            got = keeper.default_orca_exe()
        if os.name == "nt":
            self.assertEqual(Path(got), self.state / "local" / "Programs" / "orca" / "resources" / "bin" / "orca.exe")
        else:
            self.assertEqual(got, "orca")
        for m in (run, popen, run2, popen2):
            m.assert_not_called()                                       # looking for it starts nothing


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
        r"""-Uninstall can only reach \orca-duet-mcp\keep-running-<port>: there is no parameter that names
        another task, and a task is removed only when it runs this keeper."""
        self.assertIn('$TaskPath = "\\orca-duet-mcp\\"', self.text)
        self.assertIn('$TaskName = "keep-running-$watched"', self.text)
        params = self.text[self.text.index("param("):self.text.index('$ErrorActionPreference')]
        self.assertEqual(re.findall(r"\$([A-Za-z]+)(?: = [^,\n]+)?,?\n", params),
                         ["Install", "Uninstall", "DryRun", "Port", "Python", "Config", "Worktree", "StartIn"])
        removal = self.text.index("Unregister-ScheduledTask ")
        check = self.text.index("if (-not $same) {")
        self.assertLess(check, removal)
        self.assertLess(self.text.index("exit 1", check), removal)
        self.assertIn("-TaskPath $TaskPath -TaskName $TaskName", self.text[removal:removal + 120])

    # ---- The script is run for real, but never against the Task Scheduler of this computer. ----
    # Listing, registering and removing are stand-ins (functions of the same names, which PowerShell finds
    # before the commands of Windows). They keep their "tasks" in a file of the test and write down every
    # call. A task of the person who runs the tests cannot be listed, and so cannot be removed.

    def _shell(self):
        if os.name != "nt":
            self.skipTest("the script is for Windows")
        shell = shutil.which("powershell") or shutil.which("pwsh")
        if not shell:
            self.skipTest("no PowerShell found")
        return shell

    def _folder(self):
        if not getattr(self, "tmp", None):
            self.tmp = _real_tmp("orca-duet-test-ps1-")
            self.addCleanup(shutil.rmtree, self.tmp, True)
            self.store = self.tmp / "tasks.jsonl"
            (self.tmp / "fake-scheduler.ps1").write_text(FAKE_SCHEDULER, encoding="ascii", newline="\n")
        return self.tmp

    def _run(self, *more, port=None, config=True, python=sys.executable):
        """The script as a person would run it, in a process that has a home folder of the test and the
        stand-in for the Task Scheduler. The port is named in a config file of the test (never the one of
        the person who runs the tests)."""
        tmp = self._folder()
        self.port = port or _free_port()
        cfg = tmp / "config.toml"
        cfg.write_text(f"port = {self.port}\n", encoding="utf-8", newline="\n")
        self.cfg = str(cfg)
        words = [*more]
        if python is not None:
            words += ["-Python", python]
        if config:
            words += ["-Config", self.cfg]
        line = " ".join(w if re.fullmatch(r"-[A-Za-z]+", w) and w[1:] in PS1_PARAMS else "'" + w.replace("'", "''") + "'"
                        for w in words)
        run = tmp / "run.ps1"
        run.write_text(
            '$ErrorActionPreference = "Stop"\n'
            f". '{tmp / 'fake-scheduler.ps1'}'\n"
            'if ($PSModuleAutoLoadingPreference -ne "None") { Write-Output "NO STAND-IN"; exit 97 }\n'
            'if (Get-Module ScheduledTasks) { Write-Output "NO STAND-IN"; exit 97 }\n'
            f'foreach ($name in @({", ".join(chr(34) + n + chr(34) for n in SCHEDULER_COMMANDS)})) {{\n'
            '    if ((Get-Command $name).CommandType -ne "Function") { Write-Output "NO STAND-IN"; exit 97 }\n'
            '}\n'
            f"& '{PS1}' {line}\n"
            "$code = $LASTEXITCODE\n"
            'if (Get-Module ScheduledTasks) { Write-Output "THE REAL MODULE WAS LOADED"; exit 98 }\n'
            "exit $code\n", encoding="utf-8-sig", newline="\n")
        env = child_env(tmp / "home")
        env["ORCA_DUET_TEST_TASKS"] = str(self.store)
        r = subprocess.run([self._shell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(run)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                           env=env, cwd=str(tmp))
        self.assertNotIn(r.returncode, (97, 98), r.stdout + r.stderr)
        self.assertNotIn("NO STAND-IN", r.stdout)
        self.assertNotIn("THE REAL MODULE WAS LOADED", r.stdout)
        return r

    ME = os.environ.get("USERNAME", "")         # (the stand-in keeps the name as the Task Scheduler gives it)

    def _put(self, port, *, python=None, config=None, script=None, folder="\\orca-duet-mcp\\", name=None,
             described=True, actions=None, user=None, workdir=None, more="", description=None):
        """Put a task into the stand-in, as this script (or something else) would have registered it."""
        self._folder()
        python = python or sys.executable
        runner = str(Path(python).with_name("pythonw.exe"))
        script = script or str(PS1.parent / "keep_running.py")
        arguments = f'"{script}" --python "{python}" --start-in orca'
        if config:
            arguments += f' --config "{config}"'
        arguments += more
        workdir = str(PS1.parent.parent) if workdir is None else workdir
        for a in actions or []:
            a.setdefault("WorkingDirectory", workdir)
        task = {"TaskPath": folder, "TaskName": name or f"keep-running-{port}",
                "Description": description if description is not None else
                (f"Starts the orca-duet MCP server when nothing listens on 127.0.0.1:{port}."
                 if described else "Something else."),
                "Actions": actions if actions is not None else [{"Execute": runner, "Arguments": arguments,
                                                                 "WorkingDirectory": workdir}],
                "Principal": {"UserId": self.ME if user is None else user}}
        with open(self.store, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(task) + "\n")
        return task

    def _tasks(self):
        self._folder()
        if not self.store.exists():
            return []
        return [json.loads(x) for x in self.store.read_text(encoding="utf-8-sig").split("\n") if x.strip()]

    def _names(self):
        return [t["TaskPath"] + t["TaskName"] for t in self._tasks()]

    def _calls(self):
        log = Path(str(self.store) + ".log")
        return [x.split("|") for x in log.read_text(encoding="utf-8-sig").split("\n") if x] if log.exists() else []

    def test_no_test_reaches_the_task_scheduler_of_this_computer(self):
        """Every run of PowerShell in this file goes through _run, which puts the stand-in in place and
        stops when it is not there. The script names the three commands plainly (a name with its module in
        front would pass the stand-in by)."""
        src = Path(__file__).read_text(encoding="utf-8")
        tests = src[src.index("class WindowsTaskScriptTest"):src.index("class LaunchdFileTest")]
        self.assertEqual(tests.count("subprocess.run([self." + "_shell()"), 1)
        self.assertEqual(src.count("self." + "_shell()"), 1)
        self.assertEqual(len(re.findall(r"[\"'](powershell|pwsh)[\"']", src)), 2)         # the two names in _shell
        self.assertNotIn("ScheduledTasks\\", self.text)
        self.assertNotIn("schtasks", self.text)
        self.assertNotIn("Schedule.Service", self.text)
        for name in SCHEDULER_COMMANDS:
            self.assertIn(f"function {name} {{", FAKE_SCHEDULER)
        head = FAKE_SCHEDULER.strip().split("\n")
        self.assertEqual(head[1], '$PSModuleAutoLoadingPreference = "None"')
        self.assertTrue(head[0].startswith("Import-Module Microsoft.PowerShell.Management, Microsoft.PowerShell.Utility "))
        self.assertNotIn("ScheduledTasks", FAKE_SCHEDULER)
        # every command of the scheduler the script calls has a stand-in, and the script loads no module itself
        called = set(re.findall(r"\b([A-Z][a-z]+-ScheduledTask[A-Za-z]*)\b", self.text))
        self.assertEqual(called, set(SCHEDULER_COMMANDS))
        for word in ("Import-Module", "using module", "#Requires", "Get-CimInstance", "New-Object -ComObject"):
            self.assertNotIn(word, self.text)

    def test_the_stand_in_serves_the_calls_of_the_script(self):
        mine = self._put(40001, config="C:\\x\\c.toml")
        r = self._run("-Uninstall", "-DryRun", "-Port", "40001", config=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Dry run: -Uninstall would remove the task named above.", r.stdout)
        self.assertIn(mine["Actions"][0]["Arguments"], r.stdout)
        self.assertEqual(self._calls(), [["get", "\\orca-duet-mcp\\", ""]])

    def test_a_dry_run_registers_nothing_and_says_so(self):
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
        self.assertEqual(self._tasks(), [])
        self.assertNotIn("register", [c[0] for c in self._calls()])

    def test_a_port_that_is_not_the_port_of_the_server_registers_nothing(self):
        other = _free_port()
        for more in (["-Install"], []):
            with self.subTest(more):
                r = self._run(*more, "-Port", str(other))
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("but the server will read", r.stdout)
                self.assertIn("The port could not be settled. Nothing was changed.", r.stdout)
                self.assertNotIn("Task      :", r.stdout)
        self.assertEqual(self._tasks(), [])
        r = self._run("-Port", "0")                              # not given
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        port = _free_port()
        r = self._run("-Port", str(port), port=port)             # the same port: fine
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"keep-running-{port}\n", r.stdout)
        self.assertEqual(self._calls(), [])

    def test_install_registers_one_task_and_uninstall_removes_that_one(self):
        other = self._put(40002, script="C:\\elsewhere\\autostart\\keep_running.py")      # another copy's task
        r = self._run("-Install", "-Worktree", "path:C:/src/app")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Registered.", r.stdout)
        (made,) = [t for t in self._tasks() if t != other]
        self.assertEqual((made["TaskPath"], made["TaskName"]), ("\\orca-duet-mcp\\", f"keep-running-{self.port}"))
        self.assertEqual(made["Description"],
                         f"Starts the orca-duet MCP server when nothing listens on 127.0.0.1:{self.port}.")
        (action,) = made["Actions"]
        self.assertEqual(action["Execute"], str(Path(sys.executable).with_name("pythonw.exe")))
        self.assertEqual(action["Arguments"],
                         f'"{PS1.parent / "keep_running.py"}" --python "{sys.executable}" --start-in orca '
                         f'--config "{self.cfg}" --worktree "path:C:/src/app"')
        self.assertEqual((made["RunLevel"], made["LogonType"], made["Triggers"]),
                         ("Limited", "Interactive", ["logon", "every 00:01:00"]))
        self.assertEqual([c[0] for c in self._calls()], ["register"])
        port = self.port
        r = self._run("-Uninstall", port=port)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Removed the task.", r.stdout)
        self.assertEqual(self._tasks(), [other])
        # the list, then that very task once more by its name, then the removal of that name
        self.assertEqual(self._calls()[1:], [["get", "\\orca-duet-mcp\\", ""],
                                             ["get", "\\orca-duet-mcp\\", f"keep-running-{port}"],
                                             ["unregister", "\\orca-duet-mcp\\", f"keep-running-{port}"]])

    def test_removing_a_task_that_is_not_there_changes_nothing(self):
        for more in ([], ["-Port", str(_free_port())], ["-DryRun"]):
            with self.subTest(more):
                r = self._run("-Uninstall", *more)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("There is no such task. Nothing was changed.", r.stdout)
        self.assertNotIn("unregister", [c[0] for c in self._calls()])

    def test_a_task_in_use_with_the_same_number_is_not_removed_by_the_settings_of_another(self):
        """What the review found: a task of the same keeper, registered with another Python and another
        config file, has the number that is asked for. Everything given must fit; the number alone does not."""
        in_use = self._put(40003, python="C:\\in-use\\.venv\\Scripts\\python.exe", config="C:\\in-use\\config.toml")
        for more, config, says in (
                (["-Port", "40003"], True, "its program is C:\\in-use\\.venv\\Scripts\\pythonw.exe"),
                (["-Port", "40003"], False, "its program is"),
                ([], True, "its program is"),
                ([], False, "its program is"),
                (["-DryRun", "-Port", "40003"], True, "it was not registered with the config file")):
            with self.subTest(more=more, config=config):
                r = self._run("-Uninstall", *more, config=config)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("A task of this keeper is registered, but it is not the one asked for:", r.stdout)
                self.assertIn(says, r.stdout)
                self.assertIn("Nothing was changed.", r.stdout)
                self.assertNotIn("Removed", r.stdout)
                self.assertEqual(self._tasks(), [in_use])
        # the same Python, another config file: the config that was given decides, with and without the number
        same_python = self._put(40004, config="C:\\in-use\\config.toml")
        for more in (["-Port", "40004"], []):
            with self.subTest(more=more, what="config"):
                r = self._run("-Uninstall", *more)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("it was not registered with the config file " + self.cfg, r.stdout)
                self.assertEqual(self._tasks(), [in_use, same_python])
        # a program that only has the file name of a Python is not this Python
        r = self._run("-Uninstall", "-Port", "40004", config=False, python="C:\\other\\python.exe")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("not the Python given here (C:\\other\\python.exe)", r.stdout)
        # the number of another task with the config of this one: both were given, they do not meet
        mine = self._put(40005, config="C:\\mine\\config.toml")
        r = self._run("-Uninstall", "-Port", "40004", "-Config", "C:\\mine\\config.toml", config=False)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        r = self._run("-Uninstall", "-Port", "40005", "-Config", "C:\\in-use\\config.toml", config=False)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(self._tasks(), [in_use, same_python, mine])
        self.assertNotIn("unregister", [c[0] for c in self._calls()])
        # and when everything fits, that one goes and the others stay
        r = self._run("-Uninstall", "-Port", "40005", "-Config", "C:\\mine\\config.toml", config=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self._tasks(), [in_use, same_python])
        self.assertEqual(self._calls()[-1], ["unregister", "\\orca-duet-mcp\\", "keep-running-40005"])

    def test_a_task_that_this_script_did_not_make_is_left_alone(self):
        keeper_py = str(PS1.parent / "keep_running.py")
        python = sys.executable
        runner = str(Path(python).with_name("pythonw.exe"))
        line = f'"{keeper_py}" --python "{python}" --start-in orca'
        kept = [
            self._put(40010, script="C:\\elsewhere\\keep_running.py"),                       # another script
            self._put(40011, described=False),                                              # not our description
            self._put(40012, actions=[{"Execute": runner, "Arguments": line},
                                      {"Execute": "calc.exe", "Arguments": ""}]),             # two actions
            self._put(40013, actions=[{"Execute": "cmd.exe", "Arguments": "/c " + line}]),   # the keeper is not first
            self._put(40014, folder="\\"),                                                  # another task folder
            self._put(40015, name="keep-running-40015-old"),                                # another name
            self._put(40016, folder="\\Microsoft\\Windows\\Something\\"),
        ]
        for more in ([], ["-Port", "40010"], ["-Port", "40011"], ["-Port", "40012"], ["-Port", "40013"],
                     ["-Port", "40014"], ["-Port", "40015"], ["-Port", "40016"]):
            with self.subTest(more=more):
                r = self._run("-Uninstall", *more, config=False)
                self.assertIn("Nothing was changed.", r.stdout, r.stdout + r.stderr)
                self.assertNotIn("Removed", r.stdout)
                self.assertEqual(self._tasks(), kept)
        r = self._run("-Uninstall", "-Port", "40010", config=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("It was not made by this script, so it is left alone.", r.stdout)
        self.assertNotIn("unregister", [c[0] for c in self._calls()])
        # the script never lists another folder than its own
        self.assertEqual({c[1] for c in self._calls()}, {"\\orca-duet-mcp\\"})

    def test_a_task_that_differs_from_what_install_writes_in_any_field_is_left_alone(self):
        # (108, 4) the user, the working folder, the address of the description, a config file that is
        # there twice, an option added by hand: each is a task this script did not write as it stands.
        if not self.ME:
            self.skipTest("no USERNAME in the environment")
        keeper_py = str(PS1.parent / "keep_running.py")
        self._folder()
        mine = str(self.tmp / "config.toml")
        other = "C:\\in-use\\other.toml"
        cases = {
            "another user": dict(user="SomeoneElse"),
            "no user": dict(user=""),
            "another working folder": dict(workdir="C:\\elsewhere"),
            "no working folder": dict(workdir=""),
            "a description for another port": dict(description="Starts the orca-duet MCP server when nothing "
                                                               "listens on 127.0.0.1:1."),
            "a description with more behind it": dict(description="Starts the orca-duet MCP server when nothing "
                                                                  "listens on 127.0.0.1:{port}. And more."),
            "the config given, then another": dict(config=mine, more=f' --config "{other}"'),
            "another config, then the one given": dict(config=other, more=f' --config "{mine}"'),
            "an option added by hand": dict(config=mine, more=" --state-dir C:\\elsewhere"),
            "the python twice": dict(config=mine, more=f' --python "{sys.executable}"'),
            "words before the options": dict(actions=[{"Execute": str(Path(sys.executable).with_name("pythonw.exe")),
                                                       "Arguments": f'"{keeper_py}" --port 1 --python '
                                                                    f'"{sys.executable}" --start-in orca'}]),
        }
        for n, (what, kw) in enumerate(cases.items()):
            port = 40100 + n
            if "description" in kw:
                kw = {**kw, "description": kw["description"].replace("{port}", str(port))}
            with self.subTest(what=what):
                self.store.unlink(missing_ok=True)
                task = self._put(port, **({"config": mine} | kw))
                for more in (["-Port", str(port)], []):
                    r = self._run("-Uninstall", *more)                  # (-Config is the file `mine`)
                    self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                    self.assertIn("A task of this keeper is registered, but it is not the one asked for:", r.stdout)
                    self.assertIn("Nothing was changed.", r.stdout)
                    self.assertEqual(self._tasks(), [task])
                self.assertNotIn("unregister", [c[0] for c in self._calls()])
        # and the task as -Install writes it, with the same things given, goes
        self.store.unlink(missing_ok=True)
        self._put(40199, config=mine)
        r = self._run("-Uninstall", "-Port", "40199")
        self.assertEqual((r.returncode, self._tasks()), (0, []), r.stdout + r.stderr)
        self.assertIn(f"Runs as   : {self.ME}", r.stdout)

    def test_what_install_registers_is_what_uninstall_takes(self):
        # The form -Uninstall asks for is the form -Install writes: registered through the stand-in with a
        # config file, a worktree and --start-in plain, the task is found and removed, and with another
        # worktree or another -StartIn given it is not.
        r = self._run("-Install", "-Worktree", "path:C:/src/app", "-StartIn", "plain")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        (task,) = self._tasks()
        self.assertEqual(task["Actions"][0]["WorkingDirectory"], str(PS1.parent.parent))
        self.assertTrue(task["Principal"]["UserId"])
        port = self.port
        for more in (["-Worktree", "path:C:/src/other"], ["-StartIn", "orca"], ["-Worktree", ""]):
            with self.subTest(more=more):
                r = self._run("-Uninstall", *more, port=port)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertEqual(self._tasks(), [task])
        r = self._run("-Uninstall", "-Worktree", "path:C:/src/app", "-StartIn", "plain", port=port)
        self.assertEqual((r.returncode, self._tasks()), (0, []), r.stdout + r.stderr)

    def test_with_two_tasks_that_fit_it_asks_which_one(self):
        a, b = self._put(40020), self._put(40021)
        r = self._run("-Uninstall", config=False)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("More than one task of this keeper is registered:", r.stdout)
        self.assertEqual(self._tasks(), [a, b])
        r = self._run("-Uninstall", "-Port", "40021", config=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self._tasks(), [a])

    def test_a_task_that_changed_between_the_look_and_the_removal_stays(self):
        """Right after the list was read, the task of that name becomes another one (as if someone had
        registered it anew). The script reads it again before it removes anything."""
        python = sys.executable
        runner = str(Path(python).with_name("pythonw.exe"))
        for n, then in enumerate((
                {"Actions": [{"Execute": runner, "Arguments": '"C:\\elsewhere\\keep_running.py" --python "x"'}]},
                {"Description": "Something else."},
                {"Actions": [{"Execute": "C:\\in-use\\pythonw.exe",
                              "Arguments": f'"{PS1.parent / "keep_running.py"}" --python "C:\\in-use\\python.exe"'}]},
                {"Actions": [{"Execute": runner, "Arguments": f'"{PS1.parent / "keep_running.py"}" --python "{python}" '
                                                              f'--start-in orca --config "C:\\in-use\\c.toml"'}]},
                # only the user, only the working folder, only the address of the description changed
                {"Principal": {"UserId": "SomeoneElse"}},
                {"Actions": [{"Execute": runner, "Arguments": f'"{PS1.parent / "keep_running.py"}" --python "{python}" '
                                                              f'--start-in orca', "WorkingDirectory": "C:\\elsewhere"}]},
                {"Description": "Starts the orca-duet MCP server when nothing listens on 10.0.0.9:{port}."},
                None)):
            with self.subTest(then=then):
                self.store.unlink(missing_ok=True) if getattr(self, "store", None) else None
                first = self._put(40030 + n)
                later = Path(str(self.store) + ".then")
                if then and "Description" in then:
                    then = {"Description": then["Description"].replace("{port}", str(40030 + n))}
                later.write_text("" if then is None else json.dumps({**first, **then}) + "\n",
                                 encoding="utf-8", newline="\n")
                r = self._run("-Uninstall", "-Port", str(40030 + n), config=False)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("The task changed or went away while this script looked at it. Nothing was changed.",
                              r.stdout)
                self.assertFalse(later.exists())                # (the change did happen)
                self.assertEqual(self._tasks(), [] if then is None else [{**first, **then}])
        self.assertNotIn("unregister", [c[0] for c in self._calls()])

    def test_uninstall_does_not_need_the_settings_of_the_server(self):
        """The config file the task was made with may be gone or name another port by now. -Uninstall looks
        at what is registered and never asks the keeper where the server listens."""
        gone = str(_real_tmp() / "orca-duet-no-such-file.toml")
        r = self._run("-Uninstall", "-Config", gone, config=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("There is no such task. Nothing was changed.", r.stdout)
        self.assertNotIn("could not be settled", r.stdout)
        task = self._put(40040, config=gone)
        r = self._run("-Uninstall", config=False)               # no hint at all: the one task of this keeper
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Removed the task.", r.stdout)
        self.assertEqual(self._tasks(), [])
        # a Python that is gone does not keep its task in: it is named, and the task registered with it goes
        no_python = str(_real_tmp() / "no-such-venv" / "python.exe")
        task = self._put(40041, python=no_python, config=gone)
        r = self._run("-Uninstall", config=False)               # the Python of the test is not that one
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(self._tasks(), [task])
        r = self._run("-Uninstall", "-Config", gone, config=False, python=no_python)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self._tasks(), [])
        # in the script: the whole -Uninstall branch ends before the keeper is asked
        branch = self.text.index("if ($Uninstall) {")
        asks = self.text.index('$ask = @($keeper, "--where")')
        self.assertLess(branch, self.text.index("Unregister-ScheduledTask "))
        self.assertLess(self.text.index("Unregister-ScheduledTask "), asks)
        self.assertEqual(self.text[branch:asks].count("& $Python"), 0)
        self.assertEqual(self.text.count("if ($Uninstall) {"), 1)

    def test_a_relative_config_becomes_a_full_path_in_the_task(self):
        r = self._run("-Config", "config.toml", config=False)           # (the test runs the script in that folder)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f'--config "{self.cfg}"', r.stdout)
        self.assertIn(f"keep-running-{self.port}\n", r.stdout)
        r = self._run("-Config", ".\\config.toml", config=False)
        self.assertIn(f'--config "{self.cfg}"', r.stdout)
        # and -Uninstall holds the same full path against the task
        task = self._put(self.port, config=self.cfg)
        r = self._run("-Uninstall", "-DryRun", "-Config", "config.toml", config=False, port=self.port)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("would remove the task named above", r.stdout)
        self.assertEqual(self._tasks(), [task])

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

    def test_install_and_uninstall_together_change_nothing(self):
        self._put(40050)
        r = self._run("-Install", "-Uninstall")
        self.assertEqual(r.returncode, 2)
        self.assertIn("Nothing was changed.", r.stdout + r.stderr)
        self.assertNotIn("Task      :", r.stdout)
        self.assertEqual(self._calls(), [])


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
