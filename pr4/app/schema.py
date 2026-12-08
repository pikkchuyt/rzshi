"""Контракт відповіді помічника: що саме модель має повернути і як це
перевіряється.

Схема — домовленість між моделлю і рештою застосунку; вона не залежить
від провайдера. Веб-рівень працює лише з тим, що пройшло перевірку тут.

Рішення щодо полів:

| Поле | Тип | Чому так |
|---|---|---|
| `reply` | рядок, 1–1500 симв. | текст для клієнта — єдине, що він бачить |
| `topic` | перелік `TOPICS` | за темою звернення йде у відділ; вільний текст тут ламав би маршрутизацію |
| `basis` | перелік `rules` / `not_in_rules` / `none` | «відповідь за правилами» / «правила мовчать» / «відповідати нема на що» (привітання, уточнення, беззмістовний ввід) — три значення замість bool, бо «не за правилами» ≠ «правила мовчать» |
| `needs_clarification` | bool | чи чекаємо від клієнта уточнення |
| `operator_requested` | bool | клієнт **сам** просить людину або висловлює скаргу. Це спостереження моделі, а не рішення: чи передавати оператору, вирішує код (`llm.decide_handoff`) |
| `order_number` | рядок `^\\d{6}$` або порожній | формат із `context.md`; порожній рядок = «не названо». Не `null`, щоб схема лишалася в найпростішій підмножині JSON Schema, яку приймають усі провайдери |

Усі поля обовʼязкові, додаткові поля заборонені: модель має явно сказати
«не названо» / `false`, а не мовчки пропустити поле.

Схема перевіряє ФОРМУ. Зміст перевіряє `check_content`: номер замовлення
має справді зустрічатися в словах клієнта, а числа у відповіді — у
правилах або словах клієнта (інакше це підозра на вигадку).
"""

from __future__ import annotations

import copy
import json
import re

import jsonschema

TOPICS = ["доставка", "оплата", "повернення", "гарантія", "замовлення", "підтримка", "інше"]
BASIS = ["rules", "not_in_rules", "none"]

ORDER_RE = re.compile(r"^\d{6}$")

_SCHEMA = {
    "type": "object",
    "properties": {
        "reply": {
            "type": "string", "minLength": 1, "maxLength": 1500,
            "description": "Відповідь клієнту українською, 1–5 речень.",
        },
        "topic": {
            "type": "string", "enum": TOPICS,
            "description": "Тема звернення; «інше» — якщо не стосується жодної.",
        },
        "basis": {
            "type": "string", "enum": BASIS,
            "description": "rules — відповідь узято з правил; not_in_rules — правила про це мовчать; "
                           "none — відповідати нема на що (привітання, уточнення, беззмістовний ввід).",
        },
        "needs_clarification": {
            "type": "boolean", "description": "true, якщо у reply поставлено уточнювальне питання.",
        },
        "operator_requested": {
            "type": "boolean",
            "description": "true, лише якщо клієнт сам просить живу людину/оператора або скаржиться.",
        },
        "order_number": {
            "type": "string", "pattern": r"^(\d{6})?$",
            "description": "Номер замовлення (6 цифр), якщо клієнт його назвав у розмові; інакше порожній рядок.",
        },
    },
    "required": ["reply", "topic", "basis", "needs_clarification", "operator_requested", "order_number"],
    "additionalProperties": False,
}

_validator = jsonschema.Draft202012Validator(_SCHEMA)

# Ключові слова, які частина провайдерів у response_format не приймає.
# Провайдеру віддаємо схему без них, але перевіряємо — повною.
_PROVIDER_UNSUPPORTED = ("pattern", "minLength", "maxLength", "additionalProperties")


class SchemaError(ValueError):
    """Відповідь моделі не пройшла перевірку. `errors` — що саме не так."""

    def __init__(self, errors: list[str], raw: str):
        super().__init__("; ".join(errors))
        self.errors = errors
        self.raw = raw


def output_schema() -> dict:
    """JSON Schema відповіді помічника — повна, для перевірки на своєму боці."""
    return copy.deepcopy(_SCHEMA)


def provider_schema() -> dict:
    """Та сама схема без ключових слів, які провайдери часто відхиляють."""
    def strip(node):
        if isinstance(node, dict):
            return {k: strip(v) for k, v in node.items() if k not in _PROVIDER_UNSUPPORTED}
        if isinstance(node, list):
            return [strip(v) for v in node]
        return node
    return strip(_SCHEMA)


def _extract_json(raw: str) -> str:
    """Дістати JSON, якщо модель обгорнула його в ```json … ``` (режим без response_format)."""
    text = raw.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    return fence.group(1) if fence else text


def validate(raw: str) -> dict:
    """Перевірити сиру відповідь моделі за схемою й повернути обʼєкт."""
    if raw is None or not raw.strip():
        raise SchemaError(["порожня відповідь"], raw or "")
    try:
        data = json.loads(_extract_json(raw))
    except json.JSONDecodeError as exc:
        raise SchemaError([f"не JSON: {exc.msg} (позиція {exc.pos})"], raw) from exc
    errors = sorted(_validator.iter_errors(data), key=lambda e: list(e.path))
    if errors:
        msgs = []
        for err in errors[:8]:
            where = "/".join(map(str, err.path)) or "(корінь)"
            msgs.append(f"{where}: {err.message}")
        raise SchemaError(msgs, raw)
    data["reply"] = data["reply"].strip()
    if not data["reply"]:
        raise SchemaError(["reply: порожній текст"], raw)
    return data


_NUM_RE = re.compile(r"\d[\d\s]*\d|\d")


def _numbers(text: str) -> set[str]:
    return {re.sub(r"\s", "", m) for m in _NUM_RE.findall(text)}


def check_content(data: dict, customer_text: str, rules: str) -> list[str]:
    """Змістові перевірки, яких не робить схема. Повертає перелік зауважень.

    * номер замовлення, якого клієнт не називав, — обнуляється (семантична
      помилка моделі, не має потрапити в картку);
    * числа у відповіді, яких немає ні в правилах, ні в словах клієнта, —
      підозра на вигадку (у журнал і в службові дані; відповідь не ховаємо,
      бо число може бути похідним, наприклад «до 23:59»);
    * `basis = rules` за відповіді «у правилах немає» — суперечність.
    """
    notes: list[str] = []
    number = data.get("order_number", "")
    if number and number not in re.sub(r"[\s№#-]", "", customer_text):
        notes.append(f"order_number {number} не зустрічається в словах клієнта — обнулено")
        data["order_number"] = ""
    known = _numbers(rules) | _numbers(customer_text)
    unknown = sorted(n for n in _numbers(data["reply"]) if n not in known and len(n) > 1)
    if unknown:
        notes.append(f"числа у відповіді, яких немає в правилах і словах клієнта: {', '.join(unknown)}")
    if data["basis"] == "rules" and re.search(r"(у|в) правилах (магазину )?(немає|не)", data["reply"], re.I):
        notes.append("basis=rules, але відповідь каже, що в правилах цього немає")
    return notes
