import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from agent_mail import log_cli
from agent_mail.local_store import Mailboxes


class LogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Mailboxes(self.root / "test #1.db")
        self.owner = self.store.register("a", "same")["mailbox_id"]
        self.store.register("b", "same")
        self.reader = log_cli.connect(self.store.path)
        self.addCleanup(self.reader.close)

    def send(self, number):
        return self.store.send("b", "\x1b[2J\nhello", str(number), target=self.owner)["message_id"]

    def test_readonly(self):
        self.send(1)
        with self.assertRaises(sqlite3.OperationalError):
            self.reader.execute("DELETE FROM messages")
        with self.assertRaises(sqlite3.OperationalError):
            log_cli.connect(self.root / "missing.db")
        self.assertFalse((self.root / "missing.db").exists())
        with self.assertRaises(ValueError):
            log_cli.resolve(self.reader, "title:same")
        self.assertEqual(log_cli.resolve(self.reader, self.owner), self.owner)
        row, = log_cli.snapshot(self.reader, self.owner, 3)
        self.assertNotIn("\x1b", log_cli.render(row))
        self.assertIn("\\u001b", log_cli.render(row))
        self.assertEqual(json.loads(log_cli.render(row, True))["body"], row["body"])
        self.assertIsNone(self.store.history("a")["messages"][0]["fetched_at"])

    def test_follow(self):
        first = self.send(1)
        turns = iter([1, 2, 3])

        def change(_):
            turn = next(turns)
            if turn == 1:
                self.store.read_message("a", first)
                self.store.ack("a", first)
            elif turn == 2:
                for i in range(2, 7):
                    self.send(i)
            else:
                raise KeyboardInterrupt

        output = io.StringIO()
        with (patch.object(log_cli.time, "sleep", side_effect=change), redirect_stdout(output),
              self.assertRaises(KeyboardInterrupt)):
            log_cli.observe(self.reader, self.owner, 2, True, True)
        rows = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([r["seq"] for r in rows], [1, 1, 2, 3, 4, 5, 6])
        self.assertTrue(rows[1]["update"])
        self.assertEqual(rows[1]["state"], "acknowledged")
