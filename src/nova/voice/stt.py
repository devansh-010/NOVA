"""Local Speech-to-Text (faster-whisper + sounddevice) module."""

from collections import deque
from pathlib import Path
import re
from typing import Any

import numpy as np

try:
    import ctranslate2
except ImportError:  # pragma: no cover - optional runtime check
    ctranslate2 = None  # type: ignore[assignment]

try:
    import sounddevice as sd
except ImportError:  # pragma: no cover - handled gracefully at runtime
    sd = None  # type: ignore[assignment]

try:
    from faster_whisper import WhisperModel
except ImportError:  # pragma: no cover - handled gracefully at runtime
    WhisperModel = None  # type: ignore[assignment,misc]


DEFAULT_INITIAL_PROMPT = (
    "NOVA, open app, search the web, MS Paint, play music, send file to phone."
)


def _has_cuda() -> bool:
    """Return True if at least one CUDA device is visible to ctranslate2."""
    if ctranslate2 is None:
        return False
    try:
        return int(ctranslate2.get_cuda_device_count()) > 0
    except Exception:
        return False


def resolve_compute_type(device: str, compute_type: str) -> str:
    """Resolve WhisperModel compute_type, preferring 'int8' on CPU for speed."""
    normalized_ct = compute_type.strip().lower()
    if normalized_ct not in {"auto", "default"}:
        return compute_type
    normalized_dev = device.strip().lower()
    if normalized_dev == "cpu" or (normalized_dev == "auto" and not _has_cuda()):
        return "int8"
    return "default"


def extract_wake_command(transcript: str, wake_word: str = "nova") -> str | None:
    """Extract command when `wake_word` appears at start/end/inline; ignore lone wake word."""
    cleaned = transcript.strip()
    if not cleaned:
        return None

    wake_re = re.compile(rf"\b{re.escape(wake_word)}\b", re.IGNORECASE)
    if wake_re.search(cleaned) is None:
        return None

    # Strip optional greeting + wake word at the beginning or end (or inline).
    prefix_re = re.compile(
        rf"^\s*(?:(?:hey|ok|okay|hi)[\s,]+)?\b{re.escape(wake_word)}\b[\s,.:;!?-]*",
        re.IGNORECASE,
    )
    suffix_re = re.compile(
        rf"[\s,.:;!?-]*(?:(?:hey|ok|okay|hi)[\s,]+)?\b{re.escape(wake_word)}\b[\s,.:;!?-]*$",
        re.IGNORECASE,
    )

    candidate = prefix_re.sub("", cleaned)
    candidate = suffix_re.sub("", candidate)
    if wake_re.search(candidate):
        candidate = re.sub(
            rf"[\s,]*(?:(?:hey|ok|okay|hi)[\s,]+)?\b{re.escape(wake_word)}\b[\s,.:;!?-]*",
            " ",
            candidate,
            flags=re.IGNORECASE,
        )

    candidate = re.sub(r"\s{2,}", " ", candidate).strip(" \t\r\n,:-;")
    if not candidate.strip(" \t\r\n.,!?") or candidate.strip(" \t\r\n.,!?").lower() in {
        "hey",
        "ok",
        "okay",
        "hi",
    }:
        return None
    return candidate


def _rms_energy(samples: np.ndarray) -> float:
    """Return the root-mean-square energy of an audio chunk."""
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float32))))


