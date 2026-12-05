"""Chrome profile registry.

Maps a logical profile (personal, college) to the real Chrome profile folder ("Default", "Profile 1"...).
The mapping is found once from Chrome's own "Local State" file, saved in data/browser_state.json
and reused. Discovery runs again only when the saved folder no longer exists in Chrome.

Matching is exact on purpose. No fuzzy match decides between two accounts.
Run it alone to see the result:  python -m tools.chrome_profiles
"""

import difflib
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

LOCAL_STATE = Path.home() / "Library/Application Support/Google/Chrome/Local State"

DEFAULT_PROFILES = {
    "personal": {
        "display_name": "Suhas",
        "purpose": "Personal Google accounts, personal Gmail, YouTube, personal browsing and tasks",
        "aliases": ["personal", "suhas", "suhaas", "my personal browser"],
        "match_names": ["suhas", "suhaas"],
        "match_email_domains": [],
        "directory": "",
    },
    "college": {
        "display_name": "Venkata Suhaas / Suhaas Sarabu",
        "purpose": "University accounts, college Gmail, LMS, portals, assignments",
        "aliases": ["college", "university", "uni", "venkata suhaas", "venkata suhas", "suhaas sarabu",
                    "suhas sarabu", "college browser", "university browser"],
        "match_names": ["venkata suhaas", "venkata suhas", "suhaas sarabu", "suhas sarabu", "college profile", "college"],
        "match_email_domains": ["scds.saiuniversity.edu.in"],
        "directory": "",
    },
}

FILLER_BEFORE = r"(?:\b(?:in|on|with|using|from|via|at|for|to|into|under|through)\b\s+)?(?:\b(?:my|the|your)\b\s+)?"
FILLER_AFTER = r"(?:\s+(?:profile|browser|chrome|google chrome|account|window|user))?"


class ProfileError(Exception):
    pass


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9@.\- ]+", " ", (s or "").lower())).strip()


@dataclass
class Profile:
    logical: str
    directory: str       # real Chrome folder
    chrome_name: str     # name Chrome shows
    email: str
    display_name: str
    purpose: str

    @property
    def label(self) -> str:
        return f"{self.logical} (Chrome '{self.chrome_name}', folder '{self.directory}')"


