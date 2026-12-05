"""Central tool executor.

Every tool runs through Registry.run. It validates arguments, runs the tool, logs the action,
and guards against loops:
  - the same call that already succeeded in this request is not run again (DUPLICATE)
  - the same call that keeps failing is stopped after its attempt limit (STOPPED)
  - too many failures in one request stop the whole request
  - a cancelled request runs nothing
Each tool has a policy: retries, repeatable, verify, permission, visible.
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Callable

from core.taskstate import CallRecord, S, TaskState
from permissions.policy import PermissionDenied

MAX_RESULT = 4000

# Tools where doing the same thing twice in one request is normal (scroll down twice, press a key twice).
REPEATABLE = {"press_key", "scroll", "click", "type_text", "browser_action", "browser_video", "browser_scroll",
              "music_control", "set_volume", "screenshot", "browser_close_tab"}
FAIL_PREFIXES = ("ERROR", "DENIED", "STOPPED")


class ToolError(Exception):
    pass


class FinalText(str):
    """A tool result that carries the exact sentence to show the user. The model does not rewrite it."""

    final_message: str = ""


def final(result: str, message: str) -> FinalText:
    out = FinalText(result)
    out.final_message = message
    return out


def first_line(text: str) -> str:
    return (text.strip().splitlines() or [""])[0][:300]


def is_failure(result: str) -> bool:
    return result.startswith(FAIL_PREFIXES)


class Registry:
    def __init__(self, log_path: Path):
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._tools: dict[str, dict] = {}
        self.history: list[tuple[str, dict, str]] = []
        self.task = TaskState()
        self.router = None            # set by tools.browser.register
        self.last_final: str | None = None

    # ---------- registration ----------
    def add(self, name: str, description: str, properties: dict, required: list, func: Callable, *,
            retries: int = 1, verify: str = "none", permission: str = "none", visible: bool = True) -> None:
        """retries: extra attempts allowed for the same failing call. verify: how success is proven.
        permission: what the user must allow. visible: False hides the tool from the model (the router can still use it)."""
        self._tools[name] = {
            "description": description,
            "properties": properties,
            "required": required,
            "func": func,
            "retries": max(0, int(retries)),
            "verify": verify,
            "permission": permission,
            "visible": visible,
        }

    def names(self) -> list[str]:
        return sorted(self._tools)

    def has(self, name: str) -> bool:
        return name in self._tools

    def policy_of(self, name: str) -> dict:
        t = self._tools.get(name, {})
        return {k: t.get(k) for k in ("retries", "verify", "permission", "visible")}

    def describe(self) -> list[tuple[str, str]]:
        return [(n, t["description"]) for n, t in sorted(self._tools.items())]

    def schemas(self) -> list[dict]:
        return [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": t["description"],
                    "parameters": {"type": "object", "properties": t["properties"], "required": t["required"]},
                },
            }
            for name, t in self._tools.items()
            if t["visible"]
        ]

    # ---------- task control ----------
    def begin_task(self, goal: str) -> None:
        self.task.reset(goal or "task")

    def end_task(self, ok: bool) -> None:
        self.task.finish(ok)

    def cancel_task(self) -> None:
        self.task.cancel()

    # ---------- validation ----------
    @staticmethod
    def _coerce(value, spec: dict):
        kind = spec.get("type", "string")
        if kind == "integer":
            if isinstance(value, bool):
                raise ValueError("expected a number")
            if isinstance(value, (int, float)):
                return int(value)
            return int(str(value).strip())
        if kind == "boolean":
            if isinstance(value, bool):
                return value
            low = str(value).strip().lower()
            if low in ("true", "yes", "1"):
                return True
            if low in ("false", "no", "0", ""):
                return False
            raise ValueError("expected true or false")
        if isinstance(value, (dict, list)):
            raise ValueError("expected text")
        text = str(value)
        if "enum" in spec and text not in spec["enum"]:
            raise ValueError(f"must be one of {', '.join(spec['enum'])}")
        return text

    def _validate(self, tool: dict, args: dict) -> tuple[dict, str]:
        missing = [k for k in tool["required"] if k not in args or args[k] in (None, "")]
        if missing:
            return {}, f"missing argument(s): {', '.join(missing)}"
        clean = {}
        for k, v in args.items():
            spec = tool["properties"].get(k)
            if spec is None or v is None:
                continue
            try:
                clean[k] = self._coerce(v, spec)
            except (ValueError, TypeError) as e:
                return {}, f"bad value for '{k}': {e}"
        return clean, ""

    # ---------- execution ----------
    def run(self, name: str, args: dict, force: bool = False) -> str:
        self.last_final = None
        tool = self._tools.get(name)
        if tool is None:
            result = f"ERROR: unknown tool '{name}'. Available: {', '.join(self.names())}"
            self._log(name, args, result)
            return result
        if not isinstance(args, dict):
            args = {}
        task = self.task
        if task.active and task.cancelled:
            return self._stopped(name, args, "The request was cancelled.")
        if task.active and task.total_failures >= task.MAX_FAILURES and not force:
            return self._stopped(name, args, f"{task.total_failures} tool calls failed in this request.")

        clean, err = self._validate(tool, args)
        if err:
            result = f"ERROR: {err}"
            self._log(name, args, result)
            return result

        key = name + json.dumps(clean, sort_keys=True, default=str)
        rec = task.calls.get(key) if task.active else None
        attempts_allowed = tool["retries"] + 1
        if rec and force:
            task.calls.pop(key, None)
            rec = None
        if rec:
            if rec.ok and name not in REPEATABLE:
                msg = first_line(rec.result)
                result = (f"DUPLICATE: {name} already ran with these arguments in this request. Result: {msg} "
                          "Do not call it again. Report that result.")
                self._log(name, args, result)
                if rec.final:
                    self.last_final = rec.final
                    return final(result, rec.final)
                return result
            if not rec.ok and rec.failures >= attempts_allowed:
                return self._stopped(name, args, f"it failed {rec.failures} times with the same arguments. "
                                                 f"Last error: {first_line(rec.result)}", rec)

        if task.active:
            try:
                task.to(S.EXECUTING)
            except Exception:  # noqa: BLE001
                pass
        raw = None
        try:
            raw = tool["func"](**clean)
            result = raw if isinstance(raw, str) else str(raw)
        except PermissionDenied as e:
            result = f"DENIED: {e}"
        except ToolError as e:
            result = f"ERROR: {e}"
        except Exception as e:  # noqa: BLE001
            result = f"ERROR: {type(e).__name__}: {e}"
        if len(result) > MAX_RESULT:
            result = result[:MAX_RESULT] + "\n[result truncated]"
        failed = is_failure(result)

        if task.active:
            rec = task.calls.setdefault(key, CallRecord())
            rec.count += 1
            rec.ok = not failed
            rec.result = result
            rec.final = getattr(raw, "final_message", "") or ""
            rec.at = datetime.now().timestamp()
            if failed:
                rec.failures += 1
                task.total_failures += 1
                if result.startswith("DENIED"):
                    rec.failures = attempts_allowed      # a refusal is final
            try:
                task.to(S.VERIFYING)
            except Exception:  # noqa: BLE001
                pass
        fm = getattr(raw, "final_message", None)
        self.last_final = fm if fm else None
        self._log(name, args, result)
        if fm and isinstance(raw, FinalText):
            out = FinalText(result)
            out.final_message = fm
            return out
        return result

    def _stopped(self, name: str, args: dict, why: str, rec=None) -> str:
        msg = f"I stopped {name}: {why}"
        result = f"STOPPED: {why} Not retrying. Tell the user what failed and what to check."
        self.last_final = msg
        self.task.stop_reason = why
        self._log(name, args, result)
        out = final(result, msg)
        return out

    # ---------- log ----------
    def _log(self, name: str, args: dict, result: str) -> None:
        self.history.append((name, dict(args) if isinstance(args, dict) else {}, result))
        del self.history[:-500]
        line = f"{datetime.now().isoformat(timespec='seconds')} {name} {json.dumps(args, default=str)} -> {result[:100]!r}\n"
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass

    def recent_log(self, n: int = 10) -> list[str]:
        try:
            with open(self.log_path, "r", encoding="utf-8") as f:
                return f.readlines()[-n:]
        except OSError:
            return []
