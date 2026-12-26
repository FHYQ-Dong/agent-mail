"""Launcher concurrency against a real SQLite file in a private directory."""
import json
import multiprocessing
import os
import tempfile
import unittest
import uuid
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unittest.mock import patch

from agent_mail.local_store import Mailboxes
from agent_mail.native_stdio import Bridge, child_environment


def contender(path, acl, tid, hourly, barrier):
    bridge = Bridge(path, acl, 1, hourly_budget=hourly)
    bridge.idle.add(tid)
    if barrier:
        barrier.wait(timeout=10)
    return bridge.next_frame()


class WakeRace(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.db = root / "test.db"
        self.acl = root / "allowed.json"
        self.store = Mailboxes(self.db)
        self.store.register("sender", "fixture")
        self.a, self.b = str(uuid.uuid4()), str(uuid.uuid4())
        self.acl.write_text(json.dumps([self.a, self.b]))
        for tid in (self.a, self.b):
            box = self.store.register(tid, "target")["mailbox_id"]
            self.store.send("sender", "fixture", tid, target=box)

    def compete(self, threads, hourly):
        ctx = multiprocessing.get_context("spawn")
        with ctx.Manager() as manager, ProcessPoolExecutor(2, mp_context=ctx) as workers:
            barrier = manager.Barrier(2)
            futures = [workers.submit(contender, self.db, self.acl, tid, hourly, barrier)
                       for tid in threads]
            return [json.loads(f) for future in futures if (f := future.result(timeout=20))]

    def test_same_target_lease_and_unknown_exit(self):
        self.assertEqual(1, len(self.compete([self.a, self.a], 2)))
        self.assertIsNone(contender(self.db, self.acl, self.a, 2, None))
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM native_wake_budget").fetchone()[0], 1)
            self.assertEqual(tuple(db.execute("SELECT attempts,accepted_at FROM wakeups").fetchone()), (1, None))
            db.execute("UPDATE wakeups SET eligible_at=0")
        self.assertTrue(contender(self.db, self.acl, self.a, 2, None))
        with self.store.reader() as db:
            self.assertEqual(tuple(db.execute("SELECT attempts,accepted_at FROM wakeups").fetchone()), (2, None))

    def test_shared_hourly_limit(self):
        first, = self.compete([self.a, self.b], 1)
        other = self.b if first["params"]["threadId"] == self.a else self.a
        self.assertIsNone(contender(self.db, self.acl, other, 1, None))
        with self.store.transaction() as db:
            db.execute("UPDATE native_wake_budget SET spent=spent-3601")
        self.assertTrue(contender(self.db, self.acl, other, 1, None))

    def test_timeout_does_not_swallow_host_replies(self):
        bridge = Bridge(self.db, self.acl, 2)
        bridge.idle.update((self.a, self.b))
        first = json.loads(bridge.next_frame())
        self.assertIsNone(bridge.next_frame())
        bridge.deadline = 0
        second = json.loads(bridge.next_frame())
        self.assertNotEqual(first["params"]["threadId"], second["params"]["threadId"])
        self.assertFalse(bridge.observe(b'{"id": 5, "result": {}}'))
        self.assertTrue(bridge.observe(json.dumps({"id": first["id"], "result": {}})))
        self.assertTrue(bridge.observe(json.dumps({"id": second["id"], "result": {}})))
        with self.store.reader() as db:
            self.assertEqual(db.execute("SELECT count(accepted_at) FROM wakeups").fetchone()[0], 1)

    def test_child_environment(self):
        with patch.dict(os.environ, {"AGENT_MAIL_TOKEN": "dummy", "AGENT_MAIL_CODEX_BIN": "dummy",
                                     "CODEX_HOME": "test-home"}, clear=True):
            self.assertEqual(child_environment(), {"CODEX_HOME": "test-home"})
