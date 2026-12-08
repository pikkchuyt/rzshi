"""Шлюз до моделі — єдиний шлях до провайдера (перенесено з ПР10–ПР11).

Знає: провайдера й модель (з налаштувань), таймаути, повтори, одночасність,
запобіжник, бюджет, кеш, вартість. Не знає: що саме генерується (розбір чи
читання фото), текст інструкції, сховище, HTTP.

Рішення (числа — `docs/reliability.md`, `docs/measurements.md`):

* **Три межі часу.** Спроба — `LLM_TIMEOUT_S`; тиша в потоці (і до першого
  фрагмента) — `LLM_IDLE_TIMEOUT_S`; увесь запит — абсолютний `deadline`,
  який передає оркестрація: один дедлайн ділять фото і розбір. Таймаути
  рахує шлюз (фрагменти читає окремий потік і кладе в чергу), а таймаут
  читання сокета в провайдері обриває зависле з'єднання.
* **Повтори** лише `timeout`, `rate_limit`, `unavailable`; пауза
  `min(MAX, BASE·2^(n−1))·U(0.5, 1.5)`, `Retry-After` має перевагу; пауза,
  що не вміщується в залишок дедлайну, — одразу остаточна помилка.
  Не більше `LLM_MAX_ATTEMPTS` спроб основної моделі + 1 спроба запасної на
  один виклик шлюзу. Повтори SDK вимкнено.
* **Запобіжник** на компонент (`llm`, `ocr`) — `breaker.py`.
* **Запасна модель** (`LLM_FALLBACK=<назва моделі>`) — одна спроба після
  вичерпання основних, лише для збоїв доступності. `LLM_FALLBACK=rules` —
  це сходинка оркестрації (розбір правилами), не шлюзу.
* **Кеш** — до першої спроби, ключ: компонент, провайдер, модель, версії
  шаблону й схеми, параметри, повідомлення, власник. Записує `store()` лише
  після перевірки змісту; помилки й невалідні відповіді не кешуються;
  `fresh` (повтор з інтерфейсу) читання оминає, але результат записує.
* **Бюджет** — `budget.check()` перед кожною платною спробою,
  `budget.record()` після кожної (і невдалої, якщо текст уже йшов).
"""

from __future__ import annotations

import hashlib
import json
import logging
import queue
import random
import threading
import time
from typing import Callable

from . import breaker as breakers
from . import budget, storage
from .providers.base import Chunk, ProviderError, Request, Result
from .settings import get

log = logging.getLogger("app.gateway")
POLL = 0.05
_slots: threading.Semaphore | None = None
_slots_size = 0
_slots_lock = threading.Lock()

StatusFn = Callable[[dict], None]
CancelFn = Callable[[], bool]


def _sem() -> threading.Semaphore:
    global _slots, _slots_size
    with _slots_lock:
        n = get().llm_max_concurrent
        if _slots is None or _slots_size != n:
            _slots, _slots_size = threading.Semaphore(n), n
        return _slots


# --- провайдери ---------------------------------------------------------------

def make_provider(model: str | None = None):
    s = get()
    if s.llm_provider == "mock":
        from .providers.mock import MockProvider
        return MockProvider(model or "mock-1")
    from .providers.openai_compat import OpenAICompatProvider
    real = OpenAICompatProvider(s.llm_base_url, s.llm_api_key, model or s.llm_model, s.llm_timeout_s,
                                s.llm_idle_timeout_s, s.llm_schema_mode)
    if s.llm_provider == "recorded":
        from .providers.recorded import RecordedProvider
        return RecordedProvider(real, s.record_mode, s.recordings_dir)
    return real


def cost_of(usage: dict | None, provider: str, text: str, prompt_chars: int) -> tuple[float, bool]:
    s = get()
    if provider == "recorded-replay":
        return 0.0, False
    if usage:
        p, c = usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0
        estimated = False
    else:
        if not text:
            return 0.0, False
        p, c, estimated = round(prompt_chars / 2.9), round(len(text) / 2.9), True
    return round((p * s.price_input + c * s.price_output) / 1_000_000, 8), estimated


def backoff(n: int, rnd: random.Random | None = None) -> float:
    s = get()
    r = (rnd or random).uniform(0.5, 1.5)
    return min(s.llm_backoff_max_s, s.llm_backoff_base_s * 2 ** (n - 1)) * r


