"""Offline text-to-speech using the built-in macOS 'say' command.

Speaks sentence by sentence while the model is still writing.
Picks an installed voice that matches the language of each sentence.
stop() ends speech at once and clears queued sentences.
"""

import queue
import re
import shutil
import subprocess
import threading
import time

_CODE_BLOCK = re.compile(r"```.*?```", re.DOTALL)
_SPLIT = re.compile(r"(?<=[.!?।॥。！？])\s+|\n+")

# Unicode script -> language code used by macOS voice locales
SCRIPTS = [
    ("te", 0x0C00, 0x0C7F), ("hi", 0x0900, 0x097F), ("ta", 0x0B80, 0x0BFF),
    ("kn", 0x0C80, 0x0CFF), ("ml", 0x0D00, 0x0D7F), ("bn", 0x0980, 0x09FF),
    ("gu", 0x0A80, 0x0AFF), ("pa", 0x0A00, 0x0A7F), ("ar", 0x0600, 0x06FF),
    ("he", 0x0590, 0x05FF), ("th", 0x0E00, 0x0E7F), ("ko", 0xAC00, 0xD7AF),
    ("ja", 0x3040, 0x30FF), ("zh", 0x4E00, 0x9FFF), ("ru", 0x0400, 0x04FF),
    ("el", 0x0370, 0x03FF),
]


def clean_for_speech(text: str) -> str:
    text = _CODE_BLOCK.sub(" ", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", " link ", text)
    text = re.sub(r"[*#>|~]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"\s+([.,!?;:])", r"\1", text)


def detect_lang(text: str) -> str:
    """Language code from the writing system. Latin text returns ''."""
    counts: dict[str, int] = {}
    for ch in text:
        o = ord(ch)
        for code, lo, hi in SCRIPTS:
            if lo <= o <= hi:
                counts[code] = counts.get(code, 0) + 1
                break
    if not counts:
        return ""
    best = max(counts, key=counts.get)
    letters = sum(1 for c in text if c.isalpha())
    return best if counts[best] >= max(2, letters * 0.3) else ""


def parse_voices(say_output: str) -> list[tuple[str, str]]:
    """Parses `say -v '?'` into [(voice name, locale like te_IN)]."""
    voices = []
    for line in say_output.splitlines():
        m = re.match(r"^(.+?)\s{2,}([a-z]{2,3}_[A-Za-z0-9]+)\s+#", line)
        if m:
            voices.append((m.group(1).strip(), m.group(2)))
    return voices


def pick_voice(voices: list[tuple[str, str]], lang: str) -> str | None:
    for name, locale in voices:
        if locale.lower().startswith(lang.lower() + "_"):
            return name
    return None


class Speaker:
    def __init__(self, voice: str = "", rate: int = 185, voices_by_lang: dict | None = None):
        self.voice = voice
        self.rate = rate
        self.voices_by_lang = {k.lower(): v for k, v in (voices_by_lang or {}).items()}
        self._installed: list[tuple[str, str]] | None = None
        self._warned: set[str] = set()
        self._q: queue.Queue = queue.Queue()
        self._proc = None
        self._lock = threading.Lock()
        self._gen = 0
        self._buf = ""
        self._in_code = False
        self.notice = None  # optional callback(str) for user messages
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()

    @staticmethod
    def available() -> bool:
        return shutil.which("say") is not None

    def _installed_voices(self) -> list[tuple[str, str]]:
        if self._installed is None:
            try:
                r = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=10)
                self._installed = parse_voices(r.stdout)
            except (OSError, subprocess.TimeoutExpired):
                self._installed = []
        return self._installed

    def voice_for(self, text: str) -> str | None:
        """Voice name for this text. '' = system default. None = no voice installed for the language."""
        lang = detect_lang(text)
        if not lang:
            return self.voice
        if lang in self.voices_by_lang:
            return self.voices_by_lang[lang]
        found = pick_voice(self._installed_voices(), lang)
        if found:
            return found
        if lang not in self._warned and self.notice:
            self._warned.add(lang)
            self.notice(f"No '{lang}' voice installed. Add one in System Settings > Accessibility > Spoken Content > System Voice > Manage Voices.")
        return None

    # ---------- streaming input ----------
    def feed(self, chunk: str) -> None:
        self._buf += chunk
        parts = _SPLIT.split(self._buf)
        self._buf = parts[-1]
        for sentence in parts[:-1]:
            self._emit(sentence)

    def flush(self) -> None:
        if self._buf.strip():
            self._emit(self._buf)
        self._buf = ""
        self._in_code = False

    def speak(self, text: str) -> None:
        self.feed(text)
        self.flush()

    def _emit(self, sentence: str) -> None:
        fences = sentence.count("```")
        if self._in_code:
            if fences % 2 == 1:
                self._in_code = False
            return
        if fences % 2 == 1:
            self._in_code = True
            sentence = sentence.split("```")[0]
        cleaned = clean_for_speech(sentence)
        if len(cleaned) > 1:
            self._q.put((self._gen, cleaned))

    # ---------- control ----------
    def stop(self) -> None:
        with self._lock:
            self._gen += 1
            if self._proc is not None and self._proc.poll() is None:
                self._proc.terminate()
            try:
                while True:
                    self._q.get_nowait()
                    self._q.task_done()
            except queue.Empty:
                pass
        self._buf = ""
        self._in_code = False

    def wait(self) -> None:
        while self._q.unfinished_tasks:
            time.sleep(0.05)

    # ---------- worker ----------
    def _say(self, text: str) -> None:
        voice = self.voice_for(text)
        if voice is None:
            return
        cmd = ["say", "-r", str(self.rate)]
        if voice:
            cmd += ["-v", voice]
        with self._lock:
            self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
            proc = self._proc
        try:
            proc.communicate(text.encode("utf-8"))
        except Exception:
            pass

    def _worker(self) -> None:
        while True:
            gen, text = self._q.get()
            try:
                if gen == self._gen:
                    self._say(text)
            finally:
                self._q.task_done()
