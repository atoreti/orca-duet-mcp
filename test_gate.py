"""Unit tests for the command gate (gate.py and policy.toml). They never run orca.

The commands the gate is asked about are those of Orca 1.4.305, read from testdata/ (written from
`orca agent-context --json`: the words, the flags and the positional arguments of each command).

Run: python -m unittest test_gate -v
"""
import json
import unittest
from pathlib import Path

import gate

HERE = Path(__file__).resolve().parent
CHECKED = "1.4.305"


def C(*flags, n=0, variadic=False):
    return gate.Command(frozenset(flags) | {"help", "json"}, n, variadic)


def orca_commands():
    with open(HERE / "testdata" / f"orca-{CHECKED}-commands.json", encoding="utf-8") as f:
        data = json.load(f)
    assert data["orcaVersion"] == CHECKED
    return gate.commands_from_schema(data)


class _Gate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy = gate.load_policy(HERE / "policy.toml")
        cls.orca = orca_commands()
        cls.gate = gate.Gate(cls.policy, cls.orca, CHECKED)

    def kind(self, *args):
        return self.gate.judge(list(args)).kind

    def line(self, name, rule, without=()):
        """A line of the command `name` that its rule lets run: its fixed flags, nothing else."""
        return name.split(" ") + [f"--{f}={v}" for f, v in rule.fixed.items() if f not in without]

    def flag(self, rule, name, value="x1"):
        return f"--{name}={value}" if rule.flags[name] else f"--{name}"


class KindsTest(_Gate):
    def test_each_kind(self):
        for args, kind in (
            (["status", "--json"], "read"),
            (["agent", "list", "--state=waiting", "--json"], "read"),
            (["worktree", "list"], "read"),
            (["orchestration", "inbox", "--terminal=term_x", "--json"], "read"),
            (["bot", "item", "list", "--bot=Lead", "--json"], "read"),
            (["bot", "item", "show", "107", "--json"], "read"),
            (["automations", "list", "--json"], "read"),
            (["terminal", "rename", "--terminal=term_x", "--title=A new name"], "write"),
            (["chat", "rename", "--session=abc", "--name=T"], "write"),
            (["worktree", "set", "--worktree=id:1", "--comment=hello"], "write"),
            (["worktree", "set", "--worktree=id:1", "--parent-worktree=id:2"], "confirm"),
            (["worktree", "rm", "--worktree=id:1"], "confirm"),
            (["terminal", "close", "--terminal=term_x"], "confirm"),
            (["terminal", "create", "--title=T"], "confirm"),
            (["worktree", "create", "--name=x", "--setup=skip"], "confirm"),
            (["orchestration", "send", "--to=bot:Lead", "--subject=s"], "ask_bot"),
            (["bot", "item", "set", "107", "--status=done"], "ask_bot"),
            (["bot", "item", "comment", "107", "--text=x"], "ask_bot"),
            (["agent", "send", "--text=hello"], "excluded"),
            (["terminal", "send", "--terminal=term_x", "--text=ls"], "excluded"),
            (["automations", "create", "--name=x", "--prompt=do it"], "excluded"),
            (["automations", "run", "--json"], "excluded"),
            (["skills", "install"], "machine"),
            (["auth", "status"], "machine"),
            (["gmail", "send", "--to=x"], "out_of_scope"),
            (["nothing", "like", "this"], "out_of_scope"),
            (["worktree", "nothing-like-this"], "unknown"),
        ):
            with self.subTest(args=args):
                self.assertEqual(self.gate.judge(args).kind, kind)

    def test_only_three_kinds_run_and_each_has_one_tool(self):
        self.assertEqual(gate.RUN_KINDS, ("read", "write", "confirm"))
        self.assertEqual(gate.TOOL_OF, {"read": "orca_read", "write": "orca_write", "confirm": "orca_write_confirm"})
        for kind in ("ask_bot", "machine", "out_of_scope", "excluded", "unchecked", "blocked", "malformed",
                     "unknown"):
            self.assertFalse(gate.Verdict(kind).runs, kind)

    def test_the_verdict_names_the_command_and_the_flags_but_no_value(self):
        v = self.gate.judge(["worktree", "set", "--worktree=id:SECRET", "--comment=SECRET text"])
        self.assertEqual((v.kind, v.command, v.flags), ("write", "worktree set", ("--worktree", "--comment")))
        self.assertNotIn("SECRET", repr(v))


