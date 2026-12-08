"""Unit tests for orca-duet MCP. They never run orca.

Run: python -m unittest test_server -v
"""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="orca-duet-test-")
_EMPTY_CONFIG = Path(_TMP) / "empty.toml"
_EMPTY_CONFIG.write_text("", encoding="utf-8")
# Never read the settings of the person running the tests, and never write to their state folder:
# drop every ORCA_DUET_* variable they may have set and point everything at a temporary folder.
for _k in [k for k in os.environ if k.upper().startswith("ORCA_DUET_")]:
    del os.environ[_k]
# Whether the tests themselves run inside an Orca terminal must not matter: each test sets the handle it needs.
os.environ.pop("ORCA_TERMINAL_HANDLE", None)
os.environ["ORCA_DUET_CONFIG"] = str(_EMPTY_CONFIG)
os.environ["ORCA_DUET_STATE_DIR"] = str(Path(_TMP) / "state")
import server  # noqa: E402

ORCH = "Orchestrator"
BOT_B = "Research bot"
BOT_C = "Writer bot"


def test_config(**kw):
    base = dict(orchestrator=ORCH, bots=[ORCH, BOT_B, BOT_C], state_dir=str(Path(_TMP) / "state"),
                orca_exe=sys.executable)
    base.update(kw)
    return server.Config(**base)


server.configure(test_config())
_STATE_BEFORE_ANY_TEST = server.CFG.state_path  # checked below, independent of test order


class IsolationTest(unittest.TestCase):
    """The tests must not depend on, or write to, the real settings and state of the person running them."""

    def test_user_settings_are_ignored(self):
        self.assertEqual([k for k in os.environ if k.upper().startswith("ORCA_DUET_")
                          and k not in ("ORCA_DUET_CONFIG", "ORCA_DUET_STATE_DIR")], [])
        self.assertTrue(str(_STATE_BEFORE_ANY_TEST).startswith(_TMP))
        self.assertTrue(str(server.CFG.state_path).startswith(_TMP))

    def test_gate_log_goes_to_temp(self):
        from starlette.testclient import TestClient
        before = server.default_state_dir() / "calls.log"
        size = before.stat().st_size if before.exists() else None
        TestClient(server.BearerGate(lambda *a: None, "k" * 64)).post("/mcp")
        self.assertTrue((server.CFG.state_path / "calls.log").exists())
        after = before.stat().st_size if before.exists() else None
        self.assertEqual(size, after)


class _Base(unittest.TestCase):
    def setUp(self):
        server.configure(test_config())
        if server.CFG.sent_file.exists():
            server.CFG.sent_file.unlink()


class GuardTest(_Base):
    """Nothing outside the four allowed shapes can run."""

    def test_allowed_shapes_pass(self):
        for b in server.CFG.bot_list:
            server.check_allowed(server.build_list(b))
        server.check_allowed(server.build_show(3))
        server.check_allowed(server.build_send("subject", "body"))

    def test_other_commands_refused(self):
        p = server.CFG.body_prefix + "\nb"
        bad = [
            ["bot", "item", "set", "1", "--status", "done"],
            ["bot", "item", "comment", "1", "--text", "x"],
            ["bot", "create", "--name", "x"],
            ["automations", "create"],
            ["orchestration", "send", "--to", f"bot:{BOT_B}", "--type", "question",
             "--subject", "s", "--body", p, "--json"],
            ["orchestration", "send", "--to", f"bot:{ORCH}", "--type", "handoff",
             "--subject", "s", "--body", p, "--json"],
            ["orchestration", "send", "--to", f"bot:{ORCH}", "--type", "question",
             "--subject", "s", "--body", "no prefix", "--json"],
            ["orchestration", "send", "--to", f"bot:{ORCH}", "--type", "question",
             "--subject", "s", "--body", server.CFG.body_prefix + "glued", "--json"],
            ["bot", "item", "list", "--bot", "unknown bot", "--status", "needs-you,waiting", "--json"],
            ["bot", "item", "list", "--bot", BOT_B, "--status", "needs-you,waiting", "--json", "--all"],
            ["bot", "item", "show", "1; rm", "--json"],
            ["bot", "item", "show", "1", "--json", "--after", "e1"],
            ["terminal", "create"],
            [],
        ]
        for a in bad:
            with self.subTest(a=a), self.assertRaises(server.Refused):
                server.check_allowed(a)

    def test_inputs_refused(self):
        with self.assertRaises(server.Refused):
            server.build_list(f"{ORCH} --all")
        for n in ("1 --after e1", "-1", "abc", "1.5", "", "1234567"):
            with self.subTest(n=n), self.assertRaises(server.Refused):
                server.build_show(n)
        with self.assertRaises(server.Refused):
            server.build_send("x" * (server.SUBJECT_MAX + 1), "b")
        with self.assertRaises(server.Refused):
            server.build_send("s", "y" * (server.BODY_MAX + 1))
        with self.assertRaises(server.Refused):
            server.build_send("--type handoff", "b")
        with self.assertRaises(server.Refused):
            server.build_send("   ", "b")

    def test_body_gets_prefix_and_goes_to_orchestrator(self):
        a = server.build_send("subject", "body")
        self.assertEqual(a[9], server.CFG.body_prefix + "\nbody")
        self.assertEqual(a[3], f"bot:{ORCH}")

    def test_run_orca_never_spawns_for_bad_args(self):
        with mock.patch("subprocess.run") as run:
            with self.assertRaises(server.Refused):
                server.run_orca(["bot", "item", "set", "1", "--status", "done"])
            run.assert_not_called()

    def test_run_orca_uses_arg_list_without_shell(self):
        fake = mock.Mock(stdout='{"ok": true, "result": {"items": []}}', returncode=0)
        env_in = {"ORCA_TERMINAL_HANDLE": "term_x", "ORCA_AGENT_SESSION_ID": "a",
                  "ORCA_AGENT_SESSION_SPAWN_TOKEN": "t", "PATH": "p"}
        with mock.patch.dict(os.environ, env_in), \
                mock.patch("subprocess.run", return_value=fake) as run:
            server.run_orca(server.build_list(BOT_B))
        argv = run.call_args.args[0]
        self.assertIsInstance(argv, list)
        self.assertEqual(argv[0], sys.executable)
        self.assertEqual(argv[1:], server.build_list(BOT_B))
        self.assertFalse(run.call_args.kwargs.get("shell"))
        env = run.call_args.kwargs.get("env")
        self.assertIsNotNone(env)
        self.assertEqual(env.get("ORCA_TERMINAL_HANDLE"), "term_x")
        self.assertNotIn("ORCA_AGENT_SESSION_ID", env)
        self.assertNotIn("ORCA_AGENT_SESSION_SPAWN_TOKEN", env)

    def test_refuses_to_start_inside_agent(self):
        env = {"ORCA_AGENT_SESSION_ID": "a", "ORCA_DUET_ORCA_EXE": sys.executable,
               "ORCA_DUET_STATE_DIR": str(Path(_TMP) / "state")}
        with mock.patch.dict(os.environ, env), mock.patch.object(server, "ensure_key") as ek:
            self.assertEqual(server.main([]), 1)
            ek.assert_not_called()

    def test_show_item_checks_owner(self):
        fake = {"item": {"number": 1, "owner": {"name": ORCH}}, "events": []}
        with mock.patch.object(server, "run_orca", return_value=fake):
            with self.assertRaises(server.Refused):
                server.do_show_item(BOT_B, 1)
            self.assertIn('"number": 1', server.do_show_item(ORCH, 1))

    def test_unknown_bot_refused_before_orca(self):
        with mock.patch.object(server, "run_orca") as ro:
            with self.assertRaises(server.Refused):
                server.do_show_item("someone else", 1)
            ro.assert_not_called()


