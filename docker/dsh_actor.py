"""Drive a real DSH SDK agent in each isolated Docker device."""
import json
import os
import queue
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from codex_actor import device
from node import until


class Model(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self.send_error(404)
        client = self.server.client
        try:
            request = json.loads(self.rfile.read(int(self.headers["content-length"])))
            step = client.step(request["messages"])
        except (ValueError, IndexError, KeyError, RuntimeError, OSError, TypeError, sqlite3.Error) as exc:
            client.error = exc
            return self.send_error(400)
        delta, finish = {"role": "assistant", "content": "DSH-OK"}, "stop"
        if step:
            operation, args = step
            client.tools.append(operation)
            arguments = {"operation": operation, "arguments_json": json.dumps(args)}
            call = {"index": 0, "id": f"call_{client.requests}", "type": "function",
                    "function": {"name": "agent_mail", "arguments": json.dumps(arguments)}}
            delta, finish = {"role": "assistant", "tool_calls": [call]}, "tool_calls"
        frames = []
        for part, reason in [(delta, None), ({}, finish)]:
            frame = {"id": "chatcmpl-local", "object": "chat.completion.chunk", "created": 123,
                     "model": "mock", "choices": [{"index": 0, "delta": part, "finish_reason": reason}]}
            frames.append("data: " + json.dumps(frame) + "\n\n")
        raw = ("".join(frames) + "data: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class Client:
    def __init__(self, store, name, port):
        self.store, self.name = store, name
        self.sid = "session-" + str(uuid.uuid4())
        if os.getenv("AGENT_MAIL_BIN"):
            # The native Channel uses the last eight characters in its default title.
            self.sid += "-" + name + "-tag"
        self.thread = "deepseek:" + self.sid
        self.auto = os.getenv("LAB_AUTO_BIND") == "1"
        self.other = "session-" + str(uuid.uuid4())
        self.other_turns = 0
        self.busy = os.getenv("LAB_BUSY") == "1"
        self.resume = os.getenv("LAB_RESUME") == "1"
        self.generating = threading.Event()
        self.tools, self.status, self.phases = [], [], []
        self.requests = self.prompts = self.notices = self.seq = 0
        self.error = self.mid = None
        self.question = "PRIVATE-" + secrets.token_hex(16) if name == "alice" else None
        if not os.getenv("AGENT_MAIL_BIN"):
            self.store.register(self.thread, name, tags=[name + "-tag"])
        overlay = Path("/state/local.yml")
        overlay.write_text(f"""- id: llm-pi-ai
  config:
    providers:
      probe-local:
        apiKeyEnv: AGENT_TEST_KEY
        api: openai-completions
        baseURL: http://127.0.0.1:{port}/v1
        models:
          - id: mock
""")
        self.launch()

    def launch(self):
        self.responses = queue.Queue()
        env = dict(os.environ, DSH_HOME="/state/dsh", DSH_TELEMETRY_MODE="DISABLED", UV_LINK_MODE="copy",
                   AGENT_TEST_KEY="local-only", AGENT_MAIL_DATABASE=(
                       "/state/agent-mail.sqlite3" if os.getenv("AGENT_MAIL_BIN") else "/state/mail.db"),
                   AGENT_MAIL_DSH_SESSION=self.sid, AGENT_MAIL_DSH_MAX_WAKES="1",
                   NO_PROXY="localhost,127.0.0.1")
        plugin = "/app/plugins/deepseek/cordis.patch.yml"
        if self.auto:
            env.pop("AGENT_MAIL_DSH_SESSION")
            plugin = "/state/bind.yml"
            Path(plugin).write_text("- insert:\n    - id: agent-mail\n"
                                    "      name: /app/plugins/deepseek/index.mjs\n"
                                    "      config: {autoBind: true}\n")
        self.proc = subprocess.Popen(["dsh", "sdk", "--patch", "/state/local.yml", "--patch", plugin], env=env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.listener = threading.Thread(target=self.listen, daemon=True)
        self.listener.start()

    def listen(self):
        for line in self.proc.stdout:
            frame = json.loads(line)
            params = frame.get("params", {})
            if "id" in frame:
                self.responses.put(frame)
            elif (params.get("sessionId") == self.other and frame["method"] == "session.event"
                  and params["event"]["type"] == "turn/start"):
                self.other_turns += 1
            elif params.get("sessionId") == self.sid:
                if frame["method"] == "session.status":
                    self.status.append(params["status"])
                elif frame["method"] == "session.event":
                    event = params["event"]
                    if event["type"] in ("turn/start", "turn/end"):
                        self.phases.append(event["type"])
        self.responses.put(None)

    def rpc(self, method, **params):
        self.seq += 1
        print(json.dumps({"jsonrpc": "2.0", "id": self.seq, "method": method, "params": params}),
              file=self.proc.stdin, flush=True)
        frame = self.responses.get(timeout=20)
        if not frame or frame["id"] != self.seq or "error" in frame:
            raise RuntimeError((method, frame))
        return frame["result"]

    def prompt(self, text):
        self.prompts += 1
        self.rpc("session/prompt", sessionId=self.sid, contentBlocks=[{"type": "text", "text": text}])

    def start(self):
        self.rpc("initialize", cwd="/state", provider="probe-local", model="mock")
        self.rpc("session/working-directory/get", sessionId=self.sid)
        until(self.ready)
        if self.auto:
            self.rpc("session/working-directory/get", sessionId=self.other)
            self.boxes = until(self.mailboxes)
        return True

    def mailboxes(self):
        with self.store.reader() as db:
            rows = db.execute("SELECT thread, id FROM sessions WHERE thread IN (?, ?)",
                              (self.thread, "deepseek:" + self.other)).fetchall()
            boxes = dict(rows)
            return boxes if len(set(boxes.values())) == 2 else None

    def ready(self):
        with self.store.reader() as db:
            return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='wakeups'").fetchone()

    def discover(self):
        peer = "bob" if self.name == "alice" else "alice"
        query = peer + "-tag"
        until(lambda: self.store.search(query[-8:] if os.getenv("AGENT_MAIL_BIN") else query)["sessions"])
        if self.busy:
            self.prompt("BUSY")
            if not self.generating.wait(10):
                raise RuntimeError("DSH never started the busy turn")
        if self.resume:
            self.close()
        return True

    def ask(self):
        self.prompt("SEND")
        return True

    def accepted(self):
        with self.store.reader() as db:
            return db.execute("SELECT message_id, attempts FROM wakeups WHERE accepted_at IS NOT NULL").fetchone()

    def step(self, messages):
        self.requests += 1
        if self.requests > 9 or self.error:
            raise RuntimeError("Unexpected additional model request")
        users = []
        for i, message in enumerate(messages):
            if message["role"] != "user":
                continue
            content = message["content"]
            texts = [content] if isinstance(content, str) else [p.get("text", "") for p in content]
            for text in texts:
                if text in ("SEND", "BUSY") or "Agent Mail: use agent_mail read_message" in text:
                    users.append((i, text))
        index, user = users[-1]
        results = [str(m["content"]) for m in messages[index+1:] if m["role"] == "tool"]
        match = re.search(r"Agent Mail: use agent_mail read_message with message_id=([a-f0-9-]{36})", user)
        if not match:
            if self.busy and "BUSY" in user:
                self.generating.set()
                until(self.accepted)
                return None
            if self.name != "alice" or "SEND" not in user:
                raise RuntimeError("Unexpected input")
            if not results:
                return "list_sessions", {"query": "bob-tag"}
            if len(results) == 1:
                box, = re.findall(r'"mailbox_id":\s*"([a-f0-9-]{36})"', results[0])
                return "send_message", {"target": box, "request_id": "question", "body": self.question}
            if "message_id" not in results[-1]:
                raise RuntimeError("Send failed")
            return None
        self.mid = match[1]
        if not results:
            self.notices += 1
            if "PRIVATE-" in user or (self.name == "bob" and "PRIVATE-" in str(messages)):
                raise RuntimeError("Notification contained the body")
            return "read_message", {"message_id": self.mid}
        if self.mid not in results[0]:
            raise RuntimeError("Wrong read result")
        if self.name == "bob" and len(results) == 1:
            self.question, = re.findall(r"PRIVATE-[a-f0-9]{32}", results[0])
            return "reply_message", {"message_id": self.mid, "body": "ACK-" + self.question,
                                     "request_id": "reply"}
        if self.name == "alice" and "ACK-" + self.question not in results[0]:
            raise RuntimeError("Unexpected answer")
        if len(results) == (2 if self.name == "bob" else 1):
            return "ack_message", {"message_id": self.mid}
        if "acked" not in results[-1]:
            raise RuntimeError("Missing confirmation")
        return None

    def verify(self):
        if self.resume:
            rows = until(lambda: self.store.history(self.thread)["messages"])
            if len(rows) != 1 or rows[0]["fetched_at"] or self.accepted() or self.requests:
                raise RuntimeError("Unexpected activity while the SDK was stopped")
            self.launch()
            self.rpc("initialize", cwd="/state", provider="probe-local", model="mock")
            self.rpc("session/resume", sessionId=self.sid)
            if self.auto:
                self.rpc("session/resume", sessionId=self.other)

        def settled():
            if self.error:
                raise self.error
            rows = self.store.history(self.thread)["messages"]
            return rows if len(rows) == 2 and all(m["acked_at"] for m in rows) else None

        try:
            question, answer = until(settled)
            self.rpc("session/wait", sessionId=self.sid)
        except (RuntimeError, ValueError, TimeoutError):
            print(self.name, self.requests, self.tools, self.status, self.phases, file=sys.stderr)
            raise
        incoming = answer if self.name == "alice" else question
        if self.auto and (self.mailboxes() != self.boxes or self.other_turns
                          or incoming["recipient"] != self.boxes[self.thread]
                          or self.store.history("deepseek:" + self.other)["messages"]):
            raise RuntimeError("Automatic binding changed identity or routed to the other session")
        expected = (["list_sessions", "send_message", "read_message", "ack_message"]
                    if self.name == "alice" else ["read_message", "reply_message", "ack_message"])
        prompts = int(self.name == "alice" or self.busy)
        if (self.prompts != prompts or self.phases != ["turn/start", "turn/end"] * (prompts + 1)
                or self.tools != expected or self.requests != len(expected) + prompts + 1
                or self.status[-1:] != ["idle"]):
            raise RuntimeError(("Unexpected SDK activity", self.requests, self.tools, self.phases, self.status))
        if (question["body"] != self.question or answer["body"] != "ACK-" + self.question
                or answer["reply_to"] != question["id"] or incoming["id"] != self.mid
                or self.notices != 1 or tuple(self.accepted()) != (self.mid, 1)):
            raise RuntimeError("Uncorrelated mail or duplicate dispatch")
        return {"mailboxes": 2 if self.auto else 1, "other_turns": self.other_turns,
                "resumed": self.resume, "prompts": self.prompts, "requests": self.requests, "tools": self.tools,
                "status": self.status, "phases": self.phases, "notices": self.notices, "acked": 2}

    def close(self):
        if self.proc.poll() is None:
            self.proc.stdin.close()
            if self.proc.wait(timeout=10):
                raise RuntimeError("DSH exited unsuccessfully")
        self.listener.join(timeout=3)
        if self.listener.is_alive():
            raise TimeoutError("DSH event stream still open")


@contextmanager
def endpoint(replica, name):
    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as api:
        client = api.client = Client(replica.store, name, api.server_port)
        threading.Thread(target=api.serve_forever, daemon=True).start()
        try:
            yield client
        finally:
            api.shutdown()
            client.close()


if __name__ == "__main__":
    device(sys.argv[1], endpoint, "dsh")
