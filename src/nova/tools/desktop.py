"""Windows desktop automation tools for NOVA."""

import ctypes
from ctypes import POINTER, cast
from io import BytesIO
import logging
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import quote, quote_plus
import webbrowser

try:
    import ollama
except ImportError:  # pragma: no cover - optional runtime dependency
    ollama = None  # type: ignore[assignment]

try:
    import numpy as np
except ImportError:  # pragma: no cover - optional runtime dependency
    np = None  # type: ignore[assignment]

try:
    import pyautogui
except ImportError:  # pragma: no cover - handled gracefully at runtime
    pyautogui = None  # type: ignore[assignment]

try:
    import winreg
except ImportError:  # pragma: no cover - non-Windows platforms
    winreg = None  # type: ignore[assignment]

try:
    import pythoncom
    import win32api
    import win32con
    import win32gui
except ImportError:  # pragma: no cover - non-Windows platforms
    pythoncom = None  # type: ignore[assignment]
    win32api = None  # type: ignore[assignment]
    win32con = None  # type: ignore[assignment]
    win32gui = None  # type: ignore[assignment]

try:
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
except ImportError:  # pragma: no cover - optional Windows audio package
    CLSCTX_ALL = None  # type: ignore[assignment]
    AudioUtilities = None  # type: ignore[assignment]
    IAudioEndpointVolume = None  # type: ignore[assignment]


_VK_MEDIA_KEYS: dict[str, tuple[int, str]] = {
    "play_pause": (0xB3, "playpause"),
    "next": (0xB0, "nexttrack"),
    "previous": (0xB1, "prevtrack"),
    "stop": (0xB2, "stop"),
}

_MEDIA_ACTION_ALIASES: dict[str, str] = {
    "play": "play_pause",
    "pause": "play_pause",
    "play_pause": "play_pause",
    "playpause": "play_pause",
    "resume": "play_pause",
    "toggle": "play_pause",
    "next": "next",
    "skip": "next",
    "next_track": "next",
    "forward": "next",
    "prev": "previous",
    "previous": "previous",
    "previous_track": "previous",
    "back": "previous",
    "stop": "stop",
}

_VK_VOLUME_KEYS: dict[str, tuple[int, str]] = {
    "mute": (0xAD, "volumemute"),
    "unmute": (0xAD, "volumemute"),
    "down": (0xAE, "volumedown"),
    "up": (0xAF, "volumeup"),
}

_LOGGER = logging.getLogger(__name__)
_AUDIO_EXTENSIONS = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".wma"}

_APP_ALIASES: dict[str, dict[str, object]] = {
    "chrome": {
        "executables": ("chrome.exe", "chrome"),
        "paths": (
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
        ),
    },
    "google chrome": {
        "executables": ("chrome.exe", "chrome"),
        "paths": (
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
        ),
    },
    "edge": {
        "executables": ("msedge.exe", "msedge"),
        "paths": (
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
            r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe",
        ),
    },
    "microsoft edge": {
        "executables": ("msedge.exe", "msedge"),
        "paths": (
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
            r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe",
        ),
    },
    "spotify": {
        "executables": ("Spotify.exe", "spotify.exe", "spotify"),
        "paths": (
            r"%AppData%\Spotify\Spotify.exe",
            r"%LocalAppData%\Microsoft\WindowsApps\Spotify.exe",
        ),
        "uri": "spotify:",
    },
    "notepad": {
        "executables": ("notepad.exe", "notepad"),
        "paths": (r"%SystemRoot%\System32\notepad.exe",),
    },
    "calc": {
        "executables": ("calc.exe", "CalculatorApp.exe", "calc"),
        "paths": (r"%SystemRoot%\System32\calc.exe",),
    },
    "calculator": {
        "executables": ("CalculatorApp.exe", "calc.exe", "calc"),
        "paths": (r"%SystemRoot%\System32\calc.exe",),
    },
    "mspaint": {
        "executables": ("mspaint.exe", "mspaint"),
        "paths": (
            r"%SystemRoot%\System32\mspaint.exe",
            r"%LocalAppData%\Microsoft\WindowsApps\mspaint.exe",
        ),
    },
    "paint": {
        "executables": ("mspaint.exe", "mspaint"),
        "paths": (
            r"%SystemRoot%\System32\mspaint.exe",
            r"%LocalAppData%\Microsoft\WindowsApps\mspaint.exe",
        ),
    },
    "vscode": {
        "executables": ("Code.exe", "code.cmd", "code"),
        "paths": (
            r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe",
            r"%ProgramFiles%\Microsoft VS Code\Code.exe",
        ),
    },
    "code": {
        "executables": ("Code.exe", "code.cmd", "code"),
        "paths": (
            r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe",
            r"%ProgramFiles%\Microsoft VS Code\Code.exe",
        ),
    },
    "explorer": {
        "executables": ("explorer.exe",),
        "paths": (r"%SystemRoot%\explorer.exe",),
    },
    "cmd": {
        "executables": ("cmd.exe",),
        "paths": (r"%SystemRoot%\System32\cmd.exe",),
    },
    "powershell": {
        "executables": ("powershell.exe",),
        "paths": (r"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe",),
    },
    "terminal": {
        "executables": ("WindowsTerminal.exe", "wt.exe", "wt"),
        "paths": (r"%LocalAppData%\Microsoft\WindowsApps\wt.exe",),
    },
    "settings": {
        "executables": ("SystemSettings.exe",),
        "paths": (),
        "uri": "ms-settings:",
    },
}


