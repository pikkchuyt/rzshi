"""Прикладний сервіс: сценарій «журнал → перевірений хід» без HTTP.

Цим модулем користуються контролер (`main.py`), прогін набору прикладів
(`eval/targets/journal.py`) і тести. Тут — порядок кроків, власник даних,
стани ходу; немає ні HTTP, ні тексту інструкцій, ні назви моделі.

Кроки сценарію (межа з паспорта):
1. перевірка входу — код (`check_input`);
2. фото → текст — модель, додатковий компонент (`ocr.read_image`);
3. текст → структура — модель з перевіркою (`orchestration.parse_journal`);
4. перевищення, нев'язка, допуск, поправки, відмітки — код (`compute`);
5. виправлення відліків — людина, перерахунок — код (`edit`);
6. прийняття ходу — людина, перевірка й ідемпотентність — код (`confirm`).
"""

from __future__ import annotations

import csv
import io
import logging
import time

from . import compute as computing
from . import budget, jobs, limits, ocr, storage, telemetry
from .models import EditIn, LevelingResult, ParsedJournal, ParsedStation, Benchmark, Provenance, RunParams
from .orchestration import OrchestrationError, parse_journal
from .settings import get

log = logging.getLogger("app.service")

# Вид помилки → (HTTP-статус, retryable за замовчуванням). Закритий перелік;
# усе непередбачене — `internal`.
ERRORS = {
    "validation": (422, False), "not_found": (404, False), "conflict": (409, False), "forbidden": (401, False),
    "rate_limit": (429, True), "budget": (429, False), "unavailable": (503, True), "timeout": (504, True),
    "auth": (503, False), "bad_request": (502, False), "invalid_output": (502, True), "ocr_failed": (503, True),
    "cancelled": (409, False), "ai_disabled": (503, False), "internal": (500, False),
}


class ServiceError(Exception):
    def __init__(self, kind: str, message: str, *, retryable: bool | None = None, retry_after: float | None = None,
                 fields: list[dict] | None = None) -> None:
        super().__init__(message)
        self.kind = kind if kind in ERRORS else "internal"
        self.message = message
        self.retryable = ERRORS[self.kind][1] if retryable is None else retryable
        self.retry_after = retry_after
        self.fields = fields

    @property
    def status(self) -> int:
        return ERRORS[self.kind][0]

    def info(self, request_id: str | None) -> dict:
        out = {"kind": self.kind, "message": self.message, "retryable": self.retryable, "request_id": request_id}
        if self.fields:
            out["fields"] = self.fields
        return out


def limits_public() -> dict:
    """Межі входу для інтерфейсу — щоб браузер перевіряв те саме, що сервер."""
    s = get()
    return {"max_text_chars": s.max_text_chars, "max_image_mb": s.max_image_mb,
            "image_types": sorted(ocr.IMAGE_TYPES), "level_classes": ["technical", "IV"],
            "reading_mm": [computing.READING_MIN, computing.READING_MAX], "max_stations": s.max_stations,
            "ocr_enabled": s.ocr_enabled and s.ai_enabled, "ai_enabled": s.ai_enabled}


def check_input(text: str | None, image: bytes | None, image_type: str | None) -> tuple[str | None, str | None]:
    """Перевірка до звертання до моделі. Повертає (текст, тип зображення)."""
    s = get()
    errors = []
    text = (text or "").strip() or None
    if text is None and image is None:
        errors.append({"field": "text", "message": "Вставте текст журналу або додайте фото сторінки."})
    if text is not None and image is not None:
        errors.append({"field": "image", "message": "Надішліть або текст, або фото — не обидва одразу."})
    if text is not None and len(text) > s.max_text_chars:
        errors.append({"field": "text", "message": f"Текст довший за {s.max_text_chars} символів."})
    mime = None
    if image is not None:
        if len(image) == 0:
            errors.append({"field": "image", "message": "Файл порожній."})
        elif len(image) > s.max_image_mb * 1024 * 1024:
            errors.append({"field": "image", "message": f"Файл більший за {s.max_image_mb:g} МБ."})
        else:
            mime = ocr.sniff(image)
            if mime is None:
                errors.append({"field": "image", "message": "Підтримуються лише JPEG і PNG (файл не є зображенням "
                                                            "цього типу або пошкоджений)."})
            elif image_type and image_type not in ocr.IMAGE_TYPES:
                errors.append({"field": "image", "message": "Підтримуються лише JPEG і PNG."})
        if not (s.ai_enabled and s.ocr_enabled):
            errors.append({"field": "image", "message": "Читання фото вимкнено — наберіть текст."})
    if errors:
        raise ServiceError("validation", errors[0]["message"], fields=errors)
    return text, mime


