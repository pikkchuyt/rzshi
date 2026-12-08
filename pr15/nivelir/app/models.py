"""Моделі даних — в одному місці, з перевіркою на межах.

* `ParsedJournal` — структурований вихід моделі (схема `ParsedJournal@1`).
  З неї породжується JSON Schema для провайдера (`provider_schema()`) і нею
  ж перевіряється відповідь (`ParsedJournal.model_validate_json`): одне
  джерело для обох.
* `LevelingResult` — результат сценарію: те, що рахує код (`compute.py`).
* `RunOut`, `ErrorBody`, `HealthOut` — контракти API.

Строгий режим структурованого виходу вимагає, щоб усі поля були
обов'язковими і зайвих не було: тому в моделях виходу немає значень за
замовчуванням, а «невідомо» — це `null` у типі поля.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "ParsedJournal@1"

MissingCode = Literal["readings", "start_height", "end_height", "distances", "end_point"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- структурований вихід моделі ---------------------------------------------

class Benchmark(Strict):
    name: str | None = Field(description="Назва репера або точки, як у журналі (Рп12, ПК3); null — не вказано")
    height_m: float | None = Field(description="Відмітка в метрах, якщо записана в журналі; null — не записана")


class ParsedStation(Strict):
    n: int = Field(description="Номер станції за порядком у журналі, від 1")
    back_point: str | None = Field(description="Задня точка станції; null — не вказано")
    fore_point: str | None = Field(description="Передня точка станції; null — не вказано")
    back_mm: int | None = Field(description="Відлік по задній рейці в міліметрах; null — нечитабельний або відсутній")
    fore_mm: int | None = Field(description="Відлік по передній рейці в міліметрах; null — нечитабельний або відсутній")
    distance_m: float | None = Field(description="Довжина станції (плече) в метрах; null — не вказано")


class ParsedJournal(Strict):
    start: Benchmark = Field(description="Початковий репер ходу")
    end: Benchmark = Field(description="Кінцевий репер ходу (для замкненого — той самий, що й початковий)")
    closed_loop: bool = Field(description="true — хід замкнений (починається й закінчується на тому самому репері)")
    stations: list[ParsedStation] = Field(description="Станції в порядку журналу; порожній список — відліків немає")
    missing: list[MissingCode] = Field(description="Чого в журналі не вистачає для обчислення ходу")
    unclear_stations: list[int] = Field(description="Номери станцій, де запис неоднозначний або нечитабельний")


def provider_schema() -> dict:
    """JSON Schema для `response_format` провайдера — з тієї ж моделі, якою
    перевіряється відповідь. Pydantic дає `$defs` і посилання; строгий режим
    їх приймає, а `additionalProperties: false` і `required` — уже є завдяки
    `extra="forbid"` і відсутності значень за замовчуванням."""
    schema = ParsedJournal.model_json_schema()
    defs = schema.pop("$defs", {})

    def inline(node):  # частина провайдерів не розгортає $ref — розгортаємо самі
        if isinstance(node, dict):
            if "$ref" in node:
                return inline(dict(defs[node["$ref"].split("/")[-1]]))
            return {k: inline(v) for k, v in node.items() if k != "title"}
        if isinstance(node, list):
            return [inline(v) for v in node]
        return node

    return inline(schema)


# --- результат сценарію (рахує код) -----------------------------------------

class StationOut(BaseModel):
    n: int
    back_point: str | None
    fore_point: str | None
    back_mm: int | None
    fore_mm: int | None
    distance_m: float | None
    h_mm: int | None
    correction_mm: int | None
    h_corrected_mm: int | None


class PointOut(BaseModel):
    name: str
    height_m: float


class Provenance(BaseModel):
    provider: str
    model: str
    prompt_version: str | None = None
    schema_version: str = SCHEMA_VERSION
    ocr: bool = False
    ocr_model: str | None = None
    fallback: bool = False
    cached: bool = False
    attempts: int = 0
    cost_usd: float = 0.0
    edited: bool = False


Status = Literal["ok", "exceeds_tolerance", "insufficient_data"]


class LevelingResult(BaseModel):
    status: Status
    level_class: str
    stations: list[StationOut]
    points: list[PointOut]
    start: Benchmark
    end: Benchmark
    closed_loop: bool
    sum_h_mm: int | None
    theoretical_mm: int | None
    misclosure_mm: int | None
    tolerance_mm: float | None
    tolerance_rule: str | None
    length_km: float | None
    missing: list[str]
    warnings: list[str]
    unclear_stations: list[int]


# --- вхід ---------------------------------------------------------------------

class RunParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    level_class: Literal["technical", "IV"] = "technical"
    start_height_m: float | None = Field(default=None, ge=-500, le=9000)
    end_height_m: float | None = Field(default=None, ge=-500, le=9000)


class StationEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    n: int = Field(ge=1, le=1000)
    back_point: str | None = Field(default=None, max_length=40)
    fore_point: str | None = Field(default=None, max_length=40)
    back_mm: int | None = Field(default=None, ge=0, le=4500)
    fore_mm: int | None = Field(default=None, ge=0, le=4500)
    distance_m: float | None = Field(default=None, gt=0, le=300)


class EditIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stations: list[StationEdit] = Field(min_length=1, max_length=200)
    start_height_m: float | None = Field(default=None, ge=-500, le=9000)
    end_height_m: float | None = Field(default=None, ge=-500, le=9000)


# --- контракти API ------------------------------------------------------------

ErrorKind = Literal["validation", "not_found", "conflict", "rate_limit", "budget", "unavailable", "timeout",
                    "auth", "bad_request", "invalid_output", "ocr_failed", "cancelled", "forbidden",
                    "ai_disabled", "internal"]


class ErrorInfo(BaseModel):
    kind: str
    message: str
    retryable: bool
    request_id: str | None = None
    fields: list[dict] | None = None


class ErrorBody(BaseModel):
    error: ErrorInfo


RunStatus = Literal["queued", "running", "done", "failed", "cancelled"]


class RunOut(BaseModel):
    id: str
    status: RunStatus
    stage: str | None
    created_at: str
    updated_at: str
    input_kind: Literal["text", "image"]
    input_text: str | None
    ocr_text: str | None
    params: RunParams
    result: LevelingResult | None
    original_result: LevelingResult | None
    provenance: Provenance | None
    error: ErrorInfo | None
    confirmed_at: str | None
    version: int


class HealthOut(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    provider: str
    model: str
    mode: str
    storage: str
    extra: dict
    breakers: dict
    budget: dict
    uptime_s: int
