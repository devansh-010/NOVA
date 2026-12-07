"""Unit tests for NovaBrain tool-calling loop."""

from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock

from src.nova.brain.llm import NovaBrain


class FakeDesktop:
    def open_app(self, app_command: str) -> str:
        return f"Opened {app_command}"

    def search_web(self, query: str) -> str:
        return f"Searched {query}"

    def paint_in_mspaint(self, description: str) -> str:
        return f"Painted {description}"


class FakeAndroid:
    def is_connected(self) -> bool:
        return True

    def send_file(self, local_path: str, remote_dir: str | None = None) -> str:
        return f"Sent {local_path} to {remote_dir or '/sdcard/Download'}"


class TestNovaBrain(unittest.TestCase):
    def test_tool_call_dispatch_and_final_reply(self) -> None:
        brain = NovaBrain(
            model="qwen2.5:7b",
            desktop_tools=FakeDesktop(),
            android_bridge=FakeAndroid(),
        )

        tool_call = SimpleNamespace(
            function=SimpleNamespace(
                name="open_app",
                arguments={"app_command": "notepad"},
            )
        )
        first_response = SimpleNamespace(
            message=SimpleNamespace(content="", tool_calls=[tool_call])
        )
        second_response = SimpleNamespace(
            message=SimpleNamespace(content="Notepad is open.", tool_calls=[])
        )

        mock_client = MagicMock()
        mock_client.chat.side_effect = [first_response, second_response]
        brain.client = mock_client

        reply = brain.handle_command("Open notepad")

        self.assertEqual(reply, "Notepad is open.")
        self.assertEqual(mock_client.chat.call_count, 2)
        tool_messages = [m for m in brain.messages if m["role"] == "tool"]
        self.assertEqual(len(tool_messages), 1)
        self.assertEqual(tool_messages[0]["tool_name"], "open_app")
        self.assertEqual(tool_messages[0]["content"], "Opened notepad")


if __name__ == "__main__":
    unittest.main()