class ConfigTest(unittest.TestCase):
    """Settings come from defaults < config.toml < ORCA_DUET_* environment variables."""

    def _write(self, text):
        p = Path(tempfile.mkdtemp(prefix="orca-duet-cfg-")) / "config.toml"
        p.write_text(text, encoding="utf-8")
        return p

    def test_defaults_for_first_time_users(self):
        c = server.load_config(env={"ORCA_DUET_CONFIG": str(_EMPTY_CONFIG)})
        self.assertEqual(c.host, "127.0.0.1")
        self.assertEqual(c.port, 8791)
        self.assertEqual(c.bot_list, (c.orchestrator,))
        self.assertEqual(c.state_path, server.default_state_dir())
        self.assertGreater(c.auth_fail_limit, 0)
        self.assertGreater(c.send_limit_per_hour, 0)

    def test_file_then_env(self):
        p = self._write('orchestrator = "Lead"\nbots = ["Lead", "Helper"]\nport = 9000\n'
                        'send_limit_per_hour = 3\n')
        c = server.load_config(p, env={})
        self.assertEqual((c.orchestrator, c.bot_list, c.port, c.send_limit_per_hour),
                         ("Lead", ("Lead", "Helper"), 9000, 3))
        c = server.load_config(p, env={"ORCA_DUET_PORT": "9100", "ORCA_DUET_BOTS": "Helper, Other ",
                                       "ORCA_DUET_ORCHESTRATOR": "Boss"})
        self.assertEqual(c.port, 9100)
        self.assertEqual(c.bot_list, ("Boss", "Helper", "Other"))

    def test_config_env_var_points_to_file(self):
        p = self._write('orchestrator = "Lead"\n')
        self.assertEqual(server.load_config(env={"ORCA_DUET_CONFIG": str(p)}).orchestrator, "Lead")

    def test_bad_configs_refused(self):
        for text in ('unknown_key = 1\n', 'port = 0\n', 'port = "x"\n', 'orchestrator = "-x"\n',
                     'orchestrator = ""\n', 'bots = "A"\n', 'bots = ["ok", "bad\\nname"]\n',
                     'auth_fail_limit = 0\n', 'send_limit_per_hour = -1\n', 'body_prefix = "two\\nlines"\n',
                     'this is not toml'):
            with self.subTest(text=text), self.assertRaises(server.ConfigError):
                server.load_config(self._write(text), env={})
        with self.assertRaises(server.ConfigError):
            server.load_config(env={"ORCA_DUET_PORT": "eighty", "ORCA_DUET_CONFIG": str(_EMPTY_CONFIG)})
        with self.assertRaises(server.ConfigError):
            server.load_config(Path(_TMP) / "missing.toml", env={})

    def test_example_config_loads(self):
        ex = Path(__file__).resolve().parent / "config.example.toml"
        c = server.load_config(ex, env={})
        self.assertIn(c.orchestrator, c.bot_list)

    def test_bot_names_from_config_are_used_by_the_gate(self):
        server.configure(test_config(orchestrator="Lead", bots=["Helper"]))
        try:
            server.check_allowed(server.build_list("Lead"))
            server.check_allowed(server.build_list("Helper"))
            self.assertEqual(server.build_send("s", "b")[3], "bot:Lead")
            with self.assertRaises(server.Refused):
                server.build_list(ORCH)
        finally:
            server.configure(test_config())


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class AuthLimiterTest(unittest.TestCase):
    def test_locks_after_limit_and_reopens(self):
        clk = FakeClock()
        lim = server.AuthLimiter(3, 60, 300, clock=clk)
        for _ in range(2):
            lim.failure()
        self.assertEqual(lim.retry_after(), 0)
        lim.failure()
        self.assertAlmostEqual(lim.retry_after(), 300)
        clk.t += 299
        self.assertGreater(lim.retry_after(), 0)
        clk.t += 2
        self.assertEqual(lim.retry_after(), 0)

    def test_old_failures_expire(self):
        clk = FakeClock()
        lim = server.AuthLimiter(3, 60, 300, clock=clk)
        lim.failure()
        lim.failure()
        clk.t += 61
        lim.failure()
        self.assertEqual(lim.retry_after(), 0)

    def test_success_resets(self):
        clk = FakeClock()
        lim = server.AuthLimiter(3, 60, 300, clock=clk)
        lim.failure()
        lim.failure()
        lim.success()
        lim.failure()
        self.assertEqual(lim.retry_after(), 0)


