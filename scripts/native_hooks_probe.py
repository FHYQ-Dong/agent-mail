"""Exercise reviewed, temporary hook definitions in stock Codex, using a local mock."""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

from board_probe import MockResponses, connect

from agent_mail.local_store import Mailboxes
from agent_mail.native_hooks import configuration


def run(root, codex):
    db = root / "mail test.db"
    store = Mailboxes(db)
    store.register("source", "Lab")
    requests, events, messages = [], [], []
    marker = uuid.uuid4().hex

    def send():
        messages.append(store.send("source", marker, str(uuid.uuid4()), target=target)["message_id"])

    class Model(MockResponses):
        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(data["input"])
            if len(requests) == 1:
                send()
            response = {"id": "resp_" + uuid.uuid4().hex, "output": []}
            frames = [{"type": "response.created", "response": response}]
            if len(requests) == 2:
                match = re.search(r"read_message message_id=([a-f0-9-]{36})", json.dumps(data["input"]))
                if match:
                    item = {"type": "function_call", "call_id": "call_mock", "id": "fc_mock",
                            "name": "read_message", "namespace": "mcp__session_mail",
                            "arguments": json.dumps({"message_id": match.group(1)})}
                    frames.append({"type": "response.output_item.done", "item": item})
            frames.append({"type": "response.completed", "response": {**response, "status": "completed"}})
            body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in frames).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as http:
        threading.Thread(target=http.serve_forever, daemon=True).start()
        hooks = configuration(db, continue_once=True)
        (root / "hooks.json").write_text(json.dumps(hooks), encoding="utf8")
        (root / "config.toml").write_text(f"""model_provider = "probe"
model = "gpt-5.4"
[model_providers.probe]
name = "probe"
base_url = "http://127.0.0.1:{http.server_port}/v1"
wire_api = "responses"
[features]
plugins = false
[mcp_servers.session_mail]
command = {json.dumps(sys.executable)}
args = {json.dumps(["-I", "-m", "agent_mail.lab_mailbox", str(db)])}
required = true
[mcp_servers.session_mail.tools.read_message]
approval_mode = "approve"
""", encoding="utf8")
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("AGENT_MAIL_")}
        env["CODEX_HOME"] = str(root)
        for key in ("CODEX_THREAD_ID", "OPENAI_API_KEY", "CODEX_API_KEY"):
            env.pop(key, None)
        command = [codex, "app-server"]
        with subprocess.Popen(command, env=env, cwd=root, stdin=-1, stdout=-1, stderr=-3) as proc:
            timer = threading.Timer(35, proc.kill)
            timer.start()
            try:
                rpc = connect(proc, events)
                declared = rpc("hooks/list", cwds=[str(root)])["data"][0]["hooks"]
                expected = hooks["hooks"]["Stop"][0]["hooks"][0]["command"]
                if len(declared) != len(hooks["hooks"]):
                    raise RuntimeError("Unexpected hook definitions")
                with (root / "config.toml").open("a", encoding="utf8") as f:
                    for entry in declared:
                        if (not (root / "hooks.json").samefile(entry["sourcePath"])
                                or entry["command"] != expected):
                            raise RuntimeError("Refusing unexpected hook source")
                        f.write(f'[hooks.state.{json.dumps(entry["key"])}]\n')
                        f.write(f'trusted_hash = {json.dumps(entry["currentHash"])}\n')
                thread = rpc("thread/start", cwd=str(root), ephemeral=False)["thread"]
                if thread["modelProvider"] != "probe":
                    raise RuntimeError("Local model required")
                tid = thread["id"]
                target = store.register(tid, "Test")["mailbox_id"]

                def turn():
                    turn_id = rpc("turn/start", threadId=tid, input=[{"type": "text", "text": "fixture"}])["turn"]["id"]
                    while True:
                        rpc("thread/loaded/list")
                        for e in events:
                            if "id" in e:
                                raise RuntimeError(f"Unexpected host request {e['method']}")
                            if e["method"] == "turn/completed" and e["params"]["turn"]["id"] == turn_id:
                                if e["params"]["turn"]["status"] != "completed":
                                    raise RuntimeError("Failed turn")
                                return
                        time.sleep(.08)

                def check(start):
                    mid = messages[-1]
                    matches = [item for batch in requests[start:] for item in batch
                               if item["type"] == "message" and mid in json.dumps(item)]
                    if not matches:
                        print("hook events", [e["params"] for e in events if "hook" in e["method"].lower()][-2:])
                        raise RuntimeError(f"No notice in {len(requests) - start} requests")
                    if marker in json.dumps(matches):
                        raise RuntimeError("Body leaked in notification")
                    print("notice roles", [item.get("role") for item in matches])
                    expected = "developer" if start else "user"
                    if any(item.get("role") != expected for item in matches):
                        raise RuntimeError("Unexpected notification role")
                    if not start:
                        outputs = [i for i in requests[-1] if i["type"] == "function_call_output"]
                        state = store.history(tid)["messages"][0]
                        if (marker in json.dumps(requests[:2]) or marker not in json.dumps(outputs)
                                or not state["fetched_at"] or state["acked_at"]):
                            raise RuntimeError("Model-triggered MCP read failed")
                        return
                    if store.history(tid)["messages"][-1]["fetched_at"]:
                        raise RuntimeError("Read before tool invocation")
                    result = rpc("mcpServer/tool/call", threadId=tid, server="session_mail",
                                 tool="read_message", arguments={"message_id": mid})
                    if result.get("isError") or marker not in json.dumps(result):
                        raise RuntimeError("MCP read failed")
                    if store.history(tid)["messages"][-1]["acked_at"]:
                        raise RuntimeError("Receipt before processing")

                turn()
                check(0)
                count = len(requests)
                send()
                time.sleep(1)
                if len(requests) != count:
                    raise RuntimeError("Unexpected idle wake")
                turn()
                check(count)
                users = sum(e["method"] == "item/started" and e["params"]["item"]["type"] == "userMessage"
                            for e in events)
                print("requests", len(requests), "users", users)
                if count != 3 or len(requests) != 4 or users != 2:
                    raise RuntimeError("Unexpected continuation or user turn count")
                print("PASS busy continuation, model-triggered MCP read, idle deferred until next prompt")
            finally:
                proc.stdin.close()
                timer.cancel()
                try:
                    proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    proc.kill()
                http.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--codex", default="codex")
    with tempfile.TemporaryDirectory() as folder:
        run(Path(folder), parser.parse_args().codex)
