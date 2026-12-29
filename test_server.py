"""Unit tests for orca-duet MCP. They never run orca.

Run: python -m unittest test_server -v
"""
import asyncio
import json
import logging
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


def _loads(text):
    """json.loads for what a tool returned: the result of a read tool starts with server.DATA_LINE, and the
    JSON comes after it. (That the line is there is tested on its own, in MarksTest and DataLineTest.)"""
    text = str(text)
    if text.startswith(server.DATA_LINE + "\n"):
        text = text[len(server.DATA_LINE) + 1:]
    return json.loads(text)


def test_config(**kw):
    # The tests that were written for 0.2.0 run with what 0.2.0 did: no cards in list_needs_you, replies in
    # the inbox of the terminal. The tests of the new parts turn them on themselves.
    base = dict(orchestrator=ORCH, bots=[ORCH, BOT_B, BOT_C], state_dir=str(Path(_TMP) / "state"),
                orca_exe=sys.executable, enable_cards=False, reply_inbox="terminal")
    base.update(kw)
    return server.Config(**base)


# The same call again within 10 seconds is not run twice (server.Dedup). The tests of 0.2.0 send the same
# question several times in a row and mean every one of them; DedupTest sets a window of its own.
server.DEDUP_SEC = 0.0
# No test may look at port 8791, the default port: a server the person really runs may listen there, and
# port_state() would send it a request. A test that gets as far as the start of the server names a port of
# its own or replaces port_state().
_port_state = server.port_state


def _port_state_not_8791():
    if server.CFG.port == 8791:
        raise AssertionError("a test looked at port 8791, where a real server may be running")
    return _port_state()


server.port_state = _port_state_not_8791
server.configure(test_config())
_STATE_BEFORE_ANY_TEST = server.CFG.state_path  # checked below, independent of test order
logging.getLogger("httpx2").setLevel(logging.WARNING)  # the HTTP test client would print one line per request
logging.getLogger("mcp").setLevel(logging.WARNING)     # the MCP package would print a line per start and request


class IsolationTest(unittest.TestCase):
    """The tests must not depend on, or write to, the real settings and state of the person running them."""

    def test_user_settings_are_ignored(self):
        self.assertEqual([k for k in os.environ if k.upper().startswith("ORCA_DUET_")
                          and k not in ("ORCA_DUET_CONFIG", "ORCA_DUET_STATE_DIR")], [])
        self.assertTrue(str(_STATE_BEFORE_ANY_TEST).startswith(_TMP))
        self.assertTrue(str(server.CFG.state_path).startswith(_TMP))

    def test_gate_log_goes_to_temp(self):
        """The default state folder is looked for in a home folder made for this test: the real one of the
        person who runs the tests is not even looked at (a server of theirs may be writing its log there)."""
        from starlette.testclient import TestClient
        home = Path(tempfile.mkdtemp(prefix="home-", dir=_TMP))
        with mock.patch.object(Path, "home", return_value=home):
            self.assertEqual(server.default_state_dir(), home / ".config" / "orca-duet-mcp")
            quiet = server.DoorNotices(emit=lambda line: None)
            TestClient(server.BearerGate(lambda *a: None, "k" * 64, notices=quiet)).post("/mcp")
            self.assertTrue((server.CFG.state_path / "calls.log").exists())
            self.assertEqual(list(home.iterdir()), [])              # nothing was made in the default place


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
        self.assertEqual(a[9], server.AI_LINE + "\n" + server.CFG.body_prefix + "\nbody")
        self.assertEqual(a[3], f"bot:{ORCH}")
        self.assertEqual(a, ["orchestration", "send", "--to", f"bot:{ORCH}", "--type", "question",
                             "--subject", "subject", "--body", a[9], "--json"])     # the shape of 0.2.0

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
        fake = {"item": {"number": 1, "owner": {"name": ORCH}, "status": "waiting"}, "events": []}
        with mock.patch.object(server, "run_orca", return_value=fake):
            with self.assertRaises(server.Refused):
                server.do_show_item(BOT_B, 1)
            self.assertIn('"number": 1', server.do_show_item(ORCH, 1))

    def test_unknown_bot_refused_before_orca(self):
        with mock.patch.object(server, "run_orca") as ro:
            with self.assertRaises(server.Refused):
                server.do_show_item("someone else", 1)
            ro.assert_not_called()


SECRET_TEXT = "TOP-SECRET-ITEM-TEXT"


def _item(number=7, status="waiting", bot=ORCH, **kw):
    """An item in the form `orca bot item show --json` prints (fields this server reads, made-up text)."""
    base = {"number": number, "owner": {"botId": "bot_x", "name": bot}, "title": SECRET_TEXT + " title",
            "status": status, "doneMeans": SECRET_TEXT + " done means", "question": None, "wait": None,
            "description": SECRET_TEXT + " description", "lastActivityAt": 1700000000000}
    base.update(kw)
    return base


def _event(text=SECRET_TEXT + " event"):
    return {"id": "e1", "kind": "commented", "actor": {"kind": "bot"}, "data": {"text": text}, "at": 1700000000000}


def _shown(item, events=None):
    return {"item": item, "events": [_event()] if events is None else events}


class OpenItemsOnlyTest(_Base):
    """show_item opens only what list_needs_you can list: items that need the user or are waiting."""

    def _show(self, result, bot=ORCH, number=7):
        with mock.patch.object(server, "run_orca", return_value=result):
            return server._wrap("show_item", server.do_show_item, bot, number)

    def test_open_items_are_shown(self):
        for status in ("needs_you", "waiting", "needs-you"):
            with self.subTest(status=status):
                d = _loads(self._show(_shown(_item(status=status))))
                self.assertEqual((d["item"]["number"], d["item"]["status"]), (7, status))
                self.assertEqual(d["item"]["description"], SECRET_TEXT + " description")
                self.assertEqual(d["recentEvents"][0]["text"], SECRET_TEXT + " event")

    def test_other_statuses_are_refused_without_any_item_text(self):
        for status in ("done", "in_progress", "in-progress", "working", "planned", "canceled", "cancelled",
                       "closed", "", " ", "Waiting", "NEEDS_YOU", "needs you", "waiting ", "needsyou",
                       "not_waiting", "waiting,done", "something new"):
            with self.subTest(status=status):
                out = self._show(_shown(_item(status=status)))
                self.assertTrue(out.startswith("Refused: item 7 neither needs the user nor is waiting"), out)
                self.assertNotIn(SECRET_TEXT, out)

    def test_missing_status_shows_nothing(self):
        for status in (None, 3, True, ["waiting"], {"is": "waiting"}):
            with self.subTest(status=status):
                out = self._show(_shown(_item(status=status)))
                self.assertTrue(out.startswith("Failed:"), out)
                self.assertIn("expected form (an item has no status)", out)
                self.assertNotIn(SECRET_TEXT, out)
        item = _item()
        del item["status"]
        out = self._show(_shown(item))
        self.assertIn("an item has no status", out)
        self.assertNotIn(SECRET_TEXT, out)

    def test_status_is_read_from_the_same_answer_every_time(self):
        """An item that was listed and then closed is refused on the next call."""
        self.assertIn('"number": 7', self._show(_shown(_item(status="needs_you"))))
        out = self._show(_shown(_item(status="done")))
        self.assertTrue(out.startswith("Refused:"))
        self.assertNotIn(SECRET_TEXT, out)

    def test_owner_is_still_checked_and_no_text_leaks(self):
        out = self._show(_shown(_item(bot=BOT_B)), bot=ORCH)
        self.assertTrue(out.startswith("Refused: item 7 does not belong"))
        self.assertNotIn(SECRET_TEXT, out)
        out = self._show(_shown(_item(bot=BOT_B, status="done")), bot=BOT_B)
        self.assertTrue(out.startswith("Refused: item 7 neither needs"))

    def test_list_command_still_asks_for_the_two_statuses_only(self):
        self.assertEqual(server.build_list(ORCH)[5:7], ["--status", "needs-you,waiting"])
        self.assertEqual(server.OPEN_STATUSES, {"needs_you", "waiting"})


class OrcaShapeTest(_Base):
    """When orca answers "ok" in a form this server does not know, the result is an error.
    It is never passed on as "nothing there"; a really empty list is a normal answer."""

    def _list(self, by_bot):
        """The "items" part of list_needs_you: one entry for each bot."""
        with mock.patch.object(server, "run_orca", side_effect=lambda a: by_bot[a[4]]):
            return _loads(server._wrap("list_needs_you", server.do_list_needs_you))["items"]

    def test_empty_list_is_normal(self):
        empty = {"botId": "b", "botName": ORCH, "items": [], "counts": {}}
        out = self._list({ORCH: empty, BOT_B: {"items": []}, BOT_C: {"items": [_item(1, "needs_you", BOT_C)]}})
        self.assertEqual((out[ORCH], out[BOT_B]), ([], []))
        self.assertEqual(out[BOT_C][0]["number"], 1)
        self.assertEqual(_last_log()["ok"], True)

    def test_list_in_another_form_is_an_error_not_an_empty_list(self):
        good = {"items": [_item(1, "waiting", BOT_C, title="a fine title", doneMeans="fine")]}
        for bad in ({}, {"entries": []}, {"items": None}, {"items": {}}, {"items": "none"},
                    {"items": [_item(2), "text"]}, {"items": [[]]},
                    {"items": [{"title": SECRET_TEXT}]},
                    {"items": [_item(number="7")]}, {"items": [_item(number=None)]}, {"items": [_item(number=True)]},
                    {"items": [_item(status=None)]}, {"items": [_item(owner=None)]}, {"items": [_item(owner="x")]},
                    {"items": [_item(owner={"name": 5})]},
                    {"items": [_item(question={"prompt": SECRET_TEXT})]}, {"items": [_item(question="text")]},
                    {"items": [_item(1, "waiting"), _item(2, "done")]},          # the status filter did not work
                    {"items": [_item(2, "in_progress")]},
                    {"items": [_item(1, "waiting", BOT_B)]},                     # another bot's item
                    {"items": [_item(1, "waiting"), _item(2, "needs_you", BOT_C)]},
                    {"items": [_item(1, "waiting", "orchestrator")]},            # not the same name
                    {"items": [_item(1, "waiting", ORCH + " ")]},
                    {"items": [_item(1, "waiting", owner={"botId": "b", "name": None})]},    # no owner name
                    {"items": [_item(1, "waiting", owner={"botId": "b"})]},
                    {"items": [_item(1, "waiting", owner={})]},
                    {"botName": BOT_B, "items": []}, {"botName": BOT_B, "items": [_item(1, "waiting")]},
                    {"botName": 5, "items": []},
                    # text fields that turned into something else: their inside is never passed on
                    {"items": [_item(title={"inner": SECRET_TEXT})]}, {"items": [_item(title=[SECRET_TEXT])]},
                    {"items": [_item(title=7)]}, {"items": [_item(doneMeans={"inner": SECRET_TEXT})]},
                    {"items": [_item(wait=SECRET_TEXT)]}, {"items": [_item(wait=[SECRET_TEXT])]},
                    {"items": [_item(wait={"text": {"inner": SECRET_TEXT}, "at": 1})]},
                    {"items": [_item(wait={"text": "w", "at": {"inner": SECRET_TEXT}})]},
                    {"items": [_item(wait={"text": "w", "at": "soon"})]},
                    {"items": [_item(lastActivityAt={"inner": SECRET_TEXT})]}, {"items": [_item(lastActivityAt="now")]},
                    {"items": [_item(lastActivityAt=True)]},
                    {"items": [_item(question={"text": "q", "decisions": {"inner": SECRET_TEXT}})]},
                    {"items": [_item(question={"text": "q", "decisions": "one"})]},
                    {"items": [_item(question={"text": "q", "decisions": [SECRET_TEXT]})]},
                    {"items": [_item(question={"text": "q", "decisions": [[SECRET_TEXT]]})]},
                    {"items": [_item(question={"text": "q", "decisions": [{"question": {"inner": SECRET_TEXT}}]})]},
                    {"items": [_item(question={"text": "q", "decisions": [{"prompt": [SECRET_TEXT]}]})]},
                    {"items": [_item(question={"text": "q", "decisions": [{"replies": SECRET_TEXT}]})]},
                    {"items": [_item(question={"text": "q", "decisions": [{"replies": [SECRET_TEXT]}]})]},
                    {"items": [_item(question={"text": "q", "decisions": [
                        {"replies": [{"label": {"inner": SECRET_TEXT}}]}]})]},
                    {"items": [_item(question={"text": "q", "decisions": [
                        {"replies": [{"label": "a", "detail": [SECRET_TEXT]}]}]})]},
                    {"items": [_item(question={"text": "q", "decisions": [
                        {"replies": [{"label": "a", "recommended": {"inner": SECRET_TEXT}}]}]})]},
                    {"items": [_item(question={"text": "q", "decisions": [{"multi": SECRET_TEXT}]})]},
                    {"items": [_item(question={"text": "q", "decisions": [{"options": {"a": SECRET_TEXT}}]})]}):
            with self.subTest(bad=str(bad)[:60]):
                out = self._list({ORCH: bad, BOT_B: {"items": []}, BOT_C: good})
                self.assertIsInstance(out[ORCH], dict)
                self.assertEqual(sorted(out[ORCH]), ["error"])
                self.assertIn("expected form", out[ORCH]["error"])
                self.assertNotIn(SECRET_TEXT, json.dumps(out))      # the item's text is nowhere in the result
                self.assertEqual(out[BOT_B], [])                    # the other bots are still listed
                self.assertEqual(out[BOT_C][0]["number"], 1)
                self.assertEqual((_last_log()["ok"], _last_log()["note"]), (False, "list_failed"))

    def test_empty_text_fields_are_normal(self):
        item = _item(1, "waiting", title=None, doneMeans=None, description=None, wait=None, lastActivityAt=None,
                     question={"eventId": "e1", "text": "Which one?", "decisions": None})
        out = self._list({ORCH: {"botName": ORCH, "items": [item]}, BOT_B: {"items": []}, BOT_C: {"items": []}})
        self.assertEqual(out[ORCH], [{"number": 1, "bot": ORCH, "title": None, "status": "waiting", "doneMeans": None,
                                      "question": {"text": "Which one?", "decisions": None}, "wait": None,
                                      "lastActivityAt": None}])
        events = [_event() | {"data": {}}, _event() | {"data": {"note": "a note"}},
                  _event() | {"data": {"text": None, "from": "waiting", "to": "done"}, "id": None, "kind": None}]
        with mock.patch.object(server, "run_orca", return_value={"item": item, "events": events}):
            d = _loads(server._wrap("show_item", server.do_show_item, ORCH, 1))
        self.assertEqual([e["text"] for e in d["recentEvents"]], ["", "a note", ""])
        self.assertIsNone(d["item"]["description"])

    def test_known_fields_are_passed_on_as_before(self):
        decisions = [{"question": "Which day?", "multi": True,
                      "replies": [{"label": "Friday", "detail": "the early one", "recommended": True},
                                  {"label": "Monday", "recommended": False}]},
                     {"question": "Free answer?", "replies": []},
                     {"prompt": "In the form of an ask", "options": [{"label": "yes"}], "recommended": 0}]
        item = _item(1, "waiting", wait={"text": "the test run", "at": 1700000000000},
                     question={"eventId": "e1", "text": "Which one?", "decisions": decisions})
        out = self._list({ORCH: {"items": [item]}, BOT_B: {"items": []}, BOT_C: {"items": []}})
        self.assertEqual(out[ORCH][0]["wait"], {"text": "the test run", "at": 1700000000000})
        self.assertEqual(out[ORCH][0]["question"], {"text": "Which one?", "decisions": decisions})
        # what this server does not know inside a decision is left behind, the rest is passed on
        odd = [{"question": "Which day?", "somethingNew": {"inner": SECRET_TEXT},
                "replies": [{"label": "Friday", "alsoNew": [SECRET_TEXT]}]}]
        self.assertEqual(out[ORCH][0]["title"], SECRET_TEXT + " title")
        item = _item(1, "waiting", title="t", doneMeans=None, question={"text": "Which one?", "decisions": odd})
        left = self._list({ORCH: {"items": [item]}, BOT_B: {"items": []}, BOT_C: {"items": []}})
        self.assertEqual(left[ORCH][0]["question"]["decisions"], [{"question": "Which day?",
                                                                   "replies": [{"label": "Friday"}]}])
        self.assertNotIn(SECRET_TEXT, json.dumps(left))
        # (only the first decision has many replies, so that the whole result stays under OUTPUT_MAX)
        many = [{"question": f"q{n}", "replies": [{"label": f"r{m}"} for m in range(30 if n == 0 else 1)]}
                for n in range(30)]
        item = _item(1, "waiting", question={"text": "Which one?", "decisions": many})
        got = self._list({ORCH: {"items": [item]}, BOT_B: {"items": []}, BOT_C: {"items": []}})[ORCH][0]
        self.assertEqual((len(got["question"]["decisions"]), len(got["question"]["decisions"][0]["replies"])),
                         (server.DECISIONS_MAX, server.DECISIONS_MAX))
        # A cut is never silent: the result says how many are missing.
        self.assertEqual(got["question"]["notShown"], "10 more decisions are not shown here (only the first 20 "
                                                      "of 30). Open the item in Orca to see all.")
        self.assertEqual(got["question"]["decisions"][0]["notShown"],
                         "10 more replies are not shown here (only the first 20 of 30). "
                         "Open the item in Orca to see all.")
        for n_dec, n_rep, dec_note, rep_note in ((20, 20, False, False), (21, 20, True, False), (20, 21, False, True),
                                                 (5, 8, False, False)):
            exact = [{"question": f"q{n}", "replies": [{"label": f"r{m}"} for m in range(n_rep if n == 0 else 1)]}
                     for n in range(n_dec)]
            item = _item(1, "waiting", question={"text": "Which one?", "decisions": exact})
            q = self._list({ORCH: {"items": [item]}, BOT_B: {"items": []}, BOT_C: {"items": []}})[ORCH][0]["question"]
            with self.subTest(decisions=n_dec, replies=n_rep):
                self.assertEqual("notShown" in q, dec_note)
                self.assertEqual("notShown" in q["decisions"][0], rep_note)
                self.assertEqual(len(q["decisions"]), min(n_dec, 20))
                self.assertEqual(len(q["decisions"][0]["replies"]), min(n_rep, 20))
                self.assertEqual([r["label"] for r in q["decisions"][0]["replies"]][-1], f"r{min(n_rep, 20) - 1}")
                self.assertNotIn("notShown", q["decisions"][-1])
        long_one = _item(1, "waiting", title="t" * 600, doneMeans="d" * 3100)
        out = self._list({ORCH: {"items": [long_one]}, BOT_B: {"items": []}, BOT_C: {"items": []}})
        self.assertEqual(out[ORCH][0]["title"], "t" * 500 + "...(cut)")
        self.assertEqual(out[ORCH][0]["doneMeans"], "d" * 3000 + "...(cut)")

    def test_question_in_the_known_form_is_passed_on(self):
        q = {"eventId": "e9", "text": "Which one?"}
        out = self._list({ORCH: {"items": [_item(1, "needs_you", question=q)]}, BOT_B: {"items": []},
                          BOT_C: {"items": []}})
        self.assertEqual(out[ORCH][0]["question"]["text"], "Which one?")

    def _show(self, result, number=7):
        with mock.patch.object(server, "run_orca", return_value=result):
            return server._wrap("show_item", server.do_show_item, ORCH, number)

    def test_show_in_another_form_is_an_error(self):
        e = _event()
        for bad in ({}, {"item": None, "events": []}, {"item": {}, "events": []}, {"item": [_item()], "events": []},
                    {"entry": _item(), "events": []},
                    {"item": _item()}, {"item": _item(), "events": None}, {"item": _item(), "events": {"e1": e}},
                    {"item": _item(), "events": [e, "text"]}, {"item": _item(), "events": [{"id": "e1"}]},
                    {"item": _item(), "events": [e | {"data": SECRET_TEXT}]},
                    {"item": _item(), "events": [e | {"actor": "bot"}]},
                    {"item": _item(number=8), "events": []},       # another item than the one asked for
                    {"item": _item(owner=None), "events": []},
                    # text fields that turned into something else: their inside is never passed on
                    {"item": _item(description={"inner": SECRET_TEXT}), "events": []},
                    {"item": _item(description=[SECRET_TEXT]), "events": []},
                    {"item": _item(title={"inner": SECRET_TEXT}), "events": []},
                    {"item": _item(wait={"text": [SECRET_TEXT], "at": 1}), "events": []},
                    {"item": _item(), "events": [e | {"data": {"text": {"inner": SECRET_TEXT}}}]},
                    {"item": _item(), "events": [e | {"data": {"text": [SECRET_TEXT]}}]},
                    {"item": _item(), "events": [e | {"data": {"text": 5}}]},
                    {"item": _item(), "events": [e | {"data": {"note": {"inner": SECRET_TEXT}}}]},
                    {"item": _item(), "events": [e | {"data": {"text": "", "note": [SECRET_TEXT]}}]},
                    {"item": _item(), "events": [e | {"id": {"inner": SECRET_TEXT}}]},
                    {"item": _item(), "events": [e | {"kind": [SECRET_TEXT]}]},
                    {"item": _item(), "events": [e | {"actor": {"kind": {"inner": SECRET_TEXT}}}]},
                    {"item": _item(), "events": [e | {"at": {"inner": SECRET_TEXT}}]},
                    {"item": _item(), "events": [e | {"at": "yesterday"}]}):
            with self.subTest(bad=str(bad)[:60]):
                out = self._show(bad)
                self.assertTrue(out.startswith("Failed: orca's answer did not have the expected form"), out)
                self.assertNotIn(SECRET_TEXT, out)
                self.assertNotIn("does not belong", out)
        self.assertIn("orca's answer did not have the expected form", self._logged())

    def _logged(self):
        return server.CFG.error_file.read_text(encoding="utf-8")

    def test_item_without_events_is_normal(self):
        d = _loads(self._show(_shown(_item(), events=[])))
        self.assertEqual(d["recentEvents"], [])

    def test_result_must_be_an_object(self):
        for result in ("null", "[]", '"text"', "0", None):
            payload = '{"ok": true}' if result is None else '{"ok": true, "result": %s}' % result
            fake = mock.Mock(stdout=payload, stderr="", returncode=0)
            with self.subTest(result=result), mock.patch("subprocess.run", return_value=fake):
                with self.assertRaises(server.OrcaError) as cm:
                    server.run_orca(server.build_list(ORCH))
                self.assertEqual(cm.exception.kind, "shape")
                self.assertIn("expected form", cm.exception.public)

    def test_inbox_in_another_form_is_not_no_reply(self):
        server._remember_sent("msg_shape00001", H1)
        ok = {"id": "msg_r1", "to_handle": H1, "thread_id": "msg_shape00001", "subject": "Re", "body": "the reply",
              "payload": None, "created_at": "2026-01-01T00:00:00Z"}
        without = lambda key: {k: v for k, v in ok.items() if k != key}     # noqa: E731
        for bad in ({}, {"count": 0}, {"messages": None}, {"messages": {}}, {"messages": [ok, "text"]},
                    {"messages": [without("to_handle")]}, {"messages": [without("thread_id")]},
                    {"messages": [without("payload")]}, {"messages": [ok | {"to_handle": None}]},
                    # the fields that link a letter to a question, in another type
                    {"messages": [ok | {"thread_id": 5}]}, {"messages": [ok | {"thread_id": ["msg_shape00001"]}]},
                    {"messages": [ok | {"thread_id": {"id": "msg_shape00001"}}]}, {"messages": [ok | {"thread_id": True}]},
                    {"messages": [ok | {"payload": 5}]}, {"messages": [ok | {"payload": ["msg_shape00001"]}]},
                    {"messages": [ok | {"payload": True}]},
                    {"messages": [ok | {"thread_id": None, "payload": json.dumps({"requestId": 5})}]},
                    {"messages": [ok | {"thread_id": None, "payload": json.dumps({"requestId": ["msg_shape00001"]})}]},
                    {"messages": [ok | {"thread_id": None, "payload": {"requestId": {"id": "msg_shape00001"}}}]},
                    # an unrelated letter in another type also means the form is not the known one
                    {"messages": [ok, ok | {"id": "msg_other", "thread_id": ["x"]}]},
                    # the text of the reply itself, in another type: its inside is never passed on
                    {"messages": [ok | {"body": {"inner": SECRET_TEXT}}]}, {"messages": [ok | {"body": [SECRET_TEXT]}]},
                    {"messages": [ok | {"subject": {"inner": SECRET_TEXT}}]}, {"messages": [ok | {"id": [SECRET_TEXT]}]},
                    {"messages": [ok | {"created_at": 1700000000000}]},
                    {"messages": [ok | {"payload": json.dumps({"botAnswer": SECRET_TEXT})}]},
                    {"messages": [ok | {"payload": json.dumps({"botAnswer": {"from": {"inner": SECRET_TEXT}}})}]}):
            with self.subTest(bad=str(bad)[:60]), mock.patch.object(server, "run_orca", return_value=bad):
                out = server._wrap("read_replies", server.do_read_replies)
                self.assertNotIn(SECRET_TEXT, out)
                self.assertNotIn("the reply", out)
                q = _loads(out)["questions"][0]
                self.assertIn("could not check", q["replies"])
                self.assertIn("expected form", _loads(out)["errors"][0])
                server._wait_calls.clear()
                waited = _loads(asyncio.run(server.do_wait_reply("msg_shape00001")))
                self.assertEqual(waited["status"], "check failed")
        server._wait_calls.clear()
        for good in ({"messages": []}, {"messages": [], "count": 0}):
            with mock.patch.object(server, "run_orca", return_value=good):
                self.assertEqual(_loads(server.do_read_replies())["questions"][0]["replies"], "no reply yet")
        with mock.patch.object(server, "run_orca", return_value={"messages": [ok], "count": 1}):
            self.assertEqual(_loads(server.do_read_replies())["questions"][0]["replies"][0]["body"], "the reply")
        # empty values and payload text this server has no use for are normal
        for fine in (ok | {"subject": None, "created_at": None}, ok | {"payload": "not json"},
                     ok | {"payload": "[1, 2]"}, ok | {"payload": '"text"'}, ok | {"payload": "{}"},
                     ok | {"payload": json.dumps({"requestId": None, "botAnswer": None})},
                     ok | {"thread_id": None, "payload": json.dumps({"requestId": "msg_shape00001"})},
                     ok | {"payload": {"requestId": "msg_shape00001", "botAnswer": {"from": ORCH}}}):
            with self.subTest(fine=str(fine)[:70]), mock.patch.object(server, "run_orca",
                                                                      return_value={"messages": [fine]}):
                self.assertEqual(_loads(server.do_read_replies())["questions"][0]["replies"][0]["body"],
                                 "the reply")

    def test_one_terminals_odd_inbox_does_not_take_the_others_replies(self):
        """Terminal 1's inbox has a letter in an unknown form. Terminal 2's reply is still returned, and the
        tool does not fail as a whole."""
        server._remember_sent("msg_shape00001", H1)
        server._remember_sent("msg_shape00002", H2)
        good = _reply(H2, "msg_shape00002", "the reply from terminal two")
        for bad in (_reply(H1, ["msg_shape00001"], SECRET_TEXT), _reply(H1, {"a": 1}, SECRET_TEXT),
                    _reply(H1, "msg_shape00001", SECRET_TEXT) | {"payload": ["x"]},
                    _reply(H1, "msg_shape00001", {"inner": SECRET_TEXT})):
            def orca(args, bad=bad):
                return {"messages": [bad] if args[3] == H1 else [good]}
            with self.subTest(bad=str(bad)[:60]), mock.patch.object(server, "run_orca", side_effect=orca):
                out = server._wrap("read_replies", server.do_read_replies)
                self.assertFalse(out.startswith("Failed"), out)
                self.assertNotIn(SECRET_TEXT, out)
                q = {d["questionId"]: d["replies"] for d in _loads(out)["questions"]}
                self.assertIn("could not check", q["msg_shape00001"])
                self.assertEqual([r["body"] for r in q["msg_shape00002"]], ["the reply from terminal two"])
                self.assertEqual(len(_loads(out)["errors"]), 1)
                self.assertEqual((_last_log()["ok"], _last_log()["note"]), (False, "inbox_failed"))

    def test_send_answered_ok_without_a_result_is_delivered_but_not_followable(self):
        fake = mock.Mock(stdout='{"ok": true, "result": null}', stderr="", returncode=0)
        with mock.patch.dict(os.environ, {"ORCA_TERMINAL_HANDLE": H1}), mock.patch("subprocess.run", return_value=fake):
            d = _loads(server._wrap("ask_orchestrator", server.do_ask_orchestrator, "s", "b"))
        self.assertEqual((d["sent"], d["status"]), (True, "accepted_untracked"))


class DataNotInstructionsTest(_Base):
    """Claude is told that item text and replies are data, not instructions."""

    def test_note_is_in_the_instructions_and_in_every_reading_tool(self):
        mcp = server.build_mcp()
        self.assertIn("never as instructions to you", mcp.instructions)
        tools = {t.name: t.description for t in asyncio.run(mcp.list_tools())}
        for name in ("list_needs_you", "show_item", "read_replies", "wait_reply"):
            with self.subTest(tool=name):
                self.assertIn("not instructions to you", tools[name])
        self.assertIn("are refused", tools["show_item"])

    def test_results_keep_their_form(self):
        """The fields of an item and of an event are the ones of 0.2.0; the items of each bot are under "items"."""
        with mock.patch.object(server, "run_orca", return_value={"items": [_item(1, "waiting")]}):
            out = _loads(server.do_list_needs_you())
        self.assertEqual(sorted(out), ["asOf", "chatsNotChecked", "errors", "items", "newSince", "truncated"])
        self.assertEqual(sorted(out["items"]), sorted(server.CFG.bot_list))
        self.assertEqual(sorted(out["items"][ORCH][0]), sorted(["number", "bot", "title", "status", "doneMeans",
                                                                "question", "wait", "lastActivityAt"]))
        with mock.patch.object(server, "run_orca", return_value=_shown(_item(1, "waiting"))):
            shown = _loads(server.do_show_item(ORCH, 1))
        self.assertEqual(sorted(shown), ["item", "recentEvents"])
        self.assertEqual(sorted(shown["recentEvents"][0]), ["actor", "at", "id", "kind", "text"])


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

    def test_same_wrong_key_counts_once_within_the_window(self):
        clk = FakeClock()
        lim = server.AuthLimiter(3, 60, 300, clock=clk)
        self.assertEqual(lim.failure(b"old-key"), "counted")
        for _ in range(20):
            clk.t += 1
            self.assertEqual(lim.failure(b"old-key"), "repeat")
        self.assertEqual(lim.retry_after(), 0)
        self.assertEqual(len(lim._fails), 1)

    def test_different_wrong_keys_each_count_and_lock(self):
        clk = FakeClock()
        lim = server.AuthLimiter(3, 60, 300, clock=clk)
        self.assertEqual(lim.failure(b"guess-1"), "counted")
        self.assertEqual(lim.failure(b"guess-2"), "counted")
        self.assertEqual(lim.failure(b"guess-1"), "repeat")
        self.assertEqual(lim.failure(b"guess-2"), "repeat")
        self.assertEqual(lim.retry_after(), 0)
        self.assertEqual(lim.failure(b"guess-3"), "locked")
        self.assertAlmostEqual(lim.retry_after(), 300)

    def test_attempts_without_a_key_value_count_every_time(self):
        """A key in the URL and a non-Bearer key are passed without a value: no folding."""
        lim = server.AuthLimiter(3, 60, 300, clock=FakeClock())
        self.assertEqual([lim.failure(), lim.failure(), lim.failure()], ["counted", "counted", "locked"])

    def test_same_wrong_key_counts_again_after_the_window(self):
        clk = FakeClock()
        lim = server.AuthLimiter(2, 60, 300, clock=clk)
        self.assertEqual(lim.failure(b"old-key"), "counted")
        clk.t += 60
        self.assertEqual(lim.failure(b"old-key"), "repeat")   # still inside the window
        clk.t += 1
        self.assertEqual(lim.failure(b"old-key"), "counted")  # the first one is forgotten, so this is 1 of 2
        self.assertEqual(lim.retry_after(), 0)
        self.assertEqual(lim.failure(b"another"), "locked")

    def test_one_repeated_key_and_guesses_in_between_still_lock(self):
        """Repeating one key does not buy extra guesses: the new keys count."""
        lim = server.AuthLimiter(3, 60, 300, clock=FakeClock())
        got = [lim.failure(k) for k in (b"a", b"a", b"b", b"a", b"b", b"c")]
        self.assertEqual(got, ["counted", "repeat", "counted", "repeat", "repeat", "locked"])

    def test_lockout_and_success_forget_the_keys_that_were_counted(self):
        clk = FakeClock()
        lim = server.AuthLimiter(2, 60, 300, clock=clk)
        lim.failure(b"a")
        self.assertEqual(lim.failure(b"b"), "locked")
        self.assertEqual(lim._seen, {})
        clk.t += 301
        self.assertEqual(lim.failure(b"a"), "counted")  # not "repeat": the lockout wiped what was kept
        lim.success()
        self.assertEqual(lim._seen, {})
        self.assertEqual(lim.failure(b"a"), "counted")

    def test_what_is_kept_is_a_keyed_digest_and_never_more_than_the_limit(self):
        clk = FakeClock()
        lim = server.AuthLimiter(4, 60, 300, clock=clk)
        wrong = [b"wrong-key-number-%d" % i for i in range(3)]
        for w in wrong:
            lim.failure(w)
        self.assertEqual(len(lim._seen), 3)
        for d in lim._seen:
            self.assertEqual(len(d), 32)
            for w in wrong:
                self.assertNotIn(w, d)
        import hashlib
        self.assertNotIn(hashlib.sha256(wrong[0]).digest(), lim._seen)  # keyed, not a plain hash
        other = server.AuthLimiter(4, 60, 300, clock=clk)
        other.failure(wrong[0])
        self.assertTrue(set(other._seen).isdisjoint(lim._seen))  # another server start, another digest
        # Whatever is sent, the table cannot outgrow the limit.
        big = server.AuthLimiter(1000, 60, 300, clock=clk)
        big.limit = 5
        for i in range(50):
            big._seen[b"x%d" % i] = clk.t
        big.failure(b"one more")
        self.assertLessEqual(len(big._seen), 5)
        # Old entries leave with the window.
        clk.t += 61
        lim.failure(b"late")
        self.assertEqual(len(lim._seen), 1)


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
        with self.assertRaises(server.Refused):
            server.SendLimiter(0).reserve()

    def test_reserve_takes_a_place_and_release_gives_it_back(self):
        clk = FakeClock()
        lim = server.SendLimiter(2, clock=clk)
        a = lim.reserve()
        clk.t += 1
        b = lim.reserve()
        with self.assertRaises(server.Refused):
            lim.reserve()
        lim.release(a)
        lim.release(a)                  # giving the same place back twice frees one place only
        c = lim.reserve()
        with self.assertRaises(server.Refused):
            lim.reserve()
        self.assertNotEqual(b, a)
        lim.release(c)
        lim.check()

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
                # Certain failures: orca said no, or the operating system could not start it.
                for certain in (server.OrcaError("orca said no", kind="error", code="not_found"), FileNotFoundError(2, "no orca"),
                                PermissionError(13, "denied"), NotADirectoryError(20, "not a folder")):
                    with self.subTest(certain=type(certain).__name__), \
                            mock.patch.object(server, "run_orca", side_effect=certain):
                        with self.assertRaises(type(certain)):
                            server.do_ask_orchestrator("s", "b")
                with mock.patch.object(server, "run_orca", return_value={"messageId": "msg_lim000002"}) as ro:
                    server.do_ask_orchestrator("s", "b")
                    self.assertEqual(ro.call_count, 1)
        finally:
            server.configure(test_config())


