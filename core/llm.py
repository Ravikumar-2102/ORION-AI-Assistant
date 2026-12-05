"""Ollama client. Local only. Talks to http://localhost:11434."""

import json
from typing import Iterator

import requests


class OllamaError(Exception):
    pass


class LLM:
    def __init__(self, cfg: dict):
        self.host = cfg["host"].rstrip("/")
        self.model = cfg["name"]
        self.embed_model = cfg.get("embed_name", "nomic-embed-text")
        self.num_ctx = cfg["num_ctx"]
        self.temperature = cfg["temperature"]
        self.think = cfg.get("think", False)
        self.keep_alive = cfg.get("keep_alive", "5m")

    # ---------- health ----------
    def is_running(self) -> bool:
        try:
            r = requests.get(f"{self.host}/api/tags", timeout=3)
            return r.status_code == 200
        except requests.RequestException:
            return False

    def installed_models(self) -> list[str]:
        r = requests.get(f"{self.host}/api/tags", timeout=5)
        r.raise_for_status()
        return [m["name"] for m in r.json().get("models", [])]

    def has_model(self, name: str) -> bool:
        names = self.installed_models()
        return name in names or f"{name}:latest" in names

    def model_installed(self) -> bool:
        return self.has_model(self.model)

    def embed_installed(self) -> bool:
        return self.has_model(self.embed_model)

    def loaded_models(self) -> list[dict]:
        """Models currently in RAM (ollama ps)."""
        r = requests.get(f"{self.host}/api/ps", timeout=5)
        r.raise_for_status()
        return r.json().get("models", [])

    # ---------- chat ----------
    def stream_chat(self, messages: list[dict]) -> Iterator[str]:
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "think": self.think,
            "keep_alive": self.keep_alive,
            "options": {
                "num_ctx": self.num_ctx,
                "temperature": self.temperature,
            },
        }
        try:
            with requests.post(
                f"{self.host}/api/chat", json=payload, stream=True, timeout=300
            ) as r:
                if r.status_code != 200:
                    raise OllamaError(f"HTTP {r.status_code}: {r.text}")
                for line in r.iter_lines():
                    if not line:
                        continue
                    data = json.loads(line)
                    if "error" in data:
                        raise OllamaError(data["error"])
                    chunk = data.get("message", {}).get("content", "")
                    if chunk:
                        yield chunk
                    if data.get("done"):
                        break
        except requests.ConnectionError as e:
            raise OllamaError(
                "Cannot reach Ollama. Start it with: ollama serve"
            ) from e

    # ---------- chat with tools ----------
    def stream_chat_tools(self, messages: list[dict], tools: list[dict]):
        """Yields ("content", text) and ("tool_calls", [calls])."""
        payload = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "stream": True,
            "think": self.think,
            "keep_alive": self.keep_alive,
            "options": {
                "num_ctx": self.num_ctx,
                "temperature": self.temperature,
            },
        }
        try:
            with requests.post(
                f"{self.host}/api/chat", json=payload, stream=True, timeout=300
            ) as r:
                if r.status_code != 200:
                    raise OllamaError(f"HTTP {r.status_code}: {r.text}")
                for line in r.iter_lines():
                    if not line:
                        continue
                    data = json.loads(line)
                    if "error" in data:
                        raise OllamaError(data["error"])
                    msg = data.get("message", {})
                    if msg.get("content"):
                        yield "content", msg["content"]
                    if msg.get("tool_calls"):
                        yield "tool_calls", msg["tool_calls"]
                    if data.get("done"):
                        break
        except requests.ConnectionError as e:
            raise OllamaError(
                "Cannot reach Ollama. Start it with: ollama serve"
            ) from e

    # ---------- structured output ----------
    def complete_json(self, system: str, user: str, max_tokens: int = 200) -> str:
        """One short non-streaming call that must return JSON text."""
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "think": False,
            "format": "json",
            "keep_alive": self.keep_alive,
            "options": {
                "num_ctx": self.num_ctx,
                "temperature": 0,
                "num_predict": max_tokens,
            },
        }
        try:
            r = requests.post(f"{self.host}/api/chat", json=payload, timeout=120)
        except requests.ConnectionError as e:
            raise OllamaError("Cannot reach Ollama.") from e
        if r.status_code != 200:
            raise OllamaError(f"HTTP {r.status_code}: {r.text}")
        return r.json().get("message", {}).get("content", "")

    # ---------- embeddings ----------
    def embed(self, texts: list[str]) -> list[list[float]]:
        try:
            r = requests.post(
                f"{self.host}/api/embed",
                json={"model": self.embed_model, "input": texts, "keep_alive": "2m"},
                timeout=60,
            )
        except requests.ConnectionError as e:
            raise OllamaError("Cannot reach Ollama.") from e
        if r.status_code != 200:
            raise OllamaError(f"Embedding failed. HTTP {r.status_code}: {r.text}")
        return r.json()["embeddings"]

    # ---------- unload ----------
    def unload(self) -> None:
        """Free model RAM immediately."""
        for name in (self.model, self.embed_model):
            try:
                requests.post(
                    f"{self.host}/api/generate",
                    json={"model": name, "keep_alive": 0},
                    timeout=10,
                )
            except requests.RequestException:
                pass
