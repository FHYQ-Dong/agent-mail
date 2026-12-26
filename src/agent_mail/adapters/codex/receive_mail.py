"""Inspect or deliver pending local session mail via a running App Server control socket."""
import argparse
import itertools
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from agent_mail.adapters.codex.native_delivery import NativeDelivery
from agent_mail.adapters.codex.probe import Proxy, rpc, send
from agent_mail.local_store import Mailboxes


def resolve(database, thread=None, mailbox=None):
    if bool(thread) == bool(mailbox):
        raise ValueError("Specify one thread or mailbox UUID")
    key = str(uuid.UUID(thread or mailbox))
    db = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    try:
        field = "thread" if thread else "id"
        row = db.execute(f"SELECT thread,id FROM sessions WHERE {field}=?", (key,)).fetchone()
        if not row:
            raise ValueError("Unknown session. Register it in this mailbox database first.")
        tid, owner = row
        pending = db.execute("SELECT count(*) FROM messages WHERE recipient=? AND acked_at IS NULL",
                             (owner,)).fetchone()[0]
        return str(uuid.UUID(tid)), owner, pending
    finally:
        db.close()


@contextmanager
def connection(codex, sock):
    argv = [codex, "app-server", "proxy"]
    if sock:
        argv.extend(["--sock", str(sock)])
    with subprocess.Popen(argv, stdin=-1, stdout=-1, stderr=subprocess.DEVNULL) as process:
        guard = threading.Timer(15, process.kill)
        guard.start()
        try:
            proxy = Proxy(process)
            ids = itertools.count(1)

            def request(method, **params):
                return rpc(proxy, next(ids), method, **params)

            request("initialize", clientInfo={"name": "session_mail_receiver", "version": "1"},
                    capabilities={"experimentalApi": True})
            send(proxy, method="initialized")
            yield request
        finally:
            guard.cancel()
            if process.poll() is None:
                try:
                    process.stdin.close()
                    process.wait(timeout=1)
                except (OSError, subprocess.TimeoutExpired):
                    process.kill()


def loaded(request, threads):
    wanted = set(threads)
    found = set()
    cursor = None
    for _ in range(100):
        page = request("thread/loaded/list", cursor=cursor, limit=100)
        found.update(wanted.intersection(page["data"]))
        cursor = page.get("nextCursor")
        if not cursor or found == wanted:
            return found
    raise RuntimeError("Loaded thread pagination limit exceeded")


def state(request, thread, online):
    if thread not in online:
        return "notLoaded"
    current = request("thread/read", threadId=thread, includeTurns=False)["thread"]
    if current["id"] != thread:
        raise RuntimeError("Mismatched thread")
    return current["status"]["type"]


def poll(receiver, targets, codex, sock):
    results = {tid: ("noDueMail", None) for tid in targets}
    due = receiver.due_threads(targets)
    if not due:
        return results
    with connection(codex, sock) as request:
        online = loaded(request, due)
        for tid in due:
            status = state(request, tid, online)
            mid = None
            if status == "idle":
                mid = receiver.dispatch_one(tid, request)
                status = "accepted" if mid else "noDueMail"
            results[tid] = status, mid
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--thread", action="append")
    target.add_argument("--mailbox", action="append")
    parser.add_argument("--codex", default="codex")
    parser.add_argument("--sock", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--deliver-one", action="store_true")
    mode.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    database = args.database.resolve(strict=True)
    entries = ([resolve(database, mailbox=m) for m in args.mailbox] if args.mailbox else
               [resolve(database, thread=t) for t in (args.thread or [os.getenv("CODEX_THREAD_ID")])])
    targets = {tid: (owner, pending) for tid, owner, pending in entries}
    if args.deliver_one and len(targets) != 1:
        parser.error("--deliver-one needs a single target")
    if not (args.deliver_one or args.watch):
        with connection(args.codex, args.sock) as request:
            online = loaded(request, targets)
            for tid, (owner, pending) in targets.items():
                print(json.dumps({"mailbox": owner, "unacknowledged": pending,
                                  "state": state(request, tid, online)}))
        return
    receiver = NativeDelivery(Mailboxes(database))
    previous = {}
    retry_at = {}
    backoff = {}
    unavailable = False
    while True:
        delay = 1
        try:
            now = time.monotonic()
            active = [tid for tid in targets if retry_at.get(tid, 0) <= now]
            results = poll(receiver, active, args.codex, args.sock) if active else {}
            for tid, (status, mid) in results.items():
                if status == "notLoaded":
                    backoff[tid] = min(60, backoff.get(tid, 2.5) * 2)
                    retry_at[tid] = now + backoff[tid]
                else:
                    backoff.pop(tid, None)
                    retry_at[tid] = now + (3 if status == "active" else 0)
                if mid or previous.get(tid) != status:
                    print(json.dumps({"mailbox": targets[tid][0], "state": status,
                                      "message_id": mid}), flush=True)
                previous[tid] = status
            unavailable = False
        except (RuntimeError, OSError, sqlite3.OperationalError) as exc:
            if not args.watch:
                raise
            if not unavailable:
                print(f"Retrying after {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            unavailable = True
            previous.clear()
            delay = 5
        if not args.watch:
            return
        time.sleep(delay)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        sys.exit(str(exc))
