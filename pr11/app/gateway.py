"""Шлюз до моделі: єдиний шлях, яким застосунок звертається до
провайдера.

Решта застосунку не викликає провайдерів напряму. Вона каже шлюзу
«згенеруй» — і отримує або результат, або контрольовану помилку. Між
цими двома подіями шлюз робить те, що не повинен робити ані провайдер,
ані веб-рівень, ані фонова задача:

* обирає провайдера за конфігурацією (`LLM_PROVIDER`) і запасний
  варіант (`LLM_FALLBACK`);
* тримає таймаути: на спробу, на бездіяльність у streaming, на весь
  запит разом зі спробами;
* повторює спроби — лише ті збої, які має сенс повторювати, з
  наростаючою паузою й випадковою часткою, не більше `MAX_ATTEMPTS`
  і не довше за `TOTAL_TIMEOUT`;
* обмежує кількість одночасних звертань до провайдера на весь
  застосунок (`MAX_CONCURRENT`);
* перериває роботу, коли той, хто просив, передумав;
* повідомляє, що відбувається: яка спроба, який провайдер, чи це
  запасний варіант — щоб сторінка могла це показати.

Шлюз не знає, що саме генерується (чернетка відповіді чи щось інше) і
звідки прийшов запит (сторінка, тест, скрипт). Він знає лише
`providers.base`.

Ухвалені рішення (обґрунтування числами — в `eval/findings.md`):

* **Три таймаути.** `LLM_TIMEOUT` — на одну спробу: від початку
  звертання до останнього фрагмента. `LLM_IDLE_TIMEOUT` — тиша між
  фрагментами (і до першого): ловить «завислий» потік, який таймаут
  спроби зловив би надто пізно. `LLM_TOTAL_TIMEOUT` — бюджет запиту:
  спроби + паузи + очікування вільного місця. Таймаути рахує шлюз, а не
  провайдер: фрагменти читає окремий потік і кладе в чергу, шлюз чекає
  на чергу з таймаутом — тому таймаут спрацьовує однаково для будь-якого
  провайдера, навіть того, що «мовчить» у `sleep`.
* **Повтори** лише для `timeout`, `rate_limit`, `unavailable`
  (`retryable=True`); `auth`, `bad_request` — одразу остаточно. Пауза
  `min(BACKOFF_MAX, BACKOFF_BASE·2^(n-1))·U(0.5, 1.5)`; `retry_after`
  провайдера має перевагу. Якщо пауза не вміщується в залишок бюджету —
  не чекаємо марно, а завершуємо спроби одразу (це і є відповідь на
  `Retry-After: 90` при бюджеті 45).
* **Обрив після першого фрагмента** — повтор спочатку (чернетка нічого
  не змінює, повторювати безпечно). Перед новою спробою шлюз надсилає
  статус `{"reset": true}` — сторінка очищає частковий текст і пише
  «зʼєднання обірвалося — генеруємо заново». Якщо всі спроби вичерпано,
  частковий текст лишається в чернетці (оператор бачить, що встигло
  прийти), а статус — `failed`.
* **Запасний варіант** — після всіх спроб основного і лише для збоїв
  доступності (не для `bad_request` і не для скасування): одна спроба
  на окремий короткий бюджет `LLM_FALLBACK_TIMEOUT`. `mock` —
  підставний провайдер; `template` — заготовка з фактів, яку
  підготував той, хто складав запит (`metadata["fallback_text"]`);
  інша назва — інша модель того самого провайдера. Результат
  позначено `fallback=True`.
* **Одночасність** — `threading.Semaphore(MAX_CONCURRENT)` на весь
  застосунок. Коли місця немає — чекаємо в межах бюджету й кажемо про
  це статусом («у черзі до моделі»); не дочекалися — `timeout`.
  Обмеження частоти на клієнта (`limits.py`) — інше: воно не пускає
  одного користувача замовити забагато, а це — не пускає всіх разом
  перевантажити провайдера.
* **Скасування** опитується між фрагментами (кожні 0,1 с очікування),
  між спробами, у паузах і в черзі за місцем.
* **Назовні** — `Result` з `attempts`, `fallback`, `first_token`
  або остаточний `ProviderError`. Інших винятків немає.

ПР11 — журнал, кеш, бюджет, вартість (шлюз лише викликає `cache`,
`budget`, `costs`, `logging`, не знаючи їхньої будови):

* **Журнал**: `llm.attempt.start` і `llm.attempt` (кінець) на кожну
  спробу, `llm.request` — підсумок запиту; `cache.hit|miss|bypass`.
  Поля: `request_id` (HTTP), `draft_id`, `client`, `sample`,
  `prompt_version`, `attempt`, `provider`, `model`, `fallback`,
  `queue_wait_s`, `first_token_s`, `duration_s`, `status`/`kind`,
  токени, `cost_usd`, `cost_estimated`, `cached`. Рівні: штатне —
  INFO; повтор, запасний варіант — WARNING; остаточний збій — ERROR.
  Тексту повідомлень, фактів і ключа немає.
* **Кеш** — до першої спроби (лише якщо не `fresh`); влучання віддає
  текст одним фрагментом, `cached=True`, вартість 0, бюджет не
  чіпає. Після успіху основного провайдера — `cache.put` (і для
  `fresh`: нова чернетка замінює стару).
* **Бюджет** — `budget.check()` перед кожною платною спробою;
  вичерпано → `ProviderError("budget", retryable=False)` з часом
  відновлення; запасний варіант при цьому — лише безкоштовний
  `template`. `budget.record(cost)` — після кожної спроби, включно з
  невдалими, де текст уже йшов (оцінка за отриманим текстом).
* **Вартість** — `costs.estimate(usage, …)`; без `usage` — оцінка з
  ознакою `cost_estimated`. `Result.cost` — сума всіх спроб запиту.

"""

