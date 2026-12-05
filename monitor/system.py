"""Live system numbers for the UI: memory, swap, load, battery, heat."""

import os
import re
import subprocess


def _run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def snapshot() -> dict:
    out: dict = {}
    total = _run(["sysctl", "-n", "hw.memsize"]).strip()
    out["memory_total_gb"] = round(int(total) / 1024**3, 1) if total.isdigit() else None

    pressure = _run(["memory_pressure"])
    m = re.search(r"free percentage:\s*(\d+)%", pressure)
    out["memory_free_pct"] = int(m.group(1)) if m else None

    swap = _run(["sysctl", "-n", "vm.swapusage"])
    m = re.search(r"used = ([\d.]+)M", swap)
    out["swap_used_gb"] = round(float(m.group(1)) / 1024, 1) if m else None

    try:
        out["load"] = round(os.getloadavg()[0], 2)
    except OSError:
        out["load"] = None
    out["cores"] = os.cpu_count()

    batt = _run(["pmset", "-g", "batt"])
    m = re.search(r"(\d+)%", batt)
    out["battery_pct"] = int(m.group(1)) if m else None
    out["charging"] = "AC Power" in batt

    therm = _run(["pmset", "-g", "therm"])
    m = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", therm)
    out["cpu_speed_limit"] = int(m.group(1)) if m else 100
    return out
