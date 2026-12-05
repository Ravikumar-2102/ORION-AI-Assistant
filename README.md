# O.R.I.O.N. AI Assistant

A local AI assistant with chat, voice, memory, browser automation, system tools, and a 3D web interface.

See `orion/SETUP_VSCODE.md` for setup instructions.

## Requirements
- Python 3.11+
- Ollama with the configured chat and embedding models

## Run
From the `orion` directory:

```bash
pip install -r requirements.txt
python main.py
```

To launch the web interface:

```bash
python ui/server.py
```

Runtime databases, action logs, virtual environments, and caches are intentionally not included.