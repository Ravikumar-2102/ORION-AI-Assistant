"""O.R.I.O.N. V5.1 — local assistant: chat, memory, voice, Mac and browser control, task agent.

python main.py          opens the O.R.I.O.N. app window (chat, voice, everything)
python main.py --cli    old terminal mode
python main.py --no-open  start the app without opening a window
"""

import sys
import time
from pathlib import Path

import yaml

from core.agent import Agent
from core.llm import LLM, OllamaError
from core.toolloop import run_turn
from memory.extractor import extract_memories
from memory.store import Store 
from memory.vectors import VectorMemory
from permissions.policy import Policy
from tools import apps, browser, computer, docs, files, power, project, system
from tools.registry import Registry

VOICE_OK = True
VOICE_ERR = ""
try:
    from voice.stt import Listener, VoiceError
    from voice.tts import Speaker
except ImportError as _e:
    VOICE_OK = False
    VOICE_ERR = str(_e)

ROOT = Path(__file__).parent
HELP = """Chat:
  /new            start a new session
  /sessions       list recent sessions
  /resume N       continue session N
  /search TEXT    keyword search in past conversations
Memory:
  /remember TEXT  save a memory
  /memories       list memories
  /edit N TEXT    change memory N
  /forget N       delete memory N
  /recall TEXT    show closest memories with scores
Voice:
  (empty Enter)   speak one message
  /talk           hands-free mode. Say "stop listening" to leave
  /voice on|off   speak every reply, also for typed messages
  Ctrl+C          stop speaking
Tools:
  /tools          list tools the assistant can use
  /actions        show the last 10 tool actions
Browser:
  /browser            show the saved Chrome profile mapping
  /browser setup      find the Chrome folders again and save them
  /browser default personal|college|none   profile used when you name none
Tasks:
  /task GOAL      plan and run a multi-step task
  /wake           listen for the wake word "Orion"
  /reindex        re-embed memories after changing the embedding model
System:
  /mem            show loaded models and RAM used
  /unload         free model memory now
  /exit           quit
"""


