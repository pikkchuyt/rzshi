"""Веб-рівень застосунку: сторінка помічника оператора і JSON-ендпоінти.

Відносно ПР10 тут додано:

* проміжний шар `request_context`: кожному HTTP-запиту — ідентифікатор
  у `telemetry.request_id_var`, у відповіді — заголовок `X-Request-ID`,
  у журналі — запис `http.request` з методом, шляхом, статусом і
  тривалістю. Ідентифікатор, який клієнт прислав у тому самому
  заголовку, береться, якщо він схожий на ідентифікатор;
* `fresh` у замовленні чернетки — обійти кеш (кнопка «Повторити»);
* `GET /api/usage` — стан бюджету й кешу для сторінки;
* `/api/health` віддає ще й версію prompt, налаштування кешу й ліміту.

Обробники помилок перенесено з ПР10: єдиний формат, `request_id` з
`telemetry.request_id_var` у тілі й заголовку; необроблений виняток
теж іде через обробник (500 у тому самому форматі, слід стека — лише в
журнал). Бюджет тут не перевіряється — див. коментар нижче.

Запуск із папки pr11:

    uvicorn app.main:app --reload

Далі відкрийте http://127.0.0.1:8000
"""

import json
import logging
import re
import time
from dataclasses import asdict
from pathlib import Path
from typing import Iterator

import math

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import budget, cache, costs, drafting, gateway, jobs, limits, samples, telemetry

telemetry.setup()
log = logging.getLogger("app.http")

app = FastAPI(title="Помічник оператора — ПР11")

INDEX_PAGE = Path(__file__).parent / "templates" / "index.html"

# Ідентифікатор, який прислав клієнт, приймаємо лише в такому вигляді:
# у журнал не має потрапити довільний рядок із заголовка.
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{4,64}$")


class DraftIn(BaseModel):
    """Замовлення чернетки зі сторінки.

    `request_id` — яке звернення зі зразків. `client` — ідентифікатор
    клієнта сторінки для обмеження частоти. `fresh` — оминути кеш:
    оператор хоче іншу чернетку, а не ту саму.
    """

    request_id: str
    client: str = "anonymous"
    fresh: bool = False


@app.middleware("http")
async def request_context(request: Request, call_next):
    """Ідентифікатор запиту в контексті й у відповіді; запис про запит у
    журнал. Для потоку подій тривалість — до початку відповіді, не до
    кінця потоку."""
    incoming = request.headers.get("x-request-id", "")
    request_id = incoming if _REQUEST_ID.match(incoming) else telemetry.new_request_id()
    token = telemetry.request_id_var.set(request_id)
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    except Exception:
        log.exception("http.unhandled", extra={"method": request.method, "path": request.url.path})
        raise
    finally:
        # Опитування стану (GET 2xx) — DEBUG: інакше replay і сторінка дають сотні
        # однакових записів (у першому прогоні — 619 з 1331). Зміни, помилки — INFO.
        quiet = request.method == "GET" and status < 400
        log.log(logging.DEBUG if quiet else logging.INFO, "http.request", extra={
            "method": request.method,
            "path": request.url.path,
            "status": status,
            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
        })
        telemetry.request_id_var.reset(token)


# ---------------------------------------------------------------------------
# Єдиний формат помилок (з ПР10) + request_id з контексту в тілі.
# Бюджет у веб-рівні НЕ перевіряється: тоді відмова зачепила б і влучання
# в кеш, яке безкоштовне. Відмова через бюджет приходить подією `error`
# виду `budget` одразу (шлюз перевіряє його до звертання до провайдера),
# а панель на сторінці (`/api/usage`) показує «вичерпано» заздалегідь.
# ---------------------------------------------------------------------------

class ApiError(Exception):
    def __init__(self, status: int, kind: str, message: str, retryable: bool = False,
                 headers: dict | None = None) -> None:
        super().__init__(message)
        self.status, self.kind, self.message, self.retryable = status, kind, message, retryable
        self.headers = headers or {}


def _error(status: int, kind: str, message: str, retryable: bool = False, headers: dict | None = None):
    rid = telemetry.request_id_var.get()
    body = {"error": {"kind": kind, "message": message, "retryable": retryable, "request_id": rid}}
    return JSONResponse(body, status_code=status, headers={**(headers or {}), **({"X-Request-ID": rid} if rid else {})})


@app.exception_handler(ApiError)
async def on_api_error(request: Request, exc: ApiError):
    log.info("http.error", extra={"status": exc.status, "kind": exc.kind, "path": request.url.path})
    return _error(exc.status, exc.kind, exc.message, exc.retryable, exc.headers)


@app.exception_handler(RequestValidationError)
async def on_validation(request: Request, exc: RequestValidationError):
    return _error(400, "bad_request", "Неправильний запит: перевірте поля request_id, client, fresh.")


@app.exception_handler(StarletteHTTPException)
async def on_http(request: Request, exc: StarletteHTTPException):
    kind = "not_found" if exc.status_code == 404 else "bad_request" if exc.status_code < 500 else "internal"
    return _error(exc.status_code, kind, "Немає такого ресурсу." if exc.status_code == 404 else str(exc.detail))


@app.exception_handler(Exception)
async def on_unhandled(request: Request, exc: Exception):
    log.exception("http.unhandled", extra={"method": request.method, "path": request.url.path})
    return _error(500, "internal", "Внутрішня помилка застосунку. Спробуйте ще раз.", True)


