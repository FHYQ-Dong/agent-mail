"""Two real, isolated Codex processes. Only encrypted mail carries the question and response."""
import argparse
import json
import re
import secrets
import shutil
import sys
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from agent_mail.local_store import Mailboxes
from agent_mail.sync import directory
from agent_mail.sync.crypto import Device
from agent_mail.sync.replica import Replica
from agent_mail.wake_cli import manage

sys.path.insert(0, str(Path(__file__).parent))
from board_probe import MockResponses, client


def wait(check, label):
    deadline = time.monotonic() + 22
    while not check():
        if time.monotonic() > deadline:
            raise TimeoutError(label)
        time.sleep(.12)


def last_output(items):
    outputs = [i["output"] for i in items if i.get("type") == "function_call_output"]
    if not outputs:
        raise ValueError("No tool output")
    return json.dumps(outputs[-1]).replace("\\", "")


class Scenario:
    def __init__(self, name):
        self.name = name
        self.calls = []
        self.error = None
        self.incoming = None
        self.question = self.answer = None
        self.asking = False

    def decide(self, items):
        if not self.calls:
            return "register_session", {"title": "Shared lab", "tags": [self.name + "-native"]}
        if (self.calls[-1] == "register_session" and not self.asking
                and not any(i.get("type") == "agent_message" for i in items)):
            return None
        if self.asking and self.calls[-1] == "register_session":
            return "list_sessions", {"query": "bob-native"}
        if self.calls[-1] == "list_sessions":
            result = last_output(items)
            matches = set(re.findall(r'"mailbox_id"\s*:\s*"([a-f0-9-]{36})"', result))
            if len(matches) != 1 or "bob-native" not in result:
                raise ValueError("Expected exactly one semantic recipient")
            a, b = secrets.randbelow(900) + 100, secrets.randbelow(900) + 100
            tag = secrets.token_hex(12)
            self.question = f"fixture-{tag} {a}+{b}"
            self.answer = f"result-{tag} {a+b}"
            return "send_message", {"target": matches.pop(), "body": self.question, "request_id": "one"}
        if self.calls[-1] in ("register_session", "send_message"):
            hints = [i for i in items if i.get("type") == "agent_message"]
            match = re.search(r"read_message message_id=([a-f0-9-]{36})", json.dumps(hints))
            if not match:
                return None
            self.incoming = match.group(1)
            return "read_message", {"message_id": self.incoming}
        if self.calls[-1] == "read_message":
            text = last_output(items)
            if self.name == "bob":
                parsed = re.search(r"fixture-([a-f0-9]{24}) (\d{3})\+(\d{3})", text)
                if not parsed:
                    raise ValueError("Missing challenge in read result")
                tag, a, b = parsed.groups()
                self.answer = f"result-{tag} {int(a)+int(b)}"
                return "reply_message", {"message_id": self.incoming, "request_id": "response",
                                         "body": self.answer}
            if not self.answer or self.answer not in text:
                raise ValueError("Wrong answer in read result")
            return "ack_message", {"message_id": self.incoming}
        if self.calls[-1] == "reply_message":
            return "ack_message", {"message_id": self.incoming}
        return None

    def model(self):
        scenario = self

        class Model(MockResponses):
            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                response = {"id": "resp_" + uuid.uuid4().hex, "output": []}
                frames = [{"type": "response.created", "response": response}]
                try:
                    call = scenario.decide(data["input"])
                    if call:
                        name, args = call
                        scenario.calls.append(name)
                        item = {"type": "function_call", "call_id": "call_" + name, "id": "fc_" + name,
                                "name": name, "namespace": "mcp__lab_mailbox", "arguments": json.dumps(args)}
                        frames.append({"type": "response.output_item.done", "item": item})
                except (ValueError, KeyError, TypeError) as exc:
                    scenario.error = exc
                frames.append({"type": "response.completed", "response": {**response, "status": "completed"}})
                body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in frames).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        return Model


