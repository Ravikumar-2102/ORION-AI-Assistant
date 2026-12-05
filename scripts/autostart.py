"""Start the O.R.I.O.N. server automatically when you log in.
Install:  python scripts/autostart.py install
Remove:   python scripts/autostart.py remove
The server runs in the background. Open ORION.app to see the interface."""

import os
import plistlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LABEL = "local.orion.assistant"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def main() -> None:
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    domain = f"gui/{os.getuid()}"
    if action == "install":
        py = ROOT / ".venv" / "bin" / "python"
        if not py.exists():
            print(f"Cannot find {py}.")
            sys.exit(1)
        (ROOT / "data").mkdir(exist_ok=True)
        plist = {
            "Label": LABEL,
            "ProgramArguments": [str(py), str(ROOT / "ui" / "server.py"), "--no-open"],
            "WorkingDirectory": str(ROOT),
            "RunAtLoad": True,
            "KeepAlive": False,
            "StandardOutPath": str(ROOT / "data" / "server.log"),
            "StandardErrorPath": str(ROOT / "data" / "server.log"),
        }
        PLIST.parent.mkdir(parents=True, exist_ok=True)
        with open(PLIST, "wb") as f:
            plistlib.dump(plist, f)
        subprocess.run(["launchctl", "bootout", domain, str(PLIST)], capture_output=True)
        r = subprocess.run(["launchctl", "bootstrap", domain, str(PLIST)], capture_output=True, text=True)
        print("Installed. The server starts at every login." if r.returncode == 0 else f"Installed file, but launchctl said: {r.stderr.strip()}")
    elif action == "remove":
        subprocess.run(["launchctl", "bootout", domain, str(PLIST)], capture_output=True)
        PLIST.unlink(missing_ok=True)
        print("Removed.")
    else:
        print("Usage: python scripts/autostart.py install|remove")


if __name__ == "__main__":
    main()
