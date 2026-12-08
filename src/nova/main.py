"""Entry point for N.O.V.A."""

import argparse
from collections.abc import Callable
from pathlib import Path
from typing import Any
import yaml

from .brain.llm import NovaBrain
from .tools.android import AndroidBridge
from .tools.browser import BrowserTools
from .tools.desktop import DesktopTools
from .ui.app import run_ui_app
from .voice.stt import DEFAULT_INITIAL_PROMPT, SpeechToText, extract_wake_command
from .voice.tts import TextToSpeech

EXIT_COMMANDS = {"exit", "quit", "shut down", "goodbye"}


def load_config(config_path: Path = Path("config/settings.yaml")) -> dict[str, Any]:
    """Load YAML configuration."""
    with config_path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for text or voice operation."""
    parser = argparse.ArgumentParser(description="N.O.V.A. local AI assistant")
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--ui",
        action="store_true",
        help="Launch the NOVA Jarvis-style desktop GUI.",
    )
    mode_group.add_argument(
        "--voice",
        action="store_true",
        help="Run NOVA in voice mode (falls back to text mode if no mic is available).",
    )
    mode_group.add_argument(
        "--text",
        action="store_true",
        help="Run NOVA in interactive text mode (default).",
    )
    parser.add_argument(
        "--wake-word",
        action="store_true",
        help="Require the configured wake word in voice transcripts before executing.",
    )
    parser.add_argument(
        "--push-to-talk",
        action="store_true",
        help="Wait for Enter before recording each voice command.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config/settings.yaml"),
        help="Path to YAML configuration file.",
    )
    return parser.parse_args(argv)


def _clean_user_input(text: str) -> str:
    """Trim whitespace and matching/surrounding quotes from typed input."""
    return text.strip().strip("\"'").strip()


def _is_exit_command(text: str) -> bool:
    """Return True if the normalized utterance or text is an exit command."""
    normalized = text.strip(" \t\r\n.,!?\"'").lower()
    return normalized in EXIT_COMMANDS


def run_text_loop(brain: Any, input_fn: Callable[[str], str] = input) -> None:
    """Run the interactive text command loop."""
    print("NOVA is ready (text mode).")
    print("Type a command or 'exit' to quit.\n")

    while True:
        try:
            user_input = _clean_user_input(input_fn("You > "))
        except (KeyboardInterrupt, EOFError):
            break

        if not user_input:
            continue
        if _is_exit_command(user_input):
            print("NOVA > Shutting down.")
            break

        response = brain.handle_command(user_input)
        print(f"NOVA > {response}\n")


def run_voice_loop(
    brain: Any,
    stt: SpeechToText,
    tts: TextToSpeech,
    wake_word: str = "nova",
    require_wake_word: bool = False,
    push_to_talk: bool = False,
    input_fn: Callable[[str], str] = input,
    max_turns: int | None = None,
) -> None:
    """Run the local listen -> think -> speak voice loop."""
    mode_notes = []
    if require_wake_word:
        mode_notes.append(f"wake word '{wake_word}'")
    if push_to_talk:
        mode_notes.append("push-to-talk")
    details = f" ({', '.join(mode_notes)})" if mode_notes else " (continuous listening)"
    print(f"NOVA is ready in voice mode{details}. Say 'exit' or press Ctrl+C to quit.\n")
    tts.speak("NOVA is ready.")

    turns = 0
    try:
        while max_turns is None or turns < max_turns:
            turns += 1
            command = ""
            if push_to_talk:
                try:
                    typed = _clean_user_input(
                        input_fn("Press Enter to speak (or type a command / 'exit') > ")
                    )
                except (KeyboardInterrupt, EOFError):
                    break
                if typed:
                    if _is_exit_command(typed):
                        print("NOVA > Shutting down.")
                        tts.speak("Shutting down.")
                        break
                    command = typed

            if not command:
                print("Listening...")
                transcript = stt.listen()
                if not transcript:
                    continue
                print(f"You (voice) > {transcript}")

                if require_wake_word:
                    extracted = extract_wake_command(transcript, wake_word)
                    if extracted is None:
                        continue
                    command = extracted
                else:
                    command = transcript

            if _is_exit_command(command):
                print("NOVA > Shutting down.")
                tts.speak("Shutting down.")
                break

            response = brain.handle_command(command)
            print(f"NOVA > {response}\n")
            tts.speak(response)
    except KeyboardInterrupt:
        print("\nNOVA > Shutting down.")
    finally:
        tts.stop()


def _build_voice_io(config: dict[str, Any]) -> tuple[SpeechToText, TextToSpeech]:
    """Instantiate configured SpeechToText and TextToSpeech backends."""
    voice_cfg = config.get("voice", {})
    stt = SpeechToText(
        model_size=voice_cfg.get("stt_model", "small.en"),
        device=voice_cfg.get("stt_device", "auto"),
        sample_rate=voice_cfg.get("sample_rate", 16000),
        compute_type=voice_cfg.get("stt_compute_type", "auto"),
        initial_prompt=voice_cfg.get("stt_initial_prompt", DEFAULT_INITIAL_PROMPT),
    )
    tts = TextToSpeech(engine=voice_cfg.get("tts_engine", "sapi"))
    return stt, tts


def main(argv: list[str] | None = None) -> None:
    """Initialize NOVA subsystems and run the selected interaction mode."""
    args = parse_args(argv)
    config = load_config(args.config)
    print(f"Initializing {config['assistant']['name']}...")

    llm_cfg = config.get("llm", {})
    base_url = llm_cfg.get("base_url", "http://localhost:11434")
    model_name = llm_cfg["model"]
    vision_model = llm_cfg.get("vision_model", "moondream")
    vision_max_width = int(llm_cfg.get("vision_max_width", 640))
    request_timeout = float(llm_cfg.get("request_timeout", 60.0))

    media_cfg = config.get("media", {})
    desktop = DesktopTools(
        default_music_platform=media_cfg.get("default_music_platform", "spotify"),
        vision_model=vision_model,
        ollama_base_url=base_url,
        vision_max_width=vision_max_width,
        vision_timeout=request_timeout,
    )
    browser = BrowserTools()
    android = AndroidBridge(
        adb_path=config["android"]["adb_path"],
        default_download_dir=config["android"]["default_download_dir"],
    )
    brain = NovaBrain(
        model=model_name,
        desktop_tools=desktop,
        android_bridge=android,
        browser_tools=browser,
        base_url=base_url,
        temperature=llm_cfg.get("temperature", 0.2),
        timeout=request_timeout,
    )

    try:
        if args.ui:
            stt, tts = _build_voice_io(config)
            raise SystemExit(
                run_ui_app(
                    brain=brain,
                    stt=stt,
                    tts=tts,
                    android=android,
                    model_name=model_name,
                    base_url=base_url,
                    wake_word=config["assistant"].get("wake_word", "nova"),
                )
            )

        if args.voice and not args.text:
            stt, tts = _build_voice_io(config)
            if not stt.has_microphone():
                print("No microphone detected; falling back to text mode.")
                run_text_loop(brain)
                return

            run_voice_loop(
                brain=brain,
                stt=stt,
                tts=tts,
                wake_word=config["assistant"].get("wake_word", "nova"),
                require_wake_word=args.wake_word,
                push_to_talk=args.push_to_talk,
            )
            return

        run_text_loop(brain)
    finally:
        browser.close()


if __name__ == "__main__":
    main()
