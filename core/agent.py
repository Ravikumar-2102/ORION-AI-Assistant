"""Task agent: plan, ask approval, execute step by step, verify, retry, report."""

import json
import re

from core.llm import LLM, OllamaError
from core.toolloop import run_turn

PLAN_PROMPT = """You plan tasks for a Mac assistant. Tools available: TOOLS.
Break the goal into 2 to MAXSTEPS concrete steps. Every step must be doable with the tools.
For a website: create the folder, write each file in its own step, run check_website, then preview_file.
Reply in the language of the goal.
Return JSON only: {"steps":[{"title":"short title","detail":"exactly what to do"}]}"""

JUDGE_PROMPT = """You check whether one step of a task succeeded. Use the tool results as evidence.
A tool result starting with ERROR, DENIED or PROBLEMS FOUND means that call failed.
A claim without a successful tool result is not success.
Return JSON only: {"ok": true or false, "reason": "short reason"}"""

EXEC_RULES = (
    "You are executing one step of a larger plan. Do only the current step, using tools. "
    "Write complete files. When the step is done, reply with one short sentence."
)

REPORT_PROMPT = (
    "Write a short final report for the user, in the language of the goal. "
    "Say what was done, list the file paths created, and state any failure plainly. "
    "Short sentences. No filler."
)


def _short_args(args: dict) -> str:
    parts = []
    for k, v in (args or {}).items():
        s = f"<{len(v)} chars>" if k == "content" and isinstance(v, str) else str(v)
        parts.append(f"{k}={s[:80]!r}")
    return ", ".join(parts)


