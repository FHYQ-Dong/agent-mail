"""Local-only synchronization tests with an HTTP/WS loopback relay."""
import asyncio
import json
import os
import tempfile
import threading
import time
import unittest
from http import HTTPStatus
from pathlib import Path
from unittest.mock import patch

from websockets.sync.server import serve

from agent_mail.auto_mail import maintain, occupied, registered
from agent_mail.local_store import Mailboxes
from agent_mail.sync import daemon
from agent_mail.sync.crypto import Device
from agent_mail.sync.replica import Replica


def wait(predicate, timeout=8):
    until = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= until:
            raise AssertionError("Expected event did not occur")
        time.sleep(0.04)


class DaemonTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "test.sqlite"
        self.device = Device.generate()
        self.store = Mailboxes(self.db)
        self.replica = Replica(self.store, self.device, "test")
        self.connections = []
        self.pulls = 0
        self.allow = True
        self.push = True
        self.bad_auth = False

        def handler(ws):
            self.connections.append(ws)
            for _ in ws:
                pass

        def request(ws, req):
            if req.headers.get("Authorization") != "Bearer sample-device-token":
                self.bad_auth = True
                return ws.respond(HTTPStatus.UNAUTHORIZED, "auth")
            if not self.allow:
                return ws.respond(HTTPStatus.SERVICE_UNAVAILABLE, "offline")
            if req.path == "/v1/me":
                data = {"tenant": "test", "device": self.replica.device}
            elif req.path == "/v1/messages":
                self.pulls += 1
                data = {"messages": []}
            elif req.path == "/v1/events" and self.push:
                return None
            else:
                return ws.respond(HTTPStatus.NOT_FOUND, "missing")
            return ws.respond(HTTPStatus.OK, json.dumps(data))

        server = serve(handler, "127.0.0.1", 0, process_request=request)
        self.url = f"http://127.0.0.1:{server.socket.getsockname()[1]}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.shutdown)

    def start(self):
        timers = patch.multiple(daemon, TICK=0.05, RETRY=0.2, FALLBACK=0.3)
        timers.start()
        self.addCleanup(timers.stop)
        stop = threading.Event()
        thread = threading.Thread(target=daemon.watch,
                                  args=(self.replica, self.url, "sample-device-token", stop), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 4)
        self.addCleanup(stop.set)
        return stop, thread

    def test_local_change_while_websocket_handshake_stalls(self):
        started = threading.Event()

        class Pending:
            async def __aenter__(self):
                started.set()
                await asyncio.Event().wait()

            async def __aexit__(self, *_):
                return False

        with patch.object(daemon, "connect", return_value=Pending()):
            self.start()
            with patch.object(daemon, "FALLBACK", 60):
                wait(started.is_set)
                baseline = self.pulls
                self.store.register("new", "new mailbox")
                wait(lambda: self.pulls > baseline, timeout=3)
                self.assertFalse(self.connections)

    def test_push_reconnect_and_registration(self):
        stop, thread = self.start()
        wait(lambda: self.pulls >= 2 and self.connections)
        first = self.connections[0]
        baseline = self.pulls
        first.send('{"type":"mail"}')
        wait(lambda: self.pulls > baseline)
        baseline = self.pulls
        self.store.register("local/test", "sample")
        wait(lambda: self.pulls > baseline)
        first.close()
        wait(lambda: len(self.connections) == 2)
        stop.set()
        thread.join(4)
        self.assertFalse(thread.is_alive())
        self.assertFalse(self.bad_auth)

    def test_http_retry_and_fallback(self):
        self.allow = False
        self.push = False
        with patch.object(daemon, "_report") as report:
            self.start()
            wait(lambda: report.called)
            self.allow = True
            wait(lambda: self.pulls >= 2)
            self.assertEqual(self.connections, [])
            self.push = True
            wait(lambda: self.connections)

    @unittest.skipUnless(os.name == "nt", "DPAPI")
    def test_shared_owner_dynamic_config(self):
        key = Path(str(self.db) + ".device")
        self.device.save(key)
        folder = Path(str(self.db) + ".runtime")
        folder.mkdir()
        try:
            with registered(folder), maintain(self.db, folder, 1) as a:
                self.assertEqual(self.pulls, 0)
                daemon.enable(self.db, key, "test", self.url, "sample-device-token")
                path = daemon.config_path(self.db)
                self.assertNotIn(b"sample-device-token", path.read_bytes())
                wait(lambda: self.connections)
                with registered(folder), maintain(self.db, folder, 1) as b:
                    self.assertEqual(a["pid"], b["pid"])
                    wait(lambda: self.pulls >= 2)
                    self.assertEqual(len(self.connections), 1)
                    path.unlink()
                    wait(lambda: self.connections[0].close_code is not None)
                daemon.enable(self.db, key, "test", self.url, "sample-device-token")
                wait(lambda: len(self.connections) == 2)
        finally:
            wait(lambda: not occupied(folder / "owner"), 12)
        self.assertIsNotNone(self.connections[1].close_code)
        self.assertFalse(self.bad_auth)
