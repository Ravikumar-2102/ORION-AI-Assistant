"""macOS app helpers: is an app installed, running, scriptable. Used by open_app, Mail and the browser tools.

Nothing here bypasses macOS privacy. When macOS blocks Apple events, the result says which app to allow and where.
"""

import os
import subprocess
import time
from pathlib import Path

APP_DIRS = ["/Applications", "/Applications/Utilities", "/System/Applications",
            "/System/Applications/Utilities", "~/Applications"]
AUTOMATION_PANE = "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation"
ACCESSIBILITY_PANE = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"


def run(cmd: list[str], timeout: int = 15, stdin: str | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=stdin)
    except subprocess.TimeoutExpired as e:
        return subprocess.CompletedProcess(cmd, 124, "", f"timed out after {timeout}s")
    except OSError as e:
        return subprocess.CompletedProcess(cmd, 127, "", str(e))


def installed(app: str) -> bool:
    return any((Path(d).expanduser() / f"{app}.app").exists() for d in APP_DIRS)


def is_running(app: str) -> bool:
    r = run(["pgrep", "-f", f"/{app}.app/Contents/MacOS/"], timeout=5)
    return r.returncode == 0 and bool(r.stdout.strip())


def wait_running(app: str, seconds: float = 8.0) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if is_running(app):
            return True
        time.sleep(0.4)
    return is_running(app)


def host_app() -> str:
    """Name of the app that runs this Python (Terminal, Code, iTerm2, ORION). Empty when unknown."""
    pid = os.getpid()
    for _ in range(8):
        r = run(["ps", "-o", "ppid=,comm=", "-p", str(pid)], timeout=5)
        line = r.stdout.strip()
        if not line:
            return ""
        ppid, _, comm = line.partition(" ")
        comm = comm.strip()
        if ".app/" in comm:
            return Path(comm.split(".app/")[0]).name
        try:
            pid = int(ppid)
        except ValueError:
            return ""
        if pid <= 1:
            return ""
    return ""


def probe_automation(app: str) -> str:
    """'ok', 'denied', 'not_running' or 'error: ...'. Sends one harmless Apple event."""
    r = run(["osascript", "-e", f'tell application "{app}" to get name'], timeout=25)
    if r.returncode == 0:
        return "ok"
    err = (r.stderr or "").lower()
    if "-1743" in err or "not authorized" in err or "not authorised" in err:
        return "denied"
    if "-600" in err or "isn't running" in err or "is not running" in err:
        return "not_running"
    return f"error: {(r.stderr or '').strip()[:200]}"


def permission_help(app: str) -> str:
    host = host_app() or "the app that runs Orion (Terminal, VS Code or ORION.app)"
    return (f"macOS blocked Apple events to {app}. Open System Settings > Privacy & Security > Automation, "
            f"find '{host}' and switch ON '{app}'. If it is not listed, run this once in Terminal: "
            f"tccutil reset AppleEvents, then ask again and click Allow.")


def open_automation_settings() -> None:
    run(["open", AUTOMATION_PANE], timeout=10)


def launch(app: str) -> tuple[bool, str]:
    r = run(["open", "-a", app], timeout=20)
    if r.returncode != 0:
        return False, (r.stderr or "").strip()[:200]
    return True, ""


def ensure_ready(app: str, need_script: bool = True) -> tuple[bool, str, str]:
    """Makes sure an app is installed, running and (if needed) scriptable.
    Returns (ok, status, message). status: ready, not_installed, launch_failed, denied, error."""
    if not installed(app):
        return False, "not_installed", f"{app} is not installed on this Mac."
    if not is_running(app):
        ok, err = launch(app)
        if not ok:
            return False, "launch_failed", f"Could not launch {app}. {err}"
        if not wait_running(app, 10):
            return False, "launch_failed", f"Launched {app}, but it is not running after 10 seconds."
    if not need_script:
        return True, "ready", f"{app} is running."
    state = "error: not tried"
    for _ in range(6):
        state = probe_automation(app)
        if state in ("ok", "denied"):
            break
        time.sleep(1.5)
    if state == "ok":
        return True, "ready", f"{app} is running and scriptable."
    if state == "denied":
        open_automation_settings()
        return False, "denied", permission_help(app)
    return False, "error", f"{app} is running but did not answer Apple events. {state}"