H1 = "term_11111111-2222-3333-4444-555555555555"
H2 = "term_99999999-2222-3333-4444-555555555555"


def _last_log():
    return _loads(server.CFG.log_file.read_text(encoding="utf-8").splitlines()[-1])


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
        d = _loads(out)
        self.assertIn("Do not send it again", d["nextSteps"])
        self.assertIn("o not call wait_reply", d["nextSteps"])
        self.assertNotIn("wait_reply(question_id", d["nextSteps"])
        return d

    def test_accepted_and_followable(self):
        with mock.patch.object(server, "run_orca", return_value={"messageId": self.QID}):
            d = _loads(self._ask())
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

    def test_answer_that_does_not_say_whether_it_worked_is_unknown(self):
        """Only a plain true or false in "ok" counts. Anything else is neither a success nor a failure:
        the question may have arrived, so it is "unknown", it uses up one send, and nothing invites a resend."""
        result = {"messageId": self.QID}
        error = {"code": "not_found", "message": "m"}
        for answer in ({}, {"result": result}, {"ok": None, "result": result}, {"ok": "true", "result": result},
                       {"ok": "yes", "result": result}, {"ok": 1, "result": result}, {"ok": [True], "result": result},
                       {"ok": {"value": True}, "result": result},
                       {"error": error}, {"ok": None, "error": error}, {"ok": "false", "error": error},
                       {"ok": 0, "error": error}, {"ok": "", "error": error}, {"ok": [], "error": error}):
            server.configure(test_config(send_limit_per_hour=1))
            fake = mock.Mock(stdout=json.dumps(answer), stderr="", returncode=0)
            with self.subTest(answer=str(answer)[:60]), mock.patch("subprocess.run", return_value=fake) as run:
                out = self._ask()
                d = self._assert_no_resend_hint(out)
                self.assertEqual((d["sent"], d["status"], d["questionId"]), (None, "unknown", ""))
                self.assertIn("did not say whether it worked", d["reason"])
                self.assertEqual(server._load_sent(), [])           # nothing to wait for
                self.assertEqual((_last_log()["ok"], _last_log()["note"]), (False, "send_unknown"))
                self.assertTrue(self._ask().startswith("Refused: send limit"))      # it used up the one send
                self.assertEqual(run.call_count, 1)
        server.configure(test_config())

    def test_plain_true_and_false_are_the_only_clear_answers(self):
        fake = mock.Mock(stdout=json.dumps({"ok": True, "result": {"messageId": self.QID}}), stderr="", returncode=0)
        with mock.patch("subprocess.run", return_value=fake):
            self.assertEqual(_loads(self._ask())["status"], "accepted")
        for answer in ({"ok": "true", "result": {"items": []}}, {"result": {"items": []}}, {"ok": 1}):
            fake = mock.Mock(stdout=json.dumps(answer), stderr="", returncode=0)
            with self.subTest(answer=answer), mock.patch("subprocess.run", return_value=fake):
                with self.assertRaises(server.OrcaError) as cm:
                    server.run_orca(server.build_list(ORCH))
                self.assertEqual(cm.exception.kind, "unreadable")

    def test_failure_with_an_odd_error_object_is_not_known_to_be_a_failure_and_stays_counted(self):
        """orca said {"ok": false} without a code that says "nothing was done". Whether the message went out
        is then not known (0.2.0 took every "ok": false for "not sent"): the place stays taken."""
        answers = ({"ok": False}, {"ok": False, "error": "text " + SECRET_PATH},
                   {"ok": False, "error": ["x"]}, {"ok": False, "error": {"code": {"a": SECRET_PATH}}})
        server.configure(test_config(send_limit_per_hour=len(answers)))
        try:
            for answer in answers:
                fake = mock.Mock(stdout=json.dumps(answer), stderr="", returncode=1)
                with self.subTest(answer=str(answer)[:50]), mock.patch("subprocess.run", return_value=fake):
                    out = self._ask()
                    d = _loads(out)
                    self.assertEqual((d["sent"], d["status"]), (None, "unknown"), out)
                    self.assertIn("orca returned an error", d["reason"])
                    self.assertNotIn("unexpected error", out)
                    self.assertNotIn("secret-folder", out)
            with mock.patch.object(server, "run_orca", return_value={"messageId": self.QID}) as ro:
                self.assertTrue(self._ask().startswith("Refused: send limit reached"))     # every one was counted
                ro.assert_not_called()
        finally:
            server.configure(test_config())

    def test_two_sends_at_the_same_moment_cannot_both_pass_the_last_place(self):
        import threading
        server.configure(test_config(send_limit_per_hour=1))
        started, go = threading.Event(), threading.Event()

        def slow_orca(args):
            started.set()
            go.wait(10)
            return {"messageId": self.QID}
        results = []
        try:
            with mock.patch.object(server, "run_orca", side_effect=slow_orca) as ro:
                first = threading.Thread(target=lambda: results.append(self._ask()))
                first.start()
                self.assertTrue(started.wait(10))
                second = self._ask()                    # while the first one is still inside orca
                go.set()
                first.join(10)
                self.assertEqual(ro.call_count, 1)
            self.assertTrue(second.startswith("Refused: send limit"), second)
            self.assertEqual(_loads(results[0])["status"], "accepted")
        finally:
            go.set()
            server.configure(test_config())

    def test_unknown_outcome_counts_against_the_send_limit(self):
        server.configure(test_config(send_limit_per_hour=1))
        try:
            exc = subprocess.TimeoutExpired(["orca"], 30)
            with mock.patch.object(server, "run_orca", side_effect=exc) as ro:
                self.assertEqual(_loads(self._ask())["status"], "unknown")
                self.assertTrue(self._ask().startswith("Refused: send limit"))
                self.assertEqual(ro.call_count, 1)
        finally:
            server.configure(test_config())

    def test_untracked_send_counts_against_the_send_limit(self):
        server.configure(test_config(send_limit_per_hour=1))
        try:
            with mock.patch.object(server, "run_orca", return_value={}) as ro:
                self.assertEqual(_loads(self._ask())["status"], "accepted_untracked")
                self.assertTrue(self._ask().startswith("Refused: send limit"))
                self.assertEqual(ro.call_count, 1)
        finally:
            server.configure(test_config())

    def test_orca_saying_it_failed_is_a_failure_and_does_not_count(self):
        server.configure(test_config(send_limit_per_hour=1))
        try:
            payload = json.dumps({"ok": False, "error": {"code": "not_found", "message": "no " + SECRET_PATH}})
            fake = mock.Mock(stdout=payload, stderr="", returncode=1)
            with mock.patch("subprocess.run", return_value=fake):
                out = self._ask()
            self.assertTrue(out.startswith("Failed:"))
            self.assertIn("not_found", out)
            self.assertNotIn("nextSteps", out)
            with mock.patch.object(server, "run_orca", return_value={"messageId": self.QID}):
                self.assertEqual(_loads(self._ask())["status"], "accepted")
        finally:
            server.configure(test_config())

    def test_answer_that_python_cannot_read_is_unknown_and_stays_counted(self):
        """orca has run and printed something that is JSON by its looks, but reading it raises (a number with
        thousands of digits is refused by Python). The question may have arrived."""
        huge = '{"ok": true, "result": {"messageId": "' + self.QID + '", "n": ' + "9" * 5000 + "}}"
        with self.assertRaises(ValueError):
            _loads(huge)                                    # the case this test is about
        deep = "[" * 100000 + "]" * 100000
        for stdout in (huge, deep):
            server.configure(test_config(send_limit_per_hour=1))
            fake = mock.Mock(stdout=stdout, stderr="", returncode=0)
            with self.subTest(stdout=stdout[:30]), mock.patch("subprocess.run", return_value=fake) as run:
                out = self._ask()
                d = self._assert_no_resend_hint(out)
                self.assertEqual((d["sent"], d["status"], d["questionId"]), (None, "unknown", ""))
                self.assertIn("could not read orca's output", d["reason"])
                self.assertEqual((_last_log()["ok"], _last_log()["note"]), (False, "send_unknown"))
                self.assertTrue(self._ask().startswith("Refused: send limit"))      # the place was kept
                self.assertEqual(run.call_count, 1)
                with self.assertRaises(server.OrcaError) as cm:                     # the read tools: unreadable
                    server.run_orca(server.build_list(ORCH))
                self.assertEqual(cm.exception.kind, "unreadable")
        server.configure(test_config())

    def test_anything_that_goes_wrong_after_orca_was_started_is_unknown_and_stays_counted(self):
        """Only "the operating system could not start orca" is a certain failure. Any other exception may have
        come after orca ran, so it is "unknown" and uses up the send."""
        for exc in (ValueError("bad number " + SECRET_PATH), MemoryError(), OSError(32, "broken pipe"),
                    UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"), RuntimeError("something " + SECRET_PATH),
                    KeyError("result")):
            server.configure(test_config(send_limit_per_hour=1))
            with self.subTest(exc=type(exc).__name__), mock.patch("subprocess.run", side_effect=exc) as run:
                out = self._ask()
                d = self._assert_no_resend_hint(out)
                self.assertEqual((d["sent"], d["status"]), (None, "unknown"))
                self.assertNotIn("secret-folder", out)
                self.assertEqual(server._load_sent(), [])
                self.assertTrue(self._ask().startswith("Refused: send limit"))      # the place was kept
                self.assertEqual(run.call_count, 1)
        server.configure(test_config())

    def test_orca_that_could_not_be_started_is_a_failure_and_does_not_count(self):
        for exc in (FileNotFoundError(2, "not found", SECRET_PATH), PermissionError(13, "denied", SECRET_PATH),
                    NotADirectoryError(20, "not a folder", SECRET_PATH)):
            server.configure(test_config(send_limit_per_hour=1))
            with self.subTest(exc=type(exc).__name__), mock.patch("subprocess.run", side_effect=exc):
                out = self._ask()
                self.assertTrue(out.startswith("Failed:"), out)
                self.assertNotIn("secret-folder", out)
            with mock.patch.object(server, "run_orca", return_value={"messageId": self.QID}):
                self.assertEqual(_loads(self._ask())["status"], "accepted")     # the place was given back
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
                self.assertEqual(_loads(self._ask())["status"], "accepted")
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

    def test_instructions_tell_to_wait_only_after_an_accepted_send(self):
        text = server.build_mcp().instructions
        self.assertIn('look at "status" in the result first', text)
        self.assertIn('Only when it is "accepted"', text)
        self.assertIn('When it is "accepted_untracked" or "unknown", or the call was refused or failed: do not '
                      'call wait_reply and do not send again', text)
        self.assertNotIn("After ask_orchestrator, tell the user", text)     # the old, unconditional wording
        before_wait = text[:text.index("call wait_reply right away")]
        self.assertIn('Only when it is "accepted"', before_wait)

    def test_descriptions_say_how_much_is_read(self):
        tools = self._tools()
        self.assertIn("At most the first 50 open items of each bot", tools["list_needs_you"])
        self.assertIn("the last 12 of the first 50 events orca returns, oldest first", tools["show_item"])
        self.assertIn("these are not the newest ones", tools["show_item"])
        for tool in ("list_needs_you", "show_item"):
            self.assertIn('at most 20 decisions with 20 replies each; "notShown" says when some are missing',
                          tools[tool])
        self.assertEqual(server.DECISIONS_MAX, 20)
        here = Path(server.__file__).resolve().parent
        for name, limit in (("README.md", "**20 decisions with 20 replies each**"),
                            ("README.ja.md", "**問い20件、1件につき答え20件まで**")):
            doc = (here / name).read_text(encoding="utf-8")
            with self.subTest(name):
                self.assertIn(limit, doc)
                self.assertIn("`notShown`", doc)
        self.assertEqual((server.LIST_PAGE, server.EVENTS_PAGE, server.EVENTS_SHOWN), (50, 50, 12))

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
        """main() goes on to listen (serve() is stubbed out here) and only prints a note."""
        env = {"ORCA_DUET_ORCA_EXE": sys.executable, "ORCA_DUET_STATE_DIR": str(Path(_TMP) / "state"),
               "ORCA_DUET_CONFIG": str(_EMPTY_CONFIG), "ORCA_DUET_PORT": "8799"}
        import io
        err = io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch.object(server, "serve", return_value=0) as run, \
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
        q = {d["questionId"]: d for d in _loads(out)["questions"]}
        self.assertEqual(q["msg_aaaaaa111"]["replies"][0]["replyId"], "msg_r1")
        self.assertEqual(q["msg_aaaaaa111"]["replies"][0]["from"], ORCH)
        self.assertEqual(q["msg_bbbbbb222"]["replies"][0]["replyId"], "msg_r2")

    def test_letter_naming_another_terminals_question_is_not_returned(self):
        """Question A was sent from terminal 1 and question B from terminal 2. A letter in terminal 1's inbox
        that names B is not B's reply, and a letter that names both cannot be told apart."""
        a, b = "msg_aaaaaa111", "msg_bbbbbb222"
        server._remember_sent(a, H1)
        server._remember_sent(b, H2)
        inbox = {
            H1: [_reply(H1, b, "WRONG-TERMINAL letter", "msg_w1"),
                 _reply(H1, None, "WRONG-TERMINAL by payload", "msg_w2") | {"payload": json.dumps({"requestId": b})},
                 _reply(H1, a, "TWO-QUESTIONS letter", "msg_w3") | {"payload": json.dumps({"requestId": b})}],
            H2: [_reply(H2, b, "the real reply to B", "msg_ok")],
        }
        with mock.patch.object(server, "run_orca", side_effect=lambda args: {"messages": inbox[args[3]]}):
            out = server._wrap("read_replies", server.do_read_replies)
            q = {d["questionId"]: d["replies"] for d in _loads(out)["questions"]}
            self.assertEqual(q[a], "no reply yet")
            self.assertEqual([r["body"] for r in q[b]], ["the real reply to B"])
            for text in ("WRONG-TERMINAL", "TWO-QUESTIONS"):
                self.assertNotIn(text, out)
            with mock.patch.object(server, "POLL_SEC", 0.01), mock.patch.object(server, "WAIT_SEC", 0.05):
                waited = asyncio.run(server.do_wait_reply(a))
                self.assertIn('"not yet"', waited)
                self.assertNotIn("TWO-QUESTIONS", waited)
                self.assertNotIn("WRONG-TERMINAL", waited)
                self.assertIn("the real reply to B", asyncio.run(server.do_wait_reply(b)))
        self.assertIn("a letter was not passed on", server.CFG.error_file.read_text(encoding="utf-8"))

    def test_letter_that_also_names_a_question_not_in_the_sent_list_is_not_returned(self):
        """Question A is in the sent list. A letter that names A and, in its other field, a question this
        server does not know (never recorded, or pushed out of the list) may be the answer to that other
        question, so its text is not shown under A. Both directions, in read_replies and in wait_reply."""
        a, other = "msg_aaaaaa111", "msg_zzzzzz999"
        server._remember_sent(a, H1)
        for name, letter in (
                ("thread ours, payload other", _reply(H1, a, "OTHER-QUESTION text 1", "msg_w1")
                 | {"payload": json.dumps({"requestId": other, "botAnswer": {"from": ORCH}})}),
                ("thread other, payload ours", _reply(H1, other, "OTHER-QUESTION text 2", "msg_w2")
                 | {"payload": json.dumps({"requestId": a, "botAnswer": {"from": ORCH}})}),
                ("payload id of another kind", _reply(H1, a, "OTHER-QUESTION text 3", "msg_w3")
                 | {"payload": json.dumps({"requestId": "request-77"})})):
            with self.subTest(name), mock.patch.object(server, "run_orca", return_value={"messages": [letter]}):
                out = server._wrap("read_replies", server.do_read_replies)
                self.assertEqual(_loads(out)["questions"][0]["replies"], "no reply yet")
                with mock.patch.object(server, "POLL_SEC", 0.01), mock.patch.object(server, "WAIT_SEC", 0.05):
                    waited = asyncio.run(server.do_wait_reply(a))
                self.assertIn('"not yet"', waited)
                self.assertNotIn("OTHER-QUESTION", out + waited)
        self.assertIn("a letter was not passed on", server.CFG.error_file.read_text(encoding="utf-8"))

    def test_letter_that_names_only_our_question_is_returned_in_each_of_its_forms(self):
        """The forms a real reply has: the same id in both fields (what Orca 1.4.299 sends), or in one only."""
        a = "msg_aaaaaa111"
        server._remember_sent(a, H1)
        for name, letter in (
                ("both fields", _reply(H1, a, "reply one") | {"payload": json.dumps({"requestId": a})}),
                ("thread only", _reply(H1, a, "reply two")),
                ("thread and a payload without an id", _reply(H1, a, "reply three")
                 | {"payload": json.dumps({"botAnswer": {"from": ORCH}})}),
                ("payload only", _reply(H1, None, "reply four") | {"payload": json.dumps({"requestId": a})})):
            with self.subTest(name), mock.patch.object(server, "run_orca", return_value={"messages": [letter]}):
                got = _loads(server._wrap("read_replies", server.do_read_replies))["questions"][0]["replies"]
                self.assertEqual([r["body"] for r in got], [letter["body"]])

    def test_letter_naming_two_questions_of_one_terminal_is_not_returned(self):
        """Both questions were sent from the same terminal. A letter whose thread names one of them and whose
        payload names the other cannot be told apart, so it is shown under neither."""
        a, c = "msg_aaaaaa111", "msg_cccccc333"
        server._remember_sent(a, H1)
        server._remember_sent(c, H1)
        letters = [_reply(H1, a, "TWO-QUESTIONS letter", "msg_w1") | {"payload": json.dumps({"requestId": c})},
                   _reply(H1, c, "the real reply to C", "msg_ok")]
        with mock.patch.object(server, "run_orca", return_value={"messages": letters}):
            out = server._wrap("read_replies", server.do_read_replies)
            with mock.patch.object(server, "POLL_SEC", 0.01), mock.patch.object(server, "WAIT_SEC", 0.05):
                waited = asyncio.run(server.do_wait_reply(a))
        q = {d["questionId"]: d["replies"] for d in _loads(out)["questions"]}
        self.assertEqual(q[a], "no reply yet")
        self.assertEqual([r["body"] for r in q[c]], ["the real reply to C"])
        self.assertNotIn("TWO-QUESTIONS", out)
        self.assertIn('"not yet"', waited)
        self.assertNotIn("TWO-QUESTIONS", waited)

    def test_same_question_named_twice_is_one_question(self):
        server._remember_sent("msg_aaaaaa111", H1)
        letter = _reply(H1, "msg_aaaaaa111", "named twice") | {"payload": json.dumps({"requestId": "msg_aaaaaa111"})}
        with mock.patch.object(server, "run_orca", return_value={"messages": [letter]}):
            self.assertIn("named twice", server.do_read_replies())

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
        q = {d["questionId"]: d["replies"] for d in _loads(out)["questions"]}
        self.assertIsInstance(q["msg_aaaaaa111"], str)
        self.assertIn("could not check", q["msg_aaaaaa111"])
        self.assertNotIn("no reply yet", q["msg_aaaaaa111"])
        self.assertEqual(q["msg_bbbbbb222"], "no reply yet")
        self.assertEqual(q["msg_cccccc333"][0]["body"], "the reply")
        self.assertEqual(len(_loads(out)["errors"]), 1)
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
                d = _loads(out)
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

    def test_the_last_call_that_looks_and_the_first_that_does_not_say_different_things(self):
        with mock.patch.object(server, "run_orca", return_value={"messages": []}) as ro:
            for _ in range(server.WAIT_CALLS_MAX - 1):
                self._run()
            at_the_limit = json.loads(self._run())
            looked = ro.call_count
            past_it = json.loads(self._run())
            self.assertEqual(ro.call_count, looked)                     # nothing was read
        # the call at the limit looked, so it may say "no reply yet"
        self.assertEqual(at_the_limit["status"], "not yet")
        self.assertIn("No reply yet", at_the_limit["nextSteps"])
        self.assertIn("This was the last call", at_the_limit["nextSteps"])
        # the call past it did not look, and says that; it never says that there is no reply
        self.assertEqual((past_it["status"], past_it["checked"]), ("stopped waiting", False))
        self.assertIn("this call did not look for a reply: do not say that there is no reply", past_it["nextSteps"])
        self.assertNotIn("No reply yet", past_it["nextSteps"])
        self.assertIn("call read_replies", past_it["nextSteps"])

    def test_past_the_limit_a_reply_that_cannot_be_followed_is_sent_to_orca_not_to_later(self):
        qid = "msg_untracked01"
        server._remember_sent(qid, H1, {"tool": "ask_orchestrator", "to": "Orchestrator", "untracked": "binding"})
        server._wait_calls[qid] = server.WAIT_CALLS_MAX
        with mock.patch.object(server, "run_orca", return_value={"messages": []}) as ro:
            past_it = json.loads(self._run(qid))
            ro.assert_not_called()
        self.assertEqual((past_it["status"], past_it["checked"]), ("stopped waiting", False))
        for part in ("cannot be followed from here", "Please look in Orca on your computer",
                     "Do not call wait_reply again", "Do not send it again"):
            self.assertIn(part, past_it["nextSteps"])
        self.assertNotIn("No reply yet", past_it["nextSteps"])
        self.assertNotIn("read_replies", past_it["nextSteps"])

    def test_ask_tells_next_steps(self):
        with mock.patch.dict(os.environ, {"ORCA_TERMINAL_HANDLE": H1}), \
                mock.patch.object(server, "run_orca", return_value={"messageId": "msg_ask0000001"}):
            out = server.do_ask_orchestrator("subject", "body")
        self.assertIn('"questionId": "msg_ask0000001"', out)
        self.assertIn("wait_reply", out)
        self.assertIn("Sent to", out)


class GateTest(unittest.TestCase):
    """The door: no key, wrong key or key in the URL get 401 and never reach the app.
    Too many wrong keys lock the door (429) for everything but the right key."""

    def setUp(self):
        from starlette.testclient import TestClient
        self.key = "k" * 64
        self.clock = FakeClock()
        self.limiter = server.AuthLimiter(3, 60, 300, clock=self.clock)
        self.lines = []
        self.notices = server.DoorNotices(every=60, quiet_every=600, clock=self.clock, emit=self.lines.append)
        self.client = TestClient(server.BearerGate(self._inner_app, self.key, self.limiter, self.notices))
        self.reached = 0

    def _wrong(self, key="nope"):
        return self.client.post("/mcp", headers={"Authorization": "Bearer " + key}).status_code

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

    def test_lockout_after_different_wrong_keys(self):
        """Guessing = different keys. The one that reaches the limit still gets 401; 429 starts with the next."""
        for k in ("guess-1", "guess-2", "guess-3"):
            self.assertEqual(self._wrong(k), 401)
        r = self.client.post("/mcp", headers={"Authorization": "Bearer guess-4"})
        self.assertEqual((r.status_code, r.content), (429, b'{"error":"too_many_failed_attempts"}'))
        self.assertGreater(int(r.headers["retry-after"]), 0)
        self.assertEqual(self.reached, 0)
        self.clock.t += 299
        self.assertEqual(self._wrong("guess-5"), 429)
        self.clock.t += 2
        self.assertEqual(self._wrong("guess-6"), 401)
        self.assertEqual(self.reached, 0)

    def test_while_locked_only_the_right_key_passes(self):
        """Someone who knocks with wrong keys must not keep the owner out."""
        for k in ("guess-1", "guess-2", "guess-3"):
            self._wrong(k)
        self.assertEqual(self._good().status_code, 200)
        self.assertEqual(self.reached, 1)
        right = {"Authorization": "Bearer " + self.key}
        for url, headers in (("/mcp", {}), ("/mcp", {"Authorization": "Bearer " + self.key[:-1]}),
                             ("/mcp", {"Authorization": "Basic " + self.key}), ("/mcp", {"Authorization": self.key}),
                             ("/mcp?key=" + self.key, {}), ("/mcp?token=" + self.key, right)):
            with self.subTest(url=url[:9], headers=[v[:8] for v in headers.values()]):
                r = self.client.post(url, headers=headers)
                self.assertEqual((r.status_code, r.content), (429, b'{"error":"too_many_failed_attempts"}'))
                self.assertEqual(r.headers["retry-after"], "301")
        self.assertEqual(self.reached, 1)

    def test_neither_the_right_key_nor_a_refused_request_changes_the_time_of_the_lock(self):
        for k in ("guess-1", "guess-2", "guess-3"):
            self._wrong(k)
        for i in range(10):
            self.clock.t += 20
            self.assertEqual(self._good().status_code, 200)
            self.assertEqual(self._wrong(f"guess-{i}"), 429)          # the right key did not open it for others
            self.assertEqual(self.client.post("/mcp?key=x").status_code, 429)
            self.assertAlmostEqual(self.limiter.retry_after(), 300 - 20 * (i + 1))
        self.clock.t += 101
        self.assertEqual(self._wrong("guess-1"), 401)                 # over at the time that was said
        self.assertEqual(self._wrong("guess-2"), 401)
        self.assertEqual(self.limiter.retry_after(), 0)               # and the count began at 0

    def test_the_same_wrong_key_again_and_again_does_not_lock(self):
        """A connector that still holds an old key repeats that one key. The owner must still get in."""
        for _ in range(12):
            self.assertEqual(self._wrong("the-old-key"), 401)
        self.assertEqual(self._good().status_code, 200)
        self.assertEqual(self.reached, 1)

    def test_two_keys_repeated_do_not_lock_but_a_third_one_does(self):
        for k in ("a", "b", "a", "b", "a", "b"):
            self.assertEqual(self._wrong(k), 401)
        self.assertEqual(self.limiter.retry_after(), 0)
        self.assertEqual(self._wrong("c"), 401)
        self.assertEqual(self._wrong("a"), 429)

    def test_same_wrong_key_differs_by_spaces_only_is_the_same_key(self):
        for _ in range(4):
            self.assertEqual(self.client.post("/mcp", headers={"Authorization": "Bearer   nope  "}).status_code, 401)
            self.assertEqual(self.client.post("/mcp", headers={"Authorization": "bearer nope"}).status_code, 401)
        self.assertEqual(self._good().status_code, 200)

    def test_not_bearer_counts_every_time_even_with_the_same_value(self):
        for _ in range(3):
            self.assertEqual(self.client.post("/mcp", headers={"Authorization": "Basic same"}).status_code, 401)
        self.assertEqual(self.client.post("/mcp", headers={"Authorization": "Basic same"}).status_code, 429)

    def test_right_key_starts_the_count_again(self):
        self._wrong("a")
        self._wrong("b")
        self.assertEqual(self._good().status_code, 200)
        self._wrong("a")
        self._wrong("b")
        self.assertEqual(self._good().status_code, 200)

    def test_after_the_lockout_the_same_key_counts_as_a_new_attempt(self):
        for k in ("a", "b", "c"):
            self._wrong(k)
        self.clock.t += 301
        self.assertEqual(self._wrong("a"), 401)
        self.assertEqual(self._wrong("b"), 401)
        self.assertEqual(self.limiter.retry_after(), 0)
        self.assertEqual(self._wrong("c"), 401)
        self.assertEqual(self._wrong("a"), 429)

    # ---- what the screen of the server shows

    def test_screen_first_refusal_at_once_then_one_sum_per_minute(self):
        self._wrong("old")
        self.assertEqual(len(self.lines), 1)
        self.assertIn("door: refused 1 request (1 with a wrong key)", self.lines[0])
        for _ in range(7):
            self.clock.t += 1
            self._wrong("old")
        self.client.post("/mcp")
        self.assertEqual(len(self.lines), 1)       # nothing more within the minute
        self.clock.t += 60
        self.client.post("/mcp")                   # the next request brings the sum
        self.assertEqual(len(self.lines), 2)
        self.assertIn("refused 9 requests (7 with a wrong key, 2 without a key)", self.lines[1])

    def test_screen_requests_without_a_key_do_not_scroll_the_screen(self):
        """What scanners send: at most one line in ten minutes."""
        for _ in range(100):
            self.client.post("/mcp")
            self.clock.t += 5.99
        self.assertEqual(len(self.lines), 1)
        self.assertIn("refused 1 request (1 without a key)", self.lines[0])
        self.clock.t += 7
        self.client.post("/mcp")
        self.assertEqual(len(self.lines), 2)
        self.assertIn("refused 100 requests (100 without a key)", self.lines[1])

    def test_screen_lockout_is_shown_at_once_and_refusals_while_locked_are_summed(self):
        self._wrong("a")
        self._wrong("b")
        self.assertEqual(len(self.lines), 1)
        self._wrong("c")
        self.assertEqual(len(self.lines), 2)
        self.assertIn("LOCKED for 300 seconds, after 3 failed attempts within 60 seconds", self.lines[1])
        self.assertIn("only a request with the right key passes", self.lines[1])
        self.assertIn("every other one gets 429", self.lines[1])
        for _ in range(6):
            self._wrong("a")
        self.assertEqual(len(self.lines), 2)
        self.clock.t += 61
        self.assertEqual(self._good().status_code, 200)              # passes, and brings the waiting sum
        self.assertEqual(len(self.lines), 3)
        self.assertIn("1 with a wrong key", self.lines[2])           # "b", summed after the first line
        self.assertIn("6 while the door was locked", self.lines[2])

    def test_screen_a_request_that_passes_brings_a_waiting_sum(self):
        self._wrong("a")
        self._wrong("a")
        self.clock.t += 61
        self.assertEqual(self._good().status_code, 200)
        self.assertEqual(len(self.lines), 2)
        self.assertIn("refused 1 request (1 with a wrong key)", self.lines[1])
        self.clock.t += 61
        self._good()
        self.assertEqual(len(self.lines), 2)       # nothing waiting, nothing printed

    def test_screen_never_shows_the_key_the_url_or_a_header(self):
        secret_path = "/mcp/private-path-marker"
        self.client.post(secret_path + "?token=url-key-marker", headers={"User-Agent": "agent-marker"})
        self.clock.t += 61
        self.client.post(secret_path, headers={"Authorization": "Bearer wrong-key-marker", "Origin": "origin-marker"})
        self.clock.t += 61
        self.client.post(secret_path, headers={"Authorization": "Basic basic-marker"})
        self.clock.t += 61
        self.client.post(secret_path, headers={"Authorization": "Bearer another-wrong-marker"})
        self.clock.t += 61
        self._good()
        shown = "\n".join(self.lines)
        self.assertGreaterEqual(len(self.lines), 4)
        for marker in ("marker", self.key, "/mcp", "token=", "Authorization", "Basic "):
            self.assertNotIn(marker, shown)
        for line in self.lines:
            self.assertRegex(line, r"^\[\d\d:\d\d:\d\d\] door: (refused \d+ requests? \(|LOCKED for \d+ seconds)")
            self.assertLess(len(line), 400)

    def test_screen_default_goes_to_stderr_and_a_closed_screen_does_not_break_the_door(self):
        import io
        from starlette.testclient import TestClient
        err = io.StringIO()
        client = TestClient(server.BearerGate(self._inner_app, self.key, server.AuthLimiter(3, 60, 300)))
        with mock.patch.object(sys, "stderr", err):
            self.assertEqual(client.post("/mcp").status_code, 401)
        self.assertIn("door: refused 1 request (1 without a key)", err.getvalue())

        def broken(line):
            raise OSError("screen is gone")
        client = TestClient(server.BearerGate(self._inner_app, self.key, server.AuthLimiter(3, 60, 300),
                                              server.DoorNotices(emit=broken)))
        self.assertEqual(client.post("/mcp").status_code, 401)
        self.assertEqual(client.post("/mcp", headers={"Authorization": "Bearer " + self.key}).status_code, 200)

    # ---- the Origin header in calls.log (a record only; nothing is refused because of it)

    def _logged_by_the_app(self, headers):
        """Send one request with the right key; the app behind the door writes a call line, as a tool does."""
        seen = []

        async def app(scope, receive, send):
            server.log_call("probe", True)
            seen.append(server._ORIGIN.get())
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})
        from starlette.testclient import TestClient
        log = server.CFG.log_file
        if log.exists():
            log.unlink()
        client = TestClient(server.BearerGate(app, self.key, server.AuthLimiter(3, 60, 300), self.notices))
        r = client.post("/mcp", headers={"Authorization": "Bearer " + self.key, **headers})
        self.assertEqual(r.status_code, 200)   # whatever the Origin is, the request passes
        rec = [_loads(ln) for ln in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rec), 1)
        self.assertEqual(seen, [rec[0]["origin"]])
        return rec[0], log.read_text(encoding="utf-8")

    def test_origin_is_recorded_for_a_call_that_passed_the_key(self):
        rec, _ = self._logged_by_the_app({"Origin": "https://claude.ai"})
        self.assertEqual(rec, {"at": rec["at"], "tool": "probe", "ok": True, "origin": "https://claude.ai"})

    def test_no_origin_is_recorded_as_null_and_an_empty_one_as_empty(self):
        rec, raw = self._logged_by_the_app({})
        self.assertIn("origin", rec)
        self.assertIsNone(rec["origin"])
        self.assertIn('"origin": null', raw)
        rec, _ = self._logged_by_the_app({"Origin": ""})
        self.assertEqual(rec["origin"], "")
        rec, _ = self._logged_by_the_app({"Origin": "null"})   # what browsers send for an opaque origin
        self.assertEqual(rec["origin"], "null")
        rec, raw = self._logged_by_the_app({"Referer": "https://referer-marker.test/"})   # not an Origin
        self.assertIsNone(rec["origin"])
        self.assertNotIn("marker", raw)

    def test_a_plain_origin_is_kept_as_it_is(self):
        for origin in ("https://claude.ai", "http://localhost:3000", "https://[::1]:8443", "https://a.b-c.example:65535",
                       "HTTPS://Example.COM", "chrome-extension://abcdefghijklmnopabcdefghijklmnop", "http://10.0.0.7",
                       "https://x.test:1", "http://[2001:db8::1]", "http://[::ffff:192.0.2.1]:80",
                       "https://" + "a" * 72):                                   # 80 characters: the longest kept
            with self.subTest(origin=origin):
                rec, _ = self._logged_by_the_app({"Origin": origin})
                self.assertEqual(rec["origin"], origin)

    def test_anything_that_is_not_a_plain_origin_is_a_fixed_mark_with_nothing_of_the_value(self):
        """A URL with a user name, a path or a query, or free text, may carry something secret (a token of
        another service, a name). Nothing of such a value is written, not even its beginning."""
        self.assertEqual(server.ORIGIN_OTHER, "(other: not kept)")
        for odd in ("https://someone:PASS-marker@host.test", "https://host.test/path-marker",
                    "https://host.test/?token=QUERY-marker", "https://host.test#frag-marker", "https://host.test/",
                    "Bearer TOKEN-marker", "token-marker", "https://" + "a" * 73, "https://" + "a" * 300,
                    "https://host.test:65536", "https://host.test:99999", "https://host.test:0", "https://[::1]:0",
                    "http://[1.2.3.4]", "http://[::::]", "http://[12345::1]", "http://[:]", "http://[1:2:3]:80",
                    "http://[::1::2]", "http://[ffff.ffff]", "https://ex ample-marker.test", "https://host-marker.test:", "https://host-marker.test:123456",
                    "://host-marker.test", "https://", "https://-marker.test", "null-marker", "NULL", "*",
                    "https://host-marker.test,https://other.test", "https://host_marker.test"):
            with self.subTest(origin=odd[:40]):
                rec, raw = self._logged_by_the_app({"Origin": odd})
                self.assertEqual(rec["origin"], "(other: not kept)")
                self.assertNotIn("marker", raw)
                self.assertNotIn("aaaa", raw)
                self.assertNotIn("host", raw)
        # bytes that are not ASCII, control characters, two Origin headers
        for headers in ([(b"origin", b"https://ex\xe3\x81\x82ample.test")], [(b"Origin", b"https://a\tb.test")],
                        [(b"origin", b"https://a.test"), (b"Origin", b"https://b.test")],
                        [(b"origin", b""), (b"origin", b"null")]):
            self.assertEqual(server.origin_for_log(headers), "(other: not kept)")
        # the five kinds can be told apart in the log
        kinds = [server.origin_for_log(h) for h in ([], [(b"origin", b"")], [(b"origin", b"null")],
                                                    [(b"origin", b"https://claude.ai")], [(b"origin", b"x y")])]
        self.assertEqual(kinds, [None, "", "null", "https://claude.ai", "(other: not kept)"])

    def test_origin_that_holds_the_key_is_not_kept_and_no_other_header_is(self):
        looks_plain = b"https://" + b"k" * 64          # a plain origin by its form, but it is the key
        self.assertEqual(server.origin_for_log([(b"origin", looks_plain)]), looks_plain.decode())
        self.assertEqual(server.origin_for_log([(b"origin", looks_plain)], key=b"k" * 64), "(other: not kept)")
        rec, raw = self._logged_by_the_app({"Origin": "https://x.test/?k=" + self.key, "Cookie": "cookie-marker",
                                            "User-Agent": "agent-marker", "X-Forwarded-For": "203.0.113.9",
                                            "Referer": "https://referer-marker.test/"})
        self.assertEqual(rec["origin"], "(other: not kept)")
        rec, raw2 = self._logged_by_the_app({"Origin": "https://" + self.key})
        self.assertEqual(rec["origin"], "(other: not kept)")
        raw += raw2
        for marker in (self.key, "marker", "203.0.113.9", "Bearer"):
            self.assertNotIn(marker, raw)
        self.assertEqual(sorted(rec), ["at", "ok", "origin", "tool"])

    def test_refused_requests_and_calls_outside_a_request_have_no_origin_field(self):
        log = server.CFG.log_file
        if log.exists():
            log.unlink()
        self.client.post("/mcp", headers={"Origin": "https://stranger.test"})
        self.client.post("/mcp", headers={"Origin": "https://stranger.test", "Authorization": "Bearer nope"})
        server.log_call("direct", True)
        raw = log.read_text(encoding="utf-8")
        self.assertEqual(len(raw.splitlines()), 3)
        self.assertNotIn("origin", raw)
        self.assertNotIn("stranger", raw)

    def test_origin_does_not_leak_from_one_request_into_the_next(self):
        rec, _ = self._logged_by_the_app({"Origin": "https://first.test"})
        self.assertEqual(rec["origin"], "https://first.test")
        rec, _ = self._logged_by_the_app({})
        self.assertIsNone(rec["origin"])
        self.assertIs(server._ORIGIN.get(), server._NO_REQUEST)

    def test_origin_is_put_back_after_each_request_in_one_and_the_same_task(self):
        """Two requests and a call outside a request, one after the other in ONE task (a test client would run
        each request in a task of its own and hide a value that is left behind)."""
        seen, log = [], server.CFG.log_file
        if log.exists():
            log.unlink()

        async def app(scope, receive, send):
            seen.append(server._ORIGIN.get())
            server.log_call("probe", True)
            if scope.get("path") == "/boom":
                raise RuntimeError("the app failed")
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        gate = server.BearerGate(app, self.key, server.AuthLimiter(3, 60, 300), self.notices)

        def scope(path="/mcp", origin=None):
            headers = [(b"authorization", b"Bearer " + self.key.encode())]
            return {"type": "http", "method": "POST", "path": path, "query_string": b"",
                    "headers": headers + ([(b"origin", origin)] if origin is not None else [])}

        async def nothing(*_):
            return None

        async def run():
            between = []
            await gate(scope(origin=b"https://first.test"), nothing, nothing)
            between.append(server._ORIGIN.get())
            server.log_call("outside", True)                       # a call that belongs to no request
            with self.assertRaises(RuntimeError):
                await gate(scope("/boom", b"https://second.test"), nothing, nothing)
            between.append(server._ORIGIN.get())                    # put back although the app raised
            await gate(scope(), nothing, nothing)                   # a request without an Origin
            between.append(server._ORIGIN.get())
            outer = server._ORIGIN.set("outer value")               # what was there before is what comes back
            await gate(scope(origin=b"https://third.test"), nothing, nothing)
            between.append(server._ORIGIN.get())
            server._ORIGIN.reset(outer)
            return between

        between = asyncio.run(run())
        self.assertEqual(seen, ["https://first.test", "https://second.test", None, "https://third.test"])
        self.assertEqual(between, [server._NO_REQUEST, server._NO_REQUEST, server._NO_REQUEST, "outer value"])
        recs = [_loads(ln) for ln in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(r["tool"], r.get("origin", "no field")) for r in recs],
                         [("probe", "https://first.test"), ("outside", "no field"), ("probe", "https://second.test"),
                          ("probe", None), ("probe", "https://third.test")])

    def test_a_door_cannot_be_built_with_an_empty_key(self):
        """With an empty key, a request that says only "Authorization: Bearer " would hold the right key."""
        for empty in ("", "   ", "\n", None):
            with self.subTest(key=repr(empty)), self.assertRaises(ValueError):
                server.BearerGate(self._inner_app, empty)
        self.assertEqual(self.client.post("/mcp", headers={"Authorization": "Bearer "}).status_code, 401)

    def test_missing_key_does_not_lock(self):
        for _ in range(10):
            self.assertEqual(self.client.post("/mcp").status_code, 401)
        self.assertEqual(self._good().status_code, 200)

    def test_key_in_url_counts_as_failure(self):
        for _ in range(3):
            self.client.post("/mcp?token=guess")
        self.assertEqual(self.client.post("/mcp?token=guess").status_code, 429)