def cache_key(request: Request, component: str, owner: str | None) -> str:
    s = get()
    payload = {"component": component, "provider": s.llm_provider, "model": request.model,
               "prompt_version": request.metadata.get("prompt_version"),
               "schema": (request.response_format or {}).get("name"), "temperature": request.temperature,
               "max_tokens": request.max_tokens, "messages": request.messages, "owner": owner}
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]


def _sleep(seconds: float, is_cancelled: CancelFn) -> None:
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        if is_cancelled():
            raise ProviderError("cancelled", "Скасовано.", detail="cancelled during pause")
        time.sleep(min(POLL, left))


def _acquire(deadline: float, on_status: StatusFn, is_cancelled: CancelFn) -> float:
    sem = _sem()
    t0 = time.monotonic()
    if sem.acquire(blocking=False):
        return 0.0
    on_status({"detail": "у черзі до моделі", "waiting": True})
    while True:
        if is_cancelled():
            raise ProviderError("cancelled", "Скасовано.", detail="cancelled while waiting for slot")
        left = deadline - time.monotonic()
        if left <= 0:
            raise ProviderError("timeout", "Модель зараз зайнята іншими запитами — не дочекалися черги.",
                                detail="no free slot before deadline")
        if sem.acquire(timeout=min(POLL, left)):
            return round(time.monotonic() - t0, 3)


def _attempt(provider, request: Request, deadline: float, is_cancelled: CancelFn, marks: dict) -> Result:
    s = get()
    q: queue.Queue = queue.Queue()
    stop = threading.Event()

    def reader() -> None:
        gen = None
        try:
            gen = provider.stream(request)
            for chunk in gen:
                if stop.is_set():
                    break
                q.put(("chunk", chunk))
            q.put(("end", None))
        except ProviderError as exc:
            q.put(("error", exc))
        except Exception as exc:  # noqa: BLE001 — неочікуване в провайдері теж зводимо до контракту
            q.put(("error", ProviderError("unknown", "Невідомий збій під час звертання до моделі.",
                                          detail=type(exc).__name__)))
        finally:
            if gen is not None and hasattr(gen, "close"):
                try:
                    gen.close()
                except Exception:  # noqa: BLE001
                    pass

    threading.Thread(target=reader, daemon=True, name="llm-reader").start()
    t0 = time.monotonic()
    attempt_end = min(t0 + s.llm_timeout_s, deadline)
    last = t0
    parts: list[str] = []
    usage = finish = None
    first = None
    marks["partial"] = ""
    try:
        while True:
            if is_cancelled():
                raise ProviderError("cancelled", "Скасовано.", detail="cancelled between chunks")
            now = time.monotonic()
            idle_end = last + s.llm_idle_timeout_s
            limit = min(attempt_end, idle_end)
            if now >= limit:
                which = "deadline" if limit == deadline else "attempt" if limit == attempt_end else "idle"
                raise ProviderError("timeout", "Модель не відповіла вчасно.",
                                    detail=f"timeout: {which} after {now - t0:.1f}s")
            try:
                kind, item = q.get(timeout=min(POLL, max(0.001, limit - now)))
            except queue.Empty:
                continue
            if kind == "error":
                raise item
            if kind == "end":
                break
            last = time.monotonic()
            chunk: Chunk = item
            if chunk.text:
                if first is None:
                    first = round(last - t0, 3)
                parts.append(chunk.text)
                marks["partial"] = "".join(parts)
            usage = chunk.usage or usage
            finish = chunk.finish_reason or finish
    finally:
        stop.set()
    return Result(text="".join(parts), provider=provider.name, model=getattr(provider, "model", "") or "",
                  usage=usage, finish_reason=finish, elapsed=round(time.monotonic() - t0, 3), first_token=first)


def _ids(request: Request, component: str) -> dict:
    m = request.metadata
    return {"run_id": m.get("run_id"), "component": component, "prompt_version": m.get("prompt_version"),
            "schema_version": (request.response_format or {}).get("name")}


def _bill(provider, request: Request, usage, text: str, acc: dict, billable: bool) -> tuple[float, bool]:
    prompt_chars = sum(len(json.dumps(m["content"], ensure_ascii=False)) for m in request.messages)
    pname = getattr(provider, "billing_name", provider.name)
    cost, est = cost_of(usage, pname, text, prompt_chars)
    if billable and cost:
        budget.record(cost)
    acc["cost"] = round(acc["cost"] + cost, 8)
    acc["estimated"] = acc["estimated"] or est
    return cost, est


