"""Two real headless Claude clients. Each model sees only its own MCP results."""
import io
import json
import os
import queue
import secrets
import subprocess
import sys
import threading
import uuid
from contextlib import contextmanager
from http.server import ThreadingHTTPServer

from claude_live import Model, has_channel
from codex_actor import device
from node import until


def result(payload):
    part, = [p for p in payload["messages"][-1]["content"] if p["type"] == "tool_result"]
    if part.get("is_error"):
        raise RuntimeError("Claude reported a failed tool: " + str(part["content"])[:250])
    content = part["content"]
    if isinstance(content, list):
        content, = [p["text"] for p in content if p["type"] == "text"]
    return json.loads(content)


class Handler(Model):
    def do_POST(self):
        if self.path.partition("?")[0] != "/v1/messages":
            return self.send_error(404)
        api = self.server
        raw = self.rfile.read(int(self.headers["content-length"]))
        stream = self.rfile
        try:
            self.rfile = io.BytesIO(raw)
            payload = json.loads(raw)
            if api.warmup:
                api.calls = []
                return super().do_POST()
            if api.client.idle and not api.requests:
                rows = api.client.history()
                api.tag = bool(rows and has_channel(payload["messages"], rows[0]["id"]))
                api.trigger.set()
            step = next(api.plan) if not api.requests else api.plan.send(result(payload))
            api.calls = [step] if step else []
            if step:
                api.operations.append(step[0])
            super().do_POST()
        except (ValueError, KeyError, IndexError, TypeError, RuntimeError, StopIteration, OSError) as exc:
            api.error = exc
            self.send_error(400)
        finally:
            self.rfile = stream