import logging
import os
import queue
import random
import threading
import time
from typing import Callable

from dotenv import load_dotenv

from . import budget, cache, costs
from .providers.base import Chunk, Provider, ProviderError, Request, Result

load_dotenv()
log = logging.getLogger("app.gateway")

PROVIDER = os.getenv("LLM_PROVIDER", "openai")
FALLBACK = os.getenv("LLM_FALLBACK", "none")

TIMEOUT = float(os.getenv("LLM_TIMEOUT", "20"))
IDLE_TIMEOUT = float(os.getenv("LLM_IDLE_TIMEOUT", "8"))
TOTAL_TIMEOUT = float(os.getenv("LLM_TOTAL_TIMEOUT", "45"))
FALLBACK_TIMEOUT = float(os.getenv("LLM_FALLBACK_TIMEOUT", "15"))
MAX_ATTEMPTS = int(os.getenv("LLM_MAX_ATTEMPTS", "3"))
BACKOFF_BASE = float(os.getenv("LLM_BACKOFF_BASE", "0.5"))
BACKOFF_MAX = float(os.getenv("LLM_BACKOFF_MAX", "8"))
MAX_CONCURRENT = int(os.getenv("LLM_MAX_CONCURRENT", "2"))

# Параметри генерації — спільні для всіх провайдерів.
MODEL = os.getenv("LLM_MODEL")
TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.3"))
MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "600"))

RETRYABLE = {"timeout", "rate_limit", "unavailable"}
POLL = 0.1  # як часто перевіряти скасування під час очікування

_slots = threading.Semaphore(MAX_CONCURRENT)


def settings() -> dict:
    """Чинні налаштування шлюзу — для сторінки й журналу. Ключа тут
    немає і бути не може."""
    return {
        "provider": PROVIDER,
        "fallback": FALLBACK,
        "model": MODEL if PROVIDER != "mock" else "mock-1",
        "timeout": TIMEOUT,
        "idle_timeout": IDLE_TIMEOUT,
        "total_timeout": TOTAL_TIMEOUT,
        "fallback_timeout": FALLBACK_TIMEOUT,
        "max_attempts": MAX_ATTEMPTS,
        "max_concurrent": MAX_CONCURRENT,
    }


def make_provider(name: str) -> Provider:
    """Зібрати провайдера за назвою: `openai` — з налаштувань доступу в
    `.env`, `mock` — підставний. Інша назва — та сама адреса й ключ, але
    інша модель (для запасного варіанту)."""
    if name == "mock":
        from .providers.mock import MockProvider
        return MockProvider()
    from .providers.openai_compat import OpenAICompatProvider
    model = MODEL if name == "openai" else name
    return OpenAICompatProvider(os.getenv("LLM_BASE_URL", ""), os.getenv("LLM_API_KEY", ""), model or "",
                                TIMEOUT, IDLE_TIMEOUT)


class _Template:
    """«Провайдер» запасного варіанту `template`: віддає готовий текст,
    який підготував той, хто складав запит. Мережі не потребує."""

    name = "template"
    model = "template"

    def stream(self, request: Request):
        text = request.metadata.get("fallback_text")
        if not text:
            raise ProviderError("unavailable", "Немає заготовки для запасного варіанту.", detail="template: empty")
        yield Chunk(text=text, finish_reason="stop")


