"""Read local documents: text, code, CSV, PDF, DOCX. No cloud, no heavy dependencies."""

import re
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

from tools.registry import ToolError

CHUNK = 5000
MAX_FILE_BYTES = 20 * 1024 * 1024
TEXT_SUFFIXES = {
    ".txt", ".md", ".py", ".c", ".h", ".cpp", ".js", ".ts", ".css", ".html", ".json",
    ".yaml", ".yml", ".csv", ".tsv", ".log", ".sh", ".xml", ".ini", ".toml", ".java",
}
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def read_docx(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml")
    root = ET.fromstring(xml)
    paragraphs = []
    for p in root.iter(f"{_W}p"):
        text = "".join(t.text or "" for t in p.iter(f"{_W}t"))
        if text.strip():
            paragraphs.append(text)
    return "\n".join(paragraphs)


def read_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as e:
        raise ToolError("pypdf is not installed. Run: pip install -r requirements.txt") from e
    reader = PdfReader(str(path))
    pages = []
    for i, page in enumerate(reader.pages, 1):
        pages.append(f"[page {i}]\n{page.extract_text() or ''}")
    return "\n".join(pages)


def extract_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return read_pdf(path)
    if suffix == ".docx":
        return read_docx(path)
    if suffix in TEXT_SUFFIXES or suffix == "":
        return path.read_text(encoding="utf-8", errors="replace")
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        raise ToolError(f"Unsupported file type: {suffix}") from e


def register(reg, policy, confirm) -> None:
    def read_file(path: str, offset: int = 0) -> str:
        p = policy.check_read(path)
        if not p.is_file():
            raise ToolError(f"{p} is not a file.")
        if p.stat().st_size > MAX_FILE_BYTES:
            raise ToolError("File is larger than 20 MB.")
        text = re.sub(r"\n{3,}", "\n\n", extract_text(p))
        try:
            offset = max(0, int(offset))
        except (TypeError, ValueError):
            offset = 0
        piece = text[offset: offset + CHUNK]
        end = offset + len(piece)
        footer = f"\n[characters {offset}-{end} of {len(text)}]"
        if end < len(text):
            footer += f" Call read_file again with offset={end} for more."
        return (piece or "(empty)") + footer

    reg.add("read_file", "Read a document: txt, md, code, csv, pdf or docx. Returns up to 5000 characters per call.",
            {"path": {"type": "string", "description": "File path"},
             "offset": {"type": "integer", "description": "Start character, default 0"}},
            ["path"], read_file)
