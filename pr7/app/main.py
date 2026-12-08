"""Веб-рівень застосунку: сторінка розбору рахунків і JSON-ендпоінти.

Цей файл не знає ані як готується зображення, ані якою моделлю й за
якою інструкцією вилучено поля, ані якими правилами їх перевірено — усе
це в `app/images.py`, `app/llm.py`, `app/schema.py`, `app/rules.py` і
поєднується в `app/extraction.py`. Тут вирішується інше: що застосунок
приймає від сторінки, що віддає їй і з яким HTTP-статусом.

Запуск із папки pr7:

    uvicorn app.main:app --reload

Далі відкрийте http://127.0.0.1:8000
"""

import logging
import uuid
from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import extraction, images, llm

# У журнал — лише технічне: рішення, назви правил, час, токени. Реквізити,
# суми, назви контрагентів і сира відповідь моделі в журнал НЕ пишуться:
# журнал читають ширше коло людей, ніж реєстр платежів.
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("app.main")

app = FastAPI(title="Розбір рахунків — ПР7")


@app.exception_handler(RequestValidationError)
async def on_validation_error(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"detail": "Надішліть файл зображення у полі «image»."})

INDEX_PAGE = Path(__file__).parent / "templates" / "index.html"
SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}

# Зразки віддаються як статичні файли, щоб сторінка могла їх показати й
# надіслати на розбір так само, як завантажений користувачем файл.
app.mount("/samples", StaticFiles(directory=SAMPLES_DIR), name="samples")


def result_to_dict(result: extraction.Result) -> dict:
    """Перетворити результат конвеєра на те, що піде на сторінку."""
    return {
        "decision": result.decision,
        "reasons": result.reasons,
        "document": result.document,
        "issues": [asdict(issue) for issue in result.issues],
        "image": result.image,
        "model": result.model,
        "elapsed": result.elapsed,
        "usage": result.usage,
    }


@app.get("/", response_class=HTMLResponse)
def page() -> str:
    """Віддати сторінку."""
    return INDEX_PAGE.read_text(encoding="utf-8")


@app.get("/api/samples")
def api_samples() -> dict:
    """Перелік зразків за папками: `clean`, `degraded` і, якщо є, `own`."""
    groups = {}
    for folder in sorted(p for p in SAMPLES_DIR.iterdir() if p.is_dir()):
        files = sorted(f.name for f in folder.iterdir() if f.suffix.lower() in IMAGE_SUFFIXES)
        if files:
            groups[folder.name] = files
    return groups


@app.post("/api/extract")
async def api_extract(image: UploadFile = File(...)) -> dict:
    """Розібрати документ і повернути поля, проблеми й рішення.

    Сторінка очікує обʼєкт із полями `decision`, `reasons`, `document`,
    `issues`, `image`, `model`, `elapsed`, `usage` — див. `result_to_dict`.

    Збої тут не оброблено. Порожній файл, не зображення, завеликий файл,
    таймаут або ліміт моделі, невалідна відповідь — усе це поки що
    закінчується помилкою 500. Який статус і яке повідомлення має
    отримати сторінка в кожному випадку — вирішуєте ви.
    """
    request_id = uuid.uuid4().hex[:8]
    content = await image.read(images.UPLOAD_MAX_BYTES + 1)
    try:
        result = extraction.process(content)
    except images.ImageError as exc:
        log.info("[%s] файл відхилено (%s): %s", request_id, exc.status, exc)
        return JSONResponse(status_code=exc.status, content={"detail": str(exc)})
    except llm.LLMError as exc:
        log.error("[%s] %s: %.300s", request_id, type(exc).__name__, exc.detail)
        headers = {"Retry-After": str(int(exc.retry_after))} if exc.retry_after else {}
        return JSONResponse(status_code=exc.status, headers=headers,
                            content={"detail": exc.user_message, "request_id": request_id})
    except Exception:  # noqa: BLE001
        log.exception("[%s] неочікувана помилка", request_id)
        return JSONResponse(status_code=500, content={"detail": "Внутрішня помилка. Спробуйте ще раз.",
                                                      "request_id": request_id})
    log.info("[%s] рішення=%s правила=%s час=%s токени=%s", request_id, result.decision,
             sorted({i.rule for i in result.issues}), result.elapsed, result.usage)
    return result_to_dict(result)
