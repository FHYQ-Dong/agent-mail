"""Distinguish MCP transport receipt from actual idle model wake in stock Codex."""
import argparse
import json
import os
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path


def fixture(folder):
    lock = threading.Lock()

    def write(**message):
        with lock:
            print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)

    def push():
        while not (folder / "trigger").exists():
            time.sleep(.03)
        marker = (folder / "marker").read_text()
        write(method="notifications/message", params={"level": "info", "data": marker})
        write(method="notifications/resources/updated", params={"uri": "agent-mail:///" + marker})
        write(method="notifications/claude/channel", params={"content": marker})
        write(method="notifications/tools/list_changed", params={})
        write(method="ping", params={}, id="after-notices")
        (folder / "sent").touch()

    for line in sys.stdin.buffer:
        packet = json.loads(line)
        if packet.get("id") == "after-notices" and "result" in packet:
            (folder / "pong").touch()
            continue
        method = packet.get("method")
        if method == "initialize":
            result = {"protocolVersion": packet["params"]["protocolVersion"],
                      "serverInfo": {"name": "probe", "version": "1"},
                      "capabilities": {"tools": {"listChanged": True}, "logging": {}, "resources": {},
                                       "experimental": {"claude/channel": {}}}}
        elif method == "notifications/initialized":
            threading.Thread(target=push, daemon=True).start()
            continue
        elif method == "tools/list":
            if (folder / "trigger").exists():
                (folder / "refresh").touch()
            result = {"tools": [{"name": "ping", "description": "Probe only", "inputSchema": {"type": "object"}}]}
        elif method == "resources/list":
            result = {"resources": []}
        elif method == "resources/templates/list":
            result = {"resourceTemplates": []}
        elif method == "ping":
            result = {}
        elif "id" in packet:
            write(id=packet["id"], error={"code": -32601, "message": "unsupported"})
            continue
        else:
            continue
        write(id=packet["id"], result=result)


def probe(codex, folder, duration):
    from board_probe import MockResponses, client

    events, requests = [], []
    marker = uuid.uuid4().hex
    (folder / "marker").write_text(marker)
    config = f"""
[mcp_servers.notifications]
command = {json.dumps(sys.executable)}
args = {json.dumps(["-I", str(Path(__file__).resolve()), "--fixture", str(folder)])}
required = true
"""
    flags = ["--disable", "plugins", "--enable", "multi_agent_v2", "--enable", "wake_on_agent_messages",
             "--enable", "mcp_tool_list_changed"]

    class Model(MockResponses):
        def observe(self, data):
            requests.append(json.loads(data)["input"])

    no_mail_env = {key: "" for key in os.environ if key.upper().startswith("AGENT_MAIL_")}
    with client(codex, None, flags=flags, handler=Model, events=events, extra_config=config,
                extra_env=no_mail_env) as (_, cwd, rpc):
        thread = rpc("thread/start", cwd=cwd, ephemeral=False)["thread"]
        if thread["modelProvider"] != "probe":
            raise RuntimeError("Expected loopback provider")
        tid = thread["id"]

        def turn():
            target = rpc("turn/start", threadId=tid, input=[{"type": "text", "text": "fixture"}])["turn"]["id"]
            while True:
                rpc("thread/loaded/list")
                for event in events:
                    if event["method"] == "turn/completed" and event["params"]["turn"]["id"] == target:
                        if event["params"]["turn"]["status"] != "completed":
                            raise RuntimeError("Mock turn failed")
                        return
                time.sleep(.05)

        turn()
        if not any(s["name"] == "notifications" and "ping" in s["tools"]
                   for s in rpc("mcpServerStatus/list", threadId=tid)["data"]):
            raise RuntimeError("Fixture not loaded")
        before = len(requests)
        (folder / "trigger").touch()
        until = time.monotonic() + 4
        while not (folder / "sent").exists():
            if time.monotonic() >= until:
                raise RuntimeError("No MCP notification sent")
            time.sleep(.05)
        time.sleep(duration)
        rpc("thread/loaded/list")
        print("sent=true", "pong=", (folder / "pong").exists(),
              "tool_refresh=", (folder / "refresh").exists(), "idle_seconds=", duration,
              "extra_requests=", len(requests) - before)
        turn()
        print("marker_in_model=", marker in json.dumps(requests), "marker_in_events=", marker in json.dumps(events))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--codex", default="codex")
    parser.add_argument("--duration", type=float, default=3)
    args = parser.parse_args()
    if args.fixture:
        fixture(args.fixture)
    else:
        if not 1 <= args.duration <= 12:
            parser.error("Use 1 to 12 seconds")
        with tempfile.TemporaryDirectory() as temp:
            probe(args.codex, Path(temp), args.duration)
