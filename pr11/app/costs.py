"""Вартість виклику: токени → гроші.

Провайдер тарифікує токени окремо на вході й на виході; кешовані ним
вхідні токени — дешевше. Ціни — з `.env`, за мільйон токенів; значення
зі зразка орієнтовні, чинні — на сторінці цін провайдера. Безкоштовний
рівень не скасовує розрахунку: рахуємо так, ніби платимо, інакше нема
чого обмежувати й порівнювати.

Модуль знає лише ціни та `usage`; про провайдерів, чернетки й журнал
він не знає. Шлюз викликає `estimate` після кожного звертання і кладе
результат у `Result.cost` та в журнал; ліміт (`budget.py`) додає його
до витрат дня.

Рішення:

* поля `usage`: `prompt_tokens`, `completion_tokens`, `cached_tokens`
  (кешовані провайдером вхідні, якщо є — за ціною `PRICE_CACHED_INPUT`);
  відсутні поля — нуль;
* `usage` немає (обрив потоку, скасування, провайдер не віддав) —
  **оцінка** за довжиною тексту відповіді (2.9 символу на токен —
  виміряно на українських текстах Gemini в ПР3–ПР4), вхід — за
  `prompt_chars` з metadata, якщо шлюз його передав; ознака
  `estimated=True` іде в `Result` і в журнал. `None` лише тоді, коли
  оцінювати нема з чого;
* ціна одна для всіх моделей цього провайдера (у `.env` — ціни
  основної моделі); підставний провайдер — за тими самими цінами, якщо
  `MOCK_BILLABLE=1` (інакше 0); шаблон запасного варіанту — 0;
* долари з 8 знаками після коми (тисячі звертань по 0.0004 $ не мають
  губитися на округленні).

"""

import os

from dotenv import load_dotenv

load_dotenv()
# Ціни за мільйон токенів, у доларах.
PRICE_INPUT = float(os.getenv("LLM_PRICE_INPUT_PER_1M", "0.30"))
PRICE_OUTPUT = float(os.getenv("LLM_PRICE_OUTPUT_PER_1M", "2.50"))
_cached = os.getenv("LLM_PRICE_CACHED_INPUT_PER_1M", "")
PRICE_CACHED_INPUT = float(_cached) if _cached else PRICE_INPUT * 0.25
MOCK_BILLABLE = os.getenv("MOCK_BILLABLE", "1") == "1"


def settings() -> dict:
    """Чинні ціни — для сторінки й журналу."""
    return {
        "input_per_1m": PRICE_INPUT,
        "output_per_1m": PRICE_OUTPUT,
        "cached_input_per_1m": PRICE_CACHED_INPUT,
        "mock_billable": MOCK_BILLABLE,
        "currency": "USD",
    }


CHARS_PER_TOKEN = 2.9


def estimate(usage: dict | None, *, provider: str | None = None, model: str | None = None,
             text: str | None = None, prompt_chars: int | None = None) -> tuple[float | None, bool]:
    """Оцінити вартість одного звертання до провайдера.

    `usage` — те, що повернув провайдер (може бути `None`); `provider` і
    `model` — хто відповідав; `text` — текст відповіді, якщо доведеться
    оцінювати без `usage`.

    Повертає пару: вартість у доларах (або `None`, якщо її не визначити)
    і ознаку «це оцінка, а не розрахунок за фактичним `usage`».
    """
    if provider == "template" or (provider == "mock" and not MOCK_BILLABLE):
        return 0.0, False
    estimated = False
    if usage:
        prompt = int(usage.get("prompt_tokens") or 0)
        completion = int(usage.get("completion_tokens") or 0)
        cached = min(int(usage.get("cached_tokens") or 0), prompt)
    else:
        if not text and not prompt_chars:
            return None, False
        estimated = True
        prompt = round((prompt_chars or 0) / CHARS_PER_TOKEN)
        completion = round(len(text or "") / CHARS_PER_TOKEN)
        cached = 0
    cost = ((prompt - cached) * PRICE_INPUT + cached * PRICE_CACHED_INPUT + completion * PRICE_OUTPUT) / 1_000_000
    return round(cost, 8), estimated