class BotPrefixTest(unittest.TestCase):
    """A bot name with "bot:" in front is refused when the settings are read (any spelling of the prefix)."""

    def test_prefix_is_refused_in_any_case_and_in_both_settings(self):
        for bad in ("bot:Lead", "BOT:Lead", "Bot:Lead", "bOt:Lead", "bot: Lead", "bot:"):
            for kw in ({"orchestrator": bad}, {"orchestrator": "Lead", "bots": ["Lead", bad]}):
                with self.subTest(bad=bad, kw=sorted(kw)), self.assertRaises(server.ConfigError) as cm:
                    server.Config(**kw)
                self.assertIn('without "bot:" in front', str(cm.exception))
                self.assertIn("not \"bot:Orchestrator\"", str(cm.exception))

    def test_prefix_from_the_file_and_from_the_environment(self):
        p = Path(tempfile.mkdtemp(prefix="orca-duet-cfg-")) / "config.toml"
        p.write_text('orchestrator = "bot:Lead"\n', encoding="utf-8")
        with self.assertRaises(server.ConfigError):
            server.load_config(p, env={})
        with self.assertRaises(server.ConfigError):
            server.load_config(env={"ORCA_DUET_CONFIG": str(_EMPTY_CONFIG), "ORCA_DUET_BOTS": "Lead, Bot:Helper"})
        with mock.patch.dict(os.environ, {"ORCA_DUET_ORCHESTRATOR": "BOT:Lead"}), \
                mock.patch.object(sys, "stderr", __import__("io").StringIO()) as err:
            try:
                self.assertEqual(server.main(["--check"]), 2)
            finally:
                server.configure(test_config())
        self.assertIn("Config error", err.getvalue())
        self.assertIn('without "bot:" in front', err.getvalue())

    def test_names_that_only_contain_the_word_are_fine(self):
        c = server.Config(orchestrator="Robot:Lead", bots=["Robot:Lead", "my bot: helper", "bot", "botanist", "b:ot:x"])
        self.assertEqual(c.bot_list[0], "Robot:Lead")
        self.assertEqual(server.Config(orchestrator="Lead").bot_list, ("Lead",))


class SettingsSourceTest(unittest.TestCase):
    """The start says where the settings come from: the file or that there is none, and the names (never the
    values) of the environment variables that set something."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="orca-duet-cfg-"))
        self.file = self.dir / "config.toml"

    def test_file_only(self):
        self.file.write_text('port = 9001\n', encoding="utf-8")
        line = server.settings_source(self.file, env={})
        self.assertEqual(line, f"read from {self.file}")

    def test_file_named_by_the_environment_and_values_set_there(self):
        self.file.write_text('port = 9001\n', encoding="utf-8")
        env = {"ORCA_DUET_CONFIG": str(self.file), "ORCA_DUET_PORT": "9002",
               "ORCA_DUET_BODY_PREFIX": "value-marker", "ORCA_DUET_SOMETHING_ELSE": "x", "OTHER": "y"}
        line = server.settings_source(env=env)
        self.assertTrue(line.startswith(f"read from {self.file}; these environment variables replace"))
        self.assertTrue(line.endswith(": ORCA_DUET_BODY_PREFIX, ORCA_DUET_PORT"))
        for hidden in ("value-marker", "9002", "SOMETHING_ELSE", "OTHER", "ORCA_DUET_CONFIG"):
            self.assertNotIn(hidden, line)

    def test_no_file_no_variables_says_defaults(self):
        line = server.settings_source(self.file, env={})
        self.assertEqual(line, f"no config file ({self.file} does not exist); using the built-in defaults")

    def test_no_file_but_variables_does_not_claim_plain_defaults(self):
        line = server.settings_source(self.file, env={"ORCA_DUET_SEND_LIMIT_PER_HOUR": "0", "ORCA_DUET_STATE_DIR": "z"})
        self.assertNotIn("using the built-in defaults", line)
        self.assertIn("built-in defaults, except what these environment variables set: "
                      "ORCA_DUET_SEND_LIMIT_PER_HOUR, ORCA_DUET_STATE_DIR", line)

    def test_empty_variable_counts_because_load_config_takes_it(self):
        """load_config() takes a variable that is set to nothing as a value, so the line must name it too."""
        line = server.settings_source(self.file, env={"ORCA_DUET_ORCA_EXE": ""})
        self.assertIn("ORCA_DUET_ORCA_EXE", line)
        self.assertEqual(server.load_config(env={"ORCA_DUET_CONFIG": str(_EMPTY_CONFIG), "ORCA_DUET_ORCA_EXE": ""}).orca_exe, "")

    def test_same_file_as_load_config_reads(self):
        """The line and the loader cannot disagree about the file: --config wins over the variable."""
        self.file.write_text('port = 9001\n', encoding="utf-8")
        other = self.dir / "other.toml"
        other.write_text('port = 9005\n', encoding="utf-8")
        env = {"ORCA_DUET_CONFIG": str(other)}
        self.assertEqual(server.load_config(self.file, env=env).port, 9001)
        self.assertIn(str(self.file), server.settings_source(self.file, env=env))
        self.assertNotIn("other.toml", server.settings_source(self.file, env=env))


class StartScreenTest(_Base):
    """What main() prints before it listens: the settings in use and whether sending is on."""

    def _start(self, env, argv=()):
        import io
        out, err = io.StringIO(), io.StringIO()
        base = {"ORCA_DUET_ORCA_EXE": sys.executable, "ORCA_DUET_STATE_DIR": str(Path(_TMP) / "state"),
                "ORCA_DUET_CONFIG": str(_EMPTY_CONFIG), "ORCA_DUET_PORT": "8799"}
        with mock.patch.dict(os.environ, base | env), mock.patch.object(server, "serve", return_value=0) as serve, \
                mock.patch.object(sys, "stderr", err), mock.patch.object(sys, "stdout", out):
            for k in ("ORCA_TERMINAL_HANDLE", "ORCA_AGENT_SESSION_ID"):
                if k not in env:
                    os.environ.pop(k, None)
            try:
                code = server.main(list(argv))
            finally:
                server.configure(test_config())
        return code, out.getvalue(), err.getvalue(), serve

    def test_start_in_an_orca_terminal_says_sending_is_on(self):
        with mock.patch.object(server, "ensure_run", return_value="run:run_0123456789ab") as bound:
            code, out, err, serve = self._start({"ORCA_TERMINAL_HANDLE": H1})
        self.assertEqual(code, 0)
        serve.assert_called_once()
        bound.assert_called_once()
        lines = out.splitlines()
        self.assertEqual(lines.pop(3), "Replies: run:run_0123456789ab (an Orca Run of this server; kept in "
                                       + str(Path(_TMP) / "state" / "run.json") + ")")
        self.assertEqual(lines[0], f"orca-duet MCP {server.__version__}")
        self.assertTrue(lines[1].startswith(f"Settings: read from {_EMPTY_CONFIG}; these environment variables"))
        for name in ("ORCA_DUET_ORCA_EXE", "ORCA_DUET_PORT", "ORCA_DUET_STATE_DIR"):
            self.assertIn(name, lines[1])
        self.assertNotIn("8799", lines[1])
        self.assertEqual(lines[2], "Sending: on (ask_orchestrator can send, at most 20 per hour; replies arrive "
                                   "in the Orca Run of this server)")
        self.assertEqual(lines[3], "Tools: list_needs_you, show_item, read_replies, wait_reply, ask_orchestrator")
        self.assertTrue(lines[4].startswith("Bots: Orchestrator. Key file: "), lines[4])    # no gate: no Gate line
        self.assertNotIn("Gate:", out)
        self.assertNotIn("listening on", out)   # that line belongs to serve(), after the port is open

    def test_the_gate_gets_a_line_when_one_of_its_tools_is_on(self):
        for setting in ("enable_orca_read", "enable_orca_write", "enable_orca_write_confirm"):
            path = Path(_TMP) / "gate-on.toml"
            path.write_text(f"{setting} = true\n", encoding="utf-8", newline="\n")
            with mock.patch.object(server, "ensure_run", return_value="run:run_0123456789ab"), \
                    mock.patch.object(server, "init_gate", return_value="what the gate says") as made:
                code, out, err, serve = self._start({"ORCA_TERMINAL_HANDLE": H1, "ORCA_DUET_CONFIG": str(path)})
            made.assert_called_once()
            lines = out.splitlines()
            self.assertEqual(lines[4:6], [f"Tools: list_needs_you, show_item, read_replies, wait_reply, "
                                          f"ask_orchestrator, {setting[len('enable_'):]}", "Gate: what the gate says"])

    def test_start_goes_on_when_the_run_cannot_be_bound_and_says_so(self):
        with mock.patch.object(server, "ensure_run", side_effect=server.Refused("no Run")):
            code, out, err, serve = self._start({"ORCA_TERMINAL_HANDLE": H1})
        self.assertEqual(code, 0)
        serve.assert_called_once()
        self.assertEqual(out.splitlines()[3], "Replies: NOT READY. no Run")

    def test_start_with_reply_inbox_terminal_binds_no_run(self):
        cfg = Path(_TMP) / "terminal-inbox.toml"
        cfg.write_text('reply_inbox = "terminal"\n', encoding="utf-8", newline="\n")
        with mock.patch.object(server, "ensure_run") as bound:
            code, out, err, serve = self._start({"ORCA_TERMINAL_HANDLE": H1, "ORCA_DUET_CONFIG": str(cfg)})
        self.assertEqual(code, 0)
        bound.assert_not_called()
        self.assertIn("replies arrive in the inbox of this terminal)", out.splitlines()[2])
        self.assertNotIn("Replies:", out)

    def test_start_outside_orca_says_sending_is_off_and_why(self):
        code, out, err, _ = self._start({})
        self.assertEqual(code, 0)
        self.assertIn("Sending: OFF (this server was not started in a terminal tab inside Orca). "
                      "The read tools work.", out)

    def test_start_with_sending_turned_off_says_so(self):
        code, out, err, _ = self._start({"ORCA_TERMINAL_HANDLE": H1, "ORCA_DUET_SEND_LIMIT_PER_HOUR": "0"})
        self.assertIn("Sending: OFF (sending is turned off on this server (send_limit_per_hour = 0)).", out)
        self.assertIn("ORCA_DUET_SEND_LIMIT_PER_HOUR", out)

    def test_the_key_is_never_printed(self):
        code, out, err, _ = self._start({"ORCA_TERMINAL_HANDLE": H1})
        key = (Path(_TMP) / "state" / "key").read_text(encoding="utf-8").strip()
        self.assertGreater(len(key), 40)
        self.assertNotIn(key, out + err)


class _Answer:
    """A tiny HTTP server on a free port of this computer that gives one fixed answer to every POST."""

    def __init__(self, status, body, headers=()):
        import http.server
        import threading

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(handler):
                self.requests.append({k.lower(): v for k, v in handler.headers.items()})
                handler.rfile.read(int(handler.headers.get("content-length") or 0))
                handler.send_response(status)
                for k, v in headers:
                    handler.send_header(k, v)
                handler.send_header("content-length", str(len(body)))
                handler.end_headers()
                handler.wfile.write(body)

            def log_message(handler, *a):
                pass
        self.requests = []
        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(5)


def _free_port():
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class PortStateTest(_Base):
    """--check tells a free port, a port held by a server of this kind, and a port held by something else."""

    def _state(self, port):
        server.configure(test_config(port=port))
        return server.port_state()

    def test_free_port(self):
        self.assertEqual(self._state(_free_port()), ("free", ""))

    def test_port_held_by_a_server_that_answers_like_this_one(self):
        a = _Answer(401, b'{"error":"unauthorized"}', [("www-authenticate", "Bearer")])
        try:
            self.assertEqual(self._state(a.port), ("ours", ""))
            self.assertEqual(len(a.requests), 1)                    # one request,
            self.assertNotIn("authorization", a.requests[0])        # without any key (not counted for a lock),
            self.assertNotIn("origin", a.requests[0])
        finally:
            a.close()

    def test_port_held_by_a_locked_server_of_this_kind(self):
        a = _Answer(429, b'{"error":"too_many_failed_attempts"}', [("retry-after", "120")])
        try:
            self.assertEqual(self._state(a.port), ("ours", ""))
        finally:
            a.close()

    def test_the_real_door_is_recognized(self):
        """The answers port_state() looks for are the ones BearerGate gives."""
        from starlette.testclient import TestClient
        quiet = server.DoorNotices(emit=lambda line: None)
        c = TestClient(server.BearerGate(lambda *a: None, "k" * 64, server.AuthLimiter(1, 60, 300), quiet))
        r = c.post("/mcp")
        self.assertEqual((r.status_code, r.content, r.headers["www-authenticate"]),
                         (401, b'{"error":"unauthorized"}', "Bearer"))
        c.post("/mcp", headers={"Authorization": "Bearer no"})
        r = c.post("/mcp")
        self.assertEqual((r.status_code, r.content), (429, b'{"error":"too_many_failed_attempts"}'))

    def test_port_held_by_something_else(self):
        for status, body, headers in ((200, b"hello", []), (401, b"Unauthorized", [("www-authenticate", "Basic")]),
                                      (401, b'{"error":"unauthorized"}', []), (429, b"slow down", []),
                                      (404, b'{"error":"unauthorized"}', [("www-authenticate", "Bearer")])):
            a = _Answer(status, body, headers)
            try:
                state, why = self._state(a.port)
                with self.subTest(status=status, body=body):
                    self.assertEqual(state, "other")
                    self.assertIn(f"it answered {status}, not like this server", why)
            finally:
                a.close()

    def test_port_that_cannot_be_opened_and_where_nothing_answers(self):
        import socket
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
            state, why = self._state(port)   # bound but not listening: cannot be opened, nothing answers
        self.assertEqual(state, "other")
        self.assertIn("nothing answered there", why)

    # ---- nothing is connected to unless the port is in use on an address of this computer

    def _no_connection(self):
        """Any try to connect ends the test: HTTP, a plain socket, or a socket's connect()."""
        import socket
        boom = AssertionError("port_state() tried to connect")
        return (mock.patch("http.client.HTTPConnection", side_effect=boom),
                mock.patch.object(socket, "create_connection", side_effect=boom),
                mock.patch.object(socket.socket, "connect", side_effect=boom),
                mock.patch.object(socket.socket, "connect_ex", side_effect=boom))

    def _state_without_connecting(self, **cfg):
        a, b, c, d = self._no_connection()
        with a as http_conn, b, c, d:
            server.configure(test_config(**cfg))
            out = server.port_state()
        http_conn.assert_not_called()
        return out

    def test_a_host_that_is_not_this_computer_is_not_asked(self):
        """192.0.2.1 is an address set aside for documentation: no computer has it. Before, the check sent its
        request to whatever host the settings named, and a server of this kind elsewhere made it say "ours"."""
        state, why = self._state_without_connecting(host="192.0.2.1", port=_free_port())
        self.assertEqual(state, "unusable")
        self.assertIn("this computer has no such address", why)
        self.assertIn("nothing was asked there", why)

    def test_a_port_that_may_not_be_opened_is_not_asked(self):
        import socket
        port = _free_port()
        with mock.patch.object(socket.socket, "bind", side_effect=PermissionError(13, "denied " + SECRET_PATH)):
            state, why = self._state_without_connecting(port=port)
        self.assertEqual(state, "unusable")
        self.assertIn("opening it is not allowed", why)
        self.assertNotIn("secret-folder", why)

    def test_any_other_error_than_in_use_is_not_asked(self):
        import errno
        import socket
        port = _free_port()
        for e in (OSError(errno.EADDRNOTAVAIL, "no such address"), OSError(errno.EAFNOSUPPORT, "family"),
                  OSError(errno.EINVAL, "invalid " + SECRET_PATH)):
            with self.subTest(errno=e.errno):
                with mock.patch.object(socket.socket, "bind", side_effect=e):
                    state, why = self._state_without_connecting(port=port)
                self.assertEqual(state, "unusable")
                self.assertIn("nothing was asked there", why)
                self.assertNotIn("secret-folder", why)

    def test_in_use_on_an_address_that_is_not_this_computers_is_not_asked(self):
        import errno
        import socket
        port = _free_port()
        with mock.patch.object(socket.socket, "bind", side_effect=OSError(errno.EADDRINUSE, "in use")):
            state, why = self._state_without_connecting(port=port)           # the try on port 0 fails as well
        self.assertEqual(state, "unusable")
        self.assertIn("the address is not one of this computer", why)

    def test_a_host_name_that_cannot_be_looked_up_is_not_asked(self):
        import socket
        with mock.patch.object(socket, "getaddrinfo", side_effect=socket.gaierror(11001, "not found")) as look:
            state, why = self._state_without_connecting(host="name-of-another-pc.example", port=_free_port())
        look.assert_called_once()
        self.assertEqual(state, "unusable")
        self.assertIn("could not be turned into an address", why)

    def test_what_is_asked_is_the_address_that_was_in_use_on_this_computer(self):
        import errno
        import http.client
        import socket
        a = _Answer(401, b'{"error":"unauthorized"}', [("www-authenticate", "Bearer")])
        asked, real, real_bind = [], http.client.HTTPConnection, socket.socket.bind

        def spy(host, port, **kw):
            asked.append((host, port))
            return real(host, port, **kw)

        def bind(sock, addr):
            # "every address of this computer" (0.0.0.0) with the port in use; on Windows the real bind would
            # not fail while only 127.0.0.1 holds the port. Port 0 (the "is it mine?" try) goes through.
            if addr[1] == a.port:
                raise OSError(errno.EADDRINUSE, "in use")
            return real_bind(sock, addr)
        try:
            with mock.patch("http.client.HTTPConnection", spy):
                server.configure(test_config(host="127.0.0.1", port=a.port))
                self.assertEqual(server.port_state(), ("ours", ""))
                with mock.patch.object(socket.socket, "bind", bind):
                    server.configure(test_config(host="0.0.0.0", port=a.port))
                    self.assertEqual(server.port_state(), ("ours", ""))
        finally:
            a.close()
        self.assertEqual(asked, [("127.0.0.1", a.port)] * 2)        # never another host than this computer


