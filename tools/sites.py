"""Known websites. One place for: address, hosts that count as arriving, search template, sensitivity.

A bare name such as "hotstar" is resolved here. Unknown names are never guessed into a domain.
"""

import difflib
import re
from urllib.parse import urlparse

# name -> dict(url, hosts (accepted after redirects), search, sensitive)
SITES: dict[str, dict] = {
    "youtube": {"url": "https://www.youtube.com", "hosts": ["youtube.com"], "search": "https://www.youtube.com/results?search_query={}"},
    "google": {"url": "https://www.google.com", "hosts": ["google.com"], "search": "https://www.google.com/search?q={}"},
    "gmail": {"url": "https://mail.google.com", "hosts": ["mail.google.com"], "sensitive": True},
    "drive": {"url": "https://drive.google.com", "hosts": ["drive.google.com"], "sensitive": True},
    "docs": {"url": "https://docs.google.com/document/u/0/", "hosts": ["docs.google.com"], "sensitive": True},
    "sheets": {"url": "https://docs.google.com/spreadsheets/u/0/", "hosts": ["docs.google.com"], "sensitive": True},
    "slides": {"url": "https://docs.google.com/presentation/u/0/", "hosts": ["docs.google.com"], "sensitive": True},
    "calendar": {"url": "https://calendar.google.com", "hosts": ["calendar.google.com"], "sensitive": True},
    "classroom": {"url": "https://classroom.google.com", "hosts": ["classroom.google.com"], "sensitive": True},
    "meet": {"url": "https://meet.google.com", "hosts": ["meet.google.com"]},
    "photos": {"url": "https://photos.google.com", "hosts": ["photos.google.com"], "sensitive": True},
    "maps": {"url": "https://maps.google.com", "hosts": ["google.com"], "search": "https://www.google.com/maps/search/{}"},
    "github": {"url": "https://github.com", "hosts": ["github.com"], "search": "https://github.com/search?q={}"},
    "wikipedia": {"url": "https://www.wikipedia.org", "hosts": ["wikipedia.org"], "search": "https://en.wikipedia.org/w/index.php?search={}"},
    "hotstar": {"url": "https://www.hotstar.com", "hosts": ["hotstar.com", "jiohotstar.com"]},
    "jiohotstar": {"url": "https://www.jiohotstar.com", "hosts": ["hotstar.com", "jiohotstar.com"]},
    "netflix": {"url": "https://www.netflix.com", "hosts": ["netflix.com"]},
    "prime video": {"url": "https://www.primevideo.com", "hosts": ["primevideo.com", "amazon.com", "amazon.in"]},
    "spotify": {"url": "https://open.spotify.com", "hosts": ["spotify.com"], "search": "https://open.spotify.com/search/{}"},
    "instagram": {"url": "https://www.instagram.com", "hosts": ["instagram.com"]},
    "facebook": {"url": "https://www.facebook.com", "hosts": ["facebook.com"]},
    "x": {"url": "https://x.com", "hosts": ["x.com", "twitter.com"]},
    "twitter": {"url": "https://x.com", "hosts": ["x.com", "twitter.com"]},
    "reddit": {"url": "https://www.reddit.com", "hosts": ["reddit.com"], "search": "https://www.reddit.com/search/?q={}"},
    "linkedin": {"url": "https://www.linkedin.com", "hosts": ["linkedin.com"]},
    "whatsapp": {"url": "https://web.whatsapp.com", "hosts": ["whatsapp.com"], "sensitive": True},
    "amazon": {"url": "https://www.amazon.in", "hosts": ["amazon.in", "amazon.com"], "search": "https://www.amazon.in/s?k={}"},
    "flipkart": {"url": "https://www.flipkart.com", "hosts": ["flipkart.com"], "search": "https://www.flipkart.com/search?q={}"},
    "stackoverflow": {"url": "https://stackoverflow.com", "hosts": ["stackoverflow.com"], "search": "https://stackoverflow.com/search?q={}"},
    "chatgpt": {"url": "https://chatgpt.com", "hosts": ["chatgpt.com", "openai.com"]},
    "claude": {"url": "https://claude.ai", "hosts": ["claude.ai"]},
    "notion": {"url": "https://www.notion.so", "hosts": ["notion.so"], "sensitive": True},
    "zoom": {"url": "https://zoom.us", "hosts": ["zoom.us"]},
}

SITE_ALIASES = {
    "yt": "youtube", "you tube": "youtube", "youtube.com": "youtube", "mail": "gmail", "google mail": "gmail",
    "g mail": "gmail", "google drive": "drive", "google docs": "docs", "google sheets": "sheets",
    "google slides": "slides", "google calendar": "calendar", "google classroom": "classroom", "google meet": "meet",
    "google maps": "maps", "google photos": "photos", "wiki": "wikipedia", "insta": "instagram", "ig": "instagram",
    "hot star": "hotstar", "jio hotstar": "jiohotstar", "disney hotstar": "hotstar", "prime": "prime video",
    "amazon prime": "prime video", "amazon prime video": "prime video", "fb": "facebook", "so": "stackoverflow",
    "stack overflow": "stackoverflow", "open ai": "chatgpt", "gpt": "chatgpt", "lms": "classroom",
}

SIGN_IN_HOSTS = ("accounts.google.com", "login.microsoftonline.com", "accounts.youtube.com")


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9. ]+", " ", (text or "").lower())).strip()


def find_site(text: str) -> str | None:
    """Returns a site key for a name such as 'hotstar', 'yt' or a close typo. None when unknown."""
    t = clean(text).removeprefix("the ").removesuffix(" website").removesuffix(" site").removesuffix(" app").strip()
    if not t:
        return None
    if t in SITES:
        return t
    if t in SITE_ALIASES:
        return SITE_ALIASES[t]
    if len(t) >= 4:
        names = list(SITES) + list(SITE_ALIASES)
        near = difflib.get_close_matches(t, names, n=1, cutoff=0.82)
        if near:
            return near[0] if near[0] in SITES else SITE_ALIASES[near[0]]
    return None


def host_of(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def host_matches(url: str, hosts: list[str]) -> bool:
    h = host_of(url)
    return any(h == x or h.endswith("." + x) for x in hosts)


def is_sign_in(url: str) -> bool:
    return host_of(url) in SIGN_IN_HOSTS


def looks_like_address(text: str) -> bool:
    return bool(re.match(r"^(https?://)?[\w-]+(\.[\w-]+)*\.[a-z]{2,}(/\S*)?$", (text or "").strip(), re.I))
