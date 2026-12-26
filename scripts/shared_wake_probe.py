"""Two isolated Codex processes, one loopback MCP, a test-only delivery adapter."""
import argparse
import http.client
import json
import queue
import secrets
import socket
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

import uvicorn
from board_probe import MockResponses, client

from agent_mail import lab_mailbox
from agent_mail.adapters.codex.native_delivery import NativeDelivery
from agent_mail.local_store import Mailboxes


@contextmanager
def shared_server(path):
    store = lab_mailbox.store = Mailboxes(path)
    token = secrets.token_urlsafe(32)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        config = uvicorn.Config(lab_mailbox.shared_app(token), log_level="error", access_log=False)
        server = uvicorn.Server(config)
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            until = time.monotonic() + 5
            while not server.started:
                if not worker.is_alive() or time.monotonic() > until:
                    raise RuntimeError("Shared server failed to start")
                time.sleep(.02)
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            try:
                conn.request("GET", "/mcp")
                if conn.getresponse().status != 401:
                    raise RuntimeError("Missing authentication check")
            finally:
                conn.close()
            yield store, port, token
        finally:
            server.should_exit = True
            worker.join(5)


class Endpoint:
    def __init__(self, stack, executable, port, token, title, watchdog=30):
        events, requests = [], []

        class Recorder(MockResponses):
            def observe(self, data):
                requests[:] = [json.loads(data)["input"]]

        config = f'''[mcp_servers.session_mail]
url = "http://127.0.0.1:{port}/mcp"
bearer_token_env_var = "SESSION_MAIL_TOKEN"
required = true
'''
        proc, cwd, rpc = stack.enter_context(client(
            executable, None, flags=["--enable", "multi_agent_v2", "--enable", "wake_on_agent_messages"],
            handler=Recorder, events=events, watchdog_seconds=watchdog, extra_config=config, extra_env={"SESSION_MAIL_TOKEN": token}))
        lock = threading.Lock()

        def serialized(method, **params):
            with lock:
                return rpc(method, **params)

        self.events, self.requests, self.rpc, self.pid = events, requests, serialized, proc.pid
        thread = rpc("thread/start", cwd=cwd, ephemeral=True)["thread"]
        if thread["modelProvider"] != "probe":
            raise RuntimeError("Not a test provider")
        self.tid = thread["id"]
        rpc("turn/start", threadId=self.tid, input=[{"type": "text", "text": "initial probe"}])
        self.wait(1)
        self.box = self.tool("register_session", title=title)["mailbox_id"]

    def wait(self, count):
        until = time.monotonic() + 7
        while time.monotonic() < until:
            self.rpc("thread/loaded/list")
            turns = [e["params"]["turn"] for e in self.events if e["method"] == "turn/completed"]
            if len(turns) >= count:
                if turns[-1]["status"] != "completed":
                    raise RuntimeError("Turn failed")
                return
            time.sleep(.04)
        raise RuntimeError("No completed turn")

    def tool(self, name, **args):
        result = self.rpc("mcpServer/tool/call", threadId=self.tid, server="session_mail",
                          tool=name, arguments=args)
        if result.get("isError"):
            raise RuntimeError(str(result["content"])[:240])
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    def listen(self, stack, store):
        self.deliveries = queue.Queue()
        receiver = NativeDelivery(Mailboxes(store.path))
        stop = threading.Event()

        def watch():
            try:
                receiver.watch(self.tid, self.rpc, stop, interval=.15,
                               on_delivery=self.deliveries.put)
            except Exception as exc:  # noqa: BLE001 - forward worker failures to the test thread
                self.deliveries.put(exc)

        worker = threading.Thread(target=watch, daemon=True)
        worker.start()

        def shutdown():
            stop.set()
            worker.join(4)
            if worker.is_alive():
                raise RuntimeError("Receiver did not stop")
            if not self.deliveries.empty():
                extra = self.deliveries.get_nowait()
                if isinstance(extra, Exception):
                    raise extra
                raise RuntimeError("Extra wake-up")

        stack.callback(shutdown)

    def receive(self, expected_turns):
        mid = self.deliveries.get(timeout=8)
        if isinstance(mid, Exception):
            raise mid
        self.wait(expected_turns)
        matches = [item for item in self.requests[-1] if mid in json.dumps(item)]
        if len(matches) != 1 or matches[0]["type"] != "agent_message":
            raise RuntimeError("Missing native mail in model request")
        user = [e for e in self.events if e["method"] == "item/started"
                and e["params"]["item"]["type"] == "userMessage"]
        if len(user) != 1:
            raise RuntimeError("Unexpected user event count")
        message = self.tool("read_message", message_id=mid)["message"]
        if message["id"] != mid:
            raise RuntimeError("Inbox mismatch")
        return message


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--peer", default="codex")
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--interval", type=int, default=0, help="Seconds between starts of rounds")
    args = parser.parse_args()
    if args.rounds < 1 or args.interval < 0:
        parser.error("Expected positive rounds and non-negative interval")
    watchdog = 30 + (args.rounds - 1) * (args.interval + 20)
    with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
        store, port, token = stack.enter_context(shared_server(Path(folder, "mail.db")))
        a = Endpoint(stack, "codex", port, token, "A", watchdog)
        b = Endpoint(stack, args.peer, port, token, "B", watchdog)
        if a.pid == b.pid or a.box == b.box:
            raise RuntimeError("Expected independent clients")
        a.listen(stack, store)
        for i in range(args.rounds):
            started = time.monotonic()
            with ExitStack() as listener:
                if i % 2:
                    b.listen(listener, store)
                params = {"target": b.box, "body": "test question", "request_id": f"question-{i}"}
                mid = a.tool("send_message", **params)["message_id"]
                if not a.tool("send_message", **params)["duplicate"]:
                    raise RuntimeError("Retry not recognized")
                if not i % 2:
                    b.listen(listener, store)
                msg = b.receive(i + 2)
                if msg["id"] != mid or msg["body"] != params["body"] or msg["sender"] != a.box:
                    raise RuntimeError("Incorrect question")
                rid = b.tool("reply_message", message_id=mid, body="test reply", request_id=f"answer-{i}")["message_id"]
                b.tool("ack_message", message_id=mid)
                answer = a.receive(i + 2)
                if answer["id"] != rid or answer["reply_to"] != mid or answer["sender"] != b.box or answer["body"] != "test reply":
                    raise RuntimeError("Incorrect answer")
                a.tool("ack_message", message_id=rid)
                if any(NativeDelivery(store).claim(e.tid) for e in (a, b)):
                    raise RuntimeError("Extra notification")
            print(time.strftime("%H:%M:%S"), f"round {i+1}/{args.rounds} ok", flush=True)
            if i + 1 < args.rounds:
                time.sleep(max(0, args.interval - (time.monotonic() - started)))
        with store.reader() as db:
            total, accepted, attempts = db.execute(
                "SELECT count(*), count(accepted_at), sum(attempts) FROM wakeups"
            ).fetchone()
            if total != args.rounds * 2 or accepted != total or attempts != total:
                raise RuntimeError("Unexpected number of native deliveries")
        print(f"PASS: {args.rounds} correlated exchanges, {accepted} native wakes, no extra userMessage")


if __name__ == "__main__":
    main()