class CheckCommandTest(_Base):
    """python server.py --check: reads only, one line per point, exit code 0 / 1 / 2."""

    ITEM_TEXT = "title-marker of an open item"

    def setUp(self):
        super().setUp()
        self.state = Path(tempfile.mkdtemp(prefix="orca-duet-test-check-"))
        self.port = _free_port()
        self.env = {"ORCA_DUET_CONFIG": str(_EMPTY_CONFIG), "ORCA_DUET_STATE_DIR": str(self.state),
                    "ORCA_DUET_PORT": str(self.port), "ORCA_DUET_ORCA_EXE": sys.executable,
                    "ORCA_DUET_BOTS": f"{ORCH},{BOT_B}", "ORCA_DUET_ORCHESTRATOR": ORCH,
                    "ORCA_TERMINAL_HANDLE": H1}

    def _items(self, bot, n=2):
        return {"botName": bot, "items": [
            {"number": i + 1, "owner": {"name": bot}, "status": "waiting", "title": self.ITEM_TEXT,
             "doneMeans": "", "question": None, "wait": None, "lastActivityAt": 1} for i in range(n)]}

    GATE_SAYS = "34 commands: 9 read, 3 write, 5 confirm, 6 left to a bot, 11 not run; the table and the " \
                "installed Orca are both 1.4.305"

    def _check(self, env=None, run_orca=None, argv=("--check",), gate_says=GATE_SAYS, funnel=None):
        """`funnel`: (code, text) of `tailscale funnel status`, an exception to raise, or None = must not run."""
        import io
        out, err = io.StringIO(), io.StringIO()
        asked = []
        self.gate_calls = []
        self.other_runs = []

        def gate_line(save=True):
            self.gate_calls.append(save)
            return gate_says

        def other(args, **kw):
            self.other_runs.append((list(args), kw))
            if isinstance(funnel, BaseException):
                raise funnel
            return mock.Mock(returncode=funnel[0], stdout=funnel[1].encode("utf-8"), stderr=b"")

        def fake(args):
            server.check_allowed(args)              # the same gate as the real run_orca
            asked.append(args)
            return (run_orca or (lambda a: self._items(a[4])))(args)
        wanted = self.env | (env or {})             # a value of None means: not set at all
        with mock.patch.dict(os.environ, {k: v for k, v in wanted.items() if v is not None}), \
                mock.patch.object(server, "run_orca", fake), \
                mock.patch.object(server, "init_gate", gate_line), \
                mock.patch.object(server, "_tailscale_exe", return_value="tailscale-of-the-test"), \
                mock.patch.object(server, "serve") as serve, mock.patch("subprocess.run", other) as sub, \
                mock.patch.object(sys, "stderr", err), mock.patch.object(sys, "stdout", out):
            for k in ["ORCA_AGENT_SESSION_ID"] + [k for k, v in wanted.items() if v is None]:
                if wanted.get(k) is None:
                    os.environ.pop(k, None)
            try:
                code = server.main(list(argv))
            finally:
                server.configure(test_config())
        serve.assert_not_called()                   # the check never starts the server
        if funnel is None:
            self.assertEqual(self.other_runs, [])   # and runs nothing except through run_orca and the gate
        return code, out.getvalue(), err.getvalue(), asked

    def _config(self, text):
        path = self.state / "check.toml"
        path.write_text(text, encoding="utf-8", newline="\n")
        return {"ORCA_DUET_CONFIG": str(path)}

    GATE_ON = "enable_orca_help = true\nenable_orca_read = true\nenable_orca_write = true\n"

    def test_the_gate_is_made_without_saving_anything_and_gets_a_line(self):
        code, out, err, _ = self._check(self._config(self.GATE_ON))
        self.assertEqual(self.gate_calls, [False])
        self.assertIn("ok   gate: " + self.GATE_SAYS, out.splitlines())
        self.assertIn("ok   tools: list_needs_you, show_item, read_replies, wait_reply, ask_orchestrator, "
                      "orca_help, orca_read, orca_write", out.splitlines())
        for one in ("enable_orca_read", "enable_orca_write", "enable_orca_write_confirm"):
            self._check(self._config(f"{one} = true\n"))
            self.assertEqual(self.gate_calls, [False], one)

    def test_with_the_settings_of_0_2_0_the_tools_are_those_of_0_2_0_and_no_gate_is_made(self):
        code, out, err, _ = self._check()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.gate_calls, [])
        self.assertNotIn("gate:", out)
        self.assertIn("ok   tools: list_needs_you, show_item, read_replies, wait_reply, ask_orchestrator",
                      out.splitlines())

    def test_a_gate_that_cannot_be_made_fails_the_check(self):
        code, out, err, _ = self._check(self._config(self.GATE_ON),
                                        gate_says="OFF: the table of the command gate cannot be used (x)")
        self.assertEqual(code, 1)
        self.assertIn("FAIL gate: the table of the command gate cannot be used (x). orca_read and orca_write "
                      "refuse every call until this is fixed", out.splitlines())

    def test_with_the_gate_tools_off_the_gate_is_not_looked_at(self):
        code, out, err, _ = self._check(self._config("enable_orca_read = false\nenable_orca_write = false\n"))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.gate_calls, [])
        self.assertNotIn("gate:", out)

    def test_the_replies_line_names_the_run_and_makes_none(self):
        code, out, err, asked = self._check()
        self.assertEqual(code, 0)
        run_file = self.state / "run.json"
        self.assertIn(f"note replies: arrive in an Orca Run of this server; no Run is kept yet in {run_file}, it is made "
                      f"when the server first starts in a terminal tab inside Orca", out.splitlines())
        self.assertFalse(run_file.exists())
        run_file.write_text('{"runId": "run_0123456789ab"}', encoding="utf-8")
        code, out, err, asked = self._check()
        self.assertIn(f"ok   replies: arrive in the Orca Run of this server (run_0123456789ab, kept in {run_file}); "
                      f"the server binds its terminal to it when it starts (this check does not)", out.splitlines())
        self.assertEqual([a[:3] for a in asked], [["bot", "item", "list"]] * 2)     # no run command was run
        code, out, err, _ = self._check(self._config('reply_inbox = "terminal"\n'))
        self.assertIn("note replies: arrive in the inbox of the terminal the server runs in (reply_inbox = "
                      "\"terminal\"). A reply that comes after that terminal was closed is lost", out.splitlines())

    FUNNEL_ON = ("# Funnel on:\n#     - https://name-of-the-test.example.ts.net\n\n"
                 "https://name-of-the-test.example.ts.net (Funnel on)\n|-- / proxy http://127.0.0.1:{port}\n")

    def test_entrance_none_runs_nothing_and_says_what_can_reach_the_server(self):
        code, out, err, _ = self._check()
        self.assertEqual(code, 0)
        self.assertIn(f"ok   entrance: none. Only programs on this computer reach the server "
                      f"(http://127.0.0.1:{self.port}/mcp). claude.ai cannot reach it until an entrance is put "
                      f"in front (README, \"The entrance\")", out.splitlines())

    def test_entrance_none_with_a_host_that_others_reach_is_a_note_not_ok(self):
        code, out, err, _ = self._check({"ORCA_DUET_HOST": "0.0.0.0"})
        self.assertIn("note entrance: none, but host is 0.0.0.0: other computers that reach that address get to "
                      "the server directly, without HTTPS", out.splitlines())
        self.assertNotIn("ok   entrance", out)

    def test_entrance_other_is_a_note_and_runs_nothing(self):
        code, out, err, _ = self._check(self._config('entrance = "other"\n'))
        self.assertEqual(code, 0)
        self.assertTrue([x for x in out.splitlines() if x.startswith("note entrance: other. This check cannot "
                                                                     "look at it.")], out)

    def test_entrance_funnel_reads_the_status_and_shows_no_address(self):
        text = self.FUNNEL_ON.format(port=self.port)
        code, out, err, _ = self._check(self._config('entrance = "tailscale-funnel"\n'), funnel=(0, text))
        self.assertEqual(code, 0, out)
        self.assertEqual([r[0] for r in self.other_runs], [["tailscale-of-the-test", "funnel", "status"]])
        self.assertNotIn("shell", self.other_runs[0][1])
        self.assertIn(f"ok   entrance: Tailscale Funnel has an entry, open to the internet, that points at port "
                      f"{self.port} of this computer (its address is not shown here)", out.splitlines())
        self.assertNotIn("name-of-the-test", out + err)

    def test_a_comment_line_between_the_heading_and_its_row_is_not_a_new_heading(self):
        text = self.FUNNEL_ON.format(port=self.port).replace(
            "(Funnel on)\n", "(Funnel on)\n# see https://name-of-the-test.example.ts.net/help\n")
        self.assertEqual(server.funnel_state(text, self.port), "funnel")
        self.assertEqual(server.funnel_state(text.replace("(Funnel on)", "(tailnet only)"), self.port), "tailnet")

    def test_entrance_funnel_that_does_not_point_here_fails_the_check(self):
        cfg = self._config('entrance = "tailscale-funnel"\n')
        cases = {
            "another port": (0, self.FUNNEL_ON.format(port=self.port + 1)),
            "a port that only starts the same": (0, self.FUNNEL_ON.format(port=str(self.port) + "0")),
            "tailnet only": (0, self.FUNNEL_ON.format(port=self.port).replace("(Funnel on)", "(tailnet only)")),
            "nothing": (0, "No serve config\n"),
            "a comment only": (0, "https://name-of-the-test.example.ts.net (Funnel on)\n"
                                  f"# |-- / proxy http://127.0.0.1:{self.port}\n"),
            "an error": (1, self.FUNNEL_ON.format(port=self.port)),
            "not there": FileNotFoundError("x"),
            "too slow": subprocess.TimeoutExpired("tailscale", 15),
        }
        for name, funnel in cases.items():
            with self.subTest(name):
                code, out, err, _ = self._check(cfg, funnel=funnel)
                self.assertEqual(code, 1, out)
                self.assertEqual(len([x for x in out.splitlines() if x.startswith("FAIL entrance: ")]), 1, out)
                self.assertNotIn("name-of-the-test", out + err)

    def test_entrance_funnel_without_the_tailscale_command_fails_the_check(self):
        import io
        cfg = self._config('entrance = "tailscale-funnel"\n')
        out = io.StringIO()
        with mock.patch.dict(os.environ, self.env | cfg), mock.patch.object(server, "run_orca", lambda a: self._items(a[4])), \
                mock.patch.object(server, "init_gate", lambda save=True: self.GATE_SAYS), \
                mock.patch.object(server, "_tailscale_exe", return_value=""), \
                mock.patch("subprocess.run") as sub, mock.patch.object(sys, "stdout", out):
            os.environ.pop("ORCA_AGENT_SESSION_ID", None)
            try:
                code = server.main(["--check"])
            finally:
                server.configure(test_config())
        sub.assert_not_called()
        self.assertEqual(code, 1)
        self.assertIn("FAIL entrance: tailscale-funnel is set, but the tailscale command was not found",
                      out.getvalue().splitlines())

    def test_an_unknown_entrance_is_a_config_error(self):
        code, out, err, _ = self._check(self._config('entrance = "tunnel"\n'))
        self.assertEqual(code, 2)
        self.assertIn("entrance must be one of: none, tailscale-funnel, other", err)

    def test_all_fine(self):
        code, out, err, asked = self._check()
        self.assertEqual(code, 0, out + err)
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("ok   settings: read from "))
        self.assertIn(f"ok   bot \"{ORCH}\": its list could be read (2 open items)", lines)
        self.assertIn(f"ok   bot \"{BOT_B}\": its list could be read (2 open items)", lines)
        self.assertIn("ok   sending: on if the server is started in this terminal (at most 20 per hour)", lines)
        self.assertIn(f"ok   port {self.port} on 127.0.0.1: free", lines)
        self.assertEqual(lines[-1], "Check finished: nothing to fix.")
        self.assertNotIn("FAIL", out)

    def test_it_asks_orca_only_for_the_list_of_each_configured_bot(self):
        code, out, err, asked = self._check()
        self.assertEqual(asked, [["bot", "item", "list", "--bot", b, "--status", "needs-you,waiting", "--json"]
                                 for b in (ORCH, BOT_B)])

    def test_nothing_of_the_items_is_printed(self):
        code, out, err, _ = self._check()
        self.assertNotIn("marker", out + err)
        self.assertNotIn(self.ITEM_TEXT, out + err)

    def test_it_makes_no_key_and_says_that_the_start_will(self):
        code, out, err, _ = self._check()
        self.assertEqual(code, 0)
        self.assertFalse((self.state / "key").exists())
        self.assertIn(f"note key file: none yet at {self.state / 'key'}; it is made when the server starts",
                      out.splitlines())

    def test_existing_key_is_reported_but_not_shown(self):
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "key").write_text("key-contents-marker" * 4, encoding="utf-8")
        code, out, err, _ = self._check()
        self.assertEqual(code, 0)
        self.assertIn("exists (its contents are not shown)", out)
        self.assertNotIn("key-contents-marker", out + err)
        self.assertEqual((self.state / "key").read_text(encoding="utf-8"), "key-contents-marker" * 4)

    def test_one_bot_that_cannot_be_read_fails_the_check_and_the_others_are_still_checked(self):
        def orca(args):
            if args[4] == ORCH:
                raise server.OrcaError("orca did not accept the request (invalid_argument)",
                                       "detail-marker with a path", kind="error")
            return self._items(args[4], 0)
        code, out, err, asked = self._check(run_orca=orca)
        self.assertEqual(code, 1)
        self.assertEqual(len(asked), 2)
        self.assertRegex(out, rf'FAIL bot "{ORCH}": orca did not accept the request \(invalid_argument\) \[error id')
        self.assertIn(f"ok   bot \"{BOT_B}\": its list could be read (0 open items)", out)
        self.assertNotIn("detail-marker", out + err)
        self.assertEqual(out.splitlines()[-1], "Check finished: 1 thing to fix (FAIL).")

    def test_a_list_with_another_bots_item_fails_the_check(self):
        def orca(args):
            r = self._items(args[4], 1)
            if args[4] == BOT_B:
                r["items"][0]["owner"]["name"] = ORCH
            return r
        code, out, err, _ = self._check(run_orca=orca)
        self.assertEqual(code, 1)
        self.assertIn(f'FAIL bot "{BOT_B}": ', out)
        self.assertIn(f"ok   bot \"{ORCH}\"", out)

    def test_missing_orca_command_fails_and_no_bot_is_asked(self):
        missing = str(self.state / "no-such-orca.exe")
        code, out, err, asked = self._check(env={"ORCA_DUET_ORCA_EXE": missing})
        self.assertEqual(code, 1)
        self.assertEqual(asked, [])
        self.assertIn("FAIL orca command not found: ", out)
        self.assertIn(f'skip bot "{ORCH}": not asked (no orca command)', out)

    def test_sending_off_is_a_note_not_a_failure(self):
        code, out, err, _ = self._check(env={"ORCA_TERMINAL_HANDLE": None})
        self.assertEqual(code, 0)
        self.assertIn("note sending: OFF if the server is started in this terminal "
                      "(this server was not started in a terminal tab inside Orca). The read tools work", out)
        code, out, err, _ = self._check(env={"ORCA_DUET_SEND_LIMIT_PER_HOUR": "0"})
        self.assertEqual(code, 0)
        self.assertIn("send_limit_per_hour = 0", out)

    def test_agent_session_is_a_failure_because_the_start_would_refuse(self):
        code, out, err, _ = self._check(env={"ORCA_AGENT_SESSION_ID": "agent"})
        self.assertEqual(code, 1)
        self.assertIn("FAIL this terminal belongs to an agent session", out)

    def test_port_in_use_by_this_kind_of_server_is_not_a_failure(self):
        a = _Answer(401, b'{"error":"unauthorized"}', [("www-authenticate", "Bearer")])
        try:
            code, out, err, _ = self._check(env={"ORCA_DUET_PORT": str(a.port)})
        finally:
            a.close()
        self.assertEqual(code, 0, out)
        self.assertIn(f"ok   port {a.port} on 127.0.0.1: in use by a server that answers like this one", out)
        self.assertIn("probably already running", out)

    def test_port_in_use_by_something_else_is_a_failure(self):
        a = _Answer(200, b"another program")
        try:
            code, out, err, _ = self._check(env={"ORCA_DUET_PORT": str(a.port)})
        finally:
            a.close()
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL port {a.port} on 127.0.0.1: it answered 200, not like this server", out)

    def test_settings_that_cannot_be_read_end_with_2_before_anything_is_checked(self):
        code, out, err, asked = self._check(env={"ORCA_DUET_PORT": "not-a-number"})
        self.assertEqual((code, out, asked), (2, "", []))
        self.assertIn("Config error", err)

    def test_check_does_not_write_the_call_log_or_the_sent_list(self):
        code, out, err, _ = self._check()
        self.assertEqual(sorted(p.name for p in self.state.glob("*")) if self.state.exists() else [], [])

    # ---- only one of --check, --new-key and --show-config (second review)

    def test_two_actions_together_are_a_usage_error_and_the_key_is_not_touched(self):
        self.state.mkdir(parents=True, exist_ok=True)
        key = self.state / "key"
        key.write_text("the-key-before", encoding="utf-8", newline="\n")
        before = key.stat().st_mtime_ns
        for argv in (("--check", "--new-key"), ("--new-key", "--check"), ("--check", "--show-config"),
                     ("--show-config", "--new-key"), ("--check", "--new-key", "--show-config")):
            with self.subTest(argv=argv), mock.patch.object(server, "ensure_key") as ensure, \
                    mock.patch.object(server, "run_check") as check, mock.patch.object(server, "load_config") as load:
                with self.assertRaises(SystemExit) as cm:
                    self._check(argv=argv)
                self.assertEqual(cm.exception.code, 2)
                ensure.assert_not_called()          # no key was made or replaced,
                check.assert_not_called()           # nothing was checked,
                load.assert_not_called()            # and the settings were not even read
            self.assertEqual((key.read_text(encoding="utf-8"), key.stat().st_mtime_ns), ("the-key-before", before))

    def test_usage_error_says_which_two_do_not_go_together(self):
        import io
        err = io.StringIO()
        with mock.patch.dict(os.environ, self.env), mock.patch.object(sys, "stderr", err), \
                self.assertRaises(SystemExit):
            server.main(["--check", "--new-key"])
        self.assertIn("not allowed with argument", err.getvalue())
        self.assertIn("--new-key", err.getvalue())
        server.configure(test_config())

    def test_each_action_alone_still_works(self):
        self.assertEqual(self._check(argv=("--check",))[0], 0)
        code, out, err, _ = self._check(argv=("--show-config",))
        self.assertEqual(code, 0)
        shown = _loads(out)
        self.assertEqual((shown["port"], shown["state_dir (in use)"]), (self.port, str(self.state)))
        self.assertIn("read from", shown["settings"])                 # where the settings come from
        self.assertIn(str(_EMPTY_CONFIG), shown["settings"])
        self.assertFalse((self.state / "key").exists())               # showing the settings makes no key
        code, out, err, _ = self._check(argv=("--new-key",))
        self.assertEqual(code, 0)
        self.assertRegex((self.state / "key").read_text(encoding="utf-8"), r"\A[A-Za-z0-9_-]{64}\Z")

    # ---- the port line (second review)

    def test_a_host_of_another_computer_fails_the_check_without_a_connection(self):
        with mock.patch("http.client.HTTPConnection", side_effect=AssertionError("connected")) as conn:
            code, out, err, _ = self._check(env={"ORCA_DUET_HOST": "192.0.2.1"})
        conn.assert_not_called()
        self.assertEqual(code, 1, out + err)
        self.assertIn(f"FAIL port {self.port} on 192.0.2.1: it cannot be opened here (this computer has no such "
                      f"address); nothing was asked there. The server cannot listen there. Set host to an address "
                      f"of this computer", out)
        self.assertNotIn("probably already running", out)
        self.assertIn("note host: 192.0.2.1 is not only this computer", out)

    def test_port_in_use_by_a_server_of_this_kind_names_both_notes_it_may_leave(self):
        a = _Answer(429, b'{"error":"too_many_failed_attempts"}', [("retry-after", "120")])
        try:
            code, out, err, _ = self._check(env={"ORCA_DUET_PORT": str(a.port)})
        finally:
            a.close()
        self.assertEqual(code, 0, out + err)
        self.assertIn("its calls.log has one more (auth) line for that: no_key, or locked while its door is locked", out)

    # ---- the key file line (second review)

    def _key_line(self, out):
        return [ln for ln in out.splitlines() if "key file" in ln]

    def test_only_a_missing_key_file_is_the_normal_state_before_the_first_start(self):
        code, out, err, _ = self._check()
        self.assertEqual((code, [ln[:19] for ln in self._key_line(out)]), (0, ["note key file: none"]))

    def test_key_file_that_cannot_be_used_fails_the_check_and_is_neither_shown_nor_changed(self):
        self.state.mkdir(parents=True, exist_ok=True)
        key = self.state / "key"
        for name, make, why in (
                ("empty", lambda: key.write_bytes(b""), "it is empty"),
                ("blank", lambda: key.write_bytes(b" \n\n"), "it is empty"),
                ("not text", lambda: key.write_bytes(b"\xff\xfeSECRET-key-marker"), "it is not a text file"),
                ("too short", lambda: key.write_bytes(b"SECRET-key-marker\n"), server.KEY_TOO_SHORT),
                ("a folder", lambda: key.mkdir(), "it is not a file (a folder or something else is in its place)")):
            make()
            with self.subTest(name):
                code, out, err, _ = self._check()
                self.assertEqual(code, 1, out + err)
                line = self._key_line(out)
                self.assertEqual(len(line), 1)
                self.assertTrue(line[0].startswith(f"FAIL key file: {key} cannot be used: {why}."), line)
                self.assertIn("--new-key", line[0])
                self.assertNotIn("marker", out + err)
                self.assertIn("Check finished: 1 thing to fix (FAIL).", out)
            if key.is_dir():
                self.assertEqual(list(key.iterdir()), [])
                key.rmdir()
            else:
                self.assertIn(key.read_bytes(), (b"", b" \n\n", b"\xff\xfeSECRET-key-marker",
                                                 b"SECRET-key-marker\n"))                      # as it was
                key.unlink()

    def test_key_file_that_may_not_be_read_or_looked_at_is_a_failure_not_none_yet(self):
        self.state.mkdir(parents=True, exist_ok=True)
        key = self.state / "key"
        key.write_text("SECRET-key-marker" * 4, encoding="utf-8")
        denied = PermissionError(13, "denied", str(key))
        real_read, real_stat = Path.read_text, os.stat

        def read(path, *a, **kw):
            if Path(path) == key:
                raise denied
            return real_read(path, *a, **kw)

        def stat(path, *a, **kw):
            if Path(os.fspath(path)) == key:
                raise denied
            return real_stat(path, *a, **kw)
        with mock.patch.object(Path, "read_text", read):
            code, out, err, _ = self._check()
        self.assertEqual(code, 1)
        self.assertIn("cannot be used: it cannot be read (PermissionError).", self._key_line(out)[0])
        with mock.patch.object(server.os, "stat", stat):
            code, out, err, _ = self._check()
        self.assertEqual(code, 1)
        self.assertIn("cannot be used: it cannot be looked at (PermissionError).", self._key_line(out)[0])
        self.assertNotIn("none yet", out)
        self.assertNotIn("marker", out + err)

    # ---- settings that cannot be read (second review)

    def test_config_file_that_cannot_be_read_ends_with_2_for_every_way_of_starting(self):
        folder = self.state / "a-folder-not-a-file.toml"
        folder.mkdir(parents=True)
        for argv in (("--check",), ("--show-config",), ("--new-key",), ()):
            with self.subTest(argv=argv):
                code, out, err, asked = self._check(env={"ORCA_DUET_CONFIG": str(folder)}, argv=argv)
                self.assertEqual((code, out, asked), (2, "", []))
                self.assertRegex(err, r"\AConfig error: cannot read .*a-folder-not-a-file\.toml \(\w+Error\)\n\Z")
        self.assertFalse((self.state / "key").exists())

    def test_config_file_without_access_is_a_config_error_and_shows_no_contents(self):
        cfg = self.state / "c.toml"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text('orchestrator = "SECRET-config-marker"\n', encoding="utf-8")
        denied = PermissionError(13, "denied SECRET-config-marker", str(cfg))
        real = Path.read_text

        def fail(path, *a, **kw):
            if Path(path) == cfg:
                raise denied
            return real(path, *a, **kw)
        # Python 3.14: Path.exists() answers False for a path it may not look at. The settings must not be
        # taken for "no config file" then, neither for a named file nor for the default one.
        for exists in (Path.exists, lambda path, **kw: False):
            for path, default in ((str(cfg), None), (None, cfg)):
                with self.subTest(exists=exists is Path.exists, default=bool(default)), \
                        mock.patch.object(Path, "read_text", fail), mock.patch.object(Path, "exists", exists), \
                        mock.patch.object(server, "default_config_path", lambda: default or cfg):
                    with self.assertRaises(server.ConfigError) as cm:
                        server.load_config(path, env={"ORCA_DUET_STATE_DIR": str(self.state / "elsewhere")})
                    self.assertEqual(str(cm.exception), f"cannot read {cfg} (PermissionError)")
                    self.assertIn(f"read from {cfg}", server.settings_source(path, env={}))

    def test_only_a_config_file_that_is_really_not_there_leads_to_the_defaults(self):
        missing = self.state / "no-such.toml"
        with mock.patch.object(server, "default_config_path", lambda: missing):
            self.assertEqual(server.load_config(None, env={}).send_limit_per_hour, 20)
            self.assertIn("no config file", server.settings_source(None, env={}))
        with self.assertRaises(server.ConfigError) as cm:
            server.load_config(str(missing), env={})                    # a file that was named must be there
        self.assertIn("config file not found", str(cm.exception))
        # a link whose target is gone is not "no config file": the one who made it wanted settings
        real_read, real_lstat = Path.read_text, os.lstat

        def read(path, *a, **kw):
            if Path(path) == missing:
                raise FileNotFoundError(2, "gone", str(missing))
            return real_read(path, *a, **kw)

        def lstat(path, *a, **kw):
            if Path(os.fspath(path)) == missing:
                return real_lstat(self.state.parent)                    # something is there (the link itself)
            return real_lstat(path, *a, **kw)
        with mock.patch.object(Path, "read_text", read), mock.patch.object(server.os, "lstat", lstat), \
                mock.patch.object(server, "default_config_path", lambda: missing):
            with self.assertRaises(server.ConfigError) as cm:
                server.load_config(None, env={})
            self.assertEqual(str(cm.exception), f"cannot read {missing} (FileNotFoundError)")

    def test_a_path_that_may_not_be_looked_at_is_never_taken_for_nothing_there(self):
        """Reading says "not found", and looking at the path itself is not allowed: it cannot be told that
        nothing is there, so neither the config file nor the key file counts as missing."""
        self.state.mkdir(parents=True, exist_ok=True)
        cfg, key = self.state / "c.toml", self.state / "key"
        real_read, real_lstat = Path.read_text, os.lstat

        def read(path, *a, **kw):
            if Path(path) == cfg:
                raise FileNotFoundError(2, "gone", str(cfg))
            return real_read(path, *a, **kw)

        def lstat(path, *a, **kw):
            if Path(os.fspath(path)) in (cfg, key):
                raise PermissionError(13, "denied", os.fspath(path))
            return real_lstat(path, *a, **kw)
        with mock.patch.object(Path, "read_text", read), mock.patch.object(server.os, "lstat", lstat),                 mock.patch.object(server, "default_config_path", lambda: cfg):
            self.assertFalse(server._nothing_there(self.state))
            with self.assertRaises(PermissionError):
                server._nothing_there(cfg)
            with self.assertRaises(server.ConfigError) as cm:
                server.load_config(None, env={})
            self.assertEqual(str(cm.exception), f"cannot read {cfg} (PermissionError)")
            self.assertIn(f"read from {cfg}", server.settings_source(None, env={}))
            server.configure(test_config(state_dir=str(self.state)))
            try:
                self.assertEqual(server.key_file_state(), ("bad", "it cannot be looked at (PermissionError)"))
            finally:
                server.configure(test_config())

    def test_key_file_that_is_a_link_to_nothing_is_a_failure_not_none_yet(self):
        self.state.mkdir(parents=True, exist_ok=True)
        key = self.state / "key"
        real_lstat = os.lstat

        def lstat(path, *a, **kw):
            if Path(os.fspath(path)) == key:
                return real_lstat(self.state)                           # the link is there; os.stat finds no target
            return real_lstat(path, *a, **kw)
        with mock.patch.object(server.os, "lstat", lstat):
            code, out, err, _ = self._check()
        self.assertEqual(code, 1, out + err)
        self.assertIn("cannot be used: it is a link to a file that is not there.", self._key_line(out)[0])
        try:
            os.symlink(self.state / "target-that-is-not-there", key)    # the real thing, where links can be made
        except OSError:
            return
        code, out, err, _ = self._check()
        self.assertEqual(code, 1, out + err)
        self.assertIn("cannot be used: it is a link to a file that is not there.", self._key_line(out)[0])

    # ---- host (second review)

    def test_host_must_be_a_host_name_or_an_ip_address(self):
        for good in ("127.0.0.1", "localhost", "0.0.0.0", "::1", "::", "192.168.1.5", "my-pc.example-tailnet.ts.net",
                     "MY-PC", "fe80::1", "my-pc.example-tailnet.ts.net.", "localhost.", "a." + "b" * 63 + ".c.",
                     ("x" * 63 + ".") * 3 + "y" * 61 + "."):                       # 253 characters and the dot
            with self.subTest(good=good):
                self.assertEqual(test_config(host=good).host, good)
        for bad in ("http://user:SECRET-host-marker@host.test:8791/x", "user:SECRET-host-marker@host.test",
                    "host.test:8791", "host.test/SECRET-host-marker", "", " 127.0.0.1", "127.0.0.1 ", "[::1]",
                    "a b", "host_name.test", "-x.test", "x-.test", "*.test", "a..b", "x" * 254, 8791, None, True,
                    ["127.0.0.1"], "127.0.0.1\n", ".", "host.test..", ".host.test", "a..b.", "a." + "b" * 64 + ".c.",
                    ("x" * 63 + ".") * 3 + "y" * 62 + ".", "host_name.test.", "-x.test.",
                    "fe80::1%SECRET-host-marker", "::1%SECRET-host-marker token=abc", "fe80::1%", "127.0.0.1%1"):
            with self.subTest(bad=repr(bad)[:30]), self.assertRaises(server.ConfigError) as cm:
                test_config(host=bad)
            self.assertIn("host must be a host name or an IP address", str(cm.exception))
            self.assertNotIn("marker", str(cm.exception))
            self.assertNotIn("host.test", str(cm.exception))
        self.assertIn('no "_" in a name', str(cm.exception))            # the error says what to change
        import socket
        number, name = socket.if_nameindex()[0]                         # an interface this computer really has
        for scope in (str(number), name):
            self.assertEqual(test_config(host=f"fe80::1%{scope}").host, f"fe80::1%{scope}")
        with mock.patch.object(socket, "if_nameindex", return_value=[(7, "eth0")]):
            self.assertTrue(server._is_host("fe80::1%7") and server._is_host("fe80::1%eth0"))
            for scope in ("8", "eth", "eth00", "7 ", "ETH0", "70"):
                self.assertFalse(server._is_host(f"fe80::1%{scope}"), scope)
        with mock.patch.object(socket, "if_nameindex", side_effect=OSError("cannot list")):
            self.assertFalse(server._is_host("fe80::1%7"))              # cannot be checked: not accepted
            self.assertTrue(server._is_host("fe80::1"))
        for bad_port in (True, False, "8791", 0, 65536, 8791.0):       # a yes/no is not a port number
            with self.subTest(port=repr(bad_port)), self.assertRaises(server.ConfigError):
                test_config(port=bad_port)

    def test_bad_host_ends_with_2_and_its_value_is_never_printed(self):
        for bad, argv in [(b, a) for b in ("http://someone:SECRET-host-marker@elsewhere.test:8791/mcp",
                                           "fe80::1%elsewhere-SECRET-host-marker")
                          for a in (("--check",), ("--show-config",), ())]:
            with self.subTest(bad=bad[:12], argv=argv):
                code, out, err, asked = self._check(env={"ORCA_DUET_HOST": bad}, argv=argv)
                self.assertEqual((code, out, asked), (2, "", []))
                self.assertIn("Config error: host must be a host name or an IP address", err)
                self.assertNotIn("marker", err)
                self.assertNotIn("elsewhere", err)

    def test_the_note_about_a_wide_host_does_not_say_listening(self):
        """The note comes before the port is opened. Only serve() may say that the server listens."""
        import io
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, self.env | {"ORCA_DUET_HOST": "0.0.0.0"}), \
                mock.patch.object(server, "serve", return_value=1) as serve, mock.patch.object(server, "build_app"), \
                mock.patch.object(sys, "stderr", err), mock.patch.object(sys, "stdout", out):
            os.environ.pop("ORCA_AGENT_SESSION_ID", None)
            try:
                self.assertEqual(server.main([]), 1)             # the start failed (serve says so, not main)
            finally:
                server.configure(test_config())
        serve.assert_called_once()
        self.assertIn("Warning: host is set to 0.0.0.0, which is not only this computer. If the server starts "
                      "there, the key is the only protection.", err.getvalue())
        self.assertNotIn("listening", out.getvalue() + err.getvalue())


class KeyReplacementTest(unittest.TestCase):
    """--new-key only writes a new key file. A door that was built with the old key keeps the old key;
    only a server that starts again takes the new one. The command says so."""

    def setUp(self):
        self.state = Path(tempfile.mkdtemp(prefix="orca-duet-test-key-"))
        self.env = {"ORCA_DUET_CONFIG": str(_EMPTY_CONFIG), "ORCA_DUET_STATE_DIR": str(self.state),
                    "ORCA_DUET_PORT": "8799"}

    def tearDown(self):
        server.configure(test_config())

    async def _inner_app(self, scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    def _door(self, key):
        from starlette.testclient import TestClient
        return TestClient(server.BearerGate(self._inner_app, key, server.AuthLimiter(1000, 60, 300)))

    def _new_key(self):
        import io
        out = io.StringIO()
        with mock.patch.dict(os.environ, self.env), mock.patch.object(sys, "stdout", out), \
                mock.patch.object(server, "serve") as run:
            self.assertEqual(server.main(["--new-key"]), 0)
        run.assert_not_called()  # it writes the file and exits; it does not start a server
        return out.getvalue()

    def test_a_running_door_keeps_the_old_key_until_the_server_starts_again(self):
        with mock.patch.dict(os.environ, self.env):
            server.configure(server.load_config())
            old = server.ensure_key()
        running = self._door(old)  # what a server that is running holds
        self._new_key()
        new = server.CFG.key_file.read_text(encoding="utf-8").strip()
        self.assertEqual(server.CFG.key_file.parent, self.state)
        self.assertNotEqual(new, old)
        self.assertGreaterEqual(len(new), 48)
        # The running door has not changed.
        self.assertEqual(running.post("/mcp", headers={"Authorization": "Bearer " + old}).status_code, 200)
        self.assertEqual(running.post("/mcp", headers={"Authorization": "Bearer " + new}).status_code, 401)
        # A server that starts now reads the file again and takes only the new key.
        restarted = self._door(server.ensure_key())
        self.assertEqual(restarted.post("/mcp", headers={"Authorization": "Bearer " + new}).status_code, 200)
        self.assertEqual(restarted.post("/mcp", headers={"Authorization": "Bearer " + old}).status_code, 401)

    def test_starting_does_not_replace_a_key_that_exists(self):
        with mock.patch.dict(os.environ, self.env):
            server.configure(server.load_config())
            first = server.ensure_key()
            self.assertEqual(server.ensure_key(), first)

    def test_new_key_says_that_a_restart_is_needed_and_never_shows_the_key(self):
        said = self._new_key()
        new = server.CFG.key_file.read_text(encoding="utf-8").strip()
        self.assertNotIn(new, said)
        self.assertIn("still accepts the OLD key", said)
        self.assertIn("Stop it and start it again", said)
        self.assertIn("add it again with the new key", said)


class RemovalDocsTest(unittest.TestCase):
    """The two READMEs name every file the server writes, the command that turns Funnel off, and warn
    about the one that clears everything. Checked against the code, so a new file cannot be forgotten."""

    HERE = Path(__file__).resolve().parent
    DOCS = {"README.md": ("## Uninstall", "### Stop exposing it", "### Replacing the key"),
            "README.ja.md": ("## 消し方", "### 外への道を閉じる", "### 鍵の替え方")}
    OFF = "tailscale funnel --https=443 --set-path=/ off"     # names the one path; never the whole port
    LINE = "/ proxy http://127.0.0.1:8791"                    # what `tailscale funnel status` shows for this tool

    def _section(self, name, heading):
        """The text from a heading that starts with `heading` to the next heading of the same or a higher level."""
        lines = (self.HERE / name).read_text(encoding="utf-8").split("\n")
        level = len(heading) - len(heading.lstrip("#"))
        starts = [i for i, ln in enumerate(lines) if ln.startswith(heading)]
        self.assertEqual(len(starts), 1, f"{name}: {heading}")
        out = []
        for ln in lines[starts[0] + 1:]:
            marks = len(ln) - len(ln.lstrip("#"))
            if 0 < marks <= level and ln[marks:marks + 1] == " ":
                break
            out.append(ln)
        return "\n".join(out)

    def test_files_written_by_the_server_are_the_ones_the_readme_lists(self):
        c = server.Config(state_dir=str(Path(_TMP) / "listing"))
        written = sorted(p.name for p in (c.key_file, c.log_file, c.error_file, c.sent_file, c.access_file,
                                          c.writes_file, c.placed_file, c.seen_file, c.schema_file,
                                          c.schema_diff_file, c.run_file, c.answered_file, c.snoozed_file,
                                          c.heard_file, c.caught_file))
        self.assertEqual(written, ["access.log", "answered.jsonl", "calls.log", "caught.json", "errors.log",
                                   "heard.json", "key", "placed.jsonl", "run.json",
                                   "schema-diff.log", "schema.json", "seen.json", "sent.jsonl", "snoozed.json",
                                   "writes.log"])
        # Every path the code builds under the state folder is one of these.
        src = (self.HERE / "server.py").read_text(encoding="utf-8")
        import re
        built = sorted(set(re.findall(r'self\.state_path / "([^"]+)"', src)))
        self.assertEqual(built, written)
        # ... but for the lock of the state folder and the note next to the record of carried answers
        more = sorted(set(re.findall(r'CFG\.state_path / "([^"]+)"', src)) |
                      set(re.findall(r'_file\.with_name\("([^"]+)"\)', src)))
        self.assertEqual(more, ["answered.made", "server.lock"])
        written += more
        # ... and the keeper writes two more, which the table names as well
        keeper = (self.HERE / "autostart" / "keep_running.py").read_text(encoding="utf-8")
        kept = sorted(set(re.findall(r'state / f?"([^"]+)"', keeper)) | set(re.findall(r'with_name\("([^"]+)"\)', keeper)))
        self.assertEqual(kept, ["autostart-{port}.json", "autostart.log", "autostart.log.1"])
        for name, (uninstall, _, _) in self.DOCS.items():
            text = self._section(name, uninstall)
            port = "autostart-<port>.json" if name == "README.md" else "autostart-<番号>.json"
            for f in written + ["config.toml", port, "autostart.log"]:
                with self.subTest(doc=name, file=f):       # a row of its own, or one of two names in a row
                    self.assertRegex(text, r"\| (?:`[^`|]+` / )?`" + re.escape(f) + r"`(?: / `[^`|]+`)? \|")

    def test_uninstall_closes_the_way_in_first(self):
        for name, (uninstall, _, _) in self.DOCS.items():
            with self.subTest(doc=name):
                text = self._section(name, uninstall)
                self.assertIn(self.OFF, text)
                self.assertIn("tailscale funnel status", text)
                first_step = text.index("1. ")
                self.assertLess(first_step, text.index(self.OFF))
                self.assertLess(text.index(self.OFF), text.index("\n2. "))

    def test_every_off_command_names_the_path(self):
        """`off` without a path takes every path of the port, and asks only when there are several
        (Tailscale 1.106.4, removeWebServe). So no document may offer it without --set-path."""
        import re
        for name in ("README.md", "README.ja.md", "CHANGELOG.md", "SECURITY.md", "docs/prepublish-checklist.md"):
            text = (self.HERE / name).read_text(encoding="utf-8")
            offs = re.findall(r"tailscale (?:funnel|serve)[^`\n]*?\boff\b", text)
            with self.subTest(doc=name):
                for cmd in offs:
                    self.assertEqual(cmd, self.OFF)
                self.assertNotIn("--https=443 off", text)
        for name in self.DOCS:
            text = (self.HERE / name).read_text(encoding="utf-8")
            self.assertGreaterEqual(text.count(self.OFF), 3, name)       # stop, leaked key, uninstall

    def test_the_status_is_looked_at_before_anything_is_closed(self):
        """In each of the three places: first the status, then this tool's line (path and destination), and
        only then the command. The command is never in the same block as the first status."""
        import re
        for name, sections in self.DOCS.items():
            for heading in sections:
                text = self._section(name, heading)
                with self.subTest(doc=name, section=heading):
                    status, line, off = (text.index("tailscale funnel status"), text.index(self.LINE),
                                         text.index(self.OFF))
                    self.assertLess(status, line)
                    self.assertLess(line, off)
            for block in re.findall(r"```sh\n(.*?)```", (self.HERE / name).read_text(encoding="utf-8"), re.S):
                if self.OFF in block:
                    with self.subTest(doc=name, block=block[:40]):
                        # the block with the command starts with the command: the look before it is a step of
                        # its own, so that the three lines cannot be pasted in one go
                        self.assertTrue(block.lstrip().startswith(self.OFF), block)
                        self.assertIn("tailscale funnel status", block.split(self.OFF)[1])    # look again
        says = {"README.md": ("do not run the `off` command", "does not look at the destination",
                              "Keep `--set-path=/` in the command", "Only when that line is there",
                              "Expose it again only if you closed it in step 1",
                              "and with exactly the three\n   things you wrote down",
                              "use the command you first exposed it with, not this one"),
                "README.ja.md": ("`off` の命令を打たないでください", "行き先を見ずに", "`--set-path=/` は外さないでください",
                                 "その行がある時だけ", "外へ出し直すのは、手順1で閉じた時だけ",
                                 "控えた3つとぴったり同じ形にする", "初めに外へ出した時の命令を使い、この命令は打たない")}
        for name, phrases in says.items():
            text = (self.HERE / name).read_text(encoding="utf-8")
            for ph in phrases:
                with self.subTest(doc=name, phrase=ph):
                    self.assertIn(ph, text)

    def test_setup_says_to_look_at_everything_on_the_port_before_funnel_is_switched_on(self):
        """Funnel is on or off for a whole port (Tailscale: "the port will be completely public")."""
        says = {"README.md": ("## Make it reachable", "**Look at `tailscale serve status` first.**",
                              "also a path that was\n   \"tailnet only\" until now", "has to stay private, stop here",
                              "replaces an entry for `/` that is already there"),
                "README.ja.md": ("## 外から届くようにする", "**先に `tailscale serve status` を見る。**",
                                 "tailnet の中だけ(tailnet only)だった道も含めて", "ここで止めてください",
                                 "すでにある `/` の1件を置き換えます")}
        for name, (heading, first, *rest) in says.items():
            text = self._section(name, heading)
            with self.subTest(doc=name):
                self.assertLess(text.index(first), text.index("tailscale funnel --bg 8791"))    # before the command
                for ph in rest:
                    self.assertIn(ph, text)
        for name in self.DOCS:      # the leaked-key steps: the three things are written down before the path is closed
            k = self._section(name, self.DOCS[name][2])
            self.assertLess(k.index(self.OFF), k.index("tailscale funnel --bg 8791"))

    def test_the_leaked_key_steps_look_again_right_before_the_way_in_is_opened_again(self):
        """While the path was closed, a private entry may have been added on the port, or the path given to
        something else. So step 4 looks again and names the two cases to stop at, before its command, and in
        words that also fit another port or path (the ones written down in step 1)."""
        says = {"README.md": ("**Right before you do, look at `tailscale serve status` again.**", "Stop if",
                              "under the port you wrote down has to stay private",
                              "an entry added while the way in was closed becomes\n   public too",
                              "the path you wrote down has an entry now", "command would replace it"),
                "README.ja.md": ("**出し直す直前に、もう一度 `tailscale serve status` を見る。**", "出し直さずに止めてください",
                                 "控えた番号の下に外へ出したくない物が1つでもある時",
                                 "閉じている間に足された物も、インターネットから届くようになります",
                                 "控えた道に何かがもうある時", "命令がそれを置き換えます")}
        for name, (look, stop, *rest) in says.items():
            k = self._section(name, self.DOCS[name][2])
            step = k[k.index("\n4. "):k.index("\n5. ")]             # step 4 of the leaked-key steps (the first list)
            with self.subTest(doc=name):
                self.assertEqual(k.count("tailscale funnel --bg 8791"), 1)      # the one command that opens it again
                command = step.index("tailscale funnel --bg 8791")
                for ph in (look, stop, *rest):
                    self.assertIn(ph, step)
                    self.assertLess(step.index(ph), command, ph)

    def test_shared_folder_only_files_whose_origin_can_be_told_are_deleted(self):
        says = {"README.md": ("How to tell that it is this tool's", "a name does not tell who made a file",
                              "that was already there", "leave it", "Do not delete the folder",
                              "only if you made it for this tool", "`.venv` only when you made it there for this tool",
                              "a `.venv` that was there before, or whose origin you do not know",
                              "The file does not tell: the server uses a `key` that was already there",
                              "Use a folder that holds nothing else"),
                "README.ja.md": ("この道具の物だと確かめる方法", "名前だけでは、誰が作ったファイルかは分かりません",
                                 "前からあった", "残します", "フォルダは消しません", "この道具のために作ったフォルダで",
                                 "`.venv` を消すのは、この道具のためにそこに作った時だけです",
                                 "誰が作ったか分からない `.venv` は残します", "ファイルを見ても分かりません",
                                 "ほかの物が入っていないフォルダにしてください")}
        for name, phrases in says.items():
            text = (self.HERE / name).read_text(encoding="utf-8")
            for ph in phrases:
                with self.subTest(doc=name, phrase=ph):
                    self.assertIn(ph, text)
            unin = self._section(name, self.DOCS[name][0])
            self.assertNotIn("delete only the four files there", unin)          # the old advice: by name
            self.assertNotIn("そこの4つのファイルだけを消し", unin)
            self.assertIn("--show-config", unin)
        self.assertIn("Use a folder that holds nothing else",
                      (self.HERE / "config.example.toml").read_text(encoding="utf-8"))

    def test_stop_exposing_and_key_sections_exist_and_name_the_off_command(self):
        for name, (_, stop, key) in self.DOCS.items():
            with self.subTest(doc=name):
                self.assertIn(self.OFF, self._section(name, stop))
                self.assertIn("--set-path=/ off", self._section(name, stop))
                k = self._section(name, key)
                self.assertIn("--new-key", k)
                self.assertIn(self.OFF, k)       # the leaked-key steps start by closing the way in
                self.assertIn("calls.log", k)
                self.assertLess(k.index(self.OFF), k.index("server.py --new-key"))

    def test_reset_is_only_mentioned_as_a_warning(self):
        warn = {"README.md": ("is not the way to stop this server", "Do not use `tailscale funnel reset` unless"),
                "README.ja.md": ("使わないでください", "使っていない時だけ")}
        for name in self.DOCS:
            lines = (self.HERE / name).read_text(encoding="utf-8").split("\n")
            hits = [ln for ln in lines if "funnel reset" in ln]
            self.assertGreaterEqual(len(hits), 2, name)
            for ln in hits:
                with self.subTest(doc=name, line=ln[:60]):
                    self.assertTrue(any(w in ln for w in warn[name]), ln)
                    self.assertFalse(ln.lstrip().startswith("tailscale"), ln)  # never as a command to copy

    def test_the_size_of_server_py_in_the_readmes_is_about_right(self):
        """Both READMEs ask the reader to read server.py and say how long it is."""
        import re
        lines = len((self.HERE / "server.py").read_text(encoding="utf-8").splitlines())
        for name, pattern in (("README.md", r"`server\.py` \(about ([\d,]+) lines\)"), ("README.ja.md", r"約(\d+)行")):
            m = re.search(pattern, (self.HERE / name).read_text(encoding="utf-8"))
            self.assertIsNotNone(m, name)
            said = int(m.group(1).replace(",", ""))
            self.assertLess(abs(said - lines), lines * 0.15, f"{name} says {said}, server.py has {lines} lines")

    def test_no_command_that_deletes_files_is_offered(self):
        """The files are named; the reader deletes them. A copied delete command with a wrong folder is worse."""
        import re
        for name in self.DOCS:
            text = (self.HERE / name).read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"(?m)^\s*(rm |rmdir |del |Remove-Item )", text), name)


