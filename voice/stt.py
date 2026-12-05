"""Offline speech-to-text: microphone capture, simple voice detection, whisper.cpp."""

import queue
import re
import time
from collections import deque

import numpy as np


class VoiceError(Exception):
    pass


def clean_transcript(text: str) -> str:
    """Remove whisper noise tags like [BLANK_AUDIO] or (silence)."""
    text = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _rms(chunk: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(chunk)))) if len(chunk) else 0.0


class Listener:
    RATE = 16000

    def __init__(self, cfg: dict):
        self.model_name = cfg.get("stt_model", "small.en")
        self.threads = cfg.get("threads", 4)
        self.silence_seconds = cfg.get("silence_seconds", 1.0)
        self.max_seconds = cfg.get("max_seconds", 20)
        self.no_speech_timeout = cfg.get("no_speech_timeout", 6)
        self.vocabulary = cfg.get("vocabulary", [])
        self.language = cfg.get("stt_language", "auto")
        self.on_level = None  # optional callback(float) with the mic level
        self._model = None

    # ---------- model ----------
    def _load(self) -> None:
        if self._model is not None:
            return
        print(f"(loading speech model {self.model_name}...)", flush=True)
        try:
            from pywhispercpp.model import Model

            self._model = Model(
                self.model_name,
                n_threads=self.threads,
                print_progress=False,
                print_realtime=False,
            )
        except Exception as e:  # noqa: BLE001
            raise VoiceError(
                f"Cannot load speech model '{self.model_name}'. "
                f"The first run needs internet to download it. ({e})"
            ) from e

    def unload(self) -> None:
        self._model = None

    # ---------- recording ----------
    def record(self) -> "np.ndarray | None":
        """Record one utterance. Returns None if nobody spoke."""
        try:
            import sounddevice as sd
        except ImportError as e:
            raise VoiceError("sounddevice missing. Run: pip install -r requirements.txt") from e

        q: queue.Queue = queue.Queue()

        def callback(indata, frames, t, status):  # noqa: ARG001
            q.put(indata[:, 0].copy())

        try:
            stream = sd.InputStream(
                samplerate=self.RATE,
                channels=1,
                dtype="float32",
                blocksize=int(self.RATE * 0.03),
                callback=callback,
            )
        except Exception as e:  # noqa: BLE001
            raise VoiceError(f"Cannot open microphone: {e}") from e

        frames: list = []
        preroll: deque = deque(maxlen=10)
        started = False
        with stream:
            # measure background noise
            noise = []
            t0 = time.time()
            while time.time() - t0 < 0.4:
                try:
                    noise.append(_rms(q.get(timeout=2)))
                except queue.Empty:
                    raise VoiceError(
                        "No audio from microphone. Allow microphone access for your terminal."
                    ) from None
            threshold = max(0.012, float(np.median(noise)) * 3.0)

            begin = time.time()
            last_voice = begin
            while True:
                try:
                    chunk = q.get(timeout=2)
                except queue.Empty:
                    raise VoiceError("Microphone stopped sending audio.") from None
                level = _rms(chunk)
                if self.on_level:
                    self.on_level(level)
                now = time.time()
                if not started:
                    preroll.append(chunk)
                    if level > threshold:
                        started = True
                        frames.extend(preroll)
                        last_voice = now
                    elif now - begin > self.no_speech_timeout:
                        return None
                else:
                    frames.append(chunk)
                    if level > threshold:
                        last_voice = now
                    elif now - last_voice > self.silence_seconds:
                        break
                    if now - begin > self.max_seconds:
                        break

        audio = np.concatenate(frames)
        if len(audio) < self.RATE * 0.4:
            return None
        return audio

    # ---------- transcription ----------
    def transcribe(self, audio: "np.ndarray") -> str:
        self._load()
        audio = np.asarray(audio, dtype=np.float32)
        params = {}
        if self.vocabulary:
            params["initial_prompt"] = "Vocabulary: " + ", ".join(self.vocabulary) + "."
        if not self.model_name.endswith(".en") and self.language:
            params["language"] = self.language
        segments = None
        for attempt in (params, {k: v for k, v in params.items() if k != "language"}, {}):
            try:
                segments = self._model.transcribe(audio, **attempt)
                break
            except (AttributeError, TypeError, ValueError):
                continue
        if segments is None:
            raise VoiceError("Speech recognition failed.")
        return clean_transcript(" ".join(s.text.strip() for s in segments))

    def listen(self) -> str:
        """Record one utterance and return the text. Empty string if nothing heard."""
        audio = self.record()
        if audio is None:
            return ""
        return self.transcribe(audio)
