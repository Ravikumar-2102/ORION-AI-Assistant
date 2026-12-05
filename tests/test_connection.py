"""Run: python tests/test_connection.py
Checks Ollama, model, generation, SQLite. Works offline."""

import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.llm import LLM, OllamaError  # noqa: E402
from memory.store import Store  # noqa: E402


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")
    return ok


def main() -> int:
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    llm = LLM(cfg["model"])
    results = []

    results.append(check("Ollama running", llm.is_running()))
    if not results[-1]:
        print("Start Ollama, then rerun.")
        return 1

    results.append(check("Model installed", llm.model_installed(), llm.model))
    if not results[-1]:
        print(f"Run: ollama pull {llm.model}")
        return 1

    # Typo understanding + generation speed
    start = time.time()
    try:
        text = "".join(
            llm.stream_chat(
                [
                    {"role": "system", "content": cfg["system_prompt"]},
                    {"role": "user", "content": "whta is teh captial of frnace? one word."},
                ]
            )
        )
        elapsed = time.time() - start
        results.append(check("Generation", bool(text.strip()), f"({elapsed:.1f}s)"))
        results.append(check("Typo understanding", "paris" in text.lower(), repr(text.strip())))
    except OllamaError as e:
        results.append(check("Generation", False, str(e)))

    # Memory usage
    loaded = llm.loaded_models()
    if loaded:
        gb = loaded[0].get("size", 0) / 1024**3
        results.append(check("Model in RAM", True, f"{gb:.1f} GB"))
    else:
        results.append(check("Model in RAM", False))

    # SQLite persistence
    db = ROOT / "data" / "test.db"
    if db.exists():
        db.unlink()
    store = Store(str(db))
    sid = store.new_session()
    store.add_message(sid, "user", "hello")
    store.close()
    store2 = Store(str(db))
    msgs = store2.recent_messages(sid, 5)
    store2.close()
    results.append(check("SQLite persistence", len(msgs) == 1 and msgs[0]["content"] == "hello"))
    db.unlink()

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
