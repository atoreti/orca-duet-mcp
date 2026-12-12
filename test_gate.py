"""Unit tests for the command gate (gate.py and policy.toml). They never run orca.

Run: python -m unittest test_gate -v
"""
import unittest
from pathlib import Path

import gate

HERE = Path(__file__).resolve().parent


def C(*flags, n=0, variadic=False):
    return gate.Command(frozenset(flags) | {"help", "json"}, n, variadic)


# A few commands in the form the installed Orca lists them (the names are Orca's, the choice is this test's).
COMMANDS = {
    "status": C(),
    "agent list": C("state"),
    "agent read": C("limit", n=1),
    "agent send": C("text", n=1),
    "worktree list": C(),
    "worktree set": C("worktree", "comment", "display-name", "parent-worktree", "issue"),
    "worktree create": C("name", "agent", "prompt"),
    "worktree rm": C("worktree", "force"),
    "terminal create": C("title", "command"),
    "terminal rename": C("terminal", "title"),
    "terminal send": C("terminal", "text"),
    "terminal close": C("terminal"),
    "chat rename": C("chat", "title"),
    "orchestration send": C("to", "type", "subject", "body", "from", "body-file"),
    "orchestration inbox": C("terminal", "limit", "full"),
    "automations create": C("name", "prompt"),
    "account switch": C(),
    "gmail send": C("to"),
    "brand-new thing": C("name"),          # a first word no table knows
    "repo brand-new": C("name"),           # in scope, a verb no table knows
}


class _Gate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy = gate.load_policy(HERE / "policy.toml")
        cls.gate = gate.Gate(cls.policy, COMMANDS)

    def kind(self, *args):
        return self.gate.judge(list(args)).kind


class KindsTest(_Gate):
    def test_each_kind(self):
        for args, kind in (
            (["status", "--json"], "read"),
            (["agent", "list", "--state=waiting", "--json"], "read"),
            (["worktree", "list"], "read"),
            (["orchestration", "inbox", "--terminal=term_x", "--json"], "read"),
            (["bot", "item", "list", "--bot=Lead", "--json"], "read"),
            (["bot", "item", "show", "107", "--json"], "read"),
            (["terminal", "rename", "--terminal=term_x", "--title=A new name"], "write"),
            (["chat", "rename", "--chat=abc", "--title=T"], "write"),
            (["worktree", "set", "--worktree=id:1", "--comment=hello"], "write"),
            (["worktree", "set", "--worktree=id:1", "--parent-worktree=id:2"], "confirm"),
            (["worktree", "rm", "--worktree=id:1"], "confirm"),
            (["terminal", "close", "--terminal=term_x"], "confirm"),
            (["terminal", "create", "--title=T"], "confirm"),
            (["worktree", "create", "--name=x"], "confirm"),
            (["automations", "create", "--name=x"], "confirm"),       # a write the table does not name
            (["repo", "brand-new", "--name=x"], "confirm"),
            (["orchestration", "send", "--to=bot:Lead", "--subject=s"], "ask_bot"),
            (["bot", "item", "set", "107", "--status=done"], "ask_bot"),
            (["bot", "item", "comment", "107", "--text=x"], "ask_bot"),
            (["agent", "send", "--text=hello"], "excluded"),
            (["terminal", "send", "--terminal=term_x", "--text=ls"], "excluded"),
            (["account", "switch"], "machine"),
            (["gmail", "send", "--to=x"], "out_of_scope"),
            (["brand-new", "thing", "--name=x"], "out_of_scope"),
            (["nothing", "like", "this"], "out_of_scope"),
            (["worktree", "nothing-like-this"], "unknown"),
        ):
            with self.subTest(args=args):
                self.assertEqual(self.gate.judge(args).kind, kind)

    def test_only_three_kinds_run_and_each_has_one_tool(self):
        self.assertEqual(gate.RUN_KINDS, ("read", "write", "confirm"))
        self.assertEqual(gate.TOOL_OF, {"read": "orca_read", "write": "orca_write", "confirm": "orca_write_confirm"})
        for kind in ("ask_bot", "machine", "out_of_scope", "excluded", "blocked", "malformed", "unknown"):
            self.assertFalse(gate.Verdict(kind).runs, kind)

    def test_the_verdict_names_the_command_and_the_flags_but_no_value(self):
        v = self.gate.judge(["worktree", "set", "--worktree=id:SECRET", "--comment=SECRET text"])
        self.assertEqual((v.command, v.flags), ("worktree set", ("--worktree", "--comment")))
        self.assertNotIn("SECRET", repr(v))


