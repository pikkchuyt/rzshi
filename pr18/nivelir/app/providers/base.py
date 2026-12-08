"""Контракт провайдера: єдине, що застосунок знає про моделі.

Перенесено з ПР10–ПР11 з двома змінами:

* `Request.response_format` — схема структурованого виходу (або `None`);
  як саме її передати моделі — справа реалізації;
* `Request.messages` може містити частини з зображенням
  (`{"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}`)
  — для читання фото (ПР16).

Види збоїв (`ProviderError.kind`): `timeout`, `rate_limit`, `unavailable`
— тимчасові (`retryable=True`); `auth`, `bad_request` — остаточні;
`cancelled` — перервано нами; `budget` — денний ліміт (підіймає шлюз);
`circuit_open` — запобіжник не пускає звертання (підіймає шлюз);
`unknown` — неочікуване в реалізації.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator, Protocol

RETRYABLE = {"timeout", "rate_limit", "unavailable"}
IMAGE_TOKENS = 1100      # оцінка токенів на одне зображення сторінки (уточнено вимірюванням, docs/measurements.md)
CHARS_PER_TOKEN = 2.9    # українська, виміряно в ПР11


def prompt_tokens_estimate(messages: list[dict]) -> int:
    """Оцінка токенів входу без токенізатора: текст / 2,9 + фіксована ціна
    зображення (base64 зображення в символи не рахується)."""
    chars, images = 0, 0
    for m in messages:
        content = m["content"]
        if isinstance(content, str):
            chars += len(content)
            continue
        for part in content:
            if part.get("type") == "text":
                chars += len(part["text"])
            else:
                images += 1
    return round(chars / CHARS_PER_TOKEN) + images * IMAGE_TOKENS


@dataclass
class Request:
    messages: list[dict]
    max_tokens: int
    temperature: float
    model: str | None = None
    response_format: dict | None = None   # {"name": ..., "schema": {...}}
    metadata: dict = field(default_factory=dict)


@dataclass
class Chunk:
    text: str
    usage: dict | None = None
    finish_reason: str | None = None


@dataclass
class Result:
    text: str
    provider: str
    model: str
    usage: dict | None = None
    finish_reason: str | None = None
    elapsed: float | None = None
    first_token: float | None = None
    attempts: int = 1
    fallback: bool = False
    cached: bool = False
    cost: float = 0.0
    cost_estimated: bool = False


class ProviderError(Exception):
    def __init__(self, kind: str, message: str, *, retryable: bool | None = None,
                 retry_after: float | None = None, detail: str | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.retryable = kind in RETRYABLE if retryable is None else retryable
        self.retry_after = retry_after
        self.detail = detail
        self.cost = 0.0


class Provider(Protocol):
    name: str
    model: str

    def stream(self, request: Request) -> Iterator[Chunk]: ...
