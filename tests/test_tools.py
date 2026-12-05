"""Run: python tests/test_tools.py
Checks permissions, file tools, documents, app matching and real tool calling. Works offline."""

import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.llm import LLM  # noqa: E402
from core.toolloop import run_turn  # noqa: E402
from permissions.policy import Policy  # noqa: E402
from tools import apps, docs, files, system  # noqa: E402
from tools.registry import Registry  # noqa: E402

IS_MAC = sys.platform == "darwin"


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")
    return ok


def make_docx(path: Path, text: str) -> None:
    xml = (
        '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", xml)


def main() -> int:
    tmp = Path(tempfile.mkdtemp())
    read_dir, write_dir = tmp / "read", tmp / "write"
    read_dir.mkdir()
    (read_dir / "Resume_Suhaas.pdf").write_text("x")
    (read_dir / "notes.txt").write_text("hello notes")
    make_docx(read_dir / "report.docx", "Quarterly report text")

    policy = Policy({"read_dirs": [str(read_dir)], "write_dirs": [str(write_dir)]})
    answers = {"value": True}
    reg = Registry(tmp / "actions.log")
    for m in (apps, files, docs, system):
        m.register(reg, policy, lambda prompt: answers["value"])
    results = []

    r = reg.run("read_file", {"path": str(read_dir / "notes.txt")})
    results.append(check("Read text file", "hello notes" in r))
    r = reg.run("read_file", {"path": str(read_dir / "report.docx")})
    results.append(check("Read docx", "Quarterly report" in r))
    r = reg.run("read_file", {"path": "/etc/hosts"})
    results.append(check("Deny read outside folders", r.startswith("DENIED")))
    r = reg.run("create_file", {"path": str(read_dir / "x.txt"), "content": "no"})
    results.append(check("Deny write in read-only folder", r.startswith("DENIED")))
    r = reg.run("search_files", {"query": "resume pdff"})
    results.append(check("Search tolerates typos", "Resume_Suhaas.pdf" in r))

    reg.run("create_folder", {"path": "portfolio"})
    reg.run("create_file", {"path": "portfolio/index.html", "content": "<h1>Hi</h1>"})
    results.append(check("Create file (relative path)", (write_dir / "portfolio" / "index.html").exists()))

    reg.run("move_path", {"source": "portfolio/index.html", "destination": "portfolio/home.html"})
    results.append(check("Rename file", (write_dir / "portfolio" / "home.html").exists()))

    answers["value"] = False
    r = reg.run("delete_path", {"path": "portfolio/home.html"})
    results.append(check("Delete cancelled keeps file", (write_dir / "portfolio" / "home.html").exists()))
    answers["value"] = True
    reg.run("delete_path", {"path": "portfolio/home.html"})
    results.append(check("Delete after confirm", not (write_dir / "portfolio" / "home.html").exists()))

    r = reg.run("delete_path", {"path": str(write_dir)})
    results.append(check("Root folder protected", "ERROR" in r or "DENIED" in r))

    app, cands = apps.find_app("vs cod", ["Visual Studio Code", "Safari", "Google Chrome"])
    results.append(check("App typo match", app == "Visual Studio Code", f"{app}"))
    app, cands = apps.find_app("chrom", ["Visual Studio Code", "Safari", "Google Chrome"])
    results.append(check("App partial match", app == "Google Chrome", f"{app}"))

    profiles = {"Default": "Venkata Suhaas", "Profile 1": "College", "Profile 2": "Work"}
    folder, _ = apps.find_profile("venkata suhaas", profiles)
    results.append(check("Chrome profile match", folder == "Default", f"{folder}"))
    folder, _ = apps.find_profile("venkta suhas", profiles)
    results.append(check("Chrome profile typo", folder == "Default", f"{folder}"))
    folder, cands = apps.find_profile("xyz", profiles)
    results.append(check("Unknown profile asks", folder is None and len(cands) > 0))
    url = apps.build_search_url("python tutorials & tips", "yt")
    results.append(check("Search URL encoded", url == "https://www.youtube.com/results?search_query=python+tutorials+%26+tips", url))

    if IS_MAC:
        r = reg.run("system_info", {})
        results.append(check("System info", "Memory" in r))
        print("       " + r.replace("\n", "\n       "))

        with open(ROOT / "config.yaml", encoding="utf-8") as f:
            cfg = yaml.safe_load(f)
        llm = LLM(cfg["model"])
        calls = []
        run_turn(
            llm, reg,
            [{"role": "user", "content": "How much memory and disk space does my Mac have free?"}],
            on_chunk=lambda c: None,
            on_tool=lambda n, a, res: calls.append(n),
        )
        results.append(check("Model calls a tool", "system_info" in calls, str(calls)))

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