def backoff(n: int, rnd: random.Random = random) -> float:
    """Пауза перед спробою n+1 (n — номер невдалої спроби, від 1)."""
    return min(BACKOFF_MAX, BACKOFF_BASE * 2 ** (n - 1)) * rnd.uniform(0.5, 1.5)


def _sleep(seconds: float, is_cancelled: Callable[[], bool]) -> None:
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        if is_cancelled():
            raise ProviderError("cancelled", "Скасовано.", detail="cancelled during pause")
        time.sleep(min(POLL, left))


def _acquire_slot(deadline: float, on_status, is_cancelled) -> float:
    """Повертає, скільки секунд чекали вільного місця."""
    t0 = time.monotonic()
    if _slots.acquire(blocking=False):
        return 0.0
    on_status({"detail": "у черзі до моделі: зайнято всі місця", "waiting": True})
    while True:
        if is_cancelled():
            raise ProviderError("cancelled", "Скасовано.", detail="cancelled while waiting for slot")
        left = deadline - time.monotonic()
        if left <= 0:
            raise ProviderError("timeout", "Модель зараз перевантажена запитами — не дочекалися черги.",
                                retryable=True, detail="no free slot before deadline")
        if _slots.acquire(timeout=min(POLL, left)):
            return round(time.monotonic() - t0, 3)


def _attempt(provider, request: Request, deadline: float, on_delta, is_cancelled, started: float,
             marks: dict) -> Result:
    """Одна спроба: потік фрагментів читає окремий потік виконання, а цей
    чекає на чергу з таймаутом — так діють усі три таймаути незалежно від
    того, як поводиться провайдер."""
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
                                          detail=f"{type(exc).__name__}")))
        finally:
            if gen is not None and hasattr(gen, "close"):
                try:
                    gen.close()  # закриває HTTP-відповідь: провайдер перестає генерувати
                except Exception:  # noqa: BLE001
                    pass

    threading.Thread(target=reader, daemon=True, name="llm-reader").start()
    t0 = time.monotonic()
    attempt_end = min(t0 + TIMEOUT, deadline)
    last = t0
    text, usage, finish = "", None, None
    marks["partial"] = ""
    marks["attempt_first"] = None
    try:
        while True:
            if is_cancelled():
                raise ProviderError("cancelled", "Скасовано.", detail="cancelled between chunks")
            now = time.monotonic()
            idle_end = last + IDLE_TIMEOUT
            limit = min(attempt_end, idle_end)
            if now >= limit:
                which = "total" if limit == deadline else "attempt" if limit == attempt_end else "idle"
                raise ProviderError("timeout", "Модель не відповіла вчасно.", retryable=True,
                                    detail=f"timeout: {which} ({now - t0:.1f} с від початку спроби)")
            try:
                kind, item = q.get(timeout=min(POLL, limit - now))
            except queue.Empty:
                continue
            if kind == "error":
                raise item
            if kind == "end":
                break
            last = time.monotonic()
            if item.text:
                if marks.get("first_token") is None:
                    marks["first_token"] = round(time.monotonic() - started, 3)
                if marks["attempt_first"] is None:
                    marks["attempt_first"] = round(time.monotonic() - t0, 3)
                marks["got_text"] = True
                text += item.text
                marks["partial"] = text
                on_delta(item.text)
            usage = item.usage or usage
            finish = item.finish_reason or finish
    finally:
        stop.set()
    return Result(text=text, provider=provider.name, model=getattr(provider, "model", None) or "",
                  usage=usage, finish_reason=finish, elapsed=round(time.monotonic() - t0, 3))


def _ids(request: Request) -> dict:
    m = request.metadata
    return {"request_id": m.get("http_request_id"), "draft_id": m.get("draft_id"), "client": m.get("client"),
            "sample": m.get("request_id"), "prompt_version": m.get("prompt_version")}


def _bill(provider, request: Request, usage: dict | None, text: str, acc: dict) -> tuple[float | None, bool]:
    """Вартість однієї спроби → у бюджет і в накопичувач запиту."""
    if usage is None and not text:
        return 0.0, False  # відповіді не було — токени виходу не витрачено
    cost, estimated = costs.estimate(usage, provider=provider.name, model=getattr(provider, "model", None),
                                     text=text, prompt_chars=request.metadata.get("prompt_chars"))
    budget.record(cost)
    acc["cost"] = round(acc["cost"] + (cost or 0.0), 8)
    acc["estimated"] = acc["estimated"] or estimated
    return cost, estimated


