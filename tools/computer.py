"""Computer and browser control: typing, keys, mouse, volume, media, and the page inside Chrome or Safari.

Needs these macOS permissions for the app that runs Python (Terminal, iTerm or ORION.app):
  System Settings > Privacy & Security > Accessibility        (typing, keys, mouse)
  System Settings > Privacy & Security > Screen Recording     (screenshots)
For page control in Chrome turn on: View > Developer > Allow JavaScript from Apple Events. Chrome keeps it per profile, so do it in each profile.
Page typing, clicking and reading are in tools/browser.py (profile aware). Video control stays here.
For Safari: Settings > Advanced > Show features for web developers, then Develop > Developer Settings >
Allow JavaScript from Apple Events.
"""

import json
import subprocess
import time
from datetime import datetime

from tools.registry import ToolError

KEY_CODES = {
    "return": 36, "enter": 36, "tab": 48, "space": 49, "delete": 51, "backspace": 51, "escape": 53, "esc": 53,
    "left": 123, "right": 124, "down": 125, "up": 126, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f11": 103, "f12": 111,
}
MODIFIERS = {"command": "command down", "cmd": "command down", "shift": "shift down",
             "option": "option down", "alt": "option down", "control": "control down", "ctrl": "control down"}
# Key combos that can destroy work. They always ask the user first.
RISKY = [{"command", "q"}, {"command", "delete"}, {"command", "shift", "delete"},
         {"command", "option", "escape"}, {"control", "command", "q"}]

CHROME_JS = '''
on run argv
  tell application "Google Chrome" to return execute (active tab of front window) javascript (item 1 of argv)
end run
'''
SAFARI_JS = '''
on run argv
  tell application "Safari" to return do JavaScript (item 1 of argv) in (current tab of front window)
end run
'''

VIDEO_JS = {
    "play": "v.play()",
    "pause": "v.pause()",
    "toggle": "(v.paused ? v.play() : v.pause())",
    "mute": "v.muted = true",
    "unmute": "v.muted = false",
    "forward10": "v.currentTime += 10",
    "back10": "v.currentTime -= 10",
    "restart": "v.currentTime = 0",
    "fullscreen": "(document.fullscreenElement ? document.exitFullscreen() : v.requestFullscreen())",
}


def _osascript(script: str, args: list[str], timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(["osascript", "-", *args], input=script, capture_output=True, text=True, timeout=timeout)


def _check(r: subprocess.CompletedProcess, what: str) -> str:
    if r.returncode != 0:
        err = r.stderr.strip()[:300]
        if "not allowed" in err or "assistive" in err.lower() or "1002" in err:
            raise ToolError(f"{what} blocked. Allow this app in System Settings > Privacy & Security > Accessibility. {err}")
        raise ToolError(f"{what} failed. {err}")
    return r.stdout.strip()


def _set_clipboard(text: str) -> None:
    subprocess.run(["pbcopy"], input=text, text=True, timeout=5)


def _get_clipboard() -> str:
    return subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=5).stdout


def _keystroke(key: str, mods: list[str]) -> None:
    clause = ""
    if mods:
        clause = " using {" + ", ".join(MODIFIERS[m] for m in mods) + "}"
    if len(key) == 1:
        script = f'on run argv\n tell application "System Events" to keystroke (item 1 of argv){clause}\nend run'
        _check(_osascript(script, [key]), "Key press")
    elif key in KEY_CODES:
        script = f'tell application "System Events" to key code {KEY_CODES[key]}{clause}'
        _check(_osascript(script, []), "Key press")
    else:
        raise ToolError(f"Unknown key '{key}'. Use a single character or: {', '.join(sorted(KEY_CODES))}")


def _parse_mods(text: str) -> list[str]:
    mods = [m.strip().lower() for m in (text or "").replace("+", ",").split(",") if m.strip()]
    bad = [m for m in mods if m not in MODIFIERS]
    if bad:
        raise ToolError(f"Unknown modifier(s): {', '.join(bad)}. Use command, shift, option, control.")
    return mods


def _pyautogui():
    try:
        import pyautogui
    except ImportError as e:
        raise ToolError("Mouse control needs pyautogui. Run: pip install pyautogui") from e
    pyautogui.FAILSAFE = True  # slam the mouse into a screen corner to abort
    pyautogui.PAUSE = 0.15
    return pyautogui


def run_page_js(js: str, browser: str = "chrome") -> str:
    """Runs JavaScript in the front tab of Chrome or Safari and returns the result text."""
    safari = (browser or "").strip().lower() == "safari"
    r = _osascript(SAFARI_JS if safari else CHROME_JS, [js], timeout=20)
    if r.returncode != 0:
        err = r.stderr.strip()[:300]
        if "JavaScript" in err or "Apple Events" in err:
            raise ToolError(
                "The browser refused page control. In Chrome, with the right profile window in front: View > Developer > "
                f"Allow JavaScript from Apple Events (Chrome keeps it per profile). {err}")
        raise ToolError(f"Could not control the browser. Is it open with a page loaded? {err}")
    return r.stdout.strip()


