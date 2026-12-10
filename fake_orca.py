"""A stand-in for the orca CLI. For tests only; it never talks to a real Orca.

How the tests use it (see test_e2e.py): the server starts orca as `<orca_exe> bot item list ...` or
`<orca_exe> orchestration send ...`. The tests set `orca_exe` to the Python interpreter and start the
server in a folder that holds two tiny scripts named `bot` and `orchestration` (made by install()).
So `python bot item list ...` runs this file. That works the same way on Windows, macOS and Linux,
without building an executable.

The folder named by the FAKE_ORCA_DIR environment variable holds:
- scenario.json  what the fake Orca contains and how it should misbehave (written by the tests)
- journal.jsonl  one line per call: the arguments and what the fake saw of the environment
- outbox.json    questions "sent" so far, and the replies made for them
- trouble.<process>.<random>.txt   only when a fake itself could not do its work (see Trouble below): one
                 small file for each such fake, never one file for all of them; the tests fail on it

Several fakes can run at the same moment, and the tests read these files while they do. So every read and
every write of the first three happens under one lock (_OneAtATime), and a file that is replaced is replaced
in one step (_write). A note of trouble is written without the lock, by a fake that could not get it, so no
two fakes write the same file (note_trouble). Use read_journal(), read_outbox(), write_scenario() and
trouble() from a test, not the files themselves.

Answers use the envelope the real CLI prints with --json:
  {"id": ..., "ok": true, "result": {...}, "_meta": {...}}
  {"id": ..., "ok": false, "error": {"code": ..., "message": ...}, "_meta": {...}}

The forms below follow what Orca 1.4.299 printed (field names and types only were looked at):
- item statuses are spelled with an underscore in the output (needs_you, in_progress, waiting, planned, done),
  while --status takes a hyphen or an underscore;
- `bot item list` answers {"botId", "botName", "items": [...], "counts": {...}}, with "items": [] when nothing matches;
- `bot item show` answers {"item": {...}, "events": [...]};
- `orchestration inbox` answers {"messages": [...], "count": n};
- an unknown bot is {"code": "invalid_argument"}, an unknown item number {"code": "not_found"}.
What `orchestration send` answers was not tried against a real Orca (the tests must not send); the server reads
"messageId" from it.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

LAUNCHERS = ("bot", "orchestration")


def install(folder, source: Path | None = None) -> None:
    """Write the two launcher scripts into `folder` (the folder the server will be started in)."""
    src = str((source or Path(__file__)).resolve().parent)
    for name in LAUNCHERS:
        (Path(folder) / name).write_text(
            "import sys\n"
            f"sys.path.insert(0, {src!r})\n"
            "import fake_orca\n"
            f"sys.exit(fake_orca.main([{name!r}, *sys.argv[1:]]))\n",
            encoding="utf-8", newline="\n")


class Trouble(RuntimeError):
    """The fake itself could not do its work: the lock was not free in time, or one of its files cannot be
    read. That is a fault of the test setup, not an answer a real Orca would give. The fake then writes
    nothing more, notes the trouble in a file of its own (note_trouble) and fails; the tests fail when such
    a note is there."""


def lock_wait() -> float:
    """Seconds to wait for the lock (FAKE_ORCA_LOCK_WAIT makes it short for the test of the timeout)."""
    return float(os.environ.get("FAKE_ORCA_LOCK_WAIT", "20"))


class _OneAtATime:
    """The server can run several tool calls at the same moment, so several of these fake orca processes can
    run side by side, and the tests read the files meanwhile. This lets one of them at a time read or change
    the journal, the outbox and the scenario: a lock of the operating system on a lock file. Such a lock ends
    with the process that holds it, so a fake that is stopped half-way leaves nothing behind. When the lock
    is not free in time, that is Trouble: going on without it could lose a line or read a file half-written.
    (About the files of the fake only; nothing a real Orca needs.)"""

    def __init__(self, home: Path):
        self.path = Path(home) / "one-at-a-time.lock"
        self.fd = None

    @staticmethod
    def _take(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    @staticmethod
    def _give_back(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)

    def __enter__(self):
        wait = lock_wait()
        deadline = time.monotonic() + wait
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT)
        while True:
            try:
                self._take(fd)
                self.fd = fd
                return self
            except OSError:
                if time.monotonic() >= deadline:
                    os.close(fd)
                    raise Trouble(f"the lock on the files of the fake orca was not free within {wait:g} s") from None
                time.sleep(0.005)

    def __exit__(self, *exc):
        fd, self.fd = self.fd, None
        try:
            self._give_back(fd)
        finally:
            os.close(fd)


def _read(path: Path, default):
    """What the file holds; `default` when it is not there. Call it with the lock held. A file that is there
    and cannot be read as JSON is Trouble: an empty answer in its place would look like "no reply yet"."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        raise Trouble(f"{path.name} of the fake orca is not whole JSON ({len(text)} characters)") from None