class Client:
    def __init__(self, store, name, api):
        self.store, self.name, self.api = store, name, api
        self.sid = str(uuid.uuid4())
        self.thread = "claude-code:" + self.sid
        self.peer = "bob" if name == "alice" else "alice"
        self.idle = os.environ.get("LAB_IDLE") == "1"
        self.proc = None
        self.stats = {}
        api.client, api.warmup = self, False
        api.trigger = threading.Event()

    def start(self):
        self.store.register(self.thread, self.name, tags=[self.name + "-tag"])
        return True

    def discover(self):
        until(lambda: self.store.search(self.peer + "-tag")["sessions"])
        if self.idle:
            self.prepare()
            self.api.warmup = True
            self.results = queue.Queue()
            self.proc = subprocess.Popen([*self.cmd, "--verbose", "--input-format", "stream-json",
                                          "--output-format", "stream-json",
                                          "--dangerously-load-development-channels", "server:mail"],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=self.env)
            threading.Thread(target=self.listen, daemon=True).start()
            self.prompt("Return LOCAL-OK")
            self.finish_turn()
            self.api.requests = 0
            self.api.warmup = False
        return True

    def listen(self):
        for line in self.proc.stdout:
            frame = json.loads(line)
            if frame.get("type") == "result":
                self.results.put(frame)
        self.results.put(None)

    def prompt(self, text):
        print(json.dumps({"type": "user", "message": {"role": "user", "content": text}}),
              file=self.proc.stdin, flush=True)

    def finish_turn(self):
        frame = self.results.get(timeout=18)
        if self.api.error:
            raise self.api.error
        if not frame or frame.get("is_error") or "LOCAL-OK" not in frame.get("result", ""):
            raise RuntimeError("Claude stream failed to complete a local turn")

    def history(self):
        return self.store.history(self.thread)["messages"]

    def conversation(self):
        api = self.api
        if self.name == "alice":
            api.question = secrets.token_hex(16)
            listing = yield "list_sessions", {"query": "bob-tag"}
            peer, = listing["sessions"]
            sent = yield "send_message", {"target": peer["mailbox_id"], "body": api.question,
                                          "request_id": "question"}
            api.mid = sent["message_id"]
            if sent["duplicate"]:
                raise RuntimeError("Duplicate question")
            until(lambda: len(self.history()) == 2)
            inbox = yield "inbox", {}
            answer, = inbox["messages"]
            if answer["reply_to"] != api.mid or answer["body"] != "ACK-" + api.question:
                raise RuntimeError("Wrong reply")
            mid = answer["id"]
        else:
            inbox = yield "inbox", {}
            question, = inbox["messages"]
            mid = api.mid = question["id"]
            read = yield "read_message", {"message_id": mid}
            api.question = read["message"]["body"]
            if read["message"]["id"] != mid or not api.question:
                raise RuntimeError("Wrong read result")
            sent = yield "reply_message", {"message_id": mid, "body": "ACK-" + api.question,
                                           "request_id": "answer"}
            if sent["duplicate"]:
                raise RuntimeError("Duplicate reply")
        ack = yield "ack_message", {"message_id": mid}
        if not ack["acked"] or ack["message_id"] != mid:
            raise RuntimeError("Missing acknowledgment")
        yield None

    def prepare(self):
        api = self.api
        api.plan = self.conversation()
        api.operations, api.requests, api.error = [], 0, None
        api.channel = api.interactive = api.body_seen = False
        api.mid, api.question = "unset", secrets.token_hex(16)
        args = ["-m", "agent_mail.adapters.channel", "/state/mail.db", "--title", self.name,
                "--max-notifications", "1" if self.idle else "0"]
        config = {"mcpServers": {"mail": {"command": sys.executable, "args": args}}}
        names = ["list_sessions", "send_message"] if self.name == "alice" else ["read_message", "reply_message"]
        allowed = ",".join("mcp__mail__" + n for n in [*names, "inbox", "ack_message"])
        self.env = dict(os.environ, CLAUDE_CONFIG_DIR="/state/profile", ANTHROPIC_API_KEY="local-test-only",
                   ANTHROPIC_BASE_URL=f"http://127.0.0.1:{api.server_port}", ENABLE_TOOL_SEARCH="false",
                   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", NO_PROXY="127.0.0.1,localhost")
        self.cmd = ["claude", "-p", "--no-session-persistence", "--session-id", self.sid,
                    "--strict-mcp-config", "--mcp-config", json.dumps(config),
                    "--tools", "", "--allowedTools", allowed]

    def ask(self):
        api = self.api
        if self.name == "bob":
            until(lambda: len(self.history()) >= 1)
        if self.idle:
            prompted = not api.trigger.wait(8)
            with self.store.reader() as db:
                written = bool(db.execute("SELECT 1 FROM wakeups WHERE accepted_at IS NOT NULL").fetchone())
            if prompted:
                self.prompt("Check inbox")
            self.finish_turn()
            self.stats = {"pipe_written": written, "channel_tag": api.tag, "extra_prompt": prompted}
            if api.requests != 5 or not api.body_seen:
                raise RuntimeError("Incomplete Claude stream")
            return True
        self.prepare()
        proc = subprocess.run([*self.cmd, "--bare", "--", "Run synthetic mail test"],
                              env=self.env, capture_output=True, text=True, timeout=38, check=False)
        if api.error:
            raise api.error
        if proc.returncode or "LOCAL-OK" not in proc.stdout or api.requests != 5 or not api.body_seen:
            raise RuntimeError((self.name, api.operations, api.requests, proc.stderr[:300], proc.stdout[:200]))
        return True

    def verify(self):
        until(lambda: len(rows := self.history()) == 2 and all(m["acked_at"] for m in rows))
        question, reply = self.history()
        if question["id"] != self.api.mid or reply["reply_to"] != question["id"]:
            raise RuntimeError("Unexpected history or Channel")
        return {"requests": self.api.requests, "tools": self.api.operations, "acked": 2, **self.stats}


@contextmanager
def endpoint(replica, name):
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as api:
        threading.Thread(target=api.serve_forever, daemon=True).start()
        client = Client(replica.store, name, api)
        try:
            yield client
        finally:
            api.shutdown()
            if client.proc:
                client.proc.stdin.close()
                client.proc.wait(timeout=10)


if __name__ == "__main__":
    device(sys.argv[1], endpoint)
