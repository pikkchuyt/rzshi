"""Власний ліміт на користувача: ковзне вікно (перенесено з ПР10).

`acquire(client)` — перед кожним новим ходом; вичерпано → `RateLimited`
з чесним `retry_after` (коли звільниться найстаріше місце). Не плутати з
429 провайдера (тимчасовий збій, повторює шлюз) і з денним бюджетом.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from .settings import get

WINDOW = 60.0
_hits: dict[str, deque] = defaultdict(deque)
_lock = threading.Lock()


class RateLimited(Exception):
    def __init__(self, retry_after: float) -> None:
        super().__init__("rate limited")
        self.retry_after = retry_after


def acquire(client: str, now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    limit = get().rate_limit_per_minute
    with _lock:
        hits = _hits[client]
        while hits and hits[0] <= now - WINDOW:
            hits.popleft()
        if len(hits) >= limit:
            raise RateLimited(max(1.0, hits[0] + WINDOW - now))
        hits.append(now)


def reset() -> None:
    with _lock:
        _hits.clear()