class SendLimiterTest(_Base):
    def test_rolling_hour(self):
        clk = FakeClock()
        lim = server.SendLimiter(2, clock=clk)
        lim.check(); lim.record()
        clk.t += 10
        lim.check(); lim.record()
        with self.assertRaises(server.Refused):
            lim.check()
        clk.t += 3591
        lim.check()

    def test_zero_turns_sending_off(self):
        with self.assertRaises(server.Refused):
            server.SendLimiter(0).check()

    def test_ask_orchestrator_stops_at_limit_without_running_orca(self):
        server.configure(test_config(send_limit_per_hour=2))
        try:
            with mock.patch.dict(os.environ, {"ORCA_TERMINAL_HANDLE": H1}), \
                    mock.patch.object(server, "run_orca", return_value={"messageId": "msg_lim000001"}) as ro:
                server.do_ask_orchestrator("s", "b")
                server.do_ask_orchestrator("s", "b")
                with self.assertRaises(server.Refused):
                    server.do_ask_orchestrator("s", "b")
                self.assertEqual(ro.call_count, 2)
                out = server._wrap("ask_orchestrator", server.do_ask_orchestrator, "s", "b")
                self.assertIn("send limit", out)
                self.assertEqual(ro.call_count, 2)
        finally:
            server.configure(test_config())

    def test_failed_send_does_not_count(self):
        server.configure(test_config(send_limit_per_hour=1))
        try:
            with mock.patch.dict(os.environ, {"ORCA_TERMINAL_HANDLE": H1}):
                with mock.patch.object(server, "run_orca", side_effect=RuntimeError("down")):
                    with self.assertRaises(RuntimeError):
                        server.do_ask_orchestrator("s", "b")
                with mock.patch.object(server, "run_orca", return_value={"messageId": "msg_lim000002"}) as ro:
                    server.do_ask_orchestrator("s", "b")
                    self.assertEqual(ro.call_count, 1)
        finally:
            server.configure(test_config())


H1 = "term_11111111-2222-3333-4444-555555555555"
H2 = "term_99999999-2222-3333-4444-555555555555"


def _last_log():
    return json.loads(server.CFG.log_file.read_text(encoding="utf-8").splitlines()[-1])


