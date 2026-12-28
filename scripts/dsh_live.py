"""Exercise a real isolated DSH headless profile using an offline streaming model."""

import argparse
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agent_mail.auto_mail import occupied
from agent_mail.local_store import Mailboxes


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def notification_id(self, messages):
        return self.server.mid

    def reply_body(self, messages):
        return "DSH-ANSWER"

    def do_POST(self):
        body = self.rfile.read(int(self.headers["content-length"]))
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        req = json.loads(body)
        self.server.requests.append(req)
        if len(self.server.requests) > 12:
            self.send_error(400)
            return
        if "DSH-RESUME" in str(req["messages"]) and "Agent Mail: use" not in str(req["messages"]):
            # Keep turn 2 active until the incoming message has actually been dispatched.
            end = time.monotonic() + 12
            while time.monotonic() < end:
                with self.server.store.reader() as conn:
                    rows = conn.execute(
                        "SELECT accepted_at FROM wakeups WHERE message_id=?", (self.server.mid,)
                    ).fetchone()
                if rows and rows[0]:
                    self.server.busy = True
                    break
                time.sleep(0.05)
        events = [({"role": "assistant", "content": "DSH-OK"}, None), ({}, "stop")]
        if "Agent Mail: use" in str(req["messages"]):
            n = len([m for m in req["messages"] if m["role"] == "tool"])
            if n < 3:
                operation = ["read_message", "reply_message", "ack_message"][n]
                args = {"message_id": self.notification_id(req["messages"])}
                if n == 1:
                    args.update(body=self.reply_body(req["messages"]), request_id="test-answer")
                call = {
                    "index": 0,
                    "id": f"call_{n}",
                    "type": "function",
                    "function": {
                        "name": "agent_mail",
                        "arguments": json.dumps({"operation": operation, "arguments_json": json.dumps(args)}),
                    },
                }
                events = [({"role": "assistant", "tool_calls": [call]}, None), ({}, "tool_calls")]
            if n > 3:
                raise RuntimeError("Unexpected extra tool call")
            self.server.steps.append((n, "PRIVATE" in str(req["messages"])))
        chunks = []
        for delta, finish in events:
            data = {
                "id": "chatcmpl-probe",
                "created": 123,
                "object": "chat.completion.chunk",
                "model": "mock",
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
            }
            chunks.append("data: " + json.dumps(data) + "\n\n")
        raw = ("".join(chunks) + "data: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class Peer:
    """Drive the real Claude adapter without a logged-in Claude process."""

    def __init__(self, db, env, native=None):
        self.p = subprocess.Popen(
            ([str(native), "--data-dir", str(db.parent), "channel"] if native else
             [sys.executable, "-I", "-m", "agent_mail.adapters.channel", str(db)]),
            env=dict(env, CLAUDE_CODE_SESSION_ID="test"),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        self.frames = queue.Queue()
        self.reader = threading.Thread(target=self.collect, daemon=True)
        self.reader.start()

    def collect(self):
        for line in self.p.stdout:
            self.frames.put(json.loads(line))

    def send(self, method, params, req_id=None):
        frame = {"jsonrpc": "2.0", "method": method, "params": params}
        if req_id:
            frame["id"] = req_id
        self.p.stdin.write((json.dumps(frame) + "\n").encode())
        self.p.stdin.flush()

    def call(self, name, **kw):
        self.send("tools/call", {"name": name, "arguments": kw}, 2)
        result = self.frames.get(timeout=10)["result"]
        if result.get("isError"):
            raise RuntimeError("Claude adapter rejected " + name)
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=12)
        self.reader.join(timeout=2)
        self.p.stdout.close()


def verify(condition, problem):
    if not condition:
        raise RuntimeError(problem)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-profile", type=Path, help="Test a permanent profile layer with the Rust binary")
    options = parser.parse_args()
    native = options.native_profile.resolve(strict=True) if options.native_profile else None
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Mock) as api:
        api.requests = []
        threading.Thread(target=api.serve_forever, daemon=True).start()
        root = Path(tmp)
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.upper().startswith(("DSH", "DEEPSEEK", "OPENAI", "ANTHROPIC", "CLAUDE", "AGENT_MAIL"))
        }
        env.update(
            DSH_HOME=str(root / "isolated"),
            DSH_TELEMETRY_MODE="DISABLED",
            DSH_TELEMETRY_OTLP_URL=f"http://127.0.0.1:{api.server_port}/telemetry",
            AGENT_TEST_KEY="local-probe",
            NO_PROXY="localhost,127.0.0.1",
        )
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
""")
        exe = shutil.which("dsh")
        if not exe:
            raise RuntimeError("DSH CLI is required")
        command = [exe, "headless", "--patch", str(overlay)]
        db = root / ("agent-mail.sqlite3" if native else "mail.db")
        api.store = store = Mailboxes(db)
        api.busy = False
        api.steps = []
        peer = Peer(db, env, native)
        try:
            peer.send(
                "initialize",
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
                1,
            )
            hello = peer.frames.get(timeout=20)["result"]
            verify("claude/channel" in hello["capabilities"]["experimental"], "Channel handshake failed")
            peer.send("notifications/initialized", {})
            p = subprocess.run(
                [*command, "--json", "DSH-START"],
                env=env,
                cwd=root,
                capture_output=True,
                timeout=40,
                check=True,
            )
            sid = json.loads(p.stdout.splitlines()[0])["sessionId"]
            target = store.register("deepseek:" + sid, "dsh")["mailbox_id"]
            req = {"body": "PRIVATE", "request_id": "one", "target": target}
            api.mid = peer.call("send_message", **req)["message_id"]
            verify(peer.call("send_message", **req)["duplicate"], "Duplicate message was not detected")
            verify(
                store.history("deepseek:" + sid)["messages"][0]["fetched_at"] is None, "Unexpected early read"
            )
            print("Offline delivery queued, resuming DSH", flush=True)
            patch = Path(__file__).resolve().parents[1] / "plugins/deepseek/cordis.patch.yml"
            if native:
                # The real app created this disposable profile on first launch.
                profile = root / "isolated/profiles/headless/cordis.patch.yml"
                entry = {"id": "agent-mail", "name": patch.with_name("index.mjs").as_posix(),
                         "config": {"session": sid, "database": str(db), "binary": str(native), "maxWakes": 1}}
                profile.write_text(overlay.read_text(encoding="utf8") + "- insert: " + json.dumps([entry]) + "\n",
                                   encoding="utf8")
                resume = [exe, "headless"]
            else:
                env.update(AGENT_MAIL_DATABASE=str(db), AGENT_MAIL_DSH_SESSION=sid, AGENT_MAIL_DSH_MAX_WAKES="1")
                resume = [*command, "--patch", str(patch)]
            p = subprocess.run(
                [*resume, "--json", "--session-id", sid, "DSH-RESUME"],
                env=env,
                cwd=root,
                capture_output=True,
                timeout=45,
                check=True,
            )
            records = [json.loads(line) for line in p.stdout.splitlines()]
            turns = [(v["turn"], v["phase"]) for v in records if v.get("phase") in ("turn_start", "turn_end")]
            verify(
                turns == [(2, "turn_start"), (2, "turn_end"), (3, "turn_start"), (3, "turn_end")],
                f"Unexpected turn boundaries {turns}",
            )
            verify(
                api.busy and api.steps == [(0, False), (1, True), (2, True), (3, True)],
                f"Unexpected steps {api.steps}",
            )
            event = peer.frames.get(timeout=10)
            verify(
                event["method"] == "notifications/claude/channel" and "DSH-ANSWER" not in str(event),
                "Invalid Channel notification",
            )
            answer = peer.call("read_message", **event["params"]["meta"])["message"]
            verify(answer["body"] == "DSH-ANSWER" and answer["reply_to"] == api.mid, "Wrong reply")
            peer.call("ack_message", **event["params"]["meta"])
            history = store.history("deepseek:" + sid)["messages"]
            verify(len(history) == 2 and all(item["acked_at"] for item in history), "Missing acknowledgments")
            with store.reader() as conn:
                rows = [
                    tuple(row) for row in conn.execute("SELECT attempts,accepted_at IS NOT NULL FROM wakeups")
                ]
            verify(rows == [(1, 1), (1, 1)], f"Unexpected wakeups {rows}")
            print(
                "PASS: real DSH + local mock, busy turn 2 then mail turn 3, 3 real tool calls, "
                "Claude adapter correlated reply, 2 acks, 2 single-attempt dispatches"
            )
        finally:
            api.shutdown()
            peer.close()
            owner = Path(str(db) + ".runtime", "owner")
            end = time.monotonic() + 15
            while owner.exists() and occupied(owner) and time.monotonic() < end:
                time.sleep(0.15)


if __name__ == "__main__":
    main()
