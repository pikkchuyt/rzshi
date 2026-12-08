"""Журнал: JSON lines, один ідентифікатор запиту наскрізно, білий список полів.

* `request_id_var` — ідентифікатор поточного запиту; ставить проміжний шар
  у `main.py`, у фонову задачу він переходить через `contextvars.copy_context`
  (див. `jobs.py`) і ще й явно полем `run_id`.
* `ALLOWED` — закритий перелік полів, які можуть потрапити в запис. Поле,
  якого немає в переліку, відкидається і замінюється позначкою
  `dropped_fields` з назвами — так у журнал не потрапить ні текст журналу
  користувача, ні ключ, навіть якщо хтось передасть їх в `extra` помилково.
  Значення-рядки обрізаються до 300 символів.
* Ротація — `RotatingFileHandler` (5 файлів по 2 МБ). Файли — у `logs/`,
  яка є в `.gitignore`.
"""

from __future__ import annotations

import contextvars
import datetime
import json
import logging
import logging.handlers
import sys
import uuid
from pathlib import Path

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)

ALLOWED = {
    # ідентифікатори
    "request_id", "run_id", "client", "stage",
    # HTTP
    "method", "path", "status_code", "duration_s",
    # модель і компоненти
    "component", "provider", "model", "prompt_version", "schema_version", "attempt", "attempts",
    "status", "kind", "retryable", "detail", "will_retry", "fallback", "fallback_to", "cached", "cache_key",
    "first_token_s", "queue_wait_s", "tokens_in", "tokens_out", "cost_usd", "cost_estimated",
    "finish_reason", "partial_chars", "breaker", "breaker_state",
    # склад контексту (без самого контексту)
    "context", "input_chars", "image_bytes", "image_type", "output_chars", "stations", "validation_errors",
    "raw_preview",
    # бюджет, ліміти
    "spent_usd", "limit_usd", "retry_after_s",
    # результат
    "result_status", "misclosure_mm", "tolerance_mm", "version", "edited",
    # службове
    "error_type", "settings",
}

MAX_STR = 300


def new_request_id() -> str:
    return uuid.uuid4().hex[:12]


_STANDARD = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime", "taskName"}


def _extra(record: logging.LogRecord) -> dict:
    return {k: v for k, v in record.__dict__.items() if k not in _STANDARD and not k.startswith("_")}


def _clip(value):
    if isinstance(value, str) and len(value) > MAX_STR:
        return value[:MAX_STR] + "…"
    return value


def clean(extra: dict) -> dict:
    kept = {k: _clip(v) for k, v in extra.items() if k in ALLOWED}
    dropped = sorted(k for k in extra if k not in ALLOWED)
    if dropped:
        kept["dropped_fields"] = dropped
    return kept


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        extra = clean(_extra(record))
        rid = extra.pop("request_id", None) or request_id_var.get()
        if rid:
            data["request_id"] = rid
        data.update(extra)
        if record.exc_info:  # лише тип винятку: трасування може містити дані входу
            data["error_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
        return json.dumps(data, ensure_ascii=False, default=str)


class ConsoleFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        extra = clean(_extra(record))
        rid = extra.pop("request_id", None) or request_id_var.get() or "-"
        fields = " ".join(f"{k}={v}" for k, v in extra.items())
        return f"{stamp} {record.levelname:<7} [{rid}] {record.getMessage()}  {fields}".rstrip()


_configured: list[logging.Handler] = []


def setup(log_file: str, level: str = "INFO") -> None:
    """Налаштувати журнал. Повторний виклик (тести, перезапуск) замінює
    обробники, а не додає нові."""
    root = logging.getLogger()
    for handler in _configured:
        root.removeHandler(handler)
        handler.close()
    _configured.clear()
    root.setLevel(level)
    path = Path(log_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    file_handler = logging.handlers.RotatingFileHandler(path, maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    file_handler.setFormatter(JsonFormatter())
    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(ConsoleFormatter())
    for handler in (file_handler, console):
        root.addHandler(handler)
        _configured.append(handler)
    logging.getLogger("uvicorn.access").disabled = True
    for noisy in ("httpx", "httpx2", "httpcore", "openai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