def _run(provider, request: Request, on_delta, on_status, is_cancelled, *, attempts: int, budget_s: float,
         started: float, marks: dict, fallback: bool, counter: dict, acc: dict) -> Result:
    deadline = time.monotonic() + budget_s
    last_error: ProviderError | None = None
    billable = provider.name != "template" and (provider.name != "mock" or costs.MOCK_BILLABLE)
    for n in range(1, attempts + 1):
        if is_cancelled():
            raise ProviderError("cancelled", "Скасовано.", detail="cancelled before attempt")
        if billable:
            try:
                budget.check()
            except budget.BudgetExceeded as exc:
                raise ProviderError("budget", f"Денний ліміт витрат на модель вичерпано (витрачено "
                                              f"{exc.spent:.4f} $ з {exc.limit:.2f} $). Ліміт відновиться "
                                              f"{exc.resets_at[:16].replace('T', ' ')} UTC; до того пишіть відповідь "
                                              "самостійно або повторіть чернетку, якщо вона є в кеші.",
                                    detail="budget exceeded") from None
        counter["attempts"] += 1
        request.metadata["attempt"] = n
        on_status({"attempt": counter["attempts"], "provider": provider.name, "fallback": fallback,
                   "detail": ("запасний варіант" if fallback else
                              f"спроба {n} з {attempts}" if n > 1 else "генерується")})
        wait = _acquire_slot(deadline, on_status, is_cancelled)
        ids = _ids(request)
        log.info("llm.attempt.start", extra={**ids, "attempt": counter["attempts"], "provider": provider.name,
                                             "model": getattr(provider, "model", None) or request.model,
                                             "fallback": fallback, "queue_wait_s": wait})
        t_attempt = time.monotonic()
        try:
            if marks.get("got_text"):
                on_status({"reset": True, "attempt": counter["attempts"], "provider": provider.name,
                           "fallback": fallback, "detail": "попередня спроба не завершилась — генеруємо заново"})
                marks["got_text"] = False
            result = _attempt(provider, request, deadline, on_delta, is_cancelled, started, marks)
            cost, estimated = _bill(provider, request, result.usage, result.text, acc)
            result.attempts = counter["attempts"]
            result.fallback = fallback
            result.first_token = marks.get("first_token")
            usage = result.usage or {}
            log.log(logging.WARNING if fallback else logging.INFO, "llm.attempt", extra={
                **ids, "attempt": counter["attempts"], "provider": provider.name, "model": result.model,
                "fallback": fallback, "status": "ok", "queue_wait_s": wait,
                "first_token_s": marks.get("attempt_first"), "duration_s": round(time.monotonic() - t_attempt, 3),
                "tokens_in": usage.get("prompt_tokens"), "tokens_out": usage.get("completion_tokens"),
                "tokens_cached": usage.get("cached_tokens"), "finish_reason": result.finish_reason,
                "cost_usd": cost, "cost_estimated": estimated, "cached": False})
            return result
        except ProviderError as exc:
            last_error = exc
            cost, estimated = _bill(provider, request, None, marks.get("partial") or "", acc)
            final = exc.kind == "cancelled" or not exc.retryable or n == attempts
            log.log(logging.INFO if exc.kind == "cancelled" else logging.WARNING, "llm.attempt", extra={
                **ids, "attempt": counter["attempts"], "provider": provider.name,
                "model": getattr(provider, "model", None) or request.model, "fallback": fallback,
                "status": "error", "kind": exc.kind, "retryable": exc.retryable, "detail": exc.detail,
                "queue_wait_s": wait, "first_token_s": marks.get("attempt_first"),
                "duration_s": round(time.monotonic() - t_attempt, 3), "partial_chars": len(marks.get("partial") or ""),
                "cost_usd": cost, "cost_estimated": estimated, "will_retry": not final})
            if final:
                raise
            pause = backoff(n)
            if exc.retry_after is not None:
                pause = max(pause, exc.retry_after)
            left = deadline - time.monotonic()
            if pause >= left - 0.5:
                exc.detail = f"{exc.detail}; пауза {pause:.1f} с не вміщується в бюджет ({max(left, 0):.1f} с)"
                raise
            on_status({"attempt": counter["attempts"], "provider": provider.name, "fallback": fallback,
                       "detail": f"збій ({exc.kind}) — повтор через {pause:.1f} с"})
            _sleep(pause, is_cancelled)
        finally:
            _slots.release()
    raise last_error or ProviderError("unknown", "Невідомий збій.")


