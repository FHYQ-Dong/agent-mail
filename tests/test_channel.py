import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from agent_mail.adapters.runtime import Adapter
from agent_mail.auto_mail import occupied
from agent_mail.local_store import Mailboxes


class ChannelTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "mail.db"
        self.store = Mailboxes(self.db)
        self.sender = self.store.register("sender", "sender")["mailbox_id"]

    def start(self, harness):
        env = os.environ.copy()
        env["CLAUDE_CODE_SESSION_ID"] = "unit"
        self.proc = subprocess.Popen(
            [sys.executable, "-I", "-m", "agent_mail.adapters.channel", str(self.db),
             "--harness", harness, "--session", "unit"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
        self.addCleanup(self.shutdown)
        self.out = queue.Queue()

        def collect():
            for line in self.proc.stdout:
                self.out.put(json.loads(line))

        self.reader = threading.Thread(target=collect, daemon=True)
        self.reader.start()
        self.send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "test", "version": "1"}}, 1)
        return self.out.get(timeout=20)["result"]["capabilities"]["experimental"]

    def shutdown(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=12)
        self.reader.join(3)
        self.proc.stdout.close()
        until = time.monotonic() + 10
        while occupied(Path(str(self.db) + ".runtime", "owner")) and time.monotonic() < until:
            time.sleep(.1)
        self.assertEqual(self.proc.returncode, 0)

    def send(self, method, params, req_id=None):
        frame = {"jsonrpc": "2.0", "method": method, "params": params}
        if req_id:
            frame["id"] = req_id
        self.proc.stdin.write((json.dumps(frame) + "\n").encode())
        self.proc.stdin.flush()

    def call(self, tool, **args):
        self.send("tools/call", {"name": tool, "arguments": args}, 3)
        result = self.out.get(timeout=6)["result"]
        self.assertFalse(result.get("isError"), result)
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    def test_budget(self):
        target = self.store.register("claude-code:limited", "target")["mailbox_id"]
        mids = [self.store.send("sender", "test", str(i), target=target)["message_id"] for i in range(2)]
        sent = []
        with Adapter(self.db, "claude-code", "limited", "", grace=1).connect() as runtime:
            def deliver(mid):
                sent.append(mid)
                return True
            runtime.listen(deliver, max_notifications=0)
            self.assertFalse(sent)
            runtime.listen(deliver, max_notifications=1)
            self.assertEqual(sent, mids[:1])
            with self.store.reader() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM wakeups").fetchone()[0], 1)
            self.assertTrue(all(m["fetched_at"] is None for m in self.store.history("sender")["messages"]))
        until = time.monotonic() + 10
        while occupied(Path(str(self.db) + ".runtime", "owner")) and time.monotonic() < until:
            time.sleep(.1)

    def test_claude(self):
        target = self.store.register("claude-code:unit", "existing", tags=["keep"])["mailbox_id"]
        mid = self.store.send("sender", "PRIVATE PAYLOAD", "q", target=target)["message_id"]
        self.assertIn("claude/channel", self.start("claude-code"))
        self.assertEqual(self.store.search("keep")["sessions"][0]["title"], "existing")
        self.assertTrue(self.out.empty())
        self.send("notifications/initialized", {})
        frame = self.out.get(timeout=6)
        self.assertEqual(frame["method"], "notifications/claude/channel")
        self.assertEqual(frame["params"]["meta"], {"message_id": mid})
        self.assertNotIn("PRIVATE", str(frame))
        self.assertIsNone(self.store.history("sender")["messages"][0]["fetched_at"])
        self.send("tools/list", {}, 2)
        tools = self.out.get(timeout=6)["result"]["tools"]
        self.assertFalse(any(t["name"].startswith("host_") for t in tools))
        self.assertEqual(self.call("read_message", message_id=mid)["message"]["body"], "PRIVATE PAYLOAD")
        self.call("reply_message", message_id=mid, body="answer", request_id="r")
        self.call("ack_message", message_id=mid)
        first, reply = self.store.history("sender")["messages"]
        self.assertTrue(first["acked_at"])
        self.assertEqual(reply["reply_to"], mid)

    def test_deepseek_requires_dispatch(self):
        self.assertNotIn("claude/channel", self.start("deepseek"))
        self.send("notifications/initialized", {})
        dest = self.store.search("deepseek")["sessions"][0]["mailbox_id"]
        mid = self.store.send("sender", "PRIVATE", "q", target=dest)["message_id"]
        frame = self.out.get(timeout=6)
        self.assertEqual(frame["params"], {"message_id": mid})
        self.send("notifications/agent_mail/dispatched", {"message_id": "wrong"})
        self.call("message_history")
        with self.store.reader() as db:
            self.assertIsNone(db.execute("SELECT accepted_at FROM wakeups").fetchone()[0])
        self.send("notifications/agent_mail/dispatched", {"message_id": mid})
        for _ in range(50):
            with self.store.reader() as db:
                if db.execute("SELECT accepted_at FROM wakeups").fetchone()[0]:
                    return
            time.sleep(.05)
        self.fail("missing dispatch receipt")
