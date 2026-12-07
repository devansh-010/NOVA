"""Android device bridge using ADB (Android Debug Bridge)."""

import subprocess
from pathlib import Path


class AndroidBridge:
    """Controls a connected Android phone over USB or Wi-Fi ADB."""

    def __init__(self, adb_path: str = "adb", default_download_dir: str = "/sdcard/Download") -> None:
        self.adb_path = adb_path
        self.default_download_dir = default_download_dir

    def is_connected(self) -> bool:
        """Return True if at least one Android device is attached via ADB."""
        result = subprocess.run(
            [self.adb_path, "devices"],
            capture_output=True,
            text=True,
            check=False,
        )
        lines = [line.strip() for line in result.stdout.splitlines()[1:] if line.strip()]
        return any(line.endswith("device") for line in lines)

    def send_file(self, local_path: str, remote_dir: str | None = None) -> str:
        """Push a file from Windows to the Android device."""
        src = Path(local_path)
        if not src.exists():
            return f"File not found: {local_path}"

        target_dir = remote_dir or self.default_download_dir
        result = subprocess.run(
            [self.adb_path, "push", str(src), target_dir],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            return f"Failed to transfer file: {result.stderr.strip()}"
        return f"Sent '{src.name}' to Android ({target_dir})."