# --- сам сценарій (синхронно, без сховища) ---------------------------------------

def run_scenario(text: str | None = None, image: bytes | None = None, image_type: str | None = None,
                 params: RunParams | None = None, *, run_id: str | None = None, owner: str | None = None,
                 fresh: bool = False, on_stage=None, on_status=None, is_cancelled=None) -> dict:
    """Повний сценарій для одного входу. Повертає
    `{"result", "provenance", "ocr_text", "warnings"}` або підіймає
    `OrchestrationError`."""
    params = params or RunParams()
    s = get()
    deadline = time.monotonic() + s.request_deadline_s
    on_stage = on_stage or (lambda _stage: None)
    ocr_text, ocr_model, warnings = None, None, []
    cost = 0.0
    cached = True
    if image is not None:
        on_stage("ocr")
        outcome = ocr.read_image(image, image_type or ocr.sniff(image) or "image/png", deadline=deadline,
                                 run_id=run_id, owner=owner, fresh=fresh, on_status=on_status,
                                 is_cancelled=is_cancelled)
        ocr_text, ocr_model, cost, cached = outcome.text, outcome.model, outcome.cost, outcome.cached
        warnings += outcome.warnings
        text = ocr_text
    on_stage("parse")
    parsed = parse_journal(text or "", level_class=params.level_class, start_height=params.start_height_m,
                           end_height=params.end_height_m, deadline=deadline, run_id=run_id, owner=owner,
                           fresh=fresh, on_status=on_status, is_cancelled=is_cancelled)
    on_stage("compute")
    result = computing.compute(parsed.parsed, level_class=params.level_class,
                               start_height_m=params.start_height_m, end_height_m=params.end_height_m)
    if parsed.fallback and parsed.provider == "rules":
        result.warnings.insert(0, "розібрано правилами без моделі — перевірте таблицю уважніше")
    result.warnings = warnings + result.warnings
    provenance = Provenance(provider=parsed.provider, model=parsed.model, prompt_version=parsed.prompt_version,
                            ocr=image is not None, ocr_model=ocr_model, fallback=parsed.fallback,
                            cached=parsed.cached and cached, attempts=parsed.attempts,
                            cost_usd=round(cost + parsed.cost, 8))
    log.info("scenario.done", extra={"run_id": run_id, "result_status": result.status,
                                     "misclosure_mm": result.misclosure_mm, "tolerance_mm": result.tolerance_mm,
                                     "stations": len(result.stations), "cost_usd": provenance.cost_usd,
                                     "fallback": provenance.fallback, "cached": provenance.cached})
    return {"result": result, "provenance": provenance, "ocr_text": ocr_text}


# --- ходи у сховищі й фонова обробка ---------------------------------------------

def submit(owner: str, *, text: str | None, image: bytes | None, image_type: str | None, params: RunParams,
           idem_key: str | None, request_id: str | None, fresh: bool = False) -> tuple[dict, bool]:
    text, mime = check_input(text, image, image_type)
    existing = None
    if idem_key:
        with storage.connect() as c:
            existing = c.execute("SELECT id FROM runs WHERE owner=? AND idem_key=?", (owner, idem_key)).fetchone()
    if existing is None:
        if get().ai_enabled:
            try:
                budget.check()  # вичерпаний бюджет видно одразу, а не після створення задачі
            except budget.BudgetExceeded as exc:
                raise ServiceError("budget", f"Денний ліміт витрат на модель вичерпано. Ліміт відновиться "
                                             f"{exc.resets_at[:16].replace('T', ' ')} UTC.",
                                   retry_after=exc.retry_after) from None
        try:
            limits.acquire(owner)
        except limits.RateLimited as exc:
            raise ServiceError("rate_limit", f"Забагато ходів за хвилину. Спробуйте через {exc.retry_after:.0f} с.",
                               retry_after=exc.retry_after) from None
    run, created = storage.create_run(owner, "image" if image is not None else "text", text,
                                      params.model_dump(), idem_key, request_id)
    if created:
        jobs.start(run["id"], lambda: _process(run["id"], owner, text, image, mime, params, fresh))
    return run, created


