"""Local LLM brain powered by Ollama with tool-calling support."""

from collections.abc import Callable
from typing import Any

try:
    import ollama
except ImportError:  # pragma: no cover - handled gracefully at runtime
    ollama = None  # type: ignore[assignment]


SYSTEM_PROMPT = (
    "Your name is NOVA (Neural Omnichannel Virtual Agent). You are a concise, "
    "capable voice and desktop assistant with control over the user's Windows PC "
    "and Android phone. Always refer to yourself as NOVA (for example, if asked "
    "to type your name, type 'NOVA'). Use the provided tools whenever the user asks "
    "you to perform an action on their devices. Whenever the user asks what is on "
    "their screen, asks to verify whether a task succeeded, or asks to click or play "
    "something visible on screen (such as a YouTube video or Spotify track), call "
    "see_screen first to inspect the screen and obtain (x, y) pixel coordinates, then "
    "call click_at(x, y) when clicking is needed. If see_screen returns an error or "
    "cannot locate the requested element or coordinates, report the failure to the "
    "user and NEVER call click_at with guessed or placeholder coordinates. Keep replies "
    "brief, clear, and direct, and never invent or recite shell commands in your spoken "
    "output when a tool should be used instead."
)


class NovaBrain:
    """Coordinates intent parsing and tool execution via a local Ollama model."""

    def __init__(
        self,
        model: str,
        desktop_tools: Any,
        android_bridge: Any,
        base_url: str = "http://localhost:11434",
        temperature: float = 0.2,
        max_tool_rounds: int = 5,
        timeout: float = 45.0,
    ) -> None:
        self.model = model
        self.desktop = desktop_tools
        self.android = android_bridge
        self.base_url = base_url
        self.temperature = temperature
        self.max_tool_rounds = max_tool_rounds
        self.timeout = timeout
        self.client = (
            ollama.Client(host=base_url, timeout=timeout)
            if ollama is not None
            else None
        )
        self.messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT}
        ]
        self.tools, self.tool_map = self._build_tool_registry()

    def _build_tool_registry(
        self,
    ) -> tuple[list[Callable[..., str]], dict[str, Callable[..., str]]]:
        """Build the list of callable tools and name-to-function dispatch map."""

        def open_app(app_command: str) -> str:
            """Open a Windows application by name or executable (e.g. 'chrome', 'edge', 'spotify', 'notepad', 'calc', 'mspaint').

            Args:
                app_command: Application name or command to launch.
            """
            return self.desktop.open_app(app_command)

        def close_app(app_name: str) -> str:
            """Close a running Windows application by name or process (e.g. 'chrome', 'notepad', 'mspaint', 'spotify', 'edge').

            Args:
                app_name: Application or process name to close.
            """
            return self.desktop.close_app(app_name)

        def open_url(url: str) -> str:
            """Open a specific website URL in the default browser.

            Args:
                url: Website URL or domain (e.g. 'https://youtube.com' or 'github.com').
            """
            return self.desktop.open_url(url)

        def search_web(query: str) -> str:
            """Search the web in the default browser.

            Args:
                query: The search query string.
            """
            return self.desktop.search_web(query)

        def type_text(text: str, window_title: str = "") -> str:
            """Type text into the active window or a specific target window.

            Args:
                text: The exact text to type.
                window_title: Optional partial window title to bring to the foreground before typing (e.g. 'Notepad', 'Chrome').
            """
            return self.desktop.type_text(text, window_title=window_title)

        def paint_in_mspaint(description: str) -> str:
            """Open MS Paint and draw a scene or object matching the description (e.g. 'house', 'sun', 'smiley face', 'star', 'tree', 'heart', 'landscape').

            Args:
                description: What to draw in MS Paint.
            """
            return self.desktop.paint_in_mspaint(description)

        def play_music(query: str, platform: str = "spotify") -> str:
            """Search and play music by song, artist, or playlist name. Defaults to Spotify.

            Args:
                query: Song, artist, album, or playlist name to play.
                platform: Music platform ('spotify' by default, 'youtube', or 'local').
            """
            return self.desktop.play_music(query=query, platform=platform)

        def media_control(action: str) -> str:
            """Control active media playback on the PC.

            Args:
                action: Playback action: 'play_pause', 'next', 'previous', or 'stop'.
            """
            return self.desktop.media_control(action=action)

        def set_volume(action: str, level: int | None = None) -> str:
            """Adjust or mute Windows system volume.

            Args:
                action: One of 'up', 'down', 'mute', 'unmute', or 'set'.
                level: Target volume percentage (0-100) when action is 'set'.
            """
            return self.desktop.set_volume(action=action, level=level)

        def see_screen(
            question: str = (
                "Describe what is currently on the screen, including open apps, "
                "playable media/videos, and whether any recent action succeeded."
            ),
        ) -> str:
            """Capture and inspect the current Windows screen using the local vision model.

            Args:
                question: What to check or locate on screen (e.g. open apps, task verification, or clickable (x, y) pixel coordinates).
            """
            return self.desktop.see_screen(question=question)

        def click_at(x: int, y: int, double_click: bool = False) -> str:
            """Click or double-click at physical (x, y) screen pixel coordinates.

            Args:
                x: Horizontal pixel coordinate from the left edge of the screen.
                y: Vertical pixel coordinate from the top edge of the screen.
                double_click: Set True to double-click instead of single-click.
            """
            return self.desktop.click_at(x=x, y=y, double_click=double_click)

        def check_android_connection() -> str:
            """Check whether an Android phone is currently connected via ADB."""
            connected = self.android.is_connected()
            return (
                "Android device is connected."
                if connected
                else "No Android device connected via ADB."
            )

        def send_file_to_phone(local_path: str, remote_dir: str = "") -> str:
            """Transfer a file from the Windows PC to the connected Android phone.

            Args:
                local_path: Full path to the file on Windows.
                remote_dir: Optional destination directory on Android (defaults to /sdcard/Download).
            """
            return self.android.send_file(
                local_path=local_path,
                remote_dir=remote_dir or None,
            )

        tool_list: list[Callable[..., str]] = [
            open_app,
            close_app,
            open_url,
            search_web,
            type_text,
            click_at,
            see_screen,
            paint_in_mspaint,
            play_music,
            media_control,
            set_volume,
            check_android_connection,
            send_file_to_phone,
        ]
        return tool_list, {fn.__name__: fn for fn in tool_list}

    def _execute_tool(self, name: str, arguments: dict[str, Any]) -> str:
        """Execute a registered tool by name and return its string output."""
        fn = self.tool_map.get(name)
        if fn is None:
            return f"Unknown tool: '{name}'."
        try:
            return str(fn(**arguments))
        except Exception as exc:
            return f"Error running '{name}': {exc}"

    def handle_command(
        self,
        text: str,
        on_tool_call: Callable[[str, dict[str, Any], str], None] | None = None,
    ) -> str:
        """Process a user command through Ollama and execute any requested tools."""
        if self.client is None:
            return (
                "The 'ollama' Python package is not installed. "
                "Run 'pip install -r requirements.txt' first."
            )

        self.messages.append({"role": "user", "content": text})

        for _ in range(self.max_tool_rounds):
            try:
                response = self.client.chat(
                    model=self.model,
                    messages=self.messages,
                    tools=self.tools,
                    options={"temperature": self.temperature},
                )
            except Exception as exc:
                if (
                    isinstance(exc, TimeoutError)
                    or "timeout" in type(exc).__name__.lower()
                    or "timed out" in str(exc).lower()
                ):
                    return (
                        f"Ollama timed out after {self.timeout:.0f}s "
                        f"at {self.base_url} (model '{self.model}')."
                    )
                return (
                    f"Could not reach Ollama at {self.base_url} "
                    f"(model '{self.model}'): {exc}"
                )

            message = response.message
            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": message.content or "",
            }
            if message.tool_calls:
                assistant_msg["tool_calls"] = [
                    {
                        "function": {
                            "name": tc.function.name,
                            "arguments": dict(tc.function.arguments),
                        }
                    }
                    for tc in message.tool_calls
                ]
            self.messages.append(assistant_msg)

            if not message.tool_calls:
                return (message.content or "").strip() or "Done."

            for tc in message.tool_calls:
                fn_name = tc.function.name
                fn_args = dict(tc.function.arguments)
                result = self._execute_tool(fn_name, fn_args)
                if on_tool_call is not None:
                    on_tool_call(fn_name, fn_args, result)
                self.messages.append(
                    {
                        "role": "tool",
                        "tool_name": fn_name,
                        "content": result,
                    }
                )

        return "Reached maximum tool execution steps for this command."