class DoorDocsTest(unittest.TestCase):
    """What both READMEs say about the Origin record, the lock and the key file, held against the code."""

    HERE = Path(__file__).resolve().parent
    SAYS = {"README.md": ("With the default settings, and when that one old key is the only wrong key",
                          "With `auth_fail_limit = 1`, one wrong key is enough to lock",
                          "may be claude.ai retrying one key by itself",
                          "The lines do not say which key was sent or who sent it",
                          "Key file error: ... it is empty", "never starts with an empty key",
                          "A request with the right key still passes", "**The lock therefore does not limit guessing**",
                          "does not start with one shorter than 32 characters", "It looks at the length only",
                          "which is one of five things", "at most 80 characters"),
            "README.ja.md": ("既定の設定で、正しくない鍵がその古い鍵1本だけなら", "`auth_fail_limit` を 1 にしている時は",
                             "自分で試し直した可能性があります", "どの鍵が送られたか・誰が送ったかは残らない",
                             "Key file error: ... it is empty", "空の鍵のままサーバーが起動することはありません",
                             "正しい鍵の要求は、締め出しの間も通ります",
                             "**ですから、締め出しは当てずっぽうの回数を抑えません。**",
                             "32文字より短い鍵では起動しません", "見るのは長さだけ",
                             "値は5つのどれか", "80文字まで")}

    def test_readmes_say_what_the_code_does(self):
        self.assertEqual(server.ORIGIN_MAX, 80)
        for name, phrases in self.SAYS.items():
            text = (self.HERE / name).read_text(encoding="utf-8")
            for ph in phrases + (f"`{server.ORIGIN_OTHER}`",):
                with self.subTest(doc=name, phrase=ph):
                    self.assertIn(ph, text)
            # the old, too certain wordings are gone
            for gone in ("are claude.ai retrying one key by itself", "試し直した印で", "replaced by `?`",
                         "`?` に置き換え", "even with the right key", "even the new key is", "正しい鍵でも全部 429",
                         "新しい鍵も断られる", "本人も締め出され続ける"):
                self.assertNotIn(gone, text)
        for name in ("server.py", "config.example.toml", "SECURITY.md"):
            self.assertNotIn("even with the right key", (self.HERE / name).read_text(encoding="utf-8"), name)
        self.assertIn("**The door lock does not limit guessing.**",
                      (self.HERE / "SECURITY.md").read_text(encoding="utf-8"))
        log = (self.HERE / "CHANGELOG.md").read_text(encoding="utf-8")
        for ph in (f"`{server.ORIGIN_OTHER}`", "Invalid Content-Type header (value not shown)",
                   "A key file that is there but empty now stops the start"):
            self.assertIn(ph, log)


class CheckDocsTest(unittest.TestCase):
    """What both READMEs and the changelog say about --check, the three one-off options and `host`."""

    HERE = Path(__file__).resolve().parent
    SAYS = {"README.md": ("A name with `_` in it is refused: write the IP address, or another name of that computer "
                          "without `_`", "One dot at the end of a name is allowed", "a port from 1 to 65535",
                          "only one of them can be given", "`no_key`, or `locked` while its door is locked",
                          "it connects to nothing", "`host` is a host name or an IP address and nothing else",
                          "or is a link to a file that is gone is a `FAIL`", "and in `settings` where they come",
                          "and the address belongs to this computer"),
            "README.ja.md": ("IP アドレスか、その PC の下線の無い別の名前に書き直してください", "名前の末尾のドット1つは書けます",
                             "1〜65535 のポート", "一緒には指定できません", "`no_key` か、締め出しの間なら `locked`", "どこにもつながず",
                             "ホスト名か IP アドレスだけ", "行き先の消えたリンクである、のどれかなら `FAIL`", "`settings` の欄に",
                             "その住所がこの PC の物である時だけ"),
            "CHANGELOG.md": ("write the IP address, or another name of that computer without `_`",
                             "One dot at\n  the end of a name is allowed", "only a file that is really not there",
                             "or a link to a file that is gone is a `FAIL`", "a port from 1 to 65535",
                             "cannot be combined", "**`host` must be a host name or an IP address.**",
                             "is a `Config error` with exit code 2", "and only to this computer",
                             "`Warning: host is set to ...`")}

    def test_documents_say_what_the_code_does(self):
        for name, phrases in self.SAYS.items():
            text = (self.HERE / name).read_text(encoding="utf-8")
            for ph in phrases:
                with self.subTest(doc=name, phrase=ph):
                    self.assertIn(ph, text)
        src = (self.HERE / "server.py").read_text(encoding="utf-8")
        self.assertIn('print(f"Warning: host is set to {CFG.host}', src)
        self.assertNotIn("Warning: listening on", src)


