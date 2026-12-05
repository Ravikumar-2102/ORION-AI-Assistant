"""Creates ORION.app, a double-clickable app that opens the 3D interface in its own window.
Run once:  python scripts/make_app.py
Result:    ~/Applications/ORION.app  (drag it to the Dock)"""

import os
import plistlib
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = ROOT / ".venv" / "bin" / "python"
DEST = Path.home() / "Applications" / "ORION.app"
PORT = 8765


def main() -> None:
    if not PY.exists():
        print(f"Cannot find {PY}. Run this from the orion folder with the venv active.")
        sys.exit(1)
    macos = DEST / "Contents" / "MacOS"
    macos.mkdir(parents=True, exist_ok=True)

    launcher = f"""#!/bin/bash
URL="http://127.0.0.1:{PORT}/"
if curl -s -o /dev/null --max-time 1 "$URL"; then
  if [ -d "/Applications/Google Chrome.app" ]; then
    open -na "Google Chrome" --args --app="$URL"
  else
    open "$URL"
  fi
  exit 0
fi
cd "{ROOT}"
exec "{PY}" ui/server.py --open-app
"""
    exe = macos / "ORION"
    exe.write_text(launcher)
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    info = {
        "CFBundleName": "ORION",
        "CFBundleDisplayName": "O.R.I.O.N.",
        "CFBundleIdentifier": "local.orion.assistant",
        "CFBundleVersion": "1.0",
        "CFBundleExecutable": "ORION",
        "CFBundlePackageType": "APPL",
        "LSMinimumSystemVersion": "13.0",
        "NSMicrophoneUsageDescription": "O.R.I.O.N. listens to your voice commands. Audio stays on this Mac.",
        "NSAppleEventsUsageDescription": "O.R.I.O.N. controls apps like Mail and Music when you ask.",
    }
    with open(DEST / "Contents" / "Info.plist", "wb") as f:
        plistlib.dump(info, f)
    os.system(f'xattr -cr "{DEST}" 2>/dev/null')
    print(f"Created {DEST}")
    print("Open it from Finder, or drag it to the Dock.")


if __name__ == "__main__":
    main()