class SendOutcomeTest(_Base):
    """After orca has been started with a question there are three outcomes, and none of them invites a resend:
    accepted and followable, accepted but not followable, unknown. Before orca is started, a call is refused."""

    QID = "msg_out0000001"

    def setUp(self):
        super().setUp()
        self._env = mock.patch.dict(os.environ, {"ORCA_TERMINAL_HANDLE": H1})
        self._env.start()
        self.addCleanup(self._env.stop)

    def _ask(self):
        return server._wrap("ask_orchestrator", server.do_ask_orchestrator, "the subject", "the body")

    def _assert_no_resend_hint(self, out):
        d = json.loads(out)
        self.assertIn("Do not send it again", d["nextSteps"])
        self.assertIn("o not call wait_reply", d["nextSteps"])
        self.assertNotIn("wait_reply(question_id", d["nextSteps"])
        return d

    def test_accepted_and_followable(self):
        with mock.patch.object(server, "run_orca", return_value={"messageId": self.QID}):
            d = json.loads(self._ask())
        self.assertEqual((d["sent"], d["status"], d["questionId"], d["to"]),
                         (True, "accepted", self.QID, f"bot:{ORCH}"))
        self.assertIn(f'wait_reply(question_id="{self.QID}")', d["nextSteps"])
        self.assertEqual([x["id"] for x in server._load_sent()], [self.QID])
        self.assertEqual(_last_log()["ok"], True)

    def test_no_question_id_is_accepted_but_not_followable(self):
        for result in ({}, {"messageId": ""}, {"messageId": "weird id; rm"}, {"messageId": 7}, {"id": None}):
            with self.subTest(result=result), mock.patch.object(server, "run_orca", return_value=result):
                out = self._ask()
                d = self._assert_no_resend_hint(out)
                self.assertEqual((d["sent"], d["status"], d["questionId"]), (True, "accepted_untracked", ""))
                self.assertNotIn("weird id", out)
                self.assertEqual(server._load_sent(), [])
                self.assertEqual((_last_log()["ok"], _last_log()["note"]), (True, "untracked_no_id"))

    def test_sent_list_write_failure_is_accepted_but_not_followable(self):
        boom = PermissionError(13, "denied", SECRET_PATH)
        with mock.patch.object(server, "run_orca", return_value={"messageId": self.QID}) as ro, \
                mock.patch.object(server, "_remember_sent", side_effect=boom):
            out = self._ask()
        d = self._assert_no_resend_hint(out)
        self.assertEqual((d["sent"], d["status"], d["questionId"]), (True, "accepted_untracked", self.QID))
        self.assertEqual(ro.call_count, 1)
        self.assertFalse(out.startswith("Failed"))
        self.assertNotIn("secret-folder", out)
        self.assertEqual(_last_log()["note"], "untracked_not_saved")

    def test_timeout_is_unknown(self):
        exc = subprocess.TimeoutExpired([SECRET_PATH, "orchestration", "send"], 30)
        with mock.patch.object(server, "run_orca", side_effect=exc):
            out = self._ask()
        d = self._assert_no_resend_hint(out)
        self.assertEqual((d["sent"], d["status"], d["questionId"]), (None, "unknown", ""))
        self.assertIn("not known", d["nextSteps"])
        self.assertNotIn("secret-folder", out)
        self.assertEqual(server._load_sent(), [])
        self.assertEqual((_last_log()["ok"], _last_log()["note"]), (False, "send_unknown"))

    def test_unreadable_answer_is_unknown(self):
        for stdout in ("Traceback: " + SECRET_PATH, "", "[1, 2]", '"text"'):
            fake = mock.Mock(stdout=stdout, stderr="", returncode=0)
            with self.subTest(stdout=stdout), mock.patch("subprocess.run", return_value=fake):
                out = self._ask()
                d = self._assert_no_resend_hint(out)
                self.assertEqual((d["sent"], d["status"]), (None, "unknown"))
                self.assertNotIn("secret-folder", out)

    def test_unknown_outcome_counts_against_the_send_limit(self):
        server.configure(test_config(send_limit_per_hour=1))
        try:
            exc = subprocess.TimeoutExpired(["orca"], 30)
            with mock.patch.object(server, "run_orca", side_effect=exc) as ro:
                self.assertEqual(json.loads(self._ask())["status"], "unknown")
                self.assertTrue(self._ask().startswith("Refused: send limit"))
                self.assertEqual(ro.call_count, 1)
        finally:
            server.configure(test_config())

    def test_untracked_send_counts_against_the_send_limit(self):
        server.configure(test_config(send_limit_per_hour=1))
        try:
            with mock.patch.object(server, "run_orca", return_value={}) as ro:
                self.assertEqual(json.loads(self._ask())["status"], "accepted_untracked")
                self.assertTrue(self._ask().startswith("Refused: send limit"))
                self.assertEqual(ro.call_count, 1)
        finally:
            server.configure(test_config())

    def test_orca_saying_it_failed_is_a_failure_and_does_not_count(self):
        server.configure(test_config(send_limit_per_hour=1))
        try:
            payload = json.dumps({"ok": False, "error": {"code": "E_FAIL", "message": "no " + SECRET_PATH}})
            fake = mock.Mock(stdout=payload, stderr="", returncode=1)
            with mock.patch("subprocess.run", return_value=fake):
                out = self._ask()
            self.assertTrue(out.startswith("Failed:"))
            self.assertIn("E_FAIL", out)
            with mock.patch.object(server, "run_orca", return_value={"messageId": self.QID}):
                self.assertEqual(json.loads(self._ask())["status"], "accepted")
        finally:
            server.configure(test_config())

    def test_orca_not_starting_is_a_failure(self):
        with mock.patch("subprocess.run", side_effect=FileNotFoundError(2, "not found", SECRET_PATH)):
            out = self._ask()
        self.assertTrue(out.startswith("Failed:"))
        self.assertIn("could not be started", out)
        self.assertNotIn("secret-folder", out)

    def test_outside_an_orca_terminal_refused_before_orca(self):
        for handle in ("", "term_x", "run:run_x", "structworker_11111111-2222-3333-4444-555555555555"):
            with self.subTest(handle=handle), mock.patch.dict(os.environ, {"ORCA_TERMINAL_HANDLE": handle}), \
                    mock.patch("subprocess.run") as run, mock.patch.object(server, "run_orca") as ro:
                out = self._ask()
                self.assertTrue(out.startswith("Refused:"))
                self.assertIn("Nothing was sent", out)
                self.assertIn("inside Orca", out)
                run.assert_not_called()
                ro.assert_not_called()
                self.assertEqual(server._load_sent(), [])
        with mock.patch.dict(os.environ), mock.patch.object(server, "run_orca") as ro:
            del os.environ["ORCA_TERMINAL_HANDLE"]
            self.assertTrue(self._ask().startswith("Refused: this server was started outside an Orca terminal"))
            ro.assert_not_called()

    def test_refused_outside_a_terminal_does_not_use_up_the_send_limit(self):
        server.configure(test_config(send_limit_per_hour=1))
        try:
            with mock.patch.dict(os.environ, {"ORCA_TERMINAL_HANDLE": ""}):
                self._ask()
            with mock.patch.object(server, "run_orca", return_value={"messageId": self.QID}):
                self.assertEqual(json.loads(self._ask())["status"], "accepted")
        finally:
            server.configure(test_config())


