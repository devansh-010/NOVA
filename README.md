# N.O.V.A. — Neural Omnichannel Virtual Agent

A local-first, voice-controlled AI assistant inspired by J.A.R.V.I.S., designed for full cross-device control across your **Windows PC** and **Android phone**.

## Architecture

```
[ Microphone ]
      │
      ▼
[ Wake Word ("NOVA") + VAD ]  ──► openWakeWord / Silero VAD
      │
      ▼
[ Speech-to-Text (STT) ]      ──► faster-whisper (local)
      │
      ▼
[ Brain (Local LLM + Tools) ] ──► Ollama (tool-calling model, e.g. qwen2.5 / llama3.1)
      │
      ├──► Desktop Tools (Windows)
      │       • Open apps & OS control
      │       • Web search & browser automation
      │       • MS Paint drawing / GUI automation
      │       • Music & media playback
      │
      └──► Android Bridge (ADB over Wi-Fi)
              • Transfer files (laptop ↔ phone)
              • Launch apps & run device actions
      │
      ▼
[ Text-to-Speech (TTS) ]      ──► Piper / Kokoro (local)
```

## Prerequisites

1. **Python 3.11+** (Note: Python 3.14 is installed; if any audio/ML package lacks a prebuilt wheel for 3.14, use Python 3.11 or 3.12 in a virtual environment).
2. **Ollama** (for local LLM inference):
   - Download from https://ollama.com/download
   - Pull a tool-calling model, e.g.:
     ```powershell
     ollama pull qwen2.5:7b
     ```
3. **Android Debug Bridge (ADB)** (for Android control & file transfer):
   - Enable **Developer Options** and **USB Debugging** (and **Wireless Debugging**) on your Android phone.
   - Install Android Platform Tools on Windows and add `adb` to `PATH`.

## Setup

```powershell
cd D:\NOVA
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Running NOVA

```powershell
python -m src.nova.main
```
