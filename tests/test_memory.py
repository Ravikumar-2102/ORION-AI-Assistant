"""Run: python tests/test_memory.py
Needs Ollama running with qwen3.5:9b and nomic-embed-text. Works offline."""

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.llm import LLM  # noqa: E402
from memory.extractor import extract_memories  # noqa: E402
from memory.store import Store  # noqa: E402
from memory.vectors import VectorMemory  # noqa: E402


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")
    return ok


def top(mem: VectorMemory, query: str) -> dict | None:
    r = mem.recall(query, apply_threshold=False)
    if r:
        print(f"       '{query}' -> {r[0]['score']:.2f} {r[0]['content']}")
    return r[0] if r else None


def main() -> int:
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    llm = LLM(cfg["model"])
    results = []

    results.append(check("Embedding model installed", llm.embed_installed(), llm.embed_model))
    if not results[-1]:
        print(f"Run: ollama pull {llm.embed_model}")
        return 1

    db = ROOT / "data" / "test_memory.db"
    if db.exists():
        db.unlink()
    store = Store(str(db))
    mem = VectorMemory(store, llm, cfg["memory"]["top_k"], cfg["memory"]["min_score"])

    a, _ = mem.add("fact", "User's name is Suhaas.")
    mem.add("preference", "User prefers short, direct answers.")
    mem.add("project", "User is building a travel website called Voyago.")
    mem.add("fact", "User is a college student who knows C programming.")

    _, created = mem.add("fact", "User's name is Suhaas.")
    results.append(check("Duplicate blocked", not created))

    r = top(mem, "whats my name")
    results.append(check("Recall name (typo query)", bool(r) and "Suhaas" in r["content"]))
    ctx = mem.context("how shuld u anser me")
    results.append(
        check("Preference always included", any("short" in m["content"] for m in ctx))
    )
    r = top(mem, "what projct am i makin")
    results.append(check("Recall project", bool(r) and "Voyago" in r["content"]))

    mem.edit(a, "User's name is Suhaas S.")
    results.append(check("Edit memory", "Suhaas S." in store.get_memory(a)["content"]))

    store.close()
    store = Store(str(db))
    results.append(check("Persists after reopen", len(store.list_memories()) == 4))

    store.delete_memory(a)
    results.append(check("Delete memory", store.get_memory(a) is None))
    store.close()
    db.unlink()

    found = extract_memories(llm, "my favorite editor is vs code and i like dark theme")
    print(f"       extracted: {found}")
    results.append(check("Extractor returns memories", len(found) >= 1))

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
