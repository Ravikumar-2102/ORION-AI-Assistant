"""Run: python tests/test_browser.py
Offline logic tests with a fake Chrome. No Mac, no model, no real browser needed.
They prove the logic: profile mapping, routing, verification, loop guards.
They do NOT prove real Chrome behaviour. For that run: python tests/test_browser.py --live (on your Mac).
"""

import json
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import toolloop  # noqa: E402
from core.taskstate import S  # noqa: E402
from permissions.policy import Policy  # noqa: E402
from tools import apps, browser, macos, power  # noqa: E402
from tools.browser import AutomationDenied, parse_result  # noqa: E402
from tools.chrome_profiles import ProfileError, ProfileRegistry  # noqa: E402
from tools.registry import Registry, ToolError  # noqa: E402

COLLEGE_MAIL = "venkasuhaas.s-29@scds.saiuniversity.edu.in"
LOCAL_STATE = {"profile": {"last_used": "Default", "info_cache": {
    "Default": {"name": "Suhaas", "user_name": "suhaas.personal@gmail.com"},
    "Profile 1": {"name": "suhaas sarabu", "user_name": COLLEGE_MAIL},
}}}


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")
    return ok


class FakeChrome:
    """Simulates Chrome windows. truth maps window id -> real profile folder (hidden from Orion)."""

    def __init__(self):
        self.up = False
        self.wins: list[dict] = []      # front first
        self.truth: dict[str, str] = {}
        self.next_id = 100
        self.launches: list[tuple[str, str]] = []
        self.denied = False
        self.dead = False               # launch does nothing (simulates a failed open)
        self.reuse = True               # open the URL as a tab of an existing window of that profile
        self.js_on = False
        self.app = "Google Chrome"

    def _title(self, url: str) -> str:
        q = parse_qs(urlparse(url).query)
        if "search_query" in q:
            return f"{q['search_query'][0]} - YouTube"
        return urlparse(url).hostname or url

    def running(self): return self.up

    def windows(self):
        if self.denied:
            raise AutomationDenied("macOS blocked Apple events to Google Chrome.")
        return [dict(w, index=i + 1) for i, w in enumerate(self.wins)] if self.up else []

    def launch(self, directory, url=""):
        self.launches.append((directory, url))
        if self.dead:
            return
        self.up = True
        if self.reuse:
            for w in self.wins:
                if self.truth[w["id"]] == directory:
                    w["url"], w["title"] = url, self._title(url)
                    self.wins.remove(w)
                    self.wins.insert(0, w)
                    return
        wid = str(self.next_id)
        self.next_id += 1
        self.truth[wid] = directory
        self.wins.insert(0, {"id": wid, "url": url, "title": self._title(url)})

    def _w(self, wid):
        return next(w for w in self.wins if w["id"] == wid)

    def set_url(self, wid, url): self._w(wid).update(url=url, title=self._title(url))
    def new_tab(self, wid, url): self.set_url(wid, url)
    def tab_count(self, wid): return 2 if any(w["id"] == wid for w in self.wins) else 0
    def close_tab(self, wid): self.wins = [w for w in self.wins if w["id"] != wid]

    def focus(self, wid):
        w = self._w(wid)
        self.wins.remove(w)
        self.wins.insert(0, w)

    def run_js(self, wid, js):
        if not self.js_on:
            raise browser.ChromeError("JS_OFF")
        return "OK input"


def make(default="personal", state=None, fake=None):
    tmp = Path(tempfile.mkdtemp())
    ls = tmp / "Local State"
    ls.write_text(json.dumps(state or LOCAL_STATE))
    reg = Registry(tmp / "a.log")
    fake = fake or FakeChrome()
    cfg = {"default_profile": default, "verify_timeout": 1, "repeat_window_seconds": 120}
    b = browser.register(reg, Policy({"write_dirs": [str(tmp / "w")]}), lambda p: True, cfg=cfg,
                         state_path=tmp / "state.json", chrome=fake, local_state=ls)
    b.sleep = lambda s: None
    clock = {"t": 0.0}
    b.now = lambda: clock.__setitem__("t", clock["t"] + 0.3) or clock["t"]
    return reg, b, fake, tmp


def say(reg, text):
    reg.begin_task(text)
    r = reg.router.handle(text)
    reg.end_task(True)
    return r


