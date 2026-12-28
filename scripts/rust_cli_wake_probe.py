"""Windows: exercise the real Codex TUI with a loopback model and disposable mailboxes."""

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
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path

from agent_mail.local_store import Mailboxes

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

sys.path.insert(0, str(Path(__file__).parent))
from board_probe import MockResponses

TOOLS = ("register_session", "read_message", "reply_message", "ack_message")
CSI = re.compile(rb"\x1b\[[0-9;?]*[ -/]*[@-~]")
TITLE = re.compile(rb"\x1b]0;[^\x07]*\x07")


def wait_for(proc, predicate, stage, timeout=25):
    deadline = time.monotonic() + timeout
    while not predicate():
        if proc.poll() is not None:
            raise RuntimeError(f"Exited with {proc.returncode} during {stage}")
        if time.monotonic() >= deadline:
            raise TimeoutError(stage)
        time.sleep(.1)


def wake_lock_busy(folder):
    """Only inspect the disposable database's Agent Mail receiver."""
    import msvcrt
    for file in folder.glob("*.wake.lock"):
        with file.open("r+b") as handle:
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return True
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    return False


@contextmanager
def terminal(args, cwd, env, temporary, plain_data=None):
    """Use the Windows system terminal host. A job limits cleanup to this test tree."""
    import win32job

    job = win32job.CreateJobObject(None, "")
    kind = win32job.JobObjectExtendedLimitInformation
    info = win32job.QueryInformationJobObject(job, kind)
    info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if plain_data:
        # Codex 0.180+ otherwise falls back to in-process mode without a socket.
        assert Path(env["CODEX_HOME"]) == cwd.parent / "home"
        info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_BREAKAWAY_OK
    win32job.SetInformationJobObject(job, kind, info)
    host = Path(os.environ["SystemRoot"]) / "System32/conhost.exe"
    output = bytearray()
    with subprocess.Popen([host, "--headless", "--width", "130", "--height", "46", *args],
                          cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, bufsize=0, creationflags=subprocess.CREATE_NO_WINDOW) as p:
        win32job.AssignProcessToJobObject(job, int(p._handle))

        def drain():
            offset = 0
            while chunk := p.stdout.read(8192):
                output.extend(chunk)
                if b"\x1b[6n" in chunk:
                    p.stdin.write(b"\x1b[1;1R")
                # The disposable CLI profile has no pre-approved tools in temporary mode.
                # Accept a single call only on the expected local MCP permission screen.
                if temporary:
                    prompt = TITLE.sub(b"", CSI.sub(b"", bytes(output[offset:])))
                    if b"enter to submit" not in prompt:
                        continue
                    if any(f'Allow the session_mail MCP server to run tool "{name}"?'.encode() in prompt
                           for name in TOOLS):
                        offset = len(output)
                        # The TUI can still be restoring input during its first render on resume.
                        time.sleep(.2)
                        p.stdin.write(b"\r")

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        try:
            yield p, output
            if plain_data:
                assert wake_lock_busy(plain_data), "No MCP receiver active"
            p.stdin.write(b"/exit")
            time.sleep(.25)
            p.stdin.write(b"\r")
            assert p.wait(timeout=12) == 0, "Codex TUI failed to exit cleanly"
            reader.join(2)
            if plain_data:
                for _ in range(50):
                    if not wake_lock_busy(plain_data):
                        break
                    time.sleep(.1)
                assert not wake_lock_busy(plain_data), "MCP receiver still active after exit"
            else:
                remaining = win32job.QueryInformationJobObject(job, win32job.JobObjectBasicAccountingInformation)
                assert remaining["ActiveProcesses"] == 0, "CLI bridge left background processes"
        except BaseException:
            tail = TITLE.sub(b"", CSI.sub(b"", bytes(output)))
            print("Test terminal:", repr(tail.decode("utf8", "replace")[-1700:]), file=sys.stderr)
            raise
        finally:
            if plain_data:
                # The stock TUI runs a daemon in this test's private CODEX_HOME.
                assert Path(env["CODEX_HOME"]) == cwd.parent / "home"
                subprocess.run([args[0], "app-server", "daemon", "stop"], cwd=cwd, env=env,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=15, check=False)
                # Some releases leave a package updater after daemon stop.
                # Only stop leftover executables in this probe's disposable package tree.
                import pywintypes
                import win32api
                import win32con
                import win32event
                import win32process
                package = (cwd.parent / "home/packages/app-server-daemon").resolve()
                for pid in win32process.EnumProcesses():
                    if not pid:
                        continue
                    try:
                        handle = win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION |
                                                      win32con.PROCESS_VM_READ, False, pid)
                        try:
                            image = Path(win32process.GetModuleFileNameEx(handle, 0)).resolve()
                            if image.name != "codex.exe" or not image.is_relative_to(package):
                                continue
                            owned = win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION |
                                                         win32con.PROCESS_VM_READ | win32con.SYNCHRONIZE |
                                                         win32con.PROCESS_TERMINATE, False, pid)
                            try:
                                if Path(win32process.GetModuleFileNameEx(owned, 0)).resolve() == image:
                                    win32api.TerminateProcess(owned, 0)
                                    win32event.WaitForSingleObject(owned, 3000)
                            finally:
                                owned.Close()
                        finally:
                            handle.Close()
                    except pywintypes.error:
                        continue
            job.Close()
            reader.join(2)
            if plain_data:
                time.sleep(.5)


