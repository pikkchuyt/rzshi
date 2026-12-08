"""Workflow обробки звернення клієнта: кроки, переходи, обмеження.

Послідовність кроків задає КОД. Модель виконує лише кроки, де потрібне
розуміння мови: розбір звернення (`parse`), вибір товару з позицій
замовлення, коли код не може зіставити сам (`choose_item`), і текст
відповіді клієнтові (`reply`). Решта — інструменти з ПР8 (`tools.call`,
з тією самою перевіркою власника й відбором полів) і код.

Кроки (тип):
  intake (code) → parse (model) → route (code)
  → [list_orders (tool) → get_order × ≤3 (tool) → match (code)]  якщо номер не названо
  → get_order (tool)
  → status:  reply (model) → reply_check (code) → done
  → cancel:  precheck (code) → approval (human) ⏸
  → return:  [choose_item (model)] → find_returns (tool) → get_product (tool) → precheck (code) → approval (human) ⏸
  ⏸ resume: decision (human) → get_order (tool) → find_returns (tool) → execute (tool) → reply (model) → reply_check (code) → done

Статуси й дозволені переходи — `ALLOWED`. Кінцеві: needs_info,
handed_off, done, rejected, stopped, failed. Кожна гілка закінчується
кінцевим статусом або паузою `awaiting_approval`.

Дія зі змінами — лише на кроці `execute`, лише з інструментами
`STEP_TOOLS["execute"]`, лише зі статусу `executing`, у який можна
потрапити тільки з `awaiting_approval` через рішення оператора. Перед
виконанням умови перевіряються ще раз (минув час, замовлення могло
змінитися). Рівно один раз: стан `executing` записується ДО виклику
(write-ahead); повторне «підтвердити» на вже вирішеному зверненні нічого
не робить; повторне звернення знаходить наявну заявку (`find_returns`)
або очікуване звернення з тим самим ключем дії; після перезапуску
звернення в `executing` звіряється з даними магазину (`recover`).
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from datetime import date, datetime, timezone

from dotenv import load_dotenv

from . import llm, store, tools
from .state import Run, Step

load_dotenv()
log = logging.getLogger("app.workflow")


def _env(name: str, default: str) -> str:
    value = os.getenv(name)
    return default if value is None or not value.strip() else value.strip()


# Обмеження одного звернення (звідки значення — ЗВІТ.md):
#  кроки: найдовший звичайний шлях (повернення без номера з вибором товару)
#         = 6 (старт) + 4 (пошук замовлення) + 1 (вибір) + 5 (після підтвердження) = 16, + 2 запас;
#  час автоматичної частини: 2–3 виклики моделі по 2–5 с + інструменти ≈ 15 с; 60 с — з запасом на повтори;
#  токени: розбір ≈ 1 200, вибір ≈ 400, відповідь ≈ 900 (×2 з повтором) ≈ 3 400; 8 000 — з запасом.
MAX_STEPS = int(_env("WORKFLOW_MAX_STEPS", "18"))
TIMEOUT = float(_env("WORKFLOW_TIMEOUT", "60"))
TOKEN_BUDGET = int(_env("WORKFLOW_TOKEN_BUDGET", "8000"))

FINAL = {"needs_info", "handed_off", "done", "rejected", "stopped", "failed"}
ALLOWED = {
    "running": {"awaiting_approval", "needs_info", "handed_off", "done", "rejected", "stopped", "failed"},
    "awaiting_approval": {"executing", "rejected"},
    "executing": {"done", "rejected", "failed", "awaiting_approval", "stopped"},
}
# Які інструменти доступні кожному кроку. Змінні операції — лише на `execute`.
STEP_TOOLS = {
    "list_orders": {"list_orders"},
    "get_order": {"get_order"},
    "find_returns": {"find_returns"},
    "get_product": {"get_product"},
    "execute": {"create_return", "cancel_order"},
}
NOT_SUITABLE_HINT = r"(не підійш|не підходит|передума|не сподоба|завелик|замал|не знадоб|не потрібн)"
WAITING_REPLY = ("Ваше звернення прийнято й передано співробітнику на підтвердження. "
                 "Після рішення ви отримаєте відповідь тут.")


class LimitExceeded(Exception):
    pass


class WorkflowError(Exception):
    """Помилка запиту до workflow (для веб-рівня): `status` — HTTP-статус."""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def limits() -> dict:
    return {"max_steps": MAX_STEPS, "timeout": TIMEOUT, "token_budget": TOKEN_BUDGET}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------
# Журнал, обмеження, переходи
# --------------------------------------------------------------------------

def _auto_steps(run: Run) -> int:
    return sum(1 for s in run.steps if s.kind != "human")


def _auto_time(run: Run) -> float:
    return sum(v for k, v in run.elapsed.items() if k in ("model", "tools", "code"))


def _tokens(run: Run) -> int:
    return run.usage.get("total_tokens", 0)


def _check_limits(run: Run) -> None:
    if _auto_steps(run) >= MAX_STEPS:
        raise LimitExceeded(f"вичерпано ліміт кроків ({MAX_STEPS})")
    if _auto_time(run) > TIMEOUT:
        raise LimitExceeded(f"вичерпано час автоматичної обробки ({TIMEOUT:.0f} с)")
    if _tokens(run) > TOKEN_BUDGET:
        raise LimitExceeded(f"вичерпано бюджет токенів ({TOKEN_BUDGET})")


def _log(run: Run, name: str, kind: str, status: str, detail: str | None = None, input=None, output=None,
         elapsed: float | None = None, usage: dict | None = None) -> Step:
    step = Step(len(run.steps) + 1, name, kind, status, detail, input, output,
                round(elapsed, 4) if elapsed is not None else None, usage, _now())
    run.steps.append(step)
    if elapsed is not None and kind in ("model", "tools", "tool", "code"):
        key = "tools" if kind == "tool" else kind
        run.elapsed[key] = round(run.elapsed.get(key, 0.0) + elapsed, 4)
    if usage:
        for k in ("prompt_tokens", "completion_tokens"):
            run.usage[k] = run.usage.get(k, 0) + usage.get(k, 0)
        run.usage["total_tokens"] = run.usage.get("prompt_tokens", 0) + run.usage.get("completion_tokens", 0)
        run.usage["model_calls"] = run.usage.get("model_calls", 0) + 1
    run.updated_at = _now()
    return step


def _transition(run: Run, new: str, reason: str = "") -> None:
    if new not in ALLOWED.get(run.status, set()):
        raise WorkflowError(f"перехід {run.status} → {new} не дозволено", 409)
    run.transitions.append({"from": run.status, "to": new, "at": _now(), "reason": reason})
    run.status = new
    run.updated_at = _now()


def _tool(run: Run, step: str, name: str, args: dict, ctx: tools.Context) -> tools.ToolResult:
    """Виклик інструмента кодом workflow — лише з дозволених цьому кроку."""
    _check_limits(run)
    started = time.perf_counter()
    res = tools.call(name, json.dumps(args, ensure_ascii=False), ctx, allowed=STEP_TOOLS.get(step, set()))
    _log(run, step if step == name else f"{step}:{name}", "tool", res.status, res.reason, args, res.content,
         time.perf_counter() - started)
    if res.status == "error" and isinstance(res.content, dict) and res.content.get("error") == "unavailable":
        raise ShopUnavailable(res.content.get("message", "сервіс недоступний"))
    return res


class ShopUnavailable(Exception):
    pass


def _code(run: Run, name: str, fn, *args):
    """Крок коду з виміром часу й записом у журнал."""
    _check_limits(run)
    started = time.perf_counter()
    status, detail, output = fn(*args)
    _log(run, name, "code", status, detail, None, output, time.perf_counter() - started)
    return status, detail, output


def _model(run: Run, name: str, fn, *args) -> dict:
    _check_limits(run)
    try:
        out = fn(*args)
    except llm.LLMError as exc:
        _log(run, name, "model", "error", f"{type(exc).__name__}: {exc.detail[:200]}",
             elapsed=getattr(exc, "elapsed", None), usage=getattr(exc, "usage", None))
        raise
    _log(run, name, "model", "ok", None, list(args)[:1] if name != "reply" else None,
         out.get("data", out.get("text")), out["elapsed"], out["usage"])
    return out


# --------------------------------------------------------------------------
# Відповідь клієнтові: модель пише за фактами, код перевіряє
# --------------------------------------------------------------------------

_NUM = re.compile(r"\d[\d\s]*\d|\d")
FORBIDDEN = ("internal_note", "примітк", "компенсац", "card", "картк")


def _nums(text: str) -> set[str]:
    return {re.sub(r"\s", "", n) for n in _NUM.findall(text)}


def _check_reply(text: str, facts: dict) -> list[str]:
    problems = []
    if not text.strip():
        return ["порожня відповідь"]
    facts_text = json.dumps(facts, ensure_ascii=False)
    extra = sorted(n for n in _nums(text) - _nums(facts_text) if len(n) > 1 or n not in "0123456789")
    if extra:
        problems.append(f"числа, яких немає у фактах: {extra}")
    for must in facts.get("must_include", []):
        if must not in text:
            problems.append(f"бракує обовʼязкового: {must}")
    low = text.lower()
    for word in FORBIDDEN:
        if word in low and word not in facts_text.lower():
            problems.append(f"службове слово «{word}»")
    return problems


def _reply(run: Run, facts: dict, template: str) -> None:
    """Крок reply (model) + reply_check (code); не пройшла двічі — шаблон коду."""
    facts = {**facts, "звернення_клієнта": run.text}
    feedback = None
    for attempt in range(2):
        try:
            out = _model(run, "reply", llm.write_reply, facts, feedback)
            problems = _code(run, "reply_check", lambda t: (("ok", None, None) if not (p := _check_reply(t, facts))
                                                             else ("rejected", "; ".join(p), {"text": t})), out["text"])
        except llm.LLMError:
            break
        except LimitExceeded as exc:
            if run.status not in FINAL:
                raise
            # Дію вже виконано (або рішення вже ухвалено): ліміт на тексті відповіді не скасовує результат —
            # клієнт отримає шаблон коду. Виявлено на справжньому прогоні: повільна модель → 60 с минуло
            # під час reply_check уже після create_return.
            _log(run, "limit", "code", "ok", f"{exc} — відповідь з шаблону, статус {run.status} не змінено")
            break
        if problems[0] == "ok":
            run.reply = out["text"]
            return
        feedback = problems[1]
    run.reply = template
    _log(run, "reply_template", "code", "ok", "відповідь моделі не пройшла перевірку — шаблон коду", output=template,
         elapsed=0.0)


# --------------------------------------------------------------------------
# Старт
# --------------------------------------------------------------------------

def start(text: str, customer_id: str) -> Run:
    """Нове звернення: вести, доки можливо без людини. Повертає збережений стан."""
    run = Run(run_id=uuid.uuid4().hex[:12], customer_id=customer_id, text=text.strip(),
              created_at=_now(), updated_at=_now())
    _log(run, "intake", "code", "ok", "звернення прийнято", {"customer_id": customer_id, "text": run.text}, None, 0.0)
    store.save(run)
    with store.lock(run.run_id):
        _guarded(run, _drive)
        store.save(run)
    return run


def _guarded(run: Run, fn, *args) -> None:
    """Будь-який збій → контрольований кінцевий стан, а не виняток назовні."""
    try:
        fn(run, *args)
    except LimitExceeded as exc:
        run.stopped = str(exc)
        _log(run, "limit", "code", "stopped", str(exc))
        if "stopped" not in ALLOWED.get(run.status, set()):
            return  # кінцевий стан уже записано — ліміт його не переписує
        _transition(run, "stopped", str(exc))
        run.reply = ("Не вдалося автоматично опрацювати звернення в межах відведених ресурсів — його передано "
                     "співробітнику підтримки, відповідь надійде в робочий час.")
    except ShopUnavailable as exc:
        run.stopped = f"сервіс магазину недоступний: {exc}"
        if run.status == "executing":
            _transition(run, "awaiting_approval", "сервіс недоступний під час виконання — можна підтвердити ще раз")
            run.reply = WAITING_REPLY
        else:
            _transition(run, "failed", run.stopped)
            run.reply = "Сервіс магазину зараз недоступний. Спробуйте надіслати звернення трохи пізніше."
    except llm.LLMError as exc:
        run.stopped = f"збій моделі: {type(exc).__name__}"
        _transition(run, "failed", run.stopped)
        run.reply = ("Не вдалося автоматично опрацювати звернення — його передано співробітнику підтримки, "
                     "відповідь надійде в робочий час.")
    except WorkflowError:
        raise
    except Exception as exc:  # noqa: BLE001
        log.exception("Workflow %s", run.run_id)
        run.stopped = f"внутрішня помилка: {type(exc).__name__}"
        if run.status in ALLOWED and "failed" in ALLOWED[run.status]:
            _transition(run, "failed", run.stopped)
        run.reply = "Сталася внутрішня помилка. Звернення передано співробітнику підтримки."


def _reason_check(intent: dict, text: str) -> tuple[str, str]:
    """Причину повернення звіряє код зі словами клієнта (як q11 у ПР8)."""
    reason = intent["reason"]
    hint = tools.REASON_HINTS.get(reason)
    if hint and not re.search(hint, text, re.I):
        fallback = "not_suitable" if re.search(NOT_SUITABLE_HINT, text, re.I) else "unknown"
        return fallback, f"модель вказала {reason}, але в тексті клієнта цього немає → {fallback}"
    if reason == "not_suitable" and not re.search(NOT_SUITABLE_HINT, text, re.I) and \
            any(re.search(h, text, re.I) for h in tools.REASON_HINTS.values()):
        for r, h in tools.REASON_HINTS.items():
            if re.search(h, text, re.I):
                return r, f"модель вказала not_suitable, але клієнт описує {r}"
    return reason, ""


def _drive(run: Run) -> None:
    ctx = tools.Context(customer_id=run.customer_id, question=run.text)
    parsed = _model(run, "parse", llm.parse_request, run.text)["data"]

    def route(p):
        if not p["understood"]:
            return "handed_off", "звернення незрозуміле", None
        actions = [i["action"] for i in p["intents"]]
        if len(p["intents"]) > 1:
            return "handed_off", f"кілька дій в одному зверненні: {actions} — жодну не виконуємо мовчки", None
        intent = dict(p["intents"][0])
        if intent["action"] == "other":
            return "handed_off", "звернення не про повернення, скасування чи стан замовлення", None
        if intent["action"] == "return":
            intent["reason"], note = _reason_check(intent, run.text)
            return "ok", note or f"маршрут: {intent['action']}", intent
        return "ok", f"маршрут: {intent['action']}", intent

    status, detail, intent = _code(run, "route", route, parsed)
    run.data["parsed"] = parsed
    if status != "ok":
        run.route = "other" if "кілька" not in detail else "multiple"
        _transition(run, "handed_off", detail)
        _reply(run, {"ситуація": "звернення передано співробітнику підтримки", "причина": detail,
                     "дії_розпізнані": [i["action"] for i in parsed["intents"]]},
               "Дякуємо за звернення! Його передано співробітнику підтримки — відповідь надійде в робочий час.")
        return
    run.route = intent["action"]
    run.data["intent"] = intent

    order = _resolve_order(run, intent, ctx)
    if order is None:
        return
    run.data["order"] = order
    if run.route == "status":
        facts = {"замовлення": order, "must_include": [order["order_id"]]}
        _reply(run, facts, f"Замовлення {order['order_id']}: {order['status']}."
               + (f" Номер відправлення: {order['delivery'].get('tracking')}." if order.get("delivery", {}).get("tracking") else ""))
        _transition(run, "done", "відповідь про стан замовлення")
        return
    if run.route == "cancel":
        _prepare_cancel(run, order, ctx)
        return
    _prepare_return(run, intent, order, ctx)


def _matches(words: str, name: str) -> bool:
    stems = [w[:5].lower() for w in re.findall(r"[\wʼ']{4,}", words)]
    low = name.lower()
    return any(s in low for s in stems)


def _resolve_order(run: Run, intent: dict, ctx: tools.Context) -> dict | None:
    """Знайти замовлення: за номером або серед замовлень клієнта за товаром."""
    if intent["order_id"]:
        res = _tool(run, "get_order", "get_order", {"order_id": intent["order_id"]}, ctx)
        if res.status != "ok":
            _transition(run, "rejected", "замовлення не знайдено серед замовлень клієнта")
            _reply(run, {"ситуація": f"замовлення {intent['order_id']} не знайдено серед ваших замовлень",
                         "must_include": [intent["order_id"]]},
                   f"Замовлення {intent['order_id']} не знайдено серед ваших замовлень. Перевірте номер.")
            return None
        return res.content
    listed = _tool(run, "list_orders", "list_orders", {}, ctx).content["orders"]
    wanted = {"return": {"Виконано"}, "cancel": {"Готується"},
              "status": {"Готується", "Передано в доставку", "Очікує у відділенні", "Виконано"}}[run.route]
    candidates = [o for o in listed if o["status_label"] in wanted][:3]
    detailed = []
    for o in candidates:
        res = _tool(run, "get_order", "get_order", {"order_id": o["order_id"]}, ctx)
        if res.status == "ok":
            detailed.append(res.content)

    def match(orders):
        if intent["item"]:
            hits = [o for o in orders if any(_matches(intent["item"], i["name"]) for i in o["items"])]
        else:
            hits = orders
        if len(hits) == 1:
            return "ok", f"знайдено замовлення {hits[0]['order_id']}", hits[0]
        return "rejected", f"однозначно визначити замовлення не вдалося (кандидатів: {len(hits)})", hits

    status, detail, found = _code(run, "match_order", match, detailed)
    if status == "ok":
        return found
    _transition(run, "needs_info", detail)
    options = [f"{o['order_id']} ({o['status']}: {', '.join(i['name'] for i in o['items'])})" for o in (found or detailed)]
    _reply(run, {"ситуація": "потрібен номер замовлення", "можливі_замовлення": options,
                 "питання": "Про яке замовлення йдеться? Надішліть, будь ласка, нове звернення з номером."},
           "Уточніть, будь ласка, номер замовлення" + (f": {'; '.join(options)}." if options else "."))
    return None


def _same_pending(run: Run) -> Run | None:
    for other in store.list_runs("awaiting_approval"):
        if other.run_id != run.run_id and other.customer_id == run.customer_id and other.action_key == run.action_key:
            return other
    return None


def _prepare_cancel(run: Run, order: dict, ctx: tools.Context) -> None:
    def pre(o):
        if o["status"] != "Готується":
            return "rejected", f"скасувати можна лише замовлення в статусі «Готується»; зараз: {o['status']}", None
        return "ok", "можна скасувати", None

    status, detail, _ = _code(run, "precheck", pre, order)
    if status != "ok":
        _transition(run, "rejected", detail)
        _reply(run, {"ситуація": "скасування неможливе", "причина": detail, "must_include": [order["order_id"]]},
               f"Замовлення {order['order_id']} скасувати не можна: {detail}.")
        return
    run.action_key = f"cancel:{order['order_id']}"
    _pause(run, {"summary": f"Скасувати замовлення {order['order_id']} ({order['total']} грн)",
                 "tool": "cancel_order", "arguments": {"order_id": order["order_id"]},
                 "grounds": {"статус": order["status"], "дата": order["created_at"],
                             "товари": [f"{i['name']} × {i['quantity']}" for i in order["items"]],
                             "сума": order["total"], "слова_клієнта": run.text}})


def _choose_sku(run: Run, intent: dict, order: dict) -> str | None:
    items = order["items"]
    if len(items) == 1:
        return items[0]["sku"]
    if intent["item"]:
        hits = [i for i in items if _matches(intent["item"], i["name"])]
        if len(hits) == 1:
            _log(run, "match_item", "code", "ok", f"зіставлено кодом: {hits[0]['sku']}", intent["item"], hits[0]["sku"], 0.0)
            return hits[0]["sku"]
        sku = _model(run, "choose_item", llm.choose_item, f"{intent['item']} ({run.text})", items)["data"]
        return None if sku == "unclear" else sku
    return None


def _prepare_return(run: Run, intent: dict, order: dict, ctx: tools.Context) -> None:
    sku = _choose_sku(run, intent, order)
    if sku is None:
        _transition(run, "needs_info", "не визначено товар")
        _reply(run, {"ситуація": "потрібно уточнити товар", "позиції_замовлення": [i["name"] for i in order["items"]],
                     "must_include": [order["order_id"]]},
               f"Уточніть, будь ласка, який товар із замовлення {order['order_id']} ви хочете повернути.")
        return
    line = next(i for i in order["items"] if i["sku"] == sku)
    if intent["reason"] == "unknown":
        _transition(run, "needs_info", "не названо причину повернення")
        _reply(run, {"ситуація": "потрібно уточнити причину повернення", "товар": line["name"],
                     "варіанти": ["товар не підійшов (належної якості)", "дефект", "не той товар", "пошкоджено в доставці"]},
               f"Підкажіть, будь ласка, причину повернення товару «{line['name']}»: не підійшов, дефект, "
               "не той товар чи пошкоджено в доставці?")
        return
    quantity = min(max(intent["quantity"] or 1, 1), line["quantity"])
    args = {"order_id": order["order_id"], "sku": sku, "reason": intent["reason"], "quantity": quantity}
    run.action_key = f"return:{order['order_id']}:{sku}"
    existing = _tool(run, "find_returns", "find_returns", {"order_id": order["order_id"]}, ctx).content["returns"]
    if any(r["sku"] == sku for r in existing):
        ret = next(r for r in existing if r["sku"] == sku)
        run.data["result"] = ret
        _transition(run, "done", "заявка вже існує — нова не створюється")
        _reply(run, {"ситуація": "заявка на повернення цього товару вже існує", "заявка": ret,
                     "must_include": [ret["return_id"]]},
               f"Заявка на повернення вже оформлена: {ret['return_id']}. {ret.get('next_steps') or ''}")
        return
    product = _tool(run, "get_product", "get_product", {"sku": sku}, ctx).content
    run.data["product"] = {k: product.get(k) for k in ("name", "returnable_if_good_quality", "warranty_months")}
    status, detail, grounds = _code(run, "precheck", _return_rules, order, run.data["product"], args)
    if status != "ok":
        _transition(run, "rejected", detail)
        _reply(run, {"ситуація": "повернення неможливе за правилами магазину", "причина": detail,
                     "товар": line["name"], "must_include": [order["order_id"]]},
               f"Повернення товару «{line['name']}» із замовлення {order['order_id']} неможливе: {detail}.")
        return
    _pause(run, {"summary": f"Створити заявку на повернення: {line['name']} × {quantity}, замовлення {order['order_id']}, "
                            f"причина {args['reason']}",
                 "tool": "create_return", "arguments": args,
                 "grounds": {**grounds, "слова_клієнта": run.text,
                             "причина_зі_слів": intent.get("reason_text") or "—"}})


def _return_rules(order: dict, product: dict, args: dict) -> tuple[str, str, dict]:
    """Попередня перевірка правил повернення (дублює сервіс свідомо: оператор
    не отримує на підтвердження дію, яку сервіс однаково відхилить, а клієнт
    дізнається про відмову одразу). Сервіс перевірить ще раз при виконанні."""
    today = tools.today()
    grounds = {"статус_замовлення": order["status"]}
    if order["status"] != "Виконано":
        return "rejected", f"повернення оформлюється лише для отриманого замовлення; зараз: {order['status']}", grounds
    delivered = date.fromisoformat(order["delivery"]["delivered_at"])
    days = (today - delivered).days
    grounds.update({"отримано": delivered.isoformat(), "днів_від_отримання": days,
                    "повертається_як_належної_якості": product["returnable_if_good_quality"],
                    "гарантія_місяців": product["warranty_months"]})
    if args["reason"] == "not_suitable":
        if not product["returnable_if_good_quality"]:
            return "rejected", f"{product['name']} як товар належної якості не повертається", grounds
        if days > 14:
            return "rejected", f"від отримання минуло {days} дн.; товар належної якості повертається протягом 14 днів", grounds
    if args["reason"] == "defect" and days > 30 * product["warranty_months"]:
        return "rejected", "гарантійний строк минув", grounds
    return "ok", "правила повернення виконуються", grounds


def _pause(run: Run, pending: dict) -> None:
    dup = _same_pending(run)
    if dup is not None:
        _transition(run, "done", f"така сама дія вже чекає підтвердження у зверненні {dup.run_id}")
        run.data["duplicate_of"] = dup.run_id
        run.reply = (f"Таке звернення вже прийнято (№ {dup.run_id}) і чекає підтвердження співробітника. "
                     "Повторно оформлювати не потрібно.")
        return
    run.pending = pending
    _transition(run, "awaiting_approval", pending["summary"])
    _log(run, "approval", "human", "waiting", "чекає рішення оператора", pending["arguments"])
    run.reply = WAITING_REPLY


# --------------------------------------------------------------------------
# Продовження після рішення оператора
# --------------------------------------------------------------------------

def resume(run_id: str, approve: bool, comment: str = "") -> Run:
    """Рішення оператора. Безпечне для повторів: друге «підтвердити» на
    вирішеному зверненні нічого не виконує."""
    with store.lock(run_id):
        run = store.load(run_id)
        if run is None:
            raise WorkflowError("звернення не знайдено", 404)
        if run.status == "executing":            # збій посеред виконання — звіряємо й завершуємо
            _guarded(run, _execute)
            store.save(run)
            return run
        if run.status != "awaiting_approval":
            if run.decision is not None:
                _log(run, "decision", "human", "ignored",
                     f"повторне рішення проігноровано: звернення вже {run.status}", {"approve": approve})
                store.save(run)
                return run
            raise WorkflowError(f"звернення не чекає підтвердження (статус: {run.status})", 409)
        run.decision = {"approve": bool(approve), "comment": comment.strip(), "at": _now()}
        _log(run, "decision", "human", "ok" if approve else "rejected",
             "підтверджено" if approve else f"відхилено: {comment or 'без коментаря'}", run.pending)
        if not approve:
            _transition(run, "rejected", "оператор відхилив дію")
            _guarded(run, lambda r: _reply(r, {"ситуація": "співробітник відхилив запит", "запит": r.pending["summary"],
                                              "коментар_співробітника": comment or "—"},
                                           "На жаль, співробітник відхилив ваш запит."
                                           + (f" Коментар: {comment}" if comment else "")))
            store.save(run)
            return run
        _transition(run, "executing", "підтверджено оператором")
        store.save(run)                          # write-ahead: «виконується» записано ДО виклику
        _guarded(run, _execute)
        store.save(run)
        return run


def _execute(run: Run) -> None:
    """Повторна перевірка → виконання (рівно раз) → відповідь."""
    ctx = tools.Context(customer_id=run.customer_id, question=run.text)
    args = run.pending["arguments"]
    tool = run.pending["tool"]
    assert run.status == "executing" and run.decision and run.decision["approve"], "виконання без підтвердження"
    res = _tool(run, "get_order", "get_order", {"order_id": args["order_id"]}, ctx)
    if res.status != "ok":
        _transition(run, "rejected", "замовлення недоступне при повторній перевірці")
        run.reply = "Замовлення більше недоступне — дію не виконано. Зверніться до підтримки."
        return
    order = res.content
    done = None
    if tool == "create_return":
        existing = _tool(run, "find_returns", "find_returns", {"order_id": args["order_id"]}, ctx).content["returns"]
        done = next((r for r in existing if r["sku"] == args["sku"]), None)
        if done is None:
            status, detail, _ = _code(run, "recheck", _return_rules, order, run.data["product"], args)
            if status != "ok":
                _transition(run, "rejected", f"умови змінилися: {detail}")
                _reply(run, {"ситуація": "повернення вже неможливе", "причина": detail}, f"Повернення неможливе: {detail}.")
                return
    elif tool == "cancel_order":
        if order["status"] == "Скасовано":
            done = {"order_id": order["order_id"], "status": "Скасовано"}
        elif order["status"] != "Готується":
            _transition(run, "rejected", f"умови змінилися: статус {order['status']}")
            _reply(run, {"ситуація": "скасування вже неможливе", "статус": order["status"]},
                   f"Скасування вже неможливе: замовлення має статус «{order['status']}».")
            return
    if done is not None:
        _log(run, "execute", "code", "ok", "дію вже виконано раніше — повторно не виконується", args, done, 0.0)
    else:
        res = _tool(run, "execute", tool, args, ctx)
        if res.status != "ok":
            _transition(run, "rejected", f"сервіс відмовив: {res.reason}")
            _reply(run, {"ситуація": "сервіс магазину відмовив", "причина": (res.content or {}).get("message")},
                   f"Дію не виконано: {(res.content or {}).get('message', 'відмова сервісу')}.")
            return
        done = res.content
    run.data["result"] = done
    _transition(run, "done", "дію виконано")
    if tool == "create_return":
        _reply(run, {"ситуація": "заявку на повернення створено", "заявка": done, "must_include": [done["return_id"]]},
               f"Заявку на повернення створено: {done['return_id']}. {done.get('next_steps') or ''}")
    else:
        _reply(run, {"ситуація": "замовлення скасовано", "замовлення": done, "must_include": [args["order_id"]]},
               f"Замовлення {args['order_id']} скасовано.")


def recover() -> list[str]:
    """Після перезапуску: звернення, що впали посеред виконання, звіряються
    з даними магазину й завершуються (без другої заявки)."""
    fixed = []
    for run in store.list_runs("executing"):
        with store.lock(run.run_id):
            _log(run, "recover", "code", "ok", "відновлення після перезапуску")
            _guarded(run, _execute)
            store.save(run)
            fixed.append(run.run_id)
    return fixed
