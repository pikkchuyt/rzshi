"""Веб-рівень застосунку: сторінка із завантаженням файлу і JSON-ендпоінт.

Цей файл не знає про `ultralytics`, ваги моделі й формат її «сирого»
виводу — усе це лишається в `app/detector.py`. Тут вирішується інше: що
застосунок віддає клієнтові та з яким HTTP-статусом.

    успіх                                  200  результат детекції
    порожній файл                          400  {"detail": "..."}
    файл завеликий                         413  {"detail": "..."}
    файл не є зображенням                  415  {"detail": "..."}
    файл не передано / поріг поза межами   422  стандартна відповідь FastAPI
    збій моделі                            500  {"detail": "..."}

Запуск із папки pr2:

    uvicorn app.main:app --reload

Далі відкрийте http://127.0.0.1:8000
"""

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import HTMLResponse

from . import detector

logger = logging.getLogger("uvicorn.error")

INDEX_PAGE = Path(__file__).parent / "templates" / "index.html"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 МБ — із запасом для фото з телефона


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Завантажити модель під час старту, а не на першому запиті.

    Якщо ваги недоступні, застосунок однаково стартує: сторінка відкриється,
    а запит на детекцію поверне 500 із поясненням.
    """
    try:
        detector.load_model()
    except detector.ModelError:
        logger.exception("Модель не завантажилася під час старту")
    yield


app = FastAPI(title="Детекція обʼєктів — ПР2", lifespan=lifespan)


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    """Віддати сторінку із завантаженням зображення."""
    return INDEX_PAGE.read_text(encoding="utf-8")


@app.post("/api/detect")
def api_detect(
    image: UploadFile = File(...),
    confidence: float = Query(
        detector.DEFAULT_CONFIDENCE,
        ge=detector.MIN_CONFIDENCE,
        le=detector.MAX_CONFIDENCE,
        description="Поріг упевненості: обʼєкти з меншою впевненістю відкидаються.",
    ),
):
    """Повернути знайдені на зображенні обʼєкти у форматі JSON.

    Ендпоінт синхронний (`def`, не `async def`): inference — довге
    обчислення, і FastAPI виконає його в пулі потоків, не блокуючи решту
    запитів.
    """
    # Читаємо на один байт більше за ліміт: так видно, що файл завеликий,
    # і при цьому він не потрапляє в памʼять цілком.
    content = image.file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Файл завеликий: дозволено до {MAX_UPLOAD_BYTES // (1024 * 1024)} МБ.",
        )

    try:
        return detector.detect(content, confidence=confidence)
    except detector.EmptyImageError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except detector.InvalidImageError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except detector.ModelError as exc:
        # Подробиці — у журнал сервера, користувачеві — лише загальне пояснення.
        logger.exception("Збій моделі під час детекції")
        raise HTTPException(status_code=500, detail=str(exc)) from exc
