"""Exercise the installed Agent Mail stdio launcher with an isolated original Codex."""
import argparse
import json
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from board_probe import MockResponses, client

from agent_mail.local_store import Mailboxes


def run(binary, root, busy=False):
    db = root / "mail.db"
    acl = root / "allow.json"
    store = Mailboxes(db)
    store.register("sender", "fixture")
    events, requests = [], []
    secret = uuid.uuid4().hex
    launcher = shutil.which("agent-mail-codex")
    if not launcher:
        raise RuntimeError("Run uv sync --locked first")
    env = {"AGENT_MAIL_CODEX_BIN": str(binary), "AGENT_MAIL_CODEX_DB": str(db),
           "AGENT_MAIL_CODEX_ALLOW": str(acl), "AGENT_MAIL_CODEX_BUDGET": "1",
           "AGENT_MAIL_CODEX_HOURLY_BUDGET": "1"}

    class Model(MockResponses):
        def observe(self, data):
            requests.append(json.loads(data)["input"])
            if busy and len(requests) == 1:
                time.sleep(1.5)

    config = ("[features]\nplugins = false\nmulti_agent_v2 = true\nwake_on_agent_messages = true"
              "\n[analytics]\nenabled = false")
    original = subprocess.Popen

    def spawn(argv, **kwargs):
        if argv == [launcher, "app-server"]:
            argv = [launcher, "-c", "features.code_mode_host=true",
                    "-c", "features.windows_sandbox_service=true", "app-server", "--analytics-default-enabled"]
        return original(argv, **kwargs)

    launcher_api = SimpleNamespace(**{**vars(subprocess), "Popen": spawn})
    with patch("board_probe.subprocess", launcher_api), client(
                launcher, db, flags=[], handler=Model, events=events, extra_config=config,
                extra_env=env, watchdog_seconds=35) as (_, cwd, rpc):
        thread = rpc("thread/start", cwd=cwd, ephemeral=False)["thread"]
        if thread["modelProvider"] != "probe":
            raise RuntimeError("Expected loopback provider")
        tid = thread["id"]
        target = store.register(tid, "target")["mailbox_id"]

        def completed():
            rpc("thread/loaded/list")
            return sum(e["method"] == "turn/completed" for e in events)

        def wait_for(n):
            until = time.monotonic() + 10
            while completed() < n:
                if time.monotonic() > until:
                    with store.reader() as conn:
                        print("leases", [tuple(row) for row in conn.execute("SELECT attempts,accepted_at FROM wakeups")])
                    raise TimeoutError("Expected native turn")
                time.sleep(.08)

        rpc("turn/start", threadId=tid, input=[{"type": "text", "text": "start"}])
        if busy:
            until = time.monotonic() + 10
            while not requests and time.monotonic() < until:
                time.sleep(.02)
            if not requests:
                raise RuntimeError("Model did not start")
            acl.write_text(json.dumps([tid]), encoding="utf8")
            mid = store.send("sender", secret, "1", target=target)["message_id"]
            time.sleep(.7)
            with store.reader() as conn:
                if completed() or conn.execute("SELECT 1 FROM wakeups").fetchone():
                    raise RuntimeError("Mail dispatched while busy")
        else:
            wait_for(1)
            mid = store.send("sender", secret, "1", target=target)["message_id"]
            time.sleep(1)
            if completed() != 1:
                raise RuntimeError("Wake without authorization")
            acl.write_text(json.dumps([tid]), encoding="utf8")
        wait_for(2)
        if not any(i["type"] == "agent_message" and mid in json.dumps(i) for i in requests[-1]):
            raise RuntimeError("Native message missing")
        if secret in json.dumps(requests):
            raise RuntimeError("Body leaked")
        store.send("sender", secret, "2", target=target)
        time.sleep(1)
        if completed() != 2:
            raise RuntimeError("Budget exceeded")
        if sum(e["method"] == "item/started" and e["params"]["item"]["type"] == "userMessage"
               for e in events) != 1:
            raise RuntimeError("Extra user message")
        with store.reader() as conn:
            row = conn.execute("""SELECT accepted_at,fetched_at,acked_at FROM wakeups w
                JOIN messages m ON m.id=w.message_id WHERE m.id=?""", (mid,)).fetchone()
            if not row or row["accepted_at"] is None or row["fetched_at"] or row["acked_at"]:
                raise RuntimeError("Unexpected acceptance or read status")
        print("PASS", "busy deferred" if busy else "dynamic allowlist",
              "idle agent_message, 2 turns, 1 user item, budget, no read or ack")
    broken = root / "invalid.db"
    broken.write_text("invalid")
    env["AGENT_MAIL_CODEX_DB"] = str(broken)
    with client(launcher, None, flags=[], extra_env=env) as (_, _, rpc):
        rpc("thread/loaded/list")
        print("PASS damaged mailbox fallback")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--codex", default=shutil.which("codex"))
    parser.add_argument("--busy", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        run(Path(args.codex), Path(folder), args.busy)