class SpeechToText:
    """Records microphone audio and transcribes speech locally with faster-whisper."""

    def __init__(
        self,
        model_size: str = "small.en",
        device: str = "auto",
        sample_rate: int = 16000,
        compute_type: str = "auto",
        energy_threshold: float = 0.015,
        silence_duration: float = 1.2,
        max_duration: float = 30.0,
        start_timeout: float = 10.0,
        initial_prompt: str | None = DEFAULT_INITIAL_PROMPT,
        model: Any | None = None,
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.sample_rate = sample_rate
        self.compute_type = resolve_compute_type(device, compute_type)
        self.energy_threshold = energy_threshold
        self.silence_duration = silence_duration
        self.max_duration = max_duration
        self.start_timeout = start_timeout
        self.initial_prompt = initial_prompt
        self._model = model

    @staticmethod
    def has_microphone() -> bool:
        """Return True if at least one audio input device is available."""
        if sd is None:
            return False
        try:
            devices = sd.query_devices()
        except Exception:
            return False
        return any(dev.get("max_input_channels", 0) > 0 for dev in devices)

    def _get_model(self) -> Any:
        """Lazily initialize and return the faster-whisper WhisperModel."""
        if self._model is not None:
            return self._model
        if WhisperModel is None:
            raise RuntimeError(
                "The 'faster-whisper' package is not installed. "
                "Install it in your virtual environment first."
            )
        self._model = WhisperModel(
            self.model_size,
            device=self.device,
            compute_type=self.compute_type,
        )
        return self._model

    def record_until_silence(
        self,
        energy_threshold: float | None = None,
        silence_duration: float | None = None,
        max_duration: float | None = None,
        start_timeout: float | None = None,
        block_duration: float = 0.1,
    ) -> np.ndarray:
        """Record mono float32 audio from the microphone until trailing silence."""
        if sd is None:
            raise RuntimeError("The 'sounddevice' package is not installed.")

        threshold = self.energy_threshold if energy_threshold is None else energy_threshold
        trailing_silence = self.silence_duration if silence_duration is None else silence_duration
        max_len = self.max_duration if max_duration is None else max_duration
        wait_timeout = self.start_timeout if start_timeout is None else start_timeout

        block_frames = max(1, int(self.sample_rate * block_duration))
        pre_speech_blocks = max(1, int(0.3 / block_duration))
        ring_buffer: deque[np.ndarray] = deque(maxlen=pre_speech_blocks)
        recorded_chunks: list[np.ndarray] = []

        speech_started = False
        wait_elapsed = 0.0
        speech_elapsed = 0.0
        silence_elapsed = 0.0

        with sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            blocksize=block_frames,
        ) as stream:
            while True:
                data, _overflowed = stream.read(block_frames)
                chunk = np.asarray(data, dtype=np.float32).reshape(-1)
                rms = _rms_energy(chunk)

                if not speech_started:
                    ring_buffer.append(chunk)
                    if rms >= threshold:
                        speech_started = True
                        recorded_chunks.extend(ring_buffer)
                        speech_elapsed = len(recorded_chunks) * block_duration
                    else:
                        wait_elapsed += block_duration
                        if wait_timeout > 0 and wait_elapsed >= wait_timeout:
                            return np.zeros(0, dtype=np.float32)
                    continue

                recorded_chunks.append(chunk)
                speech_elapsed += block_duration

                if rms < threshold:
                    silence_elapsed += block_duration
                else:
                    silence_elapsed = 0.0

                if silence_elapsed >= trailing_silence or speech_elapsed >= max_len:
                    break

        if not recorded_chunks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(recorded_chunks).astype(np.float32, copy=False)

    def transcribe(self, audio: str | Path | np.ndarray) -> str:
        """Transcribe an audio file path or float32 mono numpy array to text."""
        audio_input: str | np.ndarray
        if isinstance(audio, np.ndarray):
            audio_array = np.asarray(audio, dtype=np.float32).reshape(-1)
            if audio_array.size == 0:
                return ""
            audio_input = audio_array
        else:
            audio_input = str(audio)

        model = self._get_model()
        transcribe_kwargs: dict[str, Any] = {"beam_size": 5}
        if self.initial_prompt:
            transcribe_kwargs["initial_prompt"] = self.initial_prompt
        segments, _info = model.transcribe(audio_input, **transcribe_kwargs)
        parts = [seg.text.strip() for seg in segments if getattr(seg, "text", "").strip()]
        return " ".join(parts).strip()

    def listen(
        self,
        energy_threshold: float | None = None,
        silence_duration: float | None = None,
        max_duration: float | None = None,
        start_timeout: float | None = None,
    ) -> str:
        """Record a spoken utterance from the microphone and return its transcript."""
        audio = self.record_until_silence(
            energy_threshold=energy_threshold,
            silence_duration=silence_duration,
            max_duration=max_duration,
            start_timeout=start_timeout,
        )
        if audio.size == 0:
            return ""
        return self.transcribe(audio)