def draft_to_dict(draft: jobs.Draft) -> dict:
    """Знімок чернетки для сторінки — без журналу подій."""
    data = asdict(draft)
    data["events"] = len(draft.events)
    data.pop("http_request_id", None)
    return data


def _or_pending(fn) -> dict:
    """Поки модуль — заготовка, сторінка має про це дізнатися, а не
    отримати 500."""
    try:
        return fn()
    except NotImplementedError as exc:
        return {"pending": str(exc)}


@app.get("/", response_class=HTMLResponse)
def page() -> str:
    """Віддати сторінку."""
    return INDEX_PAGE.read_text(encoding="utf-8")


@app.get("/api/health")
def api_health() -> dict:
    """Чинні налаштування — щоб сторінка показала, хто відповідає, яка
    версія prompt і які обмеження діють. Ключа тут немає."""
    return {
        "gateway": gateway.settings(),
        "limits": limits.settings(),
        "cache": cache.settings(),
        "budget": budget.settings(),
        "prompt_version": getattr(drafting, "PROMPT_VERSION", None),
        "log_file": telemetry.settings()["log_file"],
    }


@app.get("/api/usage")
def api_usage() -> dict:
    """Стан витрат і кешу — для панелі на сторінці."""
    return {
        "budget": _or_pending(budget.status),
        "cache": _or_pending(cache.stats),
        "pricing": costs.settings(),
    }


@app.get("/api/requests")
def api_requests() -> list[dict]:
    """Зразки звернень для вибору на сторінці."""
    return [samples.public(s) for s in samples.all_samples()]


@app.post("/api/drafts", status_code=202)
def api_create(payload: DraftIn) -> dict:
    """Замовити чернетку. Повертає її стан одразу, не чекаючи на
    генерацію; далі сторінка слухає події.

    Збої тут не оброблено — як і в ПР10: невідоме звернення, вичерпаний
    ліміт частоти (`limits.RateLimited`), вичерпаний бюджет
    (`budget.BudgetExceeded`, якщо перевіряєте його тут), збій запуску
    фонової роботи — усе це поки що закінчується помилкою 500. Формат
    тіла, статус, заголовок `Retry-After`, `request_id` у тілі —
    вирішуєте ви.
    """
    sample = samples.get(payload.request_id)
    if sample is None:
        raise ApiError(404, "unknown_request", f"Звернення «{payload.request_id}» не знайдено.")
    try:
        limits.acquire(payload.client)
    except limits.RateLimited as exc:
        wait = max(1, math.ceil(exc.retry_after))
        raise ApiError(429, "rate_limited", f"Забагато замовлень за хвилину. Спробуйте через {wait} с.",
                       retryable=True, headers={"Retry-After": str(wait)}) from None
    try:
        return draft_to_dict(jobs.start(sample, payload.client, fresh=payload.fresh))
    except Exception:  # noqa: BLE001
        limits.release(payload.client)
        log.exception("draft.start_failed")
        raise ApiError(503, "unavailable", "Не вдалося запустити генерацію. Спробуйте ще раз.", True) from None


@app.get("/api/drafts")
def api_drafts() -> list[dict]:
    """Останні чернетки, нові першими."""
    return [draft_to_dict(d) for d in jobs.list_drafts()]


@app.get("/api/drafts/{draft_id}")
def api_draft(draft_id: str) -> dict:
    """Знімок однієї чернетки; невідомий номер — 404."""
    draft = jobs.get(draft_id)
    if draft is None:
        raise ApiError(404, "not_found", "Такої чернетки немає (можливо, застосунок перезапускали).")
    return draft_to_dict(draft)


@app.get("/api/drafts/{draft_id}/events")
def api_events(draft_id: str, request: Request) -> StreamingResponse:
    """Потік подій чернетки у форматі server-sent events.

    Браузер при обриві зʼєднання перепідключається сам і надсилає
    заголовок `Last-Event-ID` — звідси продовжуємо, не повторюючи
    віддане. Порожній коментар раз на кілька секунд тримає зʼєднання
    живим; якщо клієнт відключився, спроба записати в нього завершує
    генератор.
    """
    if jobs.get(draft_id) is None:
        raise ApiError(404, "not_found", "Такої чернетки немає (можливо, застосунок перезапускали).")
    try:
        since = int(request.headers.get("last-event-id") or 0)
    except ValueError:
        since = 0

    def stream() -> Iterator[str]:
        for event in jobs.subscribe(draft_id, since):
            if event is None:
                yield ": ping\n\n"
                continue
            data = json.dumps(event["data"], ensure_ascii=False)
            yield f"id: {event['id']}\nevent: {event['event']}\ndata: {data}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/drafts/{draft_id}/cancel")
def api_cancel(draft_id: str) -> dict:
    """Скасувати генерацію: невідома — 404, уже завершена — 409."""
    try:
        return draft_to_dict(jobs.cancel(draft_id))
    except jobs.JobNotFound:
        raise ApiError(404, "not_found", "Такої чернетки немає.") from None
    except jobs.JobConflict as exc:
        raise ApiError(409, "already_finished", f"Чернетка вже завершена (стан: {exc}) — скасовувати нічого.") from None
