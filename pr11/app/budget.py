"""Денний ліміт витрат: скільки застосунок може витратити за добу.

Обмеження частоти з ПР10 рахує запити за хвилину і не завадить
витратити місячний бюджет рівномірним потоком. Тут рахуються гроші за
день на весь застосунок. Ліній дві: мʼяка — попередження на частці
`WARN_AT` (оператор бачить, журнал отримує `WARNING`), жорстка —
відмова після вичерпання.

Модуль знає лише суму, ліміт і день. Шлюз (`app/gateway.py`) викликає
`check()` перед платним звертанням до провайдера і `record(cost)`
після нього; веб-рівень показує `status()` на сторінці.

Рішення:

* **Де перевіряти**: у шлюзі перед кожним платним звертанням (кожною
  спробою, бо й невдала спроба могла витратити токени), не перед кешем;
  і ще раз у веб-рівні до запуску фонової роботи (`check()` без
  резервування) — щоб оператор дізнався одразу відповіддю 429, а не
  подією через секунду.
* **Два одночасні на залишок**: без резервування — обидва пройдуть і
  буде невелике перевищення (не більше вартості однієї чернетки, ≈
  0.001 $ на gemini-3.1-flash-lite). Свідомо прийнято: резервування
  оцінки ускладнює облік, а перевищення обмежене `MAX_CONCURRENT`
  звертаннями. Видно в сценарії 16.
* **Стан на диску**: `state/budget.json` `{"day", "spent", "warned"}`,
  атомарний запис (тимчасовий файл → `os.replace`). Перезапуск не
  «поповнює» бюджет.
* **Межа доби** — опівночі за **UTC** (так рахують ліміти провайдера; і
  сервер не залежить від часового поясу машини). `resets_at` — у
  повідомленні для людини перекладається в місцевий час сторінкою.
* Бюджет вичерпався посеред чернетки — **дати завершити**: перевірка
  перед спробою, а не між фрагментами; обірвана чернетка — це гроші,
  витрачені даремно.
* Вартість `None` — рахуємо як 0 і пишемо в журнал `cost_unknown`
  (шлюз підставляє оцінку там, де можливо, тож `None` — рідкість).

"""

import datetime
import json
import logging
import os
import tempfile
import threading
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DAILY_USD = float(os.getenv("BUDGET_DAILY_USD", "1.00"))
WARN_AT = float(os.getenv("BUDGET_WARN_AT", "0.8"))
BUDGET_FILE = os.getenv("BUDGET_FILE", "state/budget.json")


class BudgetExceeded(Exception):
    """Денний ліміт вичерпано. `spent`, `limit` — у доларах; `resets_at` —
    коли ліміт відновиться, у форматі ISO."""

    def __init__(self, spent: float, limit: float, resets_at: str) -> None:
        super().__init__(f"денний ліміт витрат {limit:.2f} $ вичерпано (витрачено {spent:.4f} $); "
                         f"відновиться {resets_at}")
        self.spent = spent
        self.limit = limit
        self.resets_at = resets_at


def settings() -> dict:
    """Чинні налаштування — для сторінки."""
    return {"daily_usd": DAILY_USD, "warn_at": WARN_AT, "file": BUDGET_FILE}


log = logging.getLogger("app.budget")
_lock = threading.Lock()


def _today() -> datetime.date:
    return datetime.datetime.now(datetime.timezone.utc).date()


def _resets_at(day: datetime.date) -> str:
    nxt = datetime.datetime.combine(day + datetime.timedelta(days=1), datetime.time(), datetime.timezone.utc)
    return nxt.isoformat()


def _read() -> dict:
    day = _today().isoformat()
    path = Path(BUDGET_FILE) if BUDGET_FILE else None
    state = {"day": day, "spent": 0.0, "warned": False}
    if path and path.exists():
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            if saved.get("day") == day:
                state.update(saved)
        except (ValueError, OSError):
            log.warning("budget.state_unreadable")
    return state


def _write(state: dict) -> None:
    if not BUDGET_FILE:
        return
    path = Path(BUDGET_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".budget-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, path)


def check(expected_cost: float | None = None) -> None:
    """Переконатися, що платний виклик ще дозволений; інакше підняти
    `BudgetExceeded`. Резервування не робимо (див. вище)."""
    with _lock:
        state = _read()
    if state["spent"] + (expected_cost or 0.0) >= DAILY_USD:
        raise BudgetExceeded(state["spent"], DAILY_USD, _resets_at(datetime.date.fromisoformat(state["day"])))


def record(cost: float | None) -> None:
    """Зарахувати вартість виконаного звертання до витрат дня."""
    if cost is None:
        log.info("budget.cost_unknown")
        return
    with _lock:
        state = _read()
        state["spent"] = round(state["spent"] + cost, 8)
        crossed = not state["warned"] and state["spent"] >= DAILY_USD * WARN_AT
        if crossed:
            state["warned"] = True
        _write(state)
    if crossed:
        log.warning("budget.warning", extra={"spent_usd": state["spent"], "limit_usd": DAILY_USD, "warn_at": WARN_AT})
    if state["spent"] >= DAILY_USD:
        log.error("budget.exceeded", extra={"spent_usd": state["spent"], "limit_usd": DAILY_USD})


def status() -> dict:
    """Стан для `GET /api/usage` і сторінки."""
    with _lock:
        state = _read()
    spent = state["spent"]
    return {"day": state["day"], "spent": round(spent, 6), "limit": DAILY_USD,
            "remaining": round(max(DAILY_USD - spent, 0.0), 6),
            "warning": spent >= DAILY_USD * WARN_AT, "exceeded": spent >= DAILY_USD,
            "resets_at": _resets_at(datetime.date.fromisoformat(state["day"]))}


def reset() -> None:
    """Обнулити (для тестів і сценаріїв)."""
    with _lock:
        _write({"day": _today().isoformat(), "spent": 0.0, "warned": False})
