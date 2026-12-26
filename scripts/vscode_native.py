"""Windows VS Code smoke test with cached, unmodified VSIX and isolated loopback model."""
import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from agent_mail.local_store import Mailboxes
from agent_mail.sync import daemon, directory
from agent_mail.sync.client import client, exchange
from agent_mail.sync.crypto import Device
from agent_mail.sync.replica import Replica
from agent_mail.wake_cli import manage
from worker.probe import serve

START = "MAIL-NATIVE-START"
READY = "MAIL-NATIVE-READY"
ACK = "MAIL-NATIVE-ACK"


class Model(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        items = payload.get("input", [])
        self.server.inputs.append(items)
        wake = any(i.get("type") == "agent_message" for i in items if isinstance(i, dict))
        text = ACK if wake or self.server.steps else READY
        print("Local response", text, flush=True)
        item = {"id": "msg_" + uuid.uuid4().hex, "type": "message", "role": "assistant",
                "status": "completed", "content": [{"type": "output_text", "text": text, "annotations": []}]}
        response = {"id": "resp_" + uuid.uuid4().hex, "output": []}
        frames = [{"type": "response.created", "response": response},
                  {"type": "response.output_item.added", "output_index": 0, "item": {**item, "content": []}},
                  {"type": "response.output_text.delta", "item_id": item["id"], "output_index": 0,
                   "content_index": 0, "delta": text},
                  {"type": "response.output_item.done", "output_index": 0, "item": item},
                  {"type": "response.completed", "response": {**response, "status": "completed", "output": [item]}}]
        if self.server.remote and (wake or self.server.steps) and len(self.server.steps) < 3:
            hints = [i for i in items if i.get("type") == "agent_message"]
            match = re.search(r"read_message message_id=([a-f0-9-]{36})", json.dumps(hints))
            outputs = [i for i in items if i.get("type") == "function_call_output"]
            if match and (not self.server.steps or self.server.secret in json.dumps(outputs)):
                name = ["read_message", "reply_message", "ack_message"][len(self.server.steps)]
                args = {"message_id": match.group(1)}
                if name == "reply_message":
                    args.update(body="response-" + self.server.secret, request_id="fixture-reply")
                self.server.steps.append(name)
                tool = {"type": "function_call", "call_id": "call_" + name, "id": "fc_" + name,
                        "name": name, "namespace": "mcp__session_mail", "arguments": json.dumps(args)}
                frames = [frames[0], {"type": "response.output_item.done", "item": tool},
                          {"type": "response.completed", "response": {**response, "status": "completed"}}]
                print("Local tool request", name, flush=True)
        body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in frames).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def until(fn, label, timeout=25):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = fn()
        if value:
            return value
        time.sleep(.18)
    raise TimeoutError(label)


def extract(archive, root):
    with zipfile.ZipFile(archive) as src:
        package = json.loads(src.read("extension/package.json"))
        if (package["publisher"], package["name"]) != ("openai", "chatgpt") or not re.fullmatch(
            r"[0-9]+\.[0-9]+\.[0-9]+", package["version"]
        ):
            raise ValueError("Unexpected extension")
        dest = root / "extensions" / ("openai.chatgpt-" + package["version"])
        for entry in src.infolist():
            if not entry.filename.startswith("extension/") or entry.is_dir():
                continue
            relative = entry.filename[len("extension/"):]
            parts = relative.split("/")
            if (":" in relative or "\\" in relative or any(
                not part or part.endswith((".", " ")) or Path(part).is_reserved() for part in parts
            )):
                raise ValueError("Unsafe VSIX path")
            path = dest.joinpath(*parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            with src.open(entry) as source, path.open("xb") as output:
                shutil.copyfileobj(source, output)
    print("Unmodified VSIX", package["version"], flush=True)
    return dest / "bin/windows-x86_64/codex.exe"


def prepare(root, binary, port, file_config):
    home = root / "codex"
    home.mkdir()
    user = root / "profile/User"
    user.mkdir(parents=True)
    launcher = shutil.which("agent-mail-codex")
    if not launcher or not binary.is_file():
        raise RuntimeError("Missing launcher or Codex binary")
    settings = {"chatgpt.cliExecutable": launcher, "workbench.startupEditor": "none",
                "extensions.autoUpdate": False, "extensions.autoCheckUpdates": False,
                "update.mode": "none", "telemetry.telemetryLevel": "off",
                "workbench.tips.enabled": False, "chat.disableAIFeatures": False}
    (user / "settings.json").write_text(json.dumps(settings), encoding="utf8")
    (user / "keybindings.json").write_text(json.dumps([
        {"key": "ctrl+alt+f8", "command": "chatgpt.openSidebar"}]), encoding="utf8")
    db = root / "mail.db"
    (home / "config.toml").write_text(f'''model_provider = "fixture"
model = "gpt-5.4"
[windows]
sandbox = "unelevated"
[features]
plugins = false
multi_agent_v2 = true
wake_on_agent_messages = true
[analytics]
enabled = false
[model_providers.fixture]
name = "Local"
base_url = "http://127.0.0.1:{port}/v1"
wire_api = "responses"
requires_openai_auth = false
[mcp_servers.session_mail]
command = {json.dumps(sys.executable)}
args = {json.dumps(["-I","-m","agent_mail.auto_mail",str(db),"--grace","1"])}
required = true
''', encoding="utf8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENAI_", "CODEX_", "VSCODE_", "AGENT_MAIL_"))}
    env.pop("ELECTRON_RUN_AS_NODE", None)
    env["CODEX_HOME"] = str(home)
    if file_config:
        Mailboxes(db)
        subprocess.run([shutil.which("agent-mail-wake"), str(db), "--allowlist", str(root / "allow.json"),
                        "configure", "--binary", str(binary)], env=env, check=True, stdout=subprocess.DEVNULL)
    else:
        env.update(AGENT_MAIL_CODEX_DB=str(db), AGENT_MAIL_CODEX_BIN=str(binary),
                   AGENT_MAIL_CODEX_ALLOW=str(root / "allow.json"), AGENT_MAIL_CODEX_BUDGET="1")
    return env


