"""Start the real server on a test port and talk to it as an HTTP and MCP client (on this computer only).

- Uses a temporary folder for the key and log (your real state folder is not touched). The key is never printed.
- Uses your bot names from your config (--config, ORCA_DUET_CONFIG or ~/.config/orca-duet-mcp/config.toml).
- By default it only calls the read tools. With --send it really sends one question to the orchestrator
  (run it in an Orca terminal tab for that). With --seed MSG_ID@TERM_HANDLE it puts an earlier question
  into the sent list first, so read_replies / wait_reply can be checked without sending anything new.

Run: python check_live.py [--config PATH] [--send] [--seed MSG_ID@TERM_HANDLE]
"""
import argparse
import asyncio
import json
import os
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

PORT = 8792
URL = f"http://127.0.0.1:{PORT}/mcp"
INIT = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {},
    "clientInfo": {"name": "check", "version": "0"}}}).encode()


def http_status(url, headers):
    req = urllib.request.Request(url, data=INIT, method="POST", headers={
        "content-type": "application/json", "accept": "application/json, text/event-stream", **headers})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except urllib.error.URLError:
        return None  # not listening yet


async def mcp_calls(key, cfg, send, seed_ids=()):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    out = {}
    async with streamablehttp_client(URL, headers={"Authorization": f"Bearer {key}"}) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            out["tools"] = sorted(t.name for t in (await s.list_tools()).tools)
            res = await s.call_tool("list_needs_you", {})
            out["list_needs_you"] = res.content[0].text
            res = await s.call_tool("show_item", {"bot": cfg.orchestrator, "number": 1})
            out["show_item"] = res.content[0].text
            res = await s.call_tool("show_item", {"bot": "not-a-configured-bot", "number": 1})
            out["show_item_unknown_bot"] = res.content[0].text
            res = await s.call_tool("ask_orchestrator", {"subject": "--type handoff", "body": "x"})
            out["ask_refused"] = res.content[0].text
            res = await s.call_tool("read_replies", {})
            out["read_replies"] = res.content[0].text
            for q in seed_ids:
                t0 = time.monotonic()
                res = await s.call_tool("wait_reply", {"question_id": q})
                out.setdefault("wait_reply", []).append((q, round(time.monotonic() - t0, 1), res.content[0].text))
            if send:
                res = await s.call_tool("ask_orchestrator", {
                    "subject": "orca-duet MCP test",
                    "body": "This is a test. Please do nothing except reply that it arrived."})
                out["ask_orchestrator"] = res.content[0].text
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--send", action="store_true")
    ap.add_argument("--seed", metavar="MSG_ID@TERM_HANDLE", action="append",
                    help="put an earlier question into the sent list before starting")
    ns = ap.parse_args()
    cfg = server.load_config(ns.config)
    state = tempfile.mkdtemp(prefix="orca-duet-live-")
    env = dict(os.environ, ORCA_DUET_STATE_DIR=state, ORCA_DUET_PORT=str(PORT), PYTHONIOENCODING="utf-8")
    if ns.config:
        env["ORCA_DUET_CONFIG"] = ns.config
    if not ns.send:
        # Read-only run: do not pass any Orca identity (can then run from inside an agent session too).
        env = {k: v for k, v in env.items() if not k.upper().startswith("ORCA_") or k.startswith("ORCA_DUET_")}
    seeds = [x.split("@", 1) for x in (ns.seed or [])]
    if seeds:
        (Path(state) / "sent.jsonl").write_text(
            "".join(json.dumps({"id": m, "handle": h, "at": "seed"}) + "\n" for m, h in seeds),
            encoding="utf-8", newline="\n")
    proc = subprocess.Popen([sys.executable, str(HERE / "server.py")], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        key_file = Path(state) / "key"
        for _ in range(60):
            if key_file.exists() and http_status(URL, {}) == 401:
                break
            if proc.poll() is not None:
                print(proc.stdout.read().decode("utf-8", "replace"))
                raise SystemExit("server exited early")
            time.sleep(0.5)
        key = key_file.read_text(encoding="utf-8").strip()
        checks = {
            "no key": http_status(URL, {}),
            "wrong key": http_status(URL, {"Authorization": "Bearer " + "x" * 64}),
            "key in URL": http_status(URL + "?key=" + key, {}),
            "right key (initialize)": http_status(URL, {"Authorization": "Bearer " + key}),
        }
        for k, v in checks.items():
            print(f"[HTTP] {k}: {v}")
        out = asyncio.run(mcp_calls(key, cfg, ns.send, [m for m, _ in seeds]))
        print("[MCP] tools:", out["tools"])
        lst = json.loads(out["list_needs_you"])
        for bot, items in lst.items():
            if isinstance(items, list):
                print(f"[MCP] list_needs_you {bot}: {[(i['number'], i['status'], i['title']) for i in items]}")
            else:
                print(f"[MCP] list_needs_you {bot}: {items}")
        print("[MCP] show_item:", out["show_item"][:300])
        print("[MCP] show_item, unknown bot:", out["show_item_unknown_bot"])
        print("[MCP] ask_orchestrator refused:", out["ask_refused"])
        if ns.send:
            print("[MCP] ask_orchestrator:", out["ask_orchestrator"])
        print("[MCP] read_replies:", out["read_replies"])
        for q, sec, text in out.get("wait_reply", []):
            print(f"[MCP] wait_reply {q} ({sec} s):", text)
        print("[log]")
        print((Path(state) / "calls.log").read_text(encoding="utf-8"))
    finally:
        proc.terminate()
        proc.wait(timeout=10)


if __name__ == "__main__":
    main()