class FormTest(_Gate):
    """Orca reads every word that is not a flag or its value as a word of the command, wherever it stands.
    So the gate takes only lines in which nothing can be read in two ways."""

    def test_a_flag_and_its_value_are_one_argument(self):
        # as two words, the value would be a positional argument: of a command that takes none ...
        self.assertEqual(self.kind("agent", "list", "--state", "waiting"), "malformed")
        # ... and for a command that takes one, a value that could be a command word is refused too
        self.assertEqual(self.kind("bot", "item", "show", "--after", "list"), "malformed")
        self.assertEqual(self.kind("agent", "list", "--state=waiting"), "read")

    def test_a_flag_before_the_command_words_is_refused(self):
        self.assertEqual(self.kind("--json", "agent", "list"), "malformed")
        # `orca agent --json list` is `agent list` for orca; here "list" would be a positional of "agent"
        self.assertIn(self.kind("agent", "--json", "list"), ("malformed", "unknown"))
        self.assertIn(self.kind("worktree", "--worktree=id:1", "rm"), ("malformed", "unknown"))

    def test_a_read_cannot_carry_the_words_of_a_write(self):
        for args in (["worktree", "list", "rm"], ["agent", "list", "--json", "send"],
                     ["bot", "item", "show", "set"], ["bot", "item", "show", "107", "done"],
                     ["status", "worktree", "rm"]):
            with self.subTest(args=args):
                self.assertIn(self.gate.judge(args).kind, ("malformed", "unknown"))

    def test_flags_have_one_form(self):
        self.assertEqual(self.kind("agent", "list", "--json"), "read")
        # "-json" and "---json" name a flag the command has: only the form refuses them
        for flag in ("-f", "-", "--", "---x", "--=x", "--9x", "--na me", "--name value=x", "-json", "---json",
                     "-json=1"):
            with self.subTest(flag=flag):
                self.assertEqual(self.kind("agent", "list", flag), "malformed")

    def test_a_flag_the_command_does_not_have_is_refused(self):
        v = self.gate.judge(["agent", "list", "--text=x"])
        self.assertEqual(v.kind, "malformed")
        self.assertIn("--text", v.why)

    def test_what_is_not_a_list_of_texts_is_refused(self):
        for args in (None, "status --json", [], ["status", 7], ["status", None], [["status"]], {"status": 1},
                     ["status"] * (gate.ARGS_MAX + 1), ["status", "--json=" + "x" * gate.ARG_MAX],
                     ["status", "--json=a\x00b"]):
            with self.subTest(args=str(args)[:40]):
                self.assertEqual(self.gate.judge(args).kind, "malformed")

    def test_a_positional_argument_is_taken_when_it_cannot_be_a_command_word(self):
        self.assertEqual(self.kind("bot", "item", "show", "107"), "read")
        self.assertEqual(self.kind("agent", "read", "orca_session_id:0-1"), "read")
        self.assertEqual(self.kind("bot", "item", "show", "107", "108"), "malformed")      # it takes one


class BlockedFlagsTest(_Gate):
    def test_a_blocked_flag_refuses_the_line_whatever_the_command(self):
        for args in (["terminal", "create", "--command=calc"], ["worktree", "rm", "--worktree=id:1", "--force"],
                     ["orchestration", "send", "--from=term_x"], ["orchestration", "send", "--body-file=C:/x"],
                     ["status", "--host=example.org"], ["status", "--json", "--payload={}"],
                     ["nothing", "like", "this", "--yes"], ["status", "--anything-stdin"]):
            with self.subTest(args=args):
                self.assertEqual(self.gate.judge(args).kind, "blocked")

    def test_the_flags_that_must_be_blocked_are_in_the_table(self):
        for flag in ("command", "shell", "from", "force", "yes", "host", "file", "path", "payload", "config",
                     "allow-public", "approve", "expression", "dir", "out"):
            self.assertIn(flag, self.policy.blocked_flags)
        self.assertEqual(self.policy.blocked_suffixes, ("-file", "-stdin"))

    def test_no_agent_is_started_through_worktree_create(self):
        for flag in ("--agent=claude", "--prompt=do it"):
            self.assertEqual(self.kind("worktree", "create", "--name=x", flag), "blocked")


