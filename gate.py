"""The command gate of orca-duet MCP: which orca command lines may run, and through which tool.

The gate looks at one thing: the list of arguments, as a list. It never starts anything, never builds a
command line and never asks a shell. server.py asks the gate twice for every call of orca_read, orca_write
and orca_write_confirm: when the call arrives, and again on the very list it hands to the operating system.

The table is one file, policy.toml. It was made from the commands of one Orca version (its name is in the
file); the commands of the Orca that is installed are read when the server starts (`orca agent-context
--json`) and given to the gate as `commands`, so a command Orca added later is known by name and falls to
the careful side by the rules below.

How a line is judged (judge()):

0. Its form. The words of the command come first, with nothing between them; flags are `--name` or
   `--name=value`, never `--name value`; what is neither is a positional argument. This is not taste: orca
   reads every word that is not a flag or the value of one as part of the command, wherever it stands
   (`orca agent --json list` is `agent list`; seen with Orca 1.4.305), so a value written as a word of its
   own could become a command word. For the same reason a positional argument that could be a command word
   (small letters, digits and hyphens only) is refused, a command may only get as many positional arguments
   as it takes, and a flag the command does not have is refused.
1. A blocked flag anywhere refuses the line, whatever the command: flags that point orca at another
   computer, name a file of this computer, run code, or let the caller say who is sending.
2. The first word decides the group: in scope, machine-wide (not run), or out of scope (not run).
3. In scope, the last word of the command (the verb) decides: a reading verb is "read", a destroying verb
   is "confirm".
4. An entry for the whole command wins over its verb.
5. Every other command is "confirm": a write this table does not know is never run without the tool that
   asks every time.

The kinds a line can get:
  read      orca_read runs it
  write     orca_write runs it (a write inside Orca that can be undone there)
  confirm   orca_write_confirm runs it (off unless the owner turned it on)
  ask_bot   not run: it is work of a bot; ask_orchestrator carries the request
  machine   not run: it changes this computer or this Orca as a whole
  out_of_scope  not run: another service (mail, chat services, the browser, ...)
  excluded  not run, on purpose (for example: it would enter a chat as if the owner had typed it)
  blocked / malformed / unknown   not run: a blocked flag, a form the gate does not accept, a command this
            Orca does not have
"""
from __future__ import annotations

import dataclasses
import re

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None

RUN_KINDS = ("read", "write", "confirm")
NOT_RUN_KINDS = ("ask_bot", "machine", "out_of_scope", "excluded")
KINDS = RUN_KINDS + NOT_RUN_KINDS
# The tool that runs each kind.
TOOL_OF = {"read": "orca_read", "write": "orca_write", "confirm": "orca_write_confirm"}

ARGS_MAX = 40           # arguments in one line
ARG_MAX = 4000          # characters in one argument
_WORD_RE = re.compile(r"[a-z][a-z0-9-]*")
_FLAG_RE = re.compile(r"--([A-Za-z][A-Za-z0-9-]*)(?:=(.*))?", re.S)


class PolicyError(Exception):
    """policy.toml cannot be used. The server then runs none of the gate tools."""


@dataclasses.dataclass(frozen=True)
class Command:
    """What the gate knows of one command: the flags it has (without "--") and how many positional
    arguments it takes (`variadic`: any number)."""
    flags: frozenset
    positionals: int = 0
    variadic: bool = False


@dataclasses.dataclass(frozen=True)
class Verdict:
    kind: str                   # one of KINDS, or "blocked", "malformed", "unknown"
    command: str = ""           # the words of the command, with spaces between
    flags: tuple = ()           # the names of the flags, with "--", in the order given
    why: str = ""               # for the caller: a fixed phrase, with at most a flag name or a command in it

    @property
    def runs(self) -> bool:
        return self.kind in RUN_KINDS


@dataclasses.dataclass(frozen=True)
class Policy:
    orca_version: str
    blocked_flags: frozenset
    blocked_suffixes: tuple
    in_scope: frozenset
    machine: frozenset
    read_verbs: frozenset
    destroy_verbs: frozenset
    commands: dict              # "the whole command" -> kind
    per_call: dict              # "the whole command" -> {"default": kind, "confirm_flags": [...], "blocked_flags": [...]}
    extra: dict                 # commands that `orca agent-context` does not list: name -> Command


def _names(table: dict, key: str, where: str) -> list:
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        raise PolicyError(f"{where}.{key} must be a list of words")
    return value


