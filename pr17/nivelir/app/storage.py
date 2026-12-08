"""Сховище — SQLite за модулем; схему створює код (`init()`).

Таблиці:

* `runs` — ходи: власник (`owner`), стан задачі, вхід, прочитаний з фото
  текст, результат (поточна й початкова версії після правок), походження,
  помилка, час підтвердження, ключ ідемпотентності. Фото не зберігається —
  лише його розмір у журналі.
* `cache` — кеш відповідей моделі (див. `cache.py`).

Власник перевіряється тут, на рівні запиту до бази (`get_run(owner, id)`):
чужий хід для маршруту не існує (404), а не «заборонено» (403) — так не
видно, що такий ідентифікатор узагалі є.

Тести підміняють файл через `DB_PATH` (тимчасовий каталог); `:memory:` не
підходить, бо фонова задача працює в іншому потоці з власним з'єднанням.
Відмінність від справжнього: та сама SQLite, тож тест не перевіряє лише
поведінку диска, що заповнився, і доступ із кількох процесів.
"""

from __future__ import annotations

import datetime
import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path

from .settings import get

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    status TEXT NOT NULL,
    stage TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    input_kind TEXT NOT NULL,
    input_text TEXT,
    ocr_text TEXT,
    params_json TEXT NOT NULL,
    result_json TEXT,
    original_json TEXT,
    provenance_json TEXT,
    error_json TEXT,
    confirmed_at TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    idem_key TEXT,
    request_id TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS runs_idem ON runs(owner, idem_key) WHERE idem_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS runs_owner ON runs(owner, created_at);
CREATE TABLE IF NOT EXISTS cache (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    created REAL NOT NULL
);
"""

_lock = threading.RLock()
_JSON = {"params_json": "params", "result_json": "result", "original_json": "original_result",
         "provenance_json": "provenance", "error_json": "error"}


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect():
    path = Path(get().db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with _lock:
            yield conn
            conn.commit()
    finally:
        conn.close()


def init() -> int:
    """Створити схему (безпечно повторювати). Задачі, що лишилися в стані
    `queued`/`running` після перезапуску, позначаються як перервані —
    інакше вони «висіли б» вічно. Повертає кількість таких задач."""
    with connect() as c:
        c.executescript(SCHEMA)
        err = json.dumps({"kind": "unavailable", "retryable": True, "request_id": None,
                          "message": "Обробку перервано перезапуском сервера. Повторіть, будь ласка."},
                         ensure_ascii=False)
        cur = c.execute("UPDATE runs SET status='failed', stage=NULL, error_json=?, updated_at=? "
                        "WHERE status IN ('queued','running')", (err, now()))
        return cur.rowcount


def health() -> str:
    try:
        with connect() as c:
            c.execute("SELECT 1 FROM runs LIMIT 1")
        return "ok"
    except Exception:  # noqa: BLE001
        return "error"


def _row(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    d = dict(row)
    for col, key in _JSON.items():
        raw = d.pop(col)
        d[key] = json.loads(raw) if raw else None
    return d


def create_run(owner: str, input_kind: str, input_text: str | None, params: dict, idem_key: str | None,
               request_id: str | None) -> tuple[dict, bool]:
    """Новий хід. Якщо в цього власника вже є хід із тим самим ключем
    ідемпотентності — повертає його і `False` (повторне надсилання форми не
    створює другу задачу й не витрачає другий виклик моделі)."""
    with connect() as c:
        if idem_key:
            row = c.execute("SELECT * FROM runs WHERE owner=? AND idem_key=?", (owner, idem_key)).fetchone()
            if row:
                return _row(row), False
        run_id = uuid.uuid4().hex[:12]
        t = now()
        c.execute("INSERT INTO runs (id, owner, status, stage, created_at, updated_at, input_kind, input_text, "
                  "params_json, idem_key, request_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (run_id, owner, "queued", "queued", t, t, input_kind, input_text,
                   json.dumps(params, ensure_ascii=False), idem_key, request_id))
        return _row(c.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()), True


def get_run(owner: str, run_id: str) -> dict | None:
    with connect() as c:
        return _row(c.execute("SELECT * FROM runs WHERE id=? AND owner=?", (run_id, owner)).fetchone())


def get_run_any(run_id: str) -> dict | None:
    """Без перевірки власника — лише для фонової задачі, що вже має свій хід."""
    with connect() as c:
        return _row(c.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone())


def list_runs(owner: str, limit: int = 50) -> list[dict]:
    with connect() as c:
        rows = c.execute("SELECT * FROM runs WHERE owner=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                         (owner, limit)).fetchall()
    return [_row(r) for r in rows]


def update_run(run_id: str, *, expect_status: tuple[str, ...] | None = None, **fields) -> bool:
    """Оновити поля. `expect_status` — умовне оновлення (лише якщо хід у
    одному з цих станів): так скасований хід не стане `done`, а підтверджений
    не підтвердиться вдруге."""
    cols, values = [], []
    for key, value in fields.items():
        col = next((c for c, k in _JSON.items() if k == key), key)
        if col in _JSON:
            value = json.dumps(value, ensure_ascii=False) if value is not None else None
        cols.append(f"{col}=?")
        values.append(value)
    cols.append("updated_at=?")
    values.append(now())
    sql = f"UPDATE runs SET {', '.join(cols)} WHERE id=?"
    values.append(run_id)
    if expect_status:
        sql += f" AND status IN ({','.join('?' * len(expect_status))})"
        values.extend(expect_status)
    with connect() as c:
        return c.execute(sql, values).rowcount == 1


def cache_get(key: str, ttl: float, now_ts: float) -> str | None:
    with connect() as c:
        row = c.execute("SELECT value_json, created FROM cache WHERE key=?", (key,)).fetchone()
        if row is None:
            return None
        if now_ts - row["created"] > ttl:
            c.execute("DELETE FROM cache WHERE key=?", (key,))
            return None
        return row["value_json"]


def cache_put(key: str, value: str, now_ts: float) -> None:
    with connect() as c:
        c.execute("INSERT OR REPLACE INTO cache (key, value_json, created) VALUES (?,?,?)", (key, value, now_ts))


def cache_clear() -> None:
    with connect() as c:
        c.execute("DELETE FROM cache")
