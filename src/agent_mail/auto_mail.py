"""Per-client stdio adapter and one auto-managed loopback server per local database."""

import argparse
import http.client
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from contextlib import ExitStack, contextmanager
from functools import partial
from pathlib import Path

from agent_mail.identity import session_key
from agent_mail.tool_access import ROLES, dispatch


@contextmanager
def lock(path, timeout=0):
    with path.open("a+b") as f:
        until = time.monotonic() + timeout
        while True:
            try:
                f.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (PermissionError, BlockingIOError) as exc:
                if time.monotonic() >= until:
                    raise TimeoutError(str(path)) from exc
                time.sleep(0.05)
        yield


def occupied(path):
    try:
        with lock(path):
            return False
    except TimeoutError:
        return True


def has_clients(folder):
    alive = False
    for path in folder.glob("client-*"):
        if occupied(path):
            alive = True
        else:
            path.unlink(missing_ok=True)
    return alive


def serve(database, folder, grace):
    import uvicorn

    from agent_mail import lab_mailbox
    from agent_mail.local_store import Mailboxes
    from agent_mail.sync.daemon import manage

    token = secrets.token_urlsafe(32)
    state = folder / "endpoint.json"
    with lock(folder / "owner"), socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        lab_mailbox.store = Mailboxes(database)
        config = uvicorn.Config(
            lab_mailbox.shared_app(token),
            access_log=False,
            log_level="warning",
            timeout_graceful_shutdown=3,
        )
        server = uvicorn.Server(config)
        stop = threading.Event()

        def monitor():
            while not server.started:
                if stop.wait(0.04):
                    return
            tmp = folder / "endpoint.tmp"
            tmp.write_text(
                json.dumps({"port": sock.getsockname()[1], "token": token, "pid": os.getpid()})
            )
            tmp.replace(state)
            empty_since = None
            while not stop.wait(0.25):
                try:
                    with lock(folder / "gate"):
                        if has_clients(folder):
                            empty_since = None
                        elif empty_since is None:
                            empty_since = time.monotonic()
                        elif time.monotonic() - empty_since >= grace:
                            state.unlink(missing_ok=True)
                            server.should_exit = True
                            return
                except TimeoutError:
                    continue

        watcher = threading.Thread(target=monitor, daemon=True)
        # Only the owner runs this, never individual stdio bridges.
        sync = threading.Thread(target=manage, args=(lab_mailbox.store, stop), daemon=True)
        watcher.start()
        sync.start()
        try:
            server.run(sockets=[sock])
        finally:
            stop.set()
            watcher.join()
            sync.join(timeout=6)
            state.unlink(missing_ok=True)


def launch(database, grace):
    options = (
        {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
        if os.name == "nt"
        else {"start_new_session": True}
    )
    return subprocess.Popen(
        [
            sys.executable,
            "-I", "-m", "agent_mail.auto_mail",
            str(database),
            "--serve",
            "--grace",
            str(grace),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        **options,
    )


def endpoint(database, folder, grace):
    state = folder / "endpoint.json"
    with lock(folder / "gate", 20):
        until = time.monotonic() + 15
        child = None
        while time.monotonic() < until:
            if occupied(folder / "owner"):
                if state.exists():
                    return json.loads(state.read_text())
            elif child is None:
                state.unlink(missing_ok=True)
                child = launch(database, grace)
                threading.Thread(target=child.wait, daemon=True).start()
            if child and child.poll() is not None:
                raise RuntimeError("Shared MCP failed to start. Check database and dependencies.")
            time.sleep(0.05)
    raise TimeoutError("Shared MCP startup timed out")


def forward(info, line):
    connection = http.client.HTTPConnection("127.0.0.1", info["port"], timeout=30)
    try:
        connection.request(
            "POST",
            "/mcp",
            body=line,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Authorization": "Bearer " + info["token"],
            },
        )
        response = connection.getresponse()
        data = response.read()
        if response.status not in (200, 202, 204):
            raise RuntimeError(f"Shared MCP HTTP {response.status}")
        if response.status == 200 and data:
            return json.loads(data)
    finally:
        connection.close()


@contextmanager
def registered(folder):
    lease = folder / ("client-" + secrets.token_hex(12))
    with ExitStack() as stack:
        with lock(folder / "gate", 20):
            stack.enter_context(lock(lease))
        try:
            yield
        finally:
            with lock(folder / "gate", 20):
                stack.close()
                lease.unlink(missing_ok=True)


@contextmanager
def maintain(database, folder, grace):
    """Recover even if the first host closes its entire process group while peers are idle."""
    stop = threading.Event()

    def supervise():
        while not stop.wait(0.35):
            try:
                if not occupied(folder / "owner"):
                    endpoint(database, folder, grace)
            except (OSError, RuntimeError, ValueError):
                if stop.wait(2):
                    return

    watcher = threading.Thread(target=supervise, daemon=True)
    info = endpoint(database, folder, grace)
    watcher.start()
    try:
        yield info
    finally:
        stop.set()
        watcher.join()


def bridge(database, folder, grace, binding=None, role=None):
    role = role or ('agent' if binding else 'compat')
    with registered(folder), maintain(database, folder, grace) as info:
        for line in sys.stdin.buffer:
            if not line.strip():
                continue
            request = json.loads(line)
            try:
                if not occupied(folder / "owner") or not (folder / "endpoint.json").exists():
                    info = endpoint(database, folder, grace)
                else:
                    info = json.loads((folder / "endpoint.json").read_text())
                result = dispatch(request, line, binding, role, partial(forward, info))
            except (OSError, http.client.HTTPException, RuntimeError) as exc:
                # Do not replay a write whose outcome is unknown.
                info = endpoint(database, folder, grace)
                if "id" not in request:
                    continue
                result = {
                    "jsonrpc": "2.0",
                    "id": request["id"],
                    "error": {"code": -32603, "message": f"{exc}. Retry with the same request_id."},
                }
            if result is not None:
                print(json.dumps(result), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("database", type=Path)
    parser.add_argument("--grace", type=int, default=5, choices=range(301), metavar="SECONDS")
    parser.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--harness", help="Bind this stdio client to a harness namespace")
    parser.add_argument("--session", help="Stable native session ID for this stdio client")
    parser.add_argument("--role", choices=ROLES, help="Limit tools for this stdio connection")
    args = parser.parse_args()
    if args.serve and args.role:
        parser.error("--role is a stdio option")
    binding = None
    if args.harness is not None or args.session is not None:
        if args.serve or args.harness is None or args.session is None:
            parser.error("Use --harness and --session together on the stdio client")
        try:
            session_key(args.harness, args.session)
        except ValueError as error:
            parser.error(str(error))
        binding = {"harness": args.harness, "session": args.session}
    if not args.database.is_absolute():
        parser.error("Use an absolute local database path")
    database = args.database.resolve()
    folder = database.with_name(database.name + ".runtime")
    folder.mkdir(mode=0o700, exist_ok=True)
    if args.serve:
        serve(database, folder, args.grace)
    else:
        bridge(database, folder, args.grace, binding, args.role)


if __name__ == "__main__":
    main()
