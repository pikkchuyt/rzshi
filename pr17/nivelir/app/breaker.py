"""Запобіжник (circuit breaker) на кожну мережеву залежність.

Стани: `closed` (пропускає) → після `BREAKER_THRESHOLD` поспіль тимчасових
збоїв (`timeout`, `unavailable`, `rate_limit`) → `open` (не пропускає
`BREAKER_COOLDOWN_S` секунд, одразу `circuit_open`) → `half_open` (одна
пробна спроба: вдала — `closed`, невдала — знову `open`).

Не рахуються: помилки запиту (`bad_request`, `auth`), невалідні відповіді
(`invalid_output` — модель відповіла, проблема в змісті), скасування.
Стан видно в health (без виклику моделі) і в журналі (`breaker.*`).
"""

from __future__ import annotations

import logging
import threading
import time

from .settings import get

log = logging.getLogger("app.breaker")
COUNTED = {"timeout", "unavailable", "rate_limit"}


class Breaker:
    def __init__(self, name: str) -> None:
        self.name = name
        self.state = "closed"
        self.failures = 0
        self.opened_at = 0.0
        self._lock = threading.Lock()
        self._probe = False

    def allow(self) -> bool:
        with self._lock:
            if self.state == "open":
                if time.monotonic() - self.opened_at >= get().breaker_cooldown_s:
                    self.state = "half_open"
                    log.info("breaker.half_open", extra={"breaker": self.name})
                else:
                    return False
            if self.state == "half_open":
                if self._probe:
                    return False
                self._probe = True
            return True

    def retry_after(self) -> float:
        return max(1.0, get().breaker_cooldown_s - (time.monotonic() - self.opened_at))

    def success(self) -> None:
        with self._lock:
            if self.state != "closed":
                log.info("breaker.closed", extra={"breaker": self.name})
            self.state, self.failures, self._probe = "closed", 0, False

    def failure(self, kind: str) -> None:
        with self._lock:
            self._probe = False
            if kind not in COUNTED:
                if self.state == "half_open":
                    self.state = "closed"
                return
            self.failures += 1
            if self.state == "half_open" or self.failures >= get().breaker_threshold:
                if self.state != "open":
                    log.warning("breaker.open", extra={"breaker": self.name, "attempts": self.failures})
                self.state, self.opened_at = "open", time.monotonic()

    def snapshot(self) -> dict:
        return {"state": self.state, "failures": self.failures}


_breakers: dict[str, Breaker] = {}


def get_breaker(name: str) -> Breaker:
    if name not in _breakers:
        _breakers[name] = Breaker(name)
    return _breakers[name]


def snapshot() -> dict:
    return {name: get_breaker(name).snapshot() for name in ("llm", "ocr")}


def reset() -> None:
    _breakers.clear()