class Agent:
    def __init__(self, llm: LLM, registry, cfg: dict, notes: str = "", confirm=None, out=print):
        self.llm = llm
        self.registry = registry
        self.cfg = cfg
        self.notes = notes
        self.confirm = confirm or (lambda prompt: True)
        self.out = out
        acfg = cfg.get("agent", {})
        self.max_steps = int(acfg.get("max_steps", 8))
        self.max_retries = int(acfg.get("max_retries", 2))
        self.step_rounds = int(acfg.get("step_rounds", 6))

    # ---------- planning ----------
    def plan(self, goal: str) -> list[dict]:
        prompt = PLAN_PROMPT.replace("TOOLS", ", ".join(self.registry.names())).replace("MAXSTEPS", str(self.max_steps))
        try:
            raw = self.llm.complete_json(prompt, goal, max_tokens=700)
            data = json.loads(raw)
        except (json.JSONDecodeError, OllamaError):
            data = {}
        steps = []
        for item in (data.get("steps", []) if isinstance(data, dict) else []):
            if isinstance(item, dict) and str(item.get("title", "")).strip():
                steps.append({"title": str(item["title"]).strip()[:80], "detail": str(item.get("detail", "")).strip()[:400]})
        if not steps:
            steps = [{"title": goal[:60], "detail": goal}]
        return steps[: self.max_steps]

    # ---------- verification ----------
    def judge(self, step: dict, calls: list, final_text: str) -> tuple[bool, str]:
        lines = [f"Step: {step['title']}. {step['detail']}"]
        if not calls:
            lines.append("No tool was called.")
        for name, args, result in calls:
            lines.append(f"- {name}({_short_args(args)}) -> {result[:300]!r}")
        if final_text.strip():
            lines.append(f"Assistant said: {final_text.strip()[:300]!r}")
        try:
            data = json.loads(self.llm.complete_json(JUDGE_PROMPT, "\n".join(lines), max_tokens=120))
        except (json.JSONDecodeError, OllamaError):
            return False, "Could not verify the step."
        if not isinstance(data, dict):
            return False, "Could not verify the step."
        return bool(data.get("ok")), str(data.get("reason", ""))[:200]

    # ---------- execution ----------
    def execute_step(self, goal: str, steps: list[dict], index: int, done: list[dict]) -> tuple[bool, str]:
        step = steps[index]
        plan_text = "\n".join(f"{i + 1}. {s['title']}" for i, s in enumerate(steps))
        done_text = "\n".join(f"- step {d['n']}: {d['summary']}" for d in done) or "(nothing yet)"
        system_text = (
            self.cfg["system_prompt"]
            + f"\nDefault project folder: {self.cfg.get('_workspace', '')}"
            + self.notes
            + "\n" + EXEC_RULES
        )
        user_text = (
            f"Overall goal: {goal}\nPlan:\n{plan_text}\nDone so far:\n{done_text}\n"
            f"Current step {index + 1}: {step['title']}. {step['detail']}"
        )
        messages = [{"role": "system", "content": system_text}, {"role": "user", "content": user_text}]
        reason = ""
        for attempt in range(1, self.max_retries + 2):
            start = len(self.registry.history)
            texts: list[str] = []

            def on_tool(name, args, result):
                first = result.splitlines()[0] if result else ""
                self.out(f"    [tool] {name}({_short_args(args)})\n    -> {first[:140]}")

            try:
                run_turn(self.llm, self.registry, messages, texts.append, on_tool, self.step_rounds, chat=False)
            except OllamaError as e:
                if "Too many tool steps" not in str(e):
                    return False, str(e)
                reason = "The step needed too many tool calls."
                messages.append({"role": "user", "content": f"{reason} Finish the step with fewer calls."})
                continue
            calls = self.registry.history[start:]
            if any(r.startswith("DENIED") for _, _, r in calls):
                denied = next(r for _, _, r in calls if r.startswith("DENIED"))
                return False, denied[:200]
            if any(r.startswith("Cancelled by the user") for _, _, r in calls):
                return False, "You cancelled an action."
            ok, reason = self.judge(step, calls, "".join(texts))
            if ok:
                summary = ("".join(texts).strip().splitlines() or [reason or "done"])[0][:160]
                return True, summary
            if attempt <= self.max_retries:
                self.out(f"    retry {attempt}: {reason}")
                messages.append({"role": "user", "content": f"That did not succeed: {reason}. Fix it with tools and try again."})
        return False, reason or "The step did not succeed."

    # ---------- report ----------
    def report(self, goal: str, outcomes: list[dict], files: list[str]) -> str:
        lines = [f"Goal: {goal}"]
        for o in outcomes:
            lines.append(f"Step {o['n']} {o['title']}: {'done' if o['ok'] else 'FAILED'}. {o['summary']}")
        if files:
            lines.append("Files and folders created:\n" + "\n".join(files))
        parts: list[str] = []
        try:
            for chunk in self.llm.stream_chat(
                [{"role": "system", "content": REPORT_PROMPT}, {"role": "user", "content": "\n".join(lines)}]
            ):
                parts.append(chunk)
                self.out(chunk, end="")
        except OllamaError as e:
            self.out(f"[error] {e}")
        self.out("")
        return "".join(parts).strip()

    # ---------- main entry ----------
    def run(self, goal: str) -> str:
        self.registry.begin_task(goal)
        self.out("Planning...")
        steps = self.plan(goal)
        self.out("Plan:")
        for i, s in enumerate(steps, 1):
            self.out(f"  {i}. {s['title']}")
        if not self.confirm(f"Run this plan ({len(steps)} steps)?"):
            self.out("Cancelled. Nothing was changed.")
            self.registry.end_task(False)
            return ""
        start_hist = len(self.registry.history)
        outcomes: list[dict] = []
        for i in range(len(steps)):
            self.out(f"\nStep {i + 1}/{len(steps)}: {steps[i]['title']}")
            ok, summary = self.execute_step(goal, steps, i, outcomes)
            outcomes.append({"n": i + 1, "title": steps[i]["title"], "ok": ok, "summary": summary})
            self.out(f"  {'done' if ok else 'FAILED'}: {summary}")
            if not ok:
                break
        files = []
        for name, args, result in self.registry.history[start_hist:]:
            m = re.match(r"(?:Wrote \d+ characters to|Folder ready:) (.+)", result)
            if m and m.group(1) not in files:
                files.append(m.group(1))
        self.registry.end_task(all(o["ok"] for o in outcomes))
        self.out("\nReport:")
        return self.report(goal, outcomes, files)