class ProfileRegistry:
    def __init__(self, profiles: dict | None, state_path: Path, local_state: Path | None = None, default: str = ""):
        self.cfg = {k.lower(): dict(v) for k, v in (profiles or DEFAULT_PROFILES).items()}
        self.state_path = Path(state_path)
        self.local_state = Path(local_state) if local_state else LOCAL_STATE
        self.default = (default or "").strip().lower()
        self.discovery_runs = 0
        self._state = self._load()

    # ---------- persistent state ----------
    def _load(self) -> dict:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("profiles", {})
                data.setdefault("windows", {})
                data.setdefault("history", [])
                return data
        except (OSError, ValueError):
            pass
        return {"profiles": {}, "windows": {}, "history": []}

    def save(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._state, indent=2), encoding="utf-8")
            os.replace(tmp, self.state_path)
        except OSError:
            pass

    # ---------- Chrome data ----------
    def chrome_info(self) -> dict[str, dict]:
        try:
            data = json.loads(self.local_state.read_text(encoding="utf-8"))
            cache = data["profile"]["info_cache"]
        except (OSError, KeyError, ValueError) as e:
            raise ProfileError("Could not read Chrome profiles. Is Google Chrome installed and used once?") from e
        return {
            folder: {"name": str(m.get("name", folder)), "email": str(m.get("user_name", "")),
                     "gaia": str(m.get("gaia_name", ""))}
            for folder, m in cache.items()
        }

    def last_used(self) -> str:
        try:
            return json.loads(self.local_state.read_text(encoding="utf-8"))["profile"].get("last_used", "")
        except (OSError, KeyError, ValueError):
            return ""

    # ---------- names ----------
    def logical_ids(self) -> list[str]:
        return list(self.cfg)

    def _alias_table(self) -> list[tuple[str, str]]:
        rows: list[tuple[str, str]] = []
        for lid, pc in self.cfg.items():
            names = [lid, pc.get("display_name", ""), *pc.get("aliases", [])]
            for part in re.split(r"[/,]", pc.get("display_name", "")):
                names.append(part)
            for n in names:
                n = norm(n)
                if n:
                    rows.append((n, lid))
        rows.sort(key=lambda r: -len(r[0]))
        return rows

    def resolve_name(self, text: str) -> str | None:
        """Tool argument such as 'personal', 'Suhaas Sarabu' or an email address. None when unsure."""
        t = norm(text)
        if not t:
            return None
        if "@" in t:
            return self._by_email(t)
        table = self._alias_table()
        for alias, lid in table:
            if t == alias:
                return lid
        # also accept 'personal profile', 'my college browser'
        for alias, lid in table:
            if re.fullmatch(FILLER_BEFORE + re.escape(alias) + FILLER_AFTER, t):
                return lid
        # Chrome's own display name or folder name
        try:
            info = self.chrome_info()
        except ProfileError:
            info = {}
        for folder, m in info.items():
            if t in (norm(m["name"]), norm(folder)):
                return self._logical_for_folder(folder, info)
        # typo: accept only a clear single winner
        best: dict[str, float] = {}
        for alias, lid in table:
            if len(alias) >= 6:
                r = difflib.SequenceMatcher(None, t, alias).ratio()
                best[lid] = max(best.get(lid, 0), r)
        ranked = sorted(best.items(), key=lambda kv: -kv[1])
        if ranked and ranked[0][1] >= 0.88 and (len(ranked) == 1 or ranked[0][1] - ranked[1][1] >= 0.1):
            return ranked[0][0]
        return None

    def _by_email(self, email: str) -> str | None:
        email = email.strip().lower()
        for lid, pc in self.cfg.items():
            if email in [e.lower() for e in pc.get("match_emails", [])]:
                return lid
            for d in pc.get("match_email_domains", []):
                if email.endswith("@" + d.lower()):
                    return lid
        try:
            info = self.chrome_info()
        except ProfileError:
            return None
        for folder, m in info.items():
            if m["email"].lower() == email:
                return self._logical_for_folder(folder, info)
        return None

    def _logical_for_folder(self, folder: str, info: dict) -> str | None:
        for lid, saved in self._state["profiles"].items():
            if saved.get("directory") == folder:
                return lid
        try:
            found = self._discover_map(info)[0]
        except ProfileError:
            return None
        for lid, f in found.items():
            if f == folder:
                return lid
        return None

    def find_in_text(self, text: str, strict: bool = False) -> tuple[str | None, str]:
        """Finds a profile phrase inside a sentence. Returns (logical id, text without that phrase).
        strict=True (used for search words) needs 'in/on/with my <alias>' or '<alias> profile/browser/chrome',
        so a search such as 'college football scores' is not read as a profile."""
        low = norm(text)
        prep = r"(?:in|on|with|using|from|via|at|under|through)"
        for alias, lid in self._alias_table():
            a = r"(?<![\w])" + re.escape(alias) + r"(?![\w])"
            if strict:
                pat = (r"\b" + prep + r"\s+(?:(?:my|the|your)\s+)?" + a + FILLER_AFTER + r"|"
                       r"(?:(?:my|the|your)\s+)?" + a + r"\s+(?:profile|browser|chrome|google chrome|account|window)\b")
            else:
                pat = FILLER_BEFORE + a + FILLER_AFTER
            m = re.search(pat, low)
            if m:
                rest = low[: m.start()] + " " + low[m.end():]
                return lid, re.sub(r"\s+", " ", rest).strip()
        return None, low

    # ---------- discovery ----------
    def _discover_map(self, info: dict) -> tuple[dict[str, str], list[str]]:
        """Returns ({logical: folder}, problems). Exact matching only."""
        problems: list[str] = []
        folder_hits: dict[str, set[str]] = {}
        for folder, m in info.items():
            names = {norm(m["name"])} - {""}
            email = m["email"].lower()
            for lid, pc in self.cfg.items():
                pinned = (pc.get("directory") or "").strip()
                if pinned:
                    if pinned == folder:
                        folder_hits.setdefault(folder, set()).add(lid)
                    continue
                by_name = bool(names & {norm(n) for n in pc.get("match_names", [])})
                by_mail = bool(email) and (
                    email in [e.lower() for e in pc.get("match_emails", [])]
                    or any(email.endswith("@" + d.lower()) for d in pc.get("match_email_domains", []))
                )
                if by_name or by_mail:
                    folder_hits.setdefault(folder, set()).add(lid)
        result: dict[str, str] = {}
        for folder, lids in folder_hits.items():
            if len(lids) > 1:
                problems.append(f"Chrome profile '{info[folder]['name']}' ({folder}) matches both {' and '.join(sorted(lids))}.")
                continue
            lid = next(iter(lids))
            if lid in result:
                problems.append(f"Two Chrome profiles match '{lid}': {result[lid]} and {folder}.")
                result.pop(lid)
                continue
            result[lid] = folder
        for lid in self.cfg:
            if lid not in result and not any(lid in p for p in problems):
                names = ", ".join(f"'{m['name']}'" for m in info.values())
                problems.append(f"No Chrome profile matches '{lid}'. Chrome has: {names}.")
        return result, problems

    def discover(self) -> dict[str, Profile]:
        """Reads Chrome, saves the mapping. Skips profiles that cannot be matched safely."""
        self.discovery_runs += 1
        info = self.chrome_info()
        found, problems = self._discover_map(info)
        for lid, folder in found.items():
            m = info[folder]
            self._state["profiles"][lid] = {
                "directory": folder, "chrome_name": m["name"], "email": m["email"],
                "found_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }
        for lid in list(self._state["profiles"]):
            if lid not in found:
                self._state["profiles"].pop(lid)
        self._state["problems"] = problems
        self.save()
        return {lid: self.get(lid, rediscover=False) for lid in found}

    def problems(self) -> list[str]:
        return list(self._state.get("problems", []))

    def get(self, logical: str, rediscover: bool = True) -> Profile:
        lid = (logical or "").strip().lower()
        if lid not in self.cfg:
            raise ProfileError(f"Unknown profile '{logical}'. Known: {', '.join(self.cfg)}.")
        info = self.chrome_info()
        saved = self._state["profiles"].get(lid)
        if not (saved and saved.get("directory") in info):
            if not rediscover:
                raise ProfileError(f"Profile '{lid}' is not mapped.")
            self.discover()
            saved = self._state["profiles"].get(lid)
            if not saved:
                why = " ".join(self.problems()) or f"No Chrome profile found for '{lid}'."
                raise ProfileError(f"{why} Run /browser setup, or set browser.profiles.{lid}.directory in config.yaml.")
        folder = saved["directory"]
        m = info[folder]
        pc = self.cfg[lid]
        return Profile(lid, folder, m["name"], m["email"], pc.get("display_name", lid), pc.get("purpose", ""))

    # ---------- use history ----------
    def record_use(self, logical: str) -> None:
        h = self._state["history"]
        if not h or h[-1] != logical:
            h.append(logical)
            del h[:-20]
            self.save()

    def current(self) -> str | None:
        h = self._state["history"]
        return h[-1] if h else None

    def previous(self) -> str | None:
        h = self._state["history"]
        return h[-2] if len(h) >= 2 else None

    # ---------- window tracking ----------
    def track_window(self, wid: int | str, logical: str) -> None:
        self._state["windows"][str(wid)] = {"profile": logical, "at": time.time()}
        self.save()

    def window_profile(self, wid: int | str) -> str | None:
        w = self._state["windows"].get(str(wid))
        return w["profile"] if w else None

    def prune_windows(self, live_ids: set[str]) -> None:
        w = self._state["windows"]
        dead = [k for k in w if k not in live_ids]
        for k in dead:
            w.pop(k)
        if dead:
            self.save()

    def windows_of(self, logical: str, live_order: list[str]) -> list[str]:
        """Live window ids tracked for a profile, front-most first (live_order is front to back)."""
        w = self._state["windows"]
        return [i for i in live_order if w.get(i, {}).get("profile") == logical]

    def status(self) -> list[str]:
        lines = []
        try:
            info = self.chrome_info()
        except ProfileError as e:
            return [str(e)]
        lines.append("Chrome profiles found:")
        for folder, m in info.items():
            lines.append(f"  {folder}: name '{m['name']}', account '{m['email'] or 'none'}'")
        for lid in self.cfg:
            try:
                p = self.get(lid, rediscover=False)
                lines.append(f"{lid.upper()} -> {p.directory} ('{p.chrome_name}')")
            except ProfileError:
                lines.append(f"{lid.upper()} -> not mapped")
        for p in self.problems():
            lines.append(f"Problem: {p}")
        return lines


if __name__ == "__main__":
    import sys

    import yaml

    root = Path(__file__).resolve().parent.parent
    cfg = {}
    try:
        cfg = (yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8")) or {}).get("browser", {})
    except (OSError, ValueError):
        pass
    reg = ProfileRegistry(cfg.get("profiles"), root / "data" / "browser_state.json", default=cfg.get("default_profile", ""))
    try:
        reg.discover()
    except ProfileError as e:
        print(e)
        sys.exit(1)
    print("\n".join(reg.status()))
