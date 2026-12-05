"""Open and close macOS apps and verify the result. Website and Chrome profile control lives in tools/browser.py.
Fuzzy name matching handles typos."""

import difflib
import json
import re
import time
from pathlib import Path
from urllib.parse import quote_plus

from tools import macos, sites
from tools.registry import ToolError, final

APP_DIRS = macos.APP_DIRS

ALIASES = {
    "vs code": "Visual Studio Code",
    "vscode": "Visual Studio Code",
    "code": "Visual Studio Code",
    "chrome": "Google Chrome",
    "word": "Microsoft Word",
    "excel": "Microsoft Excel",
    "powerpoint": "Microsoft PowerPoint",
    "settings": "System Settings",
    "system preferences": "System Settings",
    "mail app": "Mail",
}

CHROME_STATE = Path.home() / "Library/Application Support/Google/Chrome/Local State"
AUTOMATION_APPS = {"Mail"}   # apps where open_app also checks that macOS allows Apple events


# ---------- websites (names live in tools/sites.py) ----------
def normalize_url(text: str) -> str:
    t = (text or "").strip()
    key = sites.find_site(t)
    if key:
        return sites.SITES[key]["url"]
    if "://" not in t:
        if sites.looks_like_address(t):
            return "https://" + t
        raise ToolError(f"I do not know a site called '{t}'. Give an address like example.com.")
    if not t.lower().startswith(("http://", "https://")):
        raise ToolError("Only http and https links are allowed.")
    return t


def build_search_url(query: str, site: str = "google") -> str:
    q = (query or "").strip()[:300]
    if not q:
        raise ToolError("Empty search query.")
    key = sites.find_site(site or "google") or "google"
    template = sites.SITES.get(key, {}).get("search") or sites.SITES["google"]["search"]
    return template.format(quote_plus(q))


# ---------- Chrome profiles (old name matching, kept for tests; the browser tools use tools/chrome_profiles.py) ----------
def chrome_profiles(state_path: Path | None = None) -> dict[str, str]:
    """Returns {profile folder: display name}."""
    path = state_path or CHROME_STATE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        cache = data["profile"]["info_cache"]
    except (OSError, KeyError, ValueError) as e:
        raise ToolError("Could not read Chrome profiles. Is Google Chrome installed and used once?") from e
    return {folder: str(info.get("name", folder)) for folder, info in cache.items()}


def find_profile(query: str, profiles: dict[str, str]) -> tuple[str | None, list[str]]:
    """Returns (profile folder, candidate display names). Folder is None when unsure."""
    if not profiles:
        return None, []
    q = (query or "").strip().lower()
    if not q and len(profiles) == 1:
        return next(iter(profiles)), []
    names = {name.lower(): folder for folder, name in profiles.items()}
    folders = {f.lower(): f for f in profiles}
    if q in names:
        return names[q], []
    if q in folders:
        return folders[q], []
    subs = {f for n, f in names.items() if q and (q in n or (len(n) >= 4 and n in q))}
    if len(subs) == 1:
        return next(iter(subs)), []
    close = difflib.get_close_matches(q, list(names), n=3, cutoff=0.6)
    if close and (len(close) == 1 or difflib.SequenceMatcher(None, q, close[0]).ratio() >= 0.8):
        return names[close[0]], []
    cands = [profiles[f] for f in subs] or [profiles[names[c]] for c in close]
    return None, cands or list(profiles.values())


# ---------- apps ----------
def installed_apps() -> list[str]:
    names = {"Finder"}
    for d in APP_DIRS:
        p = Path(d).expanduser()
        if p.is_dir():
            names.update(x.stem for x in p.glob("*.app"))
    return sorted(names)