class SendToolListingTest(_Base):
    """ask_orchestrator stays in the tool list even when it cannot send, and its description says why."""

    def _tools(self):
        return {t.name: t.description for t in asyncio.run(server.build_mcp().list_tools())}

    def test_listed_and_plain_when_sending_works(self):
        with mock.patch.dict(os.environ, {"ORCA_TERMINAL_HANDLE": H1}):
            tools = self._tools()
        self.assertEqual(len(tools), 5)
        self.assertNotIn("CANNOT SEND", tools["ask_orchestrator"])
        self.assertIn("sends per hour", tools["ask_orchestrator"])
        for word in ("accepted_untracked", "unknown", "never send the same question again"):
            self.assertIn(word, tools["ask_orchestrator"])

    def test_listed_with_the_reason_outside_an_orca_terminal(self):
        with mock.patch.dict(os.environ, {"ORCA_TERMINAL_HANDLE": ""}):
            tools = self._tools()
        self.assertEqual(len(tools), 5)
        self.assertIn("CANNOT SEND AT THE MOMENT", tools["ask_orchestrator"])
        self.assertIn("inside Orca", tools["ask_orchestrator"])

    def test_listed_with_the_reason_when_sending_is_off(self):
        server.configure(test_config(send_limit_per_hour=0))
        try:
            with mock.patch.dict(os.environ, {"ORCA_TERMINAL_HANDLE": H1}):
                tools = self._tools()
        finally:
            server.configure(test_config())
        self.assertEqual(len(tools), 5)
        self.assertIn("CANNOT SEND AT THE MOMENT", tools["ask_orchestrator"])
        self.assertIn("send_limit_per_hour = 0", tools["ask_orchestrator"])
        self.assertNotIn("At most 0 sends", tools["ask_orchestrator"])

    def test_start_is_allowed_outside_an_orca_terminal(self):
        """main() goes on to listen (uvicorn is stubbed out here) and only prints a note."""
        env = {"ORCA_DUET_ORCA_EXE": sys.executable, "ORCA_DUET_STATE_DIR": str(Path(_TMP) / "state"),
               "ORCA_DUET_CONFIG": str(_EMPTY_CONFIG), "ORCA_DUET_PORT": "8799"}
        import io
        err = io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch("uvicorn.run") as run, \
                mock.patch.object(sys, "stderr", err), mock.patch.object(sys, "stdout", io.StringIO()):
            os.environ.pop("ORCA_TERMINAL_HANDLE", None)
            os.environ.pop("ORCA_AGENT_SESSION_ID", None)
            try:
                self.assertEqual(server.main([]), 0)
            finally:
                server.configure(test_config())
        run.assert_called_once()
        self.assertIn("ask_orchestrator will refuse to send", err.getvalue())


