"""Контракт відповіді моделі: що саме вона має повернути і як це
перевіряється (форма). Зміст — номери джерел, «знайдено» без джерел,
числа, яких немає в контексті, — перевіряє `app/rag.py`.

| Поле | Тип | Навіщо |
|---|---|---|
| `answer` | рядок 1–2000 | текст клієнту |
| `sources` | масив цілих ≥ 1, без повторів | номери фрагментів `[n]` з контексту, на які спирається відповідь |
| `coverage` | `full` / `partial` / `none` | чи вистачило фрагментів: повністю / на частину питання / ні. Три значення замість bool: питання з двох частин, де на одну відповіді немає, — не «так» і не «ні» |

Усі поля обовʼязкові; зайві заборонені.
"""

from __future__ import annotations

import copy
import json
import re

import jsonschema

COVERAGE = ["full", "partial", "none"]

_SCHEMA = {
    "type": "object",
    "properties": {
        "answer": {"type": "string", "minLength": 1, "maxLength": 2000,
                   "description": "Відповідь клієнту українською з посиланнями [n] на фрагменти."},
        "sources": {"type": "array", "items": {"type": "integer", "minimum": 1}, "uniqueItems": True,
                    "description": "Номери фрагментів, на які спирається відповідь; порожній, якщо coverage = none."},
        "coverage": {"type": "string", "enum": COVERAGE,
                     "description": "full — фрагменти відповідають на все питання; partial — лише на частину; "
                                    "none — у фрагментах відповіді немає."},
    },
    "required": ["answer", "sources", "coverage"],
    "additionalProperties": False,
}

_validator = jsonschema.Draft202012Validator(_SCHEMA)
_PROVIDER_UNSUPPORTED = ("minLength", "maxLength", "additionalProperties", "uniqueItems", "minimum")


class SchemaError(ValueError):
    def __init__(self, errors: list[str], raw: str):
        super().__init__("; ".join(errors))
        self.errors = errors
        self.raw = raw


def output_schema() -> dict:
    return copy.deepcopy(_SCHEMA)


def provider_schema() -> dict:
    """Схема для response_format — без ключових слів, які приймають не всі провайдери."""
    def strip(node):
        if isinstance(node, dict):
            return {k: strip(v) for k, v in node.items() if k not in _PROVIDER_UNSUPPORTED}
        if isinstance(node, list):
            return [strip(v) for v in node]
        return node
    return strip(_SCHEMA)


def validate(raw: str) -> dict:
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
        raise SchemaError([f"{'/'.join(map(str, e.path)) or '(корінь)'}: {e.message}" for e in errors[:8]], raw)
    data["answer"] = data["answer"].strip()
    if not data["answer"]:
        raise SchemaError(["answer: порожній текст"], raw)
    return data
