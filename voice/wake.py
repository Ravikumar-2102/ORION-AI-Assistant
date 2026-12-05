"""Wake word listener. Fully offline: voice detection + whisper, no extra packages.

Listens for speech, transcribes short bursts, and activates when the wake word is heard.
If the user says the command in the same breath ("Orion open Chrome"), it is returned too.
"""

import difflib
import re

DEFAULT_WORDS = ["orion", "hey orion", "ok orion"]


def find_wake(text: str, words: list[str] | None = None) -> tuple[bool, str]:
    """Returns (woke, rest of the sentence after the wake word)."""
    words = [w.lower() for w in (words or DEFAULT_WORDS)]
    cleaned = re.sub(r"[^\w\s]", " ", text.lower())
    tokens = cleaned.split()
    core = {w.split()[-1] for w in words}
    for i, tok in enumerate(tokens):
        if tok in core or difflib.get_close_matches(tok, list(core), n=1, cutoff=0.75):
            rest = tokens[i + 1:]
            while rest and rest[0] in {"please", "can", "you"} and len(rest) > 3:
                rest = rest[1:]
            return True, " ".join(rest)
    return False, ""


class WakeListener:
    def __init__(self, listener, words: list[str] | None = None):
        self.listener = listener
        self.words = words or DEFAULT_WORDS
        self.stopped = False

    def wait_for_wake(self, on_idle=None) -> str | None:
        """Blocks until the wake word is heard. Returns the rest of the sentence ('' if none)
        or None if stop() was called."""
        while not self.stopped:
            audio = self.listener.record()
            if on_idle:
                on_idle()
            if audio is None:
                continue
            text = self.listener.transcribe(audio)
            woke, rest = find_wake(text, self.words)
            if woke:
                return rest
        return None

    def stop(self) -> None:
        self.stopped = True
