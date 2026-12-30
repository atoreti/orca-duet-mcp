"""Start the real server on a test port and talk to it as an HTTP and MCP client (on this computer only).

A developer's check. It prints one PASS / FAIL / SKIP line per check and ends with exit code 0 when every
check passed, 1 when any failed, 2 when the check could not be set up.

- Uses a temporary folder for the key and log (your real state folder is not touched). The key is never printed.
- Item titles, questions, events and replies are never printed: only counts, numbers and status words.
- Uses your bot names from your config (--config, ORCA_DUET_CONFIG or ~/.config/orca-duet-mcp/config.toml).
- By default it only calls the read tools (with the command gate on: orca_help, and orca_read with
  `orca status --json`). With --send it really sends one question to the orchestrator
  (run it in an Orca terminal tab for that). With --seed MSG_ID@INBOX it puts an earlier question
  into the sent list first, so read_replies / wait_reply can be checked without sending anything new; INBOX
  is the terminal handle (term_...) or the Run inbox (run:run_...) the reply arrives in.
- The door lock of the checked server is set to a fixed, high limit (the checks below present a wrong key and a
  key in the URL on purpose; with an auth_fail_limit of 1 of your own the first would lock the door and the
  check with the key in the URL would fail although nothing is wrong). Your other settings are used as they are.

Run: python check_live.py [--config PATH] [--port N] [--send] [--seed MSG_ID@INBOX]
"""
import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import server  # noqa: E402

DEFAULT_PORT = 8792
AUTH_FAIL_LIMIT = "1000"    # for the checked server only; see the note at the top
# What wait_reply may answer when the inbox could be read. "check failed" is not one of them.
WAIT_OK = ("replied", "not yet", "stopped waiting")
INIT = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {},
    "clientInfo": {"name": "check", "version": "0"}}}).encode()


class Report:
    def __init__(self):
        self.failed = 0
        self.total = 0

    def add(self, name: str, ok, detail: str = "") -> None:
        """ok: True = PASS, False = FAIL, None = SKIP (not counted)."""
        word = "SKIP" if ok is None else ("PASS" if ok else "FAIL")
        if ok is not None:
            self.total += 1
            self.failed += 0 if ok else 1
        print(f"[{word}] {name}" + (f": {detail}" if detail else ""), flush=True)


def is_listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


def http_status(url, headers):
    req = urllib.request.Request(url, data=INIT, method="POST", headers={
        "content-type": "application/json", "accept": "application/json, text/event-stream", **headers})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (urllib.error.URLError, OSError):
        return None  # not listening (yet)


def _json(text):
    """The JSON of a tool result. The result of a read tool starts with the line server.DATA_LINE."""
    try:
        if isinstance(text, str) and text.startswith(server.DATA_LINE + "\n"):
            text = text[len(server.DATA_LINE) + 1:]
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None


def _kind(text: str) -> str:
    """What a non-JSON tool result is, without printing it."""
    for word in ("Refused", "Failed"):
        if isinstance(text, str) and text.startswith(word + ":"):
            return word.lower()
    return "text that is not JSON" + (" (cut because it is too long)" if "too long, cut here" in str(text) else "")


async def mcp_checks(url, key, cfg, send, seed_ids, rep: Report) -> None:
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {key}"},
                                  timeout=httpx2.Timeout(30, read=120)) as http:
        async with streamable_http_client(url, http_client=http) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                await _tool_checks(s, cfg, send, seed_ids, rep)


