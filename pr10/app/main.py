"""Веб-рівень застосунку: сторінка помічника оператора і JSON-ендпоінти.

Цей файл не знає ані який провайдер відповідає, ані скільки було спроб,
ані в якому потоці йде генерація — усе це в `app/gateway.py`,
`app/providers/` і `app/jobs.py`. Тут вирішується інше: що застосунок
приймає від сторінки, що віддає їй і з яким HTTP-статусом, і як події
фонової роботи стають потоком server-sent events.

Запуск із папки pr10:

    uvicorn app.main:app --reload

Далі відкрийте http://127.0.0.1:8000
"""

import json
import logging
import math
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Iterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import gateway, jobs, limits, samples

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("app.main")

app = FastAPI(title="Помічник оператора — ПР10")


# ---------------------------------------------------------------------------
# Єдиний формат помилок: {"error": {kind, message, retryable, request_id}}.
# Ідентифікатор запиту — у заголовку X-Request-ID і в журналі; ключа, тексту
# винятку SDK чи сліду стека в тілі немає ніколи.
# ---------------------------------------------------------------------------

class ApiError(Exception):
    def __init__(self, status: int, kind: str, message: str, retryable: bool = False,
                 headers: dict | None = None) -> None:
        super().__init__(message)
        self.status, self.kind, self.message, self.retryable = status, kind, message, retryable
        self.headers = headers or {}


def _rid(request: Request) -> str:
    return getattr(request.state, "request_id", None) or "-"


def _error(request: Request, status: int, kind: str, message: str, retryable: bool = False,
           headers: dict | None = None) -> JSONResponse:
    body = {"error": {"kind": kind, "message": message, "retryable": retryable, "request_id": _rid(request)}}
    return JSONResponse(body, status_code=status, headers={**(headers or {}), "X-Request-ID": _rid(request)})


@app.middleware("http")
async def request_id(request: Request, call_next):
    request.state.request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    try:
        response = await call_next(request)
    except Exception:  # noqa: BLE001
        log.exception("unhandled [%s] %s %s", request.state.request_id, request.method, request.url.path)
        return _error(request, 500, "internal", "Внутрішня помилка застосунку. Спробуйте ще раз.", True)
    response.headers["X-Request-ID"] = request.state.request_id
    return response


@app.exception_handler(ApiError)
async def on_api_error(request: Request, exc: ApiError):
    log.info("api error [%s] %s %s", _rid(request), exc.status, exc.kind)
    return _error(request, exc.status, exc.kind, exc.message, exc.retryable, exc.headers)


@app.exception_handler(RequestValidationError)
async def on_validation(request: Request, exc: RequestValidationError):
    return _error(request, 400, "bad_request", "Неправильний запит: перевірте поля request_id і client.")


@app.exception_handler(StarletteHTTPException)
async def on_http(request: Request, exc: StarletteHTTPException):
    kind = "not_found" if exc.status_code == 404 else "bad_request" if exc.status_code < 500 else "internal"
    return _error(request, exc.status_code, kind, "Немає такого ресурсу." if exc.status_code == 404 else str(exc.detail))

INDEX_PAGE = Path(__file__).parent / "templates" / "index.html"


class DraftIn(BaseModel):
    """Замовлення чернетки зі сторінки.

    `request_id` — яке звернення зі зразків. `client` — ідентифікатор
    клієнта сторінки для обмеження частоти; у справжньому застосунку
    його взяв би із сесії веб-рівень, а не сторінка.
    """

    request_id: str
    client: str = "anonymous"


def draft_to_dict(draft: jobs.Draft) -> dict:
    """Знімок чернетки для сторінки — без журналу подій."""
    data = asdict(draft)
    data["events"] = len(draft.events)
    return data


@app.get("/", response_class=HTMLResponse)
def page() -> str:
    """Віддати сторінку."""
    return INDEX_PAGE.read_text(encoding="utf-8")


@app.get("/api/health")
def api_health() -> dict:
    """Чинні налаштування — щоб сторінка показала, хто відповідає і які
    обмеження діють. Ключа тут немає."""
    return {"gateway": gateway.settings(), "limits": limits.settings()}


@app.get("/api/requests")
def api_requests() -> list[dict]:
    """Зразки звернень для вибору на сторінці."""
    return [samples.public(s) for s in samples.all_samples()]


@app.post("/api/drafts", status_code=202)
def api_create(payload: DraftIn) -> dict:
    """Замовити чернетку. Повертає її стан одразу, не чекаючи на
    генерацію; далі сторінка слухає події.

    Невідоме звернення — 404; вичерпаний ліміт — 429 з `Retry-After`;
    не вдалося запустити фонову роботу — 503. Збій провайдера сюди не
    доходить — він стається пізніше, у фоні, і стає подією `error`.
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
        return draft_to_dict(jobs.start(sample, payload.client))
    except Exception:  # noqa: BLE001 — не вдалося навіть запустити: дозвіл повертаємо
        limits.release(payload.client)
        log.exception("start failed")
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
    """Скасувати генерацію: невідома чернетка — 404, уже завершена — 409.
    Відповідь — знімок; кінцевий статус `cancelled` прийде подією, коли
    фонова робота зупиниться (між фрагментами чи спробами)."""
    try:
        return draft_to_dict(jobs.cancel(draft_id))
    except jobs.JobNotFound:
        raise ApiError(404, "not_found", "Такої чернетки немає.") from None
    except jobs.JobConflict as exc:
        raise ApiError(409, "already_finished", f"Чернетка вже завершена (стан: {exc}) — скасовувати нічого.") from None