def _run(provider, request: Request, *, component: str, attempts: int, deadline: float, fallback: bool,
         on_status: StatusFn, is_cancelled: CancelFn, counter: dict, acc: dict, brk) -> Result:
    last: ProviderError | None = None
    billable = getattr(provider, "billable", True)
    for n in range(1, attempts + 1):
        if is_cancelled():
            raise ProviderError("cancelled", "Скасовано.", detail="cancelled before attempt")
        if billable:
            try:
                budget.check()
            except budget.BudgetExceeded as exc:
                log.warning("budget.exceeded", extra={**_ids(request, component), "spent_usd": exc.spent,
                                                      "limit_usd": exc.limit})
                raise ProviderError("budget", f"Денний ліміт витрат на модель вичерпано ({exc.spent:.4f} $ з "
                                              f"{exc.limit:.2f} $). Ліміт відновиться {exc.resets_at[:16]} UTC.",
                                    retryable=False, retry_after=exc.retry_after, detail="budget exceeded") from None
        if not brk.allow():
            raise ProviderError("unavailable", "Сервіс моделі зараз недоступний (запобіжник). Спробуйте за хвилину.",
                                retryable=True, retry_after=brk.retry_after(), detail=f"circuit open: {brk.name}")
        counter["attempts"] += 1
        request.metadata["attempt"] = n
        request.metadata["attempt_total"] = counter["attempts"]
        on_status({"attempt": counter["attempts"], "fallback": fallback,
                   "detail": "запасна модель" if fallback else (f"спроба {n} з {attempts}" if n > 1 else None)})
        wait = _acquire(deadline, on_status, is_cancelled)
        ids = _ids(request, component)
        t_att = time.monotonic()
        marks: dict = {}
        try:
            result = _attempt(provider, request, deadline, is_cancelled, marks)
            cost, est = _bill(provider, request, result.usage, result.text, acc, billable)
            brk.success()
            u = result.usage or {}
            log.log(logging.WARNING if fallback else logging.INFO, "llm.attempt", extra={
                **ids, "attempt": counter["attempts"], "provider": provider.name, "model": result.model,
                "fallback": fallback, "status": "ok", "queue_wait_s": wait, "first_token_s": result.first_token,
                "duration_s": round(time.monotonic() - t_att, 3), "tokens_in": u.get("prompt_tokens"),
                "tokens_out": u.get("completion_tokens"), "finish_reason": result.finish_reason,
                "cost_usd": cost, "cost_estimated": est, "output_chars": len(result.text)})
            result.attempts, result.fallback = counter["attempts"], fallback
            return result
        except ProviderError as exc:
            last = exc
            cost, est = _bill(provider, request, None, marks.get("partial", ""), acc, billable)
            if exc.kind != "cancelled":
                brk.failure(exc.kind)
            final = exc.kind == "cancelled" or not exc.retryable or n == attempts
            pause = 0.0
            if not final:
                pause = backoff(n)
                if exc.retry_after is not None:
                    pause = max(pause, exc.retry_after)
                if pause >= deadline - time.monotonic() - 0.2:
                    final = True
                    exc.detail = f"{exc.detail}; pause {pause:.1f}s exceeds deadline"
            log.log(logging.INFO if exc.kind == "cancelled" else logging.WARNING, "llm.attempt", extra={
                **ids, "attempt": counter["attempts"], "provider": provider.name,
                "model": getattr(provider, "model", None), "fallback": fallback, "status": "error",
                "kind": exc.kind, "retryable": exc.retryable, "detail": exc.detail, "queue_wait_s": wait,
                "duration_s": round(time.monotonic() - t_att, 3), "cost_usd": cost, "cost_estimated": est,
                "will_retry": not final})
            if final:
                raise
            on_status({"attempt": counter["attempts"], "detail": f"збій ({exc.kind}) — повтор через {pause:.1f} с"})
        finally:
            _sem().release()  # місце звільняємо до паузи: чекаємо повтору, не тримаючи інших
        _sleep(pause, is_cancelled)
    raise last or ProviderError("unknown", "Невідомий збій.")


