"""Контракт кроку розбору: що модель має витягти зі звернення клієнта
і як це перевіряється.

Окремий модуль, як у ПР4, ПР6 і ПР7: схема — домовленість між моделлю
та рештою workflow. Наступні кроки працюють лише з тим, що пройшло
перевірку тут, і не бачать сирого тексту відповіді моделі.

Що має дати розбір (розділ 2 практичної роботи): вид звернення —
повернення товару, скасування замовлення, питання про стан замовлення
або щось інше; номер замовлення, якщо клієнт його назвав; товар, як
клієнт його назвав; причину повернення.

Рішення — ваші:

* які поля й що з них обовʼязкове; як модель каже «номер не названо» і
  «не розумію, про що звернення» — і чи це одне й те саме;
* причина повернення: категорія сервісу (`not_suitable`, `defect`, …),
  слова клієнта чи обидва? Хто вирішує категорію — модель чи ваш код за
  словами клієнта? Згадайте q11 із ПР8;
* що робити зі зверненням, у якому дві дії, — схема це дозволяє чи ні;
* чи просити від моделі щось понад потрібне наступним крокам — і чи буде
  кому цим скористатися;
* що в цій схемі статичне, а що будується з даних: наприклад, вибір
  товару з позицій конкретного замовлення — це окремий крок із власною
  схемою, `enum` якої складається з результату інструмента.

Описати схему можна JSON Schema вручну або pydantic-моделлю.
"""


import copy
import json
import re

import jsonschema

# Рішення (докладно — ЗВІТ.md):
# * звернення може містити кілька дій → масив `intents` (до 3). Workflow
#   НЕ виконує мовчки одну з двох: кілька дій → передача оператору;
# * «номер не названо» — порожній рядок у `order_id`; «не розумію, про що
#   звернення» — `understood: false`. Це різні речі: перше — уточнюємо
#   або шукаємо замовлення, друге — передаємо оператору;
# * причина повернення: модель дає категорію сервісу І цитату-слова
#   клієнта (`reason_text`); код звіряє категорію зі словами (як у ПР8 q11)
#   і, якщо не сходиться, знижує до `unknown` → уточнення;
# * товар — як клієнт його назвав (`item`); зіставлення з артикулом —
#   окремий крок за позиціями замовлення (схема `choice_schema`, enum
#   будується з результату інструмента).

ACTIONS = ["return", "cancel", "status", "other"]
REASONS = ["not_suitable", "defect", "wrong_item", "damaged", "unknown"]

_INTENT = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ACTIONS,
                   "description": "return — повернути товар; cancel — скасувати замовлення; status — де замовлення / "
                                  "його стан; other — усе інше (подяка, скарга, гроші, бонуси, інші прохання)."},
        "order_id": {"type": "string", "description": "Номер замовлення, якщо клієнт його назвав (лише цифри), інакше \"\"."},
        "item": {"type": "string", "description": "Товар словами клієнта, якщо назвав, інакше \"\"."},
        "reason": {"type": "string", "enum": REASONS,
                   "description": "Лише для return: not_suitable — не підійшов/передумав; defect — зламався, не працює; "
                                  "wrong_item — не той товар; damaged — пошкоджено в доставці; unknown — не сказано."},
        "reason_text": {"type": "string", "description": "Слова клієнта про причину (цитата), інакше \"\"."},
        "quantity": {"type": "integer", "minimum": 0, "maximum": 20, "description": "Кількість, якщо названо, інакше 0."},
    },
    "required": ["action", "order_id", "item", "reason", "reason_text", "quantity"],
    "additionalProperties": False,
}

_SCHEMA = {
    "type": "object",
    "properties": {
        "understood": {"type": "boolean", "description": "false — якщо незрозуміло, чого хоче клієнт."},
        "intents": {"type": "array", "items": _INTENT, "minItems": 1, "maxItems": 3},
    },
    "required": ["understood", "intents"],
    "additionalProperties": False,
}
_validator = jsonschema.Draft202012Validator(_SCHEMA)
_PROVIDER_UNSUPPORTED = ("additionalProperties", "minimum", "maximum", "minItems", "maxItems")


class SchemaError(ValueError):
    def __init__(self, errors: list[str], raw: str):
        super().__init__("; ".join(errors))
        self.errors = errors
        self.raw = raw


def _strip(node):
    if isinstance(node, dict):
        return {k: _strip(v) for k, v in node.items() if k not in _PROVIDER_UNSUPPORTED}
    if isinstance(node, list):
        return [_strip(v) for v in node]
    return node


def request_schema() -> dict:
    """JSON Schema результату розбору (повна — для перевірки)."""
    return copy.deepcopy(_SCHEMA)


def provider_schema(schema: dict | None = None) -> dict:
    return _strip(schema or _SCHEMA)


def _load(raw: str) -> object:
    if raw is None or not raw.strip():
        raise SchemaError(["порожня відповідь"], raw or "")
    text = raw.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    try:
        return json.loads(fence.group(1) if fence else text)
    except json.JSONDecodeError as exc:
        raise SchemaError([f"не JSON: {exc.msg}"], raw) from exc


def _check(validator, data, raw):
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.path))
    if errors:
        raise SchemaError([f"{'.'.join(map(str, e.path)) or '(корінь)'}: {e.message}" for e in errors[:8]], raw)


def validate(raw: str) -> dict:
    """Форма розбору + нормалізація номера (цифри; не 5 цифр → «не названо»)."""
    data = _load(raw)
    _check(_validator, data, raw)
    for intent in data["intents"]:
        digits = re.sub(r"\D", "", intent["order_id"])
        intent["order_id"] = digits if len(digits) == 5 else ""
        intent["item"] = intent["item"].strip()
        if intent["action"] != "return":
            intent["reason"], intent["reason_text"] = "unknown", ""
    return data


def choice_schema(options: list[str]) -> dict:
    """Схема вибору товару з позицій замовлення: enum — з результату get_order."""
    return {"type": "object", "properties": {"sku": {"type": "string", "enum": options + ["unclear"]}},
            "required": ["sku"], "additionalProperties": False}


def validate_choice(raw: str, options: list[str]) -> str:
    data = _load(raw)
    _check(jsonschema.Draft202012Validator(choice_schema(options)), data, raw)
    return data["sku"]
