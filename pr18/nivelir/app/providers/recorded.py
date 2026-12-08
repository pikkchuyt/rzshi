"""Записаний провайдер: відповіді справжніх прогонів, збережені в репозиторії.

`LLM_PROVIDER=recorded`, `RECORD_MODE`:

* `replay` — лише з файлів; запису немає → `bad_request` з поясненням
  (не мережа!). Режим тестів і демонстрації без ключа;
* `record` — звертається до справжньої моделі й зберігає відповідь;
* `passthrough` — справжня модель без запису.

Ключ запису — sha256 від назви моделі, повідомлень, параметрів генерації і
назви схеми. У повідомленнях немає ні дати, ні ідентифікатора запиту
(вони лише в `metadata`), тому той самий вхід дає той самий ключ. Зміна
одного слова в шаблоні змінює ключ — і це правильно: стара відповідь була на
інший запит; записи перезаписуються прогоном у режимі `record`.

Файл `tests/recordings/<компонент>/<hash>.json`: короткий опис запиту
(версія шаблону, розмір повідомлень — без самого тексту, якщо в ньому
зображення), відповідь, usage, дата. Ключа тут немає й бути не може.

Чим відрізняється: від кешу ПР11 — живе в репозиторії, не має терміну дії,
не залежить від власника і не пише нічого в робочому режимі; від підставного
— повертає справжні відповіді моделі, зі всіма їхніми особливостями.
"""

from __future__ import annotations

import datetime
import hashlib
import json
from pathlib import Path
from typing import Iterator

from ..settings import ROOT
from .base import Chunk, ProviderError, Request


def record_key(request: Request) -> str:
    payload = {"model": request.model, "messages": request.messages, "temperature": request.temperature,
               "max_tokens": request.max_tokens, "schema": (request.response_format or {}).get("name")}
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:20]


class RecordedProvider:
    name = "recorded"

    def __init__(self, real, mode: str, directory: str) -> None:
        self.real = real
        self.mode = mode
        self.dir = Path(directory) if Path(directory).is_absolute() else ROOT / directory
        self.model = real.model
        self.billable = mode != "replay"
        self.billing_name = "recorded-replay" if mode == "replay" else "openai"

    def _path(self, request: Request) -> Path:
        component = request.metadata.get("component", "llm")
        return self.dir / component / f"{record_key(request)}.json"

    def stream(self, request: Request) -> Iterator[Chunk]:
        path = self._path(request)
        if self.mode == "replay":
            if not path.exists():
                raise ProviderError("bad_request", "Для цього входу немає записаної відповіді моделі.",
                                    retryable=False, detail=f"no recording {path.name}")
            data = json.loads(path.read_text(encoding="utf-8"))
            self.model = data.get("model", self.model)
            yield Chunk(text=data["text"])
            yield Chunk(text="", usage=data.get("usage"), finish_reason=data.get("finish_reason", "stop"))
            return
        parts, usage, finish = [], None, None
        for chunk in self.real.stream(request):
            parts.append(chunk.text)
            usage = chunk.usage or usage
            finish = chunk.finish_reason or finish
            yield chunk
        if self.mode == "record":
            has_image = any(isinstance(m["content"], list) for m in request.messages)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({
                "recorded_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                "model": request.model, "prompt_version": request.metadata.get("prompt_version"),
                "case": request.metadata.get("case_id"),
                "request": {"messages": len(request.messages), "image": has_image,
                            "chars": sum(len(json.dumps(m["content"], ensure_ascii=False)) for m in request.messages)},
                "text": "".join(parts), "usage": usage, "finish_reason": finish,
            }, ensure_ascii=False, indent=2), encoding="utf-8")
