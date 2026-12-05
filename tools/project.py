"""Website checks and local preview. Works offline."""

import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path

from tools.registry import ToolError

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
OPTIONAL_CLOSE = {"p", "li", "dt", "dd", "tr", "td", "th", "thead", "tbody", "tfoot", "option", "optgroup", "html", "body", "head"}
EXTERNAL = ("http://", "https://", "//", "data:", "#", "mailto:", "tel:", "javascript:")


class _Scan(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.problems: list[str] = []
        self.refs: list[str] = []
        self.tags: set[str] = set()
        self.title_text = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tags.add(tag)
        if tag == "title":
            self._in_title = True
        if tag == "link" and a.get("href"):
            self.refs.append(a["href"])
        if tag in ("script", "img", "source") and a.get("src"):
            self.refs.append(a["src"])
        if tag not in VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag in VOID:
            return
        if self.stack and self.stack[-1] == tag:
            self.stack.pop()
        elif tag in self.stack:
            while self.stack and self.stack[-1] != tag:
                skipped = self.stack.pop()
                if skipped not in OPTIONAL_CLOSE:
                    self.problems.append(f"<{skipped}> is never closed")
            self.stack.pop()
        else:
            self.problems.append(f"stray </{tag}>")

    def handle_data(self, data):
        if self._in_title:
            self.title_text += data

    def finish(self) -> None:
        for tag in self.stack:
            if tag not in OPTIONAL_CLOSE:
                self.problems.append(f"<{tag}> is never closed")


def _balanced(code: str, kind: str) -> list[str]:
    code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
    if kind == "js":
        code = re.sub(r"//[^\n]*", "", code)
        code = re.sub(r"(['\"`])(?:\\.|(?!\1).)*\1", '""', code, flags=re.S)
    problems = []
    for open_c, close_c in ("{}", "()", "[]"):
        if kind == "css" and open_c != "{":
            continue
        if code.count(open_c) != code.count(close_c):
            problems.append(f"unbalanced {open_c}{close_c} ({code.count(open_c)} vs {code.count(close_c)}), file may be cut off")
    return problems


def check_html_file(path: Path) -> list[str]:
    problems = []
    parser = _Scan()
    parser.feed(path.read_text(encoding="utf-8", errors="replace"))
    parser.close()
    parser.finish()
    problems += [f"{path.name}: {p}" for p in parser.problems]
    if not parser.title_text.strip():
        problems.append(f"{path.name}: missing <title>")
    for ref in parser.refs:
        if ref.lower().startswith(EXTERNAL):
            continue
        target = (path.parent / ref.split("?")[0].split("#")[0]).resolve()
        if not target.exists():
            problems.append(f"{path.name}: linked file '{ref}' does not exist")
        elif target.suffix in (".css", ".js"):
            kind = "css" if target.suffix == ".css" else "js"
            for p in _balanced(target.read_text(encoding="utf-8", errors="replace"), kind):
                problems.append(f"{target.name}: {p}")
    return problems


def register(reg, policy, confirm) -> None:
    def check_website(path: str) -> str:
        p = policy.check_read(path)
        if p.is_dir():
            pages = sorted(p.glob("*.html"))[:20]
            if not pages:
                raise ToolError(f"No .html files in {p}.")
        elif p.suffix.lower() == ".html" and p.is_file():
            pages = [p]
        else:
            raise ToolError("Give a website folder or an .html file.")
        problems: list[str] = []
        for page in pages:
            problems += check_html_file(page)
        if problems:
            return "PROBLEMS FOUND:\n- " + "\n- ".join(problems[:15])
        return f"OK: {', '.join(x.name for x in pages)} passed the checks (structure, linked files, balanced braces)."

    def preview_file(path: str) -> str:
        p = policy.check_read(path)
        if p.is_dir():
            p = p / "index.html"
        if not p.is_file() or p.suffix.lower() != ".html":
            raise ToolError("Give an existing .html file or a folder with index.html.")
        r = subprocess.run(["open", str(p)], capture_output=True, text=True, timeout=20)
        if r.returncode != 0:
            return f"ERROR: could not open {p}: {r.stderr.strip()}"
        return f"Opened {p} in the default browser."

    reg.add("check_website", "Check a website folder or html file for broken structure, missing linked files and cut-off css or js.",
            {"path": {"type": "string", "description": "Website folder or .html file"}},
            ["path"], check_website)
    reg.add("preview_file", "Open a local .html file or website folder in the browser.",
            {"path": {"type": "string", "description": "Website folder or .html file"}},
            ["path"], preview_file)
