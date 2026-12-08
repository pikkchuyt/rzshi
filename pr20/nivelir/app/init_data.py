"""Ініціалізація даних: `python -m app.init_data` — створює схему сховища й
каталоги стану. Безпечно запускати повторно (CREATE IF NOT EXISTS)."""

from pathlib import Path

from . import storage
from .settings import get

if __name__ == "__main__":
    s = get()
    for path in (Path(s.db_path).parent, Path(s.log_file).parent):
        path.mkdir(parents=True, exist_ok=True)
    n = storage.init()
    print(f"Сховище готове: {s.db_path} (перервано незавершених задач: {n})")
