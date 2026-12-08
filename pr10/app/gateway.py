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

"""

import logging
import os
import queue
import random
import threading
import time
from typing import Callable

from dotenv import load_dotenv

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


def _acquire_slot(deadline: float, on_status, is_cancelled) -> None:
    if _slots.acquire(blocking=False):
        return
    on_status({"detail": "у черзі до моделі: зайнято всі місця", "waiting": True})
    while True:
        if is_cancelled():
            raise ProviderError("cancelled", "Скасовано.", detail="cancelled while waiting for slot")
        left = deadline - time.monotonic()
        if left <= 0:
            raise ProviderError("timeout", "Модель зараз перевантажена запитами — не дочекалися черги.",
                                retryable=True, detail="no free slot before deadline")
        if _slots.acquire(timeout=min(POLL, left)):
            return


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
                marks["got_text"] = True
                text += item.text
                on_delta(item.text)
            usage = item.usage or usage
            finish = item.finish_reason or finish
    finally:
        stop.set()
    return Result(text=text, provider=provider.name, model=getattr(provider, "model", None) or "",
                  usage=usage, finish_reason=finish, elapsed=round(time.monotonic() - t0, 3))


def _run(provider, request: Request, on_delta, on_status, is_cancelled, *, attempts: int, budget: float,
         started: float, marks: dict, fallback: bool, counter: dict) -> Result:
    deadline = time.monotonic() + budget
    last_error: ProviderError | None = None
    for n in range(1, attempts + 1):
        if is_cancelled():
            raise ProviderError("cancelled", "Скасовано.", detail="cancelled before attempt")
        counter["attempts"] += 1
        request.metadata["attempt"] = n
        on_status({"attempt": counter["attempts"], "provider": provider.name, "fallback": fallback,
                   "detail": ("запасний варіант" if fallback else
                              f"спроба {n} з {attempts}" if n > 1 else "генерується")})
        _acquire_slot(deadline, on_status, is_cancelled)
        try:
            if marks.get("got_text"):
                on_status({"reset": True, "attempt": counter["attempts"], "provider": provider.name,
                           "fallback": fallback, "detail": "попередня спроба не завершилась — генеруємо заново"})
                marks["got_text"] = False
            result = _attempt(provider, request, deadline, on_delta, is_cancelled, started, marks)
            result.attempts = counter["attempts"]
            result.fallback = fallback
            result.first_token = marks.get("first_token")
            log.info("llm ok provider=%s attempt=%d fallback=%s elapsed=%.2f", provider.name, n, fallback,
                     result.elapsed or 0)
            return result
        except ProviderError as exc:
            last_error = exc
            log.warning("llm fail provider=%s attempt=%d kind=%s detail=%s", provider.name, n, exc.kind,
                        exc.detail)
            if exc.kind == "cancelled" or not exc.retryable or n == attempts:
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
    """Згенерувати відповідь, дотримуючись таймаутів, спроб, обмеження
    одночасності й запасного варіанту.

    `on_delta` отримує кожен фрагмент тексту, `on_status` — зміни стану
    (`attempt`, `provider`, `fallback`, `detail`, `reset`), `is_cancelled`
    опитується між фрагментами, між спробами, у паузах і в черзі.

    Повертає `Result` або підіймає `ProviderError` — уже остаточний,
    після всіх спроб і запасного варіанту. Інших винятків назовні не
    виходить.
    """
    started = time.monotonic()
    marks: dict = {}
    counter = {"attempts": 0}
    request.model = request.model or (MODEL if PROVIDER == "openai" else None)
    request.temperature = request.temperature if request.temperature is not None else TEMPERATURE
    try:
        primary = make_provider(PROVIDER)
        return _run(primary, request, on_delta, on_status, is_cancelled, attempts=MAX_ATTEMPTS,
                    budget=TOTAL_TIMEOUT, started=started, marks=marks, fallback=False, counter=counter)
    except ProviderError as exc:
        error = exc
    except Exception as exc:  # noqa: BLE001
        error = ProviderError("unknown", "Невідомий збій під час звертання до моделі.", detail=type(exc).__name__)
    if FALLBACK == "none" or error.kind in ("cancelled", "bad_request"):
        raise error
    log.warning("llm fallback=%s after kind=%s", FALLBACK, error.kind)
    fb_request = Request(messages=request.messages, max_tokens=request.max_tokens,
                         temperature=request.temperature, metadata=request.metadata,
                         model=None if FALLBACK in ("mock", "template") else FALLBACK)
    provider = _Template() if FALLBACK == "template" else make_provider(FALLBACK)
    try:
        return _run(provider, fb_request, on_delta, on_status, is_cancelled, attempts=1,
                    budget=FALLBACK_TIMEOUT, started=started, marks=marks, fallback=True, counter=counter)
    except ProviderError as fb_exc:
        if fb_exc.kind == "cancelled":
            raise
        raise error from None  # оператору — причина збою основного, а не запасного