class FormTest(_Gate):
    """Orca reads every word that is not a flag or its value as a word of the command, wherever it stands.
    So the gate takes only lines in which nothing can be read in two ways."""

    def test_a_flag_and_its_value_are_one_argument(self):
        # as two words, the value would be a positional argument: of a command that takes none ...
        self.assertEqual(self.kind("agent", "list", "--state", "waiting"), "malformed")
        # ... and for a command that takes one, the flag still has no value
        self.assertEqual(self.kind("bot", "item", "show", "--after", "e-12"), "malformed")
        self.assertEqual(self.kind("bot", "item", "show", "--after", "list"), "malformed")
        self.assertEqual(self.kind("agent", "list", "--state=waiting"), "read")

    def test_every_flag_that_takes_a_value_needs_it_and_no_other_flag_takes_one(self):
        """For every flag of every command the table lets run (not a hand-picked few)."""
        seen = 0
        for name, rule in self.policy.run.items():
            for f, takes in rule.flags.items():
                if f in rule.fixed:
                    continue
                good = self.line(name, rule) + [self.flag(rule, f)]
                bad = self.line(name, rule) + [f"--{f}" if takes else f"--{f}=x1"]
                with self.subTest(command=name, flag=f):
                    self.assertTrue(self.gate.judge(good).runs)
                    self.assertEqual(self.gate.judge(bad).kind, "malformed")
                    seen += 1
        self.assertGreater(seen, 200)

    def test_a_flag_given_twice_is_refused(self):
        self.assertEqual(self.kind("worktree", "set", "--worktree=id:1", "--comment=a", "--comment=b"), "malformed")
        self.assertEqual(self.kind("agent", "list", "--json", "--json"), "malformed")
        self.assertEqual(self.kind("worktree", "create", "--name=x", "--setup=skip", "--setup=skip"), "malformed")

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

    def test_a_line_that_is_too_big_or_holds_a_nul_is_refused_for_that_reason(self):
        for args in (["status"] * (gate.ARGS_MAX + 1), ["status", "--json=" + "x" * gate.ARG_MAX],
                     ["bot", "item", "show", "1" * (gate.ARG_MAX + 1)]):
            v = self.gate.judge(args)
            self.assertEqual((v.kind, v.why), ("malformed", f"at most {gate.ARGS_MAX} arguments of at most "
                                                            f"{gate.ARG_MAX} characters each"))
        for args in (["status", "--json=a" + chr(0) + "b"], ["bot", "item", "show", "107" + chr(0)],
                     ["sta" + chr(0) + "tus", "--json"]):
            v = self.gate.judge(args)
            self.assertEqual((v.kind, v.why), ("malformed", "an argument holds a NUL character"))

    def test_a_positional_argument_is_taken_when_it_cannot_be_a_command_word(self):
        self.assertEqual(self.kind("bot", "item", "show", "107"), "read")
        self.assertEqual(self.kind("agent", "read", "orca_session_id:0-1"), "read")
        self.assertEqual(self.kind("bot", "item", "show", "107", "108"), "malformed")      # it takes one


class BlockedFlagsTest(_Gate):
    def test_every_blocked_flag_orca_has_refuses_the_line_on_every_command_that_has_it(self):
        """Every pair (command, blocked flag) of this Orca, with and without a value."""
        pairs = 0
        for name, c in self.orca.items():
            for f in c.flags:
                if not self.gate._blocked(f):
                    continue
                for arg in (f"--{f}", f"--{f}=x1"):
                    with self.subTest(command=name, flag=arg):
                        self.assertEqual(self.gate.judge(name.split(" ") + [arg]).kind, "blocked")
                pairs += 1
        self.assertGreater(pairs, 800)        # --environment and --pairing-code alone are on most commands

    def test_a_blocked_flag_refuses_also_what_this_orca_does_not_have(self):
        for args in (["nothing", "like", "this", "--yes"], ["status", "--anything-stdin"],
                     ["status", "--json", "--payload={}"], ["worktree", "nothing-like-this", "--command=calc"]):
            with self.subTest(args=args):
                self.assertEqual(self.gate.judge(args).kind, "blocked")

    def test_the_flags_that_must_be_blocked_are_in_the_table(self):
        for flag in ("command", "shell", "from", "force", "yes", "host", "file", "path", "payload", "config",
                     "allow-public", "approve", "expression", "dir", "out", "environment", "pairing-code", "on",
                     "precheck", "precheck-timeout", "extra-agent-args", "run-hooks", "source-context"):
            self.assertIn(flag, self.policy.blocked_flags)
        self.assertEqual(self.policy.blocked_suffixes, ("-file", "-stdin"))

    def test_the_command_an_automation_runs_before_each_run_never_passes(self):
        """--precheck is a command line. No kind of line carries it, whatever stands around it."""
        for name in ("automations create", "automations edit"):
            self.assertIn("precheck", self.orca[name].flags)
            for arg in ("--precheck=calc", "--precheck", "--precheck-timeout=5"):
                v = self.gate.judge(name.split(" ") + ["--name=x", arg])
                self.assertEqual(v.kind, "blocked", (name, arg))

    def test_a_blocked_flag_cannot_be_let_through_for_one_command(self):
        for flag in ("command=", "yes", "body-file="):
            with self.assertRaises(gate.PolicyError):
                gate.parse_policy(PolicyFileTest.GOOD + f'[run."a rm"]\nkind = "confirm"\nflags = ["json", "{flag}"]\n')
        gate.parse_policy(PolicyFileTest.GOOD + '[run."a rm"]\nkind = "confirm"\nflags = ["json", "other="]\n')