def video_js(action: str) -> str:
    action = (action or "").strip().lower()
    if action.startswith("speed"):
        try:
            rate = float(action.split(":", 1)[1])
        except (IndexError, ValueError) as e:
            raise ToolError("Use speed:1.5 for example.") from e
        if not 0.25 <= rate <= 4:
            raise ToolError("Speed must be between 0.25 and 4.")
        body = f"v.playbackRate = {rate}"
    elif action == "next":
        return ("(function(){var b=document.querySelector('.ytp-next-button');"
                "if(!b){return 'NO_NEXT'};b.click();return 'OK'})()")
    elif action == "skip_ad":
        return ("(function(){var b=document.querySelector('.ytp-skip-ad-button,.ytp-ad-skip-button,.ytp-ad-skip-button-modern');"
                "if(!b){return 'NO_AD'};b.click();return 'OK'})()")
    elif action in VIDEO_JS:
        body = VIDEO_JS[action]
    else:
        raise ToolError(f"Unknown video action. Use: {', '.join(sorted(VIDEO_JS))}, next, skip_ad, speed:1.5")
    return ("(function(){var v=document.querySelector('video');if(!v){return 'NO_VIDEO'};"
            f"var r=({body});if(r&&r.catch){{r.catch(function(){{}})}};"
            "return 'OK '+(v.paused?'paused':'playing')+' '+Math.round(v.currentTime)+'s'})()")


def type_js(text: str, selector: str) -> str:
    return (
        "(function(){var sel=" + json.dumps(selector or "") + ";var t=" + json.dumps(text) + ";var el=null;"
        "if(sel){el=document.querySelector(sel)}"
        "else{var a=document.activeElement;"
        "if(a&&(a.tagName=='INPUT'||a.tagName=='TEXTAREA'||a.isContentEditable)){el=a}"
        "else{el=document.querySelector('input[name=search_query],input[type=search],input[name=q],textarea,input[type=text],input:not([type])')}}"
        "if(!el){return 'NO_FIELD'};if(el.type=='password'){return 'PASSWORD_FIELD'};el.focus();"
        "if(el.isContentEditable){el.textContent=t}else{"
        "var proto=el.tagName=='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;"
        "Object.getOwnPropertyDescriptor(proto,'value').set.call(el,t)}"
        "el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new Event('change',{bubbles:true}));"
        "return 'OK '+el.tagName.toLowerCase()})()"
    )


def click_js(label: str) -> str:
    return (
        "(function(){var want=" + json.dumps(label.strip().lower()) + ";"
        "var els=Array.from(document.querySelectorAll('a,button,[role=button],[role=link],[role=tab],input[type=submit]'));"
        "function txt(e){return (e.innerText||e.value||e.getAttribute('aria-label')||e.title||'').trim().toLowerCase()}"
        "var hit=els.find(function(e){return txt(e)==want})||els.find(function(e){return txt(e).indexOf(want)>=0});"
        "if(!hit){return 'NOT_FOUND'};hit.scrollIntoView({block:'center'});hit.click();return 'OK '+txt(hit).slice(0,60)})()"
    )