def setup_relay(root, workerd, stack):
    source = Replica(Mailboxes(root / "source.db"), Device.generate(), "preview")
    source.store.register("origin", "external sender")
    db, key = root / "mail.db", root / "test.device"
    Device.generate().save(key)
    dest = Replica(Mailboxes(db), Device.load(key), "preview")
    for a, b in ((source, dest), (dest, source)):
        directory.pair(a, b.device_card, b.device_card.fingerprint, share_all=True)
    users = {secrets.token_urlsafe(32): {"tenant": r.tenant, "device": r.device} for r in (source, dest)}
    ta, tb = users
    url = stack.enter_context(serve(users, workerd))
    api = stack.enter_context(client(url, ta))
    daemon.enable(db, key, dest.tenant, url, tb)
    exchange(source, api)
    with (root / "codex/config.toml").open("a", encoding="utf8") as config:
        for tool in ("read_message", "reply_message", "ack_message"):
            config.write(f'\n[mcp_servers.session_mail.tools.{tool}]\napproval_mode = "approve"\n')
    return source, api


def exercise(page, root, server, screenshot):
    page.wait_for_selector(".monaco-workbench", timeout=30000)
    page.wait_for_timeout(2600)
    page.keyboard.press("Control+Alt+F8")

    def editor():
        page.wait_for_timeout(150)
        for frame in page.frames:
            if frame == page.main_frame or frame.is_detached():
                continue
            box = frame.locator('[contenteditable="true"]').first
            if box.count() and box.is_visible():
                return frame, box
        return None

    try:
        try:
            frame, box = until(editor, "Codex sidebar composer", timeout=20)
            box.click(timeout=5000)
            body = frame.locator("body")
        except TimeoutError:
            # Electron may expose the embedded webview as an independent target.
            if not page.get_by_text("Codex", exact=True).first.is_visible():
                raise
            print("Webview outside frame tree. Using isolated sidebar input and screenshot.", flush=True)
            size = page.evaluate("({width:innerWidth,height:innerHeight})")
            page.mouse.click(size["width"] - 160, size["height"] - 120)
            body = None
        page.keyboard.insert_text(START)
        page.keyboard.press("Enter")
        until(lambda: server.inputs and START in json.dumps(server.inputs[0]), "initial model request")
        if body:
            until(lambda: READY in body.inner_text(timeout=2000), "initial visible response")
        time.sleep(1)
        sessions = list((root / "codex/sessions").rglob("rollout-*.jsonl"))
        if len(sessions) != 1:
            raise RuntimeError(f"Expected one isolated session, got {len(sessions)}")
        with sessions[0].open(encoding="utf8") as stream:
            tid = str(uuid.UUID(json.loads(stream.readline())["payload"]["id"]))
        store = Mailboxes(root / "mail.db")
        target = store.register(tid, "fixture")["mailbox_id"]
        manage(store, root / "allow.json", "allow", "title:fixture")
        if server.remote:
            source, api = server.remote

            def discovered():
                exchange(source, api)
                return any(x["mailbox_id"] == target for x in source.store.search("fixture")["sessions"])

            until(discovered, "directory delivery")
            mid = source.store.send("origin", server.secret, "test", target=target)["message_id"]
            exchange(source, api)
        else:
            store.register("origin", "origin")
            mid = store.send("origin", server.secret, "test", target=target)["message_id"]
        until(lambda: any(item.get("type") == "agent_message" and mid in json.dumps(item)
                          for items in server.inputs for item in items if isinstance(item, dict)),
              "native wake request")
        if body:
            until(lambda: ACK in body.inner_text(timeout=2000), "visible wake response")
        if server.remote:
            def answered():
                exchange(source, api)
                rows = source.store.history("origin")["messages"]
                return (len(rows) == 2 and rows[0]["acked_at"] and rows[1]["reply_to"] == mid
                        and rows[1]["body"] == "response-" + server.secret)

            until(answered, "encrypted reply and acknowledgment")
            reply = source.store.history("origin")["messages"][1]["id"]
            source.store.read_message("origin", reply)
            source.store.ack("origin", reply)
            exchange(source, api)
            until(lambda: all(r["acked_at"] for r in store.history(tid)["messages"]), "reply receipt")
            print("PASS encrypted request, automatic MCP sync, reply and both receipts")
        page.wait_for_timeout(1500)
        visible = body.inner_text(timeout=2000) if body else ""
        if body and (visible.count("You said:") != 1 or visible.count("ChatGPT said:") != 2
                     or visible.count(READY) != 1 or visible.count(ACK) != 1):
            raise RuntimeError("Unexpected user or assistant message count")
        if not body:
            print("PASS native wake in real extension. Inspect screenshot for rendering.")
            return
        print("PASS VS Code sidebar", {"user": visible.count("You said:"), "ready": visible.count(READY),
              "ack": visible.count(ACK), "hint_visible": mid in visible, "card": "Agent Message" in visible})
        if server.expand:
            details = frame.get_by_text(re.compile(r"^Worked for ")).first
            details.click(timeout=5000)
            page.wait_for_timeout(600)
            expanded = body.inner_text(timeout=2000)
            print("Expanded tools", {name: name in expanded for name in server.steps}, flush=True)
    except Exception:
        for f in page.frames:
            if not f.is_detached():
                try:
                    print("Fixture frame", f.locator("body").inner_text(timeout=800)[:290].encode("ascii", "replace"))
                except PlaywrightError as error:
                    print("Fixture frame unavailable", type(error).__name__)
        raise
    finally:
        if screenshot:
            page.screenshot(path=str(screenshot))