def find_app(query: str, apps: list[str] | None = None) -> tuple[str | None, list[str]]:
    """Returns (best match, candidates). Match is None when unsure."""
    apps = installed_apps() if apps is None else apps
    q = query.strip().lower().removesuffix(".app")
    lower = {a.lower(): a for a in apps}
    alias = ALIASES.get(q)
    if alias and alias.lower() in lower:
        return lower[alias.lower()], []
    if q in lower:
        return lower[q], []
    near = difflib.get_close_matches(q, list(ALIASES), n=1, cutoff=0.8)
    if near and ALIASES[near[0]].lower() in lower:
        return lower[ALIASES[near[0]].lower()], []
    subs = [a for low, a in lower.items() if q and q in low]
    if len(subs) == 1:
        return subs[0], []
    if len(subs) > 1:
        return None, subs[:5]
    close = difflib.get_close_matches(q, list(lower), n=3, cutoff=0.6)
    if close:
        best = difflib.SequenceMatcher(None, q, close[0]).ratio()
        if len(close) == 1 or best >= 0.8:
            return lower[close[0]], []
    return None, [lower[c] for c in close]


def register(reg, policy, confirm) -> None:
    def _resolve(name: str):
        app, cands = find_app(name)
        if app:
            return app, None
        if cands:
            return None, final(f"ASK: Not sure which app. Candidates: {', '.join(cands)}.", f"Which one: {', '.join(cands)}?")
        return None, f"ERROR: No installed app matches '{name}'."

    def open_app(name: str) -> str:
        app, err = _resolve(name)
        if err:
            return err
        was_running = macos.is_running(app)
        ok, why = macos.launch(app)
        if not ok:
            return f"ERROR: could not open {app}: {why}"
        if not macos.wait_running(app, 8):
            msg = f"The action was attempted, but I could not verify that it completed. {app} is not running."
            return final(f"ERROR: {msg}", msg)
        how = "already running, brought to the front" if was_running else "launched"
        msg = f"Opened {app} ({how})."
        if app in AUTOMATION_APPS:
            state = macos.probe_automation(app)
            if state == "denied":
                macos.open_automation_settings()
                msg += " macOS has not allowed Orion to control it yet. " + macos.permission_help(app)
        return final(f"VERIFIED: {msg}", msg)

    def close_app(name: str) -> str:
        app, err = _resolve(name)
        if err:
            return err
        if not confirm(f"Quit {app}?"):
            return "Cancelled by the user."
        r = macos.run(["osascript", "-e", "on run argv", "-e", "tell application (item 1 of argv) to quit",
                       "-e", "end run", app], timeout=20)
        if r.returncode != 0:
            return f"ERROR: could not quit {app}: {r.stderr.strip()}"
        for _ in range(10):
            if not macos.is_running(app):
                msg = f"Quit {app}."
                return final(f"VERIFIED: {msg}", msg)
            time.sleep(0.5)
        msg = f"The action was attempted, but I could not verify that it completed. {app} is still running (it may be asking to save)."
        return final(f"ERROR: {msg}", msg)

    def open_in_vscode(path: str) -> str:
        p = policy.check_read(path)
        if not p.exists():
            return f"ERROR: {p} does not exist."
        r = macos.run(["open", "-a", "Visual Studio Code", str(p)], timeout=20)
        if r.returncode != 0:
            return f"ERROR: could not open VS Code: {r.stderr.strip()}"
        return f"Opened {p} in VS Code."

    reg.add("open_app", "Open a macOS application by name and verify it is running. Typos are fine. Not for websites: use open_url for those.",
            {"name": {"type": "string", "description": "App name, e.g. Chrome, VS Code, Safari, Mail"}},
            ["name"], open_app, verify="process")
    reg.add("close_app", "Quit a macOS application. Asks the user to confirm.",
            {"name": {"type": "string", "description": "App name"}},
            ["name"], close_app, verify="process", permission="confirm")
    reg.add("open_in_vscode", "Open a file or project folder in VS Code.",
            {"path": {"type": "string", "description": "File or folder path"}},
            ["path"], open_in_vscode)