def register(reg, policy, confirm) -> None:
    def type_text(text: str) -> str:
        if not text or len(text) > 2000:
            raise ToolError("Give between 1 and 2000 characters.")
        if text.isascii() and len(text) <= 120 and "\n" not in text:
            _check(_osascript('on run argv\n tell application "System Events" to keystroke (item 1 of argv)\nend run', [text]),
                   "Typing")
        else:
            old = _get_clipboard()
            _set_clipboard(text)
            time.sleep(0.1)
            _keystroke("v", ["command"])
            time.sleep(0.4)
            _set_clipboard(old)
        return f"Typed {len(text)} characters into the focused field."

    def press_key(key: str, modifiers: str = "") -> str:
        key = (key or "").strip().lower()
        mods = _parse_mods(modifiers)
        if {key, *mods} in RISKY or any(r <= {key, *mods} for r in RISKY):
            if not confirm(f"Press {'+'.join(mods + [key])}? This can close apps or delete things."):
                return "Cancelled by the user."
        _keystroke(key, mods)
        return f"Pressed {'+'.join(mods + [key])}."

    def click(x: int, y: int, double: bool = False) -> str:
        pg = _pyautogui()
        w, h = pg.size()
        x, y = int(x), int(y)
        if not (0 <= x < w and 0 <= y < h):
            raise ToolError(f"Point is off screen. The screen is {w}x{h}.")
        pg.click(x, y, clicks=2 if double else 1)
        return f"Clicked at {x},{y}."

    def scroll(direction: str = "down", amount: int = 5) -> str:
        pg = _pyautogui()
        amount = max(1, min(int(amount), 30))
        pg.scroll(amount * (-100 if direction.lower() != "up" else 100))
        return f"Scrolled {direction.lower() or 'down'}."

    def screenshot() -> str:
        path = policy.workspace / f"screenshot-{datetime.now():%Y%m%d-%H%M%S}.png"
        r = subprocess.run(["screencapture", "-x", str(path)], capture_output=True, text=True, timeout=15)
        if r.returncode != 0 or not path.exists():
            raise ToolError("Screenshot failed. Allow Screen Recording for this app in System Settings > Privacy & Security.")
        return f"Saved screenshot to {path}."

    def set_volume(level: int = -1, mute: str = "") -> str:
        if mute in ("on", "off"):
            _check(_osascript(f"set volume output muted {'true' if mute == 'on' else 'false'}", []), "Volume")
            return f"Mute {mute}."
        level = int(level)
        if not 0 <= level <= 100:
            raise ToolError("Volume must be 0 to 100.")
        _check(_osascript(f"set volume output volume {level}", []), "Volume")
        return f"Volume set to {level}."

    def music_control(action: str) -> str:
        verbs = {"play": "play", "pause": "pause", "toggle": "playpause", "next": "next track", "previous": "previous track"}
        verb = verbs.get((action or "").strip().lower())
        if not verb:
            raise ToolError("Use play, pause, toggle, next or previous.")
        out = _check(_osascript(f'tell application "Music" to {verb}', []), "Music control")
        return f"Music: {action}. {out}".strip()

    def browser_video(action: str, browser: str = "chrome") -> str:
        out = run_page_js(video_js(action), browser)
        if out == "NO_VIDEO":
            return "No video on this page. Open one first, for example with play_youtube."
        if out in ("NO_NEXT", "NO_AD"):
            return {"NO_NEXT": "There is no next button on this page.", "NO_AD": "No ad to skip right now."}[out]
        return f"Video {action}: {out}"




    def browser_action(action: str) -> str:
        acts = {
            "new_tab": ("t", ["command"]), "close_tab": ("w", ["command"]), "reload": ("r", ["command"]),
            "back": ("[", ["command"]), "forward": ("]", ["command"]), "next_tab": ("tab", ["control"]),
            "previous_tab": ("tab", ["control", "shift"]), "address_bar": ("l", ["command"]),
            "find": ("f", ["command"]), "zoom_in": ("=", ["command"]), "zoom_out": ("-", ["command"]),
            "new_window": ("n", ["command"]), "private_window": ("n", ["command", "shift"]),
        }
        a = (action or "").strip().lower()
        if a not in acts:
            raise ToolError(f"Unknown action. Use: {', '.join(sorted(acts))}")
        if a == "close_tab" and not confirm("Close the current browser tab?"):
            return "Cancelled by the user."
        _keystroke(*acts[a])
        return f"Browser: {a}."

    reg.add("type_text", "Type text into whatever field or app is focused right now (any app, not only the browser).",
            {"text": {"type": "string", "description": "Text to type"}}, ["text"], type_text)
    reg.add("press_key", "Press a key or shortcut in the front app, e.g. key=return, or key=t with modifiers=command.",
            {"key": {"type": "string", "description": "One character, or return, tab, space, escape, delete, left, right, up, down, f5"},
             "modifiers": {"type": "string", "description": "Comma list: command, shift, option, control"}},
            ["key"], press_key)
    reg.add("click", "Click the mouse at screen coordinates. Use only when you know exact coordinates.",
            {"x": {"type": "integer", "description": "Pixels from left"}, "y": {"type": "integer", "description": "Pixels from top"},
             "double": {"type": "boolean", "description": "Double click"}}, ["x", "y"], click)
    reg.add("scroll", "Scroll the page or window under the mouse.",
            {"direction": {"type": "string", "description": "up or down"}, "amount": {"type": "integer", "description": "1 to 30"}},
            [], scroll)
    reg.add("screenshot", "Take a screenshot of the whole screen and save it in the project folder.", {}, [], screenshot)
    reg.add("set_volume", "Set the Mac volume 0-100, or mute and unmute.",
            {"level": {"type": "integer", "description": "0 to 100"}, "mute": {"type": "string", "description": "on or off"}},
            [], set_volume)
    reg.add("music_control", "Control the Music app: play, pause, toggle, next, previous.",
            {"action": {"type": "string", "description": "play, pause, toggle, next, previous"}}, ["action"], music_control)
    reg.add("browser_video", "Control the video in the browser's front tab (YouTube etc): play, pause, toggle, mute, unmute, "
            "forward10, back10, restart, fullscreen, next, skip_ad, speed:1.5.",
            {"action": {"type": "string", "description": "play, pause, toggle, mute, unmute, forward10, back10, restart, fullscreen, next, skip_ad, speed:1.5"},
             "browser": {"type": "string", "description": "chrome (default) or safari"}}, ["action"], browser_video)
    reg.add("browser_action", "Browser shortcuts: new_tab, close_tab, reload, back, forward, next_tab, previous_tab, address_bar, "
            "find, zoom_in, zoom_out, new_window, private_window.",
            {"action": {"type": "string", "description": "One of the listed actions"}}, ["action"], browser_action)
