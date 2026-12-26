"""Exercise long-lived local proxies against a disposable database. No model calls."""
import argparse
import json
import queue
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

from agent_mail.auto_mail import occupied


class Client:
    def __init__(self, database):
        self.database = database
        self.thread = str(uuid.uuid4())
        self.proc = None
        self.seq = 0

    def close(self):
        if self.proc is None:
            return
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
            raise
        finally:
            self.proc.stdout.close()
        if self.proc.returncode:
            raise RuntimeError(f"Client exited with {self.proc.returncode}")
        self.proc = None

    def call(self, name, **kwargs):
        if self.proc is None:
            self.proc = subprocess.Popen(
                [sys.executable, "-I", "-m", "agent_mail.auto_mail",
                 str(self.database), "--grace", "1"], stdin=-1, stdout=-1)
            self.lines = queue.Queue()
            threading.Thread(target=self.read, args=(self.proc.stdout, self.lines), daemon=True).start()
        self.seq += 1
        params = {"name": name, "arguments": kwargs, "_meta": {"threadId": self.thread}}
        req = {"jsonrpc": "2.0", "id": self.seq, "method": "tools/call", "params": params}
        self.proc.stdin.write((json.dumps(req) + "\n").encode())
        self.proc.stdin.flush()
        response = json.loads(self.lines.get(timeout=40))
        if response["id"] != self.seq or "error" in response:
            raise RuntimeError(response.get("error", "Reply ID mismatch"))
        result = response["result"]
        if result.get("isError"):
            raise RuntimeError(result["content"][0]["text"])
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    @staticmethod
    def read(stream, out):
        for line in stream:
            out.put(line)
        out.put(b"")


def cycle(a, b, target, index):
    if index % 3 == 0:
        b.close()
    args = {"target": target, "body": f"message-{index}", "request_id": f"q-{index}"}
    sent = a.call("send_message", **args)
    mid = sent["message_id"]
    duplicate = a.call("send_message", **args)
    if duplicate["message_id"] != mid or not duplicate["duplicate"]:
        raise RuntimeError("Retry created a second message")
    if index % 10 == 0:
        a.close()
        b.close()
        wait_for_exit(a.database)
    question, = b.call("inbox")["messages"]
    if question["id"] != mid or question["body"] != args["body"]:
        raise RuntimeError("Wrong message after reconnect")
    reply = b.call("reply_message", message_id=mid, body="answer", request_id=f"a-{index}")
    b.call("ack_message", message_id=mid)
    answer, = a.call("inbox")["messages"]
    if answer["reply_to"] != mid or answer["id"] != reply["message_id"]:
        raise RuntimeError("Broken correlation")
    a.call("ack_message", message_id=answer["id"])
    for client in (a, b):
        history = client.call("message_history", after=question["seq"] - 1)["messages"]
        if [x["id"] for x in history] != [mid, answer["id"]] or not all(x["acked_at"] for x in history):
            raise RuntimeError("History mismatch")


def wait_for_exit(database):
    state = Path(str(database) + ".runtime", "endpoint.json")
    deadline = time.monotonic() + 15
    while state.exists() or (state.parent.exists() and occupied(state.parent / "owner")):
        if time.monotonic() >= deadline:
            raise TimeoutError("Owner did not exit")
        time.sleep(0.1)


def main(seconds, interval):
    with tempfile.TemporaryDirectory(prefix="mail-soak-") as folder:
        db = Path(folder, "test.sqlite")
        a, b = Client(db), Client(db)
        end = time.monotonic() + seconds
        count = 0
        try:
            a.call("register_session", title="same")
            target = b.call("register_session", title="same")["mailbox_id"]
            while True:
                count += 1
                cycle(a, b, target, count)
                if count == 1 or count % 10 == 0:
                    print(time.strftime("%H:%M:%S"), "cycles", count, flush=True)
                remaining = end - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(interval, remaining))
        finally:
            try:
                a.close()
            finally:
                b.close()
                wait_for_exit(db)
        conn = sqlite3.connect(db)
        try:
            total, done = conn.execute("SELECT count(*), count(acked_at) FROM messages").fetchone()
            if total != count * 2 or done != total or conn.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise RuntimeError("Final integrity check failed")
        finally:
            conn.close()
    print(f"PASS: {count} cycles, {done} acknowledged, integrity ok, cleanup ok")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--interval", type=int, default=10)
    args = parser.parse_args()
    if args.seconds < 0 or args.interval < 1:
        parser.error("Expected nonnegative duration and positive interval")
    main(args.seconds, args.interval)