def _write(path: Path, data) -> None:
    """Replace the file in one step: the new text goes to a file next to it, which then takes its name. A
    reader never finds half of it, also when the writer is stopped in the middle. Call it with the lock held."""
    _put(path, json.dumps(data, ensure_ascii=False))


def _put(path: Path, text: str) -> None:
    """`text` becomes the file `path` in one step (see _write)."""
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    for attempt in range(200):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:         # Windows: another program (a virus scanner, a backup) has the file open
            if attempt == 199:
                tmp.unlink(missing_ok=True)
                raise Trouble(f"{path.name} of the fake orca could not be replaced") from None
            time.sleep(0.01)


def write_scenario(home, scenario: dict) -> None:
    """For the tests: what the fake Orca contains from now on."""
    with _OneAtATime(Path(home)):
        _write(Path(home) / "scenario.json", scenario)


def read_outbox(home) -> dict:
    """For the tests: the questions sent so far and the replies made for them."""
    with _OneAtATime(Path(home)):
        return _read(Path(home) / "outbox.json", {"sent": [], "replies": []})


def read_journal(home) -> list:
    """For the tests: one dict per call of the fake, in the order the calls were noted."""
    with _OneAtATime(Path(home)):
        try:
            text = (Path(home) / "journal.jsonl").read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
    return [json.loads(x) for x in text.splitlines()]


def note_trouble(home, line: str) -> Path:
    """Note that a fake could not do its work: one line, in a file of its own. Returns that file.

    A fake that notes its trouble does not hold the lock (often the lock is the trouble), and several can do
    so at the same moment. They must not share a file: lines that two processes add to one file at the same
    moment are not both kept on Windows, where adding to a file is two steps, "go to the end" and "write"
    (one of two notes was lost, or left as an empty line). So each note is a file whose name no other note
    has (the process, and random characters for a process number that is used again or a process that notes
    twice), and it appears whole, in one step."""
    path = Path(home) / f"trouble.{os.getpid()}.{os.urandom(8).hex()}.txt"
    _put(path, line.rstrip("\n") + "\n")
    return path


def trouble(home) -> str:
    """For the tests: what the fakes noted when they could not do their work, one line per note; empty when
    all went well."""
    notes = []
    for p in sorted(Path(home).glob("trouble.*.txt")):
        try:
            notes.append(p.read_text(encoding="utf-8"))
        except FileNotFoundError:       # (a test that cleans up meanwhile)
            pass
    return "".join(notes)


def _answer(result=None, error=None, code: int = 0) -> int:
    env = {"id": "fake", "ok": error is None, "_meta": {"runtimeId": "fake"}}
    if error is None:
        env["result"] = result
    else:
        env["error"] = error
    sys.stdout.write(json.dumps(env, ensure_ascii=False))
    return code


def _fail(code: str, message: str) -> int:
    return _answer(error={"code": code, "message": message}, code=1)


def _opt(args: list, name: str):
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else None


def main(argv: list) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    home = os.environ.get("FAKE_ORCA_DIR")
    if not home:
        return _fail("fake_not_configured", "FAKE_ORCA_DIR is not set")
    home = Path(home)
    try:
        return _run(argv, home)
    except Trouble as e:
        # Nothing more is written to the journal or the outbox. One short line, in a file that only this
        # process writes (so it needs no lock), tells the tests, and the caller gets an error.
        note_trouble(home, f"{' '.join(argv[:2])}: {e}")
        return _fail("fake_orca_trouble", str(e))


