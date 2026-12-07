"""Unit tests for NOVA's local voice pipeline (STT, TTS, and voice loop)."""

from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from src.nova.main import (
    extract_wake_command,
    main,
    parse_args,
    run_text_loop,
    run_voice_loop,
)
from src.nova.voice.stt import (
    DEFAULT_INITIAL_PROMPT,
    SpeechToText,
    resolve_compute_type,
)
from src.nova.voice.tts import TextToSpeech


class _FakeInputStream:
    """Mock sounddevice.InputStream yielding preconfigured audio chunks."""

    def __init__(self, chunks: list[np.ndarray]) -> None:
        self._chunks = list(chunks)
        self._idx = 0

    def __enter__(self) -> "_FakeInputStream":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        return None

    def read(self, frames: int) -> tuple[np.ndarray, bool]:
        if self._idx < len(self._chunks):
            chunk = self._chunks[self._idx]
            self._idx += 1
        else:
            chunk = np.zeros((frames, 1), dtype=np.float32)
        return chunk, False


class TestSpeechToText(unittest.TestCase):
    def test_has_microphone_detects_input_channels(self) -> None:
        with patch("src.nova.voice.stt.sd") as mock_sd:
            mock_sd.query_devices.return_value = [
                {"name": "Speakers", "max_input_channels": 0},
                {"name": "USB Mic", "max_input_channels": 1},
            ]
            self.assertTrue(SpeechToText.has_microphone())

            mock_sd.query_devices.return_value = [
                {"name": "Speakers", "max_input_channels": 0},
            ]
            self.assertFalse(SpeechToText.has_microphone())

            mock_sd.query_devices.side_effect = RuntimeError("PortAudio error")
            self.assertFalse(SpeechToText.has_microphone())

    def test_record_until_silence_captures_speech_and_stops(self) -> None:
        sr = 1000
        block_frames = 100  # 0.1s per block
        silence = np.zeros((block_frames, 1), dtype=np.float32)
        speech = np.full((block_frames, 1), 0.2, dtype=np.float32)
        stream = _FakeInputStream(
            [silence, silence, speech, speech, speech, silence, silence, silence]
        )

        stt = SpeechToText(
            sample_rate=sr,
            energy_threshold=0.05,
            silence_duration=0.25,
            start_timeout=2.0,
        )
        with patch("src.nova.voice.stt.sd") as mock_sd:
            mock_sd.InputStream.return_value = stream
            audio = stt.record_until_silence(block_duration=0.1)

        self.assertEqual(audio.dtype, np.float32)
        self.assertEqual(audio.ndim, 1)
        self.assertGreater(audio.size, 0)
        self.assertGreater(float(np.max(np.abs(audio))), 0.1)

    def test_record_until_silence_returns_empty_on_timeout(self) -> None:
        block_frames = 100
        silence = np.zeros((block_frames, 1), dtype=np.float32)
        stream = _FakeInputStream([silence] * 10)

        stt = SpeechToText(
            sample_rate=1000,
            energy_threshold=0.05,
            start_timeout=0.3,
        )
        with patch("src.nova.voice.stt.sd") as mock_sd:
            mock_sd.InputStream.return_value = stream
            audio = stt.record_until_silence(block_duration=0.1)

        self.assertEqual(audio.size, 0)

    def test_transcribe_numpy_and_file_path(self) -> None:
        mock_model = MagicMock()
        mock_model.transcribe.return_value = (
            [SimpleNamespace(text=" Open "), SimpleNamespace(text="notepad ")],
            SimpleNamespace(language="en"),
        )
        stt = SpeechToText(model=mock_model)

        self.assertEqual(stt.transcribe(np.zeros(0, dtype=np.float32)), "")
        mock_model.transcribe.assert_not_called()

        samples = np.ones(1600, dtype=np.float32) * 0.1
        self.assertEqual(stt.transcribe(samples), "Open notepad")
        mock_model.transcribe.assert_called_once()
        self.assertEqual(
            mock_model.transcribe.call_args.kwargs.get("initial_prompt"),
            DEFAULT_INITIAL_PROMPT,
        )

        self.assertEqual(stt.transcribe("sample.wav"), "Open notepad")
        self.assertEqual(mock_model.transcribe.call_count, 2)

    def test_listen_transcribes_recorded_audio(self) -> None:
        mock_model = MagicMock()
        mock_model.transcribe.return_value = (
            [SimpleNamespace(text="hello nova")],
            SimpleNamespace(language="en"),
        )
        stt = SpeechToText(model=mock_model)

        with patch.object(
            stt,
            "record_until_silence",
            return_value=np.ones(800, dtype=np.float32),
        ):
            self.assertEqual(stt.listen(), "hello nova")

        with patch.object(
            stt,
            "record_until_silence",
            return_value=np.zeros(0, dtype=np.float32),
        ):
            self.assertEqual(stt.listen(), "")


