"""O.R.I.O.N. app. Local server + 3D interface. Run: python main.py  (or python ui/server.py)

Binds to 127.0.0.1 only. Every request needs a secret token that only the page itself receives.
"""

import argparse
import json
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from core.agent import Agent  # noqa: E402
from core.llm import LLM, OllamaError  # noqa: E402
from core.toolloop import run_turn  # noqa: E402
from memory.extractor import extract_memories  # noqa: E402
from memory.store import Store  # noqa: E402
from memory.vectors import VectorMemory  # noqa: E402
from monitor.system import snapshot  # noqa: E402
from permissions.policy import Policy  # noqa: E402
from tools import apps, browser, computer, docs, files, power, project, system  # noqa: E402
from tools.registry import Registry  # noqa: E402

STATIC = Path(__file__).resolve().parent / "static"
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css", ".txt": "text/plain"}


class ClientGone(Exception):
    pass


class App:
    """Shared state for the running app."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.llm = LLM(cfg["model"])
        self.token = secrets.token_urlsafe(24)
        self.ctx = threading.local()
        self.pending: dict[str, list] = {}
        self.busy = threading.Lock()
        self.mic = threading.Lock()
        self.session_id: int | None = None
        self.speak_replies = bool(cfg.get("voice", {}).get("speak_replies", False))
        self.wake_listener = None
        self.last_seen = time.time()

        pcfg = cfg.get("permissions", {})
        self.policy = Policy(pcfg)
        cfg["_workspace"] = str(self.policy.workspace)
        self.registry = Registry(ROOT / pcfg.get("log_path", "data/actions.log"))
        for module in (apps, files, docs, system, project, power, computer, browser):
            module.register(self.registry, self.policy, self.confirm)

        self.speaker = self.listener = None
        vcfg = cfg.get("voice", {})
        if vcfg.get("enabled", True):
            try:
                from voice.stt import Listener
                from voice.tts import Speaker

                self.speaker = Speaker(vcfg.get("tts_voice", ""), vcfg.get("tts_rate", 185), vcfg.get("tts_voices"))
                self.listener = Listener(vcfg)
            except ImportError:
                pass

    # ----- helpers -----
    def store(self) -> tuple[Store, VectorMemory]:
        m = self.cfg["memory"]
        store = Store(str(ROOT / m["db_path"]))
        return store, VectorMemory(store, self.llm, m["top_k"], m["min_score"])

    def current_session(self, store: Store) -> int:
        if self.session_id is None or not store.session_exists(self.session_id):
            self.session_id = store.new_session()
        return self.session_id

    def confirm(self, prompt: str) -> bool:
        emit = getattr(self.ctx, "emit", None)
        if emit is None:
            return False
        cid = secrets.token_hex(4)
        entry = [threading.Event(), False]
        self.pending[cid] = entry
        emit({"type": "confirm", "id": cid, "prompt": prompt})
        entry[0].wait(120)
        self.pending.pop(cid, None)
        return bool(entry[1]) if entry[0].is_set() else False

    def speaking(self) -> bool:
        return bool(self.speaker and self.speaker._q.unfinished_tasks)


class Handler(BaseHTTPRequestHandler):
    app: App
    port: int
    server_version = "ORION"

    def log_message(self, fmt, *args):  # quiet
        pass

    # ----- security -----
    def _host_ok(self) -> bool:
        return self.headers.get("Host", "") in (f"127.0.0.1:{self.port}", f"localhost:{self.port}")

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        return origin is None or origin in (f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}")

    def _authed(self) -> bool:
        ok = secrets.compare_digest(self.headers.get("X-Orion-Token", ""), self.app.token)
        if ok:
            self.app.last_seen = time.time()
        return ok

    # ----- responses -----
    def _json(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _sse_start(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def emit(self, obj):
        try:
            self.wfile.write(b"data: " + json.dumps(obj).encode() + b"\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError) as e:
            raise ClientGone() from e

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length", 0) or 0)
        if n > 200_000:
            return {}
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError:
            return {}

    # ----- GET -----
    def do_GET(self):
        if not self._host_ok():
            return self._json({"error": "bad host"}, 403)
        path = self.path.split("?")[0]
        if path == "/":
            html = (STATIC / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", self.app.token)
            data = html.encode()
            self.send_response(200)
            self.send_header("Content-Type", MIME[".html"])
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        if path.startswith("/static/"):
            name = path[len("/static/"):]
            target = (STATIC / name).resolve()
            if target.parent != STATIC.resolve() or not target.is_file():
                return self._json({"error": "not found"}, 404)
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", MIME.get(target.suffix, "application/octet-stream"))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if path in ("/api/state", "/api/system"):
            if not self._authed():
                return self._json({"error": "unauthorized"}, 401)
            return self._json(self._state() if path == "/api/state" else self._system())
        self._json({"error": "not found"}, 404)

    def _system(self) -> dict:
        info = snapshot()
        try:
            info["models"] = [{"name": m["name"], "gb": round(m.get("size", 0) / 1024**3, 1)} for m in self.app.llm.loaded_models()]
        except Exception:  # noqa: BLE001
            info["models"] = []
        info["speaking"] = self.app.speaking()
        return info

    def _state(self) -> dict:
        a = self.app
        store, _ = a.store()
        try:
            memories = store.list_memories()
        finally:
            store.close()
        return {
            "name": a.cfg["assistant_name"],
            "user": a.cfg.get("user_name", ""),
            "model": a.llm.model,
            "workspace": a.cfg["_workspace"],
            "mode": a.policy.mode,
            "voice": a.listener is not None,
            "speak_replies": a.speak_replies,
            "memories": memories,
            "ollama": a.llm.is_running(),
        }

    # ----- POST -----
    def do_POST(self):
        if not (self._host_ok() and self._origin_ok()):
            return self._json({"error": "forbidden"}, 403)
        if not self._authed():
            return self._json({"error": "unauthorized"}, 401)
        path = self.path.split("?")[0]
        body = self._body()
        routes = {
            "/api/chat": self._chat, "/api/task": self._task, "/api/listen": self._listen,
            "/api/wake": self._wake, "/api/confirm": self._confirm, "/api/stop": self._stop,
            "/api/memory": self._memory, "/api/settings": self._settings,
            "/api/new": self._new, "/api/unload": self._unload,
        }
        fn = routes.get(path)
        if not fn:
            return self._json({"error": "not found"}, 404)
        try:
            fn(body)
        except ClientGone:
            pass

    def _confirm(self, body):
        entry = self.app.pending.get(str(body.get("id", "")))
        if entry:
            entry[1] = bool(body.get("ok"))
            entry[0].set()
        self._json({"ok": True})

    def _stop(self, body):
        if self.app.speaker:
            self.app.speaker.stop()
        if self.app.wake_listener:
            self.app.wake_listener.stop()
        self._json({"ok": True})

    def _settings(self, body):
        if "speak_replies" in body:
            self.app.speak_replies = bool(body["speak_replies"])
        self._json({"ok": True, "speak_replies": self.app.speak_replies})

    def _new(self, body):
        store, _ = self.app.store()
        try:
            self.app.session_id = store.new_session()
        finally:
            store.close()
        self._json({"ok": True})

    def _unload(self, body):
        try:
            self.app.llm.unload()
            if self.app.listener:
                self.app.listener.unload()
        except Exception:  # noqa: BLE001
            pass
        self._json({"ok": True})

    def _memory(self, body):
        store, mem = self.app.store()
        try:
            action = body.get("action")
            text = str(body.get("text", "")).strip()[:300]
            if action == "add" and text:
                mem_id, created = mem.add(str(body.get("kind", "fact")), text)
                return self._json({"ok": True, "id": mem_id, "created": created})
            if action == "edit" and text:
                return self._json({"ok": mem.edit(int(body.get("id", 0)), text)})
            if action == "delete":
                return self._json({"ok": store.delete_memory(int(body.get("id", 0)))})
            self._json({"error": "bad request"}, 400)
        except OllamaError as e:
            self._json({"error": str(e)}, 500)
        finally:
            store.close()

    # ----- streaming actions -----
    def _guard(self, fn):
        if not self.app.busy.acquire(blocking=False):
            return self._json({"error": "The assistant is busy."}, 409)
        try:
            self._sse_start()
            self.app.ctx.emit = self.emit
            fn()
        except ClientGone:
            pass
        except OllamaError as e:
            try:
                self.emit({"type": "error", "message": str(e)})
            except ClientGone:
                pass
        finally:
            self.app.ctx.emit = None
            self.app.busy.release()

    def _chat(self, body):
        text = str(body.get("text", "")).strip()
        if not text:
            return self._json({"error": "empty"}, 400)
        speak = bool(body.get("speak")) or self.app.speak_replies
        self._guard(lambda: self._do_chat(text, speak))

    def _do_chat(self, text: str, speak: bool):
        from main import build_messages  # shared prompt builder

        a = self.app
        store, mem = a.store()
        speaker = a.speaker if speak else None
        try:
            sid = a.current_session(store)
            store.add_message(sid, "user", text)
            try:
                memories = mem.context(text)
            except OllamaError:
                memories = []
            messages = build_messages(a.cfg, store, sid, memories)
            shown: list[str] = []
            start = time.time()

            def on_chunk(c):
                shown.append(c)
                if speaker:
                    speaker.feed(c)
                self.emit({"type": "token", "text": c})

            def on_tool(name, args, result):
                if speaker:
                    speaker.flush()
                self.emit({"type": "tool", "name": name, "args": {k: str(v)[:80] for k, v in args.items()}, "result": result[:300]})

            try:
                run_turn(a.llm, a.registry, messages, on_chunk, on_tool, a.cfg.get("agent", {}).get("max_rounds", 4))
            finally:
                if speaker:
                    speaker.flush()
            answer = "".join(shown).strip()
            if answer:
                store.add_message(sid, "assistant", answer)
            self.emit({"type": "done", "seconds": round(time.time() - start, 1)})
            if a.cfg["memory"].get("auto_extract", True) and answer:
                try:
                    items = extract_memories(a.llm, text)
                    if items:
                        self.emit({"type": "suggest", "items": items})
                except OllamaError:
                    pass
        finally:
            store.close()

    def _task(self, body):
        goal = str(body.get("goal", "")).strip()
        if not goal:
            return self._json({"error": "empty"}, 400)
        self._guard(lambda: self._do_task(goal))

    def _do_task(self, goal: str):
        from main import memory_block

        a = self.app
        store, mem = a.store()
        try:
            try:
                notes = memory_block(mem.context(goal))
            except OllamaError:
                notes = ""

            def out(text="", end="\n"):
                self.emit({"type": "log", "text": str(text) + end})

            agent = Agent(a.llm, a.registry, a.cfg, notes, confirm=a.confirm, out=out)
            report = agent.run(goal)
            sid = a.current_session(store)
            store.add_message(sid, "user", f"/task {goal}")
            if report:
                store.add_message(sid, "assistant", report)
            self.emit({"type": "done", "report": report})
        finally:
            store.close()

    def _listen(self, body):
        a = self.app
        if not a.listener:
            return self._json({"error": "Voice is not available."}, 400)
        if not a.mic.acquire(blocking=False):
            return self._json({"error": "Microphone is in use."}, 409)
        try:
            self._sse_start()
            if a.speaker:
                a.speaker.stop()
            tick = {"n": 0}

            def on_level(v):
                tick["n"] += 1
                if tick["n"] % 2 == 0:
                    self.emit({"type": "level", "v": round(min(1.0, v * 12), 3)})

            a.listener.on_level = on_level
            try:
                text = a.listener.listen()
                self.emit({"type": "text", "text": text})
            except ClientGone:
                pass
            except Exception as e:  # noqa: BLE001
                try:
                    self.emit({"type": "error", "message": str(e)})
                except ClientGone:
                    pass
            finally:
                a.listener.on_level = None
        finally:
            a.mic.release()

    def _wake(self, body):
        from voice.wake import WakeListener

        a = self.app
        if not a.listener:
            return self._json({"error": "Voice is not available."}, 400)
        if not a.mic.acquire(blocking=False):
            return self._json({"error": "Microphone is in use."}, 409)
        try:
            self._sse_start()
            wl = WakeListener(a.listener, a.cfg.get("voice", {}).get("wake_words"))
            a.wake_listener = wl
            try:
                rest = wl.wait_for_wake(on_idle=lambda: self.emit({"type": "idle"}))
                if rest is not None:
                    self.emit({"type": "woke", "text": rest})
            except ClientGone:
                wl.stop()
            except Exception as e:  # noqa: BLE001
                try:
                    self.emit({"type": "error", "message": str(e)})
                except ClientGone:
                    pass
            finally:
                a.wake_listener = None
        finally:
            a.mic.release()


def open_window(url: str) -> None:
    chrome = Path("/Applications/Google Chrome.app")
    if chrome.exists():
        subprocess.Popen(["open", "-na", "Google Chrome", "--args", f"--app={url}"])
    else:
        webbrowser.open(url)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--open-app", action="store_true", help="open in a standalone Chrome app window and quit when it is closed")
    parser.add_argument("--idle-quit", type=int, default=150, help="seconds without the page before quitting (only with --open-app)")
    args = parser.parse_args()

    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    app = App(cfg)

    server = None
    for port in range(args.port, args.port + 10):
        try:
            Handler.app, Handler.port = app, port
            server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    if server is None:
        print("No free port found.")
        sys.exit(1)
    server.daemon_threads = True
    url = f"http://127.0.0.1:{port}/"
    print(f"O.R.I.O.N. app running at {url}  (Ctrl+C to quit)")
    if not args.no_open:
        threading.Timer(0.6, lambda: open_window(url) if args.open_app else webbrowser.open(url)).start()
    if args.open_app:
        def watchdog():
            while True:
                time.sleep(10)
                if not app.busy.locked() and time.time() - app.last_seen > args.idle_quit:
                    server.shutdown()
                    return

        app.last_seen = time.time() + 30
        threading.Thread(target=watchdog, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if app.speaker:
            app.speaker.stop()
        server.server_close()


if __name__ == "__main__":
    main()