def main() -> int:
    results = []
    ok = lambda *a, **k: results.append(check(*a, **k))  # noqa: E731

    # ---- profile registry ----
    reg, b, fake, tmp = make()
    p = b.profiles
    pm = p.discover()
    ok("PERSONAL maps to Default", pm["personal"].directory == "Default", pm["personal"].label)
    ok("COLLEGE maps to Profile 1", pm["college"].directory == "Profile 1", pm["college"].label)
    saved = json.loads((tmp / "state.json").read_text())
    ok("Mapping saved to disk", saved["profiles"]["college"]["directory"] == "Profile 1")
    p2 = ProfileRegistry(None, tmp / "state.json", tmp / "Local State")
    got = p2.get("college")
    ok("Saved mapping reused, no discovery run", got.directory == "Profile 1" and p2.discovery_runs == 0)
    for text, want in [("personal", "personal"), ("Suhas", "personal"), ("Suhaas", "personal"), ("Suhaas Sarabu", "college"),
                       ("Venkata Suhaas", "college"), ("venkata suhas", "college"), ("university browser", "college"),
                       (COLLEGE_MAIL, "college"), ("xyz", None)]:
        ok(f"resolve '{text}'", p.resolve_name(text) == want, str(p.resolve_name(text)))
    ok("Email never goes to personal", p.resolve_name(COLLEGE_MAIL) != "personal")
    bad = json.loads(json.dumps(LOCAL_STATE))
    bad["profile"]["info_cache"]["Default"]["user_name"] = COLLEGE_MAIL      # name says personal, email says college
    _, bb, _, _ = make(state=bad)
    try:
        bb.profiles.get("personal")
        ok("Conflicting profile refused", False)
    except ProfileError as e:
        ok("Conflicting profile refused", "matches both" in str(e) or "No Chrome profile" in str(e), str(e)[:90])

    # ---- routing and verification ----
    reg, b, fake, tmp = make()
    r = say(reg, "Open YouTube in my personal profile")
    ok("Open YouTube personal: verified", "youtube" in r.text.lower() and "personal" in r.text and "could not verify" not in r.text, r.text)
    ok("Launched folder Default", fake.launches[-1][0] == "Default")
    ok("Window tracked as personal", b.profiles.window_profile(fake.wins[0]["id"]) == "personal")

    r = say(reg, "Search YouTube for Kalyadi song in my personal browser")
    res = parse_result(r.calls[-1][2])
    ok("Search verified with query", res["status"] == "verified" and res["verification"]["query"] is True, r.text)
    ok("Search URL has the query", "search_query=kalyadi+song" in res["url"].lower(), res["url"])
    ok("Search used a results page, not typing", fake.launches[-1][1].startswith("https://www.youtube.com/results"))

    r = say(reg, "Open my college Gmail")
    res = parse_result(r.calls[-1][2])
    ok("College Gmail uses Profile 1", fake.launches[-1][0] == "Profile 1", str(fake.launches[-1]))
    ok("College Gmail picks the college account", "authuser=" in fake.launches[-1][1] and "scds.saiuniversity" in fake.launches[-1][1].replace("%40", "@"))
    ok("College Gmail verified", res["status"] == "verified" and res["profile"] == "college", r.text)

    r = say(reg, "open gmail")
    ok("Gmail without profile asks (sensitive, default ignored)", "Which Chrome profile" in r.text, r.text)
    r = say(reg, "college")
    ok("Answer 'college' completes the pending request", fake.launches[-1][0] == "Profile 1" and "mail.google.com" in fake.launches[-1][1], r.text)

    r = say(reg, "Open Hotstar")
    ok("Hotstar resolves to the official site", "hotstar.com" in fake.launches[-1][1], fake.launches[-1][1])
    ok("Hotstar is not a file search", all(c[0] != "search_files" for c in r.calls))

    r = say(reg, "open both profiles")
    wins = {w["id"]: b.profiles.window_profile(w["id"]) for w in fake.wins}
    ok("Both profiles open, tracked separately", {"personal", "college"} <= set(wins.values()), str(wins))
    r = say(reg, "switch to my personal browser")
    front = fake.wins[0]["id"]
    ok("Switch to personal puts a personal window in front", fake.truth[front] == "Default" and b.profiles.window_profile(front) == "personal", r.text)
    r = say(reg, "switch to my university browser")
    front = fake.wins[0]["id"]
    ok("Switch to college puts a college window in front", fake.truth[front] == "Profile 1" and b.profiles.window_profile(front) == "college", r.text)
    ok("Tracking matches the truth for every window", all({"Default": "personal", "Profile 1": "college"}[fake.truth[i]] == b.profiles.window_profile(i) for i in fake.truth if b.profiles.window_profile(i)))
    r = say(reg, "open the previous profile")
    ok("Previous profile", fake.truth[fake.wins[0]["id"]] == "Default", r.text)

    # ---- no profile, no default ----
    reg2, b2, fake2, _ = make(default="")
    r = say(reg2, "open youtube")
    ok("No default: asks once", "Which Chrome profile" in r.text and not fake2.launches, r.text)
    r = say(reg2, "personal")
    ok("Then runs the pending request", fake2.launches and fake2.launches[-1][0] == "Default", r.text)
    r = say(reg2, "search for kalyadi song")
    ok("Search inherits the chosen profile", fake2.launches[-1][0] == "Default" and "search_query=kalyadi+song" in fake2.launches[-1][1], str(fake2.launches[-1]))

    # ---- false success and retry ----
    reg3, b3, fake3, _ = make()
    fake3.dead = True
    r = say(reg3, "search youtube for kaliani sound in my personal browser")
    ok("Failed open is not reported as done", "could not verify" in r.text and "VERIFIED" not in r.text, r.text)
    fake3.dead = False
    r = say(reg3, "No, can you do it again?")
    res = parse_result(r.calls[-1][2])
    ok("Retry performs a real search", res["status"] == "verified" and "search_query=kaliani+sound" in res["url"], r.text)
    r = say(reg3, "try again")
    ok("Second retry loads inside the existing window", r.calls and r.calls[-1][0] in ("navigate", "search_web", "search_youtube"), str(r.calls[-1][0]))
    n = len(fake3.launches)
    r = say(reg3, "I have already opened it")
    ok("'Already opened' does not reopen", len(fake3.launches) == n and "will not open it again" in r.text, r.text)
    r = say(reg3, "No, I have just opened")
    ok("'No, just opened' retries inside the window, not a new launch", len(fake3.launches) == n and "existing window" in r.text.lower(), r.text)

    reg4, b4, fake4, _ = make()
    say(reg4, "open youtube in my personal profile")
    n = len(fake4.launches)
    r = say(reg4, "open youtube in my personal profile")
    ok("Identical request is not repeated", len(fake4.launches) == n and "Already done" in r.text, r.text)
    r = say(reg4, "try again")
    ok("Explicit retry does run", len(fake4.launches) == n + 1, r.text)

    # ---- permission denied ----
    reg5, b5, fake5, _ = make()
    fake5.denied = True
    r = say(reg5, "open youtube in personal")
    ok("Permission denied is reported, not hidden", "could not verify" in r.text and "Apple events" in r.text, r.text)

    # ---- unknown names ----
    r = say(reg, "open SwartisRate")
    ok("Unknown name: no guess, no file search", "do not know" in r.text, r.text)
    ok("Typo 'hotstr' still resolves", say(reg, "open hotstr in personal") is not None and "hotstar.com" in fake.launches[-1][1], fake.launches[-1][1])
    ok("'college football scores' is a search, not a profile", say(reg, "search college football scores") is not None and "college+football+scores" in fake.launches[-1][1], fake.launches[-1][1])

    # ---- executor guards ----
    reg6 = Registry(Path(tempfile.mkdtemp()) / "a.log")
    calls = {"n": 0}

    def boom(x: str) -> str:
        calls["n"] += 1
        raise ToolError("nope")

    reg6.add("boom", "fails", {"x": {"type": "string"}}, ["x"], boom, retries=1)
    reg6.begin_task("t")
    outs = [reg6.run("boom", {"x": "1"}) for _ in range(4)]
    ok("Failing call stops after 2 attempts", calls["n"] == 2 and outs[2].startswith("STOPPED") and outs[3].startswith("STOPPED"), str([o[:20] for o in outs]))
    ok("STOPPED carries a user sentence", bool(reg6.last_final))
    reg6.add("ping", "ok", {"x": {"type": "string"}}, ["x"], lambda x: "pong")
    reg6.begin_task("t2")
    a, c = reg6.run("ping", {"x": "1"}), reg6.run("ping", {"x": "1"})
    ok("Same successful call is a DUPLICATE", a == "pong" and c.startswith("DUPLICATE"))
    ok("force=True bypasses duplicate", reg6.run("ping", {"x": "1"}, force=True) == "pong")
    reg6.begin_task("t3")
    reg6.cancel_task()
    ok("Cancelled task runs nothing", reg6.run("ping", {"x": "9"}).startswith("STOPPED"))
    reg6.begin_task("t4")
    ok("Bad argument type is rejected", reg6.run("ping", {}).startswith("ERROR: missing"))
    ok("State machine starts at UNDERSTANDING", reg6.task.state == S.UNDERSTANDING)
    try:
        reg6.task.to(S.COMPLETED)
        reg6.task.to(S.EXECUTING)
        ok("Illegal transition raises", False)
    except Exception:  # noqa: BLE001
        ok("Illegal transition raises", True)

    # ---- tool loop with a model ----
    class LLM:
        def __init__(self, script): self.script = list(script)
        def stream_chat_tools(self, messages, tools):
            step = self.script.pop(0)
            for kind, val in step:
                yield kind, val

    reg7, b7, fake7, _ = make()
    out: list[str] = []
    llm = LLM([[("content", "Let me first check what Chrome profiles are available."),
                ("calls", [{"function": {"name": "search_youtube", "arguments": {"query": "kalyadi song", "profile": "personal"}}}])]])
    toolloop.run_turn(llm, reg7, [{"role": "user", "content": "hmm kalyadi"}], out.append, lambda *a: None)
    text = "".join(out)
    ok("Model path: preamble dropped, verified sentence shown", "Let me first check" not in text and "search for 'kalyadi song'" in text, text)
    reg7.begin_task("x")
    llm = LLM([[("calls", [{"function": {"name": "open_url", "arguments": {"url": "youtube", "profile": "personal"}}},
                          {"function": {"name": "open_url", "arguments": {"url": "youtube", "profile": "personal"}}}])]])
    out = []
    toolloop.run_turn(llm, reg7, [{"role": "user", "content": "hmm"}], out.append, lambda *a: None)
    ok("Duplicate calls in one turn end cleanly", "".join(out).strip() != "", "".join(out))
    out = []
    llm = LLM([[("content", "Done. I've opened YouTube for you.")]])
    toolloop.run_turn(llm, reg7, [{"role": "user", "content": "navigate somewhere for me"}], out.append, lambda *a: None)
    ok("Claim without a tool call is flagged", "nothing was actually done" in "".join(out), "".join(out))

    # ---- apps and mail ----
    real = (macos.is_running, macos.launch, macos.wait_running, macos.probe_automation, macos.open_automation_settings, macos.installed, macos.run)
    try:
        macos.is_running = lambda a: False
        macos.launch = lambda a: (True, "")
        macos.wait_running = lambda a, s=8: True
        macos.probe_automation = lambda a: "denied"
        macos.open_automation_settings = lambda: None
        macos.installed = lambda a: True
        apps.installed_apps = lambda: ["Mail", "Finder"]
        apps_reg = Registry(Path(tempfile.mkdtemp()) / "a.log")
        apps.register(apps_reg, Policy({"write_dirs": [str(Path(tempfile.mkdtemp()) / "w")]}), lambda p: True)
        r = apps_reg.run("open_app", {"name": "Mail"})
        ok("open_app Mail: launched and verified", r.startswith("VERIFIED") and "launched" in r, r[:100])
        ok("open_app Mail: tells where to allow", "Automation" in r, r[-140:])
        macos.wait_running = lambda a, s=8: False
        r = apps_reg.run("open_app", {"name": "Mail"})
        ok("open_app not running after launch is not 'done'", r.startswith("ERROR") and "could not verify" in r, r[:100])
        macos.wait_running = lambda a, s=8: True
        pw = Registry(Path(tempfile.mkdtemp()) / "a.log")
        power.register(pw, Policy({"write_dirs": [str(Path(tempfile.mkdtemp()) / "w")]}), lambda p: True)
        r = pw.run("read_mail", {})
        ok("read_mail with denied permission reads nothing and says so", r.startswith("ERROR: No email was read") and "Automation" in r, r[:120])
    finally:
        (macos.is_running, macos.launch, macos.wait_running, macos.probe_automation, macos.open_automation_settings, macos.installed, macos.run) = real

    # ---- page tools without the JavaScript switch ----
    reg8, b8, fake8, _ = make()
    say(reg8, "open youtube in personal")
    out = reg8.run("browser_type", {"text": "hello", "submit": True, "profile": "personal"})
    ok("browser_type without JS switch fails clearly", out.startswith("ERROR") and "Allow JavaScript from Apple Events" in out, out[:120])
    fake8.js_on = True
    out = reg8.run("browser_type", {"text": "hello", "profile": "personal"}, force=True)
    ok("browser_type with JS on succeeds", out.startswith("VERIFIED"), out[:100])
    ok("Profile with no window gives a clear error", reg8.run("browser_read_page", {"profile": "college"}).startswith("ERROR: No tracked Chrome window"))

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


def live() -> int:
    """On your Mac, real Chrome. Opens pages, sends nothing, submits nothing."""
    import yaml

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    tmp = Path(tempfile.mkdtemp())
    reg = Registry(tmp / "a.log")
    b = browser.register(reg, Policy({"write_dirs": [str(tmp / "w")]}), lambda p: True)
    results = []
    ok = lambda *a, **k: results.append(check(*a, **k))  # noqa: E731
    b.profiles.discover()
    print("\n".join(b.profiles.status()))
    for text, want in [("open youtube in my personal profile", "personal"),
                       ("search youtube for kalyadi song in my personal browser", "personal"),
                       ("open youtube in my college profile", "college"),
                       ("switch to my personal browser", "personal"),
                       ("switch to my university browser", "college")]:
        r = say(reg, text)
        res = parse_result(r.calls[-1][2]) if r and r.calls else {}
        print(f"   {text} -> {r.text if r else None}")
        ok(text, res.get("status") == "verified" and res.get("profile") == want, res.get("status", ""))
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(live() if "--live" in sys.argv else main())
