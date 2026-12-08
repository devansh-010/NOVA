"""Unit tests for expanded DesktopTools, NovaBrain tools, and Jarvis UI controller."""

import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from src.nova.brain.llm import SYSTEM_PROMPT, NovaBrain
from src.nova.main import main, parse_args
from src.nova.tools.browser import BrowserTools
from src.nova.tools.desktop import DesktopTools, _enable_dpi_awareness
from src.nova.ui.app import (
    PYSIDE6_AVAILABLE,
    NovaState,
    NovaUIController,
    check_ollama_status,
)


class TestDesktopTools(unittest.TestCase):
    def test_open_app_resolves_chrome_via_install_path(self) -> None:
        tools = DesktopTools()
        chrome_path = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

        with (
            patch("src.nova.tools.desktop.shutil.which", return_value=None),
            patch("src.nova.tools.desktop._lookup_windows_app_path", return_value=None),
            patch(
                "src.nova.tools.desktop.Path.is_file",
                autospec=True,
                side_effect=lambda p: str(p) == chrome_path,
            ),
            patch(
                "src.nova.tools.desktop.os.path.expandvars",
                side_effect=lambda s: s.replace(r"%ProgramFiles%", r"C:\Program Files"),
            ),
            patch("src.nova.tools.desktop.subprocess.Popen") as mock_popen,
            patch("src.nova.tools.desktop.time.sleep") as mock_sleep,
        ):
            result = tools.open_app("chrome")

        self.assertEqual(result, "Launched chrome.")
        mock_popen.assert_called_once_with([chrome_path])
        mock_sleep.assert_called_once_with(0.8)

    def test_open_app_resolves_spotify_uri_fallback(self) -> None:
        tools = DesktopTools(open_delay=0)
        with (
            patch("src.nova.tools.desktop.shutil.which", return_value=None),
            patch("src.nova.tools.desktop._lookup_windows_app_path", return_value=None),
            patch("src.nova.tools.desktop.Path.is_file", return_value=False),
            patch("src.nova.tools.desktop.os.startfile", create=True) as mock_startfile,
        ):
            result = tools.open_app("spotify")

        self.assertEqual(result, "Launched spotify.")
        mock_startfile.assert_called_once_with("spotify:")

    def test_close_app_kills_matching_process_and_handles_missing(self) -> None:
        tools = DesktopTools()
        ok_proc = SimpleNamespace(returncode=0, stdout="SUCCESS", stderr="")
        not_found = SimpleNamespace(
            returncode=128,
            stdout="",
            stderr='ERROR: The process "notepad.exe" not found.',
        )

        with patch("src.nova.tools.desktop.subprocess.run", return_value=ok_proc) as mock_run:
            self.assertEqual(tools.close_app("notepad"), "Closed notepad.")
        mock_run.assert_called_once_with(
            ["taskkill", "/IM", "notepad.exe"],
            capture_output=True,
            text=True,
            check=False,
        )

        with patch("src.nova.tools.desktop.subprocess.run", return_value=not_found):
            self.assertEqual(
                tools.close_app("notepad"),
                "No running 'notepad' process found.",
            )

    def test_open_url_normalizes_scheme(self) -> None:
        tools = DesktopTools()
        with patch("src.nova.tools.desktop.webbrowser.open") as mock_open:
            result = tools.open_url("github.com")

        self.assertEqual(result, "Opened https://github.com.")
        mock_open.assert_called_once_with("https://github.com")

    def test_type_text_uses_pyautogui_and_focuses_window(self) -> None:
        tools = DesktopTools()
        with patch("src.nova.tools.desktop.pyautogui") as mock_gui:
            result = tools.type_text("Hello NOVA")

        self.assertEqual(result, "Typed 10 characters.")
        mock_gui.write.assert_called_once_with("Hello NOVA", interval=0.02)

        with (
            patch("src.nova.tools.desktop.win32gui", MagicMock()),
            patch.object(tools, "focus_window", return_value=True) as mock_focus,
            patch("src.nova.tools.desktop.pyautogui") as mock_gui,
        ):
            result = tools.type_text("NOVA", window_title="Notepad")

        mock_focus.assert_called_once_with("Notepad")
        mock_gui.write.assert_called_once_with("NOVA", interval=0.02)
        self.assertEqual(result, "Typed 4 characters.")

        with (
            patch("src.nova.tools.desktop.win32gui", MagicMock()),
            patch.object(tools, "focus_window", return_value=False),
            patch("src.nova.tools.desktop.pyautogui") as mock_gui,
        ):
            missing = tools.type_text("NOVA", window_title="Notepad")

        mock_gui.write.assert_not_called()
        self.assertIn("Could not find an open window", missing)

    def test_paint_in_mspaint_draws_within_safe_canvas(self) -> None:
        tools = DesktopTools(open_delay=0)
        window_rect = (100, 50, 1100, 850)
        cx1, cy1, cx2, cy2 = tools.compute_paint_canvas_bounds(window_rect)
        self.assertGreaterEqual(cy1, 50 + 195)
        self.assertLess(cx2, 1100)
        self.assertLess(cy2, 850)

        with (
            patch.object(tools, "open_app", return_value="Launched mspaint.") as mock_open,
            patch.object(tools, "focus_window", return_value=True) as mock_focus,
            patch.object(tools, "get_window_rect", return_value=window_rect),
            patch("src.nova.tools.desktop.pyautogui") as mock_gui,
            patch("src.nova.tools.desktop.time.sleep"),
        ):
            mock_gui.PAUSE = 0.1
            res = tools.paint_in_mspaint("a house with a sun")

        mock_open.assert_called_once_with("mspaint")
        mock_focus.assert_called_once_with("Paint")
        mock_gui.click.assert_called_once_with(cx1 + 10, cy1 + 10)
        self.assertEqual(mock_gui.PAUSE, 0.1)
        self.assertIn("house", res)
        self.assertIn("sun", res)
        self.assertGreater(mock_gui.mouseDown.call_count, 5)
        self.assertEqual(mock_gui.mouseDown.call_count, mock_gui.mouseUp.call_count)
        for call in mock_gui.moveTo.call_args_list:
            px, py = call.args[0], call.args[1]
            self.assertTrue(cx1 <= px <= cx2, f"x={px} outside [{cx1}, {cx2}]")
            self.assertTrue(cy1 <= py <= cy2, f"y={py} outside [{cy1}, {cy2}]")

    def test_paint_scenery_and_smooth_circle_pause_restoration(self) -> None:
        tools = DesktopTools(open_delay=0)
        window_rect = (0, 0, 1000, 800)

        for prompt in ("draw a scenery", "peaceful nature", "sunset over hills"):
            with (
                patch.object(tools, "open_app", return_value="Launched mspaint."),
                patch.object(tools, "focus_window", return_value=True),
                patch.object(tools, "get_window_rect", return_value=window_rect),
                patch("src.nova.tools.desktop.pyautogui") as mock_gui,
                patch("src.nova.tools.desktop.time.sleep"),
            ):
                mock_gui.PAUSE = 0.25
                observed_pauses: list[float] = []
                mock_gui.moveTo.side_effect = lambda *_a, **_kw: observed_pauses.append(
                    mock_gui.PAUSE
                )
                res = tools.paint_in_mspaint(prompt)

            self.assertIn("scenery (mountains, sun, tree)", res)
            self.assertTrue(all(p == 0.005 for p in observed_pauses))
            self.assertEqual(mock_gui.PAUSE, 0.25)

        # Verify PAUSE is restored even if moveTo raises mid-circle.
        with patch("src.nova.tools.desktop.pyautogui") as mock_gui:
            mock_gui.PAUSE = 0.15
            mock_gui.moveTo.side_effect = [None, RuntimeError("aborted")]
            with self.assertRaises(RuntimeError):
                tools._draw_circle(0.5, 0.5, 0.2, (0, 200, 800, 800))
            mock_gui.mouseUp.assert_called_once_with(button="left")
            self.assertEqual(mock_gui.PAUSE, 0.15)

    def test_play_music_defaults_to_spotify_and_supports_youtube_and_local(self) -> None:
        tools = DesktopTools(spotify_load_delay=0.1, spotify_window_timeout=1.2)
        with (
            patch("src.nova.tools.desktop.os.startfile", create=True) as mock_startfile,
            patch.object(tools, "focus_window", return_value=False),
            patch("src.nova.tools.desktop.time.sleep"),
        ):
            res = tools.play_music("Blinding Lights")
        self.assertIn("Spotify", res)
        mock_startfile.assert_called_once_with("spotify:search:Blinding%20Lights")

        # Auto-play via window polling + hover + green Play-button screenshot detection
        rect = (100, 50, 1100, 750)  # w=1000, h=700 -> scan region starts at (320, 134)
        scan_w = 1000 - 220 - 30  # 750
        scan_h = 700 - 84 - 98  # 518
        fake_shot = np.zeros((scan_h, scan_w, 3), dtype=np.uint8)
        # Place a Spotify green (#1ED760) Play button patch centered at (160, 180) inside scan region
        fake_shot[170:191, 150:171] = (30, 215, 96)

        with (
            patch("src.nova.tools.desktop.os.startfile", create=True),
            patch.object(
                tools, "focus_window", side_effect=[False, False, True, True]
            ) as mock_focus,
            patch.object(tools, "get_window_rect", return_value=rect),
            patch("src.nova.tools.desktop.pyautogui") as mock_gui,
            patch("src.nova.tools.desktop.time.sleep") as mock_sleep,
        ):
            mock_gui.screenshot.return_value = fake_shot
            play_res = tools.play_music("Blinding Lights")

        self.assertEqual(play_res, "Playing 'Blinding Lights' on Spotify.")
        self.assertGreaterEqual(mock_focus.call_count, 3)
        mock_sleep.assert_any_call(0.1)
        mock_gui.moveTo.assert_called_once_with(450, 274, duration=0.1)
        mock_gui.screenshot.assert_called_once_with(region=(320, 134, 750, 518))
        mock_gui.click.assert_called_once_with(320 + 160, 134 + 180)

        # Fallback to song-row double-click when no green button is detected
        empty_shot = np.zeros((scan_h, scan_w, 3), dtype=np.uint8)
        with (
            patch("src.nova.tools.desktop.os.startfile", create=True),
            patch.object(tools, "focus_window", return_value=True),
            patch.object(tools, "get_window_rect", return_value=rect),
            patch("src.nova.tools.desktop.pyautogui") as mock_gui,
            patch("src.nova.tools.desktop.time.sleep"),
        ):
            mock_gui.screenshot.return_value = empty_shot
            fallback_res = tools.play_music("Blinding Lights")
        self.assertEqual(fallback_res, "Playing 'Blinding Lights' on Spotify.")
        mock_gui.doubleClick.assert_called_once_with(720, 288)

        # Auto-play keyboard fallback when rect is unavailable
        with (
            patch("src.nova.tools.desktop.os.startfile", create=True),
            patch.object(tools, "focus_window", return_value=True),
            patch.object(tools, "get_window_rect", return_value=None),
            patch("src.nova.tools.desktop.pyautogui") as mock_gui,
            patch("src.nova.tools.desktop.time.sleep"),
        ):
            kb_res = tools.play_music("Daft Punk")
        self.assertEqual(kb_res, "Playing 'Daft Punk' on Spotify.")
        self.assertEqual(
            [c.args[0] for c in mock_gui.press.call_args_list],
            ["tab", "enter"],
        )

        with patch("src.nova.tools.desktop.webbrowser.open") as mock_open:
            yt_res = tools.play_music("Lo-fi beats", platform="youtube")
        self.assertIn("YouTube", yt_res)
        mock_open.assert_called_once_with(
            "https://www.youtube.com/results?search_query=Lo-fi+beats"
        )

        fake_track = MagicMock(spec=Path)
        fake_track.is_file.return_value = True
        fake_track.suffix = ".mp3"
        fake_track.name = "Midnight City.mp3"
        fake_track.__str__.return_value = r"C:\Users\Test\Music\Midnight City.mp3"

        with (
            patch("src.nova.tools.desktop.Path.exists", return_value=True),
            patch("src.nova.tools.desktop.Path.rglob", return_value=[fake_track]),
            patch("src.nova.tools.desktop.os.startfile", create=True) as mock_startfile,
        ):
            local_res = tools.play_music("midnight", platform="local")
        self.assertIn("Midnight City.mp3", local_res)
        mock_startfile.assert_called_once_with(r"C:\Users\Test\Music\Midnight City.mp3")

    def test_media_control_sends_windows_media_keys(self) -> None:
        tools = DesktopTools()
        with patch("src.nova.tools.desktop.win32api") as mock_win32api:
            self.assertIn("play/pause", tools.media_control("play_pause").lower())
            self.assertIn("next", tools.media_control("next").lower())
            self.assertIn("previous", tools.media_control("previous").lower())
            self.assertIn("stopped", tools.media_control("stop").lower())

        vk_codes = [c.args[0] for c in mock_win32api.keybd_event.call_args_list]
        self.assertEqual(vk_codes, [0xB3, 0xB3, 0xB0, 0xB0, 0xB1, 0xB1, 0xB2, 0xB2])
        self.assertIn("Unknown media action", tools.media_control("rewind_tape"))

    def test_set_volume_uses_pycaw_and_falls_back_to_vk(self) -> None:
        tools = DesktopTools()
        endpoint = MagicMock()
        endpoint.GetMasterVolumeLevelScalar.return_value = 0.40

        with (
            patch.object(tools, "_get_pycaw_endpoint", return_value=(endpoint, False)),
            patch("src.nova.tools.desktop.pythoncom", None),
        ):
            self.assertEqual(tools.set_volume("set", level=120), "Volume set to 100%.")
            endpoint.SetMasterVolumeLevelScalar.assert_called_with(1.0, None)

            self.assertEqual(tools.set_volume("mute"), "Audio muted.")
            endpoint.SetMute.assert_called_with(1, None)

            self.assertEqual(tools.set_volume("unmute"), "Audio unmuted.")
            endpoint.SetMute.assert_called_with(0, None)

            self.assertEqual(tools.set_volume("up"), "Volume increased to 50%.")
            self.assertAlmostEqual(
                endpoint.SetMasterVolumeLevelScalar.call_args.args[0], 0.50, places=2
            )

            self.assertEqual(tools.set_volume("down"), "Volume decreased to 30%.")
            self.assertAlmostEqual(
                endpoint.SetMasterVolumeLevelScalar.call_args.args[0], 0.30, places=2
            )

        with (
            patch.object(tools, "_get_pycaw_endpoint", return_value=(None, False)),
            patch("src.nova.tools.desktop.win32api") as mock_win32api,
        ):
            self.assertEqual(tools.set_volume("up"), "Volume up command sent.")
            self.assertEqual(mock_win32api.keybd_event.call_args_list[0].args[0], 0xAF)

    def test_dpi_awareness_click_at_and_verify_mouse_position(self) -> None:
        fake_windll = MagicMock()
        with (
            patch("src.nova.tools.desktop.sys.platform", "win32"),
            patch("src.nova.tools.desktop.ctypes.windll", fake_windll, create=True),
        ):
            self.assertTrue(_enable_dpi_awareness())
            fake_windll.shcore.SetProcessDpiAwareness.assert_called_once_with(2)

            fake_windll.shcore.SetProcessDpiAwareness.side_effect = OSError("unsupported")
            self.assertTrue(_enable_dpi_awareness())
            fake_windll.user32.SetProcessDPIAware.assert_called_once()

        tools = DesktopTools()
        with patch("src.nova.tools.desktop.pyautogui") as mock_gui:
            mock_gui.position.return_value = (640, 360)
            mock_gui.size.return_value = (1920, 1080)

            res = tools.click_at(640, 360)
            mock_gui.moveTo.assert_called_with(640, 360, duration=0.1)
            mock_gui.click.assert_called_once_with(640, 360)
            self.assertIn("Clicked at (640, 360)", res)
            self.assertIn("cursor verified at (640, 360)", res)

            dbl_res = tools.click_at(640, 360, double_click=True)
            mock_gui.doubleClick.assert_called_once_with(640, 360)
            self.assertIn("Double-clicked at (640, 360)", dbl_res)

            pos_res = tools.verify_mouse_position()
            self.assertIn("(640, 360)", pos_res)
            self.assertIn("1920x1080", pos_res)

    def test_get_open_windows_lists_visible_and_foreground(self) -> None:
        tools = DesktopTools()
        windows = {
            1: (True, "YouTube - Google Chrome"),
            2: (False, "Hidden Background Window"),
            3: (True, ""),
            4: (True, "Spotify Free"),
            5: (True, "YouTube - Google Chrome"),  # duplicate title
        }

        fake_win32gui = MagicMock()
        fake_win32gui.EnumWindows.side_effect = lambda cb, extra: [
            cb(hwnd, extra) for hwnd in windows
        ]
        fake_win32gui.IsWindowVisible.side_effect = lambda hwnd: windows[hwnd][0]
        fake_win32gui.GetWindowText.side_effect = lambda hwnd: windows[hwnd][1]
        fake_win32gui.GetForegroundWindow.return_value = 1

        with patch("src.nova.tools.desktop.win32gui", fake_win32gui):
            result = tools.get_open_windows()

        self.assertIn("Foreground window: YouTube - Google Chrome", result)
        self.assertIn("Open windows (2): YouTube - Google Chrome, Spotify Free", result)

        with patch("src.nova.tools.desktop.win32gui", None):
            self.assertIn("unavailable", tools.get_open_windows())

    def test_see_screen_captures_jpeg_and_queries_vision_model(self) -> None:
        from PIL import Image

        tools = DesktopTools()
        self.assertEqual(tools.vision_model, "moondream")
        self.assertEqual(tools.vision_max_width, 640)
        self.assertEqual(tools.vision_timeout, 60.0)

        fake_img = Image.new("RGBA", (1920, 1080), color=(10, 20, 30, 255))
        mock_client = MagicMock()
        mock_client.chat.return_value = SimpleNamespace(
            message=SimpleNamespace(
                content="Chrome is open on YouTube. First video thumbnail is around (320, 180)."
            )
        )

        with (
            patch("src.nova.tools.desktop.pyautogui") as mock_gui,
            patch("src.nova.tools.desktop.ollama") as mock_ollama,
        ):
            mock_gui.screenshot.return_value = fake_img
            mock_ollama.Client.return_value = mock_client
            result = tools.see_screen("Where is the first YouTube video?")

        # (320, 180) in 640x360 scales back to (960, 540) in 1920x1080
        self.assertIn("(960, 540)", result)
        self.assertIn("1920x1080", result)
        mock_ollama.Client.assert_called_once_with(
            host="http://localhost:11434",
            timeout=60.0,
        )
        chat_kwargs = mock_client.chat.call_args.kwargs
        self.assertEqual(chat_kwargs["model"], "moondream")
        self.assertEqual(chat_kwargs["keep_alive"], 0)
        self.assertEqual(chat_kwargs["options"], {"temperature": 0.1, "num_predict": 180})

        msg = chat_kwargs["messages"][0]
        self.assertIn("640x360", msg["content"])
        self.assertIn("pixel coordinates", msg["content"])
        self.assertIn("Where is the first YouTube video?", msg["content"])
        img_bytes = msg["images"][0]
        self.assertTrue(img_bytes.startswith(b"\xff\xd8"))
        with Image.open(io.BytesIO(img_bytes)) as sent_img:
            self.assertEqual(sent_img.size, (640, 360))
            self.assertEqual(sent_img.format, "JPEG")

        # Non-coordinate question uses minimal prompt without coordinate instructions
        with (
            patch("src.nova.tools.desktop.pyautogui") as mock_gui,
            patch("src.nova.tools.desktop.ollama") as mock_ollama,
        ):
            mock_gui.screenshot.return_value = fake_img
            mock_ollama.Client.return_value = mock_client
            mock_client.chat.return_value = SimpleNamespace(
                message=SimpleNamespace(content=""),
                done_reason="stop",
                eval_count=0,
            )
            empty_res = tools.see_screen("What is open right now?")
        simple_prompt = mock_client.chat.call_args.kwargs["messages"][0]["content"]
        self.assertEqual(simple_prompt, "Look at this screenshot. What is open right now?")
        self.assertIn("empty response", empty_res)
        self.assertIn("done_reason='stop'", empty_res)

        with (
            patch("src.nova.tools.desktop.pyautogui") as mock_gui,
            patch("src.nova.tools.desktop.ollama") as mock_ollama,
        ):
            mock_gui.screenshot.return_value = fake_img
            mock_ollama.Client.return_value = mock_client
            mock_client.chat.side_effect = TimeoutError("read timed out")
            timeout_res = tools.see_screen()
        self.assertIn("timed out after 60s", timeout_res)

        with patch("src.nova.tools.desktop.pyautogui") as mock_gui:
            mock_gui.screenshot.side_effect = OSError("screen grab failed")
            err_res = tools.see_screen()
        self.assertIn("Could not capture screen", err_res)

    def test_scale_vision_coordinates_no_scale_when_not_resized(self) -> None:
        raw = "Button is at (200, 150)."
        self.assertEqual(
            DesktopTools._scale_vision_coordinates(raw, (1000, 800), (1000, 800)),
            raw,
        )

    def test_brain_registers_and_reports_new_tools(self) -> None:
        desktop = MagicMock()
        desktop.open_url.return_value = "Opened https://example.com."
        desktop.type_text.return_value = "Typed 5 characters."
        desktop.close_app.return_value = "Closed notepad."
        desktop.play_music.return_value = "Opened Spotify search for 'Daft Punk'."
        desktop.see_screen.return_value = "YouTube video visible at (480, 360)."
        desktop.click_at.return_value = "Clicked at (480, 360) (cursor verified at (480, 360))."
        desktop.get_open_windows.return_value = "Foreground window: Chrome\nOpen windows (1): Chrome"
        browser = MagicMock()
        browser.open_webpage.return_value = "Opened https://github.com."
        browser.search_youtube.return_value = "Searched YouTube for 'lofi beats'."
        browser.click_youtube_video.return_value = "Playing YouTube video #1: 'Lofi Radio'."
        android = MagicMock()

        with patch("src.nova.brain.llm.ollama") as mock_ollama:
            brain = NovaBrain(
                model="nova",
                desktop_tools=desktop,
                android_bridge=android,
                browser_tools=browser,
                timeout=30.0,
            )
        mock_ollama.Client.assert_called_once_with(
            host="http://localhost:11434",
            timeout=30.0,
        )
        self.assertIn("Your name is NOVA", SYSTEM_PROMPT)
        self.assertIn("get_open_windows", SYSTEM_PROMPT)
        self.assertIn("click_youtube_video", SYSTEM_PROMPT)
        self.assertIn("see_screen", SYSTEM_PROMPT)
        self.assertIn("NEVER call click_at with guessed", SYSTEM_PROMPT)
        self.assertIn("Never mention Android", SYSTEM_PROMPT)
        for tool_name in (
            "close_app",
            "open_url",
            "open_webpage",
            "type_text",
            "click_at",
            "get_open_windows",
            "search_youtube",
            "click_youtube_video",
            "see_screen",
            "paint_in_mspaint",
            "play_music",
            "media_control",
            "set_volume",
        ):
            self.assertIn(tool_name, brain.tool_map)

        self.assertIn("Spotify", brain.tool_map["play_music"]("Daft Punk"))
        desktop.play_music.assert_called_once_with(query="Daft Punk", platform="spotify")
        self.assertIn("Foreground window: Chrome", brain.tool_map["get_open_windows"]())
        self.assertIn("github.com", brain.tool_map["open_webpage"]("github.com"))
        self.assertIn("lofi beats", brain.tool_map["search_youtube"]("lofi beats"))
        self.assertIn("Playing YouTube video #1", brain.tool_map["click_youtube_video"](1))
        self.assertIn("(480, 360)", brain.tool_map["see_screen"]("Find video"))
        self.assertIn("Clicked at (480, 360)", brain.tool_map["click_at"](480, 360))

        tc1 = SimpleNamespace(
            function=SimpleNamespace(name="open_url", arguments={"url": "example.com"})
        )
        tc2 = SimpleNamespace(
            function=SimpleNamespace(
                name="type_text",
                arguments={"text": "hello", "window_title": "Notepad"},
            )
        )
        first = SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[tc1, tc2]))
        second = SimpleNamespace(message=SimpleNamespace(content="All set.", tool_calls=[]))

        mock_client = MagicMock()
        mock_client.chat.side_effect = [first, second]
        brain.client = mock_client

        recorded_tools: list[tuple[str, dict, str]] = []
        reply = brain.handle_command(
            "Open example.com and type hello",
            on_tool_call=lambda n, a, r: recorded_tools.append((n, a, r)),
        )

        self.assertEqual(reply, "All set.")
        mock_client.chat.side_effect = TimeoutError("read timed out")
        timeout_reply = brain.handle_command("Check status")
        self.assertIn("timed out after 30s", timeout_reply)
        self.assertEqual(
            recorded_tools,
            [
                ("open_url", {"url": "example.com"}, "Opened https://example.com."),
                (
                    "type_text",
                    {"text": "hello", "window_title": "Notepad"},
                    "Typed 5 characters.",
                ),
            ],
        )


