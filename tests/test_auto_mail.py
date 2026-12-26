import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agent_mail.auto_mail import occupied


class Lifecycle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name, "test.sqlite")
        self.folder = Path(str(self.db) + ".runtime")
        self.state = self.folder / "endpoint.json"
        self.addCleanup(self.wait_stopped)

    def wait_stopped(self):
        until = time.monotonic() + 8
        while self.folder.exists() and occupied(self.folder / "owner"):
            if time.monotonic() > until:
                self.fail("Server did not stop")
            time.sleep(0.1)
        self.assertFalse(self.state.exists())

    def start(self, *options):
        p = subprocess.Popen(
            [
                sys.executable,
                "-I", "-m", "agent_mail.auto_mail",
                str(self.db),
                "--grace",
                "1", *options,
            ],
            stdin=-1,
            stdout=-1,
        )
        self.addCleanup(self.close, p)
        return p

    def close(self, p):
        p.stdin.close()
        p.wait(timeout=10)
        p.stdout.close()

    def names(self, p):
        p.stdin.write(b'{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}\n')
        p.stdin.flush()
        return {t["name"] for t in json.loads(p.stdout.readline())["result"]["tools"]}

    def tools(self, p):
        names = self.names(p)
        self.assertTrue({"register_session", "list_sessions", "send_message", "inbox",
                         "ack_message", "reply_message", "message_history", "read_message"} <= names, names)
        return json.loads(self.state.read_text())["pid"]

    def call(self, p, name, *, meta=None, **args):
        params = {"name": name, "arguments": args}
        if meta is not None:
            params["_meta"] = meta
        request = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": params}
        p.stdin.write((json.dumps(request) + "\n").encode())
        p.stdin.flush()
        result = json.loads(p.stdout.readline())["result"]
        self.assertFalse(result.get("isError"), result)
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    def test_connection_roles(self):
        args = ("--harness", "alpha", "--session", "scoped")
        agent, host = self.start(*args), self.start(*args, "--role", "host")
        self.assertNotIn("host_wakeup", self.names(agent))
        self.assertEqual(self.names(host), {"host_timeline", "host_wakeup", "mail_events"})
        owner = self.call(agent, "register_session", title="scoped")["mailbox_id"]
        for p, tool in [(agent, "host_wakeup"), (host, "list_sessions")]:
            params = {"name": tool, "arguments": {}, "_meta": {"role": "compat"}}
            request = {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": params}
            p.stdin.write((json.dumps(request) + "\n").encode())
            p.stdin.flush()
            self.assertEqual(json.loads(p.stdout.readline())["error"]["code"], -32602)
        self.assertEqual(self.call(host, "mail_events")["mailbox_id"], owner)

    def test_subscribe_over_shared_service(self):
        a, b = [self.start("--harness", name, "--session", "same") for name in ("alpha", "beta")]
        self.call(a, "register_session", title="sender")
        dest = self.call(b, "register_session", title="recipient")["mailbox_id"]
        cursor = self.call(b, "mail_events")["cursor"]
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self.call, b, "mail_events", cursor=cursor, wait_ms=6000)
            time.sleep(.2)
            self.assertFalse(pending.done())
            mid = self.call(a, "send_message", target=dest, body="test", request_id="1")["message_id"]
            page = pending.result(timeout=4)
        self.assertEqual(page["events"][0]["message_id"], mid)
        self.close(b)
        resumed = self.start("--harness", "beta", "--session", "same")
        self.assertEqual(self.call(resumed, "mail_events", cursor=cursor), page)
        self.assertEqual(self.call(resumed, "mail_events", cursor=page["cursor"])["events"], [])

    def test_two_harnesses_share_service(self):
        a, b = [self.start("--harness", h, "--session", "same:非UUID") for h in ("alpha", "beta")]
        self.assertEqual(self.tools(a), self.tools(b))

        def call(p, name, **args):
            spoof = {"agentMailBinding": {"harness": "alpha", "session": "same:非UUID"}}
            return self.call(p, name, meta=spoof if p is b else None, **args)

        first, second = [call(p, "register_session", title="same")["mailbox_id"] for p in (a, b)]
        self.assertNotEqual(first, second)
        mid = call(a, "send_message", target=second, request_id="q", body="question")["message_id"]
        call(b, "reply_message", message_id=mid, request_id="r", body="answer")
        history = call(a, "message_history")["messages"]
        self.assertEqual([m["body"] for m in history], ["question", "answer"])
        self.assertEqual(history[-1]["reply_to"], mid)
        self.assertEqual(history[-1]["peer_id"], second)

    def test_history_over_shared_service(self):
        a, b = self.start(), self.start()
        self.assertEqual(self.tools(a), self.tools(b))
        tids = {p: str(uuid.uuid4()) for p in (a, b)}

        def call(p, name, **args):
            return self.call(p, name, meta={"threadId": tids[p]}, **args)

        sender = call(a, "register_session", title="same")
        receiver = call(b, "register_session", title="same")
        mid = call(a, "send_message", body="hello", target=receiver["mailbox_id"],
                   request_id="send-1")["message_id"]
        page = call(b, "host_timeline", title="new", turn="turn-1")
        self.assertEqual(page["mailbox_id"], receiver["mailbox_id"])
        self.assertEqual(page["messages"][0]["turn"], "turn-1")
        claim = call(b, "host_wakeup")
        self.assertEqual(claim["message_id"], mid)
        self.assertEqual(call(b, "host_wakeup", **claim), {"accepted": True})
        self.assertEqual(call(b, "host_wakeup"), {})
        incoming, = call(b, "message_history")["messages"]
        self.assertEqual(incoming["peer_id"], sender["mailbox_id"])
        self.assertEqual(incoming["id"], mid)
        self.assertIsNone(call(a, "message_history")["messages"][0]["fetched_at"])
        self.assertEqual(call(b, "read_message", message_id=mid)["message"]["id"], mid)
        call(b, "ack_message", message_id=mid)
        self.assertTrue(call(a, "message_history")["messages"][0]["acked_at"])

    def test_concurrent_start_and_crash(self):
        a, b = self.start(), self.start()
        pid = self.tools(a)
        self.assertEqual(self.tools(b), pid)
        self.close(a)
        time.sleep(1.7)
        self.assertEqual(self.tools(b), pid)
        self.close(b)
        c = self.start()
        self.assertEqual(self.tools(c), pid)
        c.kill()
        self.close(c)
        self.wait_stopped()
        self.assertFalse(list(self.folder.glob("client-*")))

    def test_recovery(self):
        a, b = self.start(), self.start()
        pid = self.tools(a)
        self.assertEqual(self.tools(b), pid)
        os.kill(pid, signal.SIGTERM)
        until = time.monotonic() + 5
        while occupied(self.folder / "owner") and time.monotonic() < until:
            time.sleep(0.1)
        new = self.tools(b)
        self.assertNotEqual(new, pid)
        self.assertEqual(self.tools(a), new)


if __name__ == "__main__":
    unittest.main()
