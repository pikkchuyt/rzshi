"""Веб-рівень застосунку: сторінка помічника і JSON-ендпоінти.

Цей файл не знає ані як шукаються фрагменти, ані як збирається контекст,
ані якою моделлю й за якою інструкцією отримано відповідь — усе це
лишається в `app/retrieval.py`, `app/llm.py`, `app/schema.py` і
поєднується в `app/rag.py`. Тут вирішується інше: що застосунок приймає
від сторінки, що віддає їй і з яким HTTP-статусом.

Індекс будується заздалегідь командою `python ingest.py` (з папки pr6),
а тут лише читається при старті — як у ПР5.

Запуск із папки pr6:

    uvicorn app.main:app --reload

Далі відкрийте http://127.0.0.1:8000
"""

import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from . import access, embeddings, index, keyword, llm, rag

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("app.main")

INDEX_PAGE = Path(__file__).parent / "templates" / "index.html"
MAX_QUESTION_CHARS = 1000
# Сторінка може обирати лише ці поля; аудиторію й статус вирішує код.
USER_FILTERS = ("product", "category")


@asynccontextmanager
async def lifespan(app_: FastAPI):
    load_indexes()
    yield


app = FastAPI(title="Помічник за базою знань — ПР6", lifespan=lifespan)


class AskRequest(BaseModel):
    """`filters` — лише те, що користувач обирає (товар, категорія)."""

    question: str
    filters: dict = {}


class ApiError(Exception):
    def __init__(self, status: int, detail: str, headers: dict | None = None):
        super().__init__(detail)
        self.status, self.detail, self.headers = status, detail, headers or {}


@app.exception_handler(ApiError)
async def on_api_error(request: Request, exc: ApiError):
    return JSONResponse(status_code=exc.status, content={"detail": exc.detail}, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def on_validation_error(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"detail": "Некоректний запит: очікується "
                                                            "{\"question\": \"…\", \"filters\": {…}}."})


def hit_to_dict(hit: index.Hit) -> dict:
    return {"score": round(hit.score, 4), "text": hit.chunk.text, "source": hit.chunk.source,
            "metadata": hit.chunk.metadata}


def answer_to_dict(result: rag.Answer) -> dict:
    """Клієнтові — відповідь і процитовані джерела; `retrieved`, `checks`, `notes` — службове."""
    return {
        "answer": result.text,
        "found": result.found,
        "coverage": result.coverage,
        "sources": [{"ref": s.ref, "score": round(s.score, 4), "source": s.chunk.source,
                     "metadata": s.chunk.metadata, "text": s.chunk.text} for s in result.sources],
        "retrieved": [hit_to_dict(h) for h in result.retrieved],
        "model": result.model,
        "elapsed": result.elapsed,
        "usage": result.usage,
        "checks": result.checks,
        "notes": result.notes,
    }


def load_indexes() -> None:
    app.state.index = None
    app.state.keyword_index = None
    app.state.index_error = None
    try:
        app.state.index = index.load(expect=embeddings.describe())
    except index.IndexError_ as exc:
        app.state.index_error = str(exc)
        log.warning("Індекс не завантажено: %s", exc)
        return
    app.state.keyword_index = keyword.build(app.state.index.chunks)


@app.get("/", response_class=HTMLResponse)
def page() -> str:
    return INDEX_PAGE.read_text(encoding="utf-8")


@app.get("/api/status")
def api_status() -> dict:
    idx = app.state.index
    if idx is None:
        return {"ready": False, "hint": app.state.index_error or "індекс не збудовано — виконайте python ingest.py"}
    return {"ready": True, "chunks": len(idx), "documents": len({c.source for c in idx.chunks}),
            "model": idx.model_name, "llm": llm.MODEL, "threshold": index.SIMILARITY_THRESHOLD}


@app.post("/api/ask")
def api_ask(payload: AskRequest) -> dict:
    """Відповідь із джерелами або зрозуміла помилка.

    422 — порожнє / задовге питання, невідоме поле фільтра (зокрема
    audience/status — їх сторінка не обирає); 503 — немає індексу або моделі
    ембедінгів, сервіс LLM недоступний; 429 / 504 / 502 — як у ПР3–ПР4.
    """
    request_id = uuid.uuid4().hex[:8]
    question = (payload.question or "").strip()
    if not question:
        raise ApiError(422, "Питання порожнє — напишіть, що вас цікавить.")
    if len(question) > MAX_QUESTION_CHARS:
        raise ApiError(422, f"Питання задовге: до {MAX_QUESTION_CHARS} символів.")
    unknown = [k for k in payload.filters if k not in USER_FILTERS]
    if unknown:
        raise ApiError(422, f"Фільтр за полем «{unknown[0]}» недоступний; доступні: {', '.join(USER_FILTERS)}.")
    if app.state.index is None:
        raise ApiError(503, app.state.index_error or "Індекс не збудовано — виконайте python ingest.py.")
    try:
        result = rag.answer(question, app.state.index, app.state.keyword_index, filters=payload.filters or None)
    except (index.FilterError, access.AccessDenied) as exc:
        raise ApiError(422, f"Фільтр: {exc}") from exc
    except embeddings.EmbeddingError as exc:
        log.error("[%s] ембедінги: %s", request_id, exc)
        raise ApiError(503, "Пошук тимчасово недоступний (модель ембедінгів).") from exc
    except llm.LLMError as exc:
        log.error("[%s] %s: %s", request_id, type(exc).__name__, exc.detail)
        headers = {"Retry-After": str(int(exc.retry_after))} if exc.retry_after else None
        raise ApiError(exc.status, exc.user_message, headers) from exc
    log.info("[%s] found=%s coverage=%s sources=%s retrieved=%d tokens=%s elapsed=%s checks=%s",
             request_id, result.found, result.coverage, [s.ref for s in result.sources], len(result.retrieved),
             result.usage, result.elapsed, result.checks)
    return answer_to_dict(result)
