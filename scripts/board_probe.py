"""Probe the built-in MCP board across two ephemeral Codex roots without a model."""
import argparse
import itertools
import json
import os
import subprocess
import sys
import tempfile
import threading
import uuid
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class MockResponses(BaseHTTPRequestHandler):
    """Complete a turn locally so Codex initializes the thread's MCP runtime."""
    def log_message(self, *_):
        pass

    def do_POST(self):
        data = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if hasattr(self, "observe"):
            self.observe(data)
        response = {"id": "resp_" + uuid.uuid4().hex, "output": []}
        events = [{"type": "response.created", "response": response},
                  {"type": "response.completed", "response": {**response, "status": "completed"}}]
        body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def connect(process, events=None, *, proxy=False):
    ids = itertools.count(1)

    def rpc(method, **params):
        request = {"method": method, "params": params}
        if method != "initialized":
            request["id"] = next(ids)
        if proxy:
            from agent_mail.adapters.codex.probe import send
            send(process, **request)
        else:
            process.stdin.write((json.dumps(request) + "\n").encode())
            process.stdin.flush()
        if "id" not in request:
            return
        for line in (process.messages if proxy else process.stdout):
            reply = json.loads(line)
            if events is not None and "method" in reply:
                events.append(reply)
            if "method" in reply or reply.get("id") != request["id"]:
                continue
            if "error" in reply:
                raise RuntimeError(f"{method}: {reply['error']['message']}")
            return reply["result"]
        raise RuntimeError(f"{method}: server exited or timed out")

    rpc("initialize", clientInfo={"name": "board_probe", "version": "1"},
        capabilities={"experimentalApi": True})
    rpc("initialized")
    return rpc


def check(clients, bridge):
    roots = {}
    for process, cwd, rpc in clients:
        thread = rpc("thread/start", cwd=cwd, ephemeral=True)["thread"]
        tid = thread["id"]
        if thread["modelProvider"] != "probe":
            raise RuntimeError("Refusing to start a turn outside the local mock provider")
        turn = rpc("turn/start", threadId=tid, input=[{"type": "text", "text": "probe"}])["turn"]
        for line in process.stdout:
            event = json.loads(line)
            if event.get("method") == "turn/completed" and event["params"]["turn"]["id"] == turn["id"]:
                done = event["params"]["turn"]
                if done["status"] != "completed":
                    raise RuntimeError(str(done.get("error"))[:300])
                break
        else:
            raise RuntimeError("Mock turn timed out")
        servers = rpc("mcpServerStatus/list", threadId=tid)["data"]
        name = "lab_mailbox" if bridge else "codex_message_board"
        required = {"register_session", "list_sessions", "send_message", "inbox", "reply_message", "ack_message"} if bridge else {"post", "get_channels", "list_threads"}
        board = next((s for s in servers if s["name"] == name), None)
        if not board or not required <= board["tools"].keys():
            raise RuntimeError("Required board tools missing")
        roots[tid] = (thread["sessionId"], rpc)
    if len({v[0] for v in roots.values()}) != 2:
        raise RuntimeError("Expected distinct roots")
    a, b = roots

    def tool(tid, action, **args):
        session_id, rpc = roots[tid]
        meta = {} if bridge else {"_meta": {"sessionId": session_id}}
        result = rpc("mcpServer/tool/call", threadId=tid, server=name,
                     tool=action, arguments=args, **meta)
        if result.get("isError"):
            raise RuntimeError(f"{action}: {str(result.get('content'))[:350]}")
        if bridge:
            return result.get("structuredContent") or json.loads(result["content"][0]["text"])
        return json.dumps(result.get("structuredContent") or result["content"])

    if bridge:
        body = uuid.uuid4().hex
        first = tool(a, "register_session", title="时钟", project="alpha")["mailbox_id"]
        second = tool(b, "register_session", title="时钟", project="beta", tags=["RF"])["mailbox_id"]
        if len(tool(a, "list_sessions", query="时钟")["sessions"]) != 2:
            raise RuntimeError("Duplicate titles not preserved")
        dest, = tool(a, "list_sessions", query="rf")["sessions"]
        if dest["mailbox_id"] != second:
            raise RuntimeError("Label resolution failed")
        params = {"target": second, "body": body, "request_id": "question"}
        mid = tool(a, "send_message", **params)["message_id"]
        if tool(a, "send_message", **params) != {"message_id": mid, "duplicate": True}:
            raise RuntimeError("Duplicate request not recognized")
        if tool(a, "inbox")["messages"]:
            raise RuntimeError("Sender saw recipient's mail")
        request, = tool(b, "inbox")["messages"]
        if (request["sender"], request["id"], request["body"]) != (first, mid, body):
            raise RuntimeError("Request mismatch")
        rid = tool(b, "reply_message", message_id=mid, body="ack", request_id="answer")["message_id"]
        tool(b, "ack_message", message_id=mid)
        if tool(b, "inbox")["messages"]:
            raise RuntimeError("Acknowledged request still pending")
        reply, = tool(a, "inbox")["messages"]
        if (reply["sender"], reply["reply_to"], reply["body"], reply["id"]) != (second, mid, "ack", rid):
            raise RuntimeError("Reply mismatch")
        tool(a, "ack_message", message_id=rid)
        print(json.dumps({"app_server_processes": len({p.pid for p, _, _ in clients}),
                          "cross_root_request": True, "correlated_reply": True, "dedup_and_ack": True}))
        return lambda: tool(b, "list_sessions")["sessions"]

    channel = "probe-" + uuid.uuid4().hex[:12]
    marker = uuid.uuid4().hex
    tool(a, "post", new_channel_name=channel, text=marker)
    if marker not in tool(a, "list_threads", channel_name=channel):
        raise RuntimeError("Root A could not read its own post")
    other = "probe-" + uuid.uuid4().hex[:12]
    tool(b, "post", new_channel_name=other, text="control")
    if other not in tool(b, "get_channels", query=other):
        raise RuntimeError("Root B could not find its own channel")
    visible = channel in tool(b, "get_channels", query=channel)
    try:
        readable = marker in tool(b, "list_threads", channel_name=channel)
    except RuntimeError as exc:
        if "channel not found in this board" not in str(exc):
            raise
        readable = False
    print(json.dumps({"a_read_own_post": True, "b_found_own_channel": True,
                      "b_sees_channel": visible, "b_reads_post": readable}))


