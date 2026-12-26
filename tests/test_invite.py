import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_mail.local_store import Mailboxes
from agent_mail.sync import directory, invite
from agent_mail.sync.crypto import Device
from agent_mail.sync.replica import Replica


class Invitations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.a, self.b, self.c = [
            Replica(Mailboxes(Path(tmp.name) / name), Device.generate(), "lab") for name in "abc"
        ]
        self.url = "https://relay.example.org"
        self.token = "fixture-not-a-real-credential"
        self.peer = self.a.device_card
        self.pin = self.peer.fingerprint
        mock = patch.object(invite, "verify_registration")
        self.register = mock.start()
        self.addCleanup(mock.stop)
        self.env = invite.issue(self.a, self.b.device_card, self.b.device_card.fingerprint, self.url, self.token)
        self.register.reset_mock()

    def test_binding(self):
        self.assertNotIn(self.token, json.dumps(self.env))
        self.assertNotIn(self.url, json.dumps(self.env))
        for recipient, pin, url in ((self.c, self.pin, self.url), (self.b, "bad", self.url),
                                    (self.b, self.pin, "https://elsewhere.invalid")):
            with self.assertRaises(ValueError):
                invite.inspect_invite(recipient, self.env, pin, url)
        self.register.assert_not_called()
        self.assertEqual(invite.inspect_invite(self.b, self.env, self.pin, self.url), (self.peer, self.token))
        self.register.assert_called_once_with(self.url, self.token, self.b.device_card)

    def test_expiration(self):
        with patch("agent_mail.sync.invite.time.time", return_value=10**10), self.assertRaises(ValueError):
            invite.inspect_invite(self.b, self.env, self.pin, self.url)
        self.register.assert_not_called()

    def test_retry_and_replay(self):
        def conflict():
            raise FileExistsError()

        def accept(publish=None):
            directory.pair(self.b, self.peer, self.pin, share_all=True, invitation=self.env["id"], publish=publish)

        with self.assertRaises(FileExistsError):
            accept(conflict)
        self.assertFalse(self.b.pending())
        accept()
        directory.revoke(self.b, self.a.device)
        with self.assertRaisesRegex(ValueError, "already used"):
            accept()
        self.assertFalse(self.b.pending())
