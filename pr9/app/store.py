"""Сховище стану звернень: зберегти, прочитати, перелічити.

Стан живе поза памʼяттю процесу, бо звернення чекає на оператора
довше, ніж живе один процес застосунку. Модуль не знає ані про модель,
ані про магазин, ані про кроки workflow: він зберігає `Run` і
повертає його таким, яким зберіг.

Каталог — `RUNS_DIR` з `.env` (за замовчуванням `runs/` у папці
роботи). До репозиторію він не потрапляє: там тексти звернень клієнтів.

Функції нижче — заготовки. Рішення з розділу 2 практичної роботи:

* у чому зберігати: JSON-файл на звернення чи SQLite (`sqlite3` зі
  стандартної бібліотеки) — і що це змінює для переліку за статусом;
* як записувати, щоб збій посередині запису не лишив зіпсованого файлу;
* як перетворити `Run` на JSON і назад, разом зі списком `Step`;
* що робити, якщо два запити одночасно змінюють те саме звернення —
  наприклад, оператор двічі натиснув «підтвердити». Чи це справа
  сховища, чи workflow?
"""

import json
import os
import tempfile
import threading
from contextlib import contextmanager
from dataclasses import asdict, fields
from pathlib import Path

from dotenv import load_dotenv

from .state import Run, Step

load_dotenv()

RUNS_DIR = Path(os.getenv("RUNS_DIR", "runs"))
_RUN_FIELDS = {f.name for f in fields(Run)}
_STEP_FIELDS = {f.name for f in fields(Step)}
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()

# Рішення: один JSON-файл на звернення. Звернень — десятки, перелік за
# статусом — перебір файлів (для тисяч узяв би SQLite з індексом за статусом).
# Атомарність: пишемо в тимчасовий файл у тому ж каталозі, fsync, потім
# os.replace — на диску завжди або старий, або новий стан, ніколи не
# половина. Одночасні зміни одного звернення (подвійне «підтвердити»)
# серіалізує `lock(run_id)`; що робити з повтором — вирішує workflow.


def _path(run_id: str) -> Path:
    if not run_id or not all(c.isalnum() or c in "-_" for c in run_id):
        raise ValueError("некоректний номер звернення")
    return RUNS_DIR / f"{run_id}.json"


def to_dict(run: Run) -> dict:
    return asdict(run)


def from_dict(data: dict) -> Run:
    steps = [Step(**{k: v for k, v in s.items() if k in _STEP_FIELDS}) for s in data.get("steps", [])]
    run = Run(**{k: v for k, v in data.items() if k in _RUN_FIELDS and k != "steps"})
    run.steps = steps
    return run


def save(run: Run) -> None:
    """Зберегти стан звернення атомарно, замінивши попередній."""
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    target = _path(run.run_id)
    fd, tmp = tempfile.mkstemp(prefix=f".{run.run_id}.", suffix=".tmp", dir=RUNS_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(to_dict(run), fh, ensure_ascii=False, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def load(run_id: str) -> Run | None:
    """Прочитати стан звернення; `None`, якщо такого немає."""
    try:
        path = _path(run_id)
    except ValueError:
        return None
    if not path.exists():
        return None
    return from_dict(json.loads(path.read_text(encoding="utf-8")))


def list_runs(status: str | None = None) -> list[Run]:
    """Усі звернення (за потреби — з певним статусом), нові першими."""
    if not RUNS_DIR.exists():
        return []
    runs = []
    for path in RUNS_DIR.glob("*.json"):
        try:
            run = from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            continue
        if status is None or run.status == status:
            runs.append(run)
    return sorted(runs, key=lambda r: r.created_at or "", reverse=True)


@contextmanager
def lock(run_id: str):
    """Взаємне виключення для одного звернення в межах процесу."""
    with _locks_guard:
        lk = _locks.setdefault(run_id, threading.Lock())
    with lk:
        yield
