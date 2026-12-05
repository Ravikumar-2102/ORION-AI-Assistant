"""Runs one user turn with tool calls. The model may call tools, read results, then answer.

Chat turns (chat=True) also:
  - start a task in the executor (duplicate and failure guards)
  - try the intent router first (browser and app requests run without the model)
  - end the turn with the tool's own verified sentence when a tool gives one
  - drop short "let me check..." preambles that come right before a tool call
  - add a warning when the model claims an action but no tool ran
"""

import json
import re

from core.llm import LLM, OllamaError

HOLD_CHARS = 160
CLAIM = re.compile(r"^\W*(done|i['’]?ve (opened|searched|played|launched|closed|typed|clicked|sent)|i (have )?(opened|searched|played|launched|closed)|(opened|searched|launched) )", re.I)
ACTION_WORDS = re.compile(r"\b(open|search|play|launch|close|type|click|go to|navigate|switch)\b", re.I)


def _last_user(messages: list[dict]) -> str:
    for m in reversed(messages):
        if m.get("role") == "user":
            return str(m.get("content", ""))
    return ""


def run_turn(llm: LLM, registry, messages: list[dict], on_chunk, on_tool, max_rounds: int = 4, chat: bool = True) -> None:
    goal = _last_user(messages)
    if chat:
        registry.begin_task(goal)
        router = getattr(registry, "router", None)
        if router is not None:
            routed = router.handle(goal)
            if routed is not None:
                for name, args, result in routed.calls:
                    on_tool(name, args, result)
                on_chunk(routed.text)
                registry.end_task(True)
                return

    schemas = registry.schemas()
    dups = 0
    for _ in range(max_rounds + 1):
        parts: list[str] = []
        calls: list[dict] = []
        held: list[str] = []
        flushed = not chat
        for kind, value in llm.stream_chat_tools(messages, schemas):
            if kind == "content":
                parts.append(value)
                if flushed:
                    on_chunk(value)
                else:
                    held.append(value)
                    if len("".join(held)) >= HOLD_CHARS:
                        on_chunk("".join(held))
                        flushed = True
            else:
                calls.extend(value)
        if not calls:
            if not flushed and held:
                on_chunk("".join(held))
            if chat:
                text = "".join(parts)
                if CLAIM.search(text) and ACTION_WORDS.search(goal):
                    on_chunk("\n[No tool ran, so nothing was actually done.]")
                registry.end_task(True)
            return
        messages.append({"role": "assistant", "content": "".join(parts), "tool_calls": calls})
        finals: list[str] = []
        n_final = 0
        for call in calls:
            fn = call.get("function", {})
            name = fn.get("name", "")
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            result = registry.run(name, args)
            fm = registry.last_final
            router = getattr(registry, "router", None)
            if chat and router is not None and hasattr(router, "note_tool"):
                router.note_tool(name, args, result)
            if result.startswith("DUPLICATE"):
                dups += 1
            on_tool(name, args, result)
            messages.append({"role": "tool", "tool_name": name, "content": result})
            if fm:
                n_final += 1
                if fm not in finals:
                    finals.append(fm)
            if registry.task.cancelled:
                break
        if chat:
            if registry.task.cancelled:
                on_chunk("Stopped.")
                return
            if dups >= 2:
                on_chunk("I stopped. The same step was repeated without progress.")
                registry.end_task(False)
                return
            if finals and n_final >= len(calls):
                on_chunk("\n".join(finals))
                registry.end_task(not any(f.startswith("I stopped") for f in finals))
                return
    if chat:
        registry.end_task(False)
    raise OllamaError("Too many tool steps. Stopped.")