class TestTextToSpeech(unittest.TestCase):
    def test_speak_uses_backend_and_ignores_blank_text(self) -> None:
        backend = MagicMock(spec=["say", "runAndWait", "stop"])
        tts = TextToSpeech(engine="pyttsx3", backend=backend)

        tts.speak("   ")
        backend.say.assert_not_called()

        tts.speak("Notepad is open.")
        backend.say.assert_called_once_with("Notepad is open.")
        backend.runAndWait.assert_called_once()

        tts.stop()
        backend.stop.assert_called_once()

    def test_sapi_creates_fresh_spvoice_per_utterance(self) -> None:
        mock_voice_1 = MagicMock()
        mock_voice_2 = MagicMock()
        tts = TextToSpeech(engine="sapi")
        with (
            patch("src.nova.voice.tts.pythoncom", None),
            patch("src.nova.voice.tts.win32com") as mock_win32,
        ):
            mock_win32.client.Dispatch.side_effect = [mock_voice_1, mock_voice_2]
            tts.speak("First reply.")
            tts.speak("Second reply.")

        self.assertEqual(mock_win32.client.Dispatch.call_count, 2)
        mock_voice_1.Speak.assert_called_once_with("First reply.")
        mock_voice_2.Speak.assert_called_once_with("Second reply.")

    def test_powershell_fallback_invokes_system_speech(self) -> None:
        tts = TextToSpeech(engine="powershell")
        with patch("src.nova.voice.tts.subprocess.run") as mock_run:
            tts.speak("Hello world")
        mock_run.assert_called_once()
        cmd = mock_run.call_args.args[0]
        self.assertEqual(cmd[0], "powershell")
        self.assertIn("System.Speech", cmd[3])

    def test_unsupported_engine_raises(self) -> None:
        with self.assertRaises(ValueError):
            TextToSpeech(engine="nonexistent_engine")


class TestVoiceWiring(unittest.TestCase):
    def test_parse_args_and_extract_wake_command(self) -> None:
        args = parse_args(["--voice", "--wake-word", "--push-to-talk"])
        self.assertTrue(args.voice)
        self.assertFalse(args.text)
        self.assertTrue(args.wake_word)
        self.assertTrue(args.push_to_talk)

        self.assertEqual(extract_wake_command("Hey Nova, open notepad"), "open notepad")
        self.assertEqual(extract_wake_command("nova check android"), "check android")
        self.assertEqual(extract_wake_command("Open YouTube, NOVA"), "Open YouTube")
        self.assertEqual(extract_wake_command("Open YouTube NOVA."), "Open YouTube")
        self.assertIsNone(extract_wake_command("Nova"))
        self.assertIsNone(extract_wake_command("Hey Nova!"))
        self.assertIsNone(extract_wake_command("Okay, Nova."))
        self.assertIsNone(extract_wake_command("open notepad please"))

    def test_resolve_compute_type_prefers_int8_on_cpu(self) -> None:
        with patch("src.nova.voice.stt._has_cuda", return_value=False):
            self.assertEqual(resolve_compute_type("auto", "auto"), "int8")
            self.assertEqual(resolve_compute_type("cpu", "default"), "int8")
            self.assertEqual(resolve_compute_type("auto", "float32"), "float32")
        with patch("src.nova.voice.stt._has_cuda", return_value=True):
            self.assertEqual(resolve_compute_type("auto", "auto"), "default")
            self.assertEqual(resolve_compute_type("cpu", "auto"), "int8")

    def test_voice_loop_wake_word_and_exit(self) -> None:
        brain = MagicMock()
        brain.handle_command.return_value = "Notepad is open."
        stt = MagicMock(spec=SpeechToText)
        stt.listen.side_effect = [
            "just background noise",
            "Hey Nova, open notepad",
            "Nova, exit",
        ]
        tts = MagicMock(spec=TextToSpeech)

        run_voice_loop(
            brain=brain,
            stt=stt,
            tts=tts,
            wake_word="nova",
            require_wake_word=True,
        )

        brain.handle_command.assert_called_once_with("open notepad")
        tts.speak.assert_any_call("NOVA is ready.")
        tts.speak.assert_any_call("Notepad is open.")
        tts.speak.assert_any_call("Shutting down.")
        tts.stop.assert_called_once()

    def test_voice_loop_push_to_talk_exit(self) -> None:
        brain = MagicMock()
        brain.handle_command.return_value = "Done."
        stt = MagicMock(spec=SpeechToText)
        stt.listen.return_value = "check android"
        tts = MagicMock(spec=TextToSpeech)
        prompts = iter(["", "exit"])

        run_voice_loop(
            brain=brain,
            stt=stt,
            tts=tts,
            push_to_talk=True,
            input_fn=lambda _prompt: next(prompts),
        )

        brain.handle_command.assert_called_once_with("check android")
        tts.speak.assert_any_call("Done.")
        tts.speak.assert_any_call("Shutting down.")

    def test_text_and_voice_loops_handle_quoted_exit_and_multi_turn_tts(self) -> None:
        brain = MagicMock()
        brain.handle_command.side_effect = ["First reply.", "Second reply."]
        run_text_loop(brain=brain, input_fn=lambda _prompt: "'exit'")
        brain.handle_command.assert_not_called()

        stt = MagicMock(spec=SpeechToText)
        stt.listen.side_effect = ["open notepad", "search the web"]
        tts = MagicMock(spec=TextToSpeech)
        prompts = iter(["", "", "'quit'"])

        run_voice_loop(
            brain=brain,
            stt=stt,
            tts=tts,
            push_to_talk=True,
            input_fn=lambda _prompt: next(prompts),
        )
        self.assertEqual(brain.handle_command.call_count, 2)
        tts.speak.assert_any_call("First reply.")
        tts.speak.assert_any_call("Second reply.")
        tts.speak.assert_any_call("Shutting down.")

    def test_main_voice_falls_back_to_text_when_no_mic(self) -> None:
        with (
            patch("src.nova.main.SpeechToText.has_microphone", return_value=False),
            patch("src.nova.main.run_text_loop") as mock_text_loop,
            patch("src.nova.main.run_voice_loop") as mock_voice_loop,
        ):
            main(["--voice"])

        mock_text_loop.assert_called_once()
        mock_voice_loop.assert_not_called()


if __name__ == "__main__":
    unittest.main()
