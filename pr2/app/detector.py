"""Модуль inference: єдине місце застосунку, яке знає про модель.

Тут живуть ваги, поріг упевненості й формат «сирого» результату моделі.
Веб-рівень (`app/main.py`) отримує звідси готовий структурований список
знайдених обʼєктів і нічого не знає ані про `ultralytics`, ані про те,
у якому вигляді модель віддає рамки.

Ухвалені рішення (розділ 2 практичної роботи):

* **Завантаження ваг.** `load_model` закешована через `lru_cache`, тому ваги
  читаються один раз за час життя процесу. Веб-рівень викликає її на старті
  застосунку, щоб перший користувач не чекав на завантаження.
* **Поріг упевненості.** За замовчуванням 0.25 (стандарт Ultralytics), але його
  можна передати ззовні в межах [MIN_CONFIDENCE, MAX_CONFIDENCE] — «правильного»
  порога немає, він залежить від задачі.
* **Формат результату.** Звичайний словник зі стандартних типів Python:
  клас, упевненість і рамка в пікселях вихідного зображення (x1, y1, x2, y2).
* **Час.** Міряється лише виклик моделі (перед-обробка, прохід мережі, NMS),
  без декодування файлу й без мережі.
* **Некоректний ввід.** Порожній файл і «не зображення» — це різні помилки
  користувача, збій моделі — помилка сервера. Тому типів помилок три.

Довідка про модель: https://docs.ultralytics.com/
"""

from __future__ import annotations

import io
import threading
import time
from functools import lru_cache

WEIGHTS = "yolov8n.pt"
DEFAULT_CONFIDENCE = 0.25
MIN_CONFIDENCE = 0.05
MAX_CONFIDENCE = 0.95

# Модель не розрахована на одночасні виклики з кількох потоків, а FastAPI
# виконує синхронні ендпоінти в пулі потоків. Замок пропускає їх по одному.
_inference_lock = threading.Lock()


class DetectionError(Exception):
    """Базова помилка детекції, зрозуміла веб-рівню.

    Веб-рівень ловить саме її підкласи й вирішує, який HTTP-статус віддати.
    Текст помилки призначений для користувача, тому технічних подробиць
    (трасування, назви внутрішніх класів) у ньому немає.
    """


class EmptyImageError(DetectionError):
    """Надійшов файл нульової довжини."""


class InvalidImageError(DetectionError):
    """Файл не вдалося прочитати як зображення."""


class ModelError(DetectionError):
    """Збій на боці моделі: ваги не завантажилися або inference впав."""


@lru_cache(maxsize=1)
def load_model():
    """Повернути готову до роботи модель.

    Завантаження ваг коштує дорого (читання файлу, побудова мережі), тому
    результат кешується: перший виклик завантажує, усі наступні повертають
    той самий обʼєкт. Якщо завантаження впало, виняток не кешується — наступний
    виклик спробує ще раз.
    """
    try:
        # Імпорт усередині функції: `import ultralytics` сам триває кілька
        # секунд, і платити за нього варто там само, де й за ваги.
        from PIL import Image
        from ultralytics import YOLO

        model = YOLO(WEIGHTS)
        # «Прогрів»: найперший прохід мережі в рази повільніший за наступні
        # (ініціалізація обчислювального графа). Робимо його тут на порожній
        # картинці, щоб користувач бачив типовий час inference, а не разовий.
        model.predict(Image.new("RGB", (640, 640)), verbose=False)
        return model
    except Exception as exc:
        raise ModelError("Не вдалося завантажити модель.") from exc


def _read_image(image_bytes: bytes):
    """Перетворити байти файлу на RGB-зображення або пояснити, чому не вийшло."""
    if not image_bytes:
        raise EmptyImageError("Файл порожній.")

    # Pillow встановлюється разом з ultralytics; це деталь роботи з моделлю,
    # тому імпорт теж живе в цьому модулі.
    from PIL import Image, ImageOps

    try:
        image = Image.open(io.BytesIO(image_bytes))
        # Фото з телефона часто «лежить на боці», а правильний поворот записано
        # в EXIF. Браузер його враховує, тож і ми маємо — інакше рамки не
        # збігатимуться з тим, що бачить користувач.
        image = ImageOps.exif_transpose(image)
        return image.convert("RGB")
    except Exception as exc:
        # Ловимо все, а не лише UnidentifiedImageError: на цьому кроці працює
        # тільки декодер, тож будь-який його збій означає одне — це не
        # зображення, яке ми можемо прочитати (інший тип файлу, обірване чи
        # пошкоджене фото, надто великі розміри). До того ж ultralytics
        # підміняє Image.open, і для «не зображення» той підіймає
        # ModuleNotFoundError (шукає декодер HEIC) замість звичної помилки.
        raise InvalidImageError("Файл не є зображенням або пошкоджений.") from exc


def detect(image_bytes: bytes, confidence: float = DEFAULT_CONFIDENCE) -> dict:
    """Знайти обʼєкти на зображенні.

    Приймає байти завантаженого файлу й поріг упевненості. Повертає словник:

        {
          "count": 2,                      # скільки обʼєктів пройшло поріг
          "inference_ms": 41.3,            # час роботи моделі, мілісекунди
          "confidence_threshold": 0.25,    # поріг, з яким рахували
          "image": {"width": 810, "height": 1080},
          "objects": [
            {
              "class_id": 0,
              "class_name": "person",
              "confidence": 0.87,
              "box": {"x1": 48.5, "y1": 398.6, "x2": 245.3, "y2": 902.7}
            }
          ]
        }

    Координати рамки — пікселі вихідного зображення, лівий верхній і правий
    нижній кути. Обʼєкти впорядковані за спаданням упевненості.

    Підіймає `EmptyImageError`, `InvalidImageError` або `ModelError`.
    """
    if not MIN_CONFIDENCE <= confidence <= MAX_CONFIDENCE:
        raise ValueError(
            f"Поріг упевненості має бути в межах {MIN_CONFIDENCE}–{MAX_CONFIDENCE}."
        )

    image = _read_image(image_bytes)
    model = load_model()

    try:
        with _inference_lock:
            # Таймер стоїть усередині замка: очікування своєї черги — це не
            # час inference.
            started = time.perf_counter()
            # Фільтрацію за порогом виконує сама модель (параметр conf):
            # усе, що нижче, відкидається ще до NMS.
            results = model.predict(image, conf=confidence, verbose=False)
            elapsed_ms = (time.perf_counter() - started) * 1000
    except Exception as exc:
        raise ModelError("Модель не змогла обробити зображення.") from exc

    result = results[0]
    objects = []
    for box in result.boxes:
        class_id = int(box.cls[0])
        x1, y1, x2, y2 = (round(float(v), 1) for v in box.xyxy[0])
        objects.append(
            {
                "class_id": class_id,
                "class_name": result.names[class_id],
                "confidence": round(float(box.conf[0]), 3),
                "box": {"x1": x1, "y1": y1, "x2": x2, "y2": y2},
            }
        )
    objects.sort(key=lambda item: item["confidence"], reverse=True)

    return {
        "count": len(objects),
        "inference_ms": round(elapsed_ms, 1),
        "confidence_threshold": confidence,
        "image": {"width": image.width, "height": image.height},
        "objects": objects,
    }
