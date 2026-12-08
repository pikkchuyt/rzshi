"""Фонові задачі: чернетка генерується не в HTTP-запиті, а окремо.

`POST /api/drafts` повертається одразу з номером чернетки, а робота
триває у фоні: сторінка дізнається про стан через потік подій
(`GET /api/drafts/{id}/events`) або знімок (`GET /api/drafts/{id}`) і
може скасувати її (`POST /api/drafts/{id}/cancel`). Так чернетка не
прив'язана до одного HTTP-зʼєднання: сторінку можна перезавантажити,
а потім відкрити ту саму чернетку й побачити все, що встигло статися.

Модуль не знає, як влаштований шлюз і що саме генерується; він знає
лише `Draft`, події і те, що робота виконується не в потоці запиту.

Що тут дано готовим — реєстр чернеток і події. `emit` додає подію до
журналу чернетки й будить тих, хто чекає; `subscribe` віддає події
від указаного номера і далі в міру надходження, доки чернетка не
дійде до кінцевого статусу. Веб-рівень перетворює це на
server-sent events; реалізація фонової роботи до цього не торкається.

ПР11:

* Ідентифікатор HTTP-запиту передається у фоновий потік **явно**
  (`Draft.http_request_id` → `Request.metadata["http_request_id"]` →
  `extra` кожного запису), а потік запускається ще й у копії контексту
  (`contextvars.copy_context().run`) — тож і записи бібліотек, і записи
  без явного поля мають той самий `request_id`.
* Записи: `draft.created` (звернення, клієнт, `fresh`) і `draft.done` /
  `draft.failed` / `draft.cancelled` (спроб, провайдер, кеш, вартість,
  тривалість). Текст чернетки й звернення — ні.
* `cached`, `cost`, `cost_estimated` — у `Draft`, знімку й події `done`.
* Відмова через бюджет — подія `error` виду `budget`, `retryable=False`.

`start` і `cancel` — рішення:

* Потік (`threading.Thread`, daemon) на чернетку. Кількість одночасних
  звертань до провайдера обмежує шлюз (семафор), а не кількість потоків:
  чернетка, що чекає місця, — у статусі `running` з подією «у черзі до
  моделі», і її теж можна скасувати.
* Порядок: `status: running` → `delta`… → `done` | `error` |
  `cancelled`. Перехід у кінцевий статус — лише через `_finish` під
  замком і лише з не-кінцевого: так скасована чернетка не стане `done`,
  навіть якщо потік завершився на мить пізніше (`_finish` бачить
  прапорець скасування і ставить `cancelled`). Будь-який непередбачений
  виняток ловиться у `_run` і стає `failed` з видом `internal`.
* Скасування — `threading.Event` на чернетку: його ставить `cancel`,
  шлюз опитує між фрагментами, спробами, у паузах і в черзі. Уже
  надісланий текст лишається в чернетці.
* `cancel` невідомої чернетки — `JobNotFound` (404), уже завершеної —
  `JobConflict` (409); повторне скасування ще не завершеної — не
  помилка, повертає знімок.
* Реєстр у памʼяті обрізається: тримаємо не більше `DRAFTS_KEEP`
  завершених чернеток (найстаріші прибираються при створенні нової).
  Перезапуск процесу реєстр втрачає — для однієї зміни оператора це
  прийнятно, у робочому застосунку — сховище (ПР9).

Події, які розуміє сторінка (інші вона показує як є):

    status     {"status": "running", "attempt": 1, "provider": "openai",
                "fallback": false, "detail": "…"}
    delta      {"text": "…"}                      приріст тексту
    done       {"text": "…", "provider": "…", "model": "…",
                "usage": {...}, "elapsed": {...}, "attempts": 2,
                "fallback": false, "warnings": ["…"]}
    error      {"kind": "timeout", "message": "…", "retryable": true}
    status також може мати "reset": true — шлюз почав спробу заново після
    обриву; сторінка очищає частковий текст.
    cancelled  {}

Поля — відправна точка; змінюючи їх, змініть і сторінку.
"""

import contextvars
import datetime
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Iterator

# Статуси, після яких подій більше не буде.
TERMINAL = {"done", "failed", "cancelled"}
log = logging.getLogger("app.jobs")