def load_config() -> dict:
    with open(ROOT / "config.yaml", "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def confirm(prompt: str) -> bool:
    try:
        return input(f"\n  [confirm] {prompt} (y/n) ").strip().lower() == "y"
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def memory_block(memories: list[dict]) -> str:
    if not memories:
        return ""
    lines = "\n".join(f"- {m['content']}" for m in memories)
    return f"\n\nNotes about the user:\n{lines}"


def build_messages(cfg: dict, store: Store, session_id: int, memories: list[dict]) -> list[dict]:
    history = store.recent_messages(session_id, cfg["memory"]["history_turns"] * 2)
    system_text = (
        cfg["system_prompt"]
        + f"\nDefault project folder: {cfg['_workspace']}"
        + memory_block(memories)
    )
    return [{"role": "system", "content": system_text}] + history


def show_memory(llm: LLM) -> None:
    models = llm.loaded_models()
    if not models:
        print("No model loaded.")
        return
    for m in models:
        gb = m.get("size", 0) / 1024**3
        print(f"{m['name']}: {gb:.1f} GB")


def preflight(llm: LLM) -> bool:
    if not llm.is_running():
        print("Ollama is not running. Open the Ollama app or run: ollama serve")
        return False
    if not llm.model_installed():
        print(f"Model '{llm.model}' not installed. Run: ollama pull {llm.model}")
        return False
    if not llm.embed_installed():
        print(f"Embedding model missing. Run: ollama pull {llm.embed_model}")
        return False
    return True


def offer_memories(llm: LLM, mem: VectorMemory, text: str) -> None:
    try:
        candidates = extract_memories(llm, text)
    except OllamaError:
        return
    for c in candidates:
        try:
            ok = input(f"Save memory [{c['kind']}]: {c['content']} (y/n) ").strip().lower() == "y"
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not ok:
            continue
        try:
            mem_id, created = mem.add(c["kind"], c["content"])
        except OllamaError as e:
            print(f"[error] {e}")
            return
        print(f"Saved #{mem_id}." if created else f"Already known (#{mem_id}).")


def wait_for_speech(speaker) -> None:
    try:
        speaker.wait()
    except KeyboardInterrupt:
        speaker.stop()
        print("[speech stopped]")


def fmt_args(args: dict) -> str:
    parts = []
    for k, v in args.items():
        v = str(v).replace("\n", " ")
        parts.append(f"{k}={v[:60]!r}")
    return ", ".join(parts)


def chat_turn(cfg, llm, store, mem, registry, session_id, text, speaker=None, extract=True) -> None:
    store.add_message(session_id, "user", text)
    try:
        memories = mem.context(text)
    except OllamaError as e:
        print(f"[memory unavailable] {e}")
        memories = []
    messages = build_messages(cfg, store, session_id, memories)
    print(f"\n{cfg['assistant_name']}: ", end="", flush=True)
    start = time.time()
    shown: list[str] = []

    def on_chunk(chunk: str) -> None:
        print(chunk, end="", flush=True)
        shown.append(chunk)
        if speaker:
            speaker.feed(chunk)

    def on_tool(name: str, args: dict, result: str) -> None:
        first = result.splitlines()[0] if result else ""
        print(f"\n  [tool] {name}({fmt_args(args)})\n  -> {first[:160]}", flush=True)
        if speaker:
            speaker.flush()

    try:
        run_turn(llm, registry, messages, on_chunk, on_tool, cfg.get("agent", {}).get("max_rounds", 4))
    except OllamaError as e:
        print(f"\n[error] {e}")
        if speaker:
            speaker.stop()
    except KeyboardInterrupt:
        print("\n[interrupted]")
        registry.cancel_task()
        if speaker:
            speaker.stop()
    if speaker:
        speaker.flush()
    answer = "".join(shown).strip()
    if answer:
        store.add_message(session_id, "assistant", answer)
    print(f"\n({time.time() - start:.1f}s)\n")
    if speaker:
        wait_for_speech(speaker)
    if extract and cfg["memory"].get("auto_extract", True) and answer:
        offer_memories(llm, mem, text)


# ---------- voice ----------
def voice_input(listener, speaker) -> str:
    speaker.stop()
    print("Listening... speak now.", flush=True)
    try:
        text = listener.listen()
    except VoiceError as e:
        print(f"[voice error] {e}")
        return ""
    if text:
        print(f"You (voice): {text}")
    else:
        print("Heard nothing.")
    return text


def talk_loop(cfg, llm, store, mem, registry, session_id, listener, speaker) -> None:
    print('Hands-free mode. Say "stop listening" or press Ctrl+C to leave.')
    misses = 0
    while True:
        try:
            text = voice_input(listener, speaker)
        except KeyboardInterrupt:
            print()
            break
        if not text:
            misses += 1
            if misses >= 3:
                print("Nothing heard. Leaving hands-free mode.")
                break
            continue
        misses = 0
        if text.lower().strip(" .!?,") in {"stop listening", "exit voice mode"}:
            print("Hands-free mode off.")
            break
        try:
            chat_turn(cfg, llm, store, mem, registry, session_id, text, speaker, extract=False)
        except KeyboardInterrupt:
            speaker.stop()
            print()
            break


# ---------- memory commands ----------
def cmd_memories(store: Store) -> None:
    rows = store.list_memories()
    if not rows:
        print("No memories saved.")
        return
    for r in rows:
        print(f"  #{r['id']} [{r['kind']}] {r['content']}")


def cmd_remember(mem: VectorMemory, text: str) -> None:
    if not text:
        print("Usage: /remember TEXT")
        return
    mem_id, created = mem.add("fact", text)
    print(f"Saved #{mem_id}." if created else f"Already known (#{mem_id}).")


def cmd_edit(store: Store, mem: VectorMemory, arg: str) -> None:
    parts = arg.split(maxsplit=1)
    if len(parts) != 2 or not parts[0].isdigit():
        print("Usage: /edit N NEW TEXT")
        return
    if mem.edit(int(parts[0]), parts[1]):
        print(f"Updated #{parts[0]}.")
    else:
        print("No such memory.")


def cmd_forget(store: Store, arg: str) -> None:
    if not arg.isdigit():
        print("Usage: /forget N")
        return
    m = store.get_memory(int(arg))
    if not m:
        print("No such memory.")
        return
    try:
        ok = input(f"Delete #{m['id']}: {m['content']} (y/n) ").strip().lower() == "y"
    except (EOFError, KeyboardInterrupt):
        print()
        return
    if ok:
        store.delete_memory(m["id"])
        print("Deleted.")


def cmd_recall(mem: VectorMemory, query: str) -> None:
    if not query:
        print("Usage: /recall TEXT")
        return
    results = mem.recall(query, apply_threshold=False)
    if not results:
        print("No memories.")
        return
    for m in results:
        print(f"  #{m['id']} {m['score']:.2f} {m['content']}")


def cmd_search(store: Store, text: str) -> None:
    if not text:
        print("Usage: /search TEXT")
        return
    rows = store.search_messages(text)
    if not rows:
        print("No matches.")
        return
    for r in rows:
        snippet = r["content"][:100].replace("\n", " ")
        print(f"  s{r['session_id']} {r['created_at']} {r['role']}: {snippet}")


def cmd_browser(registry, cfg: dict, arg: str) -> None:
    b = getattr(registry, "browser", None)
    if b is None:
        print("Browser tools are not loaded.")
        return
    parts = arg.split()
    if parts and parts[0] == "setup":
        try:
            b.profiles.discover()
        except Exception as e:  # noqa: BLE001
            print(f"[error] {e}")
            return
    elif parts and parts[0] == "default":
        value = (parts[1].lower() if len(parts) > 1 else "")
        if value in ("none", "ask", ""):
            value = ""
        elif value not in b.profiles.logical_ids():
            print(f"Use one of: {', '.join(b.profiles.logical_ids())}, none.")
            return
        b.default_profile = value
        print(f"Default profile for this run: {value or 'none (ask)'}. To keep it, set browser.default_profile in config.yaml.")
        return
    print("\n".join(b.profiles.status()))


def cmd_task(cfg, llm, store, mem, registry, session_id, goal) -> None:
    if not goal:
        print("Usage: /task GOAL")
        return
    try:
        notes = memory_block(mem.context(goal))
    except OllamaError:
        notes = ""
    agent = Agent(llm, registry, cfg, notes, confirm=confirm, out=lambda text="", end="\n": print(text, end=end, flush=True))
    try:
        report = agent.run(goal)
    except KeyboardInterrupt:
        print("\n[task stopped]")
        return
    except OllamaError as e:
        print(f"[error] {e}")
        return
    store.add_message(session_id, "user", f"/task {goal}")
    if report:
        store.add_message(session_id, "assistant", report)
    print()


def wake_loop(cfg, llm, store, mem, registry, session_id, listener, speaker) -> None:
    from voice.wake import WakeListener

    print('Wake word on. Say "Orion", then your request. Press Ctrl+C to leave.')
    wl = WakeListener(listener, cfg.get("voice", {}).get("wake_words"))
    while True:
        try:
            rest = wl.wait_for_wake()
        except KeyboardInterrupt:
            print()
            break
        except VoiceError as e:
            print(f"[voice error] {e}")
            break
        if rest is None:
            break
        text = rest or voice_input(listener, speaker)
        if not text:
            continue
        print(f"You (voice): {text}")
        chat_turn(cfg, llm, store, mem, registry, session_id, text, speaker, extract=False)


def build_registry(cfg: dict) -> Registry:
    pcfg = cfg.get("permissions", {})
    policy = Policy(pcfg)
    cfg["_workspace"] = str(policy.workspace)
    registry = Registry(ROOT / pcfg.get("log_path", "data/actions.log"))
    for module in (apps, files, docs, system, project, power, computer, browser):
        module.register(registry, policy, confirm)
    return registry


def main() -> None:
    cfg = load_config()
    llm = LLM(cfg["model"])
    store = Store(str(ROOT / cfg["memory"]["db_path"]))
    mem = VectorMemory(store, llm, cfg["memory"]["top_k"], cfg["memory"]["min_score"])
    registry = build_registry(cfg)

    if not preflight(llm):
        sys.exit(1)

    vcfg = cfg.get("voice", {})
    listener = speaker = None
    if vcfg.get("enabled", True):
        if VOICE_OK:
            speaker = Speaker(vcfg.get("tts_voice", ""), vcfg.get("tts_rate", 185), vcfg.get("tts_voices"))
            speaker.notice = print
            listener = Listener(vcfg)
        else:
            print(f"Voice off: {VOICE_ERR}. Run: pip install -r requirements.txt")
    speak_always = bool(vcfg.get("speak_replies", False))

    session_id = store.new_session()
    print(f"{cfg['assistant_name']} online. Model: {llm.model}. Type /help.")
    print(f"Project folder: {cfg['_workspace']}")
    if listener:
        print("Press Enter on an empty line to speak.")
    print()

    while True:
        try:
            text = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        via_voice = False
        if not text:
            if listener:
                text = voice_input(listener, speaker)
                via_voice = bool(text)
            if not text:
                continue

        if text.startswith("/") and not via_voice:
            cmd, *rest = text.split(maxsplit=1)
            arg = rest[0].strip() if rest else ""
            try:
                if cmd == "/exit":
                    break
                elif cmd == "/help":
                    print(HELP)
                elif cmd == "/new":
                    session_id = store.new_session()
                    print(f"New session {session_id}.")
                elif cmd == "/sessions":
                    for s in store.list_sessions():
                        print(f"  {s['id']}: {s['started_at']} ({s['n']} messages)")
                elif cmd == "/resume":
                    if arg.isdigit() and store.session_exists(int(arg)):
                        session_id = int(arg)
                        print(f"Resumed session {session_id}.")
                    else:
                        print("Usage: /resume N (use /sessions to see ids)")
                elif cmd == "/search":
                    cmd_search(store, arg)
                elif cmd == "/remember":
                    cmd_remember(mem, arg)
                elif cmd == "/memories":
                    cmd_memories(store)
                elif cmd == "/edit":
                    cmd_edit(store, mem, arg)
                elif cmd == "/forget":
                    cmd_forget(store, arg)
                elif cmd == "/recall":
                    cmd_recall(mem, arg)
                elif cmd == "/tools":
                    for name, desc in registry.describe():
                        print(f"  {name}: {desc}")
                elif cmd == "/actions":
                    lines = registry.recent_log(10)
                    print("".join(lines) if lines else "No actions yet.")
                elif cmd == "/talk":
                    if listener:
                        talk_loop(cfg, llm, store, mem, registry, session_id, listener, speaker)
                    else:
                        print("Voice is not available.")
                elif cmd == "/browser":
                    cmd_browser(registry, cfg, arg)
                elif cmd == "/task":
                    cmd_task(cfg, llm, store, mem, registry, session_id, arg)
                elif cmd == "/wake":
                    if listener:
                        wake_loop(cfg, llm, store, mem, registry, session_id, listener, speaker)
                    else:
                        print("Voice is not available.")
                elif cmd == "/reindex":
                    print(f"Re-embedded {mem.reindex()} memories with {llm.embed_model}.")
                elif cmd == "/voice":
                    if arg in ("on", "off"):
                        speak_always = arg == "on"
                        print(f"Speak every reply: {arg}.")
                    else:
                        print("Usage: /voice on|off")
                elif cmd == "/mem":
                    show_memory(llm)
                elif cmd == "/unload":
                    llm.unload()
                    if listener:
                        listener.unload()
                    print("Models unloaded.")
                else:
                    print("Unknown command. Type /help.")
            except OllamaError as e:
                print(f"[error] {e}")
            continue

        use_voice_out = speaker if (via_voice or speak_always) else None
        chat_turn(cfg, llm, store, mem, registry, session_id, text, use_voice_out)

    if speaker:
        speaker.stop()
    store.close()
    print("Goodbye.")


def launch_app() -> None:
    """Default start: the 3D app window. Extra flags such as --port 9000 or --no-open pass through."""
    from ui import server

    rest = [a for a in sys.argv[1:] if a != "--open-app"]
    sys.argv = [sys.argv[0], "--open-app", *rest]
    server.main()


if __name__ == "__main__":
    if "--cli" in sys.argv:
        sys.argv.remove("--cli")
        main()
    else:
        launch_app()