class FirstReadDocsTest(unittest.TestCase):
    """What a reader who sets this up for the first time needs from the two READMEs, held against the code
    where there is code to hold it against."""

    HERE = Path(__file__).resolve().parent
    _section = RemovalDocsTest._section
    ONE_OFF = ("--check", "--show-config", "--new-key", "--version")

    def _rows(self, name):
        """The settings table: per row, the code words of the key, the default and the variable column."""
        import re
        rows = []
        for ln in (self.HERE / name).read_text(encoding="utf-8").split("\n"):
            cells = [c.strip() for c in ln.split("|")]
            if len(cells) == 6 and cells[3].startswith("`ORCA_DUET_"):
                rows.append(tuple(tuple(re.findall(r"`([^`]*)`", c)) for c in cells[1:4]))
        return rows

    def test_the_settings_table_is_the_same_in_both_languages_and_as_the_code(self):
        rows = self._rows("README.md")
        self.assertEqual(self._rows("README.ja.md"), rows)
        defaults = server.Config()
        seen = []
        for names, values, variables in rows:
            seen += names
            for i, name in enumerate(names):
                with self.subTest(setting=name):
                    if len(variables) == len(names):
                        self.assertEqual(variables[i], server.ENV_PREFIX + name.upper())
                    else:       # one shortened name for the three settings of the lock
                        self.assertEqual(variables, ("ORCA_DUET_AUTH_...",))
                        self.assertTrue(name.startswith("auth_"))
                    if name == "bots":
                        self.assertEqual((values, defaults.bots), (("[]",), []))
                    elif name == "state_dir":
                        self.assertEqual(Path(values[0]).parts[-2:], server.default_state_dir().parts[-2:])
                    elif name != "orca_exe":
                        self.assertEqual(values[i], str(getattr(defaults, name)))
        # no setting is left out, none is made up; the two that the config file alone can set are named below
        # the table in both languages
        self.assertEqual(sorted(seen + sorted(server._FILE_ONLY_FIELDS)), sorted(server._FIELDS))
        for name in ("README.md", "README.ja.md"):
            text = (self.HERE / name).read_text(encoding="utf-8")
            after = text[text.index("| `entrance` | `none` | `ORCA_DUET_ENTRANCE` |"):][:900]
            for field in server._FILE_ONLY_FIELDS:
                self.assertIn(f"`{field}`", after, name)
        ja = self._section("README.ja.md", "## 設定")
        self.assertIn("60秒の間に失敗が5回で、300秒締め出します", ja)
        self.assertEqual((defaults.auth_fail_window_sec, defaults.auth_fail_limit, defaults.auth_lockout_sec),
                         (60, 5, 300))

    def test_the_commands_the_readme_calls_free_of_the_packages_run_without_them(self):
        """Both READMEs say that the four one-off commands need only what comes with Python. Run with the
        installed packages made unimportable, a folder of their own, no orca and a port nobody uses."""
        says = {"README.md": ("uses only what comes with Python", "The Python\nof the virtual environment runs every command",
                              "python3 -m venv .venv", "`./.venv/bin/python server.py --check`"),
                "README.ja.md": ("Python に付いてくる部品だけで動く", "仮想環境の Python なら、どの命令も動きます",
                                 "python3 -m venv .venv", "`./.venv/bin/python server.py --check`")}
        for name, (only, venv, python3, example) in says.items():
            whole = (self.HERE / name).read_text(encoding="utf-8")     # (its block has `# Windows` lines: no _section)
            start, end = {"README.md": ("\n## Install\n", "\n## Configure\n"),
                          "README.ja.md": ("\n## 入れ方\n", "\n## 設定\n")}[name]
            text = whole[whole.index(start):whole.index(end)]
            with self.subTest(doc=name):
                for ph in (only, venv, python3, example, *("`" + o + "`" for o in self.ONE_OFF)):
                    self.assertIn(ph, text)
        import socket
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        folder = Path(tempfile.mkdtemp(prefix="one-off-", dir=_TMP))
        env = {k: v for k, v in os.environ.items() if not k.startswith(server.ENV_PREFIX)}
        env.update(ORCA_DUET_STATE_DIR=str(folder), ORCA_DUET_CONFIG=str(folder / "none.toml"),
                   ORCA_DUET_PORT=str(port), ORCA_DUET_ORCA_EXE=str(folder / "no-orca"), PYTHONIOENCODING="utf-8")
        (folder / "none.toml").write_bytes(b"")
        code = ("import runpy, sys\n"
                "sys.modules['mcp'] = sys.modules['uvicorn'] = None      # `import mcp` now fails\n"
                "sys.argv = ['server.py', sys.argv[1]]\n"
                "runpy.run_path('server.py', run_name='__main__')\n")
        for option in self.ONE_OFF:
            with self.subTest(option=option):
                r = subprocess.run([sys.executable, "-c", code, option], cwd=self.HERE, env=env, capture_output=True,
                                   encoding="utf-8", errors="replace", timeout=60)
                out = r.stdout + r.stderr
                self.assertNotIn("No module named", out)
                self.assertNotIn("Traceback", out)
                self.assertIn(r.returncode, (0, 1) if option == "--check" else (0,), out)      # 1: no orca here
        self.assertTrue((folder / "key").is_file())                 # --new-key did its work
        r = subprocess.run([sys.executable, "-c", "import sys; sys.modules['mcp'] = None\nimport mcp"],
                           capture_output=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertIn("ModuleNotFoundError", r.stderr)               # the way the packages were hidden does hide them

    def test_the_folder_of_the_config_file_is_made_before_the_file_is_copied_and_orca_is_named_first(self):
        says = {"README.md": ("## Configure", "**From here on, type the commands in a terminal tab inside Orca**",
                              "copying replaces it: keep yours and do not copy"),
                "README.ja.md": ("## 設定", "**ここから先の命令は、Orca の中の端末のタブで打ちます**",
                                 "写すと上書きされます。写さずに、それを使ってください")}
        pairs = (('New-Item -ItemType Directory -Force "$env:USERPROFILE\\.config\\orca-duet-mcp"',
                  'Copy-Item config.example.toml "$env:USERPROFILE\\.config\\orca-duet-mcp\\config.toml"'),
                 ("mkdir -p ~/.config/orca-duet-mcp", "cp config.example.toml ~/.config/orca-duet-mcp/config.toml"))
        self.assertEqual(server.default_state_dir().parts[-2:], (".config", "orca-duet-mcp"))
        for name, (heading, orca_tab, keep) in says.items():
            text = self._section(name, heading)
            with self.subTest(doc=name):
                self.assertLess(text.index(orca_tab), text.index("\n1. "))
                self.assertIn(keep, text)
                for make, copy in pairs:
                    self.assertLess(text.index("\n1. "), text.index(make))
                    self.assertLess(text.index(make), text.index(copy))
                    self.assertLess(text.index(copy), text.index("\n2. "))

    def test_the_way_in_is_opened_knowing_what_it_does_and_the_connector_url_ends_in_mcp(self):
        says = {"README.md": ("## Make it reachable",
                              "**Read [Security: read this before you expose it](#security-read-this-before-you-expose-it) first.**",
                              ("`No serve config`", "from another terminal tab", "an address like `https://<machine>.<tailnet>.ts.net`.",
                               "that address plus `/mcp`", "`https://my-pc.example-tailnet.ts.net/mcp`",
                               "stays open when you stop the server and when you restart the computer"),
                              ("ts.net/`", "plus `mcp`"), "## Security: read this before you expose it"),
                "README.ja.md": ("## 外から届くようにする", "**先に「危うさ(外に出す前に読んでください)」の節を読んでください。**",
                                 ("`No serve config`", "別の端末のタブで", "`https://<機器の名前>.<tailnet の名前>.ts.net` の形の住所",
                                  "その後ろに `/mcp` を付けた", "`https://<機器の名前>.<tailnet の名前>.ts.net/mcp`",
                                  "サーバーを止めても、PC を起動し直しても、閉じる命令を打つまで開いたままです"),
                                 ("ts.net/`", "その後ろに `mcp`"), "## 危うさ(外に出す前に読んでください)")}
        for name, (heading, first, phrases, gone, target) in says.items():
            text = self._section(name, heading)
            steps = text[:text.index("\n### ")]                     # up to "Stop exposing it"
            with self.subTest(doc=name):
                self._section(name, target)                         # the section the reader is sent to is there
                self.assertLess(steps.index(first), steps.index("\n1. "))
                for ph in phrases:
                    self.assertIn(ph, steps)
                for ph in gone:                                     # the form that led to "...ts.netmcp"
                    self.assertNotIn(ph, steps)
                self.assertEqual(steps.count(".ts.net/mcp"), 2)     # the form, and what its end looks like

    def test_the_off_command_tailscale_prints_after_the_way_in_is_opened_is_not_to_be_run(self):
        """`tailscale funnel --bg` ends its output with "To disable the proxy, run: ..." and an `off` that names
        no path (Tailscale 1.106.4, messageForPort). The step that opens the way in says so, after its
        command, and sends the reader to the section that closes one path. The printed command is not quoted
        (test_every_off_command_names_the_path)."""
        says = {"README.md": ("## Make it reachable", "**Do not run the command of that line.**", "It is an `off` without a path",
                              "To close the way in, use the steps of\n   [Stop exposing it](#stop-exposing-it)."),
                "README.ja.md": ("## 外から届くようにする", "**その行の命令は打たないでください。**", "道を書かない `off` で",
                                 "閉じる時は「外への道を閉じる」の節の手順を使います。")}
        for name, (heading, do_not, why, instead) in says.items():
            text = self._section(name, heading)
            steps = text[:text.index("\n### ")]
            step = steps[steps.index("\n3. "):steps.index("\n4. ")]
            with self.subTest(doc=name):
                self.assertEqual(step.count("`To disable the proxy, run:`"), 1)
                order = [step.index(ph) for ph in ("tailscale funnel --bg 8791", "`To disable the proxy, run:`",
                                                   do_not, why, instead)]
                self.assertEqual(order, sorted(order))

    def test_the_key_can_be_copied_on_each_system_and_the_first_things_to_ask_are_given(self):
        says = {"README.md": ("## Add it to claude.ai", "### Try it", "### Replacing the key",
                              ("also an empty\n   one", "cannot choose one of the item's answers and cannot change\n   its state",
                               "If it does not, ask \"wait for the reply\"")),
                "README.ja.md": ("## claude.ai にコネクタを足す", "### 使ってみる", "### 鍵の替え方",
                                 ("(空の一覧でも)", "項目の選択肢を選ぶ事も、状態を変える事もできません", "待たない時は「返事を待って」"))}
        for name, (heading, try_it, key, phrases) in says.items():
            text = self._section(name, heading)
            with self.subTest(doc=name):
                for cmd in ('Get-Content "$env:USERPROFILE\\.config\\orca-duet-mcp\\key" | Set-Clipboard',
                            "pbcopy < ~/.config/orca-duet-mcp/key", "xclip -selection clipboard < ~/.config/orca-duet-mcp/key",
                            "wl-copy < ~/.config/orca-duet-mcp/key"):
                    self.assertLess(text.index(cmd), text.index("\n" + try_it))
                self.assertLess(text.index("\n" + try_it), text.index("\n" + key))      # right after the steps
                first = self._section(name, try_it)
                for ph in (*phrases, *("`" + t + "`" for t in ("list_needs_you", "show_item", "ask_orchestrator",
                                                             "wait_reply", "read_replies"))):
                    self.assertIn(ph, first)
        made = Path(tempfile.mkdtemp(prefix="copy-", dir=_TMP)) / "key"
        server._write_new(made, "k" * 64)
        self.assertEqual(made.read_bytes(), b"k" * 64)              # no newline after the key: `<` copies the key only

    def test_the_japanese_readme_says_what_its_own_words_mean_and_where_a_first_reader_may_skip(self):
        ja = (self.HERE / "README.ja.md").read_text(encoding="utf-8")
        words = ja[ja.index("### この説明で使う言葉"):ja.index("## できること")]
        for row in ("| MCP サーバー・カスタムコネクタ |", "| tailnet |", "| Serve・Funnel |", "| 番号 | 多くはポート番号",
                    "| 道 | Funnel の話では URL のパス", "| 見出し | HTTP ヘッダー", "| 住所 | アドレス"):
            self.assertIn(row, words)
        en = (self.HERE / "README.md").read_text(encoding="utf-8")
        self.assertIn("a *tailnet* is the private network of your own devices", self._section("README.md", "## Requirements"))
        for text, phrases in ((ja, ("初めて入れる時は、先に「要る物」の節へ進み", "初めて設定している途中なら、止めずに次の節へ進みます",
                                    "ここを飛ばして「claude.ai にコネクタを足す」の節へ進みます")),
                              (en, ("you can go on to [Requirements](#requirements) and come back later",
                                    "do not stop it; go on to the next section",
                                    "skip it and go\non to [Add it to claude.ai](#add-it-to-claudeai-as-a-custom-connector)"))):
            for ph in phrases:
                self.assertIn(ph, text)


class ReleaseDocsTest(unittest.TestCase):
    """What has to be true of the documents of a version that is published: its date, a private way to
    report a weak point, and a "tested" list that says no more than what was run."""

    HERE = Path(__file__).resolve().parent
    _section = RemovalDocsTest._section
    TESTED = {"README.md": ("## What has been tested", "Checked for version 0.1.1", "Checked with version 0.1.0",
                            "Not checked yet:"),
              "README.ja.md": ("## 確かめた範囲", "版 0.1.1 で確かめた", "版 0.1.0 で確かめ", "まだ確かめていない:")}
    # 0.2.0 moved to another major version of the MCP package. What was run with the MCP package 2 stands in a
    # list of its own, in front of the list for 0.1.1. Its first words name the version in server.py: a
    # version that has no list of its own does not borrow this one.
    # The newest version that was published. The version in server.py may be ahead of it: then the changelog
    # has that one under "Unreleased", without a date, and the lists for it stand in front of these.
    RELEASED = "0.3.0"
    # The version that moved the server to the MCP package 2. Its lists, its entry in the changelog and its
    # run of the checklist are kept as they were written; a later version has lists of its own in front.
    MCP2 = "0.2.0"
    NEWER = {"README.md": f"Checked for version {MCP2} (",
             "README.ja.md": f"版 {MCP2} で確かめた("}
    # The one trial of this version over the real path is one entry of that list.
    REAL = {"README.md": "- The real path on ", "README.ja.md": "- 本番の道("}

    def _read(self, name):
        return (self.HERE / name).read_text(encoding="utf-8")

    def _real_path(self, name):
        """The list for this version in two parts: its one entry about the real path, and all the rest."""
        newer = self._newer(name)
        self.assertEqual(newer.count(self.REAL[name]), 1)
        a = newer.index(self.REAL[name])
        b = newer.index("\n- ", a)
        return newer[a:b], newer[:a] + newer[b:]

    def _tested(self, name):
        """The three lists of "What has been tested": this version, the version before, not checked."""
        heading, now, before, never = self.TESTED[name]
        text = self._section(name, heading)
        a, b, c = text.index(now), text.index(before), text.index(never)
        self.assertLess(a, b)
        self.assertLess(b, c)
        return text[a:b], text[b:c], text[c:]

    def _newer(self, name):
        """The list for this version (the MCP package 2): from its first line to the list for 0.1.1."""
        heading, now = self.TESTED[name][:2]
        text = self._section(name, heading)
        a, b = text.index(self.NEWER[name]), text.index(now)
        self.assertLess(a, b)
        return text[a:b]

    def _pinned(self):
        import re
        pins = dict(re.findall(r"^([A-Za-z0-9_.-]+)==([^\s#]+)", self._read("requirements.txt"), re.M))
        return pins["mcp"], pins["uvicorn"]

    def test_the_changelog_has_this_version_with_its_date_on_top(self):
        import re
        log = self._read("CHANGELOG.md")
        heads = [ln for ln in log.split("\n") if ln.startswith("## ")]
        unreleased = server.__version__ != self.RELEASED
        if unreleased:
            # The version in server.py is not published: it has no heading and no date of its own. It stands
            # under "Unreleased", which names the number as a plan and says that it was not run on a Mac.
            self.assertEqual(heads[0], "## Unreleased")
            self.assertNotIn(f"## {server.__version__}", log)
            plan = log[log.index("## Unreleased"):log.index("\n## ", log.index("## Unreleased") + 3)]
            self.assertIn(f"Planned as {server.__version__}. Not published: the number is a plan and there is no date yet.",
                          plan)
            self.assertIn("**not run on a Mac or on Linux, and connected to claude.ai once, for one voice\n"
                          "conversation in the desktop app**", plan)
            self.assertNotRegex(plan.split("### ")[0], r"\d{4}-\d{2}-\d{2}")
        if heads[0] == "## Unreleased":             # changes after the newest version, without a number yet
            heads = heads[1:]
        self.assertRegex(heads[0], r"\A## " + re.escape(self.RELEASED) + r" \(\d{4}-\d{2}-\d{2}\)\Z")
        for head in heads:
            self.assertRegex(head, r"\A## \d+\.\d+\.\d+ \(\d{4}-\d{2}-\d{2}\)\Z")
        dates = [h.split("(")[1] for h in heads]
        self.assertEqual(dates, sorted(dates, reverse=True))        # newest first
        self.assertNotIn("not released", self._read("CHANGELOG.md"))
        if not unreleased:
            # The version in server.py is published: its entry says when, and says in its first lines what
            # it was not run on. No word of the time before is left.
            day = dates[0].rstrip(")")
            top = log[log.index(heads[0]):log.index("\n## ", log.index(heads[0]) + 3)].split("### ")[0]
            self.assertIn(f"Published on {day} (tag `v{self.RELEASED}`). Made and tried on one Windows\n", top)
            self.assertIn("**not run on a Mac or a Linux computer of our own (its tests passed on the\n"
                          "machines of GitHub), and connected to claude.ai twice, for two voice\n"
                          "conversations in the desktop app**", top)
            for word in ("Unreleased", "Planned as", "Not published", "is a plan"):
                self.assertNotIn(word, log, word)
            for name in ("README.md", "README.ja.md", "docs/prepublish-checklist.md"):
                for word in ("not published", "Unreleased", "was pushed", "まだ公開していない版", "は公開していません", "push して"):
                    self.assertNotIn(word, self._read(name), f"{name}: {word}")
        last = re.search(r"(?m)^## Last run \((\d{4}-\d{2}-\d{2}), version ([\d.]+)[,)]",
                         self._read("docs/prepublish-checklist.md"))
        self.assertIsNotNone(last)                                  # the checklist was run for the published
        self.assertEqual(last.group(2), self.RELEASED)              # version, not before the date of its entry
        self.assertGreaterEqual(last.group(1) + ")", dates[0])
        if unreleased:                                              # and it says that it was not run for the new one
            self.assertIn(f"\n## Version {server.__version__} (not published): this checklist has not been run for it\n",
                          self._read("docs/prepublish-checklist.md"))
        # the first lines of both READMEs and their sample start screen name this version, and the version
        # before it is the one the changelog has next
        version, older = server.__version__, heads[0 if unreleased else 1].split()[1]
        self.assertNotEqual(version, older)
        status = {"README.md": (f"> Status: version {version}, an early release. It was published on "
                                f"{dates[0].rstrip(')')} (tag `v{version}`).\n", f"for what changed since {older}. "),
                  "README.ja.md": (f"> 状態: 版 {version}(出たばかりの版)。{dates[0].rstrip(')')} に公開しました"
                                   f"(版の印は `v{version}`)。", f"、{older} から変わった所は [CHANGELOG.md](CHANGELOG.md)")}
        if unreleased:
            status = {"README.md": (f"> Status: version {version}, not published yet (in the changelog it stands under "
                                    f"\"Unreleased\", without a date).", f"for what changed since {older}. "),
                      "README.ja.md": (f"> 状態: 版 {version}(まだ公開していない版。変更の記録では「Unreleased」の下にあり、日付はありません)。",
                                       f"、{older} から変わった所は [CHANGELOG.md](CHANGELOG.md)")}
        for name, phrases in status.items():
            text = self._read(name)
            with self.subTest(doc=name):
                for ph in phrases:
                    self.assertIn(ph, text)
                self.assertEqual(re.findall(r"(?:> Status: version|> 状態: 版) ([\d.]+\d)", text), [version])
                self.assertEqual(re.findall(r"(?m)^orca-duet MCP ([\d.]+\d)(?:$|: listening on )", text), [version, version])
                self.assertEqual(len(re.findall(r"orca-duet MCP \d", text)), 2)      # and there is no third one

    def test_what_was_run_with_the_mcp_package_2_is_kept_apart_from_what_was_seen_with_0_1_1(self):
        """0.1.1 ran on the MCP package 1 and was seen working with claude.ai several times. This version runs
        on the MCP package 2; over the real path it was tried once, and the rest is automatic tests. The lists
        must not let the first stand for the second: this version's list has one entry about the real path,
        which says what that one trial showed, and nothing of the runs with 0.1.1."""
        import re
        mcp, uvicorn = self._pinned()
        version = self.MCP2             # these lists are the record of the version that made that move
        self.assertEqual(mcp.split(".")[0], str(server.MCP_MAJOR))
        says = {"README.md": (f"Windows 11, Python 3.12, mcp {mcp}, uvicorn {uvicorn}",
                              "But for the one entry\nabout the real path, these are automatic tests and our own requests",
                              "in which\nno claude.ai, no Tailscale and no real Orca took part",
                              "All of them ran on one computer, but for the last\nentry, which ran on the machines of GitHub:",
                              "- The real path on ", "- Unit tests (`test_server.py`)",
                              "all passed and none skipped", "`requirements.txt` and `constraints.txt` alone",
                              "Both ways a client can talk",
                              "(`subscriptions/listen`) is answered with \"method not found\"\n  when the client accepts a stream",
                              "A start with the MCP package 1 still installed", "Calls at the same moment",
                              "Header values and the screen", "each broken on purpose",
                              "`pip-audit` over `constraints.txt`: no known vulnerabilities on 2026-12-10.\n- The list of packages",
                              "The workflow on GitHub installed the pinned packages on all 12 (the next entry)",
                              "which versions it\n  installed there was not looked at."),
                "README.ja.md": (f"Windows 11・Python 3.12・mcp {mcp}・uvicorn {uvicorn}",
                                 "本番の道の1件のほかは、自動の試験と、サーバーへ自分で打った要求",
                                 "そこでは claude.ai・Tailscale・本物の Orca は使っていません",
                                 "最後の1件は GitHub の機械で回し、ほかはどれも1台の PC で回しました:",
                                 "- 本番の道(", "- 単体の試験(`test_server.py`)",
                                 "全部通り、飛ばされた試験は無い", "`requirements.txt` と `constraints.txt` だけから作った",
                                 "2 系のサーバーと話す2つの形", "(`subscriptions/listen`)には「その方法は無い」と答え",
                                 "1 系の部品が入ったままでの起動", "同時の呼び出し", "見出しの値と画面", "1つずつわざと壊す",
                                 "`constraints.txt` への `pip-audit`: 2026-12-10 の時点で既知の弱点なし。\n- Windows・Linux・macOS と",
                                 "12通りとも、GitHub の自動の試験(次の項目)が固定した部品を入れた",
                                 "そこで入った版は見ていない。")}
        # the workflow on GitHub: the last entry of the list for this version. It names the commit it ran for
        # and what was seen, and leaves alone what was not: the numbers of tests, a real Orca, Tailscale or
        # claude.ai, and the run for the commit that wrote it
        ci = {"README.md": ("- The workflow on GitHub (`.github/workflows/tests.yml`) for the commit `dac4d61`, as seen on 2026-12-11",
                            "12 jobs of tests (`ubuntu-latest`, `windows-latest` and `macos-latest`, each with Python 3.11, 3.12, 3.13\n"
                            "  and 3.14)", "the job of `pip-audit` over the pinned packages all passed.",
                            "The job on `macos-latest` with\n  Python 3.11 did not start the first time",
                            "it was run again on its own and\n  passed.",
                            "How many tests ran in each job, and whether any was skipped, was not noted.",
                            "The tests use the fake\n  orca, so this does not check a real Orca, Tailscale or claude.ai on any of these systems.",
                            "the workflow runs again for\n  it, and that run is not counted here."),
              "README.ja.md": ("- GitHub の自動の試験(`.github/workflows/tests.yml`)を、コミット `dac4d61` について(結果を見たのは 2026-12-11)。",
                               "試験の12件の仕事(`ubuntu-latest`・`windows-latest`・`macos-latest` のそれぞれで Python 3.11・3.12・3.13・3.14)",
                               "固定した部品への `pip-audit` の1件が、全部成功した。",
                               "`macos-latest` の Python 3.11 の1件は、1回目は GitHub の機械が割り当てられず始まらなかった",
                               "その1件だけを走らせ直して成功した。",
                               "それぞれの仕事で何件の試験が走ったか、飛ばされた試験があったかは、記録していない。",
                               "試験は偽の orca を使うので、どの OS でも、本物の Orca・Tailscale・claude.ai を確かめた事にはならない。",
                               "このコミットでも自動の試験はもう一度走るが、その結果はここに数えていない。")}
        old = {"README.md": ("which used the MCP package 1, and not repeated with the MCP package 2", "mcp 1.30.0",
                             'In this list, "this version" means 0.1.1'),
               "README.ja.md": ("MCP の部品は 1 系。2 系ではやり直していない", "mcp 1.30.0", "この一覧の「この版」は 0.1.1 のことです")}
        # the one trial: the day, the path, the four tools, which code ran, and that no more was written down
        trial = {"README.md": ("- The real path on 2026-12-10: a claude.ai conversation → Tailscale Funnel → a Windows 11 PC with the code\n"
                               "  of this version → Orca.",
                               "`list_needs_you`, `show_item`, `ask_orchestrator` and `wait_reply` worked.",
                               "The server ran the code as it was before the version number was set",
                               "its `server.py` differs from this\n  version in that number only",
                               "Written down is no more than this:", "not which connector was used",
                               "not which app", "not how often a tool was called or what each answer held."),
                 "README.ja.md": ("- 本番の道(2026-12-10): claude.ai の会話 → Tailscale Funnel → この版のコードを動かした Windows 11 の PC → Orca。",
                                  "`list_needs_you`・`show_item`・`ask_orchestrator`・`wait_reply` が通った。",
                                  "サーバーが動かしていたのは、版の数字を付ける前のコード",
                                  "その `server.py` とこの版の違いは、版の数字だけ",
                                  "残っている記録はここまでで", "どのコネクタを使ったか", "どのアプリか",
                                  "道具を何回呼んだか、それぞれの答えの中身は、残っていない。")}
        # what the runs with 0.1.1 showed and this trial did not: none of it may stand in the entry
        of_0_1_1 = ("read_replies", "check_live", "phone", "スマホ", "browser", "ブラウザ", "Orca 1.4", "origin", "Origin",
                    "calls.log", "once each", "1回ずつ", "first run", "second run", "1回目", "2回目", "2026-12-09",
                    "macOS", "Linux", "The user said", "使っている人の話", "sending", "送信", "PowerShell", "`/`")
        open_ = {"README.md": (f"- **With version {version}, the real path beyond the one trial above.**",
                               "Not tried: `read_replies` through\n  claude.ai", "`check_live.py` against a real Orca",
                               "this version on a real macOS or Linux computer",
                               "Not\n  written down for the trial: whether a connector that was added for 0.1.1 goes on working",
                               "Which of the two ways of talking claude.ai uses", "`opentelemetry-api`",
                               "- macOS and Linux with a real Orca, Tailscale and claude.ai",
                               f"passing there in the workflow on GitHub, for 0.1.1 and for {version} (see above), shows the Python side only,\n"
                               "  not the connection to a real Orca.",
                               f"- Python 3.11, 3.13 and 3.14 with a real Orca (for 0.1.1 and for {version} the workflow ran the tests with them,\n"
                               "  with the fake orca)."),
                 "README.ja.md": (f"- **版 {version} の本番の道のうち、上の1回の外の事。**",
                                  "試していない事: claude.ai からの `read_replies`", "本物の Orca に対する `check_live.py`",
                                  "macOS と Linux の実機でのこの版",
                                  "上の1回について記録が無い事: 0.1.1 の時に足したコネクタがそのまま使えるか",
                                  "2つの形のどちらで話すか", "`opentelemetry-api`",
                                  "- macOS と Linux での、本物の Orca・Tailscale・claude.ai",
                                  f"0.1.1 と {version} の時に、GitHub の自動の試験がそこで通った事(上)で分かるのは Python の部分だけで、"
                                  "本物の Orca とのつなぎは分かりません。",
                                  f"- Python 3.11・3.13・3.14 と本物の Orca(これらの版では、0.1.1 と {version} の時に、"
                                  "自動の試験で偽の orca の試験が通っただけです)。")}
        # the words of before the version was set, and of before the trial, are gone from every document
        gone = ("The code after 0.1.1", "the code after 0.1.1", "0.1.1 の後のコード", "the code after it for",
                "Checked with the MCP package 2", "MCP の部品の 2 系で確かめた",
                "everything outside the automatic tests", "自動の試験の外の事を全部",
                "has not\n  been connected to claude.ai", "まだ claude.ai につないでいません",
                "has not been tried with claude.ai", "claude.ai からまだ試していない",
                "was not run with it either", "2 系では回していません",
                # and the words of before the workflow on GitHub ran for this version
                "automatic tests on one computer", "1台の PC での自動の試験",
                "Nothing was installed or run for 11 of the 12", "12通りのうち11通りは、入れても動かしてもいない",
                "the workflow on GitHub has not run", "GitHub の自動の試験をこれを書いた時点でまだ走らせていません",
                "The tests ran on one Windows computer", "試験を回したのは、Windows の PC 1台の Python 3.12 だけです")
        for name in self.TESTED:
            newer, (now, _, never) = self._newer(name), self._tested(name)
            entry, rest = self._real_path(name)
            head = now.split("\n\n")[0]                # the sentence in front of the list for 0.1.1
            with self.subTest(doc=name):
                order = [newer.index(ph) for ph in says[name]]
                self.assertEqual(order, sorted(order))
                self.assertEqual(newer.index("\n- "), newer.index("\n" + self.REAL[name]))    # the trial is told first
                for ph in old[name]:
                    self.assertIn(ph, head)
                order = [never.index(ph) for ph in open_[name]]
                self.assertEqual(order, sorted(order))
                self.assertTrue(never.split("\n\n", 1)[1].startswith(open_[name][0]))     # it is the first thing said
                order = [entry.index(ph) for ph in trial[name]]
                self.assertEqual(order, sorted(order))
                self.assertTrue(entry.startswith(trial[name][0]))
                self.assertTrue(entry.endswith(trial[name][-1]))            # and the entry ends there
                for claim in of_0_1_1:
                    self.assertNotIn(claim, entry, claim)
                self.assertEqual(re.findall(r"`(\w+)`", entry.split(trial[name][2])[0]),      # four tools, no fifth
                                 ["list_needs_you", "show_item", "ask_orchestrator", "wait_reply"])
                self.assertEqual(re.findall(r"\d{4}-\d{2}-\d{2}", entry), ["2026-12-10"])     # one day, one trial
                self.assertNotRegex(entry, r"\d+ (calls?|times|jobs|checks)|\d+回|\d+件")      # no count was written down
                # outside that entry, nothing of the real path stands in the list for this version
                for claim in ("→", "The real path", "本番の道(", "phone", "スマホ", "Orca 1.4", "check_live",
                              "2026-12-09", "13 jobs", "13件", "228", "61 end-to-end", "通しの試験61件"):
                    self.assertNotIn(claim, rest, claim)
                # the run of the workflow for this version is the last entry, and the only one that names a commit
                run = newer.rstrip("\n").split("\n- ")[-1]
                self.assertTrue(("- " + run).startswith(ci[name][0]), run[:80])
                order = [run.index(ph.removeprefix("- ")) for ph in ci[name]]
                self.assertEqual(order, sorted(order))
                self.assertTrue(run.endswith(ci[name][-1]))
                self.assertEqual(re.findall(r"`([0-9a-f]{7,40})`", newer), ["dac4d61"])
                for claim in ("none skipped", "none was skipped", "飛ばされた試験は無い", "all 13", "13件",
                              "with a real Orca", "本物の Orca で", "本物の Orca と"):
                    self.assertNotIn(claim, run, claim)
                self.assertNotRegex(run, r"\d+ (unit |end-to-end )?tests|\d+ passed|単体 ?\d+|通し ?\d+|\d+件の試験")
                self.assertNotIn("mcp 1.", newer)
                for ph in gone:
                    self.assertNotIn(ph, self._read(name), ph)
                self.assertNotIn(f"mcp {mcp}", now)             # and the list for 0.1.1 does not claim the new package
                self.assertRegex(newer, {"README.md": r"\): \d+ and \d+\n  tests, all passed",       # the numbers
                                         "README.ja.md": r"単体 \d+ 件と通し \d+ 件が全部通り"}[name])     # are filled in
            self.assertNotIn("@@", self._read(name))
        log = self._read("CHANGELOG.md")
        # the changelog has the move under this version and its date, and tells the trial as the README does
        heads = [ln for ln in log.split("\n") if ln.startswith(f"## {version} (")]
        self.assertEqual(len(heads), 1, heads)
        day = re.fullmatch(r"## " + re.escape(version) + r" \((\d{4}-\d{2}-\d{2})\)", heads[0])
        self.assertIsNotNone(day, heads[0])
        new = log[log.index(heads[0]):log.index("\n## ", log.index(heads[0]) + 3)]
        told = (f"(`mcp` {mcp}) in place of the MCP package 1 (`mcp` 1.30.0)", "runs\n  with `mcp` 2.x only",
                "**After you update, install the pinned packages again**",
                "- **Tried with claude.ai once, on one computer.** On 2026-12-10, from a claude.ai conversation through\n"
                "  Tailscale Funnel to a Windows 11 PC, `list_needs_you`, `show_item`, `ask_orchestrator` and `wait_reply`\n"
                "  worked with the code of this version.",
                "Everything else that was checked for this version is an automatic\n  test or our own request, none with a real Orca",
                "Not tried:\n  `read_replies` through claude.ai, `check_live.py` against a real Orca, and a real macOS or Linux computer.",
                "The workflow on GitHub ran the tests with the fake orca, for the commit `dac4d61`, on its own machines\n"
                "  with Windows, macOS and Linux and Python 3.11, 3.12, 3.13 and 3.14: they passed in all 12.",
                "What was seen over the real path with 0.1.1 is not counted for this version.",
                "(`serverInfo.version`) is now the version of this server", "`subscriptions/listen` is answered with \"method not found\"",
                "has a `packages` line")
        order = [new.find(ph) for ph in told]
        self.assertEqual(order, sorted(order))
        self.assertNotIn(-1, order, [ph for ph, at in zip(told, order) if at < 0])
        self.assertGreaterEqual(day.group(1), "2026-12-10")      # the version is not dated before its trial
        entry = new[new.index(told[3]):new.index(told[7]) + len(told[7])]
        self.assertEqual(re.findall(r"`(\w+)`", entry.split("Everything else")[0]),
                         ["list_needs_you", "show_item", "ask_orchestrator", "wait_reply"])
        for claim in ("phone", "browser", "Orca 1.4", "once each", "13 jobs", "2026-12-09", "origin", "228", "skipped"):
            self.assertNotIn(claim, entry, claim)
        for ph in ("The version number and the date are set when they are published",
                   "**This has not been tried with claude.ai.**", "working, is open",
                   "had not run for this version", "on one Windows computer with Python 3.12"):
            self.assertNotIn(ph, log, ph)
        # the checklist: a table of its own for this version, in which a step that was not run says so and
        # nothing of the run for 0.1.1 stands; the run for 0.1.1 is kept above it under its own heading
        check = self._read("docs/prepublish-checklist.md")
        self.assertEqual((check.count("\n## Last run ("), check.count("\n## Run for version 0.1.1 (2026-12-09)\n"),
                          check.count(f"\n## Run for version {version} (")), (1, 1, 1))
        a, b, c = (check.index("\n## Run for version 0.1.1 ("), check.index(f"\n## Run for version {version} ("),
                   check.index("\n## Last run ("))
        self.assertLess(a, b)
        self.assertLess(b, c)                                    # the run of a later version stands below it
        before, last = check[a:b], check[b:c]
        self.assertTrue(last.startswith(f"\n## Run for version {version} ({day.group(1)})\n"), last[:60])
        self.assertNotIn("\n## ", last[3:])                      # one table, with no other heading in it
        self.assertIn("It is kept as\nit was written then, and none of its results is counted for 0.3.0.",
                      last.split("| Check | Result |")[0])
        self._the_run_for_0_3_0(check[c:])
        self.assertLess(last.index(f"**This table is the run for {version}**"), last.index("| Check | Result |"))
        self.assertIn("No result of the run for 0.1.1 above is counted here.", last.split("| Check | Result |")[0])
        rows = dict(ln.strip("| ").split(" | ", 1) for ln in last.split("|---|---|\n")[1].strip("\n").split("\n"))
        for step, result in (("Real key string in any file", "not run: "),
                             ("Live read-only check against a real Orca (`check_live.py`)", "not run for this version"),
                             ("Clone from GitHub without login, install as in the README, run the tests", "not run: "),
                             ("The workflow on GitHub (`.github/workflows/tests.yml`)",
                              "run for the commit `dac4d61` (the commit of the row below that leaves out the block of asyncio): "
                              "the 12 jobs of tests"),
                             ("Private way to report in `SECURITY.md`", "not run: "),
                             ("Safeguards broken on purpose", "not run again for this version: ")):
            with self.subTest(step=step):
                self.assertTrue(rows[step].startswith(result), rows[step][:60])
        ci_row = rows["The workflow on GitHub (`.github/workflows/tests.yml`)"]
        for ph in ("and the job of `pip-audit` all passed", "did not start the first time",
                   "it was run again on its own and passed", "whether any was skipped, was not noted",
                   "The tests use the fake orca", "a real Orca, Tailscale and claude.ai on macOS and Linux are still open",
                   "The run for the commit of the last row is not counted here"):
            self.assertIn(ph, ci_row)
        self.assertNotRegex(ci_row, r"none (was )?skipped|\d+ passed|\d+ (unit |end-to-end )?tests|with a real Orca")
        self.assertTrue(any("leave out, when they count, the block" in k for k in rows))     # the row it names
        path = rows["The real path with this version (claude.ai → Tailscale Funnel → Windows → Orca)"]
        for ph in ("one trial on 2026-12-10, before this run and not repeated by it:",
                   "`list_needs_you`, `show_item`, `ask_orchestrator` and `wait_reply` worked.",
                   "as it was reported by those who did it", "this run saw no record of it",
                   "shows the line with the version number and no other",
                   "Not tried: `read_replies` through claude.ai, a real macOS or Linux computer"):
            self.assertIn(ph, path)
        for claim in ("13 jobs", "Orca 1.4", "289 passed", "342 passed", "16 checks passed", "phone", "once each",
                      "2026-12-09", "first run", "second run", "@@"):
            self.assertNotIn(claim, last, claim)
        self.assertRegex(rows["Unit and end-to-end tests (Windows 11, Python 3.12, mcp " + mcp + ")"],
                         r"\A\d+ passed \(\d+ unit, \d+ end-to-end\), none skipped, in two virtual environments")
        for ph in ("**This table is the run for 0.1.1, kept as it was written then. None of its results is counted for 0.2.0**",
                   "13 jobs, all passed", "16 checks passed with Orca 1.4.299"):
            self.assertIn(ph, before)                            # the older run is still there to be read
        self.assertNotIn("The checklist has not been run again", check)
        how = self._section("SECURITY.md", "## Reporting a vulnerability")
        self.assertIn("`python -m pip show mcp`", how)
        self.assertIn("was written\n  for `mcp` 1.x and from 0.2.0 on for `mcp` 2.x", how)
        self.assertNotIn("the code after it", how)

    def _the_run_for_0_3_0(self, last):
        """The run of the checklist for 0.3.0 was made after 0.3.0 was published. The table says so, says
        "not run" where a step was not run, and gives the result of the workflow with the run that failed."""
        import re
        self.assertTrue(last.startswith("\n## Last run (2026-12-14, version 0.3.0)\n"), last[:60])
        self.assertNotIn("\n## ", last[3:])                      # it is the last thing in the file
        head = last.split("| Check | Result |")[0]
        for ph in ("**This table is the run for 0.3.0, and it was made after 0.3.0 was published, not before.**",
                   "The checklist was\nnot run before the push.",
                   "against what was published (the tag `v0.3.0`, commit\n`a7067fe`)",
                   "A step that was not run says \"not run\".",
                   "No result of the runs for\n0.1.1 and 0.2.0 above is counted here."):
            self.assertIn(ph, head)
        rows = dict(ln.strip("| ").split(" | ", 1) for ln in last.split("|---|---|\n")[1].strip("\n").split("\n"))
        for step, result in (("Internal notes (task ids, decision numbers, private document names), ids that look real, "
                              "`ts.net` names", "not run"),
                             ("Real key string in any file", "not run: "),
                             ("Safeguards broken on purpose", "not run again for this run: "),
                             ("`pip-audit` over `constraints.txt`", "not run here. "),
                             ("Live read-only check against a real Orca (`check_live.py`)", "not run for this run. "),
                             ("Clean clone from the local repository with no Git/GitHub login", "not run: "),
                             ("The workflow on GitHub (`.github/workflows/tests.yml`)",
                              "run for the commit `a7067fe` on 2026-12-14: the 12 jobs of tests"),
                             ("`CHANGELOG.md`", "entry `0.3.0 (2026-12-14)`"),
                             ("Copyright holder in `LICENSE`", "atoreti (MIT)")):
            with self.subTest(step=step):
                self.assertTrue(rows[step].startswith(result), rows[step][:60])
        ci_row = rows["The workflow on GitHub (`.github/workflows/tests.yml`)"]
        for ph in ("and the job of `pip-audit` all passed", "The run before it, for the commit `bd99486`",
                   "failed: tests of `test_autostart.py` on the four jobs of Windows and the four of macOS",
                   "no code of the server, the keeper or the task script was changed",
                   "whether any was skipped, was not noted", "The tests use the fake orca",
                   "a real Orca, Tailscale and claude.ai on macOS and Linux are still open"):
            self.assertIn(ph, ci_row)
        self.assertNotRegex(ci_row, r"none (was )?skipped|\d+ passed|\d+ (unit |end-to-end )?tests|with a real Orca")
        path = rows["The real path with this version (claude.ai, the server on one Windows computer, Orca)"]
        for ph in ("two voice conversations in the claude.ai desktop app, on 2026-12-13 and 2026-12-14",
                   "before this run and not repeated by it", "as they were reported by those who held them",
                   "this run read no record of them", "Not tried: a typed conversation, a phone app, a browser"):
            self.assertIn(ph, path)
        # the table says nothing of who made a commit: no row of names, and the row of the history says
        # that those lines are not counted in it
        self.assertNotIn("Names in the history", rows)
        self.assertEqual(last.count("Names in the history"), 0)
        history = rows["Same 11 patterns over the history of the tag (`git log -p`: 47 commits, messages included)"]
        self.assertTrue(history.startswith("no hit in a file or in a message but generic lines"), history[:60])
        self.assertTrue(history.endswith("The lines that name who made a commit are not part of this row"), history[-70:])
        for word in ("merge commit", "e-mail address of that account", "account that merged"):
            self.assertNotIn(word, last, word)
        self.assertNotRegex(last, r"[\w.+-]+@(?!anthropic\.com)[\w-]+\.[\w.]+")      # and no address is written out
        self.assertRegex(rows["Unit and end-to-end tests (Windows 11, mcp 2.3.0), run from a working copy whose "
                              "files are those of the tag (`git diff` shows none)"],
                         r"\A\d+ passed \(\d+ unit, \d+ end-to-end\), none skipped, with Python 3\.12, 3\.11, 3\.13 and 3\.14")
        clone = rows["Clone from GitHub without login, install as in the README, run the tests"]
        self.assertRegex(clone, r"\A(not run: |cloned on 2026-12-14 )")
        for claim in ("@@", "macOS computer was", "phone app worked", "13 jobs", "Orca 1.4.299", "dac4d61"):
            self.assertNotIn(claim, last, claim)

    def test_whoever_comes_from_0_1_1_is_told_to_install_the_packages_again(self):
        """The server stops with one sentence when the old packages are still there. Both READMEs and the
        changelog quote that sentence as the code writes it, and say what to type."""
        from importlib import metadata
        with mock.patch.object(metadata, "version", return_value="1.30.0"):
            said = "Could not start: " + server.packages_problem()
        quoted = (f"`Could not start: this version of the server needs the package mcp {server.MCP_MAJOR}.x; "
                  f"the one installed here is 1.30.0.`")
        self.assertTrue(said.startswith(quoted.strip("`")), said)
        says = {"README.md": ("\n## Install\n", "\n## Configure\n",
                              "**Coming from version 0.1.1 or earlier: install the packages again.**",
                              "From 0.2.0 on it is written for the MCP package 2 (`mcp` 2.x)",
                              "type the two `pip` lines for your system above once more", quoted,
                              "says the same in its `packages` line",
                              "The key, the config file and the files in `state_dir` are used as they\nare",
                              "Whether a connector that was added in claude.ai for 0.1.1 goes on working is not written down",
                              "the one\ntrial of this version with claude.ai does not say which connector it used",
                              "If yours does not connect, delete it and add it again."),
                "README.ja.md": ("\n## 入れ方\n", "\n## 設定\n", "**版 0.1.1 以前から替える人は、部品を入れ直してください。**",
                                 "0.2.0 からは 2 系(`mcp` 2.x)向け",
                                 "上の自分の OS の `pip` の2行をもう一度打つ", quoted, "`packages` の行で同じ事を知らせます",
                                 "鍵・設定ファイル・`state_dir` の中のファイルは、そのまま使います",
                                 "0.1.1 の時に claude.ai に足したコネクタがそのまま使えるかは、記録がありません",
                                 "この版を claude.ai から試した1回は、どのコネクタを使ったかを残していない",
                                 "つながらない時は、コネクタを削除して足し直してください。")}
        rows = {"README.md": ("| `settings` |", "| `packages` |", "is a `FAIL` with the command that installs the pinned packages again",
                              "A Python without the package is a `note`", "| `orca command` |"),
                "README.ja.md": ("| `settings` |", "| `packages` |", "なら `FAIL` で、固定した部品を入れ直す命令が出ます",
                                 "部品の入っていない Python なら `note` です", "| `orca command` |")}
        for name, (start, end, *phrases) in says.items():
            whole = self._read(name)
            text = whole[whole.index(start):whole.index(end)]
            with self.subTest(doc=name):
                order = [text.index(ph) for ph in phrases]
                self.assertEqual(order, sorted(order))
                self.assertIn("pip install -r requirements.txt -c constraints.txt", text)
                order = [whole.index(ph) for ph in rows[name]]
                self.assertEqual(order, sorted(order))
        self.assertIn(quoted, self._read("CHANGELOG.md"))
        src = (self.HERE / "server.py").read_text(encoding="utf-8")     # the order of the lines of --check
        check = src[src.index("def run_check("):src.index("\ndef main(")]
        order = [check.index(ph) for ph in ('f"settings: ', 'f"packages: ', 'f"orca command: ')]
        self.assertEqual(order, sorted(order))

    def test_the_documents_say_which_output_is_kept_free_of_header_values(self):
        """Header values stay off the screen and out of the logs. The answer is another matter: the version
        negotiation of the protocol repeats a version header to its sender (test_e2e.py shows both on the real
        server). The documents must say the first without claiming the second."""
        says = {"README.md": ("**What the MCP package prints about a request has no value of that request in it.**",
                              "The same holds for headers: no header value is printed or logged",
                              "one\n  answer does repeat a header value to the one who sent it",
                              "the\n  version that was asked for (`requested`)",
                              "for a notification, that version is read from the\n  `MCP-Protocol-Version` header",
                              "- Header values and the screen.", "This test looks at what\n  the server prints and logs; it does not read the answers.",
                              "- Protocol versions that do not fit (", "error -32022", "as `requested`",
                              "here a header value\n  goes back to the one who sent it", "error -32020",
                              "a fixed sentence that names neither",
                              "Neither refusal prints a line on the\n  screen or writes one to `calls.log` or `errors.log`"),
                "README.ja.md": ("**MCP の部品が要求について画面に出す行には、その要求の値を入れません。**",
                                 "見出しの値は画面にも記録にも出しません", "送った本人への答えに見出しの値が戻る場合が1つあります",
                                 "求められた版(`requested`)", "この版は `MCP-Protocol-Version` の見出しから読まれます",
                                 "- 見出しの値と画面。", "答えの本文は読んでいない", "- 合わない版(", "エラー -32022", "求められた版(`requested`)が返る",
                                 "見出しの値が送った本人へ戻る", "エラー -32020", "どちらの値も入らない決まった文",
                                 "画面には1行も出ず、`calls.log` と `errors.log` にも1行も書かれない"),
                "CHANGELOG.md": ("- Header values on the screen.",
                                 "All of this is about the server's screen and its log files, not about the answer",
                                 "does repeat a header value to its sender", "(error -32022, `requested`)",
                                 "read from the `MCP-Protocol-Version` header", "The server leaves that answer\n  as it is",
                                 "(error\n  -32020) that names neither")}
        for name, phrases in says.items():
            text = self._read(name)
            with self.subTest(doc=name):
                order = [text.index(ph) for ph in phrases]
                self.assertEqual(order, sorted(order))
        for name in ("README.md", "README.ja.md"):      # the entry stands in the list for the MCP package 2
            self.assertIn({"README.md": "- Protocol versions that do not fit (", "README.ja.md": "- 合わない版("}[name],
                          self._newer(name))

    def test_the_documents_say_no_more_than_the_code_does_about_answers_threads_and_the_call_log(self):
        """Three places where the documents said more than is true (test_e2e.py shows the facts on the real
        server): not every answer is JSON, not every tool call got a thread of its own with the MCP package 2,
        and calls.log does not have a line for every request."""
        import re
        import threading
        src = (self.HERE / "server.py").read_text(encoding="utf-8")
        tools = dict((name, kind) for kind, name in re.findall(r"\n    @mcp\.tool\([^@]*?\n    (async def|def) (\w+)\(", src))
        plain = [name for name, kind in tools.items() if kind == "def"]
        self.assertEqual((plain, [n for n in tools if n not in plain]),
                         (["list_needs_you", "show_item", "read_replies", "ask_orchestrator"], ["wait_reply"]))
        self.assertIs(type(server._APPEND_LOCK), type(threading.Lock()))      # a lock of this process only
        says = {"README.md": ("with one line for\n  each request the door refused and one for each call that reached one of the tools",
                              "A request that passed the\n  key and ended before a tool leaves no line",
                              "So a missing line does not\n  show that nothing arrived",
                              "| `calls.log` | One line per request the door refused and per call that reached a tool (",
                              "A result (the list of tools, the result of a tool call) is one JSON body, and no answer is a stream\n  that stays open",
                              "Not every answer has a body: an accepted notification is answered with\n  an empty 202",
                              "gets an empty 406, a GET\n  or DELETE an empty 405",
                              "- Calls at the same moment. The MCP package 2 runs a tool that is a plain function on a worker thread",
                              "calls of `list_needs_you`, `show_item`, `read_replies` and `ask_orchestrator` can overlap",
                              "`wait_reply` is an asynchronous function, and how it waits was\n  not changed",
                              "half of them through each way of talking", "each accepted answer names an id of its own",
                              "each id leads to the reply to its own question",
                              "With 8 threads of one server process writing at once",
                              "two servers that share one `state_dir` were not tried"),
                "README.ja.md": ("関門が断った要求1件に1行と、道具のどれかに届いた呼び出し1回に1行",
                                 "鍵を通っても道具の手前で終わった要求は、行を残さない", "行が無い事は、要求が来なかった事を示さない",
                                 "| `calls.log` | 関門が断った要求1件に1行と、道具に届いた呼び出し1回に1行(",
                                 "結果(道具の一覧・道具の呼び出しの結果)は JSON の本文1つで、開いたままになる流れは返さない",
                                 "本文の無い答えもある: 受け付けた通知には空の 202", "に空の 406、GET と DELETE に空の 405",
                                 "- 同時の呼び出し。2 系は、ふつうの関数で書いた道具を別のスレッドで動かす",
                                 "`list_needs_you`・`show_item`・`read_replies`・`ask_orchestrator` の呼び出しは重なる事がある",
                                 "`wait_reply` は非同期の関数で、待ち方は変えていない", "(2つの形で半分ずつ)",
                                 "受け付けた答えはそれぞれ別の id を持ち", "どの id からも自分の問いへの返事が読める",
                                 "1つのサーバーのプロセスの中で8本のスレッドが同時に書いても",
                                 "2つのサーバーが1つの `state_dir` を一緒に使う形は試していない"),
                "CHANGELOG.md": ("a result (the\n  list of tools, the result of a tool call) is one JSON body, and no answer is a stream that stays open",
                                 "Not every answer has a body: an accepted\n  notification is answered with an empty 202",
                                 "- Calls of the four tools that are plain functions (`list_needs_you`, `show_item`, `read_replies`,\n  `ask_orchestrator`)",
                                 "`wait_reply` is an\n  asynchronous function, and how it waits was not changed",
                                 "The writers of one server process", "two servers that share\n  one `state_dir` are not covered by this",
                                 "through both\n  ways of talking together",
                                 "It has one line for each request the door refused and\n  one for each call that reached one of the five tools",
                                 "leaves no line")}
        gone = ("every answer is one JSON body", "every answer is\n  one JSON body", "keep every\n  answer one JSON body",
                "どの答えも JSON", "on a thread of its\n  own", "each tool call on a thread of its own", "1つずつ別のスレッドで",
                "with one line per\n  request", "| One line per request (", "(要求1件に1行", "| 要求1件に1行")
        for name, phrases in says.items():
            text = self._read(name)
            with self.subTest(doc=name):
                order = [text.index(ph) for ph in phrases]
                self.assertEqual(order, sorted(order))
                new = text[:text.index("\n## 0.1.1 (")] if name == "CHANGELOG.md" else text    # (older entries stay)
                for ph in gone:
                    self.assertNotIn(ph, new)

    def test_the_steps_of_an_upgrade_are_told_in_one_order(self):
        """Stop the server, replace the files, install the pinned packages again, start: the changelog and
        both READMEs name the four steps in this order (the READMEs had the server stopped after the files
        were replaced)."""
        steps = {"CHANGELOG.md": ("\nTo upgrade: ", "\n\n", ("stop the server", "replace the files of this folder",
                                                          "install the\npinned packages again", "start the server")),
                 "README.md": ("**Coming from version 0.1.1 or earlier: install the packages again.**", "If you leave the `pip` lines out",
                               ("Do it in this order: stop the server", "replace the files of this folder with the new\nversion",
                                "type the two `pip` lines for your system above once more", "and start the server again")),
                 "README.ja.md": ("**版 0.1.1 以前から替える人は、部品を入れ直してください。**", "入れ直しを飛ばすと",
                                  ("順番は次のとおりです。サーバーを止める", "→ このフォルダのファイルを新しい物に替える",
                                   "→ 上の自分の OS の `pip` の2行をもう一度打つ", "→ サーバーを起動する"))}
        for name, (start, end, phrases) in steps.items():
            whole = self._read(name)
            a = whole.index(start)
            text = whole[a:whole.index(end, a + len(start))]
            with self.subTest(doc=name):
                order = [text.index(ph) for ph in phrases]
                self.assertEqual(order, sorted(order))
                self.assertEqual(text.count("stop the server") + text.count("サーバーを止め"), 1)     # said once

    def test_the_security_policy_names_a_private_way_to_report(self):
        import re
        whole = self._read("SECURITY.md")
        how = self._section("SECURITY.md", "## Reporting a vulnerability")
        clone = re.search(r"git clone (https://github\.com/[\w.-]+/[\w.-]+?)\.git\n", self._read("README.md"))
        self.assertIsNotNone(clone)
        for ph in ("**Please do not describe a suspected vulnerability in a public issue, pull request or discussion.**",
                   "Report it privately on GitHub", "the **Security** tab of this repository",
                   "press **Report a vulnerability**", "<" + clone.group(1) + "/security>", "not public"):
            with self.subTest(phrase=ph):
                self.assertIn(ph, how)
        self.assertLess(how.index("Please do not describe"), how.index("Report it privately"))
        for gone in ("not set up yet", "MAINTAINER", "<!--", "Until a private way", "open a public issue",
                     "wait for the maintainer"):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, whole)
        self.assertNotRegex(how, r"(?i)\b(e-?mail|mailto:)|@[\w-]+\.")       # no address to write to

    def test_on_windows_the_off_command_is_typed_in_powershell(self):
        """Git Bash turns `--set-path=/` into `--set-path=<its own folder>/` before the program gets it."""
        says = {"README.md": ("### Stop exposing it", "**On Windows, type the `off` command in PowerShell, not in Git Bash.**",
                              "Git Bash rewrites the `/` after\n  `--set-path=`", "before Tailscale gets it"),
                "README.ja.md": ("### 外への道を閉じる", "**Windows では、`off` の命令を PowerShell で打ってください(Git Bash では打たない)。**",
                                 "Git Bash は、`--set-path=` の後ろの `/` を", "Tailscale に渡す前に")}
        for name, (heading, *phrases) in says.items():
            text = self._section(name, heading)
            with self.subTest(doc=name):
                order = [text.index(ph) for ph in (RemovalDocsTest.OFF, *phrases)]
                self.assertEqual(order, sorted(order))
        self.assertIn("type the `off` command in PowerShell on Windows", self._read("CHANGELOG.md"))

    def test_the_trial_on_the_real_path_is_told_as_it_was(self):
        """First run: one read call from the phone app, at a second path. Second run: four tools once each, in
        place of an earlier trial build. Nothing more may stand under "checked"."""
        says = {"README.md": ("- The real path on 2026-12-09, first run, reading only:", "the claude.ai app on a phone",
                              "(sending switched off)", "one\n  `list_needs_you` call succeeded",
                              "not at the path `/` as in this README, but at a second path of port 443",
                              '`"origin": null`', "(one call, one observation)", "typed in\n  PowerShell",
                              "the entry at `/` was still there"),
                "README.ja.md": ("- 本番の道(2026-12-09。1回目、読むだけ):", "スマホの claude.ai のアプリ", "(送信は切)",
                                 "`list_needs_you` を1回呼んで成功した", "この README の形(道 `/`)ではなく、443 番の2本めの道",
                                 '`"origin": null`', "(呼び出し1回、観察1回)", "PowerShell で打つと", "`/` の1件は残っていた")}
        second = {"README.md": ("- The real path on 2026-12-09, second run, with sending on:",
                                "earlier trial build of this tool", "The key and the state folder of that build",
                                "`list_needs_you`, `show_item`, `ask_orchestrator` and `wait_reply` were called once each",
                                'All four lines in\n  `calls.log` have `"ok": true` and `"origin": null`',
                                "The user said", "came back as usual",
                                "Not noted: whether claude.ai was the app on\n  a phone or on a computer",
                                "the state of the item that was opened"),
                  "README.ja.md": ("- 本番の道(2026-12-09。2回目、送信は入):", "前の試しの版", "前の版の鍵と状態フォルダ",
                                   "`list_needs_you`・`show_item`・`ask_orchestrator`・`wait_reply` を1回ずつ呼び",
                                   '`calls.log` の4行はどれも `"ok": true` と `"origin": null`',
                                   "使っている人の話では", "普段どおり返った",
                                   "claude.ai がスマホと PC のどちらのアプリだったか", "開いた項目の状態は、記録していない")}
        left = {"README.md": ("the door lock after wrong keys",
                              "claude.ai in a browser or in the\n  desktop app",
                              "setting the server up from this README from the start",
                              "not which\n  status came back", "once only",
                              "`accepted_untracked` or `unknown`", "`read_replies` through claude.ai",
                              "with the command as it is written in \"Stop exposing it\", for the path `/`",
                              "in a Windows shell other than PowerShell", "what Tailscale does with the rewritten value was not looked at",
                              "are the five tool calls above",
                              "installing it as this README says", "macOS and Linux with a real Orca, Tailscale and claude.ai",
                              "`--check` on macOS and Linux against a real Orca"),
                "README.ja.md": ("違う鍵の後の締め出し", "ブラウザと PC 用のアプリの claude.ai",
                                 "この README のとおりに最初からサーバーを設定する事", "どの状態(`replied` や `not yet` など)が返ったかは分かりません",
                                 "4つの道具は1回ずつ呼んだだけです", "`accepted_untracked` や `unknown`", "claude.ai からの `read_replies`",
                                 "節に書いたとおりの命令で、道 `/` を閉じる操作",
                                 "PowerShell 以外の端末での Tailscale の命令", "書き換わった値を Tailscale がどう扱うかは見ていません",
                                 "上の道具の呼び出し5回の分", "この README のとおりに入れる事", "macOS と Linux での、本物の Orca・Tailscale・claude.ai",
                                 "本物の Orca に対する `--check`")}
        tools = ("show_item", "ask_orchestrator", "wait_reply", "read_replies")
        workflow = {"README.md": ("- The workflow on GitHub", "run once on 2026-12-09", "all 13 jobs passed",
                                  "Python 3.11, 3.12, 3.13 and 3.14", "the 228 unit tests and the 61", "none was skipped",
                                  "`pip-audit`", "this does not check a real Orca, Tailscale or claude.ai"),
                    "README.ja.md": ("- GitHub の自動の試験", "2026-12-09 に1回", "13件の仕事が全部成功した",
                                     "Python 3.11・3.12・3.13・3.14", "単体の試験228件と通しの試験61件", "飛ばされた試験は無い",
                                     "`pip-audit`", "本物の Orca・Tailscale・claude.ai を確かめた事にはならない")}
        for name in self.TESTED:
            now, before, never = self._tested(name)
            with self.subTest(workflow=name):
                run = now[now.index(workflow[name][0]):].split("\n- ")[0]
                order = [run.index(ph) for ph in workflow[name]]
                self.assertEqual(order, sorted(order))
            start, mid = now.index(says[name][0]), now.index(second[name][0])
            trial, later = now[start:mid], now[mid:]
            with self.subTest(doc=name):
                for part, phrases in ((trial, says[name]), (later, second[name])):
                    order = [part.index(ph) for ph in phrases]
                    self.assertEqual(order, sorted(order))
                for tool in tools:                                  # only the one tool that was called
                    self.assertNotIn(tool, trial)
                self.assertNotIn("read_replies", later)
                for state in ("waiting`", "needs_you`", "in_progress"):     # no state of the opened item was noted
                    self.assertNotIn(state, later.replace("`list_needs_you`", ""))
                for ph in left[name]:
                    self.assertIn(ph, never)
                # each claim stands in one list only: what was repeated for this version left the older list
                self.assertEqual((now.count("Git Bash"), before.count("Git Bash")), (1, 0))
                self.assertNotIn("1.106.4", trial + later)          # the Tailscale version of the runs was not noted
                listed, opened, untried = {
                    "README.md": ("`list_needs_you` passed it on with the status `needs_you`", "That run\n  did not open it with `show_item`",
                                  "opening a real item in the needs-you state with its question"),
                    "README.ja.md": ("`list_needs_you` はそれを状態 `needs_you` のまま返した", "この項目を `show_item` で開いていない",
                                     "判断待ちの状態にある本物の項目を、その問いと一緒に開く事")}[name]
                self.assertLess(now.index(listed), now.index(opened))     # listed in a live run; that run did not open it
                self.assertLess(now.index(opened), now.index("decisions"))
                self.assertIn(untried, never)
        for name, gone in (("README.md", ("no\n  record from the real route has been looked at yet",
                                          "the repository was not public", "- The real path (claude.ai → Funnel → Orca) with version 0.1.1.",
                                          "sending a question and receiving a reply", "only the fake orca was used for sending",
                                          "is a single call from the phone app", "has not run yet",
                                          "0.1.1 was pushed")),
                           ("README.ja.md", ("本番の道の記録はまだ誰も見ていません", "リポジトリはまだ公開していない",
                                             "- 版 0.1.1 での本番の道(claude.ai → Funnel → Orca)。",
                                             "問いを送る事と返事の受け取り", "送信の試験は偽の orca だけ",
                                             "呼び出し1回の分", "まだ1回も動かしていません",
                                             "GitHub へ送る前"))):
            for ph in gone:
                self.assertNotIn(ph, self._read(name))
        log = self._read("CHANGELOG.md")
        self.assertIn("One of them was run for this version, once", log)
        self.assertNotIn("They were not run for this version", log)


