"""Підставний провайдер: без мережі, детермінований, зі збоями за налаштуванням.

Що повертає:

* **розбір журналу** (запит зі схемою `response_format`) — JSON за схемою
  `ParsedJournal@1`, зібраний правилами (`rules_parser`) із журналу між
  роздільниками в повідомленні користувача. Тому результат залежить від
  входу і проходить крізь усю оркестрацію — тест бачить різницю між
  «відповідь пройшла» і «повернули заготовку»;
* **читання фото** (у повідомленні є зображення) — еталонний текст
  `samples/images/<назва>.txt`, якщо байти зображення збігаються з
  `samples/images/<назва>.jpg|png` (пошук за sha256), інакше —
  `metadata["mock_ocr_text"]` або порожній рядок.

Збої:

* глобально — `MOCK_FAILURE_RATE` (0..1) і `MOCK_FAILURE_KIND`
  (`timeout`, `rate_limit`, `unavailable`, `auth`, `invalid_json`,
  `wrong_schema`, `mid_stream`, `hang`);
* для окремого запиту — `metadata["mock"] = {"fail": ["unavailable", None]}`:
  вид збою для звертання 1, 2, … у межах виклику шлюзу, включно із запасною
  моделлю (`None` — звертання вдале). Так тести
  відтворюють «перша спроба впала, друга пройшла» без випадковості;
* `metadata["mock_output"]` — готовий рядок відповіді (для тестів
  валідації: зламаний JSON, зайве поле тощо).

`MOCK_DELAY_MS` — затримка перед першим фрагментом.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import time
from pathlib import Path
from typing import Iterator

from .. import rules_parser
from ..settings import ROOT, get
from .base import Chunk, ProviderError, Request, prompt_tokens_estimate

SAMPLES = ROOT / "samples" / "images"
_JOURNAL = re.compile(r"<<<\n?(.*?)\n?>>>", re.S)


def image_key(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


_index: dict[str, Path] | None = None


def sample_text(data: bytes) -> str | None:
    global _index
    if _index is None:
        _index = {}
        for img in list(SAMPLES.glob("**/*.jpg")) + list(SAMPLES.glob("**/*.png")):
            txt = img.with_suffix(".txt")
            if txt.exists():
                _index[image_key(img.read_bytes())] = txt
    path = _index.get(image_key(data))
    return path.read_text(encoding="utf-8") if path else None


def _user_text(request: Request) -> tuple[str, bytes | None]:
    text, image = "", None
    for m in request.messages:
        if m["role"] != "user":
            continue
        content = m["content"]
        if isinstance(content, str):
            text += content
        else:
            for part in content:
                if part.get("type") == "text":
                    text += part["text"]
                elif part.get("type") == "image_url":
                    import base64
                    image = base64.b64decode(part["image_url"]["url"].split(",", 1)[1])
    return text, image


def _fail(kind: str) -> ProviderError:
    messages = {
        "timeout": ProviderError("timeout", "Модель не відповіла вчасно (підставний збій).", detail="mock timeout"),
        "rate_limit": ProviderError("rate_limit", "Забагато запитів до моделі (підставний збій).", retry_after=1,
                                    detail="mock 429"),
        "unavailable": ProviderError("unavailable", "Модель тимчасово недоступна (підставний збій).",
                                     detail="mock 503"),
        "auth": ProviderError("auth", "Ключ доступу до моделі не прийнято (підставний збій).", detail="mock 401"),
        "bad_request": ProviderError("bad_request", "Провайдер не прийняв запит (підставний збій).",
                                     detail="mock 400"),
    }
    return messages.get(kind) or ProviderError("unknown", "Невідомий підставний збій.", detail=f"mock {kind}")


class MockProvider:
    name = "mock"

    def __init__(self, model: str = "mock-1") -> None:
        self.model = model

    def _answer(self, request: Request) -> str:
        if "mock_output" in request.metadata:
            return request.metadata["mock_output"]
        text, image = _user_text(request)
        if image is not None:
            known = sample_text(image)
            if known is None:
                return request.metadata.get("mock_ocr_text", "")
            # імітує правило 4 шаблону ocr: імена людей → «[ім'я]»
            return re.sub(r"(Виконавець:\s*)[^,\n]+", r"\1[ім'я]", known)
        m = _JOURNAL.search(text)
        parsed = rules_parser.parse(m.group(1) if m else text)
        return parsed.model_dump_json()

    def stream(self, request: Request) -> Iterator[Chunk]:
        s = get()
        attempt = int(request.metadata.get("attempt_total") or request.metadata.get("attempt", 1))
        plan = (request.metadata.get("mock") or {}).get("fail")
        kind = None
        if plan is not None:
            kind = plan[attempt - 1] if attempt - 1 < len(plan) else None
        elif s.mock_failure_rate > 0 and random.random() < s.mock_failure_rate:
            kind = s.mock_failure_kind

        if s.mock_delay_ms:
            time.sleep(s.mock_delay_ms / 1000)
        if kind == "hang":
            time.sleep(600)  # шлюз має обірвати очікування таймаутом бездіяльності
        if kind == "timeout":
            time.sleep(s.llm_idle_timeout_s + 1)
        if kind in ("rate_limit", "unavailable", "auth", "bad_request", "unknown"):
            raise _fail(kind)

        answer = self._answer(request)
        if kind == "invalid_json":
            answer = answer[: max(1, len(answer) // 2)]
        elif kind == "wrong_schema":
            answer = json.dumps({"stations": "немає", "comment": "не за схемою"}, ensure_ascii=False)
        usage = {"prompt_tokens": prompt_tokens_estimate(request.messages),
                 "completion_tokens": max(1, round(len(answer) / 2.9))}
        step = max(1, len(answer) // 4)
        for i in range(0, len(answer), step):
            if kind == "mid_stream" and i >= step:
                raise _fail("unavailable")
            yield Chunk(text=answer[i:i + step])
        yield Chunk(text="", usage=usage, finish_reason="stop")
