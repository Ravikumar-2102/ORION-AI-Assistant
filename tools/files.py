"""File and folder tools. Every path goes through the permission policy."""

import difflib
import os
import re
import shutil
from pathlib import Path

from tools.registry import ToolError

MAX_WRITE_CHARS = 200_000
SKIP_DIRS = {"node_modules", "__pycache__", "Library", ".git", ".venv", "venv"}
MAX_SCAN = 30_000
MAX_HITS = 25


def _name_matches(tokens: list[str], name: str) -> bool:
    lname = name.lower()
    parts = [p for p in re.split(r"[\W_]+", lname) if p]
    for t in tokens:
        if t in lname:
            continue
        if any(difflib.SequenceMatcher(None, t, p).ratio() >= 0.8 for p in parts):
            continue
        return False
    return True


def _trash(path: Path) -> Path:
    trash = Path.home() / ".Trash"
    trash.mkdir(exist_ok=True)
    dest = trash / path.name
    n = 1
    while dest.exists():
        dest = trash / f"{path.stem} {n}{path.suffix}"
        n += 1
    shutil.move(str(path), str(dest))
    return dest


def register(reg, policy, confirm) -> None:
    def list_dir(path: str) -> str:
        p = policy.check_read(path)
        if not p.is_dir():
            raise ToolError(f"{p} is not a folder.")
        entries = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        entries = [e for e in entries if not e.name.startswith(".")]
        lines = [f"{e.name}/" if e.is_dir() else e.name for e in entries[:100]]
        more = f"\n[{len(entries) - 100} more not shown]" if len(entries) > 100 else ""
        return f"{p}\n" + ("\n".join(lines) if lines else "(empty)") + more

    def search_files(query: str, folder: str = "") -> str:
        tokens = [t for t in re.split(r"[\W_]+", query.lower()) if t]
        if not tokens:
            raise ToolError("Empty search query.")
        roots = [policy.check_read(folder)] if folder else policy.read_dirs + policy.write_dirs
        hits, scanned, seen = [], 0, set()
        for root in roots:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS]
                for name in filenames + dirnames:
                    scanned += 1
                    if name.startswith("."):
                        continue
                    if _name_matches(tokens, name):
                        full = os.path.join(dirpath, name)
                        if full not in seen:
                            seen.add(full)
                            hits.append(full)
                    if len(hits) >= MAX_HITS or scanned >= MAX_SCAN:
                        break
                if len(hits) >= MAX_HITS or scanned >= MAX_SCAN:
                    break
        if not hits:
            return f"No files match '{query}'."
        return "\n".join(hits)

    def create_folder(path: str) -> str:
        p = policy.check_write(path)
        p.mkdir(parents=True, exist_ok=True)
        return f"Folder ready: {p}"

    def create_file(path: str, content: str) -> str:
        p = policy.check_write(path)
        if len(content) > MAX_WRITE_CHARS:
            raise ToolError("Content too large.")
        if p.is_dir():
            raise ToolError(f"{p} is a folder.")
        if p.exists() and not confirm(f"Overwrite existing file {p}?"):
            return "Cancelled by the user. File not changed."
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"Wrote {len(content)} characters to {p}"

    def move_path(source: str, destination: str) -> str:
        src = policy.check_write(source)
        dst = policy.check_write(destination)
        if not src.exists():
            raise ToolError(f"{src} does not exist.")
        if policy.is_root(src):
            raise ToolError("Cannot move an approved root folder.")
        if dst.is_dir():
            dst = dst / src.name
        if dst.exists():
            raise ToolError(f"{dst} already exists. Nothing moved.")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        return f"Moved {src} to {dst}"

    def delete_path(path: str) -> str:
        p = policy.check_write(path)
        if not p.exists():
            raise ToolError(f"{p} does not exist.")
        if policy.is_root(p):
            raise ToolError("Cannot delete an approved root folder.")
        kind = "folder" if p.is_dir() else "file"
        if not confirm(f"Move {kind} to Trash: {p}?"):
            return "Cancelled by the user. Nothing deleted."
        dest = _trash(p)
        return f"Moved to Trash: {dest.name}"

    reg.add("list_dir", "List the contents of a folder.",
            {"path": {"type": "string", "description": "Folder path"}},
            ["path"], list_dir)
    reg.add("search_files", "Find files or folders by name keywords. Typos are tolerated. Use before guessing a path.",
            {"query": {"type": "string", "description": "Keywords from the name, e.g. 'resume pdf'"},
             "folder": {"type": "string", "description": "Optional folder to search in"}},
            ["query"], search_files)
    reg.add("create_folder", "Create a folder (and parents) in an approved project folder.",
            {"path": {"type": "string", "description": "Folder path. Relative paths go in the default project folder"}},
            ["path"], create_folder)
    reg.add("create_file", "Create or overwrite a text file with the given content.",
            {"path": {"type": "string", "description": "File path. Relative paths go in the default project folder"},
             "content": {"type": "string", "description": "Full file content"}},
            ["path", "content"], create_file)
    reg.add("move_path", "Move or rename a file or folder inside approved project folders.",
            {"source": {"type": "string", "description": "Current path"},
             "destination": {"type": "string", "description": "New path or target folder"}},
            ["source", "destination"], move_path)
    reg.add("delete_path", "Move a file or folder to the Trash. Asks the user to confirm.",
            {"path": {"type": "string", "description": "Path to delete"}},
            ["path"], delete_path)