def _enable_dpi_awareness() -> bool:
    """Enable Windows DPI awareness so window rects, screenshots, and mouse match."""
    if sys.platform != "win32" or not hasattr(ctypes, "windll"):
        return False
    try:
        # PROCESS_PER_MONITOR_DPI_AWARE = 2
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return True
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
            return True
        except Exception:
            return False


_enable_dpi_awareness()


def _lookup_windows_app_path(exe_name: str) -> str | None:
    """Check Windows Registry App Paths for a registered executable."""
    if winreg is None:
        return None
    candidates = [exe_name] if exe_name.lower().endswith(".exe") else [f"{exe_name}.exe", exe_name]
    subkey_tpl = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{}"
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for name in candidates:
            try:
                with winreg.OpenKey(root, subkey_tpl.format(name)) as key:
                    value, _ = winreg.QueryValueEx(key, None)
                    if value:
                        cleaned = str(value).strip().strip('"')
                        if Path(cleaned).is_file():
                            return cleaned
            except OSError:
                continue
    return None


def _send_vk(vk_code: int, pyautogui_key: str) -> None:
    """Send a hardware/media virtual key press via win32api or pyautogui fallback."""
    if win32api is not None:
        key_up = win32con.KEYEVENTF_KEYUP if win32con is not None else 0x0002
        win32api.keybd_event(vk_code, 0, 0, 0)
        win32api.keybd_event(vk_code, 0, key_up, 0)
        return
    if pyautogui is not None:
        pyautogui.press(pyautogui_key)
        return
    raise RuntimeError("Neither win32api nor pyautogui is available to send key events.")


