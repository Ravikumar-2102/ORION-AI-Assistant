# O.R.I.O.N. – Personal AI Assistant

**O.R.I.O.N. (Organized Responsive Intelligent Operating Network)** is a locally running personal AI assistant built with Python. It combines AI chat, long-term memory, voice interaction, browser automation, and computer-control tools in one application.

The project uses **Ollama** to run local language models and provides both a terminal chat mode and a graphical 3D interface.

## ✨ Features

- **AI Chat:** Interact with a locally running AI model using Ollama.
- **Long-Term Memory:** Save, search, recall, and manage personal memories.
- **Voice Interaction:** Speech-to-text, text-to-speech, and wake-word detection.
- **Browser Automation:** Work with Chrome and configured browser profiles.
- **Computer Control:** Interact with supported applications and system tools.
- **Task Automation:** Plan and execute multi-step tasks.
- **File Management:** Read and create files within approved folders.
- **System Monitoring:** View system information and resource usage.
- **3D User Interface:** Purple-themed interface with a 3D visual experience.
- **Permission System:** Restricts file access and asks for confirmation for supported actions.

## 🛠️ Technologies Used

| Technology | Purpose |
|---|---|
| Python | Main programming language |
| Ollama | Run local AI models |
| Qwen | Language model |
| NumPy | Audio processing |
| PyYAML | Configuration management |
| SQLite | Local memory storage |
| HTML, CSS, JavaScript | Graphical user interface |
| Three.js | 3D interface |
| Whisper.cpp | Speech recognition |
| AppleScript | macOS automation |

## 📁 Project Structure

```text
ORION-AI-Assistant/
│
├── core/
│   ├── agent.py
│   ├── llm.py
│   ├── router.py
│   ├── taskstate.py
│   └── toolloop.py
│
├── memory/
│   ├── extractor.py
│   ├── models.py
│   ├── store.py
│   └── vectors.py
│
├── monitor/
├── permissions/
├── scripts/
├── tests/
├── tools/
├── ui/
│   ├── server.py
│   ├── app.py
│   └── static/
│
├── voice/
│   ├── stt.py
│   ├── tts.py
│   └── wake.py
│
├── main.py
├── config.yaml
├── requirements.txt
└── SETUP_VSCODE.md
```

## 💻 Requirements

- Python 3.11 or newer
- Visual Studio Code (recommended)
- Ollama
- Google Chrome for browser automation
- Microphone for voice input
- macOS for the full set of Mac-specific automation features

The chat, memory, and UI components can also run on Windows and Linux, but some system-control and voice-output features are macOS-specific.

## ⚙️ Installation and Setup

### 1. Install Ollama

Download Ollama:

https://ollama.com/download

### 2. Download the AI models

Open Terminal and run:

```bash
ollama pull qwen3.5:9b
ollama pull nomic-embed-text
```

For computers with less available memory, you can use:

```bash
ollama pull qwen3.5:4b
```

If you change the model in `config.yaml`, make sure to download the corresponding model.

### 3. Clone the repository

```bash
git clone https://github.com/Ravikumar-2102/ORION-AI-Assistant.git
```

### 4. Open the project

```bash
cd ORION-AI-Assistant
```

Open this folder in Visual Studio Code.

### 5. Create a virtual environment

**macOS / Linux:**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

**Windows PowerShell:**

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
```

### 6. Install dependencies

```bash
pip install -r requirements.txt
```

### 7. Start Ollama

Make sure the Ollama application is running. Alternatively:

```bash
ollama serve
```

### 8. Run ORION

Start the main application:

```bash
python main.py
```

For terminal-only chat:

```bash
python main.py --cli
```

To start without automatically opening the application window:

```bash
python main.py --no-open
```

You can also launch the graphical interface directly:

```bash
python ui/server.py
```

Then open:

http://127.0.0.1:8765

## 🧠 Memory System

ORION uses a local SQLite database to store conversations and memories.

Memory database location:

```text
data/orion.db
```

Useful memory commands:

```text
/remember TEXT
/memories
/recall TEXT
/reindex
```

Run `/reindex` after changing the embedding model.

## 🎙️ Voice Commands

ORION supports voice interaction using speech recognition and speech synthesis.

Default wake words:

- Orion
- Hey Orion
- OK Orion

Voice settings can be changed in `config.yaml`.

## ⌨️ Available Commands

| Command | Description |
|---|---|
| `/new` | Start a new session |
| `/sessions` | List recent sessions |
| `/resume N` | Resume a previous session |
| `/search TEXT` | Search conversation history |
| `/remember TEXT` | Save a memory |
| `/memories` | List saved memories |
| `/recall TEXT` | Find related memories |
| `/talk` | Start hands-free voice mode |
| `/wake` | Listen for the wake word |
| `/tools` | List available tools |
| `/actions` | View recent tool actions |
| `/task GOAL` | Run a multi-step task |
| `/reindex` | Rebuild memory embeddings |
| `/mem` | Show loaded models and memory usage |
| `/unload` | Unload AI models |
| `/exit` | Exit the application |

## 🔐 Security and Permissions

ORION includes a permission policy to control which folders it can read and write.

- Protected locations and sensitive files are blocked.
- Supported actions can require user confirmation.
- Tool actions are recorded in a log.
- The graphical server binds to localhost (`127.0.0.1`).

**Important:** Review the `permissions` section in `config.yaml` before running the application. The supplied configuration uses extended mode, which allows broader access within the home directory and enables additional tools with confirmation. Change it to standard mode if you want more restricted access.

Do not commit API keys, passwords, personal databases, logs, or virtual environment folders to GitHub.

## 🧪 Testing

Run the project tests using:

```bash
python -m unittest discover -s tests
```

Some tests may require additional system setup, models, or permissions.

## 🚀 Future Improvements

- Improved multilingual voice interaction
- More automation tools
- Better task planning
- Enhanced memory management
- Additional application integrations
- Improved user interface

## 👨‍💻 Author

**Ravi Kumar**

GitHub: https://github.com/Ravikumar-2102

## 📄 License

Add a suitable open-source license before distributing or reusing this project. Third-party components retain their own licenses.
