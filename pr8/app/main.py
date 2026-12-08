"""Веб-рівень застосунку: сторінка помічника і JSON-ендпоінти.

Цей файл не знає ані які інструменти є в моделі, ані як перевіряються
аргументи, ані якою моделлю й за якою інструкцією отримано відповідь —
усе це в `app/tools.py`, `app/llm.py` і поєднується в
`app/assistant.py`. Тут вирішується інше: що застосунок приймає від
сторінки, що віддає їй і з яким HTTP-статусом.

Запуск із папки pr8:

    uvicorn app.main:app --reload

Далі відкрийте http://127.0.0.1:8000
"""

import logging
import uuid
from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from shop import service

from . import assistant, llm, tools

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("app.main")

app = FastAPI(title="Помічник клієнта — ПР8")
MAX_QUESTION_CHARS = 1000


@app.exception_handler(RequestValidationError)
async def on_validation_error(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"detail": "Некоректний запит: потрібні customer_id і question."})

INDEX_PAGE = Path(__file__).parent / "templates" / "index.html"


class AskRequest(BaseModel):
    """Те, що надсилає сторінка.

    `customer_id` — клієнт, обраний на сторінці. Тут він заміняє вхід у
    кабінет: у справжньому застосунку веб-рівень узяв би його із сесії
    після автентифікації, а не з тіла запиту.
    """

    customer_id: str
    question: str


def answer_to_dict(result: assistant.Answer) -> dict:
    """Перетворити результат циклу на те, що піде на сторінку."""
    return {
        "answer": result.text,
        "calls": [asdict(call) for call in result.calls],
        "rounds": result.rounds,
        "stopped": result.stopped,
        "model": result.model,
        "elapsed": result.elapsed,
        "usage": result.usage,
    }


@app.get("/", response_class=HTMLResponse)
def page() -> str:
    """Віддати сторінку помічника."""
    return INDEX_PAGE.read_text(encoding="utf-8")


@app.get("/api/customers")
def api_customers() -> list[dict]:
    """Клієнти, від імені яких можна «увійти» на сторінці."""
    return service.list_customers()


@app.get("/api/tools")
def api_tools() -> list[dict]:
    """Описи інструментів у тому вигляді, в якому їх бачить модель."""
    return tools.specs()


@app.post("/api/reset")
def api_reset() -> dict:
    """Повернути дані магазину до початкового стану: створені повернення
    й скасування зникають. Зручно між прогонами перевірки."""
    service.reset()
    return {"ok": True}


@app.post("/api/ask")
def api_ask(payload: AskRequest) -> dict:
    """Відповісти на питання клієнта й повернути журнал викликів.

    Сторінка очікує обʼєкт із полями `answer`, `calls`, `rounds`,
    `stopped`, `model`, `elapsed`, `usage` — див. `answer_to_dict`.

    Збої тут не оброблено. Порожнє питання, невідомий клієнт, таймаут
    або ліміт моделі, недоступний сервіс магазину — усе це поки що
    закінчується помилкою 500. Який статус і яке повідомлення має
    отримати сторінка в кожному випадку — вирішуєте ви. Зверніть увагу:
    не кожна помилка інструмента — помилка запиту.
    """
    request_id = uuid.uuid4().hex[:8]
    question = (payload.question or "").strip()
    if not question:
        return JSONResponse(status_code=422, content={"detail": "Питання порожнє."})
    if len(question) > MAX_QUESTION_CHARS:
        return JSONResponse(status_code=422, content={"detail": f"Питання задовге: до {MAX_QUESTION_CHARS} символів."})
    if payload.customer_id not in {c["customer_id"] for c in service.list_customers()}:
        return JSONResponse(status_code=401, content={"detail": "Невідомий клієнт — увійдіть у кабінет."})
    try:
        result = assistant.answer(question, payload.customer_id)
    except llm.LLMError as exc:
        # Збій моделі — збій запиту. Збій сервісу магазину — НІ: він
        # повертається моделі як результат інструмента, і вона пояснює його.
        log.error("[%s] %s: %.300s", request_id, type(exc).__name__, exc.detail)
        headers = {"Retry-After": str(int(exc.retry_after))} if exc.retry_after else {}
        return JSONResponse(status_code=exc.status, headers=headers,
                            content={"detail": exc.user_message, "request_id": request_id})
    log.info("[%s] %s rounds=%d stopped=%s calls=%s tokens=%s", request_id, payload.customer_id, result.rounds,
             result.stopped, [(c.name, c.status) for c in result.calls], result.usage)
    return answer_to_dict(result)
