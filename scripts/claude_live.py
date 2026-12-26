"""Loopback model fixtures. Interactive Claude startup can contact Anthropic."""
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
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from board_probe import client

from agent_mail.auto_mail import occupied
from agent_mail.local_store import Mailboxes


def has_channel(messages, mid):
    """Require a channel tag containing the ID, not a bare tool result with that ID."""
    for message in messages:
        if message.get("role") != "user":
            continue
        content = message.get("content", [])
        texts = [content] if isinstance(content, str) else [
            part["text"] for part in content if part.get("type") == "text"
        ]
        for text in texts:
            for tag in re.findall(r"<channel\b[^>]*>", text):
                if f'message_id="{mid}"' in tag and 'source="mail"' in tag:
                    return True
    return False


class Model(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        if self.path.partition("?")[0] != "/v1/messages":
            self.send_error(404)
            return
        payload = json.loads(self.rfile.read(int(self.headers["content-length"])))
        api = self.server
        api.requests += 1
        if api.requests > 8:
            self.send_error(400)
            return
        incoming = json.dumps(payload["messages"])
        if has_channel(payload["messages"], api.mid):
            api.channel = True
        if api.question in incoming:
            api.body_seen = True
        if (not api.calls or (api.interactive and not api.channel) or
                (api.calls[0][0] == "reply_message" and not api.body_seen)):
            block = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": "LOCAL-OK"}
            reason = "end_turn"
        else:
            tool, args = api.calls.pop(0)
            block = {"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex,
                     "name": "mcp__mail__" + tool, "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(args)}
            reason = "tool_use"
        msg = {"type": "message", "id": "msg_" + uuid.uuid4().hex, "role": "assistant", "model": payload["model"],
               "content": [], "usage": {"input_tokens": 1, "output_tokens": 1}, "stop_reason": None,
               "stop_sequence": None}
        frames = [
            {"type": "message_start", "message": msg},
            {"type": "content_block_start", "index": 0, "content_block": block},
            {"type": "content_block_delta", "index": 0, "delta": delta},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": reason, "stop_sequence": None},
             "usage": {"output_tokens": 1}},
            {"type": "message_stop"},
        ]
        data = "".join(f"event: {f['type']}\ndata: {json.dumps(f)}\n\n" for f in frames).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def codex_tools(proc, cwd, rpc):
    thread = rpc("thread/start", cwd=cwd, ephemeral=True)["thread"]
    if thread["modelProvider"] != "probe":
        raise RuntimeError("Not the local Codex fixture")
    tid = thread["id"]
    turn = rpc("turn/start", threadId=tid, input=[{"type": "text", "text": "mail fixture"}])["turn"]
    for line in proc.stdout:
        frame = json.loads(line)
        if frame.get("method") == "turn/completed" and frame["params"]["turn"]["id"] == turn["id"]:
            if frame["params"]["turn"]["status"] != "completed":
                raise RuntimeError("Codex local turn failed")
            break
    else:
        raise RuntimeError("Codex exited")

    def call(name, **args):
        r = rpc("mcpServer/tool/call", threadId=tid, server="lab_mailbox", tool=name, arguments=args)
        if r.get("isError"):
            raise RuntimeError("MCP failed: " + name)
        return r.get("structuredContent") or json.loads(r["content"][0]["text"])

    call("register_session", title="Codex live")
    return call


def encrypted_link(stack, workerd, source, target, dest):
    from agent_mail.sync.client import client as relay_client
    from agent_mail.sync.client import exchange
    from agent_mail.sync.crypto import Device
    from agent_mail.sync.replica import Replica

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from worker.probe import serve

    a, b = (Replica(store, Device.generate(), "lab") for store in (source, target))
    ca = a.card(source.search("Codex live")["sessions"][0]["mailbox_id"])
    cb = b.card(dest)
    a.pair(ca.box, cb, cb.fingerprint, "Claude live")
    b.pair(cb.box, ca, ca.fingerprint, "Codex live")
    users = {secrets.token_urlsafe(32): {"tenant": r.tenant, "device": r.device} for r in (a, b)}
    origin = stack.enter_context(serve(users, workerd))
    x, y = [stack.enter_context(relay_client(origin, token)) for token in users]

    def transfer(count, *, reverse=False):
        first, last = ((b, y), (a, x)) if reverse else ((a, x), (b, y))
        if exchange(*first)["sent"] != count or exchange(*last)["received"] != count:
            raise RuntimeError("Incomplete encrypted delivery")
    return transfer


def check_claude(api, exit_code):
    print(f"Claude exit={exit_code} requests={api.requests} channel={api.channel} "
          f"read_result={api.body_seen}", flush=True)
    if not api.requests:
        raise SystemExit(
            "INCOMPLETE: no local model request. Check CLI startup, trust, network and "
            "authentication diagnostics (including api.anthropic.com 403). Channel unverified."
        )
    if api.interactive and not api.channel:
        raise SystemExit("INCOMPLETE: local model reached but no matching Channel tag")
    if not api.body_seen:
        raise SystemExit("INCOMPLETE: local model did not receive the message body")
    if exit_code or api.calls:
        raise SystemExit("INCOMPLETE: Claude did not finish the local MCP conversation")


def exercise(api, root, db, interactive, workerd=None):
    sid = str(uuid.uuid4())
    recipient_db = root / "claude.db" if workerd else db
    store = Mailboxes(recipient_db)
    dest = store.register("claude-code:" + sid, "Claude live")["mailbox_id"]
    with ExitStack() as stack, client("codex", db, auto=True, watchdog_seconds=130 if interactive else 70) as codex:
        call = codex_tools(*codex)
        if workerd:
            transfer = encrypted_link(stack, workerd, Mailboxes(db), store, dest)
        api.question = "mail-" + uuid.uuid4().hex
        api.mid = call("send_message", target=dest, request_id="question", body=api.question)["message_id"]
        if workerd:
            if store.history("claude-code:" + sid)["messages"]:
                raise RuntimeError("Question bypassed relay")
            transfer(1)
        api.requests, api.interactive, api.channel, api.body_seen = 0, interactive, False, False
        api.calls = [
            ("read_message", {"message_id": api.mid}),
            ("reply_message", {"message_id": api.mid, "body": "fixture-reply", "request_id": "answer"}),
            ("ack_message", {"message_id": api.mid}),
        ]
        if not shutil.which("agent-mail-channel"):
            raise RuntimeError("Run uv sync --locked first")
        config = {"mcpServers": {"mail": {"command": shutil.which("agent-mail-channel"), "args": [str(recipient_db)]}}}
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("ANTHROPIC", "CLAUDE"))}
        env.update(CLAUDE_CONFIG_DIR=str(root / "profile"), ANTHROPIC_API_KEY="local-test-only",
                   ANTHROPIC_BASE_URL=f"http://127.0.0.1:{api.server_port}", ENABLE_TOOL_SEARCH="false",
                   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", NO_PROXY="127.0.0.1,localhost")
        command = ["claude", "--strict-mcp-config", "--session-id", sid, "--mcp-config", json.dumps(config),
                   "--tools", "", "--allowedTools", ",".join("mcp__mail__" + name for name, _ in api.calls)]
        if interactive:
            command.extend(["--dangerously-load-development-channels", "server:mail"])
            print("Interactive test. Do not sign in. Exit after LOCAL-OK. Timeout 90s.", flush=True)
        else:
            command.extend(["--bare", "-p", "--no-session-persistence", "--", "Run mail test"])
        try:
            result = subprocess.run(command, cwd=root, env=env, capture_output=not interactive, check=False,
                                    timeout=90 if interactive else 45)
        except subprocess.TimeoutExpired:
            check_claude(api, "timeout")
        else:
            check_claude(api, result.returncode)
        if workerd:
            if len(call("message_history")["messages"]) != 1:
                raise RuntimeError("Reply bypassed relay")
            transfer(2, reverse=True)
        question, answer = call("message_history")["messages"]
        if not (question["acked_at"] and answer["reply_to"] == api.mid and answer["peer_id"] == dest
                and answer["body"] == "fixture-reply"):
            raise RuntimeError("Reply correlation mismatch")
        call("read_message", message_id=answer["id"])
        call("ack_message", message_id=answer["id"])
        if not all(m["acked_at"] for m in call("message_history")["messages"]):
            raise RuntimeError("Missing acknowledgment")
        if workerd:
            transfer(1)
            if not all(m["acked_at"] for m in store.history("claude-code:" + sid)["messages"]):
                raise RuntimeError("Missing remote acknowledgment")
            print("PASS: 2 distinct device databases, 4 encrypted deliveries via workerd")
        print("PASS: Codex App Server -> Claude CLI -> Codex, both acknowledgments")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workerd", type=Path)
    parser.add_argument("--interactive", action="store_true")
    args = parser.parse_args()
    if args.interactive:
        print("Interactive Claude may contact api.anthropic.com even with a local model. "
              "The mock key cannot establish Channel eligibility.", flush=True)
    with tempfile.TemporaryDirectory() as temp, ThreadingHTTPServer(("127.0.0.1", 0), Model) as api:
        threading.Thread(target=api.serve_forever, daemon=True).start()
        root = Path(temp)
        db = root / "live.db"
        try:
            exercise(api, root, db, args.interactive, args.workerd)
        finally:
            api.shutdown()
            end = time.monotonic() + 12
            for owner in root.glob("*.runtime/owner"):
                while owner.exists() and occupied(owner) and time.monotonic() < end:
                    time.sleep(.2)


if __name__ == "__main__":
    main()