class TableTest(_Gate):
    def test_what_must_never_run_is_not_a_run_kind(self):
        """The ways into a chat "as the owner", the server's own Run, and what changes items stay closed."""
        for name in ("agent send", "terminal send", "bot reply", "agent launch", "orchestration run-create",
                     "orchestration run-use", "orchestration check"):
            self.assertEqual(self.policy.commands[name], "excluded", name)
        for name in ("orchestration send", "orchestration reply", "orchestration ask", "bot item set",
                     "bot item done", "bot item cancel", "bot item comment", "bot item add", "bot create"):
            self.assertEqual(self.policy.commands[name], "ask_bot", name)

    def test_a_write_entry_of_the_table_has_no_destroying_verb(self):
        for name, kind in self.policy.commands.items():
            if kind == "write":
                self.assertNotIn(name.split(" ")[-1], self.policy.destroy_verbs, name)
        # the list that check reads must hold the verbs that take something away
        for verb in ("rm", "remove", "delete", "cancel", "close", "reset", "forget", "uninstall"):
            self.assertIn(verb, self.policy.destroy_verbs)

    def test_counts_add_up(self):
        n = self.gate.counts()
        self.assertEqual(sum(n.values()), len(self.gate.commands))
        self.assertEqual(len(self.gate.commands), len(COMMANDS) + len(self.policy.extra))

    def test_the_table_names_its_orca_version(self):
        self.assertRegex(self.policy.orca_version, r"\A[0-9]+\.[0-9]+\.[0-9]+\Z")


class PolicyFileTest(unittest.TestCase):
    GOOD = ('orca_version = "1.0.0"\n[blocked]\nflags = ["yes"]\nsuffixes = []\n[groups]\nin_scope = ["a"]\n'
            'machine = ["m"]\n[verbs]\nread = ["list"]\ndestroy = ["rm"]\n[commands]\n"a set" = "write"\n')

    def test_a_small_table(self):
        g = gate.Gate(gate.parse_policy(self.GOOD), {"a list": C(), "a set": C(), "a rm": C(), "a other": C(),
                                                     "m x": C(), "z list": C()})
        self.assertEqual([g.judge([*name.split(" ")]).kind for name in ("a list", "a set", "a rm", "a other",
                                                                         "m x", "z list")],
                         ["read", "write", "confirm", "confirm", "machine", "out_of_scope"])

    def test_a_table_that_cannot_be_used_is_an_error_and_never_an_open_gate(self):
        for bad in ("not toml [", self.GOOD + '"a rm" = "allowed"\n', self.GOOD + "[surprise]\nx = 1\n",
                    self.GOOD.replace('machine = ["m"]', 'machine = ["a"]'),
                    self.GOOD.replace('destroy = ["rm"]', 'destroy = ["list"]'),
                    self.GOOD.replace('flags = ["yes"]', 'flags = "yes"'),
                    self.GOOD + '[per_call."a set"]\nconfirm_flags = ["x"]\n',
                    self.GOOD + '[extra."a new"]\npositionals = "many"\n'):
            with self.subTest(bad=bad[-40:]), self.assertRaises(gate.PolicyError):
                gate.parse_policy(bad)
        with self.assertRaises(gate.PolicyError):
            gate.load_policy(HERE / "no-such-policy.toml")


class SchemaTest(unittest.TestCase):
    def test_commands_from_schema(self):
        got = gate.commands_from_schema({"commands": [
            {"path": ["agent", "read"], "flags": ["json", "limit"], "positionalArgs": ["session"]},
            {"path": ["bot", "item", "link"], "flags": [], "positionalArgs": ["n"], "variadicPositional": True}]})
        self.assertEqual(got, {"agent read": gate.Command(frozenset({"json", "limit"}), 1, False),
                               "bot item link": gate.Command(frozenset(), 1, True)})

    def test_another_form_is_an_error(self):
        for bad in (None, [], {}, {"commands": {}}, {"commands": [7]}, {"commands": [{"path": []}]},
                    {"commands": [{"path": ["Agent"], "flags": [], "positionalArgs": []}]},
                    {"commands": [{"path": ["a b"], "flags": [], "positionalArgs": []}]},
                    {"commands": [{"path": ["a"], "flags": "json", "positionalArgs": []}]},
                    {"commands": [{"path": ["a"], "flags": []}]}):
            with self.subTest(bad=str(bad)[:50]), self.assertRaises(ValueError):
                gate.commands_from_schema(bad)

    def test_diff(self):
        before = {"a list": ["json"], "a rm": ["json"], "a set": ["json", "x"]}
        now = {"a list": ["json"], "a new": ["json"], "a set": ["json", "y"]}
        self.assertEqual(gate.diff_commands(before, now), ["+ a new", "- a rm", "~ a set: +--y ---x"])
        self.assertEqual(gate.diff_commands(now, now), [])


if __name__ == "__main__":
    unittest.main()