def _process(run_id: str, owner: str, text, image, mime, params: RunParams, fresh: bool) -> None:
    flag = jobs.cancel_flag(run_id)
    storage.update_run(run_id, status="running", stage="ocr" if image is not None else "parse",
                       expect_status=("queued",))
    jobs.emit(run_id, "status", {"status": "running"})

    def on_stage(stage: str) -> None:
        storage.update_run(run_id, stage=stage, expect_status=("running",))
        jobs.emit(run_id, "stage", {"stage": stage})

    def on_status(info: dict) -> None:
        jobs.emit(run_id, "status", {k: v for k, v in info.items() if v is not None})

    try:
        out = run_scenario(text, image, mime, params, run_id=run_id, owner=owner, fresh=fresh, on_stage=on_stage,
                           on_status=on_status, is_cancelled=flag.is_set)
    except OrchestrationError as exc:
        err = ServiceError(exc.kind, exc.message, retryable=exc.retryable, retry_after=exc.retry_after)
        info = err.info(telemetry.request_id_var.get())  # ідентифікатор запиту, що створив хід
        if exc.retry_after:
            info["retry_after"] = round(exc.retry_after)
        status = "cancelled" if exc.kind == "cancelled" else "failed"
        if storage.update_run(run_id, status=status, stage=None, error=info, expect_status=("running",)):
            jobs.emit(run_id, status, {"error": info})  # скасований ззовні хід уже має свою подію
        log.log(logging.INFO if status == "cancelled" else logging.WARNING, f"run.{status}",
                extra={"run_id": run_id, "kind": exc.kind, "detail": exc.detail})
        return
    except Exception as exc:  # noqa: BLE001 — непередбачене → internal, задача не «висить»
        log.exception("run.internal", extra={"run_id": run_id, "error_type": type(exc).__name__})
        info = ServiceError("internal", "Внутрішня помилка сервера. Повідомте ідентифікатор запиту.").info(
            telemetry.request_id_var.get())
        storage.update_run(run_id, status="failed", stage=None, error=info, expect_status=("running",))
        jobs.emit(run_id, "failed", {"error": info})
        return
    if flag.is_set():
        if storage.update_run(run_id, status="cancelled", stage=None, expect_status=("running",)):
            jobs.emit(run_id, "cancelled", {})
        return
    ok = storage.update_run(run_id, status="done", stage=None, ocr_text=out["ocr_text"],
                            result=out["result"].model_dump(), provenance=out["provenance"].model_dump(),
                            expect_status=("running",))
    if ok:
        jobs.emit(run_id, "done", {"status": out["result"].status})
        log.info("run.done", extra={"run_id": run_id, "result_status": out["result"].status})


def get_run(owner: str, run_id: str) -> dict:
    run = storage.get_run(owner, run_id)
    if run is None:
        raise ServiceError("not_found", "Хід не знайдено.")
    return run


def cancel(owner: str, run_id: str) -> dict:
    run = get_run(owner, run_id)
    if run["status"] not in ("queued", "running"):
        raise ServiceError("conflict", "Хід уже оброблено — скасовувати нічого.")
    jobs.cancel_flag(run_id).set()
    if storage.update_run(run_id, status="cancelled", stage=None, expect_status=("queued", "running")):
        jobs.emit(run_id, "cancelled", {})
    return get_run(owner, run_id)