class RepliesTest(_Base):
    """read_replies returns only messages linked to questions we sent, and reads the inbox without marking it read."""

    def test_inbox_shape(self):
        server.check_allowed(server.build_inbox(H1))
        bad = [
            ["orchestration", "check", "--terminal", H1, "--peek", "--json"],
            ["orchestration", "check", "--terminal", H1, "--json"],
            ["orchestration", "check", "--terminal", H1, "--limit", "100", "--full", "--json"],
            ["bot", "inbox", "--terminal", H1, "--limit", "100", "--full", "--json"],
            ["orchestration", "inbox", "--json"],
            ["orchestration", "inbox", "--run", "run_x", "--limit", "100", "--full", "--json"],
            ["orchestration", "inbox", "--terminal", "run:run_x", "--limit", "100", "--full", "--json"],
            ["orchestration", "inbox", "--terminal", H1 + " x", "--limit", "100", "--full", "--json"],
            ["orchestration", "reply", "--id", "msg_abcdef", "--body", "x"],
        ]
        for a in bad:
            with self.subTest(a=a), self.assertRaises(server.Refused):
                server.check_allowed(a)
        for h in ("run:run_x", "term_x", "", "orca_session_id:00000000-0000-0000-0000-000000000000"):
            with self.subTest(h=h), self.assertRaises(server.Refused):
                server.build_inbox(h)

    def test_ask_remembers_sent_id_without_text(self):
        with mock.patch.dict(os.environ, {"ORCA_TERMINAL_HANDLE": H1}), \
                mock.patch.object(server, "run_orca", return_value={"messageId": "msg_aaaaaa111"}):
            server.do_ask_orchestrator("the subject", "the body text")
        sent = server._load_sent()
        self.assertEqual([(d["id"], d["handle"]) for d in sent], [("msg_aaaaaa111", H1)])
        stored = server.CFG.sent_file.read_text(encoding="utf-8")
        self.assertNotIn("the body text", stored)
        self.assertNotIn("the subject", stored)

    def test_only_linked_replies_returned(self):
        server._remember_sent("msg_aaaaaa111", H1)
        server._remember_sent("msg_bbbbbb222", H1)
        msgs = {"messages": [
            {"id": "msg_r1", "to_handle": H1, "thread_id": "msg_aaaaaa111", "subject": "Re: 1",
             "body": "reply one", "payload": json.dumps({"requestId": "msg_aaaaaa111",
                                                         "botAnswer": {"from": ORCH, "next": "secret plan"}}),
             "created_at": "2026-01-01T14:00:00Z"},
            {"id": "msg_r2", "to_handle": H1, "thread_id": None, "subject": "Re: 2",
             "body": "reply two", "payload": '{"requestId":"msg_bbbbbb222"}', "created_at": "2026-01-01T14:01:00Z"},
            {"id": "msg_x", "to_handle": H1, "thread_id": "msg_other", "subject": "other thing",
             "body": "unrelated letter", "payload": None, "created_at": "2026-01-01T14:02:00Z"},
            {"id": "msg_y", "to_handle": H2, "thread_id": "msg_aaaaaa111", "subject": "other terminal",
             "body": "another terminal's letter", "payload": None, "created_at": "2026-01-01T14:03:00Z"},
        ]}
        with mock.patch.object(server, "run_orca", return_value=msgs) as ro:
            out = server.do_read_replies()
        self.assertEqual(ro.call_args.args[0], server.build_inbox(H1))
        self.assertIn("reply one", out)
        self.assertIn("reply two", out)
        for secret in ("unrelated letter", "another terminal's letter", "secret plan", "other thing"):
            self.assertNotIn(secret, out)
        q = {d["questionId"]: d for d in json.loads(out)["questions"]}
        self.assertEqual(q["msg_aaaaaa111"]["replies"][0]["replyId"], "msg_r1")
        self.assertEqual(q["msg_aaaaaa111"]["replies"][0]["from"], ORCH)
        self.assertEqual(q["msg_bbbbbb222"]["replies"][0]["replyId"], "msg_r2")

    def test_no_sent_means_no_orca_call(self):
        with mock.patch.object(server, "run_orca") as ro:
            out = server.do_read_replies()
        ro.assert_not_called()
        self.assertIn("no questions", out)

    def test_inbox_failure_is_not_reported_as_no_reply_yet(self):
        server._remember_sent("msg_aaaaaa111", H1)      # H1's inbox cannot be read
        server._remember_sent("msg_bbbbbb222", H2)      # H2's inbox is fine and empty
        server._remember_sent("msg_cccccc333", H2)      # H2's inbox has a reply for this one

        def orca(args):
            if args[3] == H1:
                raise server.OrcaError("orca returned an error (code E_INBOX)", "detail " + SECRET_PATH)
            return {"messages": [_reply(H2, "msg_cccccc333", "the reply")]}
        with mock.patch.object(server, "run_orca", side_effect=orca):
            out = server._wrap("read_replies", server.do_read_replies)
        q = {d["questionId"]: d["replies"] for d in json.loads(out)["questions"]}
        self.assertIsInstance(q["msg_aaaaaa111"], str)
        self.assertIn("could not check", q["msg_aaaaaa111"])
        self.assertNotIn("no reply yet", q["msg_aaaaaa111"])
        self.assertEqual(q["msg_bbbbbb222"], "no reply yet")
        self.assertEqual(q["msg_cccccc333"][0]["body"], "the reply")
        self.assertEqual(len(json.loads(out)["errors"]), 1)
        self.assertNotIn("secret-folder", out)
        self.assertEqual((_last_log()["ok"], _last_log()["note"]), (False, "inbox_failed"))


def _reply(to, thread, body, mid="msg_r1"):
    return {"id": mid, "to_handle": to, "thread_id": thread, "subject": "Re", "body": body,
            "payload": None, "created_at": "2026-01-01T00:00:00Z"}


