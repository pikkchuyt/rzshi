"""Веб-рівень застосунку: сторінка пошуку і JSON-ендпоінти.

Цей файл не знає ані якою моделлю отримано вектори, ані як влаштований
індекс, ані як ранжує пошук за словами — усе це лишається в модулях
`app/embeddings.py`, `app/index.py`, `app/keyword.py`. Тут вирішується
інше: що застосунок приймає від сторінки, що віддає їй і з яким
HTTP-статусом.

Індекс будується заздалегідь командою `python ingest.py` (з папки pr5),
а тут лише читається при старті.

Запуск із папки pr5:

    uvicorn app.main:app --reload

Далі відкрийте http://127.0.0.1:8000
"""

import logging
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from . import access, embeddings, index, keyword

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app.main")

from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(app_: FastAPI):
    load_indexes()
    yield


app = FastAPI(title="Пошук у базі знань — ПР5", lifespan=lifespan)

INDEX_PAGE = Path(__file__).parent / "templates" / "index.html"
MODES = ("semantic", "keyword", "both")
MAX_QUERY_CHARS = 500


class SearchRequest(BaseModel):
    """Те, що надсилає сторінка (див. опис полів у каркасі)."""

    query: str
    mode: str = "both"
    top_k: int = index.DEFAULT_TOP_K
    filters: dict = {}
    threshold: float | None = None


class ApiError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


@app.exception_handler(ApiError)
async def on_api_error(request: Request, exc: ApiError):
    return JSONResponse(status_code=exc.status, content={"detail": exc.detail})


@app.exception_handler(RequestValidationError)
async def on_validation_error(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"detail": "Некоректний запит: перевірте поля query, mode, "
                                                            "top_k (ціле), filters (обʼєкт), threshold (число)."})


def hit_to_dict(hit: index.Hit) -> dict:
    """Перетворити влучення на те, що піде на сторінку."""
    return {"score": round(hit.score, 4), "text": hit.chunk.text, "source": hit.chunk.source,
            "metadata": hit.chunk.metadata}


def load_indexes() -> None:
    """Прочитати збудований індекс; без нього застосунок стартує й пояснює, що робити."""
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
    log.info("Індекс: %d фрагментів, модель %s", len(app.state.index), app.state.index.model_name)


@app.get("/", response_class=HTMLResponse)
def page() -> str:
    return INDEX_PAGE.read_text(encoding="utf-8")


@app.get("/api/status")
def api_status() -> dict:
    idx = app.state.index
    if idx is None:
        return {"ready": False, "hint": app.state.index_error or
                "індекс не збудовано — виконайте python ingest.py і перезапустіть застосунок"}
    sources = {chunk.source for chunk in idx.chunks}
    return {"ready": True, "chunks": len(idx), "documents": len(sources), "model": idx.model_name,
            "created": idx.extra.get("created"), "threshold": index.SIMILARITY_THRESHOLD,
            "stemming": keyword.STEMMING}


@app.post("/api/search")
def api_search(payload: SearchRequest) -> dict:
    """Пошук обома способами; зрозумілі помилки замість 500.

    | Ситуація | Статус |
    |---|---|
    | порожній / задовгий запит, невідомий режим, top_k або поріг поза межами, невідоме поле фільтра | 422 |
    | фільтр audience: персонал на публічному сервері | 403 |
    | індекс не збудовано / збудовано іншою моделлю | 503 |
    | модель ембедінгів не завантажилась | 503 |
    """
    query = (payload.query or "").strip()
    if not query:
        raise ApiError(422, "Запит порожній — введіть, що шукати.")
    if len(query) > MAX_QUERY_CHARS:
        raise ApiError(422, f"Запит задовгий: до {MAX_QUERY_CHARS} символів.")
    if payload.mode not in MODES:
        raise ApiError(422, f"Невідомий режим «{payload.mode}»; доступні: {', '.join(MODES)}.")
    if not 1 <= payload.top_k <= index.MAX_TOP_K:
        raise ApiError(422, f"Кількість результатів — від 1 до {index.MAX_TOP_K}.")
    if payload.threshold is not None and not -1.0 <= payload.threshold <= 1.0:
        raise ApiError(422, "Поріг схожості — число від -1 до 1.")
    idx = app.state.index
    if idx is None:
        raise ApiError(503, app.state.index_error or "Індекс не збудовано — виконайте python ingest.py.")
    try:
        index.check_filters(payload.filters)
        filters, notes = access.apply(payload.filters)
    except index.FilterError as exc:
        raise ApiError(422, f"Фільтр: {exc}.") from exc
    except access.AccessDenied as exc:
        raise ApiError(403, str(exc)) from exc

    threshold = payload.threshold if payload.threshold is not None else index.SIMILARITY_THRESHOLD
    result: dict = {"query": query, "semantic": None, "keyword": None, "elapsed": {},
                    "filters": filters, "threshold": threshold, "notes": notes}

    if payload.mode in ("semantic", "both"):
        started = time.perf_counter()
        try:
            vector = embeddings.embed_query(query)
        except embeddings.EmbeddingError as exc:
            log.error("Модель ембедінгів: %s", exc)
            raise ApiError(503, "Модель ембедінгів недоступна — див. журнал сервера.") from exc
        encoded = time.perf_counter()
        try:
            hits = index.search(idx, vector, top_k=payload.top_k, filters=filters, threshold=threshold)
        except index.IndexMismatch as exc:
            raise ApiError(503, str(exc)) from exc
        done = time.perf_counter()
        # Час семантичного пошуку включає кодування запиту: користувач чекає саме стільки.
        result["elapsed"]["semantic"] = done - started
        result["elapsed"]["semantic_encode"] = encoded - started
        result["semantic"] = [hit_to_dict(h) for h in hits]

    if payload.mode in ("keyword", "both"):
        started = time.perf_counter()
        hits = keyword.search(app.state.keyword_index, query, top_k=payload.top_k, filters=filters)
        result["elapsed"]["keyword"] = time.perf_counter() - started
        result["keyword"] = [hit_to_dict(h) for h in hits]

    return result
