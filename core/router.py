"""Intent router. Handles browser and app requests without the model, so they cannot loop or invent results.

Anything it does not recognise returns None and goes to the model as before.
Handled here: open an app or site (with profile), search a site, play a song, switch profile,
"do it again", "use my personal profile", "I already opened it", "no, I just opened it".

State lives in ConversationState: last intent, last result, chosen profile, a question waiting for an answer.
"""

import re
import time
from dataclasses import dataclass, field

from core.taskstate import ConversationState, S
from tools import sites
from tools.browser import parse_result

POLITE = r"^(?:orion[, ]+|hey orion[, ]+|ok orion[, ]+|please[, ]+|can you[, ]+|could you[, ]+|will you[, ]+|i want you to[, ]+|i want to[, ]+|i need to[, ]+|just[, ]+)+"
SITE_FIRST = {"gmail", "mail"}   # "mail" alone is the Mail app, "gmail" is the website
APP_WORDS = {"chrome", "google chrome", "browser", "the browser"}
SUPPORT_STOP = r"\b(?:song|songs|video|videos|music|trailer|movie)\b"


@dataclass
class Routed:
    text: str
    calls: list[tuple[str, dict, str]] = field(default_factory=list)


class IntentRouter:
    def __init__(self, registry, browser, cfg: dict | None = None):
        self.reg = registry
        self.b = browser
        self.conv = ConversationState()
        self.cfg = cfg or {}
        self.repeat_window = float(self.cfg.get("repeat_window_seconds", 120))

    # ------------------------------------------------------------ entry
    def handle(self, text: str) -> Routed | None:
        raw = (text or "").strip()
        if not raw or raw.startswith("/"):
            return None
        t = re.sub(POLITE, "", raw.lower().strip(" .!?,"))
        t = re.sub(r"\s+", " ", t).strip()
        if not t:
            return None

        # an answer to the question we asked last time
        if self.conv.pending:
            out = self._answer_pending(t)
            if out:
                return out
            self.conv.pending = None      # the user moved on; the question is dropped

        for fn in (self._feedback, self._retry, self._profile_ops, self._search, self._open):
            out = fn(t)
            if out is not None:
                return out
        return None

    # ------------------------------------------------------------ running tools
    def _run(self, name: str, args: dict, force: bool = False) -> tuple[str, dict]:
        result = self.reg.run(name, args, force=force)
        return result, parse_result(result)

    def _finish(self, intent: dict, calls: list, results: list[dict], text: str) -> Routed:
        res = results[-1] if results else {}
        intent = dict(intent)
        self.conv.remember(intent, res if res else {"ok": False})
        if res.get("status") == "needs_user":
            self.conv.pending = intent
            self.conv.completed = False
            if self.reg.task.active:
                try:
                    self.reg.task.to(S.WAITING_FOR_USER)
                except Exception:  # noqa: BLE001
                    pass
        else:
            self.conv.pending = None
        return Routed(text, calls)

    def _text_for(self, result: str) -> str:
        return getattr(result, "final_message", None) or (result.splitlines() or [""])[0]

    def note_tool(self, name: str, args: dict, result: str) -> None:
        """Remember a browser action the model ran, so 'try again' repeats the right thing."""
        res = parse_result(result)
        if not res or res.get("status") in ("needs_user",):
            return
        profile = res.get("profile") or args.get("profile", "")
        if name in ("open_url", "navigate", "browser_open_tab"):
            intent = {"kind": "open", "site": args.get("url", ""), "method": "launch"}
        elif name == "open_youtube":
            intent = {"kind": "open", "site": "youtube", "method": "launch"}
        elif name in ("search_youtube", "search_web"):
            intent = {"kind": "search", "site": "youtube" if name == "search_youtube" else (args.get("site") or "google"),
                      "query": args.get("query", ""), "method": "launch"}
        elif name == "play_youtube":
            intent = {"kind": "play", "site": "youtube", "query": args.get("query", ""), "method": "launch"}
        elif name == "browser_switch_profile":
            intent = {"kind": "switch", "method": "launch"}
        else:
            return
        intent["profile"], intent["profile_explicit"] = profile, True
        self.conv.remember(intent, res)

    # ------------------------------------------------------------ pending question
    def _answer_pending(self, t: str) -> Routed | None:
        lid, rest = self.b.profiles.find_in_text(t)
        if not lid or len(rest.split()) > 2:
            return None
        pend = dict(self.conv.pending)
        pend["profile"] = lid
        pend["profile_explicit"] = True
        self.conv.pending = None
        return self._execute(pend, force=False)

    # ------------------------------------------------------------ feedback and retry
    def _feedback(self, t: str) -> Routed | None:
        last = self.conv.last_intent
        if (re.search(r"\b(already|alr)\s+(opened|open|did|done)\b", t) or re.fullmatch(r"(it is|it's|its) (already )?(open|opened)", t)
                or re.fullmatch(r"(?:i )?(?:have |ve )?just opened(?: it)?", t)):
            if last:
                return Routed("Noted. I will not open it again. Say 'try again' if you want me to retry.")
            return Routed("Noted. Nothing was running, so I did nothing.")
        no_results = re.match(r"^(no|nope|not really)\b", t) and re.search(
            r"(just|only) (opened|open|the home)|can'?t see|cannot see|not showing|nothing|no results|didn'?t (search|work)|not (searched|working)", t)
        if no_results and last and last.get("kind") in ("search", "play", "open"):
            # meaningful retry: load the exact URL in the existing window instead of reopening
            intent = dict(last)
            intent["method"] = "navigate"
            return self._execute(intent, force=True, prefix="Retrying inside the existing window. ")
        return None

    def _retry(self, t: str) -> Routed | None:
        again = re.match(r"^(?:no[, ]+|nope[, ]+|not that[, ]+|wrong[, ]+)?(?:(?:can you |please )?(?:do|try|run|open|search|play) (?:it|that|this) again|again|try again|retry|redo(?: it)?|do it again|one more time|once more)$", t)
        use = re.match(r"^(?:no[, ]+|nope[, ]+|wrong[, ]+|not that[, ]+)?(?:use|try|do it in|do it with|open it in)\s+(.+)$", t)
        if not (again or use):
            return None
        last = self.conv.last_intent
        if use and not again:
            lid, rest = self.b.profiles.find_in_text(use.group(1))
            if not lid or rest not in ("", "mode"):
                return None
            self.b.selected_profile = lid
            if not last or not self.conv.recent(900) or last.get("kind") == "app":
                return Routed(f"Using your {lid} profile from now on in this chat.")
            intent = dict(last)
            intent["profile"], intent["profile_explicit"] = lid, True
            intent["method"] = "launch"
            return self._execute(intent, force=True)
        if not last:
            return Routed("There is nothing to retry yet. What should I open or search?")
        intent = dict(last)
        # first retry reopens. a second retry loads the exact page inside the existing window.
        intent["method"] = "navigate" if last.get("retried") else "launch"
        intent["retried"] = True
        return self._execute(intent, force=True)

    # ------------------------------------------------------------ profile operations
    def _profile_ops(self, t: str) -> Routed | None:
        if re.fullmatch(r"(?:open|use|switch to|go to|go back to) (?:the )?(?:previous|last|other|earlier) (?:profile|browser|chrome)", t) or t in ("previous profile", "previous browser"):
            prev = self.b.profiles.previous()
            if not prev:
                return Routed("I cannot tell which profile was the previous one. Say personal or college.")
            return self._execute({"kind": "switch", "profile": prev, "profile_explicit": True})
        if re.fullmatch(r"(?:open|launch|start|use) (?:both|all|my two) (?:chrome )?(?:profiles|browsers|windows)(?: of chrome)?", t):
            return self._open_both()
        m = re.match(r"^(?:switch|change|go|move)\s+(?:over\s+)?(?:to|into)\s+(.+)$", t)
        if m:
            lid, rest = self.b.profiles.find_in_text(m.group(1))
            if lid and rest in ("", "mode"):
                return self._execute({"kind": "switch", "profile": lid, "profile_explicit": True})
        return None

    def _open_both(self) -> Routed:
        calls, results = [], []
        lines = []
        for lid in self.b.profiles.logical_ids():
            result, res = self._run("browser_switch_profile", {"profile": lid}, force=True)
            calls.append(("browser_switch_profile", {"profile": lid}, result))
            results.append(res)
            lines.append(self._text_for(result))
        intent = {"kind": "switch", "profile": self.b.profiles.logical_ids()[-1], "profile_explicit": False}
        return self._finish(intent, calls, results, " ".join(lines))

    # ------------------------------------------------------------ search and play
    def _search(self, t: str) -> Routed | None:
        play = re.match(r"^(?:play|put on|start playing)\s+(.+)$", t)
        search = (re.match(r"^(?:search|look up|find|google|youtube search|search up)\s+(?:for\s+|about\s+)?(.+)$", t)
                  or re.match(r"^(?:search|look up)\s+(.+)$", t))
        yt_first = re.match(r"^youtube\s+(.+)$", t) if not (play or search) else None
        if not (play or search or yt_first):
            return None
        body = (play or search or yt_first).group(1).strip()
        if not body:
            return None
        lid, body = self.b.profiles.find_in_text(body, strict=True)
        site = ""
        for pat in (r"\b(?:on|in|at|using|from|via)\s+(youtube|you tube|yt|google|github|wikipedia|wiki|maps|google maps|amazon|flipkart|reddit|stack ?overflow)\b",
                    r"\b(youtube|you tube|yt)\b(?=\s|$)"):
            sm = re.search(pat, body)
            if sm:
                site = sm.group(1)
                body = (body[: sm.start()] + " " + body[sm.end():]).strip()
                break
        body = re.sub(r"^(?:for|about|up|on)\s+", "", re.sub(r"\s+", " ", body)).strip(" ,.")
        body = re.sub(r"\s+(?:please|now)$", "", body)
        if not body:
            return None
        if t.startswith("google ") and not site:
            site = "google"
        if play or yt_first:
            site = site or "youtube"
        if not site:
            last = self.conv.last_intent
            if last and last.get("site") and self.conv.recent(900):
                site = last["site"]
            else:
                site = "google"
        site = sites.find_site(site) or "google"
        last = self.conv.last_intent
        if (not lid and last and last.get("profile") and self.conv.recent(900)
                and not sites.SITES.get(last.get("site", ""), {}).get("sensitive")):
            lid = last["profile"]          # a follow-up search stays in the profile just used
        if not play and site == "youtube" and re.fullmatch(r"(it|that|this)", body):
            return None
        intent = {"kind": "play" if (play and site == "youtube") else "search", "site": site, "query": body,
                  "profile": lid or "", "profile_explicit": bool(lid), "method": "launch"}
        return self._execute(intent)

    # ------------------------------------------------------------ open
    def _open(self, t: str) -> Routed | None:
        m = re.match(r"^(?:open|launch|start|go to|goto|take me to|show me|visit|load|bring up|run)\s+(.+)$", t)
        if not m:
            return None
        body = re.sub(r"^(?:the|a|my)\s+", "", m.group(1).strip())
        lid, rest = self.b.profiles.find_in_text(body)
        rest = re.sub(r"^(?:the|my|a)\s+", "", rest).strip()
        rest = re.sub(r"\s+(?:website|site|page|app|application|please)$", "", rest).strip()
        explicit = bool(lid)
        # profile only: "open my college profile"
        if lid and rest in ("", "chrome", "google chrome", "browser", "profile"):
            return self._execute({"kind": "switch", "profile": lid, "profile_explicit": True})
        if rest in APP_WORDS or rest in ("chrome profile",):
            return self._execute({"kind": "app", "app": "Google Chrome", "profile": "", "profile_explicit": False})
        if not rest:
            return None
        key = sites.find_site(rest)
        if rest in SITE_FIRST and rest == "mail":
            key = None   # the Mail app
        if key:
            return self._execute({"kind": "open", "site": key, "profile": lid or "", "profile_explicit": explicit, "method": "launch"})
        if sites.looks_like_address(rest) or "://" in rest:
            return self._execute({"kind": "open", "site": rest, "profile": lid or "", "profile_explicit": explicit, "method": "launch"})
        # an installed app?
        from tools.apps import find_app

        app, cands = find_app(rest)
        if app:
            return self._execute({"kind": "app", "app": app, "profile": "", "profile_explicit": False})
        if cands:
            return Routed(f"Which one: {', '.join(cands)}?")
        # a file or folder request is the model's job
        if re.search(r"\b(file|folder|pdf|document|doc|project|directory|\.\w{2,4})\b", rest):
            return None
        return Routed(f"I do not know '{rest}' as an app or a site. Give the address (example.com), or say 'search {rest}'.")

    # ------------------------------------------------------------ executing an intent
    def _execute(self, intent: dict, force: bool = False, prefix: str = "") -> Routed:
        kind = intent["kind"]
        if self.reg.task.active:
            try:
                self.reg.task.to(S.PROFILE_RESOLUTION)
            except Exception:  # noqa: BLE001
                pass
        # same request just finished: do not repeat it unless the user asked for a retry
        last = self.conv.last_intent
        if (not force and last and self.conv.completed and self.conv.recent(self.repeat_window)
                and self._same(last, intent)):
            msg = (self.conv.last_result or {}).get("message", "That is already done.")
            return Routed(f"Already done. {msg} Say 'try again' to repeat it.")

        calls: list[tuple[str, dict, str]] = []
        results: list[dict] = []
        method = intent.get("method", "launch")
        profile = intent.get("profile", "")
        if kind == "app":
            result = self.reg.run("open_app", {"name": intent["app"]}, force=force)
            res = {"ok": result.startswith("VERIFIED"), "status": "verified" if result.startswith("VERIFIED") else "failed",
                   "message": self._text_for(result)}
            calls.append(("open_app", {"name": intent["app"]}, result))
            return self._finish(intent, calls, [res], prefix + self._text_for(result))
        if kind == "switch":
            args = {"profile": profile}
            result, res = self._run("browser_switch_profile", args, force)
        elif kind == "open":
            tool, args = ("navigate", {"url": intent["site"]}) if method == "navigate" else ("open_url", {"url": intent["site"]})
            if profile:
                args["profile"] = profile
            result, res = self._run(tool, args, force)
            calls.append((tool, args, result))
            return self._finish(intent, calls, [res], prefix + self._text_for(result))
        elif kind == "play":
            args = {"query": intent["query"]}
            if profile:
                args["profile"] = profile
            result, res = self._run("play_youtube", args, force)
        else:  # search
            site = intent.get("site", "google")
            if method == "navigate":
                from urllib.parse import quote_plus

                tmpl = sites.SITES.get(site, {}).get("search") or sites.SITES["google"]["search"]
                args = {"url": tmpl.format(quote_plus(intent["query"]))}
                if profile:
                    args["profile"] = profile
                result, res = self._run("navigate", args, force)
                # navigate checks the destination host only. Also compare the query itself.
                if res.get("status") == "verified" and intent["query"].lower() not in (res.get("url", "") + res.get("title", "")).lower().replace("+", " ").replace("%20", " "):
                    res["status"], res["ok"] = "unverified", False
                    result = self.reg.run("search_web", {"query": intent["query"], "site": site, **({"profile": profile} if profile else {})}, force=True)
                    res = parse_result(result)
            elif site == "youtube":
                args = {"query": intent["query"]}
                if profile:
                    args["profile"] = profile
                result, res = self._run("search_youtube", args, force)
            else:
                args = {"query": intent["query"], "site": site}
                if profile:
                    args["profile"] = profile
                result, res = self._run("search_web", args, force)
        calls.append((self._tool_of(kind, method, intent), args, result))
        return self._finish(intent, calls, [res], prefix + self._text_for(result))

    @staticmethod
    def _tool_of(kind: str, method: str, intent: dict) -> str:
        if kind == "switch":
            return "browser_switch_profile"
        if kind == "play":
            return "play_youtube"
        if method == "navigate":
            return "navigate"
        return "search_youtube" if intent.get("site") == "youtube" else "search_web"

    @staticmethod
    def _same(a: dict, b: dict) -> bool:
        keys = ("kind", "site", "query", "app")
        return all(a.get(k) == b.get(k) for k in keys) and (a.get("profile") or "") == (b.get("profile") or "")
