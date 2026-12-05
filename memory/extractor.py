"""Proposes durable memories from a user message. The user confirms before saving."""

import json

from core.llm import LLM

KINDS = {"fact", "preference", "project", "instruction"}

PROMPT = """Extract durable facts worth remembering about the user from their message.
Include only: personal facts (name, role, location), stable preferences, project details, standing instructions.
Ignore: questions, small talk, one-off requests, temporary state, anything about the assistant.
Write each as a short third-person sentence starting with "User".
Return JSON only: {"memories":[{"kind":"fact|preference|project|instruction","content":"..."}]}
If nothing qualifies return {"memories":[]}."""


def extract_memories(llm: LLM, text: str) -> list[dict]:
    raw = llm.complete_json(PROMPT, text)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    items = data.get("memories", []) if isinstance(data, dict) else []
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind", "")).lower()
        content = str(item.get("content", "")).strip()
        if kind in KINDS and 3 <= len(content) <= 200:
            out.append({"kind": kind, "content": content})
    return out[:3]
