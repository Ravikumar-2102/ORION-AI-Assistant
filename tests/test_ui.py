"""Run: python tests/test_ui.py
Starts the app server with a fake model and checks security, chat streaming, permission prompts and memory."""

import http.client
import json
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ui"))

import server as ui  # noqa: E402


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")
    return ok


class FakeLLM:
    model = "fake"
    embed_model = "fake"

    def is_running(self): return True
    def loaded_models(self): return [{"name": "fake", "size": 1024**3}]
    def unload(self): pass
    def complete_json(self, system, user, max_tokens=200): return '{"memories":[{"kind":"fact","content":"User likes tea."}]}'
    def embed(self, texts):
        out = []
        for t in texts:
            v = [0.0] * 32
            for w in t.lower().split():
                v[sum(map(ord, w)) % 32] += 1
            out.append(v)
        return out

    def stream_chat_tools(self, messages, tools):
        last = messages[-1]
        if last["role"] == "tool":
            yield "content", "Finished."
            return
        if "delete" in last["content"]:
            yield "tool_calls", [{"function": {"name": "delete_path", "arguments": {"path": str(VICTIM)}}}]
            return
        for word in ("Hello ", "there."):
            yield "content", word


VICTIM = Path()


def main() -> int:
    global VICTIM
    tmp = Path(tempfile.mkdtemp())
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    cfg["memory"]["db_path"] = str(tmp / "t.db")
    cfg["permissions"] = {"mode": "standard", "read_dirs": [str(tmp)], "write_dirs": [str(tmp / "w")], "log_path": str(tmp / "a.log")}
    cfg["voice"] = {"enabled": False}
    app = ui.App(cfg)
    app.llm = FakeLLM()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), ui.Handler)
    port = srv.server_address[1]
    ui.Handler.app, ui.Handler.port = app, port
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    results = []

    def req(path, body=None, token=True, method=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Orion-Token"] = app.token
        r = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                   headers=headers, method=method or ("POST" if body is not None else "GET"))
        return urllib.request.urlopen(r, timeout=20)

    def sse(path, body, on_event=None):
        events = []
        with req(path, body) as resp:
            for raw in resp:
                line = raw.decode().strip()
                if line.startswith("data: "):
                    ev = json.loads(line[6:])
                    events.append(ev)
                    if on_event:
                        on_event(ev)
        return events

    html = urllib.request.urlopen(base + "/").read().decode()
    results.append(check("Page served with token", app.token in html and "__TOKEN__" not in html))
    results.append(check("Three.js served locally", len(urllib.request.urlopen(base + "/static/three.module.js").read()) > 100000))
    try:
        urllib.request.urlopen(base + "/static/../server.py")
        results.append(check("Path traversal blocked", False))
    except Exception:  # noqa: BLE001
        results.append(check("Path traversal blocked", True))

    try:
        req("/api/state", token=False)
        results.append(check("API needs token", False))
    except urllib.error.HTTPError as e:
        results.append(check("API needs token", e.code == 401))
    conn = http.client.HTTPConnection("127.0.0.1", port)
    conn.request("GET", "/api/state", headers={"Host": "evil.example", "X-Orion-Token": app.token})
    results.append(check("Bad Host header refused", conn.getresponse().status == 403))
    conn = http.client.HTTPConnection("127.0.0.1", port)
    conn.request("POST", "/api/chat", body="{}", headers={"Origin": "http://evil.example", "X-Orion-Token": app.token, "Content-Type": "application/json"})
    results.append(check("Foreign Origin refused", conn.getresponse().status == 403))

    state = json.load(req("/api/state"))
    results.append(check("State endpoint", state["name"] and state["mode"] == "standard"))
    results.append(check("System endpoint", "models" in json.load(req("/api/system"))))

    ev = sse("/api/chat", {"text": "hi"})
    text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
    results.append(check("Chat streams tokens", text == "Hello there.", repr(text)))
    results.append(check("Memory suggestion sent", any(e["type"] == "suggest" for e in ev)))

    (tmp / "w").mkdir(exist_ok=True)
    VICTIM = tmp / "w" / "victim.txt"
    VICTIM.write_text("x")

    def deny(e):
        if e["type"] == "confirm":
            req("/api/confirm", {"id": e["id"], "ok": False}).read()
    ev = sse("/api/chat", {"text": "please delete it"}, deny)
    results.append(check("Permission prompt shown", any(e["type"] == "confirm" for e in ev)))
    results.append(check("Deny keeps file", VICTIM.exists()))

    def allow(e):
        if e["type"] == "confirm":
            req("/api/confirm", {"id": e["id"], "ok": True}).read()
    sse("/api/chat", {"text": "please delete it"}, allow)
    results.append(check("Allow deletes file", not VICTIM.exists()))

    r = json.load(req("/api/memory", {"action": "add", "kind": "fact", "text": "User likes tea."}))
    results.append(check("Memory add", r.get("created") is True))
    mems = json.load(req("/api/state"))["memories"]
    results.append(check("Memory listed", len(mems) == 1))
    json.load(req("/api/memory", {"action": "delete", "id": mems[0]["id"]}))
    results.append(check("Memory delete", json.load(req("/api/state"))["memories"] == []))

    srv.shutdown()
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
