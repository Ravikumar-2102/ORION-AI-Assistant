"""Offline certification. Turn Wi-Fi OFF, then run: python tests/offline_check.py
Blocks every network connection that leaves this Mac, then runs the core features."""

import re
import socket
import sys
import tempfile
import wave
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_real_connect = socket.socket.connect


def _guarded(self, address):
    host = address[0] if isinstance(address, tuple) else None
    if host is not None and host not in ("127.0.0.1", "::1", "localhost"):
        raise OSError(f"BLOCKED: connection to {host}")
    return _real_connect(self, address)


socket.socket.connect = _guarded

from core.llm import LLM  # noqa: E402
from memory.store import Store  # noqa: E402
from memory.vectors import VectorMemory  # noqa: E402
from permissions.policy import Policy  # noqa: E402
from tools import apps, docs, files, power, project, system  # noqa: E402
from tools.registry import Registry  # noqa: E402

INTERNET_FILES = {"tools/apps.py", "tools/power.py"}


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")
    return ok


def main() -> int:
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    results = []

    # 1. no hidden internet use in the code
    offenders = []
    for py in ROOT.rglob("*.py"):
        rel = py.relative_to(ROOT).as_posix()
        if rel.startswith((".venv", "tests", "scripts")):
            continue
        urls = [u for u in re.findall(r"https?://[^\s\"')]+", py.read_text(encoding="utf-8")) if "127.0.0.1" not in u and "localhost" not in u]
        if urls and rel not in INTERNET_FILES:
            offenders.append(rel)
    results.append(check("No hidden internet URLs in code", not offenders, str(offenders)))

    # 2. local assets present
    static = ROOT / "ui" / "static"
    results.append(check("3D interface files are local", all((static / n).exists() for n in ("index.html", "three.module.js", "three.core.js"))))
    stt_model = cfg["voice"]["stt_model"]
    model_file = Path.home() / "Library/Application Support/pywhispercpp/models" / f"ggml-{stt_model}.bin"
    results.append(check("Speech model downloaded", model_file.exists(), str(model_file.name)))

    # 3. model, embeddings, memory
    llm = LLM(cfg["model"])
    results.append(check("Ollama running", llm.is_running()))
    if not results[-1]:
        print("Start Ollama and rerun.")
        return 1
    results.append(check("Chat model installed", llm.model_installed()))
    results.append(check("Embedding model installed", llm.embed_installed()))
    try:
        text = "".join(llm.stream_chat([{"role": "user", "content": "Say the word ready."}]))
        results.append(check("Generation offline", bool(text.strip()), repr(text.strip()[:40])))
    except Exception as e:  # noqa: BLE001
        results.append(check("Generation offline", False, str(e)))
    tmp = Path(tempfile.mkdtemp())
    store = Store(str(tmp / "o.db"))
    mem = VectorMemory(store, llm)
    try:
        mem.add("fact", "User's favourite colour is blue.")
        found = mem.recall("what colour do I like", apply_threshold=False)
        results.append(check("Memory offline", bool(found) and "blue" in found[0]["content"]))
    except Exception as e:  # noqa: BLE001
        results.append(check("Memory offline", False, str(e)))
    store.close()

    # 4. speech to text on a generated voice file
    if sys.platform == "darwin" and model_file.exists():
        try:
            from voice.stt import Listener
            import numpy as np

            wav = tmp / "t.wav"
            subprocess.run(["say", "-o", str(wav), "--data-format=LEI16@16000", "open visual studio code"], check=True)
            with wave.open(str(wav), "rb") as w:
                audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
            heard = Listener(cfg["voice"]).transcribe(audio)
            results.append(check("Speech to text offline", "code" in heard.lower(), repr(heard)))
        except Exception as e:  # noqa: BLE001
            results.append(check("Speech to text offline", False, str(e)))

    # 5. tools
    policy = Policy({"mode": "standard", "read_dirs": [str(tmp)], "write_dirs": [str(tmp / "w")]})
    reg = Registry(tmp / "a.log")
    for m in (apps, files, docs, system, project, power):
        m.register(reg, policy, lambda p: False)
    (tmp / "n.txt").write_text("offline note")
    results.append(check("File tools offline", "offline note" in reg.run("read_file", {"path": str(tmp / "n.txt")})))
    if sys.platform == "darwin":
        results.append(check("System info offline", "Memory" in reg.run("system_info", {})))

    print("\nNeeds internet (cannot work offline): web_search, open_url page loading, play_youtube, reading web mail.")
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