async def _tool_checks(s, cfg, send, seed_ids, rep: Report) -> None:
    async def call(tool, args):
        return (await s.call_tool(tool, args)).content[0].text

    tools = sorted(t.name for t in (await s.list_tools()).tools)
    # the tools the settings turn on (server.TOOL_HINTS names the setting of each)
    want = sorted(name for name, (setting, *_) in server.TOOL_HINTS.items() if setting is None or getattr(cfg, setting))
    rep.add("tools registered", tools == want, ", ".join(tools))

    text = await call("list_needs_you", {})
    listed = _json(text)
    first = None
    if not isinstance(listed, dict) or not isinstance(listed.get("items"), dict):
        rep.add("list_needs_you", False, "the result is not a JSON object with \"items\"")
    else:
        rep.add("list_needs_you starts with the line that says it is data", text.startswith(server.DATA_LINE + "\n"))
        if cfg.enable_cards:
            cards, other = listed.get("cards"), listed.get("waitingOther")
            ok = isinstance(cards, list) and isinstance(other, list) and not listed.get("errors")
            rep.add("list_needs_you, chats that wait for a person", ok,
                    f"{len(cards)} card(s), {len(other)} other waiting chat(s)" if ok else
                    "the chats could not be read; details in the server's errors.log")
        else:
            rep.add("list_needs_you returns no chats (enable_cards is off)",
                    "cards" not in listed and "waitingOther" not in listed)
        for n, bot in enumerate(cfg.bot_list, 1):
            items = listed["items"].get(bot)
            label = f"list_needs_you, bot {n} of {len(cfg.bot_list)}"
            if isinstance(items, list):
                words = sorted({str(i.get("status")) for i in items if isinstance(i, dict)})
                rep.add(label, True, f"{len(items)} open item(s)" + (f" ({', '.join(words)})" if words else ""))
                if first is None and items and isinstance(items[0], dict):
                    first = (bot, items[0].get("number"))
            else:
                err = items.get("error") if isinstance(items, dict) else None
                rep.add(label, False, str(err) if err else "no list came back for this bot")

    if first is None:
        rep.add("show_item", None, "no open item to show")
    else:
        text = await call("show_item", {"bot": first[0], "number": first[1]})
        shown = _json(text)
        ok = (isinstance(shown, dict) and isinstance(shown.get("item"), dict)
              and shown["item"].get("number") == first[1] and isinstance(shown.get("recentEvents"), list))
        rep.add("show_item", ok, (f"item {first[1]}, status {shown['item'].get('status')}, "
                                  f"{len(shown['recentEvents'])} recent event(s)") if ok else _kind(text))

    text = await call("show_item", {"bot": "not-a-configured-bot", "number": 1})
    rep.add("show_item refuses a bot that is not configured", _kind(text) == "refused")
    text = await call("ask_orchestrator", {"subject": "--type handoff", "body": "x"})
    rep.add("ask_orchestrator refuses a bad subject" if send else
            "ask_orchestrator refuses (a read-only run is started without an Orca terminal)", _kind(text) == "refused")

    if "orca_help" in tools:
        text = await call("orca_help", {"command": "status"})
        rep.add("orca_help returns a help text", text.startswith(server.DATA_LINE + "\n") and len(text) > len(server.DATA_LINE) + 10)
    if "orca_read" in tools:
        text = await call("orca_read", {"args": ["status", "--json"]})
        rep.add("orca_read runs a read (orca status)", text.startswith(server.DATA_LINE + "\n"), _kind(text)
                if not text.startswith(server.DATA_LINE) else "")
        text = await call("orca_read", {"args": ["chat", "rename", "--name=x"]})
        rep.add("orca_read refuses a write", _kind(text) == "refused")
        text = await call("orca_read", {"args": ["status", "--from=someone"]})
        rep.add("orca_read refuses a flag that names the sender", _kind(text) == "refused")

    text = await call("read_replies", {})
    read = _json(text)
    if not (isinstance(read, dict) and isinstance(read.get("questions"), list)):
        rep.add("read_replies", False, _kind(text))
    else:
        # A question whose inbox could not be read has a sentence instead of a list of replies.
        unchecked = sum(1 for q in read["questions"]
                        if not isinstance(q, dict) or str(q.get("replies")).startswith("could not check"))
        errors = read.get("errors") or []
        rep.add("read_replies", not unchecked and not errors,
                f"{len(read['questions'])} earlier question(s)"
                + (f"; the inbox could not be read for {unchecked} of them" if unchecked else "")
                + (f"; {len(errors)} inbox error(s), details in the server's errors.log" if errors else ""))

    for q in seed_ids:
        t0 = time.monotonic()
        text = await call("wait_reply", {"question_id": q})
        waited = _json(text)
        status = waited.get("status") if isinstance(waited, dict) else None
        rep.add("wait_reply for a seeded question", status in WAIT_OK,
                (f"status \"{status}\" after {time.monotonic() - t0:.1f} s" if isinstance(status, str)
                 else _kind(text)))

    if send:
        text = await call("ask_orchestrator", {
            "subject": "orca-duet MCP test",
            "body": "This is a test. Please do nothing except reply that it arrived."})
        asked = _json(text)
        ok = (isinstance(asked, dict) and asked.get("sent") is True and asked.get("status") == "accepted"
              and bool(asked.get("questionId")))
        rep.add("ask_orchestrator sends one test question", ok,
                f"question id {asked['questionId']}" if ok else
                (f"status {asked.get('status')!r}, sent={asked.get('sent')!r}, "
                 f"question id present: {bool(asked.get('questionId'))}" if isinstance(asked, dict) else _kind(text)))


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Developer check against a real Orca. Exit code 0 = all passed.")
    ap.add_argument("--config")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT,
                    help=f"test port on this computer (default {DEFAULT_PORT}); must be free")
    ap.add_argument("--send", action="store_true")
    ap.add_argument("--seed", metavar="MSG_ID@INBOX", action="append",
                    help="put an earlier question into the sent list before starting")
    ns = ap.parse_args()
    try:
        cfg = server.load_config(ns.config)
    except server.ConfigError as e:
        print(f"Config error: {e}", file=sys.stderr)
        return 2
    url = f"http://127.0.0.1:{ns.port}/mcp"
    if is_listening(ns.port):
        print(f"Port {ns.port} is already in use on this computer. Choose another one with --port.", file=sys.stderr)
        return 2
    state = tempfile.mkdtemp(prefix="orca-duet-live-")
    try:
        return _run(ns, cfg, url, state)
    finally:
        shutil.rmtree(state, ignore_errors=True)    # the temporary key and logs are not kept


