"""Rust launcher + stock Codex App Server + Rust MCP with a local-only model."""
import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

from agent_mail.local_store import Mailboxes

sys.path.insert(0, str(Path(__file__).parent))
from board_probe import MockResponses, connect


def _until(check, stage, timeout=75):
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Timed out waiting for {stage}")
        time.sleep(.2)


def run(root, source, codex, *, target_dir=None, sender=None, sender_thread="fixture"):
    suffix = source.suffix
    exe = root / f"agent-mail{suffix}"
    alias = root / f"agent-mail-codex{suffix}"
    for target in (exe, alias):
        shutil.copy2(source, target)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(
        ("CODEX_", "OPENAI_", "AGENT_MAIL_", "ANTHROPIC_"))}
    env["CODEX_HOME"] = str(root)
    if os.name == "nt":
        env["APPDATA"] = str(root / "AppData")
    settings = root / "settings.json"
    settings.write_text(json.dumps({"chatgpt.cliExecutable": str(codex)}), encoding="utf8")
    db = (target_dir or root / "data") / "agent-mail.sqlite3"
    remote = sender is not None
    marker = secrets.token_hex(16)
    events, inputs, calls = [], [], []

    class Model(MockResponses):
        def do_POST(self):
            items = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["input"]
            inputs.append(items)
            response = {"id": "resp_" + uuid.uuid4().hex, "output": []}
            frames = [{"type": "response.created", "response": response}]
            hints = json.dumps([i for i in items if i["type"] == "agent_message"])
            match = re.search(r"read_message message_id=([a-f0-9-]{36})", hints)
            outputs = json.dumps([i for i in items if i["type"] == "function_call_output"])
            if match and marker not in hints and len(calls) < 3 and (not calls or marker in outputs):
                name = ["read_message", "reply_message", "ack_message"][len(calls)]
                args = {"message_id": match.group(1)}
                if name == "reply_message":
                    args.update(body="reply-" + marker, request_id="reply")
                calls.append(name)
                item = {"type": "function_call", "call_id": "call_" + name, "id": "fc_" + name,
                        "name": name, "namespace": "mcp__session_mail", "arguments": json.dumps(args)}
                frames.append({"type": "response.output_item.done", "item": item})
            frames.append({"type": "response.completed", "response": {**response, "status": "completed"}})
            body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in frames).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def cmd(*args):
        subprocess.run([str(exe), "--data-dir", str(db.parent), *args], cwd=root, env=env, timeout=15, check=True,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)

    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as http:
        threading.Thread(target=http.serve_forever, daemon=True).start()
        config = root / "config.toml"
        config.write_text(f'''model_provider = "probe"
model = "gpt-5.4"
[model_providers.probe]
name = "probe"
base_url = "http://127.0.0.1:{http.server_port}/v1"
wire_api = "responses"
''', encoding="utf8")
        cmd("setup", "codex", "--wake", "--settings", str(settings), "--apply", "--budget", "1")
        launcher = json.loads((root / "agent-mail-launcher.json").read_text(encoding="utf8"))
        if Path(launcher["DB"]).resolve() != db.resolve():
            raise RuntimeError("Incorrect launcher database path")
        with config.open("a", encoding="utf8") as f:
            for name in ("read_message", "reply_message", "ack_message"):
                f.write(f'\n[mcp_servers.session_mail.tools.{name}]\napproval_mode = "approve"\n')
        with subprocess.Popen([str(alias), "app-server"], cwd=root, env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
            timer = threading.Timer(300 if remote else 60, process.kill)
            timer.start()
            try:
                rpc = connect(process, events)
                thread = rpc("thread/start", cwd=str(root), ephemeral=False)["thread"]
                if thread["modelProvider"] != "probe":
                    raise RuntimeError("Local-only probe provider required")
                tid = thread["id"]
                rpc("turn/start", threadId=tid, input=[{"type": "text", "text": "initialize"}])

                def turns():
                    rpc("thread/loaded/list")
                    return sum(e["method"] == "turn/completed" for e in events)

                def wait(count):
                    deadline = time.monotonic() + 20
                    while turns() < count:
                        if time.monotonic() > deadline:
                            with Mailboxes(db).reader() as conn:
                                stats = tuple(conn.execute("SELECT count(*),count(accepted_at) FROM wakeups").fetchone())
                            activity = [(e["method"], e["params"].get("status"),
                                         e["params"].get("turn", {}).get("status")) for e in events
                                        if e["method"] in ("thread/status/changed", "turn/started", "turn/completed")]
                            raise RuntimeError(f"Turn {count} timeout, calls={calls}, leases={stats}, "
                                               f"model calls={len(inputs)}, activity={activity}")
                        time.sleep(.1)

                wait(1)
                store = Mailboxes(db)
                tool = rpc("mcpServer/tool/call", threadId=tid, server="session_mail",
                           tool="register_session", arguments={"title": "receiver"})
                box = (tool.get("structuredContent") or json.loads(tool["content"][0]["text"]))["mailbox_id"]
                if remote:
                    origin = sender.box

                    def linked():
                        # The Linux sender's private database never leaves its container.
                        if not any(s["mailbox_id"] == box for s in sender.tool("list_sessions")["sessions"]):
                            return False
                        with store.reader() as conn:
                            return conn.execute("SELECT 1 FROM sync_links WHERE local=? AND remote=? "
                                                "AND enabled=1", (box, origin)).fetchone()

                    _until(linked, "bidirectional directory links")
                else:
                    sender = store
                    origin = store.register(sender_thread, "sender")["mailbox_id"]
                started = time.monotonic()
                if remote:
                    mid = sender.tool("send_message", target=box, body=marker,
                                      request_id="wake-" + marker)["message_id"]
                else:
                    mid = sender.send(sender_thread, marker, "wake-" + marker, target=box)["message_id"]

                def delivered():
                    with store.reader() as conn:
                        return conn.execute("SELECT 1 FROM messages WHERE id=? AND recipient=? AND sender=? "
                                            "AND body=?", (mid, box, origin, marker)).fetchone()

                _until(delivered, "target inbox")
                received = time.monotonic()
                time.sleep(1.2)
                assert turns() == 1
                cmd("wake", "allow", box)
                allowed = time.monotonic()
                wait(2)
                assert calls == ["read_message", "reply_message", "ack_message"]

                def answered():
                    if remote:
                        messages = sender.tool("message_history")["messages"]
                        receipt = any(m["id"] == mid and m["acked_at"] and m["fetched_at"]
                                      and m["recipient"] == box for m in messages)
                        return receipt and any(m["reply_to"] == mid and m["body"] == "reply-" + marker
                                               and m["sender"] == box and m["recipient"] == origin
                                               for m in messages)
                    with sender.reader() as conn:
                        return conn.execute(
                            "SELECT 1 FROM messages m JOIN messages r ON r.reply_to=m.id WHERE m.id=? "
                            "AND m.acked_at IS NOT NULL AND m.fetched_at IS NOT NULL "
                            "AND r.sender=m.recipient AND r.recipient=m.sender AND r.body=?",
                            (mid, "reply-" + marker),
                        ).fetchone()

                _until(answered, "sender receipt and correlated reply")
                returned = time.monotonic()
                with store.reader() as conn:
                    assert conn.execute("SELECT accepted_at FROM wakeups WHERE message_id=?", (mid,)).fetchone()[0]
                    assert conn.execute("SELECT 1 FROM messages WHERE id=? AND fetched_at IS NOT NULL "
                                        "AND acked_at IS NOT NULL", (mid,)).fetchone()
                trace = rpc("thread/read", threadId=tid, includeTurns=True)["thread"]["turns"]
                users = [item for t in trace for item in t["items"] if item["type"] == "userMessage"]
                assert len(users) == 1 and len(trace) == 2
                if remote:
                    cmd("wake", "deny", box)
                    return {"turns": len(trace), "user_inputs": len(users), "tool_calls": calls,
                            "delivery_ms": round((received - started) * 1000),
                            "wake_to_reply_ms": round((returned - allowed) * 1000),
                            "latency_ms": round((returned - started) * 1000)}
                store.send("fixture", "budget check", "two", target=box)
                time.sleep(1.2)
                assert turns() == 2
                cmd("wake", "deny", box)
                print("PASS Rust setup, MCP registration, denied/idle wake, one user input, two turns,"
                      " acceptance, read, reply, ack and process budget")
            finally:
                process.stdin.close()
                try:
                    process.wait(timeout=9)
                except subprocess.TimeoutExpired:
                    process.kill()
                    raise
                finally:
                    timer.cancel()
                    http.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--codex", type=Path, default=shutil.which("codex.exe" if os.name == "nt" else "codex"))
    options = parser.parse_args()
    if not options.codex:
        parser.error("Supply --codex")
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory).resolve(), options.exe.resolve(), options.codex.resolve())
