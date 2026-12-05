"""Run: python tests/test_voice.py
First run downloads the speech model (internet needed once). Later runs work offline."""

import shutil
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from voice.stt import Listener, VoiceError  # noqa: E402
from voice.tts import Speaker  # noqa: E402


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")
    return ok


def main() -> int:
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        vcfg = yaml.safe_load(f)["voice"]
    results = []

    results.append(check("say command", shutil.which("say") is not None))

    try:
        import sounddevice as sd

        dev = sd.query_devices(kind="input")
        results.append(check("Microphone found", True, dev["name"]))
    except Exception as e:  # noqa: BLE001
        results.append(check("Microphone found", False, str(e)))

    listener = Listener(vcfg)

    # Offline speech recognition test using a generated voice file
    wav_path = Path("/tmp/orion_stt_test.wav")
    subprocess.run(
        ["say", "-o", str(wav_path), "--data-format=LEI16@16000", "open visual studio code"],
        check=True,
    )
    with wave.open(str(wav_path), "rb") as w:
        raw = w.readframes(w.getnframes())
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    try:
        text = listener.transcribe(audio)
        results.append(check("Speech to text (file)", "code" in text.lower(), repr(text)))
    except VoiceError as e:
        results.append(check("Speech to text (file)", False, str(e)))
    wav_path.unlink(missing_ok=True)

    # Speaker
    sp = Speaker(vcfg.get("tts_voice", ""), vcfg.get("tts_rate", 185))
    sp.speak("Voice output test. You should hear this sentence.")
    sp.wait()
    heard = input("Did you hear the sentence? (y/n) ").strip().lower() == "y"
    results.append(check("Text to speech", heard))

    # Microphone round trip
    input("\nPress Enter, then say: open VS Code ")
    print("Listening...")
    try:
        text = listener.listen()
        print(f"       heard: {text!r}")
        results.append(check("Microphone to text", len(text) > 0))
    except VoiceError as e:
        results.append(check("Microphone to text", False, str(e)))

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