def run(root, source, codex, temporary, plain=False):
    home = root / "home"
    work = root / "work"
    home.mkdir()
    work.mkdir()
    db = root / "test data" / "agent-mail.sqlite3"
    db.parent.mkdir()
    exe = root / "agent-mail.exe"
    shutil.copy2(source, exe)
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "NUMBER_OF_PROCESSORS",
               "PROCESSOR_ARCHITECTURE", "OS", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432",
               "TEMP", "TMP", "USERNAME"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env.update(CODEX_HOME=str(home), HOME=str(root), USERPROFILE=str(root), APPDATA=str(root / "roaming"),
               LOCALAPPDATA=str(root / "local"), NO_PROXY="127.0.0.1,localhost", TERM="xterm-256color")
    cli = [str(exe), "--data-dir", str(db.parent)]
    if temporary:
        env["PATH"] = str(codex.parent) + os.pathsep + env["PATH"]
    launch = [*cli, "codex", *([] if temporary else ["--binary", str(codex)]), "--", "--no-alt-screen"]
    if plain:
        launch = [str(codex), "--no-alt-screen"]

    def session(*args):
        return terminal([*launch, *args], work, env, temporary, db.parent if plain else None)

    def cmd(*args):
        subprocess.run([*cli, *args], env=env, cwd=work, timeout=15, check=True,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)

    marker = secrets.token_hex(16)
    calls = {}
    busy = threading.Event()
    release = threading.Event()

    class Model(MockResponses):
        def do_POST(self):
            items = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["input"]
            result = "CLI-READY"
            hints = json.dumps([item for item in items if item["type"] == "agent_message"])
            found = re.findall(r"read_message message_id=([a-f0-9-]{36})", hints)
            output = json.dumps([item for item in items if item["type"] == "function_call_output"])
            user = items[-1].get("content") if items and items[-1].get("role") == "user" else None
            tool = None
            if user == [{"type": "input_text", "text": "CLI-START"}]:
                tool = "register_session", {"title": "CLI receiver"}
            elif user == [{"type": "input_text", "text": "CLI-BUSY"}]:
                busy.set()
                release.wait(12)
            elif found and user is None and marker not in hints:
                mid = found[-1]
                completed = calls.setdefault(mid, [])
                if len(completed) < 3 and (not completed or marker in output):
                    name = ("read_message", "reply_message", "ack_message")[len(completed)]
                    params = {"message_id": mid}
                    if name == "reply_message":
                        params.update(body="reply-" + marker, request_id="reply-" + mid)
                    completed.append(name)
                    tool = name, params
                result = "CLI-ACK"
            nonce = uuid.uuid4().hex
            if tool:
                name, params = tool
                item = {"type": "function_call", "id": "fc_" + nonce, "call_id": "call_" + nonce,
                        "name": name, "namespace": "mcp__session_mail", "arguments": json.dumps(params)}
            else:
                item = {"type": "message", "id": "msg_" + nonce, "role": "assistant",
                        "content": [{"type": "output_text", "text": result}]}
            response = {"id": "resp_" + nonce, "output": []}
            frames = [{"type": "response.created", "response": response},
                      {"type": "response.output_item.done", "item": item},
                      {"type": "response.completed", "response": {**response, "status": "completed"}}]
            body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in frames).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as http:
        config = home / "config.toml"
        config.write_text(f'''model_provider = "probe"
model = "gpt-5.4"
sandbox_mode = "read-only"
approval_policy = "{"on-request" if temporary else "never"}"
check_for_update_on_startup = false
[projects.{json.dumps(str(work))}]
trust_level = "trusted"
[model_providers.probe]
name = "probe"
base_url = "http://127.0.0.1:{http.server_port}/v1"
wire_api = "responses"
''', encoding="utf8")
        if not temporary:
            cmd("setup", "codex", "--apply", *(["--cli-wake", "--unload-now"] if plain else []))
            with config.open("a", encoding="utf8") as f:
                for name in TOOLS:
                    f.write(f'\n[mcp_servers.session_mail.tools.{name}]\napproval_mode = "approve"\n')
        expected_config = tomllib.loads(config.read_text(encoding="utf8"))
        store = Mailboxes(db)
        store.register("fixture", "sender")

        def row(query, *args):
            with store.reader() as conn:
                return conn.execute(query, args).fetchone()

        def trace():
            files = list(home.glob("sessions/**/*.jsonl"))
            if not files:
                return []
            assert len(files) == 1, "Resume opened a different session"
            return [json.loads(line)["payload"] for line in files[0].read_bytes().splitlines(keepends=True)
                    if line.endswith(b"\n") and b'"event_msg"' in line]

        def completed():
            return sum(e["type"] == "task_complete" for e in trace())

        def send():
            return store.send("fixture", marker, str(uuid.uuid4()), target=box)["message_id"]

        def verify(p, mid, turns, users):
            wait_for(p, lambda: completed() >= turns, "native wake")
            assert calls.get(mid) == ["read_message", "reply_message", "ack_message"], calls
            assert row("SELECT 1 FROM messages m JOIN messages r ON r.reply_to=m.id "
                       "JOIN wakeups w ON m.id=w.message_id WHERE m.id=? AND w.accepted_at IS NOT NULL "
                       "AND m.acked_at IS NOT NULL AND m.fetched_at IS NOT NULL AND r.body=? "
                       "AND r.recipient=m.sender AND r.sender=m.recipient", mid, "reply-" + marker)
            user_count = sum(e.get("item", {}).get("type") == "UserMessage" for e in trace()
                             if e["type"] == "item_completed")
            assert user_count == users and completed() == turns, (user_count, completed())
            time.sleep(.4)

        threading.Thread(target=http.serve_forever, daemon=True).start()
        try:
            with session("CLI-START") as (p, screen):
                wait_for(p, lambda: b"CLI-READY" in screen and completed() == 1, "initial TUI turn")
                receiver = row("SELECT id,thread FROM sessions WHERE title='CLI receiver'")
                assert receiver, "Codex did not register via MCP"
                box, tid = receiver
                cmd("wake", "deny", box)
                mid = send()
                time.sleep(1.2)
                assert completed() == 1 and not row("SELECT 1 FROM wakeups WHERE message_id=?", mid)
                cmd("wake", "inherit", box)
                verify(p, mid, 2, 1)
            print("PASS new CLI, MCP registration, denied then idle wake, read/reply/ack, clean exit", flush=True)
            with session("resume", tid, "CLI-BUSY") as (p, screen):
                wait_for(p, busy.is_set, "busy resumed turn")
                mid = send()
                time.sleep(1.2)
                assert completed() == 2 and not row("SELECT 1 FROM wakeups WHERE message_id=?", mid)
                release.set()
                verify(p, mid, 4, 2)
            print("PASS resume UUID, busy wake deferred, clean exit", flush=True)
            mid = send()
            with session("resume", "--last") as (p, screen):
                verify(p, mid, 5, 2)
            # Codex stores first-run [tui] preferences of its own.
            actual = tomllib.loads(config.read_text(encoding="utf8"))
            tui = actual.pop("tui", {})
            assert set(tui) <= {"screen_reader_detection_done", "model_availability_nux"}
            assert actual == expected_config
            print("PASS resume --last, offline mail, 5 turns and only 2 user inputs, clean exit")
        finally:
            release.set()
            http.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--codex", type=Path, default=shutil.which("codex"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plain", action="store_true",
                      help="Start ordinary codex with the MCP receiver, no agent-mail codex wrapper.")
    mode.add_argument("--temporary", action="store_true",
                        help="Skip setup and use Codex on PATH, confirming each local test tool once.")
    options = parser.parse_args()
    if os.name != "nt" or not options.codex:
        parser.error("This probe needs Windows conhost and the Codex CLI.")
    # Windows AF_UNIX has a short byte limit for the daemon's control path.
    with tempfile.TemporaryDirectory(prefix="am-" if options.plain else "cli mail probe ") as directory:
        run(Path(directory).resolve(), options.exe.resolve(), options.codex.resolve(), options.temporary, options.plain)