def _run(argv: list, home: Path) -> int:
    handle = os.environ.get("ORCA_TERMINAL_HANDLE", "")
    with _OneAtATime(home):
        sc = _read(home / "scenario.json", {})
        with (home / "journal.jsonl").open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({
                "argv": argv,
                "handle": handle,
                "agent_identity": sorted(k for k in os.environ if k.upper() in (
                    "ORCA_AGENT_SESSION_ID", "ORCA_AGENT_SESSION_SPAWN_TOKEN", "ORCA_STRUCTURED_SESSION")),
            }, ensure_ascii=False) + "\n")

    if sc.get("sleep"):
        time.sleep(float(sc["sleep"]))
    if sc.get("raw_output") is not None:        # print this text instead of any answer
        sys.stdout.write(sc["raw_output"])
        return int(sc.get("raw_exit", 0))

    bots = sc.get("bots", {})
    if argv[:3] == ["bot", "item", "list"]:
        name = _opt(argv, "--bot")
        if name not in bots:
            return _fail("invalid_argument", f"No bot named {name}")
        if sc.get("list_result") is not None:   # a result with another shape, as given
            return _answer(sc["list_result"])
        want = {w.replace("-", "_") for w in (_opt(argv, "--status") or "").split(",")}
        found = [i for i in bots[name] if i.get("status") in want]
        counts = {}
        for i in found:
            counts[i["status"]] = counts.get(i["status"], 0) + 1
        return _answer({"botId": f"bot_{name}", "botName": name, "items": found, "counts": counts})

    if argv[:3] == ["bot", "item", "show"]:
        if sc.get("show_result") is not None:
            return _answer(sc["show_result"])
        for items in bots.values():
            for i in items:
                if str(i.get("number")) == argv[3]:
                    return _answer({"item": i, "events": sc.get("events", {}).get(argv[3], [])})
        return _fail("not_found", f"No item {argv[3]}")

    if argv[:2] == ["orchestration", "send"]:
        if not handle:
            return _fail("invalid_argument", "This command needs an Orca terminal")
        send = sc.get("send", {})
        if send.get("mode") == "error":
            return _fail(send.get("code", "send_failed"), send.get("message", "could not send"))
        with _OneAtATime(home):
            box = _read(home / "outbox.json", {"sent": [], "replies": []})
            qid = f"msg_fake{len(box['sent']) + 1:06d}"
            box["sent"].append({"id": qid, "to": _opt(argv, "--to"), "type": _opt(argv, "--type"),
                                "subject": _opt(argv, "--subject"), "body": _opt(argv, "--body"), "handle": handle})
            if send.get("reply") is not None:       # the bot answers at once
                said = send["reply"]
                if send.get("echo"):                # ... and its reply ends with the last line of the question,
                    said += " " + str(_opt(argv, "--body")).splitlines()[-1]       # so replies can be told apart
                box["replies"].append({
                    "id": f"msg_rep{len(box['replies']) + 1:07d}", "to_handle": handle, "thread_id": qid,
                    "subject": "Re: " + str(_opt(argv, "--subject")), "body": said,
                    "payload": json.dumps({"requestId": qid, "botAnswer": {"from": str(_opt(argv, "--to"))[4:]}}),
                    "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                })
            _write(home / "outbox.json", box)
        if send.get("mode") == "garbage":       # delivered, but the answer is unreadable
            sys.stdout.write("not json at all")
            return 0
        if send.get("mode") == "no_id":         # delivered, but no question id comes back
            return _answer({})
        if send.get("mode") == "no_ok":         # delivered, but the answer does not say whether it worked
            sys.stdout.write(json.dumps({"id": "fake", "result": {"messageId": qid}}))
            return 0
        return _answer({"messageId": qid})

    if argv[:2] == ["orchestration", "inbox"]:
        inbox = sc.get("inbox", {})
        if inbox.get("mode") == "error":
            return _fail(inbox.get("code", "inbox_failed"), inbox.get("message", "could not read the inbox"))
        if inbox.get("result") is not None:
            return _answer(inbox["result"])
        box = read_outbox(home)
        messages = [*inbox.get("messages", []), *box["replies"]]
        return _answer({"messages": messages, "count": len(messages)})

    return _fail("unknown_command", "the fake orca does not know this command")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
