"""Opt-in, per-database relay synchronization for the shared MCP service."""
import argparse
import asyncio
import getpass
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from agent_mail.sync.client import client, exchange
from agent_mail.sync.crypto import Device
from agent_mail.sync.replica import Replica

TICK = 0.5
FALLBACK = 5
RECONCILE = 60
RETRY = 2
CONFIG_ERRORS = (ValueError, TypeError, KeyError, RuntimeError, OSError, sqlite3.Error, httpx.InvalidURL)
if os.name == "nt":
    import pywintypes

    CONFIG_ERRORS += (pywintypes.error,)


def _report(message, error):
    # Never emit response bodies, URLs or request headers.
    print(message, type(error).__name__, file=sys.stderr, flush=True)


async def subscribe(uri, token, connected, dirty):
    """Keep TLS reads and writes on one event loop. Hints coalesce during HTTP work."""
    delay = RETRY
    while True:
        started = None
        try:
            async with connect(uri, additional_headers={"Authorization": "Bearer " + token},
                               proxy=None, compression=None, max_size=1024, max_queue=4,
                               open_timeout=3, close_timeout=1) as ws:
                started = time.monotonic()
                connected.set()
                dirty.set()  # Reconcile mail arriving between the initial GET and subscription.
                while True:
                    event = json.loads(await ws.recv())
                    if isinstance(event, dict) and event.get("type") in ("mail", "ready"):
                        dirty.set()
        except (OSError, WebSocketException, ValueError, EOFError) as exc:
            _report("Push unavailable, using HTTP", exc)
        finally:
            connected.clear()
        if started is not None:
            dirty.set()
            if time.monotonic() - started >= RECONCILE:
                delay = RETRY
        await asyncio.sleep(delay)
        delay = min(60, delay * 2)


def watch(replica, url, token, stop):
    """Block the owning sync thread until stop. HTTP is authoritative."""
    asyncio.run(_watch(replica, url, token, stop))


async def _watch(replica, url, token, stop):
    with client(url, token) as api, replica.store.reader() as reader:
        api.timeout = httpx.Timeout(4)
        reader.execute("PRAGMA busy_timeout=1000")
        origin = api.base_url
        uri = str(origin.copy_with(scheme="wss" if origin.scheme == "https" else "ws", path="/v1/events"))

        def check_stop(request):
            if stop.is_set():
                raise httpx.RequestError("Stopping")

        api.event_hooks["request"].append(check_stop)
        connected, dirty = asyncio.Event(), asyncio.Event()
        task = version = None
        retry_at = last_sync = 0
        backoff = RETRY
        dirty.set()
        try:
            while not stop.is_set():
                now = time.monotonic()
                if now >= retry_at:
                    try:
                        current = reader.execute("PRAGMA data_version").fetchone()[0]
                        age = now - last_sync
                        if dirty.is_set() or current != version or age >= (RECONCILE if connected.is_set() else FALLBACK):
                            dirty.clear()
                            stats = await asyncio.to_thread(exchange, replica, api)
                            if any(stats.values()):
                                print(json.dumps(stats), flush=True)
                            if any(stats.get(k) for k in ("received", "duplicates", "rejected", "deferred")):
                                dirty.set()
                            version = current
                            backoff = RETRY
                            last_sync = time.monotonic()
                            retry_at = last_sync + TICK
                            if task is None and not stop.is_set():
                                task = asyncio.create_task(subscribe(uri, token, connected, dirty))
                    except (httpx.HTTPError, sqlite3.OperationalError, ValueError, KeyError, TypeError) as exc:
                        if stop.is_set():
                            return
                        _report("Relay exchange failed, retrying", exc)
                        dirty.set()
                        retry_at = time.monotonic() + backoff
                        backoff = min(60, backoff * 2)
                if dirty.is_set():
                    await asyncio.sleep(TICK)
                else:
                    try:
                        await asyncio.wait_for(dirty.wait(), timeout=TICK)
                    except asyncio.TimeoutError:
                        continue
        finally:
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass


def config_path(database):
    return Path(str(database) + ".sync.device")


def _entropy(database):
    return b"Agent Mail sync v1\0" + os.path.normcase(str(database.resolve())).encode()


def prepare_config(database, key, tenant, url, token):
    import win32crypt

    from agent_mail.local_store import Mailboxes

    database, key = database.resolve(), key.resolve()
    if not database.is_file():
        raise ValueError("Initialize the local replica first")
    with client(url, token):
        Replica(Mailboxes(database), Device.load(key), tenant)
    data = json.dumps({"key": str(key), "tenant": tenant, "url": url, "token": token}).encode()
    return win32crypt.CryptProtectData(data, "Agent Mail sync", _entropy(database), None, None, 1)


def publish_config(database, blob, *, replace):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=database.parent, suffix=".device", delete=False) as file:
            tmp = Path(file.name)
            file.write(blob)
        if replace:
            tmp.replace(config_path(database))
        else:
            # Atomic create without replacing a concurrent configuration.
            os.link(tmp, config_path(database))
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def enable(database, key, tenant, url, token):
    publish_config(database, prepare_config(database, key, tenant, url, token), replace=True)


def _read(database, blob):
    import win32crypt

    _, data = win32crypt.CryptUnprotectData(blob, _entropy(database), None, None, 1)
    return json.loads(data)


def manage(store, stop):
    """Reload encrypted settings on replacement. Never overlap old and new workers."""
    database = Path(store.path)
    path = config_path(database)
    active = None
    worker = None
    cancel = threading.Event()

    def run(blob):
        try:
            settings = _read(database, blob)
            replica = Replica(store, Device.load(Path(settings["key"])), settings["tenant"])
            watch(replica, settings["url"], settings["token"], cancel)
        except CONFIG_ERRORS as exc:
            _report("Sync stopped, re-enable to retry", exc)

    try:
        while not stop.is_set():
            try:
                blob = path.read_bytes()
            except FileNotFoundError:
                blob = None
            except OSError as exc:
                _report("Cannot read sync settings", exc)
                blob = None
            if blob != active:
                if worker is not None:
                    cancel.set()
                    worker.join()
                    worker = None
                active = blob
                if active is not None and not stop.is_set():
                    cancel.clear()
                    worker = threading.Thread(target=run, args=(active,), daemon=True)
                    worker.start()
            stop.wait(1)
    finally:
        cancel.set()
        if worker is not None:
            worker.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    actions = parser.add_subparsers(dest="action", required=True)
    setup = actions.add_parser("enable")
    setup.add_argument("--tenant", required=True)
    setup.add_argument("--url", required=True)
    setup.add_argument("--key", type=Path)
    actions.add_parser("disable")
    actions.add_parser("status")
    args = parser.parse_args()
    if not args.database.is_absolute():
        parser.error("Use an absolute database path")
    database = args.database.resolve()
    path = config_path(database)
    if args.action == "enable":
        if os.name != "nt" or not sys.stdin.isatty():
            parser.error("Use a Windows terminal with DPAPI and hidden credential input")
        key = args.key or Path(str(database) + ".device")
        token = getpass.getpass("Relay device token: ")
        try:
            enable(database, key, args.tenant, args.url, token)
        except CONFIG_ERRORS as exc:
            parser.error(f"Could not enable sync ({type(exc).__name__}). Check URL, key, tenant and database.")
    elif args.action == "disable":
        path.unlink(missing_ok=True)
    print("Auto-sync configured" if path.is_file() else "Auto-sync disabled")


if __name__ == "__main__":
    main()
