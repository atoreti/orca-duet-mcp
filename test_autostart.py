"""Tests of the files in autostart/: the keeper (keep_running.py), the Windows script that puts it into the
Task Scheduler, and the launchd file for macOS.

Nothing here registers a task, loads a launchd agent or starts the real server. The Windows script is run
for real only with -DryRun (and only on Windows); the launchd file is only parsed.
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


class KeeperTest(unittest.TestCase):
    def setUp(self):
        self.state = Path(tempfile.mkdtemp(prefix="orca-duet-test-auto-"))
        self.addCleanup(shutil.rmtree, self.state, True)
        self.said = []
        self.clock = [1000.0]

    def ns(self, port, *more):
        return keeper.parse(["--port", str(port), "--state-dir", str(self.state), "--python", "PY", "--server",
                             "SERVER.py", "--orca", "ORCA", *more])

    def run_keeper(self, ns):
        return keeper.run(ns, out=self.said.append, now=lambda: self.clock[0])

    def files(self):
        return sorted(p.name for p in self.state.iterdir())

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
        line = "& 'PY' 'SERVER.py'" if os.name == "nt" else "PY SERVER.py"
        self.assertEqual(cmd, ["ORCA", "terminal", "create", "--worktree", "path:C:/src/app", "--title",
                               "orca-duet-mcp", "--command", line, "--json"])
        self.assertNotIn("shell", run.call_args.kwargs)             # a list, never a shell line of our own
        self.assertEqual(self.files(), ["autostart.json", "autostart.log"])
        self.assertIn("asked Orca for a terminal tab", (self.state / "autostart.log").read_text(encoding="utf-8"))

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
                (self.state / "autostart.json").write_text(text, encoding="utf-8")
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
                (self.state / "autostart.json").unlink(missing_ok=True)
                side = {"side_effect": result} if isinstance(result, BaseException) else {"return_value": result}
                with mock.patch("subprocess.run", **side):
                    self.assertEqual(self.run_keeper(self.ns(port)), 1)
                self.assertTrue(self.said[-1].startswith("start failed: "))
        self.assertEqual((self.state / "autostart.log").read_text(encoding="utf-8").count("start failed"), 3)

    def test_plain_starts_the_server_itself_without_orca(self):
        port = _free_port()
        with mock.patch("subprocess.run") as run, mock.patch("subprocess.Popen") as popen:
            self.assertEqual(self.run_keeper(self.ns(port, "--start-in", "plain", "--config", "C.toml")), 0)
        run.assert_not_called()
        self.assertEqual(popen.call_args.args[0], ["PY", "SERVER.py", "--config", "C.toml"])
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

    def test_a_path_with_a_control_character_starts_nothing(self):
        port = _free_port()
        with mock.patch("subprocess.run") as run:
            self.assertEqual(self.run_keeper(self.ns(port, "--config", "a\nb")), 1)
        run.assert_not_called()
        self.assertEqual(self.files(), [])

    def test_the_default_port_and_folder_are_those_of_the_server(self):
        ns = keeper.parse([])
        self.assertEqual((ns.host, ns.port, ns.start_in, ns.dry_run), ("127.0.0.1", 8791, "orca", False))
        self.assertEqual(Path(ns.server), ROOT / "server.py")
        with mock.patch.dict(os.environ, {"ORCA_DUET_STATE_DIR": ""}):
            self.assertEqual(keeper.default_state_dir(), Path.home() / ".config" / "orca-duet-mcp")
        with mock.patch.dict(os.environ, {"ORCA_DUET_STATE_DIR": str(self.state)}):
            self.assertEqual(keeper.default_state_dir(), self.state)

    def test_it_needs_nothing_but_what_comes_with_python(self):
        text = KEEPER.read_text(encoding="utf-8")
        names = set(re.findall(r"^(?:import|from) ([a-z_]+)", text, re.M))
        self.assertEqual(names, {"argparse", "json", "os", "shlex", "shutil", "socket", "subprocess", "sys",
                                 "time", "pathlib"})

    def test_the_script_itself_runs_and_starts_a_stand_in_when_the_port_is_silent(self):
        """The real file, as the scheduler would run it: first against a silent port with a stand-in for the
        server (a Python that listens for a moment), then again while the stand-in listens."""
        port = _free_port()
        stand_in = self.state / "stand_in.py"
        stand_in.write_text(
            "import socket, sys, time\ns = socket.socket()\ns.bind(('127.0.0.1', int(sys.argv[1])))\n"
            "s.listen(5)\ntime.sleep(20)\n", encoding="utf-8", newline="\n")
        # "--config PORT" is how the stand-in gets its port: the keeper passes the pair on unchanged.
        base = [sys.executable, str(KEEPER), "--port", str(port), "--state-dir", str(self.state / "st"),
                "--start-in", "plain", "--server", str(stand_in)]
        env = {k: v for k, v in os.environ.items() if not k.startswith("ORCA_DUET_")}
        patched = self.state / "keeper_for_test.py"
        patched.write_text(KEEPER.read_text(encoding="utf-8").replace(
            'argv += ["--config", _plain(config, "the path of the config file")]',
            'argv += [_plain(config, "the port of the stand-in")]'), encoding="utf-8", newline="\n")
        base[1] = str(patched)
        first = subprocess.run([*base, "--config", str(port)], capture_output=True, text=True, timeout=30, env=env)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertIn("started without Orca", first.stdout)
        for _ in range(100):
            if keeper.listening("127.0.0.1", port, 0.2):
                break
            time.sleep(0.1)
        else:
            self.fail("the stand-in did not start to listen")
        again = subprocess.run([*base, "--config", str(port)], capture_output=True, text=True, timeout=30, env=env)
        self.assertEqual(again.returncode, 0)
        self.assertIn(f"up: something listens on 127.0.0.1:{port}. Nothing was done.", again.stdout)
        # the stand-in ends by itself after 20 seconds; nothing else was started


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

    @unittest.skipUnless(os.name == "nt", "the Task Scheduler is a part of Windows")
    def test_a_real_dry_run_registers_nothing_and_says_so(self):
        shell = shutil.which("powershell") or shutil.which("pwsh")
        if not shell:
            self.skipTest("no PowerShell found")
        name = "orca-duet-mcp test task that must never exist"

        def tasks():
            r = subprocess.run([shell, "-NoProfile", "-Command",
                                f"(Get-ScheduledTask -TaskName '{name}' -ErrorAction SilentlyContinue | "
                                f"Measure-Object).Count"], capture_output=True, text=True, timeout=60)
            return r.stdout.strip()

        for more in (["-DryRun"], [], ["-Install", "-DryRun"], ["-Uninstall", "-DryRun"]):
            with self.subTest(more):
                r = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(PS1), *more,
                                    "-Port", "8799", "-Python", sys.executable, "-TaskName", name,
                                    "-Worktree", "path:C:/src/my app"],
                                   capture_output=True, text=True, timeout=120)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("Nothing was " + ("changed." if "-Uninstall" in more else "registered."), r.stdout)
                self.assertIn('--port 8799', r.stdout)
                self.assertIn('--worktree "path:C:/src/my app"', r.stdout)
                self.assertNotIn("Registered.", r.stdout)
        self.assertEqual(tasks(), "0")

    @unittest.skipUnless(os.name == "nt", "the Task Scheduler is a part of Windows")
    def test_install_and_uninstall_together_change_nothing(self):
        shell = shutil.which("powershell") or shutil.which("pwsh")
        if not shell:
            self.skipTest("no PowerShell found")
        r = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(PS1), "-Install",
                            "-Uninstall", "-TaskName", "orca-duet-mcp test task that must never exist"],
                           capture_output=True, text=True, timeout=120)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Nothing was changed.", r.stdout + r.stderr)


class LaunchdFileTest(unittest.TestCase):
    def test_it_is_a_property_list_that_runs_the_keeper_every_minute(self):
        data = plistlib.loads(PLIST.read_bytes())
        self.assertEqual(data["Label"], PLIST.name[:-len(".plist")])
        self.assertEqual(data["StartInterval"], 60)
        self.assertIs(data["RunAtLoad"], True)
        args = data["ProgramArguments"]
        self.assertTrue(args[1].endswith("/autostart/keep_running.py"))
        self.assertEqual(args[2:4], ["--port", "8791"])
        self.assertNotIn("KeepAlive", data)             # the keeper ends after each look; it is not kept alive
        known = {a.option_strings[0] for a in self._options()}
        self.assertTrue({a for a in args if a.startswith("--")} <= known)

    def _options(self):
        return [a for a in keeper.build_parser()._actions if a.option_strings]

    def test_it_says_that_it_was_not_run_on_a_mac(self):
        self.assertIn("THIS FILE HAS NOT BEEN RUN ON A MAC", PLIST.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
