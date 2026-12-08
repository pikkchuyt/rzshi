"""Підготовка зображення до надсилання моделі.

Файл, який надіслав користувач, — недовірені байти: це може бути не
зображення, зображення завбільшки 40 мегапікселів, фото, повернуте на
бік (орієнтація записана в EXIF, а не в пікселях), або знімок 300 × 200,
на якому цифр не розібрати. Модуль вирішує, що з цього можна віддати
моделі і в якому вигляді. Про модель він не знає: повертає підготовлені
байти й відомості про них, а як вкласти їх у запит — справа `app/llm.py`.

Функція `prepare` — заготовка. Рішення з розділу 2 практичної роботи:

* що вважати неприйнятним файлом і яку помилку повернути: не
  зображення, порожній файл, завеликий файл, завеликий у пікселях;
* чи враховувати орієнтацію з EXIF (фото з телефона);
* до якого розміру зменшувати і чи зменшувати взагалі — ціна зображення
  в токенах росте з роздільністю, а дрібний шрифт зі зменшенням
  зливається;
* у якому форматі надсилати: PNG без втрат чи JPEG, який менший;
* чи відсіювати завідомо непридатні знімки ще до моделі (надто малі,
  надто розмиті) — і що тоді сказати користувачеві.
"""

import io
import os
import time
from dataclasses import dataclass

from dotenv import load_dotenv
from PIL import Image, ImageOps, UnidentifiedImageError

load_dotenv()


def _env(name: str, default: str) -> str:
    value = os.getenv(name)
    return default if value is None or not value.strip() else value.strip()


UPLOAD_MAX_BYTES = int(float(_env("UPLOAD_MAX_MB", "10")) * 1024 * 1024)
IMAGE_MAX_SIDE = int(_env("IMAGE_MAX_SIDE", "1600"))
# Менше за це за довшою стороною — дрібні цифри рахунку не розібрати
# (A4 у 500 px ≈ 40 dpi): одразу просимо перезняти, не витрачаючи виклик.
# Найменший зразок, який ще має читатися, — *-lowres (396×561); 300×400 — ні.
# Остаточну межу видно з перевірки (eval): де пропуски/помилки різко ростуть.
IMAGE_MIN_SIDE = int(_env("IMAGE_MIN_SIDE", "500"))
# Захист від «декомпресійної бомби»: маленький файл на сотні мегапікселів.
IMAGE_MAX_PIXELS = int(_env("IMAGE_MAX_PIXELS", str(50_000_000)))
# png — без втрат (дрібний шрифт не «пливе»), jpeg — менший файл.
IMAGE_FORMAT = _env("IMAGE_FORMAT", "png").lower()
JPEG_QUALITY = int(_env("IMAGE_JPEG_QUALITY", "90"))
ALLOWED_FORMATS = {"PNG", "JPEG", "WEBP"}

Image.MAX_IMAGE_PIXELS = IMAGE_MAX_PIXELS


class ImageError(Exception):
    """Файл не можна віддати моделі. Повідомлення — для користувача.

    `status` — HTTP-статус, який має віддати веб-рівень: 413 для
    завеликого файлу, 415 для не зображення, 422 для непридатного знімка.
    """

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


@dataclass
class PreparedImage:
    """Зображення, готове до надсилання (`data`, `mime`) + розміри до й після."""

    data: bytes
    mime: str
    original: dict
    sent: dict
    elapsed: float = 0.0


def prepare(content: bytes) -> PreparedImage:
    """Перевірити байти й підготувати зображення для моделі.

    1. Порожній / завеликий файл → помилка (до декодування, щоб не тратити памʼять).
    2. Pillow відкриває й перевіряє (`verify`): не зображення або пошкоджене → 415.
    3. Формат — лише PNG / JPEG / WEBP; понад IMAGE_MAX_PIXELS → 413.
    4. Орієнтація з EXIF (`exif_transpose`): фото з телефона часто «лежить на боці».
    5. Замало пікселів (довша сторона < IMAGE_MIN_SIDE) → «перезніміть».
    6. Зменшення до IMAGE_MAX_SIDE за довшою стороною (LANCZOS), RGB,
       перекодування в PNG або JPEG. Більші не збільшуються.
    """
    started = time.perf_counter()
    if not content:
        raise ImageError("Файл порожній.", 422)
    if len(content) > UPLOAD_MAX_BYTES:
        raise ImageError(f"Файл завеликий: {len(content) / 1048576:.1f} МБ, "
                         f"найбільше — {UPLOAD_MAX_BYTES / 1048576:.0f} МБ.", 413)
    try:
        with Image.open(io.BytesIO(content)) as probe:
            probe.verify()
        img = Image.open(io.BytesIO(content))
        fmt = img.format
        img.load()
    except Image.DecompressionBombError as exc:
        raise ImageError("Зображення має забагато пікселів.", 413) from exc
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise ImageError("Це не зображення або файл пошкоджено. Надішліть PNG, JPEG або WEBP.", 415) from exc
    if fmt not in ALLOWED_FORMATS:
        raise ImageError(f"Формат {fmt} не підтримується. Надішліть PNG, JPEG або WEBP.", 415)
    original = {"width": img.width, "height": img.height, "bytes": len(content), "format": fmt}
    img = ImageOps.exif_transpose(img)
    if max(img.size) < IMAGE_MIN_SIDE:
        raise ImageError(f"Знімок замалий ({img.width}×{img.height}): цифри на ньому не розібрати. "
                         f"Перезніміть документ ближче або зі більшою роздільністю "
                         f"(від {IMAGE_MIN_SIDE} px за довшою стороною).", 422)
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    scale = min(1.0, IMAGE_MAX_SIDE / max(img.size))
    if scale < 1.0:
        img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
    buf = io.BytesIO()
    if IMAGE_FORMAT == "jpeg":
        img.convert("RGB").save(buf, "JPEG", quality=JPEG_QUALITY, optimize=True)
        mime = "image/jpeg"
    else:
        img.save(buf, "PNG", optimize=True)
        mime = "image/png"
    data = buf.getvalue()
    sent = {"width": img.width, "height": img.height, "bytes": len(data), "format": mime.split("/")[1].upper()}
    return PreparedImage(data, mime, original, sent, time.perf_counter() - started)