def edit(owner: str, run_id: str, payload: EditIn) -> dict:
    """Людина виправила відліки → сервер перевіряє й перераховує. Початковий
    результат моделі зберігається в `original_result` (лише при першій правці)."""
    run = get_run(owner, run_id)
    if run["status"] != "done" or run["result"] is None:
        raise ServiceError("conflict", "Редагувати можна лише оброблений хід.")
    if run["confirmed_at"]:
        raise ServiceError("conflict", "Хід уже прийнято — правки неможливі. Створіть новий хід.")
    ns = [st.n for st in payload.stations]
    if len(ns) != len(set(ns)):
        raise ServiceError("validation", "Номери станцій повторюються.",
                           fields=[{"field": "stations", "message": "Номери станцій повторюються."}])
    current = LevelingResult(**run["result"])
    params = RunParams(**run["params"])
    parsed = ParsedJournal(
        start=Benchmark(name=current.start.name, height_m=payload.start_height_m if payload.start_height_m is not None
                        else current.start.height_m),
        end=Benchmark(name=current.end.name, height_m=payload.end_height_m if payload.end_height_m is not None
                      else current.end.height_m),
        closed_loop=current.closed_loop,
        stations=[ParsedStation(**st.model_dump()) for st in payload.stations], missing=[], unclear_stations=[])
    result = computing.compute(parsed, level_class=params.level_class)
    provenance = dict(run["provenance"] or {})
    provenance["edited"] = True
    ok = storage.update_run(run_id, result=result.model_dump(), provenance=provenance,
                            original_result=run["original_result"] or run["result"], version=run["version"] + 1,
                            expect_status=("done",))
    if not ok:
        raise ServiceError("conflict", "Хід змінився під час правки — оновіть сторінку.")
    log.info("run.edited", extra={"run_id": run_id, "version": run["version"] + 1, "result_status": result.status})
    return get_run(owner, run_id)


def confirm(owner: str, run_id: str, version: int | None = None) -> dict:
    """Прийняти хід. Повторне підтвердження нічого не змінює і повертає той
    самий хід (ідемпотентно); `version` захищає від підтвердження не тієї
    версії, яку бачила людина."""
    run = get_run(owner, run_id)
    if run["confirmed_at"]:
        return run
    if run["status"] != "done" or run["result"] is None:
        raise ServiceError("conflict", "Підтвердити можна лише оброблений хід.")
    if version is not None and version != run["version"]:
        raise ServiceError("conflict", "Хід змінився після того, як ви його переглянули. Оновіть сторінку.")
    if run["result"]["status"] != "ok":
        raise ServiceError("conflict", "Хід не в допуску або бракує даних — прийняти його не можна. Виправте "
                                       "відліки або перевиміряйте.")
    with storage.connect() as c:
        c.execute("UPDATE runs SET confirmed_at=?, updated_at=? WHERE id=? AND confirmed_at IS NULL",
                  (storage.now(), storage.now(), run_id))
    log.info("run.confirmed", extra={"run_id": run_id, "version": run["version"]})
    return get_run(owner, run_id)


def rerun(owner: str, run_id: str, request_id: str | None) -> dict:
    """Повтор як новий хід (старий з правками лишається). Фото не зберігається,
    тому для ходу з фото повторюється розбір прочитаного тексту."""
    run = get_run(owner, run_id)
    if run["status"] in ("queued", "running"):
        raise ServiceError("conflict", "Хід ще обробляється.")
    text = run["input_text"] or run["ocr_text"]
    if not text:
        raise ServiceError("conflict", "Немає тексту для повтору — завантажте фото ще раз.")
    new, _ = submit(owner, text=text, image=None, image_type=None, params=RunParams(**run["params"]), idem_key=None,
                    request_id=request_id, fresh=True)
    return new


def export_csv(owner: str, run_id: str) -> str:
    run = get_run(owner, run_id)
    if not run["confirmed_at"]:
        raise ServiceError("conflict", "Вивантаження доступне після прийняття ходу.")
    r = LevelingResult(**run["result"])
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["станція", "задня точка", "передня точка", "задній, мм", "передній, мм", "довжина, м",
                "h, мм", "поправка, мм", "h випр., мм", "відмітка передньої точки, м"])
    heights = {i: p.height_m for i, p in enumerate(r.points)}
    for i, st in enumerate(r.stations):
        w.writerow([st.n, st.back_point or "", st.fore_point or "", st.back_mm, st.fore_mm, st.distance_m or "",
                    st.h_mm, st.correction_mm, st.h_corrected_mm, heights.get(i, "")])
    w.writerow([])
    w.writerow(["Σh, мм", r.sum_h_mm, "нев'язка, мм", r.misclosure_mm, "допуск, мм", r.tolerance_mm, r.tolerance_rule])
    return buf.getvalue()
