import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from agent_mail.local_store import Mailboxes
from agent_mail.native_stdio import allowed
from agent_mail.wake_cli import configure, launcher_settings, manage


class WakeCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Mailboxes(Path(tmp.name) / "store.db")
        self.path = Path(tmp.name) / "wake.json"
        self.thread = str(uuid.uuid4())
        self.box = self.store.register(self.thread, "同名")["mailbox_id"]
        self.store.register("remote/" + str(uuid.uuid4()), "同名")
        self.store.register("claude-code:" + str(uuid.uuid4()), "同名")

    def test_allow_deny(self):
        self.assertEqual(len(manage(self.store, self.path, "list")), 1)
        manage(self.store, self.path, "allow", "title:同名")
        self.assertEqual(allowed(self.path), {self.thread})
        self.store.register(str(uuid.uuid4()), "同名")
        with self.assertRaises(ValueError):
            manage(self.store, self.path, "allow", "title:同名")
        self.assertEqual(allowed(self.path), {self.thread})
        manage(self.store, self.path, "deny", self.box)
        self.assertFalse(allowed(self.path))

    def test_malformed(self):
        self.path.write_text("{}", encoding="utf8")
        with self.assertRaises(TypeError):
            manage(self.store, self.path, "allow", self.box)
        self.assertEqual(self.path.read_text(), "{}")

    def test_launcher_config(self):
        with patch.dict(os.environ, {"CODEX_HOME": str(self.path.parent)}, clear=True):
            self.assertEqual(launcher_settings(), {})
            target = configure(self.store.path, self.path, Path(sys.executable), 1, 3)
            settings = launcher_settings()
            self.assertEqual(settings["ALLOW"], str(self.path))
            self.assertEqual(settings["DB"], str(self.store.path))
            self.assertEqual(settings["HOURLY_BUDGET"], "3")
            with self.assertRaises(FileExistsError):
                configure(self.store.path, self.path, Path(sys.executable), 2, 5)
            with patch.dict(os.environ, {"AGENT_MAIL_CODEX_DB": "isolated"}):
                self.assertEqual(launcher_settings(), {"DB": "isolated"})
            target.write_text("{}", encoding="utf8")
            with self.assertRaises(ValueError):
                launcher_settings()
