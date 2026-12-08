"""Денний ліміт витрат на модель (перенесено з ПР11).

* День — календарний UTC; лічильник у файлі `data/budget.json` поруч зі
  сховищем, тож перезапуск його **не обнуляє**; запис атомарний.
* `check()` — перед кожною платною спробою (шлюз), `record(cost)` — після
  кожної спроби, включно з невдалими, де текст уже йшов.
* Вичерпано → `BudgetExceeded`, шлюз перетворює на помилку виду `budget`
  (HTTP 429 з `Retry-After` до півночі UTC). Попередження на 80 % — у журнал.
* `BUDGET_DAILY_USD=0` — платні виклики заборонено зовсім.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import tempfile
import threading
from pathlib import Path

from .settings import get

log = logging.getLogger("app.budget")
_lock = threading.Lock()
WARN_AT = 0.8


class BudgetExceeded(Exception):
    def __init__(self, spent: float, limit: float, resets_at: str, retry_after: float) -> None:
        super().__init__("budget exceeded")
        self.spent, self.limit, self.resets_at, self.retry_after = spent, limit, resets_at, retry_after


def _path() -> Path:
    return Path(get().db_path).parent / "budget.json"


def _today() -> str:
    return datetime.datetime.now(datetime.timezone.utc).date().isoformat()


def _resets() -> tuple[str, float]:
    now = datetime.datetime.now(datetime.timezone.utc)
    nxt = datetime.datetime.combine(now.date() + datetime.timedelta(days=1), datetime.time(), datetime.timezone.utc)
    return nxt.isoformat(timespec="minutes"), max(1.0, (nxt - now).total_seconds())


def _read() -> dict:
    try:
        state = json.loads(_path().read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        state = {}
    if state.get("day") != _today():
        state = {"day": _today(), "spent": 0.0, "calls": 0, "warned": False}
    return state


def _write(state: dict) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".budget-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, path)


def check() -> None:
    limit = get().budget_daily_usd
    with _lock:
        state = _read()
    if state["spent"] >= limit:
        resets, after = _resets()
        raise BudgetExceeded(state["spent"], limit, resets, after)


def record(cost: float) -> None:
    limit = get().budget_daily_usd
    with _lock:
        state = _read()
        state["spent"] = round(state["spent"] + (cost or 0.0), 8)
        state["calls"] += 1
        if limit and not state["warned"] and state["spent"] >= WARN_AT * limit:
            state["warned"] = True
            log.warning("budget.warning", extra={"spent_usd": state["spent"], "limit_usd": limit})
        _write(state)


def status() -> dict:
    with _lock:
        state = _read()
    return {"day": state["day"], "spent_usd": round(state["spent"], 6), "limit_usd": get().budget_daily_usd,
            "calls": state["calls"]}


def reset() -> None:
    with _lock:
        _write({"day": _today(), "spent": 0.0, "calls": 0, "warned": False})
