"""Контракт відповіді моделі: які поля вона має повернути й як це
перевіряється.

Окремий модуль, як у ПР4 і ПР6: схема — домовленість між моделлю та
рештою застосунку, і від провайдера вона не залежить. `app/rules.py` і
`app/extraction.py` працюють лише з тим, що пройшло перевірку тут.

Набір полів задано (розділ 2 практичної роботи):

* тип документа — рахунок на оплату чи інший документ;
* номер рахунку, дата, строк дії (якщо є);
* постачальник: назва, код (ЄДРПОУ або РНОКПП), IBAN;
* покупець: назва, код;
* позиції: найменування, одиниця, кількість, ціна, сума;
* разом без ПДВ, ПДВ, усього до сплати.

Рішення — ваші:

* як назвати поля й що з них обовʼязкове в схемі;
* у якому вигляді повертати дату, суму, IBAN — як надруковано чи
  нормалізовано, і хто нормалізує: модель чи ваш код;
* як модель позначає значення, якого в документі немає, і значення,
  яке є, але не читається, — і чи це одне й те саме;
* чи просити від моделі щось понад задані поля (упевненість, фрагмент
  тексту, з якого взято значення) — і чи буде кому цим скористатися.

Описати схему можна JSON Schema вручну або pydantic-моделлю.
"""


import copy
import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation

import jsonschema

# Рішення щодо форми (докладно — ЗВІТ.md):
# * модель переписує значення ЯК НАДРУКОВАНО, рядками: суми «12 570,00»,
#   дати «3 вересня 2026 р.», IBAN із пробілами — нормалізує КОД
#   (`normalize`). Так модель не «виправляє» помилки постачальника, а
#   сума не стає числом JSON із рухомою комою;
# * відсутнє в документі → null; є, але не читається → null + шлях поля
#   в `unreadable`. Це різні речі: перше — нормально (строку дії може не
#   бути), друге — привід показати людині;
# * впевненості по полях не просимо: перевірити, що вона щось означає,
#   нічим, а правила дають обʼєктивніший сигнал.

DOC_TYPES = ["рахунок", "видаткова накладна", "акт", "договір", "інше"]

S = {"type": ["string", "null"]}
PARTY = {"type": "object", "properties": {"name": S, "code": S, "iban": S},
         "required": ["name", "code", "iban"], "additionalProperties": False}
BUYER = {"type": "object", "properties": {"name": S, "code": S},
         "required": ["name", "code"], "additionalProperties": False}
ITEM = {"type": "object",
        "properties": {"name": S, "unit": S, "quantity": S, "price": S, "amount": S},
        "required": ["name", "unit", "quantity", "price", "amount"], "additionalProperties": False}