class TestUIControllerAndWiring(unittest.TestCase):
    def test_text_command_transitions_and_mute_toggle(self) -> None:
        states: list[NovaState] = []
        logs: list[tuple[str, str]] = []

        def fake_handle_command(text: str, on_tool_call=None) -> str:
            if on_tool_call:
                on_tool_call("open_app", {"app_command": "chrome"}, "Launched chrome.")
            return f"Done: {text}"

        brain = MagicMock()
        brain.handle_command.side_effect = fake_handle_command
        stt = MagicMock()
        tts = MagicMock()

        ctrl = NovaUIController(
            brain=brain,
            stt=stt,
            tts=tts,
            verbal_reply=True,
            on_state=states.append,
            on_log=lambda r, m: logs.append((r, m)),
        )

        reply = ctrl.process_text_command("Open chrome")
        self.assertEqual(reply, "Done: Open chrome")
        self.assertEqual(states, [NovaState.THINKING, NovaState.SPEAKING, NovaState.IDLE])
        tts.speak.assert_called_once_with("Done: Open chrome")
        self.assertEqual([r for r, _ in logs], ["YOU", "TOOL", "NOVA"])

        tts.reset_mock()
        states.clear()
        ctrl.verbal_reply = False
        ctrl.process_text_command("Open notepad")
        tts.speak.assert_not_called()
        self.assertEqual(states, [NovaState.THINKING, NovaState.IDLE])

    def test_voice_turn_with_and_without_wake_word(self) -> None:
        states: list[NovaState] = []
        brain = MagicMock()
        brain.handle_command.return_value = "Notepad is open."
        stt = MagicMock()
        stt.has_microphone.return_value = True
        stt.listen.side_effect = [
            "background chatter",
            "NOVA.",
            "Open YouTube, NOVA",
        ]
        tts = MagicMock()

        ctrl = NovaUIController(
            brain=brain,
            stt=stt,
            tts=tts,
            wake_word="nova",
            on_state=states.append,
        )

        self.assertEqual(ctrl.process_voice_turn(require_wake_word=True), "")
        self.assertEqual(ctrl.process_voice_turn(require_wake_word=True), "")
        brain.handle_command.assert_not_called()

        reply = ctrl.process_voice_turn(require_wake_word=True)
        self.assertEqual(reply, "Notepad is open.")
        brain.handle_command.assert_called_once_with("Open YouTube", on_tool_call=unittest.mock.ANY)
        tts.speak.assert_called_once_with("Notepad is open.")
        self.assertEqual(states[-1], NovaState.IDLE)

    def test_check_ollama_status(self) -> None:
        payload = json.dumps({"models": [{"name": "qwen2.5:7b"}]}).encode("utf-8")
        with patch(
            "src.nova.ui.app.urllib.request.urlopen",
            return_value=io.BytesIO(payload),
        ):
            ok, label = check_ollama_status("http://localhost:11434", "qwen2.5:7b")
        self.assertTrue(ok)
        self.assertIn("Online", label)

        with patch(
            "src.nova.ui.app.urllib.request.urlopen",
            side_effect=OSError("connection refused"),
        ):
            ok_off, label_off = check_ollama_status("http://localhost:11434", "qwen2.5:7b")
        self.assertFalse(ok_off)
        self.assertIn("Offline", label_off)

    def test_main_ui_flag_invokes_run_ui_app(self) -> None:
        args = parse_args(["--ui"])
        self.assertTrue(args.ui)
        with patch("src.nova.main.run_ui_app", return_value=0) as mock_run_ui:
            with self.assertRaises(SystemExit) as ctx:
                main(["--ui"])
        self.assertEqual(ctx.exception.code, 0)
        mock_run_ui.assert_called_once()

    @unittest.skipUnless(PYSIDE6_AVAILABLE, "PySide6 not installed")
    def test_pyside6_window_and_mini_overlay_offscreen(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from src.nova.ui.app import NovaMainWindow, NovaMiniOverlay

        app = QApplication.instance() or QApplication([])
        brain = MagicMock()
        stt = MagicMock()
        tts = MagicMock()
        android = MagicMock()
        android.is_connected.return_value = False

        with patch("src.nova.ui.app.QSystemTrayIcon.isSystemTrayAvailable", return_value=False):
            win = NovaMainWindow(
                brain=brain,
                stt=stt,
                tts=tts,
                android=android,
                model_name="nova",
                base_url="http://localhost:11434",
            )
            win.orb.set_state(NovaState.SPEAKING)
            self.assertEqual(win.windowTitle(), "N.O.V.A. — Neural Omnichannel Virtual Agent")

            # Verify mini overlay flags, state/activity updates, and show/hide lifecycle
            self.assertIsInstance(win.mini_overlay, NovaMiniOverlay)
            flags = win.mini_overlay.windowFlags()
            self.assertTrue(bool(flags & Qt.FramelessWindowHint))
            self.assertTrue(bool(flags & Qt.WindowStaysOnTopHint))
            self.assertTrue(bool(flags & Qt.Tool))

            win._on_state_changed(NovaState.LISTENING)
            self.assertEqual(win.mini_overlay.state_label.text(), "Listening...")
            win._append_log("VOICE", "Open YouTube")
            self.assertEqual(win.mini_overlay.activity_label.text(), 'Heard: "Open YouTube"')
            win._append_log("TOOL", "click_youtube_video(index=1) -> Playing")
            self.assertEqual(win.mini_overlay.activity_label.text(), "Tool: click_youtube_video")

            win._minimize_to_mini_hud()
            app.processEvents()
            self.assertTrue(win.mini_overlay.isVisible())

            win._restore_from_tray()
            app.processEvents()
            self.assertFalse(win.mini_overlay.isVisible())

            win._quitting = True
            win.close()
        app.processEvents()


class TestBrowserTools(unittest.TestCase):
    def test_open_webpage_search_youtube_and_click_video(self) -> None:
        fake_vid_1 = MagicMock()
        fake_vid_1.is_visible.return_value = True
        fake_vid_1.get_attribute.side_effect = lambda attr: {
            "href": "/watch?v=abc123",
            "title": "First Lofi Video",
        }.get(attr)

        fake_vid_dup = MagicMock()
        fake_vid_dup.is_visible.return_value = True
        fake_vid_dup.get_attribute.side_effect = lambda attr: {
            "href": "/watch?v=abc123",
            "title": "First Lofi Video",
        }.get(attr)

        fake_vid_2 = MagicMock()
        fake_vid_2.is_visible.return_value = True
        fake_vid_2.get_attribute.side_effect = lambda attr: {
            "href": "/watch?v=xyz789",
            "title": "Second Jazz Mix",
        }.get(attr)

        fake_hidden = MagicMock()
        fake_hidden.is_visible.return_value = False

        fake_page = MagicMock()
        fake_page.is_closed.return_value = False
        fake_page.title.return_value = "GitHub"
        fake_page.url = "https://www.youtube.com/results?search_query=lofi"
        fake_page.locator.return_value.all.return_value = [
            fake_hidden,
            fake_vid_1,
            fake_vid_dup,
            fake_vid_2,
        ]

        fake_context = MagicMock()
        fake_context.new_page.return_value = fake_page
        fake_browser = MagicMock()
        fake_browser.is_connected.return_value = True
        fake_browser.new_context.return_value = fake_context
        fake_pw = MagicMock()
        fake_pw.chromium.launch.return_value = fake_browser

        with patch("src.nova.tools.browser.sync_playwright") as mock_sync_pw:
            mock_sync_pw.return_value.start.return_value = fake_pw
            bt = BrowserTools(headless=True)
            try:
                open_res = bt.open_webpage("github.com")
                self.assertEqual(open_res, "Opened https://github.com (GitHub).")
                fake_page.goto.assert_called_with(
                    "https://github.com",
                    wait_until="domcontentloaded",
                    timeout=20000,
                )

                yt_res = bt.search_youtube("lofi beats")
                self.assertEqual(yt_res, "Searched YouTube for 'lofi beats'.")
                fake_page.goto.assert_called_with(
                    "https://www.youtube.com/results?search_query=lofi+beats",
                    wait_until="domcontentloaded",
                    timeout=20000,
                )

                click_res = bt.click_youtube_video(2)
                self.assertEqual(click_res, "Playing YouTube video #2: 'Second Jazz Mix'.")
                fake_vid_2.scroll_into_view_if_needed.assert_called_once()
                fake_vid_2.click.assert_called_once()

                oob_res = bt.click_youtube_video(5)
                self.assertIn("Only found 2 visible YouTube videos", oob_res)
                self.assertIn("1 or greater", bt.click_youtube_video(0))
            finally:
                bt.close()


if __name__ == "__main__":
    unittest.main()