def parse_policy(text: str) -> Policy:
    if tomllib is None:
        raise PolicyError("reading policy.toml needs Python 3.11 or newer")
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise PolicyError(f"policy.toml is not valid TOML: {e}") from e
    known = {"orca_version", "blocked", "groups", "verbs", "commands", "per_call", "extra"}
    if set(data) - known:
        raise PolicyError("unknown entries in policy.toml: " + ", ".join(sorted(set(data) - known)))
    for name in ("blocked", "groups", "verbs", "commands", "per_call", "extra"):
        if not isinstance(data.get(name, {}), dict):
            raise PolicyError(f"{name} must be a table")
    blocked, groups, verbs = data.get("blocked", {}), data.get("groups", {}), data.get("verbs", {})
    commands = data.get("commands", {})
    for name, kind in commands.items():
        if kind not in KINDS:
            raise PolicyError(f"commands.\"{name}\" must be one of: {', '.join(KINDS)}")
    per_call = {}
    for name, rule in data.get("per_call", {}).items():
        if not isinstance(rule, dict) or rule.get("default") not in KINDS or set(rule) - {"default", "confirm_flags",
                                                                                         "blocked_flags"}:
            raise PolicyError(f"per_call.\"{name}\" needs default (a kind) and may have confirm_flags and blocked_flags")
        per_call[name] = {"default": rule["default"],
                          "confirm_flags": frozenset(_names(rule, "confirm_flags", f"per_call.\"{name}\"")),
                          "blocked_flags": frozenset(_names(rule, "blocked_flags", f"per_call.\"{name}\""))}
    extra = {}
    for name, c in data.get("extra", {}).items():
        if not isinstance(c, dict) or set(c) - {"flags", "positionals", "variadic"}:
            raise PolicyError(f"extra.\"{name}\" may have flags, positionals and variadic")
        n = c.get("positionals", 0)
        if not isinstance(n, int) or isinstance(n, bool) or n < 0 or not isinstance(c.get("variadic", False), bool):
            raise PolicyError(f"extra.\"{name}\": positionals is a number, variadic is true or false")
        extra[name] = Command(frozenset(_names(c, "flags", f"extra.\"{name}\"")), n, c.get("variadic", False))
    in_scope, machine = frozenset(_names(groups, "in_scope", "groups")), frozenset(_names(groups, "machine", "groups"))
    if in_scope & machine:
        raise PolicyError("a first word is in both groups: " + ", ".join(sorted(in_scope & machine)))
    read_verbs, destroy_verbs = frozenset(_names(verbs, "read", "verbs")), frozenset(_names(verbs, "destroy", "verbs"))
    if read_verbs & destroy_verbs:
        raise PolicyError("a verb is both reading and destroying: " + ", ".join(sorted(read_verbs & destroy_verbs)))
    version = data.get("orca_version", "")
    if not isinstance(version, str):
        raise PolicyError("orca_version must be a text")
    return Policy(version, frozenset(_names(blocked, "flags", "blocked")), tuple(_names(blocked, "suffixes", "blocked")),
                  in_scope, machine, read_verbs, destroy_verbs, dict(commands), per_call, extra)


def load_policy(path) -> Policy:
    try:
        with open(path, encoding="utf-8") as f:
            return parse_policy(f.read())
    except (OSError, UnicodeDecodeError) as e:
        raise PolicyError(f"policy.toml cannot be read ({type(e).__name__})") from e


def commands_from_schema(schema) -> dict:
    """The commands of `orca agent-context --json` as name -> Command. Raises ValueError for another form."""
    listed = schema.get("commands") if isinstance(schema, dict) else None
    if not isinstance(listed, list):
        raise ValueError("no list of commands")
    out = {}
    for c in listed:
        path, flags, positional = (c.get("path"), c.get("flags"), c.get("positionalArgs")) if isinstance(c, dict) \
            else (None, None, None)
        if (not isinstance(path, list) or not path or not all(isinstance(w, str) and _WORD_RE.fullmatch(w) for w in path)
                or not isinstance(flags, list) or not all(isinstance(f, str) for f in flags)
                or not isinstance(positional, list)):
            raise ValueError("a command without path, flags or positionalArgs")
        out[" ".join(path)] = Command(frozenset(flags), len(positional), c.get("variadicPositional") is True)
    return out


