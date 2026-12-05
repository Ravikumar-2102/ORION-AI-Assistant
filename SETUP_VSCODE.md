# O.R.I.O.N. setup in VS Code (Ravi Kumar edition)

The agent controls the Mac with AppleScript, `say`, Chrome and the Music app,
so it is built for **macOS**. The UI, chat and memory also run on Windows/Linux,
but Mac-only tools (open_app, music, AppleScript, voice output) will not work.

## 1. Install once
- Python 3.11+  (https://www.python.org/downloads/)
- VS Code + the "Python" extension
- Ollama (https://ollama.com/download)

## 2. Pull the AI models (Terminal)
    ollama pull qwen3.5:9b          # or qwen3.5:4b on a low-RAM machine
    ollama pull nomic-embed-text

## 3. Open the project
    VS Code > File > Open Folder > select the inner "orion" folder
    (the one containing main.py and config.yaml)

## 4. Create a fresh virtual environment (do NOT use the old .venv)
Open the VS Code terminal (Ctrl+` ) and run:

macOS / Linux:
    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt

Windows (PowerShell):
    py -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -r requirements.txt

Then press Cmd/Ctrl+Shift+P > "Python: Select Interpreter" > pick .venv.

## 5. Run
Make sure Ollama is running (`ollama serve`, or the Ollama app), then:

    python main.py          # terminal chat
    python ui/server.py     # purple 3D interface, opens http://127.0.0.1:8765

Options: `python ui/server.py --port 9000 --no-open`

## 6. Memory
- Memory lives in data/orion.db. It starts with your name (Ravi Kumar).
- After the first start, run `/reindex` in the terminal chat so the memories get embeddings.
- To reset memory any time: delete data/orion.db and restart.

## 7. Edit your settings in config.yaml
- user_name, Chrome profile names (browser > profiles), model names, permissions.
