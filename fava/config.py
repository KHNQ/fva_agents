"""Model registry: maps agent roles to (endpoint, model) pairs.

Every endpoint is any OpenAI-compatible server (LM Studio, Ollama, vLLM,
llama.cpp, OpenRouter, a hosted gateway, ...). Each role may use a different
endpoint and/or model, or all roles may share one.

Config lives in ~/.fava/config.json (override with FAVA_CONFIG) and is edited
with `fava endpoint ...` / `fava model ...`. With no file, FAVA_BASE_URL /
FAVA_API_KEY / FAVA_MODEL describe a single endpoint. An api_key written as
"$NAME" is read from that environment variable at load time.

    {
      "endpoints": {
        "lmstudio": {"base_url": "http://localhost:1234/v1", "api_key": "lm-studio"},
        "ollama":   {"base_url": "http://localhost:11434/v1", "api_key": "ollama"},
        "remote":   {"base_url": "https://host/v1", "api_key": "sk-...", "api": "responses"}
      },
      "default": {"endpoint": "lmstudio", "model": "local-model"},
      "roles": {
        "coder":    {"endpoint": "ollama", "model": "qwen3:8b"},
        "reviewer": {"endpoint": "remote", "model": "gpt-4.1"}
      }
    }

"api" is "chat" (Chat Completions, the default and the widest compatibility)
or "responses" (for servers that implement the Responses API).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Literal

from pathlib import Path

from openai import AsyncOpenAI

from agents import Model, OpenAIChatCompletionsModel, OpenAIResponsesModel


DEFAULT_RAW: dict[str, Any] = {
    "endpoints": {"default": {"base_url": "http://localhost:1234/v1", "api_key": "lm-studio"}},
    "default": {"endpoint": "default", "model": "local-model"},
    "roles": {},
}


# name -> (base_url, api key). "$NAME" keys are read from that environment variable.
# Remote providers expose OpenAI-compatible endpoints, so they plug in like any local server.
PRESETS: dict[str, tuple[str, str]] = {
    "openai": ("https://api.openai.com/v1", "$OPENAI_API_KEY"),
    "anthropic": ("https://api.anthropic.com/v1/", "$ANTHROPIC_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/", "$GEMINI_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "$OPENROUTER_API_KEY"),
    "ollama": ("http://localhost:11434/v1", "ollama"),
    "lmstudio": ("http://localhost:1234/v1", "lm-studio"),
}
PRESET_NOTES = {
    "anthropic": "Anthropic's OpenAI-compatibility layer ignores `strict` tool schemas and is documented as "
    "mainly for testing; model names are Claude IDs.",
    "openrouter": "model names look like provider/model, e.g. openai/gpt-4o.",
    "gemini": "get a key from Google AI Studio; this is the Gemini API endpoint, not Vertex AI.",
}


def config_path() -> Path:
    return Path(os.environ.get("FAVA_CONFIG") or Path.home() / ".fava" / "config.json")


def load_raw() -> dict[str, Any]:
    path = config_path()
    if path.exists():
        return json.loads(path.read_text())
    raw = json.loads(json.dumps(DEFAULT_RAW))
    ep = raw["endpoints"]["default"]
    ep["base_url"] = os.environ.get("FAVA_BASE_URL", ep["base_url"])
    ep["api_key"] = os.environ.get("FAVA_API_KEY", ep["api_key"])
    raw["default"]["model"] = os.environ.get("FAVA_MODEL", raw["default"]["model"])
    return raw


def save_raw(raw: dict[str, Any]) -> Path:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(raw, indent=2) + "\n")
    path.chmod(0o600)  # may hold API keys
    return path


def _resolve_key(key: str) -> str:
    if key.startswith("$"):
        value = os.environ.get(key[1:])
        if value is None:
            raise ValueError(f"environment variable {key[1:]} (used as an api_key) is not set")
        return value
    return key


@dataclass(frozen=True)
class Endpoint:
    base_url: str
    api_key: str = "none"
    api: Literal["chat", "responses"] = "chat"
    headers: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ModelSpec:
    endpoint: str
    model: str


class ModelRegistry:
    def __init__(
        self,
        endpoints: dict[str, Endpoint],
        default: ModelSpec,
        roles: dict[str, ModelSpec] | None = None,
    ) -> None:
        self.endpoints = endpoints
        self.default = default
        self.roles = roles or {}
        self._clients: dict[str, AsyncOpenAI] = {}

    def spec(self, role: str) -> ModelSpec:
        return self.roles.get(role, self.default)

    def _client(self, name: str) -> AsyncOpenAI:
        # One client (connection pool) per endpoint, shared by every agent that uses it.
        if name not in self._clients:
            ep = self.endpoints[name]
            self._clients[name] = AsyncOpenAI(
                base_url=ep.base_url,
                api_key=_resolve_key(ep.api_key),  # resolved lazily so unused endpoints never block
                default_headers=dict(ep.headers) or None,
            )
        return self._clients[name]

    def model(self, role: str) -> Model:
        spec = self.spec(role)
        client = self._client(spec.endpoint)
        if self.endpoints[spec.endpoint].api == "responses":
            return OpenAIResponsesModel(model=spec.model, openai_client=client)
        return OpenAIChatCompletionsModel(model=spec.model, openai_client=client)

    async def aclose(self) -> None:
        for client in self._clients.values():
            await client.close()
        self._clients.clear()

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ModelRegistry:
        endpoints = {
            name: Endpoint(
                base_url=ep["base_url"],
                api_key=ep.get("api_key", "none"),
                api=ep.get("api", "chat"),
                headers=tuple((ep.get("headers") or {}).items()),
            )
            for name, ep in raw["endpoints"].items()
        }
        roles = {r: ModelSpec(**s) for r, s in raw.get("roles", {}).items()}
        registry = cls(endpoints, ModelSpec(**raw["default"]), roles)
        for spec in [registry.default, *roles.values()]:
            if spec.endpoint not in endpoints:
                raise ValueError(f"unknown endpoint {spec.endpoint!r}; defined: {sorted(endpoints)}")
        return registry

    @classmethod
    def from_env(cls) -> ModelRegistry:
        return cls.from_dict(load_raw())
