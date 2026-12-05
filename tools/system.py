"""System information and script running."""

import shutil
import subprocess
import sys

from tools.registry import ToolError


def _run(cmd: list[str]) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _memory() -> str:
    total = _run(["sysctl", "-n", "hw.memsize"])
    vm = _run(["vm_stat"])
    if not total or not vm:
        return "unavailable"
    total_gb = int(total) / 1024**3
    page = 16384
    pages = {}
    for line in vm.splitlines():
        if "page size of" in line:
            digits = "".join(c for c in line.split("page size of")[1] if c.isdigit())
            page = int(digits or page)
        elif ":" in line:
            key, val = line.split(":", 1)
            val = val.strip().rstrip(".")
            if val.isdigit():
                pages[key.strip()] = int(val)
    free = (pages.get("Pages free", 0) + pages.get("Pages inactive", 0) + pages.get("Pages speculative", 0)) * page / 1024**3
    return f"{total_gb:.0f} GB total, about {free:.1f} GB available"


def register(reg, policy, confirm) -> None:
    def system_info() -> str:
        disk = shutil.disk_usage("/")
        lines = [
            f"macOS {_run(['sw_vers', '-productVersion'])}",
            f"Chip: {_run(['sysctl', '-n', 'machdep.cpu.brand_string'])}",
            f"Memory: {_memory()}",
            f"Swap: {_run(['sysctl', '-n', 'vm.swapusage'])}",
            f"Disk: {disk.free / 1024**3:.0f} GB free of {disk.total / 1024**3:.0f} GB",
            f"Battery: {(_run(['pmset', '-g', 'batt']).splitlines() or ['unavailable'])[-1]}",
        ]
        return "\n".join(lines)

    def run_python(path: str) -> str:
        p = policy.check_write(path)
        if p.suffix.lower() != ".py" or not p.is_file():
            raise ToolError("Only existing .py files inside approved project folders can run.")
        if not confirm(f"Run Python script {p}? It runs with your user permissions."):
            return "Cancelled by the user."
        try:
            r = subprocess.run(
                [sys.executable, str(p)], capture_output=True, text=True,
                timeout=30, cwd=str(p.parent),
            )
        except subprocess.TimeoutExpired:
            return "ERROR: script ran longer than 30 seconds and was stopped."
        out = (r.stdout or "").strip()
        err = (r.stderr or "").strip()
        result = f"Exit code {r.returncode}."
        if out:
            result += f"\nOutput:\n{out[-1500:]}"
        if err:
            result += f"\nErrors:\n{err[-1500:]}"
        return result

    reg.add("system_info", "Show Mac version, chip, memory, swap, disk space and battery.", {}, [], system_info)
    reg.add("run_python", "Run a Python script from an approved project folder. Asks the user to confirm.",
            {"path": {"type": "string", "description": "Path to the .py file"}},
            ["path"], run_python)
