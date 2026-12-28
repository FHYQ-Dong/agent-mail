"""Offline Claude Code -p smoke check. Only the protocol peer is simulated."""
import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agent_mail.auto_mail import occupied


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.server.names.update(t["name"] for t in data.get("tools", []) if t.get("name", "").startswith("mcp__"))
        msg = {"type": "message", "id": "msg_local", "role": "assistant", "model": data["model"],
               "content": [], "usage": {"input_tokens": 1, "output_tokens": 1}, "stop_reason": None,
               "stop_sequence": None}
        frames = [
            {"type": "message_start", "message": msg},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "LOCAL-OK"}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
             "usage": {"output_tokens": 1}},
            {"type": "message_stop"},
        ]
        body = "".join(f"event: {f['type']}\ndata: {json.dumps(f)}\n\n" for f in frames).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def native_profile(exe):
    """Exercise normal launches after a single user-scope install in an isolated home."""
    with tempfile.TemporaryDirectory(prefix="am-cc-") as temp, ThreadingHTTPServer(("127.0.0.1", 0), Mock) as api:
        root = Path(temp)
        profile = root / "profile"
        profile.mkdir()
        binary = shutil.copy(exe.resolve(strict=True), root)
        keep = {"SYSTEMROOT", "WINDIR", "OS", "TEMP", "TMP", "PATH", "USERNAME", "COMSPEC", "PATHEXT",
                "PROGRAMFILES", "PROGRAMFILES(X86)", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE"}
        env = {k: v for k, v in os.environ.items() if k.upper() in keep}
        env.update(CLAUDE_CONFIG_DIR=str(profile), APPDATA=str(root / "roaming"), LOCALAPPDATA=str(root / "local"),
                   HOME=temp, USERPROFILE=temp, ANTHROPIC_API_KEY="local-test-only",
                   ANTHROPIC_BASE_URL=f"http://127.0.0.1:{api.server_port}", ENABLE_TOOL_SEARCH="false",
                   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", NO_PROXY="127.0.0.1,localhost")

        def run(*args):
            return subprocess.run(["claude", *args], env=env, cwd=temp, capture_output=True,
                                  timeout=50, check=True)

        api.names = set()
        threading.Thread(target=api.serve_forever, daemon=True).start()
        try:
            run("mcp", "add", "--scope", "user", "mail", "--", binary, "channel", "--max-notifications", "0")
            expected = set()
            for _ in range(2):
                session = str(uuid.uuid4())
                api.names.clear()
                proc = run("-p", "--no-session-persistence", "--session-id", session, "--", "Return LOCAL-OK")
                if b"LOCAL-OK" not in proc.stdout or "mcp__mail__read_message" not in api.names:
                    raise RuntimeError("Claude did not load the saved mail server")
                if any("__host_" in n for n in api.names):
                    raise RuntimeError("Exposed host-only tools")
                expected.add("claude-code:" + session)
                conn = sqlite3.connect(root / "data" / "agent-mail.sqlite3")
                try:
                    if {r[0] for r in conn.execute("SELECT thread FROM sessions")} != expected:
                        raise RuntimeError("Unexpected Claude mailbox identity")
                finally:
                    conn.close()
        finally:
            api.shutdown()
        print("PASS: real Claude Code loaded the saved Rust MCP twice with distinct session IDs, local mock")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-profile", type=Path, help="Test an isolated saved MCP configuration with Rust")
    options = parser.parse_args()
    if options.native_profile:
        return native_profile(options.native_profile)
    with tempfile.TemporaryDirectory() as temp, ThreadingHTTPServer(("127.0.0.1", 0), Mock) as api:
        api.names = set()
        threading.Thread(target=api.serve_forever, daemon=True).start()
        db = Path(temp, "test.db")
        session = str(uuid.uuid4())
        config = {"mcpServers": {"mail": {"command": shutil.which("agent-mail-channel"), "args": [str(db)]}}}
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("ANTHROPIC", "CLAUDE"))}
        env.update(CLAUDE_CONFIG_DIR=str(Path(temp, "profile")), ANTHROPIC_API_KEY="local-test-only",
                   ANTHROPIC_BASE_URL=f"http://127.0.0.1:{api.server_port}", ENABLE_TOOL_SEARCH="false",
                   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", NO_PROXY="127.0.0.1,localhost")
        try:
            run = subprocess.run(["claude", "--bare", "-p", "--no-session-persistence",
                                  "--strict-mcp-config", "--session-id", session, "--mcp-config", json.dumps(config),
                                  "--", "Return LOCAL-OK"], cwd=temp, env=env, capture_output=True, check=False, timeout=50)
        finally:
            api.shutdown()
            end = time.monotonic() + 15
            owner = Path(str(db) + ".runtime", "owner")
            while owner.exists() and occupied(owner) and time.monotonic() < end:
                time.sleep(.2)
        print("CLI status", run.returncode, "mock saw tools", sorted(api.names))
        if run.returncode or b"LOCAL-OK" not in run.stdout:
            raise RuntimeError("Claude did not complete against the local mock")
        if "mcp__mail__read_message" not in api.names or any("__host_" in n for n in api.names):
            raise RuntimeError("Incorrect tool exposure")
        conn = sqlite3.connect(db)
        try:
            if conn.execute("SELECT thread FROM sessions").fetchall() != [("claude-code:" + session,)]:
                raise RuntimeError("Unexpected Claude session identity")
        finally:
            conn.close()
        print("PASS: real Claude Code CLI, native session ID, scoped MCP, local mock")


if __name__ == "__main__":
    main()