class Gate:
    """A policy and the commands of the installed Orca. judge() is the only thing it does."""

    def __init__(self, policy: Policy, commands: dict):
        self.policy = policy
        self.commands = {**commands, **policy.extra}       # (the table's own entry wins for a command in both)
        self._longest = max((name.count(" ") + 1 for name in self.commands), default=1)

    def _blocked(self, name: str) -> bool:
        return name in self.policy.blocked_flags or any(name.endswith(s) for s in self.policy.blocked_suffixes)

    def kind_of(self, command: str) -> str:
        """The kind of a command by the table alone (steps 2 to 5), before its flags are looked at."""
        first, verb = command.split(" ")[0], command.split(" ")[-1]
        p = self.policy
        if first in p.machine:
            return "machine"
        if first not in p.in_scope:
            return "out_of_scope"
        if command in p.per_call:
            return p.per_call[command]["default"]
        if command in p.commands:
            return p.commands[command]
        if verb in p.read_verbs:
            return "read"
        return "confirm"            # a destroying verb, and every write the table does not name

    def judge(self, args) -> Verdict:
        if not isinstance(args, (list, tuple)) or not args or not all(isinstance(a, str) for a in args):
            return Verdict("malformed", why="the arguments must be a list of texts, the command words first")
        if len(args) > ARGS_MAX or any(len(a) > ARG_MAX for a in args):
            return Verdict("malformed", why=f"at most {ARGS_MAX} arguments of at most {ARG_MAX} characters each")
        if any("\x00" in a for a in args):
            return Verdict("malformed", why="an argument holds a NUL character")
        # 0. the form: command words, then flags and positional arguments
        lead = 0
        while lead < len(args) and not args[lead].startswith("-"):
            lead += 1
        words = list(args[:lead])
        if not words:
            return Verdict("malformed", why="the line must start with the words of the command, not with a flag")
        size = 0
        for n in range(min(len(words), self._longest), 0, -1):
            if " ".join(words[:n]) in self.commands:
                size = n
                break
        flags, positionals = [], words[size:] if size else []
        for a in args[lead:]:
            if a.startswith("-"):
                m = _FLAG_RE.fullmatch(a)
                if not m:
                    return Verdict("malformed", why="a flag must be written --name or --name=value")
                flags.append(m.group(1))
            else:
                positionals.append(a)
        shown = tuple("--" + f for f in flags)
        # 1. blocked flags, whatever the command
        for f in flags:
            if self._blocked(f):
                return Verdict("blocked", " ".join(words[:size]), shown,
                               f"the flag --{f} is not passed on by this server (flags that point at another "
                               f"computer, name a file, run code or name the sender are blocked)")
        # 2. the group of the first word (also for a command this Orca does not list)
        first = words[0]
        if first in self.policy.machine:
            return Verdict("machine", " ".join(words[:size] or [first]), shown,
                           "it changes this computer or this Orca as a whole; this server does not run it")
        if first not in self.policy.in_scope:
            return Verdict("out_of_scope", " ".join(words[:size] or [first]), shown,
                           "it belongs to another service or part of Orca that this server does not reach")
        if not size:
            return Verdict("unknown", why="that is not a command of the Orca installed here (see orca_help)")
        command = " ".join(words[:size])
        known = self.commands[command]
        for f in flags:
            if f not in known.flags:
                return Verdict("malformed", command, shown, f"the command has no flag --{f} (see orca_help)")
        if len(positionals) > known.positionals and not known.variadic:
            return Verdict("malformed", command, shown,
                           f"the command takes {known.positionals} positional argument(s); write every flag as "
                           f"--name=value, never as two words")
        for value in positionals:
            if _WORD_RE.fullmatch(value):
                return Verdict("malformed", command, shown,
                               "a positional argument that could be a command word (only small letters, digits "
                               "and hyphens) is not passed on")
        # 3 to 5. the table
        kind = self.kind_of(command)
        rule = self.policy.per_call.get(command)
        if rule:
            for f in flags:
                if f in rule["blocked_flags"]:
                    return Verdict("blocked", command, shown, f"the flag --{f} of this command is not passed on by this server")
            if kind == "write" and any(f in rule["confirm_flags"] for f in flags):
                kind = "confirm"
        why = {"ask_bot": "it is work of a bot; send the request with ask_orchestrator instead",
               "excluded": "this server does not run it, on purpose"}.get(kind, "")
        return Verdict(kind, command, shown, why)

    def counts(self) -> dict:
        """How many commands the table puts in each kind (for the start screen and the documents)."""
        out = dict.fromkeys(KINDS, 0)
        for name in self.commands:
            out[self.kind_of(name)] += 1
        return out


def diff_commands(before: dict, now: dict) -> list:
    """What changed between two lists of commands (name -> sorted flags), as lines for schema-diff.log."""
    lines = [f"+ {name}" for name in sorted(set(now) - set(before))]
    lines += [f"- {name}" for name in sorted(set(before) - set(now))]
    for name in sorted(set(now) & set(before)):
        added, gone = sorted(set(now[name]) - set(before[name])), sorted(set(before[name]) - set(now[name]))
        if added or gone:
            lines.append(f"~ {name}:" + "".join(f" +--{f}" for f in added) + "".join(f" ---{f}" for f in gone))
    return lines
