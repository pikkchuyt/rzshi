"""Справжній провайдер: будь-який OpenAI-сумісний API (Gemini у режимі
сумісності, OpenAI, Ollama, LM Studio) — різняться лише `LLM_BASE_URL`,
`LLM_API_KEY`, `LLM_MODEL` у конфігурації.

Рішення (перенесено з ПР10–ПР11):

* повтори SDK вимкнено (`max_retries=0`) — повторює шлюз, який знає про
  дедлайн запиту; інакше 3 спроби шлюзу × 2 повтори SDK = 9 звертань;
* таймаут читання потоку = таймаут бездіяльності: зависле з'єднання
  обривається на рівні сокета, а не лише в шлюзі;
* винятки SDK → види контракту (`translate`); у `detail` — лише тип винятку
  й HTTP-статус; ключ і текст запиту не потрапляють нікуди;
* структурований вихід: `LLM_SCHEMA_MODE=json_schema` — строгий
  `response_format` зі схемою (найсильніший спосіб, який приймає Gemini
  через OpenAI-сумісний API); `json_object` — JSON без схеми, схема — в
  інструкції (запасний режим для провайдерів, що не приймають схему);
* Gemini в OpenAI-сумісному режимі бере лише ОСТАННЄ системне повідомлення
  (виявлено в ПР3–ПР6) — тому всі системні частини зливаються в одну.
"""

from __future__ import annotations

from typing import Iterator

import openai

from .base import Chunk, ProviderError, Request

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
    if isinstance(exc, ProviderError):
        return exc
    detail = type(exc).__name__
    status = getattr(exc, "status_code", None)
    if status:
        detail += f" (HTTP {status})"
    text = str(exc).lower() + " " + str(getattr(exc, "body", "") or "").lower()
    response = getattr(exc, "response", None)
    if response is not None:
        try:
            text += " " + response.text.lower()[:2000]
        except Exception:  # noqa: BLE001 — потік відповіді вже закрито
            pass
    if isinstance(exc, openai.RateLimitError) and ("per day" in text or "perday" in text):
        detail += " daily quota"  # денна квота ключа: повтор сьогодні не допоможе
    if isinstance(exc, openai.BadRequestError) and ("api key" in text or "api_key" in text or "apikey" in text):
        # Gemini відповідає на неправильний ключ кодом 400 (API_KEY_INVALID), а не 401
        return ProviderError("auth", MESSAGES["auth"], detail=detail + " api key invalid")
    if isinstance(exc, openai.APITimeoutError):
        kind = "timeout"
    elif isinstance(exc, openai.RateLimitError):
        kind = "rate_limit"
    elif isinstance(exc, openai.APIConnectionError):
        kind = "unavailable"
    elif isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
        kind = "auth"
    elif isinstance(exc, (openai.BadRequestError, openai.NotFoundError, openai.UnprocessableEntityError)):
        kind = "bad_request"
    elif isinstance(exc, openai.InternalServerError) or (isinstance(exc, openai.APIStatusError) and status
                                                          and status >= 500):
        kind = "unavailable"
    else:
        kind = "unknown"
    return ProviderError(kind, MESSAGES[kind], retry_after=_retry_after(exc) if kind == "rate_limit" else None,
                         detail=detail)


def merge_system(messages: list[dict]) -> list[dict]:
    system = [m["content"] for m in messages if m["role"] == "system"]
    rest = [m for m in messages if m["role"] != "system"]
    return ([{"role": "system", "content": "\n\n".join(system)}] if system else []) + rest


def _usage(obj) -> dict | None:
    usage = getattr(obj, "usage", None)
    if not usage:
        return None
    return {"prompt_tokens": getattr(usage, "prompt_tokens", 0) or 0,
            "completion_tokens": getattr(usage, "completion_tokens", 0) or 0}


class OpenAICompatProvider:
    name = "openai"

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float, idle_timeout: float,
                 schema_mode: str = "json_schema") -> None:
        self.model = model
        self.idle_timeout = idle_timeout
        self.schema_mode = schema_mode
        self._client = openai.OpenAI(base_url=base_url, api_key=api_key or "missing", max_retries=0,
                                     timeout=openai.Timeout(timeout, connect=CONNECT_TIMEOUT))

    def params(self, request: Request) -> dict:
        p = {"model": request.model or self.model, "messages": merge_system(request.messages),
             "temperature": request.temperature, "max_tokens": request.max_tokens}
        rf = request.response_format
        if rf:
            if self.schema_mode == "json_schema":
                p["response_format"] = {"type": "json_schema",
                                        "json_schema": {"name": rf["name"], "schema": rf["schema"], "strict": True}}
            else:
                p["response_format"] = {"type": "json_object"}
        return p

    def stream(self, request: Request) -> Iterator[Chunk]:
        client = self._client.with_options(timeout=openai.Timeout(self.idle_timeout, connect=CONNECT_TIMEOUT))
        try:
            response = client.chat.completions.create(**self.params(request), stream=True,
                                                      stream_options={"include_usage": True})
        except Exception as exc:  # noqa: BLE001 — зводимо до контракту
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
