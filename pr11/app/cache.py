"""Кеш відповідей: однакове питання — одна оплата.

Повтори беруться звідусіль: «Повторити» без правок, пʼять натискань
поспіль, двоє операторів над одним зверненням. Кеш повертає готовий
результат, не звертаючись до провайдера, — і це видно операторові,
журналу й бюджету.

Модуль знає `Request` і `Result` з контракту провайдера і більше
нічого: ані хто питає, ані навіщо. Шлюз (`app/gateway.py`) перед
першою спробою питає `get(make_key(...))`, після вдалої генерації
кладе `put`; прапорець `fresh` у `Request.metadata` каже кеш оминути.

Рішення:

* **Ключ** — sha256 від `json.dumps(sort_keys=True)` з провайдера,
  моделі, версії prompt, повідомлень (у них уже текст звернення й
  факти), температури й `max_tokens`. Клієнт, номер чернетки, час — ні.
  Змінилися факти → змінилося повідомлення → інший ключ.
* **TTL** `CACHE_TTL_SECONDS` (за замовчуванням година: факти звернення
  за зміну майже не змінюються, а за день — можуть). Прострочене
  видаляється при читанні й при записі (разом із найстарішими понад
  `MAX_ENTRIES`).
* **Сховище** — словник у памʼяті + файл JSON у `state/` з атомарним
  записом (тимчасовий файл → `os.replace`), щоб кеш переживав
  перезапуск. Файл порожній — лише памʼять.
* **Що кешуємо** — лише повні відповіді основного провайдера
  (`finish_reason` `stop` або порожній), не запасний варіант і не
  шаблон: інакше година «запасних» чернеток після одного збою.
* **`fresh`** оминає читання, але **записує** результат: нова чернетка
  після «Повторити» замінює стару, і наступне «Скласти» віддасть
  саме її — оператор сам попросив новий варіант.
* Пʼять однакових одночасно — **без** обʼєднання запитів у польоті: усі
  пʼять промахнуться (видно в сценарії 9). Обʼєднання заощадило б
  4 звертання, але ускладнило б скасування (одна чернетка скасована —
  чи скасовувати спільну генерацію?). Зафіксовано як компроміс.
* Лічильники `hits/misses/bypassed/stores` — у памʼяті процесу, з
  перезапуском обнуляються (історія — у журналі).

"""

import hashlib
import json
import os
import tempfile
import threading
import time
from dataclasses import asdict
from pathlib import Path

from dotenv import load_dotenv

from .providers.base import Request, Result

load_dotenv()

ENABLED = os.getenv("CACHE_ENABLED", "1") == "1"
TTL_SECONDS = float(os.getenv("CACHE_TTL_SECONDS", "3600"))
MAX_ENTRIES = int(os.getenv("CACHE_MAX_ENTRIES", "500"))
# Порожнє значення — кеш лише в памʼяті процесу.
CACHE_FILE = os.getenv("CACHE_FILE", "state/cache.json")


def settings() -> dict:
    """Чинні налаштування — для сторінки й журналу."""
    return {
        "enabled": ENABLED,
        "ttl_seconds": TTL_SECONDS,
        "max_entries": MAX_ENTRIES,
        "file": CACHE_FILE or None,
    }


_lock = threading.Lock()
_store: dict[str, dict] = {}
_loaded = False
_stats = {"hits": 0, "misses": 0, "bypassed": 0, "stores": 0}


def _load() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    if CACHE_FILE and Path(CACHE_FILE).exists():
        try:
            _store.update(json.loads(Path(CACHE_FILE).read_text(encoding="utf-8")))
        except (ValueError, OSError):
            pass  # зіпсований файл кешу — просто порожній кеш


def _save() -> None:
    if not CACHE_FILE:
        return
    path = Path(CACHE_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".cache-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(_store, f, ensure_ascii=False)
    os.replace(tmp, path)


def _evict(now: float) -> None:
    for key in [k for k, v in _store.items() if v["expires"] <= now]:
        del _store[key]
    if len(_store) > MAX_ENTRIES:
        for key in sorted(_store, key=lambda k: _store[k]["stored"])[:len(_store) - MAX_ENTRIES]:
            del _store[key]


def make_key(request: Request, prompt_version: str) -> str:
    """Ключ кешу для запиту: однакові запити — однаковий ключ, будь-яка
    відмінність у тому, що впливає на відповідь, — інший."""
    canonical = {
        "provider": request.metadata.get("provider"),
        "model": request.model,
        "prompt_version": prompt_version,
        "messages": request.messages,
        "temperature": request.temperature,
        "max_tokens": request.max_tokens,
    }
    raw = json.dumps(canonical, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def note_bypass() -> None:
    with _lock:
        _stats["bypassed"] += 1


def get(key: str) -> Result | None:
    """Результат за ключем, якщо він є й не прострочений; інакше `None`.
    Коли кеш вимкнено — завжди `None`."""
    if not ENABLED:
        return None
    with _lock:
        _load()
        entry = _store.get(key)
        if entry is None or entry["expires"] <= time.time():
            if entry is not None:
                del _store[key]
            _stats["misses"] += 1
            return None
        _stats["hits"] += 1
        data = dict(entry["result"])
    return Result(**data)


def put(key: str, result: Result) -> None:
    """Зберегти результат. Коли кеш вимкнено — нічого не робити."""
    if not ENABLED or result.fallback or result.finish_reason not in (None, "stop"):
        return
    now = time.time()
    data = asdict(result)
    data.update(cached=False, cost=None, cost_estimated=False)
    with _lock:
        _load()
        _store[key] = {"stored": now, "expires": now + TTL_SECONDS, "result": data}
        _stats["stores"] += 1
        _evict(now)
        _save()


def stats() -> dict:
    """Лічильники для `GET /api/usage` і сторінки."""
    with _lock:
        _load()
        lookups = _stats["hits"] + _stats["misses"]
        return {**_stats, "entries": len(_store), "enabled": ENABLED,
                "hit_rate": round(_stats["hits"] / lookups, 3) if lookups else None}


def clear() -> None:
    """Очистити кеш і лічильники (для тестів і сценаріїв)."""
    with _lock:
        _store.clear()
        for k in _stats:
            _stats[k] = 0
        _save()
