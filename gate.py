"""The command gate of orca-duet MCP: which orca command lines may run, and through which tool.

The gate looks at one thing: the list of arguments, as a list. It never starts anything, never builds a
command line and never asks a shell. server.py asks the gate twice for every call of orca_read, orca_write
and orca_write_confirm: when the call arrives, and again on the very list it hands to the operating system.

The table is one file, policy.toml. It is a list of what was looked at: every command that may run is
named there, with every flag it may get. What the table does not name is not run. The table was made from
the commands of one Orca version (its name is in the file); the commands of the Orca that is installed are
read when the server starts (`orca agent-context --json`) and given to the gate as `commands`.

How a line is judged (judge()):

0. Its form. The words of the command come first, with nothing between them; a flag that takes a value is
   `--name=value`, never `--name value`; a flag that takes none is `--name`; what is neither is a positional
   argument. This is not taste: orca reads every word that is not a flag or the value of one as part of the
   command, wherever it stands (`orca agent --json list` is `agent list`; seen with Orca 1.4.305), so a
   value written as a word of its own could become a command word. For the same reason a positional
   argument that could be a command word (small letters, digits and hyphens only) is refused, and a command
   may only get as many positional arguments as it takes.
1. A blocked flag anywhere refuses the line, whatever the command: flags that point orca at another
   computer, name a file of this computer, run code, or let the caller say who is sending.
2. The first word decides the group: in scope, machine-wide (not run), or out of scope (not run).
3. A command the table names as not run (work of a bot, left out on purpose, machine-wide) is not run.
4. A command the table names under [run] gets the kind written there, and only with the flags written
   there: a flag the table does not list for that command refuses the line, also when Orca has it.
5. Every other command is "unchecked": not run. A command or a flag that a newer Orca added is therefore
   closed until the owner has looked at it and written it into the table.
6. Writes need the Orca the table was checked for. When the installed Orca is another version, or its
   version cannot be read, "write" and "confirm" lines are not run; reads of the table still are.

The kinds a line can get:
  read      orca_read runs it
  write     orca_write runs it (a write inside Orca that can be undone there)
  confirm   orca_write_confirm runs it (off unless the owner turned it on)
  ask_bot   not run: it is work of a bot; ask_orchestrator carries the request
  machine   not run: it changes this computer or this Orca as a whole
  out_of_scope  not run: another service (mail, chat services, the browser, ...)
  excluded  not run, on purpose (for example: it would enter a chat as if the owner had typed it)
  unchecked not run: the table does not name it, or names it for another Orca version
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
NOT_RUN_KINDS = ("ask_bot", "machine", "out_of_scope", "excluded", "unchecked")
KINDS = RUN_KINDS + NOT_RUN_KINDS
# The kinds the table may write next to a command it does not run.
NAMED_NOT_RUN = ("ask_bot", "machine", "excluded")
# The tool that runs each kind.
TOOL_OF = {"read": "orca_read", "write": "orca_write", "confirm": "orca_write_confirm"}

ARGS_MAX = 40           # arguments in one line
ARG_MAX = 4000          # characters in one argument
_WORD_RE = re.compile(r"[a-z][a-z0-9-]*")
_FLAG_RE = re.compile(r"--([A-Za-z][A-Za-z0-9-]*)(?:=(.*))?", re.S)
_FLAG_NAME_RE = re.compile(r"[a-z][a-z0-9-]*")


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
class Rule:
    """One command the table lets run. `flags`: name -> True when the flag takes a value. `fixed`: flags
    that must be given, each with exactly this value. `confirm_flags`: with one of them a write is
    "confirm"."""
    kind: str
    flags: dict
    confirm_flags: frozenset = frozenset()
    fixed: dict = dataclasses.field(default_factory=dict)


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
    commands: dict              # "the whole command" -> a kind of NAMED_NOT_RUN
    run: dict                   # "the whole command" -> Rule
    extra: dict                 # commands that `orca agent-context` does not list: name -> Command


def _names(table: dict, key: str, where: str) -> list:
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        raise PolicyError(f"{where}.{key} must be a list of words")
    return value


def _rule(name: str, raw, blocked) -> Rule:
    where = f"run.\"{name}\""
    if not isinstance(raw, dict) or set(raw) - {"kind", "flags", "confirm_flags", "fixed"}:
        raise PolicyError(f"{where} may have kind, flags, confirm_flags and fixed")
    if raw.get("kind") not in RUN_KINDS:
        raise PolicyError(f"{where}.kind must be one of: {', '.join(RUN_KINDS)}")
    flags = {}
    for f in _names(raw, "flags", where):
        bare = f[:-1] if f.endswith("=") else f
        if not _FLAG_NAME_RE.fullmatch(bare) or bare in flags:
            raise PolicyError(f"{where}.flags: \"{f}\" is not a flag name (write \"name\", or \"name=\" for a flag "
                              f"that takes a value), or it stands there twice")
        if blocked(bare):
            raise PolicyError(f"{where}.flags: --{bare} is a blocked flag; a blocked flag cannot be let through "
                              f"for one command")
        flags[bare] = f.endswith("=")
    confirm = frozenset(_names(raw, "confirm_flags", where))
    if confirm - set(flags):
        raise PolicyError(f"{where}.confirm_flags names flags that are not in its flags: "
                          + ", ".join(sorted(confirm - set(flags))))
    fixed = {}
    for f in _names(raw, "fixed", where):
        bare, eq, value = f.partition("=")
        if not eq or not value or flags.get(bare) is not True:
            raise PolicyError(f"{where}.fixed: \"{f}\" must be \"name=value\" for a flag of its flags that takes a value")
        fixed[bare] = value
    if raw["kind"] != "read" and flags.get("json") is not False:
        # server.py adds --json to every write: only so can "orca refused" be told from "not known"
        raise PolicyError(f"{where}: a command that writes must list the flag \"json\"")
    return Rule(raw["kind"], flags, confirm, fixed)


def parse_policy(text: str) -> Policy:
    if tomllib is None:
        raise PolicyError("reading policy.toml needs Python 3.11 or newer")
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise PolicyError(f"policy.toml is not valid TOML: {e}") from e
    known = {"orca_version", "blocked", "groups", "commands", "run", "extra"}
    if set(data) - known:
        raise PolicyError("unknown entries in policy.toml: " + ", ".join(sorted(set(data) - known)))
    for name in ("blocked", "groups", "commands", "run", "extra"):
        if not isinstance(data.get(name, {}), dict):
            raise PolicyError(f"{name} must be a table")
    blocked, groups = data.get("blocked", {}), data.get("groups", {})
    blocked_flags = frozenset(_names(blocked, "flags", "blocked"))
    suffixes = tuple(_names(blocked, "suffixes", "blocked"))

    def is_blocked(name: str) -> bool:
        return name in blocked_flags or any(name.endswith(s) for s in suffixes)

    commands = data.get("commands", {})
    for name, kind in commands.items():
        if kind not in NAMED_NOT_RUN:
            raise PolicyError(f"commands.\"{name}\" must be one of: {', '.join(NAMED_NOT_RUN)} (a command that "
                              f"may run stands under [run])")
    run = {name: _rule(name, raw, is_blocked) for name, raw in data.get("run", {}).items()}
    if set(run) & set(commands):
        raise PolicyError("a command is both under [run] and under [commands]: "
                          + ", ".join(sorted(set(run) & set(commands))))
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
    for name in run:
        if name.split(" ")[0] not in in_scope:
            raise PolicyError(f"run.\"{name}\": its first word is not in groups.in_scope")
    version = data.get("orca_version", "")
    if not isinstance(version, str):
        raise PolicyError("orca_version must be a text")
    return Policy(version, blocked_flags, suffixes, in_scope, machine, dict(commands), run, extra)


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
    """A policy and the commands of the installed Orca. judge() is the only thing it does.

    `installed` is the version of the installed Orca ("" when it could not be read). Writes are judged
    "unchecked" unless it is the version the table was checked for.

    close_writes() is for the server: when the Orca that runs is seen to be another one than at the start, or
    its version cannot be read just before a write, the writes of this gate stay closed. Nothing opens them
    again: a new gate has to be made (the server makes one when it starts)."""

    def __init__(self, policy: Policy, commands: dict, installed: str = ""):
        self.policy = policy
        self.commands = {**commands, **policy.extra}       # (the table's own entry wins for a command in both)
        self.installed = installed
        self.at_start = installed                       # the version this gate was made with: never changed
        self.writes_checked = bool(policy.orca_version) and installed == policy.orca_version
        self.closed_after_start = False
        self.closed_why = ""                            # "changed" or "unreadable", once close_writes() ran
        self._longest = max((name.count(" ") + 1 for name in self.commands), default=1)

    def close_writes(self, seen: str) -> None:
        """`seen` is the version read now ("" when it could not be read)."""
        self.writes_checked = False
        self.installed = seen
        if not self.closed_after_start:                 # (the first reason stays: it is why the writes closed)
            self.closed_why = "changed" if seen else "unreadable"
        self.closed_after_start = True

    def _blocked(self, name: str) -> bool:
        return name in self.policy.blocked_flags or any(name.endswith(s) for s in self.policy.blocked_suffixes)

    def kind_of(self, command: str) -> str:
        """The kind of a command by the table alone (steps 2 to 5), before its flags are looked at."""
        first = command.split(" ")[0]
        p = self.policy
        if first in p.machine:
            return "machine"
        if first not in p.in_scope:
            return "out_of_scope"
        if command in p.commands:
            return p.commands[command]
        if command in p.run:
            return p.run[command].kind
        return "unchecked"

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
                flags.append((m.group(1), m.group(2)))
            else:
                positionals.append(a)
        shown = tuple("--" + f for f, _ in flags)
        # 1. blocked flags, whatever the command
        for f, _ in flags:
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
        for f, _ in flags:
            if f not in known.flags:
                return Verdict("malformed", command, shown, f"the command has no flag --{f} (see orca_help)")
        if len(positionals) > known.positionals and not known.variadic:
            return Verdict("malformed", command, shown,
                           f"the command takes {known.positionals} positional argument(s); write every flag that "
                           f"takes a value as --name=value, never as two words")
        for value in positionals:
            if _WORD_RE.fullmatch(value):
                return Verdict("malformed", command, shown,
                               "a positional argument that could be a command word (only small letters, digits "
                               "and hyphens) is not passed on")
        # 3 to 5. the table
        kind = self.kind_of(command)
        rule = self.policy.run.get(command)
        if rule is None or kind not in RUN_KINDS:
            why = {"ask_bot": "it is work of a bot; send the request with ask_orchestrator instead",
                   "excluded": "this server does not run it, on purpose",
                   "unchecked": "the table of this server (policy.toml) does not name this command, so it is "
                                "not run. The owner can add it there after looking at what it does"}.get(kind, "")
            return Verdict(kind, command, shown, why)
        seen = set()
        for f, value in flags:
            if f not in rule.flags:
                return Verdict("unchecked", command, shown,
                               f"the table of this server (policy.toml) does not list the flag --{f} for this "
                               f"command, so the line is not run")
            if f in seen:
                return Verdict("malformed", command, shown, f"the flag --{f} is given twice")
            seen.add(f)
            if rule.flags[f] and value is None:
                return Verdict("malformed", command, shown,
                               f"the flag --{f} takes a value: write --{f}=value, as one argument")
            if not rule.flags[f] and value is not None:
                return Verdict("malformed", command, shown, f"the flag --{f} takes no value: write it as --{f}")
            if f in rule.fixed and value != rule.fixed[f]:
                return Verdict("blocked", command, shown,
                               f"this server passes --{f} on only as --{f}={rule.fixed[f]}")
        for f, value in rule.fixed.items():
            if f not in seen:
                return Verdict("malformed", command, shown,
                               f"this server runs the command only with --{f}={value}: add it")
        if kind == "write" and any(f in rule.confirm_flags for f in seen):
            kind = "confirm"
        # 6. writes need the Orca version the table was checked for
        if kind != "read" and not self.writes_checked:
            return Verdict("unchecked", command, shown,
                           f"the table of this server was checked for Orca {self.policy.orca_version}, and the "
                           f"Orca installed here is {self.installed or 'of a version that could not be read'}. "
                           + ("That was seen after this server had started, so its writes stay closed until "
                              "the server is started again; if the version is another one then, the owner "
                              "looks at what changed (schema-diff.log) and writes it into policy.toml first. "
                              "Until then only reads are run" if self.closed_after_start else
                              "Until the owner has looked at what changed (schema-diff.log) and written the new "
                              "version into policy.toml, only reads are run"))
        return Verdict(kind, command, shown, "")

    def counts(self) -> dict:
        """How many commands the table puts in each kind (for the start screen and the documents)."""
        out = dict.fromkeys(KINDS, 0)
        for name in self.commands:
            out[self.kind_of(name)] += 1
        return out

    def not_in_orca(self) -> list:
        """What the table lets run but the installed Orca does not have: "command" or "command --flag"."""
        out = []
        for name, rule in sorted(self.policy.run.items()):
            if name not in self.commands:
                out.append(name)
                continue
            out += [f"{name} --{f}" for f in sorted(rule.flags) if f not in self.commands[name].flags]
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