_SCHEMA = {
    "type": "object",
    "properties": {
        "document_type": {"type": "string", "enum": DOC_TYPES},
        "number": S, "date": S, "valid_until": S,
        "supplier": PARTY, "buyer": BUYER,
        "items": {"type": "array", "items": ITEM},
        "total_without_vat": S, "vat": S, "total": S,
        "unreadable": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["document_type", "number", "date", "valid_until", "supplier", "buyer", "items",
                 "total_without_vat", "vat", "total", "unreadable"],
    "additionalProperties": False,
}
_validator = jsonschema.Draft202012Validator(_SCHEMA)


class SchemaError(ValueError):
    def __init__(self, errors: list[str], raw: str):
        super().__init__("; ".join(errors))
        self.errors = errors
        self.raw = raw


def output_schema() -> dict:
    """JSON Schema відповіді моделі (і для response_format, і для перевірки)."""
    return copy.deepcopy(_SCHEMA)


def validate(raw: str) -> dict:
    """Форма: JSON, усі поля, рядки/null, тип документа з переліку."""
    if raw is None or not raw.strip():
        raise SchemaError(["порожня відповідь"], raw or "")
    text = raw.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    if fence:
        text = fence.group(1)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SchemaError([f"не JSON: {exc.msg} (позиція {exc.pos})"], raw) from exc
    errors = sorted(_validator.iter_errors(data), key=lambda e: list(e.path))
    if errors:
        raise SchemaError([f"{'.'.join(map(str, e.path)) or '(корінь)'}: {e.message}" for e in errors[:10]], raw)
    return data


# --------------------------------------------------------------------------
# Нормалізація (код, не модель)
# --------------------------------------------------------------------------

MONTHS = {"січня": 1, "лютого": 2, "березня": 3, "квітня": 4, "травня": 5, "червня": 6, "липня": 7,
          "серпня": 8, "вересня": 9, "жовтня": 10, "листопада": 11, "грудня": 12}
_APOS = str.maketrans({"'": "ʼ", "’": "ʼ", "`": "ʼ", "‘": "ʼ", "ʹ": "ʼ"})


class NormError(ValueError):
    pass


def parse_money(text: str | None) -> Decimal | None:
    """«12 570,00», «12570.00», «12 570,00 грн» → Decimal('12570.00')."""
    if text is None:
        return None
    t = re.sub(r"[\s\u00a0\u202f]|грн\.?|uah", "", str(text), flags=re.I)
    if re.fullmatch(r"-?\d{1,3}(\.\d{3})+,\d{1,2}", t):     # 12.570,00
        t = t.replace(".", "")
    t = t.replace(",", ".")
    if not re.fullmatch(r"-?\d+(\.\d{1,2})?", t):
        raise NormError(f"«{text}» — не сума")
    try:
        return Decimal(t).quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise NormError(f"«{text}» — не сума") from exc


def parse_quantity(text: str | None) -> Decimal | None:
    if text is None:
        return None
    t = re.sub(r"[\s\u00a0]", "", str(text)).replace(",", ".")
    if not re.fullmatch(r"\d+(\.\d+)?", t):
        raise NormError(f"«{text}» — не кількість")
    return Decimal(t)


def parse_date(text: str | None) -> date | None:
    """«3 вересня 2026 р.», «03.09.2026», «2026-09-03» → date."""
    if text is None:
        return None
    t = str(text).strip().lower().replace("року", "").replace("р.", "").strip()
    try:
        if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t):
            return date(int(m[1]), int(m[2]), int(m[3]))
        if m := re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", t):
            return date(int(m[3]), int(m[2]), int(m[1]))
        if m := re.fullmatch(r"«?(\d{1,2})»?\s+([а-яіїєґ]+)\s+(\d{4})", t):
            if m[2] in MONTHS:
                return date(int(m[3]), MONTHS[m[2]], int(m[1]))
    except ValueError as exc:
        raise NormError(f"«{text}» — такої дати не існує") from exc
    raise NormError(f"«{text}» — не дата")


def norm_code(text: str | None) -> str | None:
    return None if text is None else re.sub(r"\D", "", str(text)) or str(text).strip()


def norm_iban(text: str | None) -> str | None:
    return None if text is None else re.sub(r"\s", "", str(text)).upper()


def norm_name(text: str | None) -> str | None:
    if text is None:
        return None
    t = str(text).translate(_APOS)
    t = t.replace('"', "«", 1).replace('"', "»", 1) if '"' in t else t
    return re.sub(r"\s+", " ", t).strip()


def norm_doc_type(text: str) -> str:
    return text.strip().lower()


def normalize(data: dict) -> tuple[dict, list[tuple[str, str]]]:
    """Перетворити «як надруковано» на значення для правил і реєстру.

    Повертає документ, де суми — рядки «12570.00» (з Decimal), дати —
    ISO, коди — цифри, IBAN — без пробілів, і перелік проблем
    нормалізації (шлях поля, пояснення) — їх перетворить на Issue
    `rules.check`.
    """
    problems: list[tuple[str, str]] = []

    def conv(path, fn, value):
        try:
            out = fn(value)
        except NormError as exc:
            problems.append((path, str(exc)))
            return None
        if isinstance(out, Decimal):
            return format(out, "f")
        if isinstance(out, date):
            return out.isoformat()
        return out

    doc = {
        "document_type": norm_doc_type(data["document_type"]),
        "number": (data["number"] or None) and data["number"].strip(),
        "date": conv("date", parse_date, data["date"]),
        "valid_until": conv("valid_until", parse_date, data["valid_until"]),
        "supplier": {"name": norm_name(data["supplier"]["name"]), "code": norm_code(data["supplier"]["code"]),
                     "iban": norm_iban(data["supplier"]["iban"])},
        "buyer": {"name": norm_name(data["buyer"]["name"]), "code": norm_code(data["buyer"]["code"])},
        "items": [],
        "total_without_vat": conv("total_without_vat", parse_money, data["total_without_vat"]),
        "vat": conv("vat", parse_money, data["vat"]),
        "total": conv("total", parse_money, data["total"]),
        "unreadable": list(data.get("unreadable") or []),
    }
    for i, item in enumerate(data["items"]):
        doc["items"].append({
            "name": item["name"], "unit": item["unit"],
            "quantity": conv(f"items.{i}.quantity", parse_quantity, item["quantity"]),
            "price": conv(f"items.{i}.price", parse_money, item["price"]),
            "amount": conv(f"items.{i}.amount", parse_money, item["amount"]),
        })
    return doc, problems