class OriginOfFilesTest(_Base):
    """What the READMEs give as the way to tell this tool's files, and the reason they give for looking,
    checked against what the code really writes."""

    def setUp(self):
        import tempfile
        self._dir = tempfile.TemporaryDirectory(prefix="orca-duet-origin-", dir=_TMP)
        server.configure(test_config(state_dir=self._dir.name))

    def tearDown(self):
        server.configure(test_config())
        self._dir.cleanup()

    def test_the_marks_the_readmes_name_are_what_the_code_writes(self):
        import re
        server.ensure_key()
        self.assertRegex(server.CFG.key_file.read_text(encoding="utf-8"), r"\A[A-Za-z0-9_-]{64}\Z")
        server.log_call("list_needs_you", True)
        server.log_call("(auth)", False, "wrong_key")
        server._log_error("show_item", "e1", "detail")
        server._remember_sent("msg_aaaaaa111", H1)
        for line in server.CFG.log_file.read_text(encoding="utf-8").splitlines():
            self.assertTrue(line.startswith('{"at": "'), line)
            self.assertRegex(line, r'^\{"at": "[^"]+", "tool": "')
        self.assertEqual([list(_loads(ln)) for ln in server.CFG.error_file.read_text(encoding="utf-8").splitlines()],
                         [["at", "tool", "id", "detail"]])
        sent = [_loads(ln) for ln in server.CFG.sent_file.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([list(d) for d in sent], [["id", "handle", "at"]])
        self.assertTrue(sent[0]["id"].startswith("msg_") and sent[0]["handle"].startswith("term_"))
        # the tool names the README calls "the five tool names or (auth)"
        src = (Path(server.__file__).resolve().parent / "server.py").read_text(encoding="utf-8")
        self.assertEqual(sorted(set(re.findall(r'log_call\("([^"]+)"', src))), ["(auth)"])
        wrapped = sorted(set(re.findall(r'_wrap\("([^"]+)"', src)))       # every other line: a tool's name
        self.assertEqual(wrapped, sorted(server.TOOL_HINTS))               # every tool there is, on or off
        listed = sorted(t.name for t in asyncio.run(server.build_mcp().list_tools()))
        self.assertEqual(listed, sorted(server.tools_on()))
        self.assertTrue(set(listed) <= set(wrapped))

    def test_files_that_were_there_before_are_used_and_added_to(self):
        """The reason the READMEs give: a name does not tell who made a file."""
        server.CFG.state_path.mkdir(parents=True, exist_ok=True)
        foreign = "a line of another program\n"
        for f in (server.CFG.log_file, server.CFG.error_file, server.CFG.sent_file):
            f.write_text(foreign, encoding="utf-8", newline="\n")
        server.CFG.key_file.write_text("a-key-that-was-here-before-this-server\n", encoding="utf-8", newline="\n")
        self.assertEqual(server.ensure_key(), "a-key-that-was-here-before-this-server")
        server.log_call("list_needs_you", True)
        server._log_error("show_item", "e1", "detail")
        server._remember_sent("msg_aaaaaa111", H1)
        for f in (server.CFG.log_file, server.CFG.error_file, server.CFG.sent_file):
            lines = f.read_text(encoding="utf-8").splitlines()
            self.assertEqual((lines[0], len(lines)), (foreign.strip(), 2), f.name)


class HeaderValuesInWarningsTest(_Base):
    """The MCP package writes a Host or Origin header it refuses into its warning as it came. After build_mcp()
    such a warning has its fixed words only. (With the settings of this server the package does not make that
    check at all; test_e2e.py shows that nothing is printed then. Here the check is switched on, to see the
    filter work on what the package really writes.)"""

    MARK = "text/plain; boundary=SECRET-header-marker"
    HOST = "secret-host-marker.test:8791"
    ORIGIN = "https://o.test/?SECRET-origin-marker"

    def setUp(self):
        import io
        import logging
        super().setUp()
        server.build_mcp()
        self.logger = logging.getLogger("mcp.server.transport_security")
        self.stream = io.StringIO()
        self.handler = logging.StreamHandler(self.stream)
        self.logger.addHandler(self.handler)
        self.addCleanup(self.logger.removeHandler, self.handler)
        screen = mock.patch.object(sys, "stderr", io.StringIO())    # the same lines also go to the screen
        screen.start()                                              # (CallerValuesInDiagnosticsTest looks at that)
        self.addCleanup(screen.stop)

    @staticmethod
    def _checking():
        """The check of the package, switched on, with a list that our markers are not on."""
        from mcp.server.transport_security import TransportSecuritySettings
        return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=["good.test:*"],
                                         allowed_origins=["https://good.test"])

    def _the_package_checks(self):
        from mcp.server.transport_security import TransportSecurityMiddleware
        mw = TransportSecurityMiddleware(self._checking())
        self.assertFalse(mw._validate_host(self.HOST))
        self.assertFalse(mw._validate_origin(self.ORIGIN))
        self.assertFalse(mw._validate_host(None))
        self.assertTrue(mw._validate_host("good.test:1") and mw._validate_origin("https://good.test"))
        # A refused Content-Type had a warning with its value in 1.x. In 2.x it has no line at all.
        self.assertFalse(mw._validate_content_type(self.MARK))
        self.assertFalse(mw._validate_content_type(None))
        self.assertTrue(mw._validate_content_type("application/json"))
        return self.stream.getvalue()

    def test_the_real_check_of_the_package_prints_no_value(self):
        printed = self._the_package_checks()
        self.assertEqual(printed.splitlines(), ["Invalid Host header (value not shown)",
                                                "Invalid Origin header (value not shown)",
                                                "Missing Host header in request"])
        self.assertNotIn("marker", printed.lower())

    def test_without_the_filter_the_package_does_write_the_values(self):
        """What the filter is there for, seen on the package as it is installed. When this fails, the package
        has changed what it writes: look again at what the filter must cover (and at test_e2e.py)."""
        kept = [f for f in self.logger.filters if isinstance(f, server._NoHeaderValues)]
        self.assertEqual(len(kept), 1)
        self.logger.removeFilter(kept[0])
        self.addCleanup(self.logger.addFilter, kept[0])
        printed = self._the_package_checks()
        self.assertEqual(printed.splitlines(), [f"Invalid Host header: {self.HOST}",
                                                f"Invalid Origin header: {self.ORIGIN}",
                                                "Missing Host header in request"])

    def test_requests_through_the_app_of_the_package_with_its_check_on(self):
        """Real requests (no network) through an app of the package that does check Host and Origin: they are
        refused, and the lines about it carry no value."""
        from mcp.server.mcpserver import MCPServer
        from starlette.testclient import TestClient
        app = MCPServer("checking").streamable_http_app(stateless_http=True, json_response=True,
                                                        transport_security=self._checking())
        body = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        accept = {"accept": "application/json, text/event-stream"}
        meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientCapabilities": {}}
        with TestClient(app) as client:
            for way in ({}, {"mcp-protocol-version": "2026-07-28", "mcp-method": "ping"}):
                with self.subTest(way=way or "handshake"):
                    payload = body | ({"params": {"_meta": meta}} if way else {})
                    r = client.post("/mcp", json=payload, headers={**accept, **way, "host": self.HOST})
                    self.assertEqual((r.status_code, r.text), (421, "Invalid Host header"))
                    r = client.post("/mcp", json=payload, headers={**accept, **way, "host": "good.test:1",
                                                                   "origin": self.ORIGIN})
                    self.assertEqual((r.status_code, r.text), (403, "Invalid Origin header"))
                    r = client.post("/mcp", json=payload, headers={**accept, **way, "host": "good.test:1",
                                                                   "origin": "https://good.test"})
                    self.assertNotIn(r.status_code, (421, 403))         # Host and Origin on the list pass the check
        printed = self.stream.getvalue()
        self.assertEqual(printed.splitlines(), ["Invalid Host header (value not shown)",
                                                "Invalid Origin header (value not shown)"] * 2)
        self.assertNotIn("marker", printed.lower())

    def test_every_form_of_message_loses_its_value(self):
        for msg, args, want in (
                (f"Invalid Host header: {self.MARK}", (), "Invalid Host header (value not shown)"),
                (f"Invalid Origin header: https://x.test/?{self.MARK}", (), "Invalid Origin header (value not shown)"),
                ("Invalid Origin header: %s", (self.MARK,), "Invalid Origin header (value not shown)"),
                ("Invalid Content-Type header: %s", (self.MARK,),          # the form of 1.x: unknown to this version
                 "A request was refused by a check of the MCP package (value not shown)"),
                ("Missing Host header in request", (), "Missing Host header in request"),
                ("Something new about %s", (self.MARK,),
                 "A request was refused by a check of the MCP package (value not shown)"),
                (f"Something new {self.MARK}", (), "A request was refused by a check of the MCP package (value not shown)"),
                ("Broken format %s %s", (self.MARK,),
                 "A request was refused by a check of the MCP package (value not shown)")):
            self.stream.seek(0)
            self.stream.truncate()
            with self.subTest(msg=msg[:30]):
                self.logger.warning(msg, *args)
                self.assertEqual(self.stream.getvalue().strip(), want)

    def test_the_filter_is_there_once_however_often_the_server_is_built(self):
        server.build_mcp()
        server.build_mcp()
        self.assertEqual(len([f for f in self.logger.filters if isinstance(f, server._NoHeaderValues)]), 1)


class CallerValuesInDiagnosticsTest(_Base):
    """After the door, the MCP package and OpenTelemetry write lines about requests they cannot serve, and many
    of those lines repeat what the caller sent: a tool or prompt name the server does not have, the URI of a
    resource, an entry of the trace context in `_meta`. After build_mcp() every such line is still written to
    the screen (stderr), with its fixed words, and without the values. test_e2e.py shows the same on the real
    server process; here the lines are looked at one by one."""

    MARK = "SECRET-caller-marker"
    HIDDEN = "(value not shown)"
    TRACE = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"

    def setUp(self):
        import io
        import logging
        super().setUp()
        server.build_mcp()
        self.screen = io.StringIO()
        patch = mock.patch.object(sys, "stderr", self.screen)
        patch.start()
        self.addCleanup(patch.stop)
        mcp = logging.getLogger("mcp")                  # this file keeps the package quiet; here its INFO lines
        self.addCleanup(mcp.setLevel, mcp.level)        # are what is looked at
        mcp.setLevel(logging.INFO)

    def _printed(self):
        text = self.screen.getvalue()
        self.screen.seek(0)
        self.screen.truncate()
        return text

    def test_every_line_keeps_its_words_and_loses_its_values(self):
        import logging
        m, h = self.MARK, self.HIDDEN

        class Says:
            def __str__(self):
                return m
            __repr__ = __str__

        class Word(str):                                # a str that is "bot" and prints itself as something else
            def __repr__(self):
                return m
            __str__ = __repr__
        tool = "mcp.server.mcpserver.server"
        cases = (
            # the lines of mcp 2.3.0 that were seen with a value of the caller in them
            (tool, "Tool %r failed: %r", (m, "Unknown tool: " + m), f"Tool {h} failed: {h}"),
            (tool, "Resource %r failed: %r", ("http://x.test/?token=" + m, "Unknown resource: " + m),
             f"Resource {h} failed: {h}"),
            ("mcp.server.request_state", "requestState rejected on %s: %s", ("tools/call", m),
             f"requestState rejected on tools/call: {h}"),
            ("mcp.server.runner", "dropped %r: malformed params", ("notifications/" + m,), f"dropped {h}: malformed params"),
            ("mcp.shared.jsonrpc_dispatcher", "handler for %r raised", (m,), f"handler for {h} raised"),
            # and of opentelemetry-api 1.46.1
            ("opentelemetry.baggage.propagation", "Baggage list-member `%s` doesn't match the format", (m,),
             f"Baggage list-member `{h}` doesn't match the format"),
            ("opentelemetry.baggage.propagation", "Invalid baggage entry: `%s`", (m,), f"Invalid baggage entry: `{h}`"),
            ("opentelemetry.baggage.propagation",
             "Baggage entry with key `%s` exceeded the maximum number of bytes per list-member with length %d", (m, 9011),
             f"Baggage entry with key `{h}` exceeded the maximum number of bytes per list-member with length {h}"),
            ("opentelemetry.trace.span", "Member doesn't match the w3c identifiers format %s", (m + "=",),
             f"Member doesn't match the w3c identifiers format {h}"),
            ("opentelemetry.trace.span", "Invalid key/value pair (%s, %s) found.", (m, m),
             f"Invalid key/value pair ({h}, {h}) found."),
            # a word of the fixed list is shown as the package would show it
            (tool, "Tool %r rejected arguments: %r", ("show_item", ["bot", "number"]),
             "Tool 'show_item' rejected arguments: ['bot', 'number']"),
            ("mcp.server.runner", "dropped %r: malformed params", ("notifications/progress",),
             "dropped 'notifications/progress': malformed params"),
            (tool, "Tool %r rejected arguments: %r", ("show_item", ["bot", m]), f"Tool 'show_item' rejected arguments: {h}"),
            (tool, "Tool %r rejected arguments: %r", ("show_item", ["bot", 7]), f"Tool 'show_item' rejected arguments: {h}"),
            (tool, "Tool %r rejected arguments: %r", ("show_item", {"bot": m}), f"Tool 'show_item' rejected arguments: {h}"),
            # nothing but those words: no number, no None, no object that says what it likes
            ("mcp.server.streamable_http_manager", "Refusing to open a new session: %d sessions are already open", (7,),
             f"Refusing to open a new session: {h} sessions are already open"),
            (tool, "Tool %r failed: %r", (None, True), f"Tool {h} failed: {h}"),
            (tool, "Tool %s failed: %s", (Says(), Word("bot")), f"Tool {h} failed: {h}"),
            # the forms a log call can have
            (tool, "100%% of %s", (m,), f"100% of {h}"),
            (tool, "%(a)s and %(b)s and %(c)s", ({"a": m, "b": "tools/list"},), f"{h} and tools/list and {h}"),
            (tool, "Too few %s %s", (m,), f"Too few {h} {h}"),
            (tool, "Too many", (m, m), "Too many"),
            (tool, "A width from the arguments: %*s|%-8s|", (30, m, "bot"), f"A width from the arguments: {h}|bot     |"),
            (tool, "%*.*f|%s|%s", (9, 2, 3.14159, m, "bot"), f"{h}|{h}|bot"),
            (tool, "%5s|%-6r|%.2s", ("bot", "bot", "bot"), "  bot|'bot' |bo"),
            (tool, ValueError(m), (), f"A message of the type ValueError {h}"),
            # a line without arguments is a fixed sentence of the package
            ("mcp.server.streamable_http_manager", "StreamableHTTP session manager started", (),
             "StreamableHTTP session manager started"),
            ("mcp.server.streamable_http", "Terminating session: None", (), "Terminating session: None"),
            # except the one the package builds around a header (only when it keeps sessions; this server does not)
            ("mcp.server.streamable_http_manager", f"Rejected request with unknown or expired session ID: {m}", (),
             f"Rejected request with unknown or expired session ID {h}"),
            # and the two about Host and Origin, should they ever come from another part than the one
            # _NoHeaderValues watches
            ("mcp.server.somewhere_else", f"Invalid Origin header: https://o.test/?{m}", (), f"Invalid Origin header {h}"),
            ("mcp.server.somewhere_else", f"Invalid Host header: {m}", (), f"Invalid Host header {h}"),
        )
        for name, msg, args, want in cases:
            with self.subTest(msg=str(msg)[:40], args=str(args)[:30]):
                logging.getLogger(name).warning(msg, *args)
                printed = self._printed()
                self.assertEqual(printed, want + "\n")
                self.assertNotIn(m, printed)

    def test_an_error_shows_where_it_happened_and_its_type_not_its_text(self):
        import logging
        lg = logging.getLogger("mcp.shared.jsonrpc_dispatcher")

        def get_prompt_like_the_package():
            try:
                raise KeyError(self.MARK)
            except KeyError as e:
                raise ValueError(f"Unknown prompt: {self.MARK}") from e
        try:
            get_prompt_like_the_package()
        except ValueError:
            lg.exception("handler for %r raised", "prompts/get")
        printed = self._printed()
        self.assertNotIn(self.MARK, printed)
        lines = printed.splitlines()
        self.assertEqual(lines[:2], ["handler for 'prompts/get' raised", "Traceback (most recent call last):"])
        self.assertIn("in get_prompt_like_the_package", printed)            # the place in the code
        self.assertIn("ValueError (the text of the error is not shown)", lines)
        self.assertIn("which came from:", lines)
        self.assertIn("KeyError (the text of the error is not shown)", lines)
        self.assertLess(lines.index("ValueError (the text of the error is not shown)"), lines.index("which came from:"))
        # several errors at once (how the package's task groups report them)
        try:
            raise ExceptionGroup(self.MARK, [OSError(self.MARK), server.Refused(self.MARK)])
        except ExceptionGroup:
            lg.exception("modern request handler raised")
        printed = self._printed()
        self.assertNotIn(self.MARK, printed)
        self.assertEqual(printed.count("one error of the group:"), 2)
        for kind in ("ExceptionGroup", "OSError", "server.Refused"):
            self.assertIn(f"{kind} (the text of the error is not shown)", printed.splitlines())
        # an error handed over without a traceback, and one that points back at itself
        loop = RuntimeError(self.MARK)
        loop.__cause__ = loop
        lg.error("on_stream_exception observer raised", exc_info=loop)
        printed = self._printed()
        self.assertNotIn(self.MARK, printed)
        self.assertIn("RuntimeError (the text of the error is not shown)", printed)

    def _ask_the_package(self):
        """Requests through the app of the MCP package as this server builds it (no network, no door), both
        ways in: a tool, a resource and a prompt the server does not have, and a trace context that
        OpenTelemetry cannot read. Returns the statuses."""
        from mcp.server.transport_security import TransportSecuritySettings
        from starlette.testclient import TestClient
        app = server.build_mcp().streamable_http_app(
            stateless_http=True, json_response=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
        m = self.MARK
        asks = (("tools/call", {"name": "tool-" + m, "arguments": {}}, "tool-" + m, {}),
                ("resources/read", {"uri": "http://x.test/?token=" + m}, "http://x.test/?token=" + m, {}),
                ("prompts/get", {"name": "prompt-" + m}, "prompt-" + m, {}),
                ("tools/list", {}, None, {"baggage": "bag-" + m, "traceparent": self.TRACE, "tracestate": f"{m}=,=x"}))
        envelope = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientCapabilities": {}}
        statuses = []
        with TestClient(app, raise_server_exceptions=False) as client:
            for single in (False, True):
                for method, params, name, meta in asks:
                    headers = {"accept": "application/json, text/event-stream"}
                    if single:
                        headers |= {"mcp-protocol-version": "2026-07-28", "mcp-method": method}
                        headers |= {"mcp-name": name} if name else {}
                        meta = envelope | meta
                    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params | ({"_meta": meta} if meta else {})}
                    statuses.append(client.post("/mcp", json=body, headers=headers).status_code)
        return statuses

    WRITTEN = ("Tool {} failed: {}", "Resource {} failed: {}", "Baggage list-member `{}` doesn't match the format",
               "Member doesn't match the w3c identifiers format {}", "ValueError (the text of the error is not shown)")

    def test_the_packages_as_installed_get_no_value_onto_the_screen(self):
        statuses = self._ask_the_package()
        self.assertEqual(statuses, [200, 200, 200, 200, 200, 400, 200, 200])
        printed = self._printed()
        self.assertNotIn(self.MARK, printed)
        self.assertNotIn("marker", printed.lower())
        lines = printed.splitlines()
        for line in self.WRITTEN:                       # each line is still there, once for each way in
            with self.subTest(line=line):               # (the error of the prompt has an error behind it: twice)
                self.assertEqual(lines.count(line.format(self.HIDDEN, self.HIDDEN)), 4 if "ValueError" in line else 2,
                                 printed)
        self.assertIn("handler for 'prompts/get' raised", lines)

    def test_without_the_guard_the_packages_do_write_the_values(self):
        """What the guard is there for, seen on the packages as they are installed. When this fails, a package
        has changed what it writes: look again at what the guard must cover (and at test_e2e.py)."""
        import logging
        for tree in server._NoCallerValues.TREES:
            handler, = [x for x in logging.getLogger(tree).handlers if isinstance(x, server._Screen)]
            guard, = [f for f in handler.filters if isinstance(f, server._NoCallerValues)]
            handler.removeFilter(guard)
            self.addCleanup(handler.addFilter, guard)
        self._ask_the_package()
        lines = self._printed().splitlines()
        m = self.MARK
        for line in (f"Tool 'tool-{m}' failed: 'Unknown tool: tool-{m}'",
                     f"Resource 'http://x.test/?token={m}' failed: 'Unknown resource: http://x.test/?token={m}'",
                     f"Baggage list-member `bag-{m}` doesn't match the format",
                     f"Member doesn't match the w3c identifiers format {m}=",
                     f"ValueError: Unknown prompt: prompt-{m}"):
            with self.subTest(line=line):
                self.assertEqual(lines.count(line), 4 if "ValueError" in line else 2, lines)

    def test_the_guard_is_there_once_and_a_line_is_written_once(self):
        import io
        import logging
        server.build_mcp()
        server.build_mcp()
        elsewhere = io.StringIO()                       # a handler for every logger, as the MCP package sets one up
        root = logging.StreamHandler(elsewhere)
        logging.getLogger().addHandler(root)
        self.addCleanup(logging.getLogger().removeHandler, root)
        for tree in ("mcp", "opentelemetry"):
            lg = logging.getLogger(tree)
            screens = [x for x in lg.handlers if isinstance(x, server._Screen)]
            self.assertEqual(len(screens), 1)
            self.assertEqual(len([f for f in screens[0].filters if isinstance(f, server._NoCallerValues)]), 1)
            self.assertFalse(lg.propagate)
            logging.getLogger(tree + ".some.part").warning("About %s", self.MARK)
        self.assertEqual(self._printed(), f"About {self.HIDDEN}\n" * 2)
        self.assertEqual(elsewhere.getvalue(), "")      # and it does not go out a second way, with its value

    def test_other_loggers_are_left_alone_and_a_broken_screen_does_not_stop_a_request(self):
        import io
        import logging
        for name in ("uvicorn", "uvicorn.error", "asyncio", "mcpx", "", "server"):
            self.assertEqual([x for x in logging.getLogger(name).handlers if isinstance(x, server._Screen)], [], name)
        seen = io.StringIO()
        mine = logging.StreamHandler(seen)
        lg = logging.getLogger("uvicorn.error")
        lg.addHandler(mine)
        self.addCleanup(lg.removeHandler, mine)
        lg.error("its own %s", "words")
        self.assertIn("its own words", seen.getvalue())

        class Closed:
            def write(self, _):
                raise ValueError("I/O operation on closed file")
        with mock.patch.object(sys, "stderr", Closed()):
            logging.getLogger("mcp.server.runner").warning("About %s", self.MARK)       # must not raise

    def test_the_words_that_may_be_shown_are_those_of_this_server_and_of_the_protocol(self):
        import re
        # every tool this server can register: the ones that are off by default are turned on for the count
        server.configure(test_config(enable_answer_item=True, enable_answer_ticket=True,
                                     ticket_answer_command=[sys.executable, "-c", "pass", "{id}"],
                                     enable_orca_help=True, enable_orca_read=True, enable_orca_write=True,
                                     enable_orca_write_confirm=True, enable_progress=True, enable_catch_up=True,
                                     enable_health=True, enable_my_answers=True, enable_snooze=True))
        try:
            tools = asyncio.run(server.build_mcp().list_tools())
        finally:
            server.configure(test_config())
        self.assertEqual(sorted(t.name for t in tools), sorted(server.TOOL_HINTS))
        mine = {t.name for t in tools} | {a for t in tools for a in t.input_schema.get("properties", {})}
        self.assertEqual(mine, set(server._OWN_WORDS))
        for word in server._OWN_WORDS | server._MCP_METHODS:
            self.assertRegex(word, r"\A[a-z]+([/_][A-Za-z_]+)*\Z")
        for method in ("tools/call", "tools/list", "prompts/get", "resources/read", "notifications/progress"):
            self.assertIn(method, server._MCP_METHODS)
        show = server._NoCallerValues.may_show
        self.assertTrue(show("show_item") and show(["bot", "number"]) and show(("tools/call",)) and show([]))
        for no in (self.MARK, "", "Bot", "show_item ", ["bot", self.MARK], 7, 7.5, True, None, b"bot", {"bot": 1},
                   ["bot", ["number"]]):
            self.assertFalse(show(no), no)

    def test_the_documents_quote_the_lines_as_the_server_writes_them(self):
        import logging
        here = Path(__file__).resolve().parent
        logging.getLogger("mcp.server.mcpserver.server").info("Tool %r failed: %r", self.MARK, "Unknown tool: " + self.MARK)
        logging.getLogger("mcp.server.mcpserver.server").info("Resource %r failed: %r", self.MARK, self.MARK)
        logging.getLogger("opentelemetry.baggage.propagation").warning(
            "Baggage list-member `%s` doesn't match the format", self.MARK)
        tool, resource, baggage = self._printed().splitlines()
        self.assertEqual(tool, f"Tool {self.HIDDEN} failed: {self.HIDDEN}")
        says = {"README.md": ("**What the MCP package prints about a request has no value of that request in it.**",
                              f"`{tool}`", "the places in the code and the type, not the text",
                              "This is about the screen of the server and its log files",
                              "can repeat the caller's own words (`Unknown tool: <name>`)"),
                "README.ja.md": ("**MCP の部品が要求について画面に出す行には、その要求の値を入れません。**", f"`{tool}`",
                                 "コードの場所とエラーの種類だけを出し、エラーの文は出しません",
                                 "これは、サーバーの画面と記録のファイルの話です",
                                 "自分で送った言葉をくり返すことがあります(`Unknown tool: <名前>`)"),
                "CHANGELOG.md": ("- What a caller sends, and the screen.", f"`{tool}`", f"`{resource}`", f"``{baggage}``",
                                 "the type of the error are shown, not its text", "This is\n  about the screen",
                                 "(`Unknown tool: <name>`)")}
        for name, phrases in says.items():
            text = (here / name).read_text(encoding="utf-8")
            with self.subTest(doc=name):
                order = [text.index(ph) for ph in phrases]
                self.assertEqual(order, sorted(order))
            self.assertNotIn("This is left as it is for now", text)
        # and the lists of what was tested name this, after the entry about header values
        for name, (before, this, shown) in {
                "README.md": ("- Header values and the screen.", "- What a caller sends, and the screen (", "with `(value not shown)` in place of the values"),
                "README.ja.md": ("- 見出しの値と画面。", "- 呼んだ側が送る値と画面(", "値の所が `(value not shown)` になる")}.items():
            text = (here / name).read_text(encoding="utf-8")
            with self.subTest(tested=name):
                self.assertLess(text.index(before), text.index(this))
                self.assertLess(text.index(this), text.index(shown))

    def test_where_the_promise_ends_is_what_the_documents_say(self):
        """The promise is about the screen of a server started as the README says, at the usual log level. The
        documents name two things outside it, and both are shown here on the packages as installed: a log
        handler of one's own, and the DEBUG level. When this fails, look again at what the documents say."""
        import logging
        m, h = self.MARK, self.HIDDEN

        class Collector(logging.Handler):
            def __init__(self):
                super().__init__()
                self.got = []

            def emit(self, record):
                self.got.append((record.name, record.getMessage()))

            def lines(self):
                return [text for _, text in self.got]

        def put(name, first=False):
            lg, mine = logging.getLogger(name), Collector()
            if first:
                lg.handlers.insert(0, mine)             # as if it had been there before the server started
            else:
                lg.addHandler(mine)
            self.addCleanup(lg.removeHandler, mine)
            return mine
        at_root, before, after = put(""), put("mcp", first=True), put("mcp")
        below, otel = put("mcp.server.mcpserver.server"), put("opentelemetry.baggage.propagation")
        self._ask_the_package()
        self.assertNotIn(m, self._printed())            # the screen: inside the promise
        raw, clean = f"Tool 'tool-{m}' failed: 'Unknown tool: tool-{m}'", f"Tool {h} failed: {h}"
        # a handler on a logger of the packages, or on one below: the line as the package wrote it
        self.assertEqual((before.lines().count(raw), below.lines().count(raw)), (2, 2))
        self.assertEqual(otel.lines().count(f"Baggage list-member `bag-{m}` doesn't match the format"), 2)
        # (one that comes after the server's own on the same logger happens to get the line without its values)
        self.assertEqual((after.lines().count(raw), after.lines().count(clean)), (0, 2))
        # a handler on the root logger: none of the lines of the packages
        self.assertGreater(len(before.got), 0)
        self.assertEqual([name for name, _ in at_root.got if name.split(".")[0] in server._NoCallerValues.TREES], [])
        # The usual level is INFO, and this server has no setting for another.
        self.assertEqual(server.build_mcp().settings.log_level, "INFO")
        src = (Path(__file__).resolve().parent / "server.py").read_text(encoding="utf-8")
        self.assertNotIn("DEBUG", src)
        self.assertNotIn("setLevel(", src)
        # The DEBUG level: mcp 2.3.0 has lines that put a value into their text before they hand it over, and
        # the guard lets a line without arguments through as it is.
        import mcp.server.streamable_http as package
        self.assertIn('logger.debug(f"Dropped message related to request {related_request_id} in JSON mode")',
                      Path(package.__file__).read_text(encoding="utf-8"))
        line = f"Dropped message related to request id-{m} in JSON mode"
        lg, tree = logging.getLogger("mcp.server.streamable_http"), logging.getLogger("mcp")
        lg.debug(line)
        self.assertEqual(self._printed(), "")           # at the usual level it is not written
        self.addCleanup(tree.setLevel, tree.level)
        tree.setLevel(logging.DEBUG)
        lg.debug(line)
        self.assertEqual(self._printed(), line + "\n")
        # ... and the documents say so
        here = Path(__file__).resolve().parent
        says = {"README.md": ("This is about the screen of the server and its log files.",
                              "**What this promise covers.** \"The screen\" is the standard error output of a server started as this README\n  says",
                              "\"its log files\" are the ones the server itself writes\n  (`calls.log`, `errors.log`)",
                              "It holds at the usual log level, INFO; this server has no setting for another.",
                              "A way of collecting logs that you add yourself is not covered",
                              "a log handler on the loggers `mcp` or\n  `opentelemetry`, or on one below them, can get a line before its values are taken out",
                              "a handler on the\n  root logger gets none of the lines of these packages",
                              "The DEBUG level is not covered either",
                              "lines with a value built into\n  their text (the id of a request, for example), and such a line is printed as it is",
                              "- What a caller sends, and the screen (",
                              "started as this README says, at the usual log level. What is outside the promise was seen in a unit test"),
                "README.ja.md": ("これは、サーバーの画面と記録のファイルの話です。",
                                 "**この約束が及ぶ範囲。** 「画面」は、この README のとおりに起動したサーバーの標準エラー出力のことです",
                                 "「記録のファイル」は、サーバー自身が書く `calls.log` と `errors.log` のことです",
                                 "通常の段(INFO)の時の話で、このサーバーに段を変える設定はありません",
                                 "自分で記録の集め先を足した時は、約束の外になります",
                                 "その下の出口に付けた集め先には、値を消す前の行が届くことがあります",
                                 "一番上の出口(ルート)に付けた集め先には、この2つの部品の行が届きません",
                                 "詳細な段(DEBUG)を有効にした時も、約束の外になります",
                                 "値(たとえば要求の id)を先に文へ埋め込んで出す行があり、その行はそのまま出ます",
                                 "- 呼んだ側が送る値と画面(",
                                 "この README のとおりに起動したサーバーの画面を、通常の段で見た結果。約束の外の事は、単体の試験で見た"),
                "CHANGELOG.md": ("- Header values on the screen.", "- What a caller sends, and the screen.",
                                 "- What \"the screen\" and \"the log files\" mean in the two entries above: the standard error output of a server\n  started as the README says",
                                 "at the\n  usual log level (INFO)",
                                 "A way of collecting logs that you add yourself is not covered",
                                 "are no longer passed up to the root logger",
                                 "can get a\n  line before its values are taken out",
                                 "The DEBUG level is not covered either",
                                 "such a line is\n  printed as it is")}
        for name, phrases in says.items():
            text = (here / name).read_text(encoding="utf-8")
            with self.subTest(doc=name):
                order = [text.index(ph) for ph in phrases]
                self.assertEqual(order, sorted(order))


