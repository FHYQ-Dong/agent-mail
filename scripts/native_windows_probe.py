"""Stock Codex processes sharing a temporary CODEX_HOME and one Agent Mail database."""
import argparse
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path

from board_probe import MockResponses, connect

from agent_mail.local_store import Mailboxes


@contextmanager
def window(root, binary, db, acl, shared=False):
    env = dict(os.environ, CODEX_HOME=str(root), AGENT_MAIL_CODEX_DB=str(db),
               AGENT_MAIL_CODEX_BIN=str(binary), AGENT_MAIL_CODEX_ALLOW=str(acl),
               AGENT_MAIL_CODEX_BUDGET="1")
    for key in ("CODEX_THREAD_ID", "OPENAI_API_KEY", "CODEX_API_KEY", "AGENT_MAIL_TOKEN",
                "AGENT_MAIL_CODEX_HOURLY_BUDGET"):
        env.pop(key, None)
    if shared:
        env["AGENT_MAIL_CODEX_HOURLY_BUDGET"] = "1"
    with subprocess.Popen([shutil.which("agent-mail-codex"), "app-server"], env=env, cwd=root,
                          stdin=-1, stdout=-1, stderr=-3) as proc:
        timer = threading.Timer(55, proc.kill)
        timer.start()
        try:
            events = []
            yield proc, connect(proc, events), events
        finally:
            timer.cancel()
            if not proc.stdin.closed:
                proc.stdin.close()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


def turns(window, tid):
    _, rpc, events = window
    rpc("thread/loaded/list")
    return sum(e["method"] == "turn/completed" and e["params"]["threadId"] == tid for e in events)


def wait_turn(window, tid, n):
    until = time.monotonic() + 8
    while turns(window, tid) != n:
        if time.monotonic() > until:
            raise RuntimeError(f"Expected {n} completed turns, observed {turns(window, tid)}")
        time.sleep(.1)


def start(window, root, store):
    _, rpc, _ = window
    thread = rpc("thread/start", cwd=str(root), ephemeral=False)["thread"]
    if thread["modelProvider"] != "probe":
        raise RuntimeError("Expected loopback provider")
    tid = thread["id"]
    box = store.register(tid, "receiver")["mailbox_id"]
    rpc("turn/start", threadId=tid, input=[{"type": "text", "text": "fixture"}])
    wait_turn(window, tid, 1)
    return tid, box


def disconnect(proc, failure):
    if failure == "output":
        proc.stdout.close()
        proc.stdin.write(b'{"id":987654,"method":"thread/loaded/list","params":{}}\n')
        proc.stdin.flush()
    elif failure == "launcher":
        proc.kill()
        proc.stdin.close()
        proc.stdout.close()
    else:
        proc.stdin.close()
    proc.wait(timeout=8)
    print("Writer disconnected", failure, "exit", proc.returncode)


def run(root, binary, port, requests, failure, shared):
    (root / "config.toml").write_text(f"""model_provider = "probe"
model = "gpt-5.4"
[features]
plugins = false
multi_agent_v2 = true
wake_on_agent_messages = true
[model_providers.probe]
name = "probe"
base_url = "http://127.0.0.1:{port}/v1"
wire_api = "responses"
""", encoding="utf8")
    db = root / "mail.db"
    acl = root / "allow.json"
    store = Mailboxes(db)
    store.register("sender", "fixture")

    def send(box):
        return store.send("sender", "private fixture", str(uuid.uuid4()), target=box)["message_id"]

    with window(root, binary, db, acl, shared) as second:
        with window(root, binary, db, acl, shared) as first:
            a, x = start(first, root, store)
            b, y = start(second, root, store)
            try:
                second[1]("thread/resume", threadId=a, cwd=str(root))
            except RuntimeError as error:
                if "already has an active writer" not in str(error):
                    raise
                print("PASS active writer conflict")
            else:
                raise RuntimeError("Two writers allowed, re-evaluate ownership")
            acl.write_text(json.dumps([a, b]))
            time.sleep(.75)
            acl.write_text("[]")
            time.sleep(.75)
            first_mid, second_mid = send(x), send(y)
            time.sleep(1.25)
            if turns(first, a) != 1 or turns(second, b) != 1:
                raise RuntimeError("Wake after removing allowlist entries")
            print("PASS both windows honor live revocation")
            acl.write_text(json.dumps([a, b]))
            if shared:
                until = time.monotonic() + 8
                while turns(first, a) + turns(second, b) == 2:
                    if time.monotonic() >= until:
                        raise RuntimeError("Neither window woke")
                    time.sleep(.1)
                time.sleep(1.25)
                if turns(first, a) + turns(second, b) != 3:
                    raise RuntimeError("Shared budget exceeded")
                with store.transaction() as conn:
                    if conn.execute("SELECT count(*) FROM wakeups").fetchone()[0] != 1:
                        raise RuntimeError("Unexpected lease count")
                    if conn.execute("UPDATE native_wake_budget SET spent=spent-3601").rowcount != 1:
                        raise RuntimeError("Expected one reservation")
                print("PASS shared hourly limit across two active processes")
            wait_turn(first, a, 2)
            wait_turn(second, b, 2)
            with store.reader() as conn:
                rows = conn.execute("SELECT message_id,attempts,accepted_at FROM wakeups").fetchall()
                if {r[0] for r in rows} != {first_mid, second_mid} or any(r[1] != 1 or not r[2] for r in rows):
                    raise RuntimeError("Lost or duplicate acceptance")
            if shared:
                print("PASS deferred delivery after simulated expiry")
                return
            print("PASS budget 1 per process permits 2 across 2 windows")
            third_mid = send(x)
            time.sleep(1.25)
            if turns(first, a) != 2:
                raise RuntimeError("Exceeded process budget")
            disconnect(first[0], failure)
        with window(root, binary, db, acl) as replacement:
            until = time.monotonic() + 8
            while True:
                try:
                    thread = replacement[1]("thread/resume", threadId=a, cwd=str(root))["thread"]
                    break
                except RuntimeError as exc:
                    if "already has an active writer" not in str(exc) or time.monotonic() > until:
                        raise
                    time.sleep(.25)
            if thread["id"] != a or thread["modelProvider"] != "probe":
                raise RuntimeError("Incorrect thread or provider")
            wait_turn(replacement, a, 1)
            if not any(i["type"] == "agent_message" and third_mid in json.dumps(i) for i in requests[-1]):
                raise RuntimeError("Missing resumed notification")
            print("PASS writer exit, explicit resume and backlog delivery with fresh process budget")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--codex", type=Path, default=shutil.which("codex"))
    scenario = parser.add_mutually_exclusive_group()
    scenario.add_argument("--failure", choices=("input", "output", "launcher"), default="input")
    scenario.add_argument("--shared-hourly", action="store_true")
    args = parser.parse_args()
    requests = []

    class Model(MockResponses):
        def observe(self, data):
            requests.append(json.loads(data)["input"])

    with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1", 0), Model) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            run(Path(folder), args.codex, server.server_port, requests, args.failure, args.shared_hourly)
            if "private fixture" in json.dumps(requests):
                raise RuntimeError("Body appeared in model context")
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