class AgentPathsTest(_Gate):
    """The ways a text reaches an agent or a shell without the first line of this server, and work that runs
    later, are closed for all three tools."""

    def test_no_command_that_changes_something_takes_a_prompt_or_names_an_agent(self):
        for name, rule in self.policy.run.items():
            if rule.kind != "read":
                self.assertEqual(set(rule.flags) & {"prompt", "text", "agent", "provider", "body", "subject",
                                                    "message", "surface", "retry-launch", "project", "runs-in",
                                                    "trigger", "schedule", "once", "by", "enter"}, set(), name)

    def test_making_changing_and_starting_an_automation_is_not_run(self):
        for name in ("automations create", "automations edit", "automations run", "automations watch-pr"):
            self.assertIn(name, self.orca)
            self.assertEqual(self.policy.commands[name], "excluded", name)
            self.assertNotIn(name, self.policy.run)

    def test_no_agent_is_started_through_worktree_create(self):
        for flag in ("--agent=claude", "--prompt=do it", "--surface=chat", "--model=m", "--effort=high",
                     "--retry-launch=r1", "--project=p1", "--project-host-setup=h1", "--parent-environment=e1"):
            v = self.gate.judge(["worktree", "create", "--name=x", "--setup=skip", flag])
            self.assertIn(v.kind, ("unchecked", "blocked"), flag)

    def test_worktree_create_runs_only_without_the_setup_script(self):
        self.assertEqual(self.kind("worktree", "create", "--name=x", "--setup=skip"), "confirm")
        self.assertEqual(self.kind("worktree", "create", "--name=x"), "malformed")
        for value in ("run", "inherit", "skip ", "SKIP", ""):
            self.assertEqual(self.kind("worktree", "create", "--name=x", f"--setup={value}"), "blocked", value)
        self.assertEqual(self.kind("worktree", "create", "--name=x", "--setup"), "malformed")
        self.assertEqual(self.kind("worktree", "create", "--name=x", "--setup=skip", "--run-hooks"), "blocked")

    def test_what_must_never_run_is_named_as_not_run(self):
        """The ways into a chat "as the owner", the server's own Run, and what changes items stay closed."""
        for name in ("agent send", "terminal send", "bot reply", "agent launch", "orchestration run-create",
                     "orchestration run-use", "orchestration check", "orchestration reset", "repo add"):
            self.assertEqual(self.policy.commands[name], "excluded", name)
        for name in ("orchestration send", "orchestration reply", "orchestration ask", "orchestration dispatch",
                     "bot item set", "bot item done", "bot item cancel", "bot item comment", "bot item add",
                     "bot create"):
            self.assertEqual(self.policy.commands[name], "ask_bot", name)
        for name in list(self.policy.commands):
            self.assertFalse(self.gate.judge(name.split(" ")).runs, name)


