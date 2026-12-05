"""Semantic memory. Local embeddings stored in SQLite. Pure Python, no extra packages."""

import math
from array import array
from operator import mul

DUPLICATE_SCORE = 0.92
ALWAYS_ON_KINDS = {"preference", "instruction"}
ALWAYS_ON_MAX = 8


def _normalize(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _pack(v: list[float]) -> bytes:
    return array("f", v).tobytes()


def _unpack(b: bytes) -> array:
    a = array("f")
    a.frombytes(b)
    return a


def _dot(a, b) -> float:
    return sum(map(mul, a, b))


class VectorMemory:
    def __init__(self, store, llm, top_k: int = 4, min_score: float = 0.40):
        self.store = store
        self.llm = llm
        self.top_k = top_k
        self.min_score = min_score

    def _embed(self, text: str, is_query: bool) -> list[float]:
        if "nomic" in self.llm.embed_model:
            text = ("search_query: " if is_query else "search_document: ") + text
        return _normalize(self.llm.embed([text])[0])

    def reindex(self) -> int:
        """Re-embed every memory with the current embedding model. Run after changing it."""
        n = 0
        for row in self.store.memory_rows():
            self.store.update_memory(row["id"], row["content"], _pack(self._embed(row["content"], False)))
            n += 1
        return n

    def add(self, kind: str, content: str) -> tuple[int, bool]:
        """Returns (memory id, created). created=False means a near-duplicate exists."""
        vec = self._embed(content, False)
        for row in self.store.memory_rows():
            old = _unpack(row["embedding"]) if row["embedding"] else None
            if old is not None and len(old) == len(vec) and _dot(vec, old) >= DUPLICATE_SCORE:
                return row["id"], False
        return self.store.add_memory(kind, content, _pack(vec)), True

    def edit(self, mem_id: int, content: str) -> bool:
        if not self.store.get_memory(mem_id):
            return False
        vec = self._embed(content, False)
        self.store.update_memory(mem_id, content, _pack(vec))
        return True

    def recall(self, query: str, apply_threshold: bool = True) -> list[dict]:
        rows = self.store.memory_rows()
        if not rows:
            return []
        q = self._embed(query, True)
        scored = []
        for row in rows:
            if not row["embedding"]:
                continue
            vec = _unpack(row["embedding"])
            if len(vec) != len(q):
                continue  # made with another embedding model. Run /reindex
            scored.append(
                {
                    "id": row["id"],
                    "kind": row["kind"],
                    "content": row["content"],
                    "score": _dot(q, vec),
                }
            )
        scored.sort(key=lambda m: m["score"], reverse=True)
        top = scored[: self.top_k]
        if apply_threshold:
            top = [m for m in top if m["score"] >= self.min_score]
        return top

    def context(self, query: str) -> list[dict]:
        """Memories for a reply: preferences and instructions always, plus closest matches."""
        rows = self.store.memory_rows()
        always = [
            {"id": r["id"], "kind": r["kind"], "content": r["content"], "score": 1.0}
            for r in rows
            if r["kind"] in ALWAYS_ON_KINDS
        ][-ALWAYS_ON_MAX:]
        seen = {m["id"] for m in always}
        return always + [m for m in self.recall(query) if m["id"] not in seen]
