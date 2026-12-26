"""End-to-end receiver check using a temporary App Server, independent proxy and mock model."""
import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

from board_probe import MockResponses, client

from agent_mail.local_store import Mailboxes


def main(codex):
    events, inputs = [], []

    class Recorder(MockResponses):
        def observe(self, data):
            inputs.append(json.loads(data)["input"])

    with client(codex, None, flags=["--enable", "multi_agent_v2", "--enable", "wake_on_agent_messages"],
                handler=Recorder, events=events, separate=True, watchdog_seconds=65) as (_, cwd, pair):
        rpc = pair[0]
        thread = rpc("thread/start", cwd=cwd, ephemeral=False)["thread"]
        if thread["modelProvider"] != "probe":
            raise RuntimeError("Unexpected model provider")
        tid = thread["id"]
        db = Path(cwd, "messages.db")
        store = Mailboxes(db)
        sender = str(uuid.uuid4())
        store.register(sender, "same")
        target = store.register(tid, "same")["mailbox_id"]
        env = dict(os.environ, CODEX_HOME=cwd, CODEX_THREAD_ID=sender)
        cmd = [sys.executable, "-I", "-m", "agent_mail.adapters.codex.receive_mail", str(db),
               "--codex", codex, "--sock", str(Path(cwd, "app-server-control", "app-server-control.sock"))]

        def run(*args):
            raw = subprocess.check_output([*cmd, *args], env=env, timeout=20)
            return json.loads(raw)

        def wait(count):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                rpc("thread/loaded/list")
                turns = [e["params"]["turn"] for e in events if e["method"] == "turn/completed"]
                if len(turns) >= count:
                    if len(turns) != count or turns[-1]["status"] != "completed":
                        raise RuntimeError("Unexpected turn")
                    return
                time.sleep(.1)
            raise TimeoutError("No automatic turn")

        rpc("turn/start", threadId=tid, input=[{"type": "text", "text": "initial probe"}])
        wait(1)
        first = store.send(sender, "first", "1", target=target)["message_id"]
        status = run("--thread", tid)
        if status != {"mailbox": target, "unacknowledged": 1, "state": "idle"}:
            raise RuntimeError(status)
        with store.reader() as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='wakeups'").fetchone():
                raise RuntimeError("Read-only status modified delivery state")
        offline = store.register(str(uuid.uuid4()), "same")["mailbox_id"]
        store.send(sender, "offline", "offline", target=offline)
        if run("--mailbox", offline, "--deliver-one")["state"] != "notLoaded":
            raise RuntimeError("Tried to resume an unloaded thread")
        if run("--mailbox", target, "--deliver-one")["message_id"] != first:
            raise RuntimeError("Wrong destination")
        wait(2)
        if run("--thread", tid, "--deliver-one")["state"] != "noDueMail":
            raise RuntimeError("Duplicate delivery")
        other = rpc("thread/start", cwd=cwd, ephemeral=False)["thread"]
        if other["modelProvider"] != "probe" or other["id"] == tid:
            raise RuntimeError("Unexpected second thread")
        other_box = store.register(other["id"], "same")["mailbox_id"]
        rpc("turn/start", threadId=other["id"], input=[{"type":"text","text":"second probe"}])
        wait(3)
        proc = subprocess.Popen([*cmd, "--mailbox", offline, "--mailbox", target,
                                 "--mailbox", target, "--mailbox", other_box, "--watch"],
                                env=env, stdout=subprocess.PIPE)
        try:
            second = store.send(sender, "second", "2", target=target)["message_id"]
            wait(4)
            third = store.send(sender, "third", "3", target=other_box)["message_id"]
            wait(5)
        finally:
            proc.terminate()
            proc.wait(timeout=5)
            proc.stdout.close()
        for turn, mid in ((1, first), (3, second), (4, third)):
            mail = [i for i in inputs[turn] if i.get("type") == "agent_message" and mid in json.dumps(i)]
            if len(mail) != 1:
                raise RuntimeError("Missing or duplicated native notice")
        if second in json.dumps(inputs[4]) or third in json.dumps(inputs[3]):
            raise RuntimeError("Cross-thread leakage")
        completed = [e["params"]["threadId"] for e in events if e["method"] == "turn/completed"]
        if completed != [tid, tid, other["id"], tid, other["id"]]:
            raise RuntimeError("Unexpected turn routing")
        if any(m["fetched_at"] or m["acked_at"] for m in store.history(tid)["messages"]):
            raise RuntimeError("Delivery consumed mail")
        print("PASS: read-only check, offline isolation, one-shot, deduplication, one watcher for two same-name threads")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("codex", nargs="?", default="codex")
    main(parser.parse_args().codex)