class WaitTest(_Base):
    """wait_reply reads the inbox only. Returns the reply when it arrives, otherwise "not yet"."""

    QID = "msg_wait000001"

    def setUp(self):
        super().setUp()
        server._remember_sent(self.QID, H1)
        self._p = [mock.patch.object(server, "POLL_SEC", 0.01), mock.patch.object(server, "WAIT_SEC", 0.2)]
        for x in self._p:
            x.start()

    def tearDown(self):
        for x in self._p:
            x.stop()

    def _run(self, qid=None):
        return asyncio.run(server.do_wait_reply(qid or self.QID))

    def test_interval_and_wait_limits(self):
        for x in self._p:
            x.stop()
        try:
            self.assertGreaterEqual(server.POLL_SEC, 3)
            self.assertLess(server.WAIT_SEC, 60)
            self.assertLessEqual(server.WAIT_CALLS_MAX, 10)
        finally:
            for x in self._p:
                x.start()

    def test_arrives_while_waiting(self):
        empty = {"messages": []}
        got = {"messages": [_reply(H1, self.QID, "the reply")]}
        with mock.patch.object(server, "run_orca", side_effect=[empty, empty, got]) as ro:
            out = self._run()
        self.assertIn('"replied"', out)
        self.assertIn("the reply", out)
        self.assertEqual(ro.call_count, 3)
        for c in ro.call_args_list:
            self.assertEqual(c.args[0], server.build_inbox(H1))

    def test_times_out_with_not_yet(self):
        with mock.patch.object(server, "run_orca", return_value={"messages": []}) as ro:
            out = self._run()
        self.assertIn('"not yet"', out)
        self.assertIn("wait_reply", out)
        self.assertGreaterEqual(ro.call_count, 2)

    def test_inbox_failure_is_not_reported_as_not_yet(self):
        for exc in (server.OrcaError("orca returned an error (code E_INBOX)", "detail " + SECRET_PATH),
                    subprocess.TimeoutExpired([SECRET_PATH], 30), OSError("denied " + SECRET_PATH)):
            with self.subTest(exc=type(exc).__name__), mock.patch.object(server, "run_orca", side_effect=exc) as ro:
                out = asyncio.run(server._await_wrap("wait_reply", server.do_wait_reply, self.QID))
                d = json.loads(out)
                self.assertEqual(d["status"], "check failed")
                self.assertNotEqual(d["status"], "not yet")
                self.assertEqual(ro.call_count, 1)                  # no polling against a broken inbox
                self.assertIn("do not send it again", d["nextSteps"])
                self.assertIn("Do not call wait_reply again now", d["nextSteps"])
                self.assertNotIn("wait_reply(question_id", d["nextSteps"])
                self.assertEqual(len(d["errors"]), 1)
                self.assertNotIn("secret-folder", out)
                self.assertEqual((_last_log()["ok"], _last_log()["note"]), (False, "inbox_failed"))

    def test_unlinked_letters_not_returned(self):
        msgs = {"messages": [_reply(H1, "msg_other00001", "unrelated letter"),
                             _reply(H2, self.QID, "another terminal's letter")]}
        with mock.patch.object(server, "run_orca", return_value=msgs):
            out = self._run()
        self.assertIn('"not yet"', out)
        self.assertNotIn("unrelated letter", out)
        self.assertNotIn("another terminal's letter", out)

    def test_unknown_question_refused_without_orca(self):
        with mock.patch.object(server, "run_orca") as ro:
            for q in ("msg_notsent0001", "bad id", "msg_x; rm"):
                with self.subTest(q=q), self.assertRaises(server.Refused):
                    self._run(q)
            ro.assert_not_called()

    def test_call_cap(self):
        with mock.patch.object(server, "run_orca", return_value={"messages": []}) as ro:
            for _ in range(server.WAIT_CALLS_MAX):
                self._run()
            before = ro.call_count
            out = self._run()
        self.assertIn("stopped waiting", out)
        self.assertEqual(ro.call_count, before)

    def test_ask_tells_next_steps(self):
        with mock.patch.dict(os.environ, {"ORCA_TERMINAL_HANDLE": H1}), \
                mock.patch.object(server, "run_orca", return_value={"messageId": "msg_ask0000001"}):
            out = server.do_ask_orchestrator("subject", "body")
        self.assertIn('"questionId": "msg_ask0000001"', out)
        self.assertIn("wait_reply", out)
        self.assertIn("Sent to", out)


class GateTest(unittest.TestCase):
    """The door: no key, wrong key or key in the URL get 401 and never reach the app.
    Too many wrong keys lock the door (429), even for the right key."""

    def setUp(self):
        from starlette.testclient import TestClient
        self.key = "k" * 64
        self.clock = FakeClock()
        self.limiter = server.AuthLimiter(3, 60, 300, clock=self.clock)
        self.client = TestClient(server.BearerGate(self._inner_app, self.key, self.limiter))
        self.reached = 0

    async def _inner_app(self, scope, receive, send):
        self.reached += 1
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    def _good(self):
        return self.client.post("/mcp", headers={"Authorization": "Bearer " + self.key})

    def test_refusals(self):
        cases = [
            {},
            {"Authorization": "Bearer wrong"},
            {"Authorization": "Basic " + self.key},
            {"Authorization": self.key},
        ]
        for h in cases:
            with self.subTest(h=h):
                self.assertEqual(self.client.post("/mcp", headers=h).status_code, 401)
                self.limiter.success()  # keep this test about 401 only
        self.assertEqual(self.client.post("/mcp?key=" + self.key).status_code, 401)
        self.assertEqual(self.client.post("/mcp?token=" + self.key,
                                          headers={"Authorization": "Bearer " + self.key}).status_code, 401)
        self.assertEqual(self.reached, 0)

    def test_right_key_passes(self):
        r = self._good()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.reached, 1)

    def test_lockout_after_wrong_keys(self):
        for _ in range(3):
            self.assertEqual(self.client.post("/mcp", headers={"Authorization": "Bearer nope"}).status_code, 401)
        r = self._good()
        self.assertEqual(r.status_code, 429)
        self.assertGreater(int(r.headers["retry-after"]), 0)
        self.assertEqual(self.client.post("/mcp", headers={"Authorization": "Bearer nope"}).status_code, 429)
        self.assertEqual(self.reached, 0)
        self.clock.t += 301
        self.assertEqual(self._good().status_code, 200)
        self.assertEqual(self.reached, 1)

    def test_missing_key_does_not_lock(self):
        for _ in range(10):
            self.assertEqual(self.client.post("/mcp").status_code, 401)
        self.assertEqual(self._good().status_code, 200)

    def test_key_in_url_counts_as_failure(self):
        for _ in range(3):
            self.client.post("/mcp?token=guess")
        self.assertEqual(self._good().status_code, 429)