@dataclass
class Draft:
    """Стан однієї чернетки — те, що зберігається в реєстрі і йде на
    сторінку як знімок.

    `status` — `queued`, `running`, `done`, `failed`, `cancelled`.
    `text` — накопичений текст. `attempts`, `provider`, `model`,
    `fallback` — звідки взявся результат. `error` — остаточна помилка,
    якщо є: `kind`, `message`, `retryable`. `elapsed` — секунди, наприклад
    `{"first_token": 0.8, "total": 4.1}`. `warnings` — зауваження до
    чернетки з `drafting.check`. `events` — журнал подій для потоку;
    у знімок на сторінку не входить.
    """

    draft_id: str
    request_id: str
    client: str
    status: str = "queued"
    text: str = ""
    attempts: int = 0
    provider: str | None = None
    model: str | None = None
    fallback: bool = False
    error: dict | None = None
    usage: dict | None = None
    elapsed: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    cached: bool = False
    cost: float | None = None
    cost_estimated: bool = False
    fresh: bool = False
    http_request_id: str | None = None
    created_at: str = ""
    updated_at: str = ""
    events: list[dict] = field(default_factory=list)


_drafts: dict[str, Draft] = {}
_order: list[str] = []
_lock = threading.Lock()
_changed = threading.Condition(_lock)


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def new_draft(request_id: str, client: str) -> Draft:
    """Створити чернетку зі статусом `queued` і зареєструвати її.
    Роботу не запускає — це справа `start`."""
    draft = Draft(draft_id=uuid.uuid4().hex[:8], request_id=request_id, client=client,
                  created_at=_now(), updated_at=_now())
    with _lock:
        _drafts[draft.draft_id] = draft
        _order.insert(0, draft.draft_id)
    return draft


def get(draft_id: str) -> Draft | None:
    with _lock:
        return _drafts.get(draft_id)


def list_drafts(limit: int = 50) -> list[Draft]:
    """Чернетки, нові першими."""
    with _lock:
        return [_drafts[i] for i in _order[:limit]]


def emit(draft: Draft, event: str, data: dict | None = None) -> None:
    """Додати подію до журналу чернетки й розбудити підписників.

    Статус і текст чернетки ця функція не змінює — це робить фонова
    робота разом із подією, під тим самим замком, якщо їй потрібна
    узгодженість між знімком і потоком.
    """
    with _changed:
        draft.events.append({"id": len(draft.events) + 1, "event": event, "data": data or {}})
        draft.updated_at = _now()
        _changed.notify_all()


def subscribe(draft_id: str, since: int = 0, heartbeat: float = 15.0) -> Iterator[dict | None]:
    """Віддавати події чернетки, починаючи з номера `since + 1`.

    Спершу — ті, що вже є, потім — нові в міру надходження. Завершується,
    коли чернетка в кінцевому статусі й усі події віддано, або коли
    чернетки немає. Якщо подій немає довше за `heartbeat` секунд, віддає
    `None`: веб-рівень надсилає порожній коментар, щоб зʼєднання не
    закрив проксі і щоб помітити, що клієнт відключився.
    """
    while True:
        with _changed:
            draft = _drafts.get(draft_id)
            if draft is None:
                return
            pending = draft.events[since:]
            if not pending:
                if draft.status in TERMINAL:
                    return
                _changed.wait(timeout=heartbeat)
                pending = draft.events[since:]
        if not pending:
            yield None
            continue
        for event in pending:
            yield event
        since += len(pending)

class JobNotFound(Exception):
    pass


class JobConflict(Exception):
    pass


DRAFTS_KEEP = 200
_cancel: dict[str, threading.Event] = {}


def _set(draft: Draft, **fields) -> None:
    with _changed:
        for k, v in fields.items():
            setattr(draft, k, v)
        draft.updated_at = _now()


def _finish(draft: Draft, status: str, event: str, data: dict, **fields) -> None:
    """Єдиний шлях у кінцевий статус: під замком, лише один раз."""
    with _changed:
        if draft.status in TERMINAL:
            return
        if status == "done" and _cancel.get(draft.draft_id, threading.Event()).is_set():
            status, event, data = "cancelled", "cancelled", {}
        for k, v in fields.items():
            setattr(draft, k, v)
        draft.status = status
        draft.updated_at = _now()
        draft.events.append({"id": len(draft.events) + 1, "event": event, "data": data})
        _changed.notify_all()


def _prune() -> None:
    with _lock:
        finished = [i for i in _order if _drafts[i].status in TERMINAL]
        for draft_id in finished[DRAFTS_KEEP:]:
            _order.remove(draft_id)
            _drafts.pop(draft_id, None)
            _cancel.pop(draft_id, None)


def _ids(draft: Draft) -> dict:
    return {"request_id": draft.http_request_id, "draft_id": draft.draft_id, "client": draft.client,
            "sample": draft.request_id}