class TableTest(_Gate):
    """The table against the commands of the Orca it was checked for: what is in it, not how much."""

    def test_the_table_is_for_the_orca_whose_commands_these_tests_read(self):
        self.assertEqual(self.policy.orca_version, CHECKED)
        self.assertTrue(self.gate.writes_checked)

    def test_every_command_of_this_orca_has_a_kind_the_table_wrote(self):
        """Nothing of an in-scope group is left to a default: each command is under [run] or [commands]."""
        left = sorted(name for name in self.gate.commands if self.gate.kind_of(name) == "unchecked")
        self.assertEqual(left, [])
        for name in self.gate.commands:
            first = name.split(" ")[0]
            if first in self.policy.in_scope:
                self.assertTrue((name in self.policy.run) != (name in self.policy.commands), name)
            else:
                self.assertNotIn(name, self.policy.run)

    def test_the_table_names_nothing_this_orca_does_not_have(self):
        self.assertEqual(self.gate.not_in_orca(), [])
        self.assertEqual(sorted(n for n in self.policy.commands if n not in self.gate.commands), [])
        for name, rule in self.policy.run.items():
            self.assertLessEqual(set(rule.flags), self.gate.commands[name].flags, name)

    def test_a_flag_the_table_does_not_list_for_a_command_is_not_run(self):
        """Every flag this Orca has that the table left out of a command it runs."""
        seen = 0
        for name, rule in self.policy.run.items():
            for f in sorted(self.gate.commands[name].flags - set(rule.flags)):
                if self.gate._blocked(f):
                    continue
                for arg in (f"--{f}", f"--{f}=x1"):
                    with self.subTest(command=name, flag=arg):
                        self.assertEqual(self.gate.judge(self.line(name, rule) + [arg]).kind, "unchecked")
                seen += 1
        self.assertGreater(seen, 80)          # --help on each command, and the flags left out on purpose

    def test_the_kind_of_a_line_is_the_kind_the_table_wrote(self):
        for name, rule in self.policy.run.items():
            with self.subTest(command=name):
                self.assertEqual(self.gate.judge(self.line(name, rule)).kind, rule.kind)
                for f in rule.confirm_flags:
                    self.assertEqual(rule.kind, "write")
                    self.assertEqual(self.gate.judge(self.line(name, rule) + [self.flag(rule, f)]).kind, "confirm")

    def test_a_command_that_takes_something_away_is_never_a_plain_write(self):
        for name, rule in self.policy.run.items():
            if name.split(" ")[-1] in ("rm", "remove", "delete", "cancel", "close", "reset", "forget", "uninstall",
                                       "stop", "kill", "archive", "create", "split", "run"):
                self.assertNotEqual(rule.kind, "write", name)

    def test_counts_name_every_command_once(self):
        n = self.gate.counts()
        self.assertEqual(n["unchecked"], 0)
        for kind in gate.RUN_KINDS:
            self.assertEqual(n[kind], sum(1 for r in self.policy.run.values() if r.kind == kind))
        for kind in gate.NAMED_NOT_RUN[:1] + ("excluded",):
            self.assertEqual(n[kind], sum(1 for k in self.policy.commands.values() if k == kind))
        self.assertEqual(sum(n.values()), len(set(self.orca) | set(self.policy.extra)))


class AnotherOrcaTest(_Gate):
    """What a newer Orca adds stays closed, and writes wait until the table names the new version."""

    def gate_of(self, commands=None, installed=CHECKED):
        return gate.Gate(self.policy, self.orca if commands is None else commands, installed)

    def test_a_new_command_with_the_name_of_a_read_is_not_run(self):
        for name in ("worktree show-secrets", "agent list-all", "chat get", "automations status", "repo list2"):
            self.assertNotIn(name, self.orca)
            g = self.gate_of({**self.orca, name: C("worktree")})
            v = g.judge(name.split(" ") + ["--json"])
            self.assertEqual(v.kind, "unchecked", name)
            self.assertIn("policy.toml", v.why)
            self.assertEqual(g.counts()["unchecked"], 1)

    def test_a_new_flag_of_a_command_the_table_runs_is_not_run(self):
        for name, flag in (("worktree list", "delete-all"), ("status", "exec"), ("worktree set", "then"),
                           ("terminal create", "startup"), ("worktree rm", "everything")):
            old = self.orca[name]
            g = self.gate_of({**self.orca, name: gate.Command(old.flags | {flag}, old.positionals, old.variadic)})
            for arg in (f"--{flag}", f"--{flag}=x1"):
                v = g.judge(name.split(" ") + [arg])
                self.assertEqual(v.kind, "unchecked", (name, arg))
                self.assertIn(f"--{flag}", v.why)

    def test_with_another_orca_version_only_reads_run(self):
        for installed in ("1.4.306", "1.4.30", "1.4.3050", "1.4.305-beta", " 1.4.305", "", "2.0.0"):
            g = self.gate_of(installed=installed)
            self.assertFalse(g.writes_checked, installed)
            for name, rule in self.policy.run.items():
                v = g.judge(self.line(name, rule))
                with self.subTest(installed=installed, command=name):
                    self.assertEqual(v.kind, "read" if rule.kind == "read" else "unchecked")
            v = g.judge(["terminal", "rename", "--terminal=term_x", "--title=T"])
            self.assertIn(CHECKED, v.why)

    def test_a_table_without_a_version_runs_no_write(self):
        p = gate.parse_policy(PolicyFileTest.GOOD.replace('orca_version = "1.0.0"\n', ""))
        g = gate.Gate(p, PolicyFileTest.COMMANDS, "")
        self.assertEqual([g.judge(["a", "list"]).kind, g.judge(["a", "set", "--x=1"]).kind], ["read", "unchecked"])

    def test_what_the_table_runs_but_this_orca_lacks_is_named(self):
        fewer = {n: c for n, c in self.orca.items() if n != "worktree rm"}
        old = fewer["worktree set"]
        fewer["worktree set"] = gate.Command(old.flags - {"comment"}, old.positionals, old.variadic)
        self.assertEqual(self.gate_of(fewer).not_in_orca(), ["worktree rm", "worktree set --comment"])


