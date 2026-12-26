"""The interactive gate must never accept a plain prompt or a tool output."""
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "scripts"), *sys.path]):
    from claude_live import check_claude, has_channel, main


class ProbeDiagnostics(unittest.TestCase):
    def test_interactive_warns_before_startup(self):
        with patch.object(sys, "argv", ["probe", "--interactive"]), patch("claude_live.exercise") as run:
            with redirect_stdout(StringIO()) as out:
                main()
            self.assertIn("api.anthropic.com", out.getvalue())
            run.assert_called_once()

    def test_incomplete_stages(self):
        api = SimpleNamespace(interactive=True, requests=0, channel=False, body_seen=False, calls=[])
        with redirect_stdout(StringIO()):
            with self.assertRaisesRegex(SystemExit, "no local model request"):
                check_claude(api, 1)
            api.requests = 1
            with self.assertRaisesRegex(SystemExit, "no matching Channel tag"):
                check_claude(api, "timeout")
            api.channel = True
            with self.assertRaisesRegex(SystemExit, "message body"):
                check_claude(api, 0)
            api.body_seen = True
            check_claude(api, 0)


class ChannelGate(unittest.TestCase):
    def test_matching_text(self):
        tag = '<channel source="mail" message_id="123">hello</channel>'
        for content in [tag, [{"type": "text", "text": tag}]]:
            self.assertTrue(has_channel([{"role": "user", "content": content}], "123"))

    def test_other_source_or_tool_result(self):
        tag = '<channel source="mail" message_id="123">hello</channel>'
        cases = [
            ("user", "123"),
            ("user", tag.replace("mail", "other")),
            ("user", tag.replace("123", "456")),
            ("assistant", tag),
            ("user", [{"type": "tool_result", "content": tag}]),
        ]
        for role, content in cases:
            self.assertFalse(has_channel([{"role": role, "content": content}], "123"))