def run(root, args, server):
    binary = extract(args.vsix, root)
    workspace = root / "fixture"
    workspace.mkdir()
    env = prepare(root, binary, server.server_port, args.file_config)
    profile = root / "profile"
    portfile = profile / "DevToolsActivePort"
    cmd = [str(args.code), "--user-data-dir", str(profile), "--extensions-dir", str(root / "extensions"),
           "--new-window", "--locale=en", "--disable-updates", "--disable-telemetry", "--skip-welcome",
           "--disable-workspace-trust",  # Only the empty fixture in this disposable user profile.
           "--disable-renderer-backgrounding", "--remote-debugging-port=0", "--remote-debugging-address=127.0.0.1",
           str(workspace)]
    with ExitStack() as stack, sync_playwright() as pw:
        server.remote = setup_relay(root, args.workerd, stack) if args.workerd else None
        proc = subprocess.Popen(cmd, cwd=root, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until(portfile.exists, "VS Code debug endpoint")
            port = int(portfile.read_text().splitlines()[0])
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}", timeout=12000)
            page = until(lambda: next((p for c in browser.contexts for p in c.pages if "workbench" in p.url), None),
                         "isolated workbench")
            try:
                exercise(page, root, server, args.screenshot)
            finally:
                page.close()
                browser.close()
        finally:
            try:
                proc.wait(7)
            except subprocess.TimeoutExpired:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False)
                proc.wait(8)
            time.sleep(2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--vsix", type=Path)
    parser.add_argument("--workerd", type=Path)
    parser.add_argument("--file-config", action="store_true")
    parser.add_argument("--expand", action="store_true")
    parser.add_argument("--code", type=Path, default=Path(os.environ["ProgramFiles"]) / "Microsoft VS Code/Code.exe")
    parser.add_argument("--screenshot", type=Path)
    options = parser.parse_args()
    if not options.vsix:
        cache = Path(os.environ["APPDATA"]) / "Code/CachedExtensionVSIXs"
        options.vsix = max(cache.glob("openai.chatgpt-*-win32-x64"), key=lambda p: p.stat().st_mtime)
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Model) as http:
        http.inputs = []
        http.expand = options.expand
        http.steps = []
        http.secret = "body-" + uuid.uuid4().hex
        threading.Thread(target=http.serve_forever, daemon=True).start()
        try:
            run(Path(tmp), options, http)
        finally:
            http.shutdown()