def _run(ns, cfg, url: str, state: str) -> int:
    env = dict(os.environ, ORCA_DUET_STATE_DIR=state, ORCA_DUET_PORT=str(ns.port), ORCA_DUET_HOST="127.0.0.1",
               ORCA_DUET_AUTH_FAIL_LIMIT=AUTH_FAIL_LIMIT, PYTHONIOENCODING="utf-8")
    if ns.config:
        env["ORCA_DUET_CONFIG"] = ns.config
    if not ns.send:
        # Read-only run: do not pass any Orca identity (can then run from inside an agent session too).
        env = {k: v for k, v in env.items() if not k.upper().startswith("ORCA_") or k.startswith("ORCA_DUET_")}
    seeds = [x.split("@", 1) for x in (ns.seed or [])]
    if any(len(x) != 2 for x in seeds):
        print("--seed needs the form MSG_ID@INBOX (INBOX: term_... or run:run_...)", file=sys.stderr)
        return 2
    if seeds:
        (Path(state) / "sent.jsonl").write_text(
            "".join(json.dumps({"id": m, "handle": h, "at": "seed"}) + "\n" for m, h in seeds),
            encoding="utf-8", newline="\n")
    rep = Report()
    out_path = Path(state) / "server-output.txt"
    with out_path.open("w", encoding="utf-8") as out:
        proc = subprocess.Popen([sys.executable, str(HERE / "server.py")], env=env, stdout=out, stderr=subprocess.STDOUT)
        try:
            key_file = Path(state) / "key"
            for _ in range(120):
                if key_file.exists() and is_listening(ns.port) and http_status(url, {}) == 401:
                    break
                if proc.poll() is not None:
                    break
                time.sleep(0.5)
            else:
                proc.terminate()
            if proc.poll() is not None or not key_file.exists():
                proc.wait(timeout=10)
                out.flush()
                print("The server did not start. Its output:", file=sys.stderr)
                print(out_path.read_text(encoding="utf-8", errors="replace"), file=sys.stderr)
                return 2
            key = key_file.read_text(encoding="utf-8").strip()
            for name, headers, target, want in (
                    ("no key", {}, url, 401),
                    ("wrong key", {"Authorization": "Bearer " + "x" * 64}, url, 401),
                    ("key in the URL", {}, url + "?key=" + key, 401),
                    ("right key", {"Authorization": "Bearer " + key}, url, 200)):
                got = http_status(target, headers)
                rep.add(f"HTTP, {name}", got == want, f"{got} (expected {want})")
            try:
                asyncio.run(mcp_checks(url, key, cfg, ns.send, [m for m, _ in seeds], rep))
            except Exception as e:  # noqa: BLE001  (a broken connection must end as FAIL, not as a traceback)
                rep.add("MCP session", False, f"stopped with {type(e).__name__}")
            logs = "".join(p.read_text(encoding="utf-8", errors="replace") for p in Path(state).glob("*.log"))
            out.flush()
            logs += out_path.read_text(encoding="utf-8", errors="replace")
            rep.add("the key is not in the logs or the server's output", key not in logs)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
    if rep.failed:
        print(f"RESULT: FAIL ({rep.failed} of {rep.total} checks failed)")
        return 1
    print(f"RESULT: PASS ({rep.total} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
