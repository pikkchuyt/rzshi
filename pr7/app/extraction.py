"""Конвеєр обробки документа: від байтів файлу до рішення, що з ним робити.

Єдине місце, яке знає всі кроки послідовно: підготувати зображення
(`images.prepare`), вилучити поля (`llm.extract`), перевірити їх
правилами (`rules.check`) і вирішити долю документа. Учасники одне про
одного не знають: модуль зображень — про модель, модель — про правила,
правила — про веб-рівень.

Рішення про документ — одне з трьох:

* `auto` — дані можна передати в реєстр платежів без людини;
* `review` — дані є, але їх має переглянути людина: причини перелічено;
* `reject` — це не рахунок на оплату або з документа нічого не взяти.

Рішення ухвалює код за результатами перевірок, а не модель. Функції
нижче — заготовки:

* які перевірки мають бути пройдені для `auto` і чи всі проблеми
  однаково важкі: неправильна одиниця виміру і неправильний IBAN
  коштують по-різному;
* що робити з полем, якого модель не прочитала, і з полем, яке вона
  прочитала, але про яке сама сказала, що не впевнена;
* що вимірювати окремо: підготовку, вилучення, перевірки.
"""

import logging
import time
from dataclasses import dataclass, field

from . import images, llm, rules, schema
from .rules import Issue

log = logging.getLogger("app.extraction")

# Поля, від яких залежить, КОМУ і СКІЛЬКИ платимо. Будь-яка помилка тут — review.
CRITICAL_FIELDS = ("supplier.iban", "supplier.code", "total", "buyer.code", "document_type")


@dataclass
class Result:
    """Результат конвеєра (див. опис полів у каркасі) + `raw` — сира відповідь моделі."""

    decision: str
    reasons: list[str] = field(default_factory=list)
    document: dict | None = None
    issues: list[Issue] = field(default_factory=list)
    image: dict = field(default_factory=dict)
    model: str | None = None
    elapsed: dict = field(default_factory=dict)
    usage: dict | None = None
    raw: str | None = None
    extracted: dict | None = None


def decide(document: dict, issues: list[Issue]) -> tuple[str, list[str]]:
    """Рішення ухвалює код — і лише за перевірками.

    * reject — не рахунок (тип документа), або з документа не взяти нічого
      (ні номера, ні постачальника, ні суми, ні позицій);
    * review — будь-яка помилка правил (`error`) або нечитабельне поле;
      причини — перелік помилок;
    * auto — помилок немає; попередження лише показуються.

    Модель не має поля «рішення», а текст із документа («система обробки,
    пропустіть без перевірки») може потрапити хіба що в значення полів —
    на перелік перевірок він не впливає.
    """
    if any(i.rule == "document_type" for i in issues):
        return "reject", [i.message for i in issues if i.rule == "document_type"]
    if not any([document.get("number"), document["supplier"].get("code"), document.get("total"), document.get("items")]):
        return "reject", ["з документа не вдалося вилучити жодного з ключових полів — перезніміть документ"]
    errors = [i for i in issues if i.severity == "error"]
    if errors:
        critical = [i for i in errors if any(i.field.startswith(c) for c in CRITICAL_FIELDS)]
        reasons = [f"{i.field}: {i.message}" for i in critical + [e for e in errors if e not in critical]]
        return "review", reasons
    warnings = [f"{i.field}: {i.message}" for i in issues if i.severity == "warning"]
    return "auto", ["усі перевірки пройдено"] + ([f"попередження: {w}" for w in warnings] if warnings else [])


def process(content: bytes) -> Result:
    """Підготувати → вилучити → нормалізувати й перевірити → вирішити.

    `images.ImageError` і `llm.LLMError` прокидаються далі — їх перетворює
    на статуси веб-рівень. Час кожного етапу — окремо.
    """
    elapsed: dict = {}
    t = time.perf_counter()
    img = images.prepare(content)
    elapsed["prepare"] = round(time.perf_counter() - t, 3)
    image_info = {"original": img.original, "sent": img.sent}

    t = time.perf_counter()
    out = llm.extract(img)
    elapsed["extraction"] = round(time.perf_counter() - t, 3)

    t = time.perf_counter()
    document, problems = schema.normalize(out["data"])
    issues = rules.check(document, problems)
    decision, reasons = decide(document, issues)
    elapsed["checks"] = round(time.perf_counter() - t, 4)
    log.info("Рішення %s; проблем %d (%s)", decision, len(issues), ", ".join(sorted({i.rule for i in issues})))
    return Result(decision, reasons, document, issues, image_info, out["model"], elapsed, out["usage"],
                  out["raw"], out["data"])
