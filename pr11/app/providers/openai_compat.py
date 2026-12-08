"""Справжній провайдер: OpenAI-сумісний API — той самий, що в ПР3–ПР9.

ПР11: `usage` у streaming — `stream_options={"include_usage": True}`
(приходить в останньому фрагменті без `choices`); кешовані провайдером
вхідні токени — `prompt_tokens_details.cached_tokens` → `cached_tokens`.
Якщо `usage` не прийшов (обрив, провайдер не підтримує), шлюз оцінює
вартість за довжиною і позначає це як оцінку.

Єдиний модуль застосунку, який імпортує SDK `openai`. Перетворює наш
`Request` на виклик API, а відповідь і збої API — на `Result`, `Chunk`
і `ProviderError` з `base.py`. Що робити зі збоєм — повторити,
зачекати, перейти на запасний варіант — тут не вирішується: це справа
шлюзу.

Рішення:

* `max_retries=0`: SDK сам нічого не повторює. Повторює шлюз — там
  видно спроби, паузи, бюджет часу й запасний варіант, і все це йде в
  журнал. Якби повторювали обоє, «3 спроби» шлюзу насправді були б до
  9 звертань, а бюджет часу — непередбачуваним.
* Таймаут: `openai.Timeout(read=…, connect=…)`. Для `stream` таймаут
  читання — це таймаут бездіяльності (час між байтами), тож зависле
  зʼєднання обривається на рівні сокета, а не лише в шлюзі; для
  `complete` — таймаут спроби.
* Збої SDK → вид: `APITimeoutError` → `timeout`; `RateLimitError` →
  `rate_limit` (+ `Retry-After` із заголовків); `APIConnectionError` і
  5xx → `unavailable`; 401/403 → `auth`; 400/404/422 → `bad_request`.
  Повторюваними (`retryable`) є лише перші три.
* `message` — текст для людини без подробиць; `detail` — тип винятку й
  код статусу для журналу. Ключ і текст запиту не потрапляють нікуди.
* Потік закривається у `finally` генератора: коли споживач перестав
  читати (скасування, таймаут), `close()` генератора закриває HTTP-
  відповідь, і провайдер перестає генерувати — недочитані токени
  здебільшого не оплачуються.
"""

import time
from typing import Iterator

import openai

from .base import Chunk, ProviderError, Request, Result

CONNECT_TIMEOUT = 5.0

MESSAGES = {
    "timeout": "Модель не відповіла вчасно.",
    "rate_limit": "Перевищено ліміт запитів до моделі.",
    "unavailable": "Сервіс моделі тимчасово недоступний.",
    "auth": "Немає доступу до моделі: перевірте ключ у налаштуваннях застосунку.",
    "bad_request": "Модель не прийняла запит.",
    "unknown": "Невідомий збій під час звертання до моделі.",
}


def _retry_after(exc: Exception) -> float | None:
    response = getattr(exc, "response", None)
    if response is None:
        return None
    value = response.headers.get("retry-after")
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def translate(exc: Exception) -> ProviderError:
    """Виняток SDK або мережі → `ProviderError` з видом збою."""
    if isinstance(exc, ProviderError):
        return exc
    detail = type(exc).__name__
    status = getattr(exc, "status_code", None)
    if status:
        detail += f" (HTTP {status})"
    if isinstance(exc, openai.APITimeoutError):
        kind, retryable = "timeout", True
    elif isinstance(exc, openai.RateLimitError):
        kind, retryable = "rate_limit", True
    elif isinstance(exc, openai.APIConnectionError):
        kind, retryable = "unavailable", True
    elif isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
        kind, retryable = "auth", False
    elif isinstance(exc, (openai.BadRequestError, openai.NotFoundError, openai.UnprocessableEntityError)):
        kind, retryable = "bad_request", False
    elif isinstance(exc, openai.APIStatusError) and status and status >= 500:
        kind, retryable = "unavailable", True
    else:
        kind, retryable = "unknown", False
    return ProviderError(kind, MESSAGES[kind], retryable=retryable,
                         retry_after=_retry_after(exc) if kind == "rate_limit" else None, detail=detail)


def _usage(obj) -> dict | None:
    usage = getattr(obj, "usage", None)
    if not usage:
        return None
    out = {"prompt_tokens": getattr(usage, "prompt_tokens", 0) or 0,
           "completion_tokens": getattr(usage, "completion_tokens", 0) or 0,
           "total_tokens": getattr(usage, "total_tokens", 0) or 0}
    details = getattr(usage, "prompt_tokens_details", None)
    cached = getattr(details, "cached_tokens", None) if details is not None else None
    if cached:
        out["cached_tokens"] = cached  # вхідні токени з кешу prompt провайдера — дешевші
    return out


class OpenAICompatProvider:
    """Провайдер поверх OpenAI-сумісного API."""

    name = "openai"

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float,
                 idle_timeout: float | None = None) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.idle_timeout = idle_timeout or timeout
        self._client = openai.OpenAI(base_url=base_url, api_key=api_key or "missing", max_retries=0,
                                     timeout=openai.Timeout(timeout, connect=CONNECT_TIMEOUT))

    def _params(self, request: Request) -> dict:
        return {"model": request.model or self.model, "messages": request.messages,
                "temperature": request.temperature, "max_tokens": request.max_tokens}

    def complete(self, request: Request) -> Result:
        """Отримати відповідь цілком."""
        started = time.perf_counter()
        try:
            response = self._client.chat.completions.create(**self._params(request))
        except Exception as exc:  # noqa: BLE001 — зводимо до контракту
            raise translate(exc) from None
        choice = response.choices[0]
        return Result(text=choice.message.content or "", provider=self.name,
                      model=getattr(response, "model", None) or request.model or self.model,
                      usage=_usage(response), finish_reason=choice.finish_reason,
                      elapsed=round(time.perf_counter() - started, 3))

    def stream(self, request: Request) -> Iterator[Chunk]:
        """Віддавати фрагменти відповіді в міру надходження."""
        client = self._client.with_options(timeout=openai.Timeout(self.idle_timeout, connect=CONNECT_TIMEOUT))
        try:
            response = client.chat.completions.create(**self._params(request), stream=True,
                                                      stream_options={"include_usage": True})
        except Exception as exc:  # noqa: BLE001
            raise translate(exc) from None
        try:
            for event in response:
                usage = _usage(event)
                if not event.choices:
                    if usage:
                        yield Chunk(text="", usage=usage)
                    continue
                choice = event.choices[0]
                text = getattr(choice.delta, "content", None) or ""
                if text or choice.finish_reason or usage:
                    yield Chunk(text=text, usage=usage, finish_reason=choice.finish_reason)
        except Exception as exc:  # noqa: BLE001 — обрив посеред потоку теж стає видом збою
            raise translate(exc) from None
        finally:
            response.close()
