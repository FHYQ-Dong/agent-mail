import json
import os
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "scripts"), *sys.path]):
    from dsh_claude_live import answer_from_read, isolated_environment, notice_id, tool_result


class HarnessPair(unittest.TestCase):
    def test_answer_requires_read(self):
        challenge = "PRIVATE-" + "9" * 24 + " 3517 + 7905"
        with self.assertRaises(RuntimeError):
            answer_from_read([{"role": "user", "content": challenge}])
        item = {"role": "tool", "content": json.dumps({"message": {"body": challenge}})}
        self.assertEqual(answer_from_read([item]), "DSH-ANSWER-" + "9" * 24 + " 11422")
        with self.assertRaises(RuntimeError):
            answer_from_read([item, item])

    def test_notification_source(self):
        mid = str(uuid.uuid4())
        notice = "Agent Mail: use agent_mail read_message with message_id=" + mid
        self.assertEqual(notice_id([{"role": "user", "content": notice}]), mid)
        self.assertIsNone(notice_id([{"role": "user", "content": mid}]))
        self.assertIsNone(notice_id([{"role": "tool", "content": notice}]))

    def test_mcp_error_does_not_advance(self):
        block = {"type": "tool_result", "is_error": True, "content": '{"message_id":"not valid"}'}
        payload = {"messages": [{"role": "user", "content": [block]}]}
        with self.assertRaises(RuntimeError):
            tool_result(payload)
        block["is_error"] = False
        block["content"] = [{"type": "text", "text": '{"messages":[]}'}]
        self.assertEqual(tool_result(payload), {"messages": []})

    def test_environment(self):
        fake = {"ANTHROPIC_API_KEY": "fixture", "AGENT_MAIL_TOKEN": "fixture",
                "DEEPSEEK_API_KEY": "fixture", "CLAUDE_CONFIG_DIR": "fixture",
                "OPENAI_API_KEY": "fixture", "DSH_HOME": "fixture", "HTTPS_PROXY": "fixture"}
        with patch.dict(os.environ, fake, clear=True):
            self.assertNotIn("fixture", isolated_environment().values())
