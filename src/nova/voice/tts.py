"""Local offline Text-to-Speech (Windows SAPI5 / System.Speech) module."""

import subprocess
import threading
from typing import Any

try:
    import pythoncom
    import win32com.client
except ImportError:  # pragma: no cover - handled gracefully at runtime
    pythoncom = None  # type: ignore[assignment]
    win32com = None  # type: ignore[assignment]


class TextToSpeech:
    """Synthesizes spoken responses locally without network calls."""

    _SUPPORTED_ENGINES = {"sapi", "pyttsx3", "auto", "piper", "powershell"}

    def __init__(
        self,
        engine: str = "sapi",
        rate: int | None = None,
        volume: float | None = None,
        voice_id: str | None = None,
        backend: Any | None = None,
    ) -> None:
        normalized = engine.strip().lower()
        if normalized not in self._SUPPORTED_ENGINES:
            raise ValueError(f"Unsupported TTS engine: '{engine}'")
        self.engine = normalized
        self.rate = rate
        self.volume = volume
        self.voice_id = voice_id
        self._backend = backend
        self._lock = threading.Lock()
        self._active_voice: Any | None = None

    def _speak_sapi(self, text: str) -> bool:
        """Speak synchronously via a fresh SAPI.SpVoice COM instance."""
        if win32com is None:
            return False

        com_initialized = False
        if pythoncom is not None:
            try:
                pythoncom.CoInitialize()
                com_initialized = True
            except Exception:
                com_initialized = False

        try:
            voice = win32com.client.Dispatch("SAPI.SpVoice")
            if self.rate is not None:
                # SAPI Rate accepts -10..10; map pyttsx3-style WPM (~200) if passed.
                sapi_rate = (
                    max(-10, min(10, round((self.rate - 200) / 20)))
                    if abs(self.rate) > 10
                    else int(self.rate)
                )
                voice.Rate = sapi_rate
            if self.volume is not None:
                # SAPI Volume accepts 0..100; map 0.0..1.0 floats if passed.
                sapi_vol = (
                    max(0, min(100, round(self.volume * 100)))
                    if 0.0 <= self.volume <= 1.0
                    else max(0, min(100, int(self.volume)))
                )
                voice.Volume = sapi_vol
            if self.voice_id is not None:
                for token in voice.GetVoices():
                    if self.voice_id in (token.Id, token.GetDescription()):
                        voice.Voice = token
                        break
            self._active_voice = voice
            voice.Speak(text)
            return True
        finally:
            self._active_voice = None
            if com_initialized and pythoncom is not None:
                try:
                    pythoncom.CoUninitialize()
                except Exception:
                    pass

    @staticmethod
    def _speak_powershell(text: str) -> None:
        """Fallback offline Windows TTS using System.Speech via PowerShell."""
        escaped = text.replace("'", "''")
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$synth.Speak('{escaped}')"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            check=False,
            capture_output=True,
            text=True,
        )

    def speak(self, text: str) -> None:
        """Speak the given text aloud using the configured offline TTS engine."""
        cleaned = (text or "").strip()
        if not cleaned:
            return

        with self._lock:
            if self._backend is not None:
                if hasattr(self._backend, "Speak"):
                    self._backend.Speak(cleaned)
                else:
                    self._backend.say(cleaned)
                    self._backend.runAndWait()
                return

            if self.engine != "powershell" and self._speak_sapi(cleaned):
                return

            self._speak_powershell(cleaned)

    def stop(self) -> None:
        """Stop any ongoing speech playback."""
        if self._backend is not None and hasattr(self._backend, "stop"):
            self._backend.stop()
            return
        voice = self._active_voice
        if voice is not None and hasattr(voice, "Speak"):
            try:
                # SVSFPurgeBeforeSpeak = 2 | SVSFlagsAsync = 1
                voice.Speak("", 3)
            except Exception:
                pass