class Endpoint:
    def __init__(self, store, scenario, events, rpc, cwd, allow):
        self.store, self.scenario, self.events = store, scenario, events
        self.rpc, self.cwd, self.allow = rpc, cwd, allow

    def completed(self):
        self.rpc("thread/loaded/list")
        if self.scenario.error:
            raise self.scenario.error
        return sum(e["method"] == "turn/completed" for e in self.events)

    def start(self):
        thread = self.rpc("thread/start", cwd=self.cwd, ephemeral=False)["thread"]
        if thread["modelProvider"] != "probe":
            raise RuntimeError("Loopback provider required")
        self.tid = thread["id"]
        self.rpc("turn/start", threadId=self.tid, input=[{"type": "text", "text": "register"}])
        wait(lambda: self.completed() >= 1, "registration")
        with self.store.reader() as db:
            self.owner = self.store.identity(db, self.tid)
        manage(self.store, self.allow, "allow", self.owner)
        return True

    def discover(self):
        tag = "alice-native" if self.scenario.name == "bob" else "bob-native"
        wait(lambda: len(self.store.search(tag)["sessions"]) == 1, "encrypted directory")
        return True

    def ask(self):
        if self.scenario.name != "alice":
            raise ValueError("Only Alice initiates")
        self.scenario.asking = True
        self.rpc("turn/start", threadId=self.tid, input=[{"type": "text", "text": "ask peer"}])
        return True

    def verify(self):
        alice = self.scenario.name == "alice"
        turns = 3 if alice else 2
        wait(lambda: self.completed() >= turns, "automatic turn")

        def confirmed():
            rows = self.store.history(self.tid)["messages"]
            return len(rows) == 2 and all(r["acked_at"] for r in rows)

        wait(confirmed, "both receipts")
        first, second = self.store.history(self.tid)["messages"]
        users = sum(e["method"] == "item/started" and e["params"]["item"]["type"] == "userMessage"
                    for e in self.events)
        if (users != turns - 1 or self.completed() != turns or first["id"] != second["reply_to"]
                or second["body"] != self.scenario.answer or self.scenario.calls[-1] != "ack_message"
                or self.scenario.incoming != (second if alice else first)["id"]):
            raise RuntimeError("Wrong direction, turn count, answer, or correlation")
        return {"turns": turns, "user": users, "calls": self.scenario.calls, "receipts": 2}


@contextmanager
def endpoint(replica, name):
    scenario, events = Scenario(name), []
    database = Path(replica.store.path).resolve()
    allow = database.parent / f"{name}.allow"
    config = "[features]\nmulti_agent_v2=true\nwake_on_agent_messages=true\nplugins=false"
    for tool in ("register_session", "list_sessions", "send_message", "read_message", "reply_message", "ack_message"):
        config += f'\n[mcp_servers.lab_mailbox.tools.{tool}]\napproval_mode="approve"'
    env = {"AGENT_MAIL_CODEX_BIN": shutil.which("codex"), "AGENT_MAIL_CODEX_DB": str(database),
           "AGENT_MAIL_CODEX_ALLOW": str(allow), "AGENT_MAIL_CODEX_BUDGET": "1"}
    with client(shutil.which("agent-mail-codex"), database, flags=[],
                handler=scenario.model(), events=events, extra_config=config, extra_env=env,
                watchdog_seconds=115) as (_, cwd, rpc):
        yield Endpoint(replica.store, scenario, events, rpc, cwd, allow)


def run_local(root, workerd):
    from device_live import online

    from worker.probe import serve

    a, b = [Replica(Mailboxes(root / n), Device.generate(), "lab") for n in ("alice", "bob")]
    for src, dst in ((a, b), (b, a)):
        directory.pair(src, dst.device_card, dst.device_card.fingerprint, share_all=True)
    users = {secrets.token_urlsafe(32): {"tenant": r.tenant, "device": r.device} for r in (a, b)}
    ta, tb = users
    with (serve(users, workerd) as url, online(a, url, ta), online(b, url, tb),
          endpoint(a, "alice") as alice, endpoint(b, "bob") as bob, ThreadPoolExecutor(2) as pool):
        for action in ("start", "discover", "ask", "verify"):
            jobs = [pool.submit(getattr(peer, action)) for peer in ((alice,) if action == "ask" else (alice, bob))]
            print(action, [job.result() for job in jobs], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workerd", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        run_local(Path(tmp), args.workerd)