def store(result: Result) -> None:
    """Покласти в кеш відповідь, яка пройшла перевірку. Невалідні відповіді
    й помилки не кешуються: інакше повтор з інтерфейсу віддавав би ту саму
    зламану відповідь."""
    key = getattr(result, "cache_key", None)
    if key and get().cache_enabled and not result.cached and not result.fallback:
        storage.cache_put(key, json.dumps({"text": result.text, "provider": result.provider, "model": result.model},
                                          ensure_ascii=False), time.time())


def call(request: Request, *, component: str, deadline: float, on_status: StatusFn | None = None,
         is_cancelled: CancelFn | None = None, owner: str | None = None, fresh: bool = False,
         model: str | None = None) -> Result:
    """Один виклик моделі для компонента (`llm` — розбір, `ocr` — фото).
    Повертає `Result` або підіймає `ProviderError`; інших винятків немає."""
    s = get()
    on_status = on_status or (lambda _info: None)
    is_cancelled = is_cancelled or (lambda: False)
    started = time.monotonic()
    request.model = model or request.model or s.model_name
    ids = _ids(request, component)
    counter = {"attempts": 0}
    acc = {"cost": 0.0, "estimated": False}
    brk = breakers.get_breaker(component)

    key = cache_key(request, component, owner)
    if s.cache_enabled and not fresh:
        raw = storage.cache_get(key, s.cache_ttl_s, time.time())
        if raw is not None:
            data = json.loads(raw)
            log.info("cache.hit", extra={**ids, "cache_key": key})
            on_status({"detail": "з кешу — модель не викликалась", "cached": True})
            return Result(text=data["text"], provider=data["provider"], model=data["model"], usage=None,
                          attempts=0, cached=True, cost=0.0, elapsed=round(time.monotonic() - started, 3))
        log.info("cache.miss", extra={**ids, "cache_key": key})
    elif s.cache_enabled:
        log.info("cache.bypass", extra={**ids, "cache_key": key})

    def done(result: Result) -> Result:
        result.cost, result.cost_estimated = acc["cost"], acc["estimated"]
        log.log(logging.WARNING if result.fallback else logging.INFO, "llm.request", extra={
            **ids, "status": "ok", "attempts": result.attempts, "provider": result.provider, "model": result.model,
            "fallback": result.fallback, "cached": False, "first_token_s": result.first_token,
            "duration_s": round(time.monotonic() - started, 3), "cost_usd": result.cost,
            "cost_estimated": result.cost_estimated, "cache_key": key})
        return result

    def fail(error: ProviderError) -> ProviderError:
        error.cost = acc["cost"]
        log.log(logging.INFO if error.kind == "cancelled" else logging.ERROR, "llm.request", extra={
            **ids, "status": "cancelled" if error.kind == "cancelled" else "error", "kind": error.kind,
            "attempts": counter["attempts"], "duration_s": round(time.monotonic() - started, 3),
            "cost_usd": acc["cost"], "cache_key": key})
        return error

    try:
        result = _run(make_provider(request.model), request, component=component, attempts=s.llm_max_attempts,
                      deadline=deadline, fallback=False, on_status=on_status, is_cancelled=is_cancelled,
                      counter=counter, acc=acc, brk=brk)
        result.cache_key = key  # type: ignore[attr-defined] — записує `store()` після перевірки змісту
        return done(result)
    except ProviderError as exc:
        error = exc
    except Exception as exc:  # noqa: BLE001
        log.exception("llm.internal", extra={**ids, "error_type": type(exc).__name__})
        error = ProviderError("unknown", "Невідомий збій під час звертання до моделі.", detail=type(exc).__name__)

    fb = s.llm_fallback
    if fb in ("none", "rules") or error.kind not in ("timeout", "unavailable", "rate_limit", "unknown") \
            or deadline - time.monotonic() < 1.0:
        raise fail(error)
    log.warning("llm.fallback", extra={**ids, "fallback_to": fb, "kind": error.kind})
    try:
        result = _run(make_provider(fb), request, component=component, attempts=1, deadline=deadline,
                      fallback=True, on_status=on_status, is_cancelled=is_cancelled, counter=counter, acc=acc,
                      brk=breakers.get_breaker(f"{component}-fallback"))
        return done(result)
    except ProviderError as fb_exc:
        raise fail(fb_exc if fb_exc.kind == "cancelled" else error) from None