HOME = str(Path.home())
USER = os.environ.get("USERNAME") or os.environ.get("USER") or ""
SECRET_PATH = HOME + os.sep + "secret-folder" + os.sep + "orca.exe"


class ErrorTextTest(_Base):
    """Errors that reach Claude never carry local paths, the account name or command lines.
    The full text is kept only in the local errors.log."""

    def _assert_clean(self, out):
        self.assertNotIn(HOME, out)
        self.assertNotIn(HOME.lower(), out.lower())
        self.assertNotIn("secret-folder", out)
        if len(USER) >= 3:
            self.assertNotIn(USER.lower(), out.lower())
        self.assertIn("error id", out)

    def _logged(self):
        return server.CFG.error_file.read_text(encoding="utf-8")

    def test_wrap_hides_exception_text(self):
        def boom():
            raise FileNotFoundError(2, "not found", SECRET_PATH)
        out = server._wrap("show_item", boom)
        self.assertTrue(out.startswith("Failed:"))
        self._assert_clean(out)
        self.assertIn("secret-folder", self._logged())

    def test_wrap_hides_unexpected_errors(self):
        def boom():
            raise ValueError("bad value near " + SECRET_PATH)
        out = server._wrap("show_item", boom)
        self._assert_clean(out)
        self.assertIn("ValueError", out)

    def test_await_wrap_hides_exception_text(self):
        async def boom():
            raise OSError("cannot open " + SECRET_PATH)
        out = asyncio.run(server._await_wrap("wait_reply", boom))
        self._assert_clean(out)
        self.assertIn("secret-folder", self._logged())

    def test_list_needs_you_hides_timeout_command_line(self):
        exc = subprocess.TimeoutExpired([SECRET_PATH, "bot", "item", "list"], 30)
        with mock.patch.object(server, "run_orca", side_effect=exc):
            out = server.do_list_needs_you()
        self._assert_clean(out)
        self.assertIn("did not answer in time", out)

    def test_read_replies_hides_errors(self):
        server._remember_sent("msg_err0000001", H1)
        with mock.patch.object(server, "run_orca", side_effect=OSError("denied: " + SECRET_PATH)):
            out = server.do_read_replies()
        self._assert_clean(out)

    def test_orca_error_message_stays_local(self):
        payload = json.dumps({"ok": False, "error": {"code": "E_FAIL",
                                                      "message": "cannot read " + SECRET_PATH}})
        fake = mock.Mock(stdout=payload, stderr="", returncode=1)
        with mock.patch("subprocess.run", return_value=fake):
            with self.assertRaises(server.OrcaError) as cm:
                server.run_orca(server.build_list(ORCH))
        self.assertIn("E_FAIL", cm.exception.public)
        self.assertNotIn("secret-folder", cm.exception.public)
        out = server._wrap("list", lambda: (_ for _ in ()).throw(cm.exception))
        self._assert_clean(out)
        self.assertIn("E_FAIL", out)
        self.assertIn("secret-folder", self._logged())

    def test_odd_error_code_not_shown(self):
        payload = json.dumps({"ok": False, "error": {"code": SECRET_PATH, "message": "x"}})
        fake = mock.Mock(stdout=payload, stderr="", returncode=1)
        with mock.patch("subprocess.run", return_value=fake):
            with self.assertRaises(server.OrcaError) as cm:
                server.run_orca(server.build_list(ORCH))
        self.assertNotIn("secret-folder", cm.exception.public)

    def test_unreadable_output_stays_local(self):
        fake = mock.Mock(stdout="Traceback: " + SECRET_PATH, stderr="", returncode=3)
        with mock.patch("subprocess.run", return_value=fake):
            with self.assertRaises(server.OrcaError) as cm:
                server.run_orca(server.build_list(ORCH))
        self.assertNotIn("secret-folder", cm.exception.public)
        self.assertIn("secret-folder", cm.exception.detail)

    def test_redact_home_folder(self):
        with mock.patch.dict(os.environ, {"USERNAME": "", "USER": ""}):
            s = server._redact("at " + HOME + os.sep + "x and " + HOME.upper())
        self.assertEqual(s, "at ~" + os.sep + "x and ~")

    def test_redact_account_name(self):
        with mock.patch.dict(os.environ, {"USERNAME": "someone", "USER": ""}):
            self.assertEqual(server._redact("user SomeOne here"), "user <user> here")
        with mock.patch.dict(os.environ, {"USERNAME": "ab", "USER": ""}):
            self.assertEqual(server._redact("tab about"), "tab about")  # too short to hide safely


if __name__ == "__main__":
    unittest.main()