def generate(request: Request, on_delta: Callable[[str], None],
             on_status: Callable[[dict], None], is_cancelled: Callable[[], bool]) -> Result:
    """Згенерувати відповідь: кеш → спроби основного провайдера →
    запасний варіант. Повертає `Result` (з `cached`, `cost`,
    `cost_estimated`, `attempts`, `fallback`, `first_token`) або підіймає
    остаточний `ProviderError`. Інших винятків назовні не виходить."""
    started = time.monotonic()
    marks: dict = {}
    counter = {"attempts": 0}
    acc = {"cost": 0.0, "estimated": False}
    request.model = request.model or (MODEL if PROVIDER == "openai" else None)
    request.temperature = request.temperature if request.temperature is not None else TEMPERATURE
    ids = _ids(request)
    request.metadata["provider"] = PROVIDER

    key = cache.make_key(request, request.metadata.get("prompt_version") or "")
    if request.metadata.get("fresh"):
        cache.note_bypass()
        log.info("cache.bypass", extra={**ids, "cache_key": key})
    else:
        hit = cache.get(key)
        if hit is not None:
            on_status({"attempt": 0, "provider": hit.provider, "fallback": False, "cached": True,
                       "detail": "з кешу — модель не викликалась"})
            on_delta(hit.text)
            hit.cached, hit.cost, hit.cost_estimated = True, 0.0, False
            hit.attempts, hit.first_token, hit.usage = 0, round(time.monotonic() - started, 3), None
            log.info("cache.hit", extra={**ids, "cache_key": key, "provider": hit.provider, "model": hit.model})
            log.info("llm.request", extra={**ids, "status": "ok", "cached": True, "attempts": 0, "cost_usd": 0.0,
                                           "duration_s": round(time.monotonic() - started, 3), "cache_key": key})
            return hit
        log.info("cache.miss", extra={**ids, "cache_key": key})

    def finish(result: Result) -> Result:
        result.cost, result.cost_estimated = acc["cost"], acc["estimated"]
        log.log(logging.WARNING if result.fallback else logging.INFO, "llm.request", extra={
            **ids, "status": "ok", "cached": False, "attempts": result.attempts, "provider": result.provider,
            "model": result.model, "fallback": result.fallback, "first_token_s": result.first_token,
            "duration_s": round(time.monotonic() - started, 3), "cost_usd": result.cost,
            "cost_estimated": result.cost_estimated, "cache_key": key})
        return result

    def fail(error: ProviderError) -> ProviderError:
        error.cost, error.cost_estimated = acc["cost"], acc["estimated"]  # невдалі спроби теж коштують
        log.log(logging.INFO if error.kind == "cancelled" else logging.ERROR, "llm.request", extra={
            **ids, "status": "cancelled" if error.kind == "cancelled" else "error", "kind": error.kind,
            "attempts": counter["attempts"], "duration_s": round(time.monotonic() - started, 3),
            "cost_usd": acc["cost"], "cost_estimated": acc["estimated"], "cache_key": key})
        return error

    try:
        primary = make_provider(PROVIDER)
        result = _run(primary, request, on_delta, on_status, is_cancelled, attempts=MAX_ATTEMPTS,
                      budget_s=TOTAL_TIMEOUT, started=started, marks=marks, fallback=False, counter=counter, acc=acc)
        cache.put(key, result)
        return finish(result)
    except ProviderError as exc:
        error = exc
    except Exception as exc:  # noqa: BLE001
        log.exception("llm.internal", extra=ids)
        error = ProviderError("unknown", "Невідомий збій під час звертання до моделі.", detail=type(exc).__name__)
    if (FALLBACK == "none" or error.kind in ("cancelled", "bad_request")
            or (error.kind == "budget" and FALLBACK != "template")):
        raise fail(error)
    log.warning("llm.fallback", extra={**ids, "fallback_to": FALLBACK, "after_kind": error.kind})
    fb_request = Request(messages=request.messages, max_tokens=request.max_tokens,
                         temperature=request.temperature, metadata=request.metadata,
                         model=None if FALLBACK in ("mock", "template") else FALLBACK)
    provider = _Template() if FALLBACK == "template" else make_provider(FALLBACK)
    try:
        return finish(_run(provider, fb_request, on_delta, on_status, is_cancelled, attempts=1,
                           budget_s=FALLBACK_TIMEOUT, started=started, marks=marks, fallback=True,
                           counter=counter, acc=acc))
    except ProviderError as fb_exc:
        if fb_exc.kind == "cancelled":
            raise fail(fb_exc) from None
        raise fail(error) from None  # оператору — причина збою основного, а не запасного