@contextmanager
def client(codex, database, *, flags=None, handler=MockResponses, events=None, extra_config="", extra_env=None,
           separate=False, auto=False, watchdog_seconds=30):
    with tempfile.TemporaryDirectory() as cwd, ThreadingHTTPServer(("127.0.0.1", 0), handler) as http:
        threading.Thread(target=http.serve_forever, daemon=True).start()
        Path(cwd, "config.toml").write_text(f'''model_provider = "probe"
model = "gpt-5.4"
[model_providers.probe]
name = "probe"
base_url = "http://127.0.0.1:{http.server_port}/v1"
wire_api = "responses"
{extra_config}
''', encoding="utf-8")
        if database:
            import mcp.server.fastmcp  # noqa: F401 - fail early when SDK is unavailable
            fixture = "agent_mail.auto_mail" if auto else "agent_mail.lab_mailbox"
            argv = ["-I", "-m", fixture, str(database)]
            if auto:
                argv.extend(["--grace", "2"])
            with Path(cwd, "config.toml").open("a", encoding="utf-8") as f:
                f.write(f'''[mcp_servers.lab_mailbox]
command = {json.dumps(sys.executable)}
args = {json.dumps(argv)}
required = true
''')
        env = dict(os.environ, CODEX_HOME=cwd)
        env.update(extra_env or {})
        for key in ("CODEX_THREAD_ID", "OPENAI_API_KEY", "CODEX_API_KEY"):
            env.pop(key, None)
        command = [codex]
        if flags is not None:
            command.extend(flags)
        elif not database:
            command.extend(["--enable", "multi_agent_v2", "--enable", "agent_message_board_mcp"])
        command.append("app-server")
        if separate:
            command.extend(["--listen", "unix://"])
        with subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
            timer = threading.Timer(watchdog_seconds, process.kill)
            timer.start()
            try:
                if separate:
                    import time

                    from agent_mail.adapters.codex.probe import Proxy
                    socket = Path(cwd, "app-server-control", "app-server-control.sock")
                    until = time.monotonic() + 6
                    while not socket.exists():
                        if time.monotonic() > until or process.poll() is not None:
                            raise RuntimeError("Temporary control socket unavailable")
                        time.sleep(.05)
                    with ExitStack() as stack:
                        clients = []
                        for sink in (events, None):
                            child = stack.enter_context(subprocess.Popen(
                                [codex, "app-server", "proxy", "--sock", str(socket)], cwd=cwd,
                                env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE))
                            stack.callback(child.kill)
                            clients.append(connect(Proxy(child), sink, proxy=True))
                        yield process, cwd, clients
                else:
                    yield process, cwd, connect(process, events)
            finally:
                process.stdin.close()
                if separate:
                    process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                finally:
                    timer.cancel()
                    http.shutdown()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("codex", nargs="?", default="codex")
    parser.add_argument("--bridge", action="store_true")
    parser.add_argument("--auto", action="store_true", help="Use the automatically shared MCP")
    parser.add_argument("--split", action="store_true", help="Separate App Servers for the bridge")
    parser.add_argument("--peer", help="Use another Codex executable for the second server")
    args = parser.parse_args()
    if args.auto:
        args.bridge = True
    if (args.split or args.peer) and not args.bridge:
        parser.error("--split and --peer require --bridge")
    with tempfile.TemporaryDirectory() as root, ExitStack() as stack:
        database = Path(root, "mail.db") if args.bridge else None
        first_stack = stack.enter_context(ExitStack())
        first = first_stack.enter_context(client(args.codex, database, auto=args.auto))
        second = first
        if args.split or args.peer:
            second = stack.enter_context(client(args.peer or args.codex, database, auto=args.auto))
        list_remaining = check((first, second), args.bridge)
        if args.auto:
            import time

            from agent_mail.auto_mail import occupied
            folder = Path(str(database) + ".runtime")
            if not occupied(folder / "owner"):
                raise RuntimeError("Missing shared server")
            if first is not second:
                state = folder / "endpoint.json"
                pid = json.loads(state.read_text())["pid"]
                first_stack.close()
                time.sleep(2.6)
                if not occupied(folder / "owner") or not state.exists():
                    raise RuntimeError("No shared server while surviving client was idle")
                active = json.loads(state.read_text())["pid"]
                if len(list_remaining()) != 2 or json.loads(state.read_text())["pid"] != active:
                    raise RuntimeError("Sharing lost when the first client exited")
                print("PASS: service ready before next call, same PID:", active == pid)
            stack.close()
            until = time.monotonic() + 10
            while occupied(folder / "owner"):
                if time.monotonic() > until:
                    raise RuntimeError("Orphaned server")
                time.sleep(.1)
            print("PASS: automatic shutdown")



if __name__ == "__main__":
    main()
