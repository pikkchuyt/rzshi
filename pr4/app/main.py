"""Веб-рівень застосунку: сторінка діалогу і JSON-ендпоінт.

Цей файл не знає ані про провайдера моделі, ані про склад запиту, ані
про схему — це в `app/llm.py` і `app/schema.py`. Тут: що приймається від
сторінки, що їй віддається і з яким HTTP-статусом.

Запуск із папки pr4:   uvicorn app.main:app --reload

Збої й статуси — як у ПР3 (422 ввід, 429 ліміт, 504 таймаут, 503
недоступність, 502 ключ). Новий збій — невалідна відповідь моделі — НЕ
дає помилки: `llm.ask` повторює запит, а якщо й повтор невалідний,
повертає безпечну відповідь із передачею оператору (200, `fallback: true`).
Клієнт бачить зрозумілий текст, а не сирий JSON моделі; факт — у журналі.
"""

import logging
import os
import uuid
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from . import llm
from .conversation import store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("app.main")

app = FastAPI(title="Помічник служби підтримки — ПР4")

INDEX_PAGE = Path(__file__).parent / "templates" / "index.html"
CONTEXT_FILE = Path(os.getenv("CONTEXT_FILE") or Path(__file__).parent.parent / "context.md")


class Turn(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    """Те, що надсилає сторінка.

    `conversation_id` — ідентифікатор розмови, виданий сервером. `history`
    приймається для сумісності, але НЕ використовується: історію веде
    сервер (див. app/conversation.py).
    """

    message: str
    conversation_id: str | None = None
    history: list[Turn] = []


class InputError(Exception):
    pass


def load_context() -> str:
    try:
        text = CONTEXT_FILE.read_text(encoding="utf-8")
    except OSError as exc:
        raise llm.LLMConfigError(f"не вдалося прочитати {CONTEXT_FILE}: {exc}") from exc
    if not text.strip():
        raise llm.LLMConfigError(f"файл правил {CONTEXT_FILE} порожній")
    return text


def validate_message(text: str) -> str:
    text = (text or "").strip()
    if not text:
        raise InputError("Повідомлення порожнє. Опишіть, будь ласка, ваше питання.")
    if len(text) > llm.MAX_INPUT_CHARS:
        raise InputError(f"Повідомлення задовге ({len(text)} символів). "
                         f"Скоротіть його до {llm.MAX_INPUT_CHARS} символів.")
    if not any(ch.isalnum() for ch in text):
        raise InputError("Повідомлення не містить тексту. Опишіть, будь ласка, ваше питання словами.")
    return text


def error_response(exc: llm.LLMError, request_id: str) -> JSONResponse:
    log.error("[%s] %s: %s", request_id, type(exc).__name__, exc.detail)
    headers = {"Retry-After": str(int(exc.retry_after))} if exc.retry_after else {}
    return JSONResponse(status_code=exc.status, headers=headers,
                        content={"detail": exc.user_message, "error": type(exc).__name__,
                                 "request_id": request_id})


@app.exception_handler(RequestValidationError)
async def on_validation_error(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"detail": "Некоректний запит: очікується JSON виду "
                                                            "{\"message\": \"текст\", \"conversation_id\": …}."})


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return INDEX_PAGE.read_text(encoding="utf-8")


@app.post("/api/chat")
def api_chat(payload: ChatRequest):
    request_id = uuid.uuid4().hex[:8]
    try:
        message = validate_message(payload.message)
    except InputError as exc:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    conv = store.get_or_create(payload.conversation_id)
    if payload.history and len(payload.history) != len(conv.turns):
        log.info("[%s] історію від клієнта проігноровано (%d реплік), на сервері — %d",
                 request_id, len(payload.history), len(conv.turns))
    try:
        outcome = llm.ask(message, conv.turns, load_context(), facts=conv.facts(),
                          previous_results=conv.results)
    except llm.LLMError as exc:
        return error_response(exc, request_id)
    except Exception:  # noqa: BLE001
        log.exception("[%s] неочікувана помилка", request_id)
        return JSONResponse(status_code=500, content={"detail": "Внутрішня помилка помічника. Спробуйте пізніше.",
                                                      "request_id": request_id})

    conv.update(message, outcome)
    log.info("[%s] conv=%s model=%s %.2fs tokens=%s/%s est=%s history=%s/%s fallback=%s handoff=%s",
             request_id, conv.id[:8], outcome["model"], outcome["elapsed"],
             outcome["usage"]["prompt_tokens"], outcome["usage"]["completion_tokens"],
             outcome["budget"]["estimate"], outcome["budget"]["history_turns_sent"],
             outcome["budget"]["history_turns_total"], outcome["fallback"], outcome["handoff"])
    return {
        "conversation_id": conv.id,
        "request_id": request_id,
        "result": outcome["result"],
        "card": conv.card,
        "model": outcome["model"],
        "elapsed": outcome["elapsed"],
        "usage": outcome["usage"],
        "budget": outcome["budget"],
        "checks": outcome["checks"],
        "fallback": outcome["fallback"],
        "schema_retries": max(0, outcome["usage"]["calls"] - 1),
    }


@app.post("/api/reset")
def api_reset(payload: dict):
    if isinstance(payload, dict) and payload.get("conversation_id"):
        store.drop(str(payload["conversation_id"]))
    return {"ok": True}
