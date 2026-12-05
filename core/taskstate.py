"""Task state machine and conversation state.

TaskState lives for one user request. ConversationState lives for the whole chat
and remembers what was asked, what ran, which profile was chosen and what is pending.
"""

import time
from dataclasses import dataclass, field
from enum import Enum


class S(str, Enum):
    IDLE = "IDLE"
    UNDERSTANDING = "UNDERSTANDING"
    PLANNING = "PLANNING"
    PROFILE_RESOLUTION = "PROFILE_RESOLUTION"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    WAITING_FOR_USER = "WAITING_FOR_USER"


ALLOWED: dict[S, set[S]] = {
    S.IDLE: {S.UNDERSTANDING},
    S.UNDERSTANDING: {S.PLANNING, S.PROFILE_RESOLUTION, S.EXECUTING, S.WAITING_FOR_USER, S.COMPLETED, S.FAILED},
    S.PLANNING: {S.PROFILE_RESOLUTION, S.EXECUTING, S.WAITING_FOR_USER, S.FAILED},
    S.PROFILE_RESOLUTION: {S.EXECUTING, S.WAITING_FOR_USER, S.FAILED},
    S.EXECUTING: {S.EXECUTING, S.VERIFYING, S.PROFILE_RESOLUTION, S.WAITING_FOR_USER, S.COMPLETED, S.FAILED},
    S.VERIFYING: {S.EXECUTING, S.COMPLETED, S.FAILED, S.WAITING_FOR_USER},
    S.COMPLETED: {S.IDLE, S.UNDERSTANDING},
    S.FAILED: {S.IDLE, S.UNDERSTANDING},
    S.WAITING_FOR_USER: {S.IDLE, S.UNDERSTANDING, S.EXECUTING, S.FAILED},
}


class IllegalTransition(Exception):
    pass


@dataclass
class CallRecord:
    count: int = 0          # times executed
    failures: int = 0       # times it failed
    ok: bool = False
    result: str = ""
    final: str = ""       # sentence for the user, when the tool gave one
    at: float = 0.0


class TaskState:
    """One user request. Tracks the state, every tool call and failures."""

    MAX_FAILURES = 6        # total failed calls before the whole task stops

    def __init__(self) -> None:
        self.reset("")

    def reset(self, goal: str) -> None:
        self.state = S.IDLE
        self.goal = goal
        self.calls: dict[str, CallRecord] = {}
        self.total_failures = 0
        self.cancelled = False
        self.stop_reason = ""
        self.discoveries = 0
        self.started = time.time()
        self.active = bool(goal)     # duplicate and failure guards only run inside a task
        if goal:
            self.state = S.UNDERSTANDING

    def to(self, new: S) -> None:
        if new == self.state:
            return
        if new not in ALLOWED[self.state]:
            raise IllegalTransition(f"{self.state.value} -> {new.value}")
        self.state = new

    def finish(self, ok: bool) -> None:
        if self.state in (S.COMPLETED, S.FAILED, S.WAITING_FOR_USER):
            self.active = False
            return
        try:
            self.to(S.COMPLETED if ok else S.FAILED)
        except IllegalTransition:
            self.state = S.COMPLETED if ok else S.FAILED
        self.active = False

    def cancel(self) -> None:
        self.cancelled = True
        self.stop_reason = "Cancelled by the user."
        if self.state not in (S.COMPLETED, S.FAILED):
            self.state = S.FAILED

    def stopped(self) -> bool:
        return self.cancelled or self.total_failures >= self.MAX_FAILURES


@dataclass
class ConversationState:
    """What the router remembers between messages."""

    last_intent: dict | None = None      # {"kind","site","url","query","profile","method"}
    last_result: dict | None = None      # structured browser result
    last_at: float = 0.0
    completed: bool = False
    selected_profile: str = ""           # last profile the user chose explicitly
    selected_at: float = 0.0
    pending: dict | None = None          # intent waiting for an answer from the user
    notes: list[str] = field(default_factory=list)

    def remember(self, intent: dict, result: dict) -> None:
        self.last_intent = intent
        self.last_result = result
        self.last_at = time.time()
        self.completed = bool(result.get("ok"))
        if intent.get("profile") and intent.get("profile_explicit"):
            self.selected_profile = intent["profile"]
            self.selected_at = self.last_at

    def recent(self, seconds: float = 1800) -> bool:
        return self.last_at and (time.time() - self.last_at) < seconds
