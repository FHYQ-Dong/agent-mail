"""Two real local harnesses, two device stores and one loopback workerd relay."""
import argparse
import io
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
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx
from claude_live import Model, has_channel
from dsh_live import Mock, verify

from agent_mail.auto_mail import occupied
from agent_mail.delivery import WakeLeases
from agent_mail.local_store import Mailboxes
from agent_mail.sync import directory
from agent_mail.sync.client import client, exchange
from agent_mail.sync.crypto import Device, raw
from agent_mail.sync.replica import Replica

ROOT = Path(__file__).resolve().parents[1]


def isolated_environment():
    keys = {"PATH", "PATHEXT", "WINDIR", "SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "TEMP", "TMP",
            "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "USERPROFILE",
            "HOME", "HOMEDRIVE", "HOMEPATH", "USERNAME", "COMPUTERNAME", "NUMBER_OF_PROCESSORS",
            "PROCESSOR_ARCHITECTURE", "LANG", "LC_ALL", "SCOOP"}
    env = {key: val for key, val in os.environ.items() if key.upper() in keys}
    env.update(NO_PROXY="127.0.0.1,localhost", HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1")
    return env


def executable(name):
    path = shutil.which(name)
    if not path:
        raise RuntimeError("Missing executable: " + name)
    return path


def tool_result(payload):
    """Consume the actual MCP result in the Claude request, not a prefilled message id."""
    last = payload["messages"][-1]
    verify(last["role"] == "user" and isinstance(last["content"], list), "Expected a tool result")
    found = [item for item in last["content"] if item.get("type") == "tool_result"]
    verify(len(found) == 1 and not found[0].get("is_error"), "Claude reported an MCP error")
    content = found[0]["content"]
    if isinstance(content, list):
        chunks = [part["text"] for part in content if part.get("type") == "text"]
        verify(len(chunks) == 1, "Expected one text tool result")
        content = chunks[0]
    return json.loads(content)


class InspectRequest:
    """Let the original loopback SSE fixtures emit their normal protocol frames."""

    def do_POST(self):
        body = self.rfile.read(int(self.headers["content-length"]))
        source = self.rfile
        self.rfile = io.BytesIO(body)
        try:
            self.prepare(json.loads(body))
            super().do_POST()
        except (ValueError, IndexError, KeyError, TypeError, RuntimeError, OSError,
                subprocess.SubprocessError, httpx.HTTPError) as error:
            self.server.errors.append(error)
            self.send_error(400)
        finally:
            self.rfile = source


class ClaudeModel(InspectRequest, Model):
    def prepare(self, payload):
        api = self.server
        if self.path.partition("?")[0] != "/v1/messages":
            return
        verify(not api.errors, "Earlier request failed")
        verify(not has_channel(payload["messages"], api.mid), "Unexpected interactive Channel")
        step = api.requests
        if step == 0:
            api.calls = [("list_sessions", {"query": api.tag})]
        elif step == 1:
            selected, = tool_result(payload)["sessions"]
            verify(api.tag in selected["tags"], "Wrong remote mailbox")
            api.calls = [("send_message", {"target": selected["mailbox_id"], "request_id": "question",
                                           "body": api.question})]
        elif step == 2:
            sent = tool_result(payload)
            verify(not sent["duplicate"], "Unexpected duplicate")
            api.mid = sent["message_id"]
            api.resume_dsh(api.mid)
            api.calls = [("inbox", {})]
        elif step == 3:
            answer, = tool_result(payload)["messages"]
            verify(answer["body"] == api.expected_answer and answer["reply_to"] == api.mid, "Wrong answer")
            api.answer = answer["id"]
            api.calls = [("ack_message", {"message_id": api.answer})]
        elif step == 4:
            tool_result(payload)
            api.calls = []
        else:
            raise RuntimeError("Claude exceeded the five-request fixture")
        api.operations.extend(tool for tool, _ in api.calls)


def notice_id(messages):
    visible = [m["content"] for m in messages if m["role"] == "user"]
    ids = re.findall(r"Agent Mail: use agent_mail read_message with message_id=([a-f0-9-]{36})\b",
                     json.dumps(visible))
    if not ids:
        return None
    verify(len(ids) == 1 and str(uuid.UUID(ids[0])) == ids[0], "Ambiguous DSH notification")
    return ids[0]


def answer_from_read(messages):
    results = [m for m in messages if m["role"] == "tool"]
    verify(len(results) == 1, "Expected one DSH read result")
    challenge = re.search(r"PRIVATE-([a-f0-9]{24}) (\d{4}) \+ (\d{4})", json.dumps(results[0]["content"]))
    verify(challenge is not None, "Missing arithmetic challenge in read result")
    nonce, x, y = challenge.groups()
    return f"DSH-ANSWER-{nonce} {int(x) + int(y)}"


class DshModel(InspectRequest, Mock):
    def notification_id(self, messages):
        mid = notice_id(messages)
        verify(mid and mid == self.server.expected, "Unexpected or missing notification")
        return mid

    def reply_body(self, messages):
        return answer_from_read(messages)

    def prepare(self, payload):
        api = self.server
        if self.path != "/v1/chat/completions":
            return
        verify(not api.errors, "Earlier DSH request failed")
        messages = payload["messages"]
        text = json.dumps(messages)
        if notice_id(messages):
            self.notification_id(messages)
            results = [m for m in messages if m["role"] == "tool"]
            if results:
                verify(api.question in json.dumps(results[0]), "Model did not read the real question")
            else:
                verify(api.question not in text, "Plaintext leaked in DSH notification")
                api.notices += 1
        elif "DSH-RESUME" in text:
            verify(not api.dispatched, "Unexpected extra resume request")
            api.dispatched = True
            # Mock uses this value only to observe the wake lease while DSH is busy.
            api.mid = api.expected
            api.deliver()
            print("PASS encrypted question present during real DSH turn 2", flush=True)


def relay(stack, workerd, claude, dsh, a, b, tag, question, watch, ct, dt):
    sys.path.insert(0, str(ROOT))
    from worker.probe import serve

    left = Replica(claude, Device.generate(), "test")
    right = Replica(dsh, Device.generate(), "test")
    for local, remote, box in [(left, right, a), (right, left, b)]:
        card = remote.device_card
        directory.pair(local, card, card.fingerprint, [box])
    users = {secrets.token_urlsafe(32): {"tenant": r.tenant, "device": r.device} for r in (left, right)}
    origin = stack.enter_context(serve(users, workerd))
    x, y = [stack.enter_context(client(origin, token)) for token in users]

    def transfer(source, sender, target, receiver, count):
        outgoing = source.pending()
        verify(len(outgoing) == count, "Wrong encrypted batch size")
        verify(exchange(source, sender) == {"sent": count, "received": 0, "duplicates": 0, "rejected": 0},
               "Unexpected outgoing exchange")
        envelopes = receiver.get("/v1/messages").raise_for_status().json()["messages"]
        verify(len(envelopes) == count, "Unexpected relay queue")
        for item in envelopes:
            verify(all(s.encode() not in raw(item["packet"]) for s in (tag, question, "DSH-ANSWER", a, b)),
                   "Plaintext in relay packet")
        verify(exchange(target, receiver) == {"sent": 0, "received": count, "duplicates": 0, "rejected": 0},
               "Unexpected incoming exchange")

    for replica in (left, right):
        frame, = replica.pending()
        verify(tag.encode() not in raw(frame["packet"]), "Plaintext tag")
    if watch:
        from device_live import online, wait_for

        for replica, token in zip((left, right), users, strict=True):
            stack.enter_context(online(replica, origin, token))
        wait_for(lambda: claude.search(tag)["sessions"] and dsh.search("Claude fixture")["sessions"],
                 "two-way encrypted directory discovery")

        def received_question():
            wait_for(lambda: dsh.history(dt)["messages"], "question in DSH mailbox")

        def received_reply():
            def ready():
                messages = claude.history(ct)["messages"]
                return len(messages) == 2 and messages[0]["acked_at"]

            wait_for(ready, "DSH answer and encrypted receipt")

        def received_ack():
            wait_for(lambda: dsh.history(dt)["messages"][1]["acked_at"], "final encrypted receipt")

        return received_question, received_reply, received_ack
    verify(exchange(left, x)["sent"] == 1, "Missing directory")
    stats = exchange(right, y)
    verify(stats["sent"] == stats["received"] == 1 and exchange(left, x)["received"] == 1, "Directory error")
    verify(claude.search(tag)["sessions"][0]["mailbox_id"] == b, "Encrypted discovery failed")
    print("PASS 2 encrypted directory snapshots via local workerd", flush=True)
    def send():
        transfer(left, x, right, y, 1)

    return send, lambda: transfer(right, y, left, x, 2), send


def run_dsh(root, api):
    overlay = root / "local.yml"
    overlay.write_text(f"""- id: llm-pi-ai
  config:
    providers:
      probe-local:
        apiKeyEnv: AGENT_TEST_KEY
        api: openai-completions
        baseURL: http://127.0.0.1:{api.server_port}/v1
        models:
          - id: mock
- id: agent-default-model
  config:
    provider: probe-local
    model: mock
""", encoding="utf8")
    env = isolated_environment()
    env.update(DSH_HOME=str(root / "isolated"), DSH_TELEMETRY_MODE="DISABLED",
               DSH_TELEMETRY_OTLP_URL=f"http://127.0.0.1:{api.server_port}/telemetry", AGENT_TEST_KEY="fixture")
    command = [executable("dsh"), "headless", "--patch", str(overlay)]
    proc = subprocess.run([*command, "--json", "DSH-START"], cwd=root, env=env, capture_output=True,
                          check=True, timeout=35)
    sid = json.loads(proc.stdout.splitlines()[0])["sessionId"]
    verify(any("DSH-START" in str(r["messages"]) for r in api.requests),
           f"DSH initial marker missing in {len(api.requests)} model requests")
    print(f"PASS DSH startup marker seen, {len(api.requests)} loopback requests", flush=True)
    env.update(AGENT_MAIL_DATABASE=str(api.store.path), AGENT_MAIL_DSH_SESSION=sid, AGENT_MAIL_DSH_MAX_WAKES="1")
    patch = ROOT / "plugins/deepseek/cordis.patch.yml"

    def resume():
        child = subprocess.run([*command, "--patch", str(patch), "--json", "--session-id", sid, "DSH-RESUME"],
                               cwd=root, env=env, capture_output=True, timeout=35, check=False)
        if api.errors:
            raise api.errors[0]
        verify(child.returncode == 0, f"DSH exited {child.returncode}")
        records = [json.loads(line) for line in child.stdout.splitlines()]
        turns = [(e["turn"], e["phase"]) for e in records if e.get("phase") in ("turn_start", "turn_end")]
        verify(turns == [(2, "turn_start"), (2, "turn_end"), (3, "turn_start"), (3, "turn_end")],
               f"Unexpected DSH turns {turns}")
        verify(api.busy and api.notices == 1 and api.steps == [(0, False), (1, True), (2, True), (3, True)],
               "Missing DSH notification or tools")
        with api.store.reader() as db:
            lease = db.execute("SELECT attempts,accepted_at FROM wakeups WHERE message_id=?", (api.expected,)).fetchone()
            verify(lease and lease[0] == 1 and lease[1], "Expected exactly one accepted DSH notification")
        print("PASS DSH turn 2 completed, notification triggered turn 3, read/reply/ack", flush=True)

    return "deepseek:" + sid, resume


def run_claude(root, api, sid, database):
    config = {"mcpServers": {"mail": {"command": executable("agent-mail-channel"), "args": [str(database)]}}}
    env = isolated_environment()
    env.update(CLAUDE_CONFIG_DIR=str(root / "profile"), ANTHROPIC_API_KEY="local-test-only",
               ANTHROPIC_BASE_URL=f"http://127.0.0.1:{api.server_port}", ENABLE_TOOL_SEARCH="false",
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
    tools = ["list_sessions", "send_message", "inbox", "ack_message"]
    cmd = [executable("claude"), "--strict-mcp-config", "--session-id", sid, "--mcp-config", json.dumps(config),
           "--tools", "", "--allowedTools", ",".join("mcp__mail__" + name for name in tools),
           "--bare", "-p", "--no-session-persistence", "--", "Run local Agent Mail test"]
    child = subprocess.run(cmd, cwd=root, env=env, capture_output=True, timeout=70, check=False)
    if api.errors:
        raise api.errors[0]
    verify(child.returncode == 0 and api.requests == 5 and api.operations == tools and not api.channel,
           f"Claude exited {child.returncode} after {api.requests} requests")
    print("PASS real Claude CLI list_sessions/send_message/inbox/ack_message, 5 requests, no Channel")


def exercise(root, workerd, watch):
    with ExitStack() as stack:
        ca = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), ClaudeModel))
        da = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), DshModel))
        for api in (ca, da):
            api.errors = []
            threading.Thread(target=api.serve_forever, daemon=True).start()
            stack.callback(api.shutdown)
        ca.tag = "dsh-" + secrets.token_hex(8)
        nonce = secrets.token_hex(12)
        x, y = (1000 + secrets.randbelow(9000) for _ in range(2))
        ca.question = da.question = f"PRIVATE-{nonce} {x} + {y}"
        ca.expected_answer = f"DSH-ANSWER-{nonce} {x + y}"
        ca.interactive = ca.channel = ca.body_seen = False
        ca.requests, ca.mid, ca.operations = 0, "", []
        da.requests, da.steps, da.notices, da.dispatched, da.busy = [], [], 0, False, False
        da.store = dsh = Mailboxes(root / "dsh.db")
        WakeLeases(dsh)
        claude = Mailboxes(root / "claude.db")
        sid = str(uuid.uuid4())
        ct = "claude-code:" + sid
        dt, resume = run_dsh(root, da)
        a = claude.register(ct, "Claude fixture")["mailbox_id"]
        b = dsh.register(dt, "DSH fixture", tags=[ca.tag])["mailbox_id"]
        send, reply, acknowledge = relay(stack, workerd, claude, dsh, a, b, ca.tag, ca.question, watch, ct, dt)
        da.deliver = send

        def dispatch(mid):
            if not watch:
                verify(not dsh.history(dt)["messages"], "Question bypassed workerd")
            da.expected = mid
            resume()
            if not watch:
                verify(len(claude.history(ct)["messages"]) == 1, "Reply bypassed workerd")
            reply()
            inbox = claude.history(ct)["messages"]
            verify(inbox[0]["acked_at"] and inbox[1]["fetched_at"] is None, "Unexpected Claude state")

        ca.resume_dsh = dispatch
        run_claude(root, ca, sid, claude.path)
        if not watch:
            verify(dsh.history(dt)["messages"][1]["acked_at"] is None, "Receipt bypassed workerd")
        acknowledge()
        for store, thread in [(claude, ct), (dsh, dt)]:
            request, answer = store.history(thread)["messages"]
            verify(request["id"] == ca.mid and answer["reply_to"] == ca.mid and answer["id"] == ca.answer
                   and request["acked_at"] and answer["acked_at"], "Correlation or receipt mismatch")
            with store.reader() as db:
                rows = db.execute("SELECT kind,sent FROM sync_out ORDER BY kind").fetchall()
                verify([tuple(row) for row in rows] == [("ack", 1), ("message", 1)], "Wrong encryption outbox")
                verify(not db.execute("SELECT 1 FROM sync_rejected").fetchone(), "Rejected packet")
                verify(not db.execute("SELECT 1 FROM sync_deferred").fetchone(), "Deferred packet")
        print("PASS 4 encrypted mail/receipt deliveries, 2 correlated local histories and both acknowledgments")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workerd", type=Path, required=True)
    parser.add_argument("--watch", action="store_true", help="Run both normal sync loops instead of manual transfers")
    args = parser.parse_args()
    temp = tempfile.TemporaryDirectory(prefix="agent-mail-dsh-claude-")
    root = Path(temp.name)
    try:
        exercise(root, args.workerd.resolve(strict=True), args.watch)
    finally:
        end = time.monotonic() + 15
        for owner in root.glob("*.runtime/owner"):
            while owner.exists() and occupied(owner) and time.monotonic() < end:
                time.sleep(.15)
        # On Windows a departing service can release its lock before its current directory.
        deadline = time.monotonic() + 5
        while True:
            try:
                temp.cleanup()
                break
            except PermissionError as error:
                if getattr(error, "winerror", None) not in (5, 32) or time.monotonic() >= deadline:
                    raise
                time.sleep(.15)


if __name__ == "__main__":
    main()