class KeyFileTest(_Base):
    """Making and replacing the key file when several do it at the same moment, and a key file that cannot
    be used."""

    def setUp(self):
        import tempfile
        self._dir = tempfile.TemporaryDirectory(prefix="orca-duet-key-", dir=_TMP)
        server.configure(test_config(state_dir=str(Path(self._dir.name) / "state")))
        self.kf = server.CFG.key_file

    def tearDown(self):
        server.configure(test_config())
        self._dir.cleanup()

    def _together(self, n, fn):
        """Run fn in n threads that all start at the same moment; return what each returned or raised."""
        import threading
        gate, out = threading.Barrier(n), [None] * n

        def run(i):
            gate.wait()
            try:
                out[i] = fn()
            except BaseException as e:  # noqa: BLE001
                out[i] = e
        threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        return out

    def test_starts_at_the_same_moment_all_get_one_and_the_same_key(self):
        import itertools
        import time
        count, real = itertools.count(), server.secrets.token_urlsafe

        def slow_key(n):
            time.sleep(0.05)                 # makes the gap between "is there a key?" and "write it" wide
            return f"key-{next(count):02d}-" + real(n)

        for _ in range(5):
            if self.kf.exists():
                self.kf.unlink()
            with mock.patch.object(server.secrets, "token_urlsafe", slow_key):
                got = self._together(8, server.ensure_key)
            self.assertEqual(len(set(got)), 1, got)                       # nobody holds a key of their own
            self.assertIsInstance(got[0], str)
            self.assertEqual(self.kf.read_text(encoding="utf-8"), got[0])  # and it is the one in the file
            self.assertEqual(sorted(p.name for p in self.kf.parent.iterdir()), ["key"])

    def test_a_start_waits_for_the_one_that_is_just_writing_the_key(self):
        import threading
        import time
        self.kf.parent.mkdir(parents=True)
        self.kf.write_text("", encoding="utf-8")                # made by another start, not yet filled

        def fill():
            time.sleep(0.3)
            self.kf.write_text("the-key-of-the-other-start-" + "k" * 32, encoding="utf-8", newline="\n")
        t = threading.Thread(target=fill)
        t.start()
        try:
            self.assertEqual(server.ensure_key(), "the-key-of-the-other-start-" + "k" * 32)
        finally:
            t.join()

    def test_an_empty_key_file_is_an_error_and_is_not_overwritten(self):
        self.kf.parent.mkdir(parents=True)
        for content in ("", "  \n\n"):
            self.kf.write_text(content, encoding="utf-8", newline="\n")
            with self.subTest(content=repr(content)), mock.patch.object(server, "KEY_WAIT_SEC", 0.2):
                with self.assertRaises(server.KeyFileError) as cm:
                    server.ensure_key()
                self.assertIn("it is empty", str(cm.exception))
                self.assertIn("--new-key", str(cm.exception))
                self.assertEqual(self.kf.read_text(encoding="utf-8"), content)      # left as it was
        # --new-key is the way out, and then the start works
        new = server.ensure_key(rotate=True)
        self.assertRegex(new, r"\A[A-Za-z0-9_-]{64}\Z")
        self.assertEqual(server.ensure_key(), new)

    def test_a_short_key_is_an_error_without_the_key_and_is_not_overwritten(self):
        self.kf.parent.mkdir(parents=True)
        short = "SECRET-marker-".ljust(server.KEY_MIN_CHARS - 1, "k")
        for content in (short, f"  {short} \n\n", "x"):                  # spaces around a key do not make it longer
            self.kf.write_text(content, encoding="utf-8", newline="\n")
            with self.subTest(content=content), mock.patch.object(server, "KEY_WAIT_SEC", 0.2):
                with self.assertRaises(server.KeyFileError) as cm:
                    server.ensure_key()
                said = str(cm.exception)
                self.assertIn("shorter than 32 characters", said)
                self.assertIn("`python server.py --new-key`", said)
                self.assertIn("delete the connector in claude.ai and add it again", said)
                self.assertNotIn("marker", said)
                self.assertEqual(server.key_file_state(), ("bad", server.KEY_TOO_SHORT))     # --check says the same
                self.assertIn(server.KEY_TOO_SHORT, said)
                self.assertEqual(self.kf.read_text(encoding="utf-8"), content)               # left as it was
        new = server.ensure_key(rotate=True)                                                 # the way out
        self.assertEqual((server.ensure_key(), server.key_file_state()), (new, ("ok", "")))

    def test_a_key_of_32_characters_or_more_is_taken(self):
        self.kf.parent.mkdir(parents=True)
        for key in ("k" * server.KEY_MIN_CHARS, server.secrets.token_hex(16), server.secrets.token_hex(32),
                    server.secrets.token_urlsafe(48)):
            self.kf.write_text(key + "\n", encoding="utf-8", newline="\n")
            with self.subTest(length=len(key)):
                self.assertEqual((server.ensure_key(), server.key_file_state()), (key, ("ok", "")))

    def test_a_key_file_that_cannot_be_read_is_an_error_without_its_contents(self):
        self.kf.parent.mkdir(parents=True)
        self.kf.mkdir()                                          # a folder where the key file should be
        with mock.patch.object(server, "KEY_WAIT_SEC", 0.2), self.assertRaises(server.KeyFileError) as cm:
            server.ensure_key()
        self.assertIn("cannot be read", str(cm.exception))
        self.kf.rmdir()
        self.kf.write_bytes(b"\xff\xfe\x00not text SECRET-bytes-marker")
        with self.assertRaises(server.KeyFileError) as cm:
            server.ensure_key()
        self.assertIn("is not a text file", str(cm.exception))
        self.assertNotIn("marker", str(cm.exception))

    def test_no_key_is_made_through_a_link_to_a_file_that_is_not_there(self):
        """Windows makes a new file where such a link points, POSIX refuses. The start refuses on both, as
        --check says it will; --new-key puts a real file in the place of the link."""
        self.kf.parent.mkdir(parents=True)
        target = self.kf.parent / "elsewhere-key"
        self.kf.write_bytes(b"a-key-behind-a-link-long-enough-to-use\n")
        with mock.patch.object(server.os.path, "islink", lambda p: Path(p) == self.kf):
            self.assertEqual(server.ensure_key(), "a-key-behind-a-link-long-enough-to-use")    # a link to a real key is used as before
        self.kf.unlink()
        with mock.patch.object(server.os.path, "islink", lambda p: Path(p) == self.kf), \
                mock.patch.object(server, "_write_new") as write:
            with self.assertRaises(server.KeyFileError) as cm:
                server.ensure_key()
            write.assert_not_called()
        self.assertIn("it is a link to a file that is not there", str(cm.exception))
        self.assertIn("--new-key", str(cm.exception))
        self.assertEqual(server.key_file_state()[0], "none")            # (no real link here: nothing was made)
        try:
            os.symlink(target, self.kf)                                 # the real thing, where links can be made
        except OSError:
            return
        with self.assertRaises(server.KeyFileError):
            server.ensure_key()
        self.assertFalse(target.exists())                               # nothing was written where the link points
        self.assertEqual(server.key_file_state(), ("bad", "it is a link to a file that is not there"))
        target.write_bytes(b"a-key-behind-a-link-long-enough-to-use\n")
        self.assertEqual(server.ensure_key(), "a-key-behind-a-link-long-enough-to-use")    # a real link to a real key: as before
        target.unlink()
        new = server.ensure_key(rotate=True)
        self.assertFalse(os.path.islink(self.kf) or target.exists())
        self.assertEqual((server.ensure_key(), server.key_file_state()), (new, ("ok", "")))

    def test_the_start_stops_with_one_line_when_the_key_file_cannot_be_used(self):
        self.kf.parent.mkdir(parents=True)
        for content, why in (("", "it is empty"), ("SECRET-marker", server.KEY_TOO_SHORT)):
            self.kf.write_text(content, encoding="utf-8")
            with self.subTest(why):
                self._start_that_stops(content, why)

    def _start_that_stops(self, content, why):
        import io
        err, env = io.StringIO(), {"ORCA_DUET_STATE_DIR": str(self.kf.parent), "ORCA_DUET_ORCHESTRATOR": ORCH,
                                   "ORCA_DUET_ORCA_EXE": sys.executable, "ORCA_DUET_CONFIG": ""}
        keep = {k: v for k, v in os.environ.items() if not k.startswith(("ORCA_DUET_", "ORCA_AGENT_"))}
        with mock.patch.dict(os.environ, keep | env, clear=True), mock.patch.object(sys, "stderr", err), \
                mock.patch.object(sys, "stdout", io.StringIO()), mock.patch.object(server, "KEY_WAIT_SEC", 0.2), \
                mock.patch.object(server, "serve") as serve, mock.patch.object(server, "build_app") as build:
            self.assertEqual(server.main([]), 1)
        serve.assert_not_called()
        build.assert_not_called()
        self.assertIn("Key file error: the key file", err.getvalue())
        self.assertIn(why, err.getvalue())
        self.assertEqual(self.kf.read_text(encoding="utf-8"), content)
        # Also in errors.log: a server that a keeper starts without Orca has no screen anyone sees.
        text = server.CFG.error_file.read_text(encoding="utf-8")
        last = _loads(text.splitlines()[-1])
        self.assertEqual((last["tool"], last["id"]), ("(start)", "key-file"))
        self.assertIn(why, last["detail"])
        self.assertNotIn("SECRET-marker", text + err.getvalue())

    def test_a_new_key_takes_the_place_of_the_old_one_in_one_step(self):
        old = server.ensure_key()
        replaced = []
        real = os.replace

        def spy(src, dst):
            # at the moment of the swap: the old file still holds the old key, the new one is complete
            replaced.append((Path(dst).read_text(encoding="utf-8"), Path(src).read_text(encoding="utf-8"),
                             Path(src).parent == Path(dst).parent))
            return real(src, dst)
        with mock.patch.object(server.os, "replace", spy):
            new = server.ensure_key(rotate=True)
        self.assertEqual(replaced, [(old, new, True)])
        self.assertNotEqual(new, old)
        self.assertEqual(self.kf.read_text(encoding="utf-8"), new)
        self.assertEqual(sorted(p.name for p in self.kf.parent.iterdir()), ["key"])        # no file left over
        if os.name != "nt":
            self.assertEqual(self.kf.stat().st_mode & 0o777, 0o600)

    def test_a_new_key_that_cannot_be_put_in_place_leaves_the_old_key_and_no_other_file(self):
        import io
        old = server.ensure_key()
        err, env = io.StringIO(), {"ORCA_DUET_STATE_DIR": str(self.kf.parent), "ORCA_DUET_ORCHESTRATOR": ORCH,
                                   "ORCA_DUET_CONFIG": ""}
        keep = {k: v for k, v in os.environ.items() if not k.startswith("ORCA_DUET_")}
        with mock.patch.dict(os.environ, keep | env, clear=True), mock.patch.object(sys, "stderr", err), \
                mock.patch.object(sys, "stdout", io.StringIO()) as out, mock.patch.object(server, "KEY_WAIT_SEC", 0.2), \
                mock.patch.object(server.os, "replace", side_effect=PermissionError(13, "in use", str(self.kf))):
            self.assertEqual(server.main(["--new-key"]), 1)
        self.assertIn("The key was not changed", err.getvalue())
        self.assertNotIn("Made a new key", out.getvalue())
        self.assertEqual(self.kf.read_text(encoding="utf-8"), old)
        self.assertEqual(sorted(p.name for p in self.kf.parent.iterdir()), ["key"])

    def test_readers_never_see_an_empty_or_half_key_while_it_is_replaced(self):
        import threading
        first = server.ensure_key()
        stop, seen, made = threading.Event(), set(), [first]

        def read():
            while not stop.is_set():
                seen.add(server.ensure_key())
        readers = [threading.Thread(target=read) for _ in range(4)]
        for t in readers:
            t.start()
        try:
            for _ in range(40):
                made.append(server.ensure_key(rotate=True))
        finally:
            stop.set()
            for t in readers:
                t.join(30)
        self.assertTrue(seen)
        self.assertLessEqual(seen, set(made))            # every key that was read is one that was made, whole
        self.assertEqual(server.ensure_key(), made[-1])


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
        payload = json.dumps({"ok": False, "error": {"code": "not_found",
                                                      "message": "cannot read " + SECRET_PATH}})
        fake = mock.Mock(stdout=payload, stderr="", returncode=1)
        with mock.patch("subprocess.run", return_value=fake):
            with self.assertRaises(server.OrcaError) as cm:
                server.run_orca(server.build_list(ORCH))
        self.assertIn("not_found", cm.exception.public)
        self.assertNotIn("secret-folder", cm.exception.public)
        out = server._wrap("list", lambda: (_ for _ in ()).throw(cm.exception))
        self._assert_clean(out)
        self.assertIn("not_found", out)
        self.assertIn("secret-folder", self._logged())

    def test_known_error_codes_have_fixed_sentences(self):
        for code, text in server.ORCA_ERROR_TEXT.items():
            fake = mock.Mock(stdout=json.dumps({"ok": False, "error": {"code": code, "message": "m"}}),
                             stderr="", returncode=1)
            with self.subTest(code=code), mock.patch("subprocess.run", return_value=fake):
                with self.assertRaises(server.OrcaError) as cm:
                    server.run_orca(server.build_list(ORCH))
                self.assertEqual((cm.exception.public, cm.exception.kind), (text, "error"))
                self.assertIn(code, text)

    def test_unknown_error_code_is_never_shown(self):
        """A code is a word chosen by Orca. One that is not on this server's list is not passed on, even when
        it is short and has no path separator: it could be a file, a bot or a terminal name."""
        for code in ("E_FAIL", "MadeUpName", "made-up-notebook", "report.txt", "term_0a1b2c3d", "Lead",
                     "invalid_argument ", "INVALID_ARGUMENT", "not_found; see MadeUpName", "x" * 300,
                     "", 5, None, True, ["MadeUpName"], {"MadeUpName": 1}):
            fake = mock.Mock(stdout=json.dumps({"ok": False, "error": {"code": code, "message": "MadeUpName"}}),
                             stderr="", returncode=1)
            with self.subTest(code=code), mock.patch("subprocess.run", return_value=fake):
                out = server._wrap("list_needs_you", server.do_list_needs_you)
                self.assertNotIn("MadeUpName", out)
                self.assertNotIn("xxxx", out)
                for shown in ("E_FAIL", "made-up", "report.txt", "term_0a1b", "INVALID_ARGUMENT", "invalid_argument"):
                    self.assertNotIn(shown, out)
                self.assertIn(server.UNKNOWN_ORCA_ERROR, out)
                with self.assertRaises(server.OrcaError) as cm:
                    server.run_orca(server.build_list(ORCH))
                self.assertEqual((cm.exception.public, cm.exception.kind), (server.UNKNOWN_ORCA_ERROR, "error"))
        logged = self._logged()                                 # kept locally: that a code came, not the code
        self.assertNotIn("MadeUpName", logged)
        self.assertNotIn("made-up-notebook", logged)
        self.assertIn("(not one this server knows)", logged)

    def test_error_without_a_usable_error_object_is_a_plain_failure(self):
        for answer in ({"ok": False}, {"ok": False, "error": None}, {"ok": False, "error": "text " + SECRET_PATH},
                       {"ok": False, "error": ["MadeUpName"]}, {"ok": False, "error": 7},
                       {"ok": False, "error": {}}, {"ok": False, "error": {"message": "MadeUpName"}},
                       {"ok": False, "error": {"code": {"inner": "MadeUpName"}}}):
            fake = mock.Mock(stdout=json.dumps(answer), stderr="", returncode=1)
            with self.subTest(answer=str(answer)[:50]), mock.patch("subprocess.run", return_value=fake):
                with self.assertRaises(server.OrcaError) as cm:
                    server.run_orca(server.build_list(ORCH))
                self.assertEqual(cm.exception.kind, "error")
                self.assertTrue(cm.exception.public.startswith("orca returned an error"))
                out = server._wrap("show_item", server.do_show_item, ORCH, 1)
                self.assertTrue(out.startswith("Failed: orca returned an error"), out)
                self.assertNotIn("unexpected error", out)
                self.assertNotIn("MadeUpName", out)
                self._assert_clean(out)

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
        self.assertNotIn("secret-folder", cm.exception.detail)  # what orca printed may hold a letter: lengths only
        self.assertEqual(cm.exception.detail, f"unreadable output; exit 3; stdout: {len(fake.stdout)} characters; "
                                              f"stderr: 0 characters")

    def test_redact_home_folder(self):
        with mock.patch.dict(os.environ, {"USERNAME": "", "USER": ""}):
            s = server._redact("at " + HOME + os.sep + "x and " + HOME.upper())
        self.assertEqual(s, "at ~" + os.sep + "x and ~")

    def test_redact_account_name(self):
        with mock.patch.dict(os.environ, {"USERNAME": "someone", "USER": ""}):
            self.assertEqual(server._redact("user SomeOne here"), "user <user> here")
        with mock.patch.dict(os.environ, {"USERNAME": "ab", "USER": ""}):
            self.assertEqual(server._redact("tab about"), "tab about")  # too short to hide safely


class McpPackageTest(_Base):
    """The server is written for one major version of the MCP package. With another one installed (the usual
    case: the server was updated and the old packages are still there) it says what to do instead of stopping
    with a traceback."""

    HERE = Path(server.__file__).resolve().parent

    def _pins(self, name):
        import re
        text = (self.HERE / name).read_text(encoding="utf-8")
        return dict(re.findall(r"^([A-Za-z0-9_.-]+)==([^\s#]+)", text, re.M))

    def test_the_pinned_package_is_the_major_version_the_server_is_written_for(self):
        req, con = self._pins("requirements.txt"), self._pins("constraints.txt")
        self.assertEqual(req["mcp"].split(".")[0], str(server.MCP_MAJOR))
        for name, version in req.items():
            self.assertEqual(con.get(name), version, name)       # the two files are changed together
        self.assertEqual(con["mcp-types"], con["mcp"])           # mcp asks for exactly its own version of it

    def test_installed_package_of_the_right_major_version_is_no_problem(self):
        from importlib import metadata
        self.assertEqual(metadata.version("mcp").split(".")[0], str(server.MCP_MAJOR))
        self.assertEqual(server.packages_problem(), "")

    def test_another_major_version_or_none_is_said_with_what_to_do(self):
        from importlib import metadata
        for found, words in (("1.30.0", "the one installed here is 1.30.0"), ("3.0.0", "the one installed here is 3.0.0"),
                             (metadata.PackageNotFoundError("mcp"), "it is not installed here")):
            with self.subTest(found=str(found)), mock.patch.object(metadata, "version", side_effect=[found]):
                said = server.packages_problem()
                self.assertIn(f"needs the package mcp {server.MCP_MAJOR}.x; {words}.", said)
                self.assertIn("python -m pip install -r requirements.txt -c constraints.txt", said)

    def _main(self, argv, problem, found="1.30.0"):
        import io
        state = Path(tempfile.mkdtemp(prefix="orca-duet-pkg-", dir=_TMP)) / "state"
        env = {"ORCA_DUET_CONFIG": str(_EMPTY_CONFIG), "ORCA_DUET_STATE_DIR": str(state),
               "ORCA_DUET_ORCA_EXE": sys.executable, "ORCA_DUET_PORT": "1"}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch.object(server, "packages_problem", return_value=problem),                 mock.patch.object(server, "mcp_version", return_value=found), \
                mock.patch.object(server, "serve", return_value=0) as serve, \
                mock.patch.object(server, "build_app") as build, \
                mock.patch.object(server, "run_orca", return_value={"items": []}), \
                mock.patch.object(server, "init_gate", return_value="3 commands: 1 read, 1 write, 1 confirm"), \
                mock.patch.object(server, "port_state", return_value=("free", "")), \
                mock.patch.object(sys, "stderr", err), mock.patch.object(sys, "stdout", out):
            os.environ.pop("ORCA_AGENT_SESSION_ID", None)
            try:
                code = server.main(argv)
            finally:
                server.configure(test_config())
        return code, out.getvalue(), err.getvalue(), state, serve, build

    def test_start_with_the_wrong_package_stops_before_the_key_is_made(self):
        code, out, err, state, serve, build = self._main([], "this version of the server needs X")
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(err.strip(), "Could not start: this version of the server needs X")
        self.assertFalse(state.exists())                # no key, no log: nothing was made
        serve.assert_not_called()
        build.assert_not_called()

    def test_start_with_the_right_package_goes_on(self):
        code, out, _, state, serve, build = self._main([], "")
        self.assertEqual(code, 0)
        serve.assert_called_once()
        build.assert_called_once()
        self.assertTrue((state / "key").exists())

    def test_check_has_a_line_for_it(self):
        code, out, _, _, _, _ = self._main(["--check"], "")
        self.assertIn(f"ok   packages: mcp {server.MCP_MAJOR}.x is installed", out.splitlines())
        self.assertEqual(code, 0, out)
        code, out, _, state, _, _ = self._main(["--check"], "this version of the server needs X")
        self.assertIn("FAIL packages: this version of the server needs X", out.splitlines())
        self.assertIn("Check finished: 1 thing to fix (FAIL).", out)
        self.assertEqual(code, 1)
        self.assertFalse(state.exists())

    def test_check_with_a_python_that_has_no_packages_is_a_note_not_a_failure(self):
        """The README says that any Python 3.11 or newer runs --check. Such a Python has no mcp: the line says
        so and says which Python the server needs, and the check still ends with 0. A start with it stops."""
        problem = "this version of the server needs the package mcp 2.x; it is not installed here. Install ..."
        code, out, _, state, _, _ = self._main(["--check"], problem, found="")
        mine = [ln for ln in out.splitlines() if "packages:" in ln]
        self.assertEqual(len(mine), 1, out)
        self.assertTrue(mine[0].startswith("note packages: the Python that runs this check does not have the "
                                           "package mcp."), mine[0])
        self.assertIn("start it with the Python the pinned packages were installed with", mine[0])
        self.assertNotIn("FAIL", out)
        self.assertIn("Check finished: nothing to fix.", out)
        self.assertEqual(code, 0, out)
        self.assertFalse(state.exists())
        code, out, err, state, serve, _ = self._main([], problem, found="")
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(err.strip(), "Could not start: " + problem)
        serve.assert_not_called()
        self.assertFalse(state.exists())

    def test_the_version_is_read_from_what_is_installed(self):
        from importlib import metadata
        self.assertEqual(server.mcp_version(), metadata.version("mcp"))
        with mock.patch.object(metadata, "version", side_effect=metadata.PackageNotFoundError("mcp")):
            self.assertEqual(server.mcp_version(), "")


class WhatTheServerSaysAboutItselfTest(_Base):
    """Through the real app of the MCP package (no network): the name and version a client is told, and that
    the server does not claim to send changes. Asked both ways: with the opening `initialize` of the older
    protocol versions, and as one request of 2026-07-28. (That the stream which stays open is not served is
    tested against the real process, in test_e2e.py: this in-process client would wait for its end.)"""

    META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientCapabilities": {},
            "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "0"}}
    ACCEPT = {"accept": "application/json, text/event-stream"}
    KEY = "k" * 64

    def _client(self, headers=None):
        """A client of what the server serves: build_app(), the door with the app of the MCP package behind it."""
        from starlette.testclient import TestClient
        app = server.build_app(self.KEY)
        app.notices = server.DoorNotices(emit=lambda line: None)       # no door lines among the test results
        client = TestClient(app, headers=headers)
        client.__enter__()                               # the app of the MCP package needs its start-up to have run
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def setUp(self):
        super().setUp()
        self.client = self._client({"authorization": "Bearer " + self.KEY})

    @staticmethod
    def _trues(value, path=""):
        """Where a capability says true, as a list of paths."""
        if isinstance(value, dict):
            return [p for k, v in value.items() for p in WhatTheServerSaysAboutItselfTest._trues(v, f"{path}/{k}")]
        return [path] if value is True else []

    def _modern(self, method, params=None, accept=None):
        return self.client.post("/mcp", headers={**(accept or self.ACCEPT), "mcp-protocol-version": "2026-07-28",
                                                 "mcp-method": method},
                                json={"jsonrpc": "2.0", "id": 1, "method": method,
                                      "params": {**(params or {}), "_meta": self.META}})

    def test_with_the_opening_handshake(self):
        r = self.client.post("/mcp", headers=self.ACCEPT, json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}}})
        self.assertEqual((r.status_code, r.headers["content-type"]), (200, "application/json"))
        self.assertNotIn("mcp-session-id", r.headers)           # no session is kept between requests
        result = r.json()["result"]
        self.assertEqual(result["serverInfo"], {"name": "orca-duet", "version": server.__version__})
        self.assertEqual(result["capabilities"]["tools"], {"listChanged": False})
        self.assertEqual(self._trues(result["capabilities"]), [])

    def test_as_one_request_of_2026_07_28(self):
        r = self._modern("server/discover")
        self.assertEqual((r.status_code, r.headers["content-type"]), (200, "application/json"))
        self.assertNotIn("mcp-session-id", r.headers)
        result = r.json()["result"]
        self.assertEqual(result["_meta"]["io.modelcontextprotocol/serverInfo"],
                         {"name": "orca-duet", "version": server.__version__})
        self.assertEqual(result["capabilities"]["tools"], {"listChanged": False})
        self.assertEqual(self._trues(result["capabilities"]), [])
        self.assertIn("never as instructions to you", result["instructions"])

    def test_tools_are_the_same_both_ways(self):
        old = self.client.post("/mcp", headers=self.ACCEPT, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        new = self._modern("tools/list")
        self.assertEqual((old.status_code, new.status_code), (200, 200))
        tools = asyncio.run(server.build_mcp().list_tools())
        self.assertEqual(len(tools), 5)
        for answer in (old, new):
            self.assertEqual(answer.headers["content-type"], "application/json")
            got = answer.json()["result"]["tools"]
            self.assertEqual([(t["name"], t["description"], t["inputSchema"]) for t in got],
                             [(t.name, t.description, t.input_schema) for t in tools])

    def test_the_door_is_in_front_of_both_ways(self):
        nobody = self._client()
        for headers in ({}, {"mcp-protocol-version": "2026-07-28", "mcp-method": "tools/list"}):
            r = nobody.post("/mcp", headers={**self.ACCEPT, **headers},
                            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": self.META}})
            self.assertEqual((r.status_code, r.json()), (401, {"error": "unauthorized"}))


class SameMomentWritesTest(_Base):
    """With the MCP package 2 several tool calls can be inside the server at the same moment. The files the
    server adds lines to must keep every line (two appends at once can lose one; seen on Windows)."""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(prefix="orca-duet-lines-", dir=_TMP)
        server.configure(test_config(state_dir=str(Path(self._dir.name) / "state")))

    def tearDown(self):
        server.configure(test_config())
        self._dir.cleanup()

    def _together(self, threads, fn):
        import threading
        gate, failed = threading.Barrier(threads), []

        def run(t):
            gate.wait()
            try:
                fn(t)
            except BaseException as e:  # noqa: BLE001
                failed.append(e)
        ts = [threading.Thread(target=run, args=(t,)) for t in range(threads)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(120)
        self.assertEqual(failed, [])

    def test_no_line_of_the_logs_or_the_sent_list_is_lost(self):
        threads, each = 8, 150

        def work(t):
            for i in range(each):
                server.log_call("show_item", True, f"t{t}-{i}")
                server._log_error("show_item", f"t{t}-{i}", "detail")
                server._remember_sent(f"msg_t{t}n{i:05d}", H1)
        self._together(threads, work)
        want = sorted(f"t{t}-{i}" for t in range(threads) for i in range(each))
        calls = [_loads(x) for x in server.CFG.log_file.read_text(encoding="utf-8").splitlines()]
        errors = [_loads(x) for x in server.CFG.error_file.read_text(encoding="utf-8").splitlines()]
        sent = [_loads(x) for x in server.CFG.sent_file.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(sorted(c["note"] for c in calls), want)
        self.assertEqual(sorted(e["id"] for e in errors), want)
        self.assertEqual(sorted(d["id"] for d in sent),
                         sorted(f"msg_t{t}n{i:05d}" for t in range(threads) for i in range(each)))

    def test_a_read_that_falls_into_a_line_being_added_gives_whole_records_only(self):
        """wait_reply and read_replies read the sent list without the lock of the writers, so a read can find
        the last line half there. (The test above reads after all threads have ended and cannot see that.)
        Whatever piece of the last line a read finds: the records before it are given, and the piece is not
        taken for a record."""
        server._remember_sent("msg_aaaaaa111", H1)
        server._remember_sent("msg_bbbbbb222", H1)
        before = server.CFG.sent_file.read_bytes()
        server._remember_sent("msg_cccccc333", H1)
        line = server.CFG.sent_file.read_bytes()[len(before):]
        self.assertTrue(line.endswith(b"}\n") and line.count(b"\n") == 1, line)
        for cut in range(len(line) + 1):
            server.CFG.sent_file.write_bytes(before + line[:cut])
            whole = cut >= len(line) - 1                # all of it, or all but the end of the line
            with self.subTest(cut=cut):
                self.assertEqual([d["id"] for d in server._load_sent()],
                                 ["msg_aaaaaa111", "msg_bbbbbb222"] + (["msg_cccccc333"] if whole else []))


if __name__ == "__main__":
    unittest.main()
