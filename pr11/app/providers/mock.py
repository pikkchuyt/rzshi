"""Підставний провайдер: поводиться як справжній, але без мережі й
ключа — і збоїть тоді, коли ви просите.

Рішення:

* Текст — `reply_example` звернення за `metadata["request_id"]` (зразки
  підставляє `drafting.build_request` у `metadata["mock_text"]`, щоб
  провайдер не читав файлів застосунку). Невідоме звернення — сталий
  правдоподібний рядок, не помилка: підставний провайдер не має
  ламатися там, де справжній відповів би.
* Фрагменти — по 1–3 слова з затримкою `MOCK_DELAY_MS`, перший — через
  `MOCK_FIRST_DELAY_MS`: так сторінка показує справжній streaming.
* Збої відтворюються чесно, а не лише як виняток:
  - `timeout` — провайдер **мовчить** (`MOCK_HANG_S`, за замовчуванням
    120 с) — це перевіряє таймаут шлюзу, а не лише обробку помилки;
  - `rate_limit` — 429 з `retry_after` = `MOCK_RETRY_AFTER` (2 с);
  - `unavailable` / `auth` / `bad_request` — одразу відповідний вид;
  - `mid_stream` — обрив після `MOCK_BREAK_AFTER` фрагментів, коли
    частину тексту вже видно.
* Випадковість: `MOCK_FAILURE_RATE` (0…1). Для тестів і відтворюваних
  прогонів є детермінований шлях: `metadata["mock"] = {"fail": [kind,
  …]}` — список збоїв за номером звертання до провайдера в межах
  одного запиту (`metadata["attempt"]` ставить шлюз), `None` — успіх.
* `usage` — правдоподібний: ≈ 2.9 символу на токен (так рахував Gemini
  українські тексти в ПР3–ПР4), тож вартість, бюджет і порівняння з
  кешем перевіряються без ключа (`MOCK_BILLABLE=1`).
* Скасування провайдер не бачить: коли споживач перестає читати,
  генератор просто закривається, і затримки припиняються.
"""

import os
import random
import time
from typing import Iterator

from dotenv import load_dotenv

from .base import Chunk, ProviderError, Request, Result

load_dotenv()

FIRST_DELAY_MS = int(os.getenv("MOCK_FIRST_DELAY_MS", "600"))
DELAY_MS = int(os.getenv("MOCK_DELAY_MS", "40"))
FAILURE_RATE = float(os.getenv("MOCK_FAILURE_RATE", "0"))
FAILURE_KIND = os.getenv("MOCK_FAILURE_KIND", "unavailable")
HANG_S = float(os.getenv("MOCK_HANG_S", "120"))
RETRY_AFTER = float(os.getenv("MOCK_RETRY_AFTER", "2"))
BREAK_AFTER = int(os.getenv("MOCK_BREAK_AFTER", "5"))

DEFAULT_TEXT = ("Добрий день! Дякуємо за звернення. Ми перевірили ваше питання й підготували відповідь; "
                "якщо щось лишилося незрозумілим, напишіть нам. З повагою, служба підтримки «Сузірʼя».")

MESSAGES = {
    "timeout": "Модель не відповіла вчасно.",
    "rate_limit": "Перевищено ліміт запитів до моделі.",
    "unavailable": "Сервіс моделі тимчасово недоступний.",
    "auth": "Немає доступу до моделі: перевірте ключ у налаштуваннях застосунку.",
    "bad_request": "Модель не прийняла запит.",
    "mid_stream": "Зʼєднання з моделлю обірвалося посеред відповіді.",
}


def _tokens(text: str) -> int:
    """Правдоподібна кількість токенів: для української у Gemini ≈ 2.9
    символу на токен (виміряно в ПР3–ПР4 за `prompt_tokens`)."""
    return max(1, round(len(text) / 2.9))


def _pieces(text: str) -> list[str]:
    words = text.split(" ")
    out, i = [], 0
    rnd = random.Random(len(text))  # однакове розбиття для однакового тексту
    while i < len(words):
        n = rnd.randint(1, 3)
        out.append(" ".join(words[i:i + n]) + (" " if i + n < len(words) else ""))
        i += n
    return out


class MockProvider:
    """Провайдер без моделі: канонічні тексти, затримки, збої на вимогу."""

    name = "mock"
    model = "mock-1"

    def __init__(self, first_delay_ms: int | None = None, delay_ms: int | None = None,
                 failure_rate: float | None = None, failure_kind: str | None = None) -> None:
        self.first_delay = (FIRST_DELAY_MS if first_delay_ms is None else first_delay_ms) / 1000
        self.delay = (DELAY_MS if delay_ms is None else delay_ms) / 1000
        self.failure_rate = FAILURE_RATE if failure_rate is None else failure_rate
        self.failure_kind = failure_kind or FAILURE_KIND

    def _failure(self, request: Request) -> str | None:
        plan = (request.metadata.get("mock") or {}).get("fail")
        if plan is not None:
            n = int(request.metadata.get("attempt", 1)) - 1
            return plan[n] if n < len(plan) else None
        if self.failure_rate and random.random() < self.failure_rate:
            return self.failure_kind
        return None

    @staticmethod
    def _raise(kind: str) -> None:
        kind_out = "unavailable" if kind == "mid_stream" else kind
        raise ProviderError(kind_out, MESSAGES.get(kind, MESSAGES["unavailable"]),
                            retryable=kind_out in ("timeout", "rate_limit", "unavailable"),
                            retry_after=RETRY_AFTER if kind == "rate_limit" else None,
                            detail=f"mock: {kind}")

    def _text(self, request: Request) -> str:
        return request.metadata.get("mock_text") or DEFAULT_TEXT

    def stream(self, request: Request) -> Iterator[Chunk]:
        """Віддавати текст фрагментами з затримкою `DELAY_MS` між ними."""
        failure = self._failure(request)
        if failure == "timeout":
            time.sleep(HANG_S)  # мовчить; таймаут — справа шлюзу
            self._raise("timeout")
        if failure in ("rate_limit", "unavailable", "auth", "bad_request"):
            time.sleep(min(self.first_delay, 0.2))
            self._raise(failure)
        text = self._text(request)
        pieces = _pieces(text)
        time.sleep(self.first_delay)
        for i, piece in enumerate(pieces):
            if failure == "mid_stream" and i == BREAK_AFTER:
                self._raise("mid_stream")
            if i:
                time.sleep(self.delay)
            yield Chunk(text=piece)
        prompt = _tokens(" ".join(m.get("content") or "" for m in request.messages))
        completion = _tokens(text)
        yield Chunk(text="", finish_reason="stop",
                    usage={"prompt_tokens": prompt, "completion_tokens": completion,
                           "total_tokens": prompt + completion})

    def complete(self, request: Request) -> Result:
        """Повернути відповідь цілком — після тих самих затримок і з
        тими самими збоями, що й у `stream`."""
        started = time.perf_counter()
        text, usage = "", None
        for chunk in self.stream(request):
            text += chunk.text
            usage = chunk.usage or usage
        return Result(text=text, provider=self.name, model=self.model, usage=usage, finish_reason="stop",
                      elapsed=round(time.perf_counter() - started, 3))