def _run(draft: Draft, sample: dict) -> None:
    from . import drafting, gateway  # тут, щоб модуль не залежав від них при імпорті
    from .providers.base import ProviderError

    flag = _cancel[draft.draft_id]
    started = time.monotonic()
    try:
        request = drafting.build_request(sample, fresh=draft.fresh)
        request.metadata.update(draft_id=draft.draft_id, http_request_id=draft.http_request_id,
                                client=draft.client)
        _set(draft, status="running")
        emit(draft, "status", {"status": "running", "detail": "надіслано моделі"})

        def on_delta(text: str) -> None:
            with _changed:
                if draft.status in TERMINAL:
                    return
                draft.text += text
            emit(draft, "delta", {"text": text})

        def on_status(info: dict) -> None:
            fields = {}
            if "attempt" in info:
                fields["attempts"] = info["attempt"]
            if "provider" in info:
                fields["provider"] = info["provider"]
            if info.get("fallback"):
                fields["fallback"] = True
            if info.get("reset"):
                fields["text"] = ""
            _set(draft, **fields)
            emit(draft, "status", {"status": "running", **info})

        result = gateway.generate(request, on_delta, on_status, flag.is_set)
        total = round(time.monotonic() - started, 3)
        warnings = drafting.check(result.text, sample)
        elapsed = {"first_token": result.first_token, "total": total}
        _finish(draft, "done", "done",
                {"text": result.text, "provider": result.provider, "model": result.model, "usage": result.usage,
                 "elapsed": elapsed, "attempts": result.attempts, "fallback": result.fallback,
                 "warnings": warnings, "cached": result.cached, "cost": result.cost,
                 "cost_estimated": result.cost_estimated},
                text=result.text, provider=result.provider, model=result.model, usage=result.usage,
                elapsed=elapsed, attempts=result.attempts, fallback=result.fallback, warnings=warnings,
                cached=result.cached, cost=result.cost, cost_estimated=result.cost_estimated)
        log.info("draft.done", extra={**_ids(draft), "status": draft.status, "attempts": result.attempts,
                                      "provider": result.provider, "model": result.model, "cached": result.cached,
                                      "fallback": result.fallback, "cost_usd": result.cost,
                                      "cost_estimated": result.cost_estimated, "warnings": len(warnings),
                                      "first_token_s": result.first_token, "duration_s": total})
    except ProviderError as exc:
        elapsed = {"total": round(time.monotonic() - started, 3)}
        if exc.kind == "cancelled":
            _finish(draft, "cancelled", "cancelled", {"text_kept": bool(draft.text)}, elapsed=elapsed)
            log.info("draft.cancelled", extra={**_ids(draft), "attempts": draft.attempts,
                                               "kept_chars": len(draft.text), "duration_s": elapsed["total"]})
        else:
            error = {"kind": exc.kind, "message": exc.message, "retryable": exc.retryable,
                     "request_id": draft.http_request_id}
            if exc.retry_after:
                error["retry_after"] = exc.retry_after
            cost = getattr(exc, "cost", None)
            _finish(draft, "failed", "error", {**error, "cost": cost}, error=error, elapsed=elapsed, cost=cost,
                    cost_estimated=getattr(exc, "cost_estimated", False))
            log.error("draft.failed", extra={**_ids(draft), "kind": exc.kind, "attempts": draft.attempts,
                                             "cost_usd": cost, "duration_s": elapsed["total"]})
    except Exception:  # noqa: BLE001 — жоден виняток не лишає чернетку в running
        log.exception("draft.crashed", extra=_ids(draft))
        error = {"kind": "internal", "message": "Внутрішня помилка застосунку. Спробуйте ще раз.",
                 "retryable": True, "request_id": draft.http_request_id}
        _finish(draft, "failed", "error", error, error=error)


def start(sample: dict, client: str, fresh: bool = False) -> Draft:
    """Створити чернетку для звернення `sample` і запустити генерацію у
    фоні. Повертає чернетку одразу — найімовірніше, ще `queued`.
    `fresh` — оминути кеш (кнопка «Повторити»)."""
    from . import telemetry

    _prune()
    draft = new_draft(sample["id"], client)
    draft.fresh = fresh
    draft.http_request_id = telemetry.request_id_var.get()
    _cancel[draft.draft_id] = threading.Event()
    log.info("draft.created", extra={**_ids(draft), "fresh": fresh})
    emit(draft, "status", {"status": "queued", "detail": "у черзі"})
    ctx = contextvars.copy_context()
    threading.Thread(target=ctx.run, args=(_run, draft, sample), daemon=True,
                     name=f"draft-{draft.draft_id}").start()
    return draft


def cancel(draft_id: str) -> Draft:
    """Попросити фонову роботу зупинитися. Невідома — `JobNotFound`,
    уже завершена — `JobConflict`."""
    draft = get(draft_id)
    if draft is None:
        raise JobNotFound(draft_id)
    with _lock:
        if draft.status in TERMINAL:
            raise JobConflict(draft.status)
        _cancel[draft_id].set()
    emit(draft, "status", {"status": draft.status, "detail": "скасовуємо…"})
    return draft
