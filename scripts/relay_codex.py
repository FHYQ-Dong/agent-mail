"""Encrypted relay -> shared MCP -> unmodified Codex -> real MCP tools -> encrypted reply."""
import argparse
import json
import re
import secrets
import shutil
import sys
import tempfile
import time
import uuid
from pathlib import Path

from agent_mail.auto_mail import occupied
from agent_mail.local_store import Mailboxes
from agent_mail.sync import daemon, directory
from agent_mail.sync.client import client as relay_client
from agent_mail.sync.client import exchange
from agent_mail.sync.crypto import Device
from agent_mail.sync.replica import Replica
from agent_mail.wake_cli import manage
from worker.probe import serve

sys.path.insert(0, str(Path(__file__).parent))
from board_probe import MockResponses, client


def wait_for(check, stage, seconds=14):
    deadline = time.monotonic() + seconds
    while not check():
        if time.monotonic() >= deadline:
            raise TimeoutError(stage)
        time.sleep(.12)
    print("PASS", stage, flush=True)


def run(root, binary, workerd):
    a = Replica(Mailboxes(root / "a.db"), Device.generate(), "lab")
    db, key, acl = root / "b.db", root / "b.device", root / "allow.json"
    Device.generate().save(key)
    b = Replica(Mailboxes(db), Device.load(key), "lab")
    a.store.register("origin", "remote sender")
    for src, dst in [(a, b), (b, a)]:
        directory.pair(src, dst.device_card, dst.device_card.fingerprint, share_all=True)
    users = {secrets.token_urlsafe(32): {"tenant": r.tenant, "device": r.device} for r in (a, b)}
    ta, tb = users
    env = {"AGENT_MAIL_CODEX_BIN": str(Path(binary).resolve()), "AGENT_MAIL_CODEX_DB": str(db),
           "AGENT_MAIL_CODEX_ALLOW": str(acl), "AGENT_MAIL_CODEX_BUDGET": "1"}
    events, steps, requests = [], [], []
    secret = secrets.token_hex(20)
    answer = "received-" + secret
    config = "[features]\nmulti_agent_v2 = true\nwake_on_agent_messages = true"
    for name in ("read_message", "reply_message", "ack_message"):
        config += f'\n[mcp_servers.lab_mailbox.tools.{name}]\napproval_mode = "approve"'

    class Model(MockResponses):
        def do_POST(self):
            items = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["input"]
            requests.append(items)
            response = {"id": "resp_" + uuid.uuid4().hex, "output": []}
            frames = [{"type": "response.created", "response": response}]
            hints = [item for item in items if item["type"] == "agent_message"]
            match = re.search(r"read_message message_id=([a-f0-9-]{36})", json.dumps(hints))
            results = [item for item in items if item["type"] == "function_call_output"]
            if match and len(steps) < 3 and (not steps or secret in json.dumps(results)):
                name = ["read_message", "reply_message", "ack_message"][len(steps)]
                args = {"message_id": match.group(1)}
                if name == "reply_message":
                    args.update(body=answer, request_id="one-reply")
                steps.append(name)
                item = {"type": "function_call", "call_id": "call_" + name, "id": "fc_" + name,
                        "name": name, "namespace": "mcp__lab_mailbox", "arguments": json.dumps(args)}
                frames.append({"type": "response.output_item.done", "item": item})
            frames.append({"type": "response.completed", "response": {**response, "status": "completed"}})
            body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in frames).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with serve(users, workerd) as url, relay_client(url, ta) as sender:
        daemon.enable(db, key, "lab", url, tb)
        exchange(a, sender)
        with client(shutil.which("agent-mail-codex"), db, flags=[], handler=Model, events=events,
                    extra_config=config, extra_env=env, watchdog_seconds=70, auto=True) as (_, cwd, rpc):
            thread = rpc("thread/start", cwd=cwd, ephemeral=False)["thread"]
            if thread["modelProvider"] != "probe":
                raise RuntimeError("Expected loopback provider")
            tid = thread["id"]
            b.store.register(tid, "native recipient")
            manage(b.store, acl, "allow", "title:native recipient")

            def completed():
                rpc("thread/loaded/list")
                return sum(e["method"] == "turn/completed" for e in events)

            rpc("turn/start", threadId=tid, input=[{"type": "text", "text": "initialize fixture"}])
            wait_for(lambda: completed() == 1, "initial turn")

            def discovered():
                exchange(a, sender)
                return a.store.search("native recipient")["sessions"]

            wait_for(discovered, "remote discovery via automatic MCP sync")
            target, = a.store.search("native recipient")["sessions"]
            mid = a.store.send("origin", secret, "one-question", target=target["mailbox_id"])["message_id"]
            exchange(a, sender)
            def started():
                completed()
                return sum(e["method"] == "turn/started" for e in events) == 2

            wait_for(started, "idle native wake")
            try:
                wait_for(lambda: completed() >= 2, "second turn completed")
            except TimeoutError:
                print("Observed calls", steps, "pending requests",
                      [e["method"] for e in events if "id" in e])
                raise
            if len(steps) != 3:
                raise RuntimeError(f"Unexpected calls {steps}, {len(requests)} model requests")
            if secret in json.dumps(requests[:2]) or mid not in json.dumps(requests[1]):
                raise RuntimeError("Unexpected initial disclosure or wrong hint")
            if sum(e["method"] == "item/started" and e["params"]["item"]["type"] == "userMessage"
                   for e in events) != 1:
                raise RuntimeError("Extra user message")

            def delivered():
                exchange(a, sender)
                rows = a.store.history("origin")["messages"]
                return (len(rows) == 2 and rows[0]["acked_at"] and rows[1]["reply_to"] == mid
                        and rows[1]["body"] == answer)

            wait_for(delivered, "MCP read, correlated reply and encrypted receipt")
            reply = a.store.history("origin")["messages"][1]["id"]
            a.store.read_message("origin", reply)
            a.store.ack("origin", reply)
            exchange(a, sender)
            wait_for(lambda: all(row["acked_at"] for row in b.store.history(tid)["messages"]),
                     "second receipt")
            if completed() != 2:
                raise RuntimeError("Unexpected extra turn")
        owner = Path(str(db) + ".runtime") / "owner"
        wait_for(lambda: not owner.exists() or not occupied(owner), "MCP service shutdown")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workerd", type=Path)
    parser.add_argument("--codex", default=shutil.which("codex"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        run(Path(folder), args.codex, args.workerd)