class PolicyFileTest(unittest.TestCase):
    GOOD = ('orca_version = "1.0.0"\n[blocked]\nflags = ["yes", "command"]\nsuffixes = ["-file"]\n'
            '[groups]\nin_scope = ["a"]\nmachine = ["m"]\n[commands]\n"a send" = "ask_bot"\n'
            '[run."a list"]\nkind = "read"\nflags = ["json", "limit="]\n'
            '[run."a set"]\nkind = "write"\nflags = ["json", "x=", "deep"]\nconfirm_flags = ["deep"]\n'
            '[run."a make"]\nkind = "confirm"\nflags = ["json", "mode=", "name="]\nfixed = ["mode=safe"]\n')
    COMMANDS = {"a list": C("limit", "yes"), "a set": C("x", "deep", "y"), "a rm": C(), "a send": C(),
                "a make": C("mode", "name"), "m x": C(), "z list": C()}

    def test_a_small_table(self):
        g = gate.Gate(gate.parse_policy(self.GOOD), self.COMMANDS, "1.0.0")
        for line, kind in (("a list", "read"), ("a list --limit=3", "read"), ("a list --limit", "malformed"),
                           ("a set --x=1", "write"), ("a set --x=1 --deep", "confirm"), ("a set --deep=1", "malformed"),
                           ("a set --y", "unchecked"), ("a rm", "unchecked"), ("a send", "ask_bot"),
                           ("a make --mode=safe", "confirm"), ("a make", "malformed"), ("a make --mode=fast", "blocked"),
                           ("a list --yes", "blocked"), ("m x", "machine"), ("z list", "out_of_scope")):
            with self.subTest(line=line):
                self.assertEqual(g.judge(line.split(" ")).kind, kind)

    def test_a_table_that_cannot_be_used_is_an_error_and_never_an_open_gate(self):
        for bad in ("not toml [",
                    self.GOOD.replace('"a send" = "ask_bot"', '"a send" = "allowed"'),
                    self.GOOD.replace('"a send" = "ask_bot"', '"a send" = "write"'),
                    self.GOOD.replace('"a send" = "ask_bot"', '"a list" = "excluded"'),       # in both
                    self.GOOD + "[surprise]\nx = 1\n", self.GOOD + '[verbs]\nread = ["list"]\n',
                    self.GOOD.replace('machine = ["m"]', 'machine = ["a"]'),
                    self.GOOD.replace('flags = ["yes", "command"]', 'flags = "yes"'),
                    self.GOOD.replace('kind = "read"', 'kind = "open"'),
                    self.GOOD.replace('kind = "read"\n', ""),
                    self.GOOD.replace('"json", "limit="', '"json", "json"'),
                    self.GOOD.replace('"json", "limit="', '"json", "--limit"'),
                    self.GOOD.replace('"json", "limit="', '"json", "command="'),
                    self.GOOD.replace('"json", "limit="', '"json", "body-file="'),
                    self.GOOD.replace('confirm_flags = ["deep"]', 'confirm_flags = ["other"]'),
                    self.GOOD.replace('fixed = ["mode=safe"]', 'fixed = ["mode"]'),
                    self.GOOD.replace('fixed = ["mode=safe"]', 'fixed = ["other=1"]'),
                    self.GOOD.replace('"mode=", "name="', '"mode", "name="'),
                    self.GOOD.replace('"json", "x=", "deep"', '"x=", "deep"'),        # a write without --json
                    self.GOOD.replace('"json", "x=", "deep"', '"json=", "x=", "deep"'),
                    self.GOOD.replace('[run."a make"]', '[run."a make"]\nanything = true'),
                    self.GOOD.replace('[run."a make"]', '[run."z make"]'),
                    self.GOOD + '[extra."a new"]\npositionals = "many"\n',
                    self.GOOD.replace('orca_version = "1.0.0"', "orca_version = 1")):
            with self.subTest(bad=bad[-60:]), self.assertRaises(gate.PolicyError):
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
