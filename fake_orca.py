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


class _OneAtATime:
    """The server can run several tool calls at the same moment, so several of these fake orca processes can
    run side by side. This lets one of them at a time add to the journal or change the outbox: a lock file
    that only one process can create. (About the files of the fake only; nothing a real Orca needs.)"""

    def __init__(self, home: Path):
        self.path = home / "one-at-a-time.lock"
        self.mine = False

    def __enter__(self):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                self.mine = True
                break
            except (FileExistsError, PermissionError):
                time.sleep(0.005)
        return self                 # after 20 s it goes on without the lock: better than a test that hangs

    def __exit__(self, *exc):
        if self.mine:
            try:
                os.unlink(self.path)
            except OSError:
                pass


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _write(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8", newline="\n")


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
    sc = _read(home / "scenario.json", {})
    handle = os.environ.get("ORCA_TERMINAL_HANDLE", "")
    with _OneAtATime(home), (home / "journal.jsonl").open("a", encoding="utf-8", newline="\n") as f:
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
                box["replies"].append({
                    "id": f"msg_rep{len(box['replies']) + 1:07d}", "to_handle": handle, "thread_id": qid,
                    "subject": "Re: " + str(_opt(argv, "--subject")), "body": send["reply"],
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
        box = _read(home / "outbox.json", {"sent": [], "replies": []})
        messages = [*inbox.get("messages", []), *box["replies"]]
        return _answer({"messages": messages, "count": len(messages)})

    return _fail("unknown_command", "the fake orca does not know this command")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
