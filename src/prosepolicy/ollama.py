"""A small client for a model served on this machine by Ollama."""

import json
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

Message = dict[str, str]


@dataclass(frozen=True)
class Reply:
    text: str
    prompt_tokens: int
    output_tokens: int
    seconds: float


class Model(Protocol):
    name: str

    def chat(self, messages: list[Message], schema: dict[str, Any], limit: int) -> Reply: ...


class Ollama:
    def __init__(
        self, name: str, url: str = "http://127.0.0.1:11434", client: httpx.Client | None = None
    ) -> None:
        self.name = name
        self._client = client or httpx.Client(base_url=url, timeout=240)

    def chat(self, messages: list[Message], schema: dict[str, Any], limit: int) -> Reply:
        start = time.monotonic()
        response = self._client.post(
            "/api/chat",
            json={
                "model": self.name,
                "messages": messages,
                "format": schema,
                "stream": False,
                "keep_alive": "2m",
                "options": {"temperature": 0, "seed": 7, "num_ctx": 4096, "num_predict": limit},
            },
        )
        response.raise_for_status()
        body = response.json()
        return Reply(
            text=body["message"]["content"],
            prompt_tokens=int(body.get("prompt_eval_count", 0)),
            output_tokens=int(body.get("eval_count", 0)),
            seconds=round(time.monotonic() - start, 2),
        )


class Replay:
    """Gives back recorded replies in order, so the demo and tests need no model."""

    def __init__(self, texts: list[str], name: str = "replay") -> None:
        self.name = name
        self._texts = iter(texts)

    def chat(self, messages: list[Message], schema: dict[str, Any], limit: int) -> Reply:
        return Reply(next(self._texts), 0, 0, 0.0)


def parse(text: str) -> Any:
    """Model text as JSON, or None when it was cut off or malformed."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None
