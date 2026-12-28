"""Verify an unopened DSH session on a disposable local Web or Desktop profile."""
import argparse
import json
import os
import queue
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path

from dsh_live import Mock, Peer, verify


def run(root, binary, desktop, api, experiment=None):
    home = root / "home"
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(
        ("DSH", "DEEPSEEK", "ANTHROPIC", "OPENAI", "CLAUDE", "AGENT_MAIL", "CODEX", "ELECTRON_RUN_AS_NODE"))}
    env.update(DSH_HOME=str(home), DSH_TELEMETRY_MODE="DISABLED", AGENT_TEST_KEY="local-only",
               HOME=str(root), USERPROFILE=str(root), APPDATA=str(root / "roaming"),
               LOCALAPPDATA=str(root / "local"), NO_PROXY="localhost,127.0.0.1")
    model = f"""- id: llm-pi-ai
  config:
    providers:
      probe-local:
        apiKeyEnv: AGENT_TEST_KEY
        api: openai-completions
        baseURL: http://127.0.0.1:{api.server_port}/v1
        models:
          - id: mock
- id: agent-default-model
  config:
    provider: probe-local
    model: mock
"""
    patch = root / "model.yml"
    patch.write_text(model, encoding="utf8")
    dsh = shutil.which("dsh")
    ids = ["session-" + str(uuid.uuid4()) for _ in range(2)]
    if experiment:
        ids[0] += "-bob-tag"
    with subprocess.Popen([dsh, "sdk", "--patch", str(patch)], cwd=root, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True, encoding="utf8") as sdk:
        def rpc(method, **params):
            print(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}),
                  file=sdk.stdin, flush=True)
            for line in sdk.stdout:
                frame = json.loads(line)
                if frame.get("id") == 1:
                    verify("result" in frame, "SDK failed: " + method)
                    return
            raise RuntimeError("SDK exited before " + method)

        rpc("initialize", cwd=str(root), provider="probe-local", model="mock")
        for sid, title in zip(ids, ("Target", "Unselected"), strict=True):
            rpc("session/prompt", sessionId=sid, contentBlocks=[{"type": "text", "text": title}])
            rpc("session/wait", sessionId=sid)
        sdk.stdin.close()
        sdk.wait(12)
    verify(len(api.requests) == 2, f"Expected two seed turns, got {len(api.requests)}")
    db = root / "agent-mail.sqlite3"
    trace = root / "events"
    observer = root / "observe.mjs"
    observer.write_text("""
import {appendFileSync} from 'node:fs'
export const name = 'probe-observe'
export const inject = ['agents']
export function apply(ctx) {
  const record = agent => appendFileSync(new URL('./events', import.meta.url), agent.id + '\\n')
  ctx.agents.list().forEach(record)
  ctx.on('agent/created', ({agent}) => record(agent))
}
""", encoding="utf8")
    plugin = Path(__file__).resolve().parents[1] / "plugins/deepseek/index.mjs"
    entries = [
        {"id": "probe-observe", "name": observer.as_posix()},
        {"id": "agent-mail", "name": plugin.as_posix(), "config": {
            "database": str(db), "binary": str(binary), "wakeSessions": ids[:1], "maxWakes": 1}},
    ]
    profile = home / "profiles" / ("desktop" if desktop else "web")
    profile.mkdir(parents=True, exist_ok=True)
    (profile / "cordis.patch.yml").write_text(
        model + "- id: session-title-llm\n  disabled: true\n- insert: " + json.dumps(entries) + "\n",
        encoding="utf8")
    command = ([str(desktop), "--user-data-dir=" + str(root / "electron"), "--disable-background-networking"]
               if desktop else [dsh, "web", "--host", "127.0.0.1", "--port", "0", "--no-open"])
    log = root / "runtime.log"
    if experiment:
        return experiment(root, binary, api, ids, command, env, trace)
    with log.open("w") as output:
        proc = subprocess.Popen(command, env=env, cwd=root, stdout=output, stderr=output,
                                start_new_session=os.name != "nt")
    peer = None
    try:
        deadline = time.monotonic() + 25
        while True:
            if db.exists():
                with closing(sqlite3.connect(db)) as conn:
                    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='wakeups'").fetchone():
                        rows = conn.execute("SELECT id, thread FROM sessions").fetchall()
                        if rows:
                            break
            if proc.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError("No cold mailbox")
            time.sleep(.2)
        verify(len(rows) == 1 and rows[0][1] == "deepseek:" + ids[0], "Unexpected mailbox")
        peer = Peer(db, env, binary)
        peer.send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "probe", "version": "1"}}, 1)
        peer.frames.get(timeout=10)
        peer.send("notifications/initialized", {})
        verify(not trace.exists() and len(api.requests) == 2, "Agent activated before delivery")
        print("PASS one watched mailbox, zero live agents", flush=True)
        api.mid = peer.call("send_message", target=rows[0][0], request_id="test",
                            body="PRIVATE-" + secrets.token_hex(12))["message_id"]
        try:
            event = peer.frames.get(timeout=25)
        except queue.Empty as error:
            raise RuntimeError(f"No reply from restored session. Model steps: {api.steps}") from error
        answer = peer.call("read_message", **event["params"]["meta"])["message"]
        verify(answer["reply_to"] == api.mid and answer["body"] == "DSH-ANSWER", "Wrong reply")
        peer.call("ack_message", message_id=answer["id"])
        deadline = time.monotonic() + 8
        while len(api.steps) < 4 and time.monotonic() < deadline:
            time.sleep(.1)
        verify(api.steps == [(0, False), (1, True), (2, True), (3, True)], "Wrong model activity")
        verify(trace.read_text().splitlines() == ids[:1], "Unexpected agent restoration")
        with closing(sqlite3.connect(db)) as conn:
            checks = conn.execute("SELECT attempts,accepted_at IS NOT NULL,fetched_at IS NOT NULL,"
                                  "acked_at IS NOT NULL FROM messages JOIN wakeups ON message_id=id").fetchall()
        verify(checks == [(1, 1, 1, 1)] * 2, "Missing receipt")
        print("PASS cold restore, one Agent, two ACKs, no extra prompt", flush=True)
    finally:
        for line in log.read_text(errors="replace").splitlines():
            if "[agent-mail]" in line:
                print(line[:160])
        if proc.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False)
            else:
                import signal
                os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=10)
        if peer:
            peer.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("--desktop", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="dsh-cold-") as temp, ThreadingHTTPServer(("127.0.0.1", 0), Mock) as api:
        api.requests, api.steps, api.mid = [], [], "unset"
        threading.Thread(target=api.serve_forever, daemon=True).start()
        try:
            run(Path(temp), args.binary.resolve(strict=True), args.desktop and args.desktop.resolve(strict=True), api)
        finally:
            api.shutdown()