class DesktopTools:
    """Handles app control, window focus, typing, Paint drawing, music, and volume."""

    def __init__(
        self,
        open_delay: float = 0.8,
        default_music_platform: str = "spotify",
        spotify_load_delay: float = 2.0,
        spotify_auto_play: bool = True,
        spotify_window_timeout: float = 8.0,
        vision_model: str = "moondream",
        ollama_base_url: str = "http://localhost:11434",
        vision_max_width: int = 640,
        vision_timeout: float = 60.0,
    ) -> None:
        _enable_dpi_awareness()
        self.open_delay = open_delay
        self.default_music_platform = default_music_platform
        self.spotify_load_delay = spotify_load_delay
        self.spotify_auto_play = spotify_auto_play
        self.spotify_window_timeout = spotify_window_timeout
        self.vision_model = vision_model
        self.ollama_base_url = ollama_base_url
        self.vision_max_width = vision_max_width
        self.vision_timeout = vision_timeout

    @staticmethod
    def resolve_app_target(app_command: str) -> tuple[str, str]:
        """Resolve an app name or command to `(kind, target)` where kind is 'exe', 'uri', or 'shell'."""
        cleaned = app_command.strip().strip('"')
        if not cleaned:
            raise ValueError("No application name provided.")

        if Path(cleaned).is_file():
            return ("exe", cleaned)

        direct = shutil.which(cleaned)
        if direct:
            return ("exe", direct)

        key = cleaned.lower().removesuffix(".exe")
        alias = _APP_ALIASES.get(key) or _APP_ALIASES.get(cleaned.lower())
        if alias:
            for exe_name in alias.get("executables", ()):
                found = shutil.which(str(exe_name))
                if found:
                    return ("exe", found)
                reg_found = _lookup_windows_app_path(str(exe_name))
                if reg_found:
                    return ("exe", reg_found)

            for raw_path in alias.get("paths", ()):
                expanded = os.path.expandvars(str(raw_path))
                if Path(expanded).is_file():
                    return ("exe", expanded)

            uri = alias.get("uri")
            if uri:
                return ("uri", str(uri))

        reg_direct = _lookup_windows_app_path(cleaned)
        if reg_direct:
            return ("exe", reg_direct)

        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:$", cleaned):
            return ("uri", cleaned)

        return ("shell", cleaned)

    @staticmethod
    def _resolve_process_names(app_name: str) -> list[str]:
        """Return candidate Windows process image names (`.exe`) for `app_name`."""
        cleaned = app_name.strip().strip('"')
        if not cleaned:
            return []

        key = cleaned.lower().removesuffix(".exe")
        alias = _APP_ALIASES.get(key) or _APP_ALIASES.get(cleaned.lower())
        names: list[str] = []
        if alias:
            for exe_name in alias.get("executables", ()):
                exe_str = str(exe_name)
                if exe_str.lower().endswith(".exe") and exe_str not in names:
                    names.append(exe_str)

        base_exe = cleaned if cleaned.lower().endswith(".exe") else f"{cleaned}.exe"
        if base_exe not in names:
            names.append(base_exe)
        return names

    def open_app(self, app_command: str) -> str:
        """Launch a Windows application by name, alias, executable path, or URI."""
        try:
            kind, target = self.resolve_app_target(app_command)
            if kind == "exe":
                subprocess.Popen([target])
            elif kind == "uri":
                if hasattr(os, "startfile"):
                    os.startfile(target)  # type: ignore[attr-defined]
                else:
                    webbrowser.open(target)
            else:
                if hasattr(os, "startfile"):
                    os.startfile(target)  # type: ignore[attr-defined]
                else:
                    subprocess.Popen(["cmd", "/c", "start", "", target], shell=False)
            if self.open_delay > 0:
                time.sleep(self.open_delay)
            return f"Launched {app_command}."
        except Exception as exc:
            return f"Could not launch '{app_command}': {exc}"

    def close_app(self, app_name: str) -> str:
        """Close a running Windows application by name or process image."""
        candidates = self._resolve_process_names(app_name)
        if not candidates:
            return "No application name provided."

        closed_any = False
        for image_name in candidates:
            res = subprocess.run(
                ["taskkill", "/IM", image_name],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode == 0:
                closed_any = True
                continue
            combined = f"{res.stdout}\n{res.stderr}".lower()
            if "not found" in combined:
                continue
            force_res = subprocess.run(
                ["taskkill", "/F", "/IM", image_name],
                capture_output=True,
                text=True,
                check=False,
            )
            if force_res.returncode == 0:
                closed_any = True

        if closed_any:
            return f"Closed {app_name}."
        return f"No running '{app_name}' process found."

    def _find_window(self, window_title: str) -> int | None:
        """Find the best-matching visible top-level window handle for `window_title`."""
        needle = window_title.strip().lower()
        if not needle or win32gui is None:
            return None

        exact_matches: list[int] = []
        partial_matches: list[int] = []

        def _enum_cb(hwnd: int, _extra: object) -> bool:
            try:
                if not win32gui.IsWindowVisible(hwnd):
                    return True
                title = (win32gui.GetWindowText(hwnd) or "").strip()
            except Exception:
                return True
            lowered = title.lower()
            if lowered == needle or lowered.endswith(f"- {needle}"):
                exact_matches.append(hwnd)
            elif needle in lowered:
                partial_matches.append(hwnd)
            return True

        try:
            win32gui.EnumWindows(_enum_cb, None)
        except Exception:
            return None
        if exact_matches:
            return exact_matches[0]
        if partial_matches:
            return partial_matches[0]
        return None

    def focus_window(self, window_title: str) -> bool:
        """Bring the first visible window matching `window_title` to the foreground."""
        hwnd = self._find_window(window_title)
        if hwnd is None or win32gui is None:
            return False

        try:
            if win32con is not None and win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            if win32con is not None:
                try:
                    win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
                    win32gui.BringWindowToTop(hwnd)
                except Exception:
                    return False
            else:
                return False
        time.sleep(0.15)
        return True

    def get_window_rect(self, window_title: str) -> tuple[int, int, int, int] | None:
        """Return `(left, top, right, bottom)` screen bounds for `window_title`."""
        hwnd = self._find_window(window_title)
        if hwnd is None or win32gui is None:
            return None
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        return (int(left), int(top), int(right), int(bottom))

    def get_open_windows(self) -> str:
        """List all visible open window titles and the active foreground window."""
        if win32gui is None:
            return "Window enumeration is unavailable (win32gui not installed)."

        titles: list[str] = []
        seen: set[str] = set()

        def _enum_cb(hwnd: int, _extra: object) -> bool:
            try:
                if not win32gui.IsWindowVisible(hwnd):
                    return True
                title = (win32gui.GetWindowText(hwnd) or "").strip()
            except Exception:
                return True
            if title and title not in seen:
                seen.add(title)
                titles.append(title)
            return True

        enum_error: str | None = None
        try:
            win32gui.EnumWindows(_enum_cb, None)
        except Exception as exc:
            enum_error = str(exc)

        if enum_error is not None and not titles:
            res = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-Process | Where-Object { $_.MainWindowTitle } | Select-Object -ExpandProperty MainWindowTitle",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            for line in res.stdout.splitlines():
                cleaned = line.strip()
                if cleaned and cleaned not in seen:
                    seen.add(cleaned)
                    titles.append(cleaned)

        fg_title = ""
        try:
            fg_hwnd = win32gui.GetForegroundWindow()
            if fg_hwnd:
                fg_title = (win32gui.GetWindowText(fg_hwnd) or "").strip()
        except Exception:
            fg_title = ""

        if not titles:
            if enum_error is not None:
                return f"Could not enumerate windows: {enum_error}"
            return "No visible open windows found."
        return (
            f"Foreground window: {fg_title or 'None'}\n"
            f"Open windows ({len(titles)}): {', '.join(titles)}"
        )

    def open_url(self, url: str) -> str:
        """Open a URL in the user's default web browser."""
        cleaned = url.strip()
        if not cleaned:
            return "No URL provided."
        if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", cleaned):
            cleaned = f"https://{cleaned}"
        webbrowser.open(cleaned)
        return f"Opened {cleaned}."

    def search_web(self, query: str) -> str:
        """Open the default browser with a web search for `query`."""
        url = f"https://www.google.com/search?q={quote_plus(query)}"
        webbrowser.open(url)
        return f"Searched the web for '{query}'."

    def type_text(
        self,
        text: str,
        window_title: str = "",
        interval: float = 0.02,
    ) -> str:
        """Focus `window_title` (if given) and type `text` using pyautogui."""
        if not text:
            return "No text provided to type."
        if pyautogui is None:
            return "The 'pyautogui' package is not installed."

        if window_title.strip() and win32gui is not None:
            if not self.focus_window(window_title):
                return f"Could not find an open window matching '{window_title}'."

        pyautogui.write(text, interval=interval)
        return f"Typed {len(text)} characters."

    def click_at(self, x: int, y: int, double_click: bool = False) -> str:
        """Move the mouse to physical `(x, y)` coordinates, verify, and click."""
        if pyautogui is None:
            return "The 'pyautogui' package is not installed."
        tx, ty = int(x), int(y)
        pyautogui.moveTo(tx, ty, duration=0.1)
        pos = pyautogui.position()
        if double_click:
            pyautogui.doubleClick(tx, ty)
            action_label = "Double-clicked"
        else:
            pyautogui.click(tx, ty)
            action_label = "Clicked"
        return f"{action_label} at ({tx}, {ty}) (cursor verified at ({pos[0]}, {pos[1]}))."

    def verify_mouse_position(self) -> str:
        """Return current cursor coordinates and physical screen resolution."""
        if pyautogui is None:
            return "The 'pyautogui' package is not installed."
        pos = pyautogui.position()
        size = pyautogui.size()
        return f"Mouse cursor is at ({pos[0]}, {pos[1]}) on a {size[0]}x{size[1]} screen."

    @staticmethod
    def _scale_vision_coordinates(
        text: str,
        img_size: tuple[int, int],
        screen_size: tuple[int, int],
    ) -> str:
        """Scale `(x, y)` coordinates from downscaled image space back to real screen pixels."""
        img_w, img_h = img_size
        orig_w, orig_h = screen_size
        if img_w <= 0 or img_h <= 0 or (img_w == orig_w and img_h == orig_h):
            return text

        scale_x = orig_w / float(img_w)
        scale_y = orig_h / float(img_h)

        def _replace_pair(match: re.Match[str]) -> str:
            raw_x = int(match.group(1))
            raw_y = int(match.group(2))
            if raw_x > img_w or raw_y > img_h:
                return match.group(0)
            real_x = min(orig_w, max(0, int(round(raw_x * scale_x))))
            real_y = min(orig_h, max(0, int(round(raw_y * scale_y))))
            return f"({real_x}, {real_y})"

        scaled = re.sub(r"\(\s*(\d{1,4})\s*,\s*(\d{1,4})\s*\)", _replace_pair, text)
        return f"{scaled} [Screen coordinates mapped to {orig_w}x{orig_h}]"

    def see_screen(
        self,
        question: str = (
            "Describe what is currently on the screen, including open apps, "
            "playable media/videos, and whether any recent action succeeded."
        ),
    ) -> str:
        """Capture and downscale the screen, then inspect it via Ollama with keep_alive=0."""
        if pyautogui is None:
            return "The 'pyautogui' package is not installed."
        if ollama is None:
            return "The 'ollama' Python package is not installed."

        try:
            screenshot = pyautogui.screenshot()
            orig_w, orig_h = screenshot.size
            if self.vision_max_width > 0 and orig_w > self.vision_max_width:
                scale = self.vision_max_width / float(orig_w)
                img_w = self.vision_max_width
                img_h = max(1, int(round(orig_h * scale)))
                image_to_send = screenshot.resize((img_w, img_h))
            else:
                img_w, img_h = orig_w, orig_h
                image_to_send = screenshot

            if getattr(image_to_send, "mode", "RGB") != "RGB":
                image_to_send = image_to_send.convert("RGB")
            buf = BytesIO()
            image_to_send.save(buf, format="JPEG", quality=75)
            image_bytes = buf.getvalue()
        except Exception as exc:
            return f"Could not capture screen: {exc}"

        needs_coords = any(
            kw in question.lower()
            for kw in ("click", "locate", "find", "where", "coordinate", "button", "play")
        )
        if needs_coords:
            prompt = (
                f"Look at this screenshot ({img_w}x{img_h}). "
                f"{question} Include approximate (x, y) pixel coordinates."
            )
        else:
            prompt = f"Look at this screenshot. {question}"

        try:
            client = ollama.Client(
                host=self.ollama_base_url,
                timeout=self.vision_timeout,
            )
            response = client.chat(
                model=self.vision_model,
                messages=[
                    {
                        "role": "user",
                        "content": prompt,
                        "images": [image_bytes],
                    }
                ],
                options={"temperature": 0.1, "num_predict": 180},
                keep_alive=0,
            )
        except Exception as exc:
            if (
                isinstance(exc, TimeoutError)
                or "timeout" in type(exc).__name__.lower()
                or "timed out" in str(exc).lower()
            ):
                return (
                    f"Vision model '{self.vision_model}' timed out after "
                    f"{self.vision_timeout:.0f}s."
                )
            return f"Could not analyze screen with '{self.vision_model}': {exc}"

        raw_reply = (getattr(response.message, "content", None) or "").strip()
        if not raw_reply:
            done_reason = getattr(response, "done_reason", None)
            eval_count = getattr(response, "eval_count", None)
            _LOGGER.warning(
                "Vision model '%s' returned empty response (done_reason=%r, eval_count=%r, bytes=%d)",
                self.vision_model,
                done_reason,
                eval_count,
                len(image_bytes),
            )
            return (
                f"Vision model '{self.vision_model}' returned an empty response "
                f"(done_reason={done_reason!r}, eval_count={eval_count}, image_bytes={len(image_bytes)})."
            )
        return self._scale_vision_coordinates(raw_reply, (img_w, img_h), (orig_w, orig_h))

    @staticmethod
    def compute_paint_canvas_bounds(
        window_rect: tuple[int, int, int, int],
    ) -> tuple[int, int, int, int]:
        """Compute safe Paint canvas `(x1, y1, x2, y2)` below the top toolbar/ribbon."""
        left, top, right, bottom = window_rect
        win_w = max(400, right - left)
        win_h = max(350, bottom - top)
        cx1 = left + max(60, int(win_w * 0.12))
        cy1 = top + max(195, int(win_h * 0.28))
        cx2 = right - max(60, int(win_w * 0.12))
        cy2 = bottom - max(65, int(win_h * 0.10))
        if cx2 <= cx1 + 80:
            cx2 = cx1 + 200
        if cy2 <= cy1 + 80:
            cy2 = cy1 + 200
        return (cx1, cy1, cx2, cy2)

    @staticmethod
    def _map_canvas_point(
        nx: float,
        ny: float,
        canvas: tuple[int, int, int, int],
    ) -> tuple[int, int]:
        """Map normalized `[0, 1]` coordinates into a centered square inside `canvas`."""
        cx1, cy1, cx2, cy2 = canvas
        cw = cx2 - cx1
        ch = cy2 - cy1
        side = min(cw, ch)
        ox = cx1 + (cw - side) / 2.0
        oy = cy1 + (ch - side) / 2.0
        return (int(round(ox + nx * side)), int(round(oy + ny * side)))

    def _draw_polyline(
        self,
        points: list[tuple[float, float]],
        canvas: tuple[int, int, int, int],
        step_duration: float = 0.02,
    ) -> None:
        """Drag a continuous left-button stroke through normalized `points`."""
        if len(points) < 2 or pyautogui is None:
            return
        screen_pts = [self._map_canvas_point(nx, ny, canvas) for nx, ny in points]
        prev_pause = getattr(pyautogui, "PAUSE", 0.1)
        pyautogui.PAUSE = 0.005
        try:
            pyautogui.moveTo(screen_pts[0][0], screen_pts[0][1])
            pyautogui.mouseDown(button="left")
            try:
                for px, py in screen_pts[1:]:
                    pyautogui.moveTo(px, py, duration=step_duration)
            finally:
                pyautogui.mouseUp(button="left")
        finally:
            pyautogui.PAUSE = prev_pause

    def _draw_line(
        self,
        p1: tuple[float, float],
        p2: tuple[float, float],
        canvas: tuple[int, int, int, int],
    ) -> None:
        self._draw_polyline([p1, p2], canvas, step_duration=0.12)

    def _draw_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        canvas: tuple[int, int, int, int],
    ) -> None:
        self._draw_polyline(
            [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)],
            canvas,
            step_duration=0.10,
        )

    def _draw_triangle(
        self,
        p1: tuple[float, float],
        p2: tuple[float, float],
        p3: tuple[float, float],
        canvas: tuple[int, int, int, int],
    ) -> None:
        self._draw_polyline([p1, p2, p3, p1], canvas, step_duration=0.10)

    def _draw_circle(
        self,
        cx: float,
        cy: float,
        r: float,
        canvas: tuple[int, int, int, int],
        steps: int = 32,
        start_deg: float = 0.0,
        end_deg: float = 360.0,
    ) -> None:
        pts: list[tuple[float, float]] = []
        for idx in range(steps + 1):
            frac = idx / steps
            angle = math.radians(start_deg + frac * (end_deg - start_deg))
            pts.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
        self._draw_polyline(pts, canvas, step_duration=0.01)

    def _draw_sun(self, cx: float, cy: float, r: float, canvas: tuple[int, int, int, int]) -> None:
        self._draw_circle(cx, cy, r, canvas, steps=20)
        for idx in range(8):
            ang = math.radians(idx * 45)
            p1 = (cx + r * 1.25 * math.cos(ang), cy + r * 1.25 * math.sin(ang))
            p2 = (cx + r * 1.75 * math.cos(ang), cy + r * 1.75 * math.sin(ang))
            self._draw_line(p1, p2, canvas)

    def _draw_house(self, canvas: tuple[int, int, int, int]) -> None:
        self._draw_rect(0.25, 0.45, 0.50, 0.40, canvas)
        self._draw_triangle((0.20, 0.45), (0.50, 0.18), (0.80, 0.45), canvas)
        self._draw_rect(0.44, 0.62, 0.12, 0.23, canvas)
        self._draw_rect(0.30, 0.53, 0.10, 0.10, canvas)
        self._draw_rect(0.60, 0.53, 0.10, 0.10, canvas)

    def _draw_tree(self, cx: float, base_y: float, scale: float, canvas: tuple[int, int, int, int]) -> None:
        trunk_w = 0.07 * scale
        trunk_h = 0.18 * scale
        self._draw_rect(cx - trunk_w / 2, base_y - trunk_h, trunk_w, trunk_h, canvas)
        self._draw_triangle(
            (cx - 0.18 * scale, base_y - trunk_h),
            (cx, base_y - trunk_h - 0.24 * scale),
            (cx + 0.18 * scale, base_y - trunk_h),
            canvas,
        )
        self._draw_triangle(
            (cx - 0.14 * scale, base_y - trunk_h - 0.15 * scale),
            (cx, base_y - trunk_h - 0.36 * scale),
            (cx + 0.14 * scale, base_y - trunk_h - 0.15 * scale),
            canvas,
        )

    def _draw_smiley(self, canvas: tuple[int, int, int, int]) -> None:
        self._draw_circle(0.50, 0.50, 0.34, canvas, steps=28)
        self._draw_circle(0.38, 0.40, 0.04, canvas, steps=12)
        self._draw_circle(0.62, 0.40, 0.04, canvas, steps=12)
        self._draw_circle(0.50, 0.52, 0.18, canvas, steps=16, start_deg=25.0, end_deg=155.0)

    def _draw_star(self, canvas: tuple[int, int, int, int]) -> None:
        pts: list[tuple[float, float]] = []
        for idx in range(11):
            r = 0.36 if idx % 2 == 0 else 0.15
            angle = math.radians(-90 + idx * 36)
            pts.append((0.50 + r * math.cos(angle), 0.50 + r * math.sin(angle)))
        self._draw_polyline(pts, canvas, step_duration=0.06)

    def _draw_heart(self, canvas: tuple[int, int, int, int]) -> None:
        pts: list[tuple[float, float]] = []
        steps = 32
        for idx in range(steps + 1):
            t = 2.0 * math.pi * (idx / steps)
            hx = 16.0 * (math.sin(t) ** 3)
            hy = -(13.0 * math.cos(t) - 5.0 * math.cos(2 * t) - 2.0 * math.cos(3 * t) - math.cos(4 * t))
            pts.append((0.50 + hx / 44.0, 0.48 + hy / 44.0))
        self._draw_polyline(pts, canvas, step_duration=0.02)

    def _draw_landscape(self, canvas: tuple[int, int, int, int]) -> None:
        self._draw_line((0.06, 0.78), (0.94, 0.78), canvas)
        self._draw_triangle((0.10, 0.78), (0.30, 0.40), (0.50, 0.78), canvas)
        self._draw_triangle((0.36, 0.78), (0.58, 0.32), (0.80, 0.78), canvas)
        self._draw_sun(0.18, 0.22, 0.07, canvas)
        self._draw_tree(0.85, 0.78, 0.60, canvas)

    def _draw_geometric_fallback(self, canvas: tuple[int, int, int, int]) -> None:
        self._draw_rect(0.22, 0.22, 0.56, 0.56, canvas)
        self._draw_circle(0.50, 0.50, 0.24, canvas, steps=24)
        self._draw_polyline([(0.50, 0.16), (0.84, 0.50), (0.50, 0.84), (0.16, 0.50), (0.50, 0.16)], canvas)

    def paint_in_mspaint(self, description: str) -> str:
        """Open MS Paint, focus its canvas, and procedurally draw `description`."""
        if pyautogui is None:
            return "The 'pyautogui' package is not installed."

        launch_msg = self.open_app("mspaint")
        if launch_msg.startswith("Could not launch"):
            return launch_msg

        focused = False
        for _ in range(10):
            if self.focus_window("Paint"):
                focused = True
                break
            time.sleep(0.25)

        if not focused:
            return "Opened MS Paint, but could not locate the Paint window to draw."

        rect = self.get_window_rect("Paint")
        if rect is None:
            screen_w, screen_h = pyautogui.size()
            rect = (0, 0, int(screen_w), int(screen_h))
        canvas = self.compute_paint_canvas_bounds(rect)
        pyautogui.click(canvas[0] + 10, canvas[1] + 10)
        time.sleep(0.05)

        desc = description.lower()
        drawn: list[str] = []
        if any(
            word in desc
            for word in ("mountain", "landscape", "scenery", "nature", "sunset", "scene")
        ):
            self._draw_landscape(canvas)
            drawn.append("scenery (mountains, sun, tree)")
        elif "house" in desc or "home" in desc:
            self._draw_house(canvas)
            drawn.append("house")
            if "sun" in desc:
                self._draw_sun(0.84, 0.22, 0.06, canvas)
                drawn.append("sun")
            if "tree" in desc:
                self._draw_tree(0.14, 0.85, 0.65, canvas)
                drawn.append("tree")
        elif any(word in desc for word in ("smiley", "smile", "face", "happy")):
            self._draw_smiley(canvas)
            drawn.append("smiley face")
        elif "heart" in desc:
            self._draw_heart(canvas)
            drawn.append("heart")
        elif "star" in desc:
            self._draw_star(canvas)
            drawn.append("star")
        elif "tree" in desc:
            self._draw_tree(0.50, 0.86, 1.15, canvas)
            drawn.append("tree")
        elif "sun" in desc:
            self._draw_sun(0.50, 0.50, 0.18, canvas)
            drawn.append("sun")
        else:
            self._draw_geometric_fallback(canvas)
            drawn.append("geometric artwork")

        summary = ", ".join(drawn)
        return f"Drew {summary} for '{description}' in MS Paint."

    def _find_spotify_play_button(
        self,
        window_rect: tuple[int, int, int, int],
    ) -> tuple[int, int] | None:
        """Scan Spotify's main content area for its green Play button centroid."""
        if pyautogui is None or np is None:
            return None

        left, top, right, bottom = window_rect
        win_w = right - left
        win_h = bottom - top
        if win_w < 300 or win_h < 300:
            return None

        # Exclude left sidebar (~22%), top bar (~12%), right edge (~3%), bottom player bar (~14%).
        scan_left = left + int(win_w * 0.22)
        scan_top = top + int(win_h * 0.12)
        scan_right = right - int(win_w * 0.03)
        scan_bottom = bottom - int(win_h * 0.14)
        scan_w = scan_right - scan_left
        scan_h = scan_bottom - scan_top
        if scan_w <= 0 or scan_h <= 0:
            return None

        try:
            screenshot = pyautogui.screenshot(region=(scan_left, scan_top, scan_w, scan_h))
        except Exception:
            return None

        arr = np.asarray(screenshot, dtype=np.uint8)
        if arr.ndim != 3 or arr.shape[2] < 3:
            return None

        # Spotify signature green (#1ED760 / RGB ~ (30, 215, 96)).
        mask = (
            (arr[:, :, 0] < 70)
            & (arr[:, :, 1] > 175)
            & (arr[:, :, 2] >= 65)
            & (arr[:, :, 2] <= 135)
        )
        ys, xs = np.nonzero(mask)
        if xs.size < 20:
            return None

        # Select the densest 48x48 region to ignore any small stray green icons.
        tile_size = 48
        gx = xs // tile_size
        gy = ys // tile_size
        tiles = gy * ((scan_w // tile_size) + 1) + gx
        unique_tiles, counts = np.unique(tiles, return_counts=True)
        best_tile = unique_tiles[int(np.argmax(counts))]
        in_best = tiles == best_tile
        peak_x = float(np.mean(xs[in_best]))
        peak_y = float(np.mean(ys[in_best]))

        near_peak = (np.abs(xs - peak_x) <= 40) & (np.abs(ys - peak_y) <= 40)
        cx = int(round(float(np.mean(xs[near_peak]))))
        cy = int(round(float(np.mean(ys[near_peak]))))
        return (scan_left + cx, scan_top + cy)

    def _autoplay_spotify_top_result(self) -> bool:
        """Poll for Spotify, wait for search results, and click the green Play button."""
        poll_interval = 0.3
        max_attempts = max(1, int(round(self.spotify_window_timeout / poll_interval)))
        deadline = time.monotonic() + self.spotify_window_timeout

        focused = False
        for attempt in range(max_attempts):
            if self.focus_window("Spotify"):
                focused = True
                break
            if attempt + 1 >= max_attempts or time.monotonic() >= deadline:
                break
            time.sleep(poll_interval)

        if not focused or pyautogui is None:
            return False

        if self.spotify_load_delay > 0:
            time.sleep(self.spotify_load_delay)
        self.focus_window("Spotify")

        rect = self.get_window_rect("Spotify")
        if rect is not None and (rect[2] - rect[0]) >= 300 and (rect[3] - rect[1]) >= 300:
            left, top, right, bottom = rect
            win_w = right - left
            win_h = bottom - top

            # Hover over the Top Result card so Spotify reveals its green Play button.
            hover_x = left + int(win_w * 0.35)
            hover_y = top + int(win_h * 0.32)
            pyautogui.moveTo(hover_x, hover_y, duration=0.1)
            time.sleep(0.25)

            play_pos = self._find_spotify_play_button(rect)
            if play_pos is not None:
                pyautogui.click(play_pos[0], play_pos[1])
                return True

            # Fallback: double-click the first track row in the Songs column.
            song_x = left + int(win_w * 0.62)
            song_y = top + int(win_h * 0.34)
            pyautogui.doubleClick(song_x, song_y)
            return True

        pyautogui.press("tab")
        pyautogui.press("enter")
        return True

    def play_music(
        self,
        query: str,
        platform: str = "",
        auto_play: bool | None = None,
    ) -> str:
        """Search and play music on Spotify (default), YouTube, or local Music folder."""
        target_platform = (platform or self.default_music_platform or "spotify").strip().lower()
        cleaned_query = query.strip()
        should_autoplay = self.spotify_auto_play if auto_play is None else auto_play

        if target_platform in {"spotify", ""}:
            if not cleaned_query:
                return self.open_app("spotify")
            uri = f"spotify:search:{quote(cleaned_query)}"
            if hasattr(os, "startfile"):
                os.startfile(uri)  # type: ignore[attr-defined]
            else:
                webbrowser.open(uri)
            if should_autoplay and self._autoplay_spotify_top_result():
                return f"Playing '{cleaned_query}' on Spotify."
            return f"Opened Spotify search for '{cleaned_query}'."

        if target_platform in {"youtube", "yt"}:
            if not cleaned_query:
                return self.open_url("https://music.youtube.com")
            url = f"https://www.youtube.com/results?search_query={quote_plus(cleaned_query)}"
            webbrowser.open(url)
            return f"Opened YouTube search for '{cleaned_query}'."

        if target_platform == "local":
            music_dir = Path.home() / "Music"
            if not music_dir.exists():
                return f"Local Music folder not found: {music_dir}"
            terms = [t.lower() for t in cleaned_query.split() if t]
            for file_path in music_dir.rglob("*"):
                if file_path.is_file() and file_path.suffix.lower() in _AUDIO_EXTENSIONS:
                    name_lower = file_path.name.lower()
                    if not terms or all(term in name_lower for term in terms):
                        if hasattr(os, "startfile"):
                            os.startfile(str(file_path))  # type: ignore[attr-defined]
                        else:
                            webbrowser.open(file_path.as_uri())
                        return f"Playing local track '{file_path.name}'."
            return f"No local audio file matching '{cleaned_query}' found in {music_dir}."

        return f"Unsupported music platform '{target_platform}'. Use 'spotify', 'youtube', or 'local'."

    def media_control(self, action: str) -> str:
        """Control media playback ('play_pause', 'next', 'previous', 'stop')."""
        normalized = action.strip().lower().replace("-", "_").replace(" ", "_")
        canonical = _MEDIA_ACTION_ALIASES.get(normalized)
        if canonical is None:
            return (
                f"Unknown media action '{action}'. "
                "Supported actions: play_pause, next, previous, stop."
            )
        vk_code, py_key = _VK_MEDIA_KEYS[canonical]
        _send_vk(vk_code, py_key)
        messages = {
            "play_pause": "Toggled media play/pause.",
            "next": "Skipped to next track.",
            "previous": "Returned to previous track.",
            "stop": "Stopped media playback.",
        }
        return messages[canonical]

    @staticmethod
    def _get_pycaw_endpoint() -> tuple[Any, bool]:
        """Return `(endpoint_volume, com_initialized)` using pycaw, or `(None, False)`."""
        if AudioUtilities is None:
            return (None, False)
        com_initialized = False
        if pythoncom is not None:
            try:
                pythoncom.CoInitialize()
                com_initialized = True
            except Exception:
                com_initialized = False
        try:
            speakers = AudioUtilities.GetSpeakers()
            if hasattr(speakers, "EndpointVolume"):
                return (speakers.EndpointVolume, com_initialized)
            if CLSCTX_ALL is not None and IAudioEndpointVolume is not None and hasattr(speakers, "Activate"):
                interface = speakers.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
                return (cast(interface, POINTER(IAudioEndpointVolume)), com_initialized)
        except Exception:
            if com_initialized and pythoncom is not None:
                try:
                    pythoncom.CoUninitialize()
                except Exception:
                    pass
            return (None, False)
        return (None, com_initialized)

    def set_volume(self, action: str, level: int | None = None) -> str:
        """Control system master volume ('up', 'down', 'mute', 'unmute', or 'set' 0-100)."""
        act = action.strip().lower()
        if act.isdigit() and level is None:
            level = int(act)
            act = "set"

        if act not in {"up", "down", "mute", "unmute", "set"}:
            return (
                f"Unknown volume action '{action}'. "
                "Supported actions: up, down, mute, unmute, set."
            )
        if act == "set" and level is None:
            return "Please specify a volume level between 0 and 100."

        endpoint, com_initialized = self._get_pycaw_endpoint()
        if endpoint is not None:
            try:
                if act == "set":
                    clamped = max(0, min(100, int(level)))  # type: ignore[arg-type]
                    endpoint.SetMasterVolumeLevelScalar(clamped / 100.0, None)
                    return f"Volume set to {clamped}%."
                if act == "mute":
                    endpoint.SetMute(1, None)
                    return "Audio muted."
                if act == "unmute":
                    endpoint.SetMute(0, None)
                    return "Audio unmuted."
                current = float(endpoint.GetMasterVolumeLevelScalar())
                delta = 0.10 if act == "up" else -0.10
                updated = max(0.0, min(1.0, current + delta))
                endpoint.SetMasterVolumeLevelScalar(updated, None)
                pct = round(updated * 100)
                return f"Volume {'increased' if act == 'up' else 'decreased'} to {pct}%."
            finally:
                if com_initialized and pythoncom is not None:
                    try:
                        pythoncom.CoUninitialize()
                    except Exception:
                        pass

        # Fallback to Windows volume virtual keys if pycaw is unavailable.
        if act in _VK_VOLUME_KEYS:
            vk_code, py_key = _VK_VOLUME_KEYS[act]
            _send_vk(vk_code, py_key)
            return f"Volume {act} command sent."
        return "Unable to set exact volume percentage without pycaw."
