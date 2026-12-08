"""Веб-рівень застосунку: сторінка зі зверненням і JSON-ендпоінт.

Цей файл не знає ані про провайдера моделі, ані про те, як складається
запит до неї, — усе це в `app/llm.py`. Тут вирішується інше: що застосунок
віддає клієнтові та з яким HTTP-статусом.

Запуск із папки pr3:

    uvicorn app.main:app --reload

Далі відкрийте http://127.0.0.1:8000

Відповідність збоїв і статусів:

| Ситуація                                  | Статус | Що бачить користувач                  |
|-------------------------------------------|--------|---------------------------------------|
| порожнє / задовге звернення, не той JSON  | 422    | що виправити у зверненні              |
| перевищено ліміт запитів провайдера       | 429    | зачекати й повторити (+ Retry-After)  |
| таймаут моделі                            | 504    | спробувати ще раз                     |
| сервіс моделі недоступний (5xx, мережа)   | 503    | спробувати пізніше                    |
| невірний ключ / немає доступу             | 502    | помічник не налаштований              |
| бракує налаштувань / нема context.md      | 500    | помічник не налаштований              |
| модель повернула непридатну відповідь     | 502    | не вдалося опрацювати відповідь       |

Технічний текст помилки провайдера йде лише в журнал.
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

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("app.main")

app = FastAPI(title="Помічник служби підтримки — ПР3")

INDEX_PAGE = Path(__file__).parent / "templates" / "index.html"
# Файл правил можна підмінити змінною CONTEXT_FILE — без зміни коду.
CONTEXT_FILE = Path(os.getenv("CONTEXT_FILE") or Path(__file__).parent.parent / "context.md")


class Question(BaseModel):
    """Звернення користувача."""

    question: str


class InputError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def load_context() -> str:
    """Прочитати правила організації, на підставі яких відповідає модель.

    Читаємо на кожен запит: файл маленький, а заміна правил діє одразу,
    без перезапуску застосунку.
    """
    try:
        text = CONTEXT_FILE.read_text(encoding="utf-8")
    except OSError as exc:
        raise llm.LLMConfigError(f"не вдалося прочитати {CONTEXT_FILE}: {exc}") from exc
    if not text.strip():
        raise llm.LLMConfigError(f"файл правил {CONTEXT_FILE} порожній")
    return text


def validate_question(text: str) -> str:
    text = (text or "").strip()
    if not text:
        raise InputError("Звернення порожнє. Опишіть, будь ласка, ваше питання.")
    if len(text) > llm.MAX_INPUT_CHARS:
        raise InputError(f"Звернення задовге ({len(text)} символів). "
                         f"Скоротіть його до {llm.MAX_INPUT_CHARS} символів.")
    if not any(ch.isalnum() for ch in text):
        raise InputError("Звернення не містить тексту. Опишіть, будь ласка, ваше питання словами.")
    return text


@app.exception_handler(RequestValidationError)
async def on_validation_error(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422,
                        content={"detail": "Некоректний запит: очікується JSON виду "
                                           "{\"question\": \"текст звернення\"}."})


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    """Віддати сторінку зі зверненням."""
    return INDEX_PAGE.read_text(encoding="utf-8")


@app.post("/api/ask")
def api_ask(payload: Question):
    """Повернути відповідь помічника у форматі JSON або зрозумілу помилку."""
    request_id = uuid.uuid4().hex[:8]
    try:
        question = validate_question(payload.question)
        result = llm.ask(question, load_context())
    except InputError as exc:
        return JSONResponse(status_code=422, content={"detail": exc.message})
    except llm.LLMError as exc:
        # Технічні подробиці — лише в журнал; користувачу — зрозумілий текст.
        log.error("[%s] %s: %s", request_id, type(exc).__name__, exc.detail)
        headers = {}
        if exc.retry_after:
            headers["Retry-After"] = str(int(exc.retry_after))
        return JSONResponse(status_code=exc.status, headers=headers,
                            content={"detail": exc.user_message, "error": type(exc).__name__,
                                     "request_id": request_id})
    except Exception:  # noqa: BLE001 — останній рубіж, щоб не віддати трасу
        log.exception("[%s] неочікувана помилка", request_id)
        return JSONResponse(status_code=500,
                            content={"detail": "Внутрішня помилка помічника. Спробуйте пізніше.",
                                     "request_id": request_id})
    log.info("[%s] model=%s elapsed=%.2fs attempts=%d tokens=%s finish=%s",
             request_id, result["model"], result["elapsed"], result["attempts"],
             (result["usage"] or {}).get("total_tokens"), result["finish_reason"])
    result["request_id"] = request_id
    return result
