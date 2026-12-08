"""Фонові задачі й події для них (перенесено з ПР10, спрощено).

* Задача — потік на хід; стан і результат — у сховищі (переживають
  перезавантаження сторінки), події — у пам'яті процесу (для SSE).
* Скасування — прапорець, який шлюз опитує між фрагментами й паузами.
* Подія: `{"seq", "event", "data"}`; `event` — `stage`, `status`, `done`,
  `failed`, `cancelled`. Сторінка після перезавантаження спершу читає хід
  через `GET /api/runs/{id}`, потім підписується на події з `since=0`.
* Один процес (рішення в `docs/adr/0001-background-jobs.md`): події й
  прапорці в пам'яті, тому кілька процесів-воркерів не підходять.
"""

from __future__ import annotations

import contextvars
import threading
import time
from typing import Callable, Iterator

_events: dict[str, list[dict]] = {}
_cancel: dict[str, threading.Event] = {}
_cond = threading.Condition()
KEEP = 200


def emit(run_id: str, event: str, data: dict | None = None) -> None:
    with _cond:
        items = _events.setdefault(run_id, [])
        items.append({"seq": len(items) + 1, "event": event, "data": data or {}})
        _cond.notify_all()
        if len(_events) > KEEP:
            for old in list(_events)[: len(_events) - KEEP]:
                _events.pop(old, None)
                _cancel.pop(old, None)


def events(run_id: str) -> list[dict]:
    with _cond:
        return list(_events.get(run_id, []))


def subscribe(run_id: str, since: int = 0, heartbeat: float = 15.0, stop: Callable[[], bool] | None = None
              ) -> Iterator[dict | None]:
    """Події після `since`; `None` — сигнал «нічого нового» (для коментаря-
    серцебиття SSE). Закінчується після кінцевої події."""
    seen = since
    while True:
        with _cond:
            items = _events.get(run_id, [])
            if len(items) <= seen:
                _cond.wait(timeout=heartbeat)
                items = _events.get(run_id, [])
            fresh = items[seen:]
        if not fresh:
            if stop and stop():
                return
            yield None
            continue
        for item in fresh:
            seen = item["seq"]
            yield item
            if item["event"] in ("done", "failed", "cancelled"):
                return


def cancel_flag(run_id: str) -> threading.Event:
    with _cond:
        return _cancel.setdefault(run_id, threading.Event())


def start(run_id: str, work: Callable[[], None]) -> None:
    cancel_flag(run_id)
    ctx = contextvars.copy_context()  # ідентифікатор запиту переходить у потік задачі
    threading.Thread(target=ctx.run, args=(work,), daemon=True, name=f"run-{run_id}").start()


def wait_finished(run_id: str, timeout: float = 10.0) -> bool:
    """Для тестів і скриптів: дочекатися кінцевої події."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if any(e["event"] in ("done", "failed", "cancelled") for e in events(run_id)):
            return True
        time.sleep(0.02)
    return False


def reset() -> None:
    with _cond:
        _events.clear()
        _cancel.clear()
