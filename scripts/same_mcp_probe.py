"""Two Codex thread IDs sharing a single Rust stdio MCP. No relay or model required."""
import argparse
import json
import sqlite3
import subprocess
import tempfile
import threading
import uuid
from contextlib import closing
from pathlib import Path


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def run(exe, root):
    with subprocess.Popen([str(exe), "--data-dir", str(root), "mcp", "--role", "agent"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf8") as proc:
        timer = threading.Timer(30, proc.kill)
        timer.start()
        sequence = 0

        def rpc(method, params, notify=False):
            nonlocal sequence
            request = {"jsonrpc": "2.0", "method": method, "params": params}
            if not notify:
                sequence += 1
                request["id"] = sequence
            proc.stdin.write(json.dumps(request) + "\n")
            proc.stdin.flush()
            if notify:
                return
            response = json.loads(proc.stdout.readline())
            result = response.get("result")
            require(response.get("id") == sequence and result and not result.get("isError"), method)
            return result

        def tool(thread, name, **args):
            params = {"_meta": {"threadId": thread}, "name": name, "arguments": args}
            return rpc("tools/call", params)["structuredContent"]

        try:
            rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                               "clientInfo": {"name": "same-mcp-probe", "version": "1"}})
            rpc("notifications/initialized", {}, notify=True)
            a, b = str(uuid.uuid4()), str(uuid.uuid4())
            origin, target = (tool(t, "register_session", title="Same title")["mailbox_id"] for t in (a, b))
            require(origin != target, "thread ID collision")
            args = {"target": target, "request_id": "ask-1", "body": "fixture question"}
            mid = tool(a, "send_message", **args)["message_id"]
            repeated = tool(a, "send_message", **args)
            require(repeated["duplicate"] and repeated["message_id"] == mid, "deduplication")
            question = tool(b, "read_message", message_id=mid)["message"]
            require(question["body"] == args["body"] and question["sender"] == origin, "read question")
            rid = tool(b, "reply_message", message_id=mid, request_id="answer-1",
                       body="fixture answer")["message_id"]
            require(tool(b, "ack_message", message_id=mid)["acked"], "confirm question")
            answer = tool(a, "read_message", message_id=rid)["message"]
            require(answer["reply_to"] == mid and answer["sender"] == target
                    and answer["body"] == "fixture answer", "correlation")
            require(tool(a, "ack_message", message_id=rid)["acked"], "confirm answer")
            for t in (a, b):
                history = tool(t, "message_history")["messages"]
                require(len(history) == 2 and all(m["acked_at"] for m in history), "incomplete history")
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise
            finally:
                timer.cancel()
        require(proc.returncode == 0, "MCP exited with error")
    db = root / "agent-mail.sqlite3"
    require(not any(root.glob("*.device")), "unexpected device configuration")
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        require(dict(conn.execute("SELECT thread,id FROM sessions")) == {a: origin, b: target},
                "thread binding")
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "sync_out" in tables:
            require(not conn.execute("SELECT 1 FROM sync_out LIMIT 1").fetchone(), "relay outbox not empty")
    print("PASS single stdio MCP, 2 Codex thread IDs, same title, deduplication, reply, both acks, no relay")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="same-mcp-") as temp:
        run(args.exe.resolve(strict=True), Path(temp).resolve())
