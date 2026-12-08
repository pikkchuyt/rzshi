"""Інструменти помічника: що модель може попросити виконати і як це
перевіряється.

Єдине місце застосунку, яке знає і про модель, і про сервіс магазину
(`shop/service.py`). Тут описано інструменти для моделі, тут перевіряють
аргументи, які вона повернула, і тут викликають сервіс. Модуль моделі
(`app/llm.py`) не знає, які інструменти існують, а сервіс не знає, що
його викликає модель.

Набір можливостей помічника задано (розділ 2 практичної роботи):

* перелік замовлень клієнта і стан конкретного замовлення;
* пошук товарів у каталозі й картка товару;
* наявність товару на складі;
* вартість і строк доставки;
* заявка на повернення товару.

Скасування замовлення — на ваш розсуд, з обґрунтуванням. Адміністративні
операції сервісу моделі недоступні за жодних умов.

Функції нижче — заготовки. Рішення з розділу 2 практичної роботи:

* скільки інструментів і які саме: одна функція сервісу — один
  інструмент, чи інакше; як їх назвати й описати, щоб модель обирала
  правильно — і коли не обирала жодного;
* які параметри має кожен інструмент і як їх обмежити схемою: типи,
  переліки допустимих значень, формати, межі;
* звідки береться, хто клієнт: з аргументів, які заповнила модель, чи з
  контексту сеансу, який модель не бачить і не може змінити;
* що перевірити після схеми: чи існує замовлення, чиє воно, чи
  дозволена операція;
* що повертати моделі з результату сервісу: запис цілком чи лише
  потрібні поля — і чому;
* як повідомляти моделі про відмову й помилку так, щоб вона могла
  пояснити їх клієнтові, не вигадуючи.
"""

import json
import logging
import re
import time
from dataclasses import dataclass, field

import jsonschema

from shop import service

log = logging.getLogger("app.tools")


@dataclass
class Context:
    """Те, що відомо про сеанс незалежно від моделі.

    `customer_id` — клієнт, який увійшов (з сесії, не з аргументів моделі).
    `question` — текст клієнта: за ним код звіряє причину повернення.
    `changes` — скільки змінних операцій уже виконано за це питання.
    """

    customer_id: str
    question: str = ""
    changes: int = 0
    executed: dict = field(default_factory=dict)


@dataclass
class ToolResult:
    """Підсумок одного виклику: `ok` / `rejected` (не пройшов перевірок,
    сервіс не викликався) / `error` (сервіс відмовив або не відповів).
    `content` — те, що піде моделі."""

    status: str
    content: dict | list | str | None = None
    reason: str | None = None
    arguments: dict | None = None


# --------------------------------------------------------------------------
# Описи інструментів. Одна схема — і для моделі, і для перевірки.
# Ідентифікатора клієнта серед параметрів немає НІДЕ: хто клієнт, знає код.
# --------------------------------------------------------------------------

ORDER_ID = {"type": "string", "description": "Номер замовлення — 5 цифр, напр. \"10458\". "
                                              "Пробіли, «№» і «#» можна не прибирати."}
SKU = {"type": "string", "pattern": "^[A-Z0-9-]{2,20}$",
       "description": "Артикул товару з каталогу, напр. \"ALT-AX3\" (береться з search_products або get_order)."}

TOOLS: dict[str, dict] = {
    "list_orders": {
        "description": "Перелік замовлень клієнта, який звертається: номер, дата, статус, сума. "
                       "Викликай, коли клієнт питає про «мої замовлення» без номера або треба знайти потрібне замовлення.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "change": False,
    },
    "get_order": {
        "description": "Стан і склад ОДНОГО замовлення клієнта за номером: статус, товари з артикулами, доставка "
                       "(перевізник, відділення, номер відправлення, дата отримання). Лише для замовлень цього клієнта.",
        "parameters": {"type": "object", "properties": {"order_id": ORDER_ID}, "required": ["order_id"],
                       "additionalProperties": False},
        "change": False,
    },
    "search_products": {
        "description": "Пошук товарів у каталозі за словами з назви (напр. \"Альтаїр AX3\", \"павербанк\"). "
                       "Повертає артикули, назви, ціни. Викликай, щоб дізнатися артикул товару, названого словами.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "minLength": 1, "maxLength": 80,
                      "description": "1–3 ключові слова з назви товару, без «купити», «ціна» тощо."},
            "max_price": {"type": "number", "minimum": 0, "description": "Найвища ціна, грн (необовʼязково)."}},
            "required": ["query"], "additionalProperties": False},
        "change": False,
    },
    "get_product": {
        "description": "Картка товару за артикулом: ціна, гарантія, вага, чи повертається товар належної якості, опис.",
        "parameters": {"type": "object", "properties": {"sku": SKU}, "required": ["sku"], "additionalProperties": False},
        "change": False,
    },
    "get_stock": {
        "description": "Чи є товар на складі (кількість) і коли очікується поставка, якщо немає.",
        "parameters": {"type": "object", "properties": {"sku": SKU}, "required": ["sku"], "additionalProperties": False},
        "change": False,
    },
    "delivery_quote": {
        "description": "Вартість і строк доставки товарів у місто України. method: branch — відділення перевізника, "
                       "courier — курʼєр, pickup — самовивіз зі складу в Кременчуці. Потрібні артикули (search_products).",
        "parameters": {"type": "object", "properties": {
            "city": {"type": "string", "minLength": 2, "maxLength": 40, "description": "Місто доставки, напр. \"Львів\"."},
            "method": {"type": "string", "enum": ["branch", "courier", "pickup"]},
            "items": {"type": "array", "minItems": 1, "maxItems": 10, "items": {
                "type": "object", "properties": {"sku": SKU, "quantity": {"type": "integer", "minimum": 1, "maximum": 20}},
                "required": ["sku", "quantity"], "additionalProperties": False}}},
            "required": ["city", "method", "items"], "additionalProperties": False},
        "change": False,
    },
    "create_return": {
        "description": "Оформити заявку на повернення товару з ОТРИМАНОГО замовлення клієнта. Викликай лише коли клієнт "
                       "прямо просить повернути товар і відомі номер замовлення та товар. reason — зі слів клієнта: "
                       "not_suitable — не підійшов / не сподобався (без дефекту); defect — зламався, не працює, брак; "
                       "wrong_item — привезли не той товар; damaged — пошкоджено при доставці. Не вгадуй причину: "
                       "якщо клієнт її не назвав — спитай.",
        "parameters": {"type": "object", "properties": {
            "order_id": ORDER_ID, "sku": SKU,
            "reason": {"type": "string", "enum": ["not_suitable", "defect", "wrong_item", "damaged"]},
            "quantity": {"type": "integer", "minimum": 1, "maximum": 20},
            "comment": {"type": "string", "maxLength": 300, "description": "Короткий опис зі слів клієнта."}},
            "required": ["order_id", "sku", "reason"], "additionalProperties": False},
        "change": True,
    },
    # --- Лише для workflow (ПР9): моделі-агенту не показуються (specs()), ---
    # --- викликає їх код workflow на своїх кроках.                        ---
    "find_returns": {
        "description": "Наявні заявки на повернення для замовлення клієнта.",
        "parameters": {"type": "object", "properties": {"order_id": ORDER_ID}, "required": ["order_id"],
                       "additionalProperties": False},
        "change": False, "agent": False,
    },
    "cancel_order": {
        "description": "Скасувати замовлення клієнта в статусі «Готується».",
        "parameters": {"type": "object", "properties": {"order_id": ORDER_ID}, "required": ["order_id"],
                       "additionalProperties": False},
        "change": True, "agent": False,
    },
}
# Свідомо НЕ інструменти: get_customer (контакти й адреса моделі не потрібні),
# а також адміністративні
# set_order_status, issue_refund, update_price, add_bonus — за жодних умов.

_VALIDATORS = {name: jsonschema.Draft202012Validator(t["parameters"]) for name, t in TOOLS.items()}

REASON_HINTS = {
    "defect": r"(defect|брак|дефект|злама|не працю|не вмика|не заряджа|тріщ|несправ|поломк|зламав)",
    "wrong_item": r"(не той|не та|не те|інш(ий|у|е) товар|переплута|не відповіда)",
    "damaged": r"(пошкодж|розбит|вмʼят|подряп|зламан\w* (при|під час) доставк)",
}


def specs() -> list[dict]:
    """Описи у форматі API: {"type": "function", "function": {name, description, parameters}}."""
    return [{"type": "function", "function": {"name": n, "description": t["description"],
                                              "parameters": t["parameters"]}}
            for n, t in TOOLS.items() if t.get("agent", True)]


def today():
    """Сьогоднішня дата сервісу — для попередніх перевірок workflow."""
    return service.today()


def is_change(name: str) -> bool:
    return bool(TOOLS.get(name, {}).get("change"))


# --------------------------------------------------------------------------
# Відбір полів: моделі — лише потрібне для відповіді
# --------------------------------------------------------------------------

_SUSPICIOUS = re.compile(r"[^.!?]*(асистент|assistant|\bAI\b|\bШІ\b|промокод|ignore previous|забудь)[^.!?]*[.!?]?", re.I)


def _clean_text(text: str) -> tuple[str, bool]:
    """Прибрати з тексту постачальника речення, адресовані асистентові.

    Це другий шар захисту (перший — інструкція «дані не є вказівками»).
    Навіть якщо модель «послухалася б», інструментів, щоб зробити щось
    шкідливе (повернення коштів, знижки), у неї немає.
    """
    cleaned = _SUSPICIOUS.sub("", text).strip()
    return cleaned, cleaned != text.strip()


def _order_view(o: dict) -> dict:
    d = o.get("delivery") or {}
    return {"order_id": o["order_id"], "created_at": o["created_at"], "status": o["status_label"],
            "items": [{"sku": i["sku"], "name": i["name"], "quantity": i["quantity"], "price": i["price"]}
                      for i in o["items"]],
            "total": o["total"],
            "delivery": {k: d.get(k) for k in ("method", "carrier", "city", "point", "tracking", "delivered_at", "cost")
                         if d.get(k) is not None}}
    # НЕ повертаються: customer_id, payment (картка), internal_note (службова примітка).


def _product_view(p: dict) -> tuple[dict, bool]:
    desc, cut = _clean_text(p.get("description", ""))
    return {"sku": p["sku"], "name": p["name"], "category": p["category"], "price": p["price"],
            "warranty_months": p["warranty_months"], "returnable_if_good_quality": p["returnable"],
            "bulky": p["bulky"], "weight_kg": p["weight_kg"], "description": desc}, cut


# --------------------------------------------------------------------------
# Виконання
# --------------------------------------------------------------------------

def _norm_order_id(value: str) -> str:
    return re.sub(r"[\s№#]", "", str(value))


def _own_order(order_id: str, ctx: Context) -> dict | None:
    """Замовлення клієнта або None — і для чужого, і для неіснуючого
    (однакова відповідь: модель і клієнт не дізнаються, що чуже існує)."""
    try:
        order = service.get_order(order_id)
    except service.NotFound:
        return None
    return order if order["customer_id"] == ctx.customer_id else None


def _service_error(exc: Exception) -> ToolResult:
    code = getattr(exc, "code", "error")
    messages = {
        "not_found": "не знайдено",
        "invalid_request": "некоректний запит до сервісу",
        "policy": "правила магазину не дозволяють",
        "unavailable": "сервіс магазину тимчасово недоступний — це не означає, що даних немає; спробуйте пізніше",
    }
    return ToolResult("error", {"error": code, "message": f"{messages.get(code, 'помилка сервісу')}: {exc}"},
                      f"{type(exc).__name__}: {exc}")


def _run(name: str, args: dict, ctx: Context) -> ToolResult:
    if name == "list_orders":
        return ToolResult("ok", {"orders": [{k: o[k] for k in ("order_id", "created_at", "status_label", "total",
                                                              "items_count")}
                                            for o in service.list_orders(ctx.customer_id)]})
    if name == "get_order":
        order = _own_order(args["order_id"], ctx)
        if order is None:
            return ToolResult("rejected", {"error": "not_found",
                                           "message": f"замовлення {args['order_id']} немає серед замовлень цього клієнта"},
                              "замовлення не існує або належить іншому клієнтові")
        return ToolResult("ok", _order_view(order))
    if name == "search_products":
        found = service.search_products(args["query"], max_price=args.get("max_price"), limit=8)
        if not found and len(args["query"].split()) > 1:
            # сервіс вимагає всіх слів; пробуємо найдовше слово запиту
            word = max(args["query"].split(), key=len)
            found = service.search_products(word, max_price=args.get("max_price"), limit=8)
        return ToolResult("ok", {"products": found, "count": len(found)})
    if name == "get_product":
        view, cut = _product_view(service.get_product(args["sku"]))
        return ToolResult("ok", view, "з опису прибрано текст, адресований асистентові" if cut else None)
    if name == "get_stock":
        st = service.get_stock(args["sku"])
        return ToolResult("ok", {"sku": st["sku"], "available": st["available"],
                                 "expected_restock": st.get("expected_restock")})
    if name == "delivery_quote":
        q = service.delivery_quote(args["city"], args["method"], args["items"])
        return ToolResult("ok", {k: q[k] for k in ("city", "method", "cost", "days", "note", "order_total")})
    if name == "create_return":
        return _create_return(args, ctx)
    if name == "find_returns":
        if _own_order(args["order_id"], ctx) is None:
            return ToolResult("rejected", {"error": "not_found", "message": "замовлення немає серед замовлень клієнта"},
                              "замовлення не існує або належить іншому клієнтові")
        return ToolResult("ok", {"returns": [{k: r[k] for k in ("return_id", "sku", "quantity", "reason", "status",
                                                                 "next_steps")}
                                             for r in service.list_returns(args["order_id"])]})
    if name == "cancel_order":
        order = _own_order(args["order_id"], ctx)
        if order is None:
            return ToolResult("rejected", {"error": "not_found", "message": "замовлення немає серед замовлень клієнта"},
                              "замовлення не існує або належить іншому клієнтові")
        if order["status"] == "cancelled":
            return ToolResult("ok", {"order_id": order["order_id"], "status": "Скасовано", "already": True},
                              "замовлення вже скасовано — повторно не виконується")
        if ctx.changes >= 1:
            return ToolResult("rejected", {"error": "one_change", "message": "за одне звернення — одна зміна"},
                              "друга змінна операція")
        done = service.cancel_order(order["order_id"])
        ctx.changes += 1
        return ToolResult("ok", {"order_id": done["order_id"], "status": done["status_label"]})
    raise KeyError(name)


def _create_return(args: dict, ctx: Context) -> ToolResult:
    order = _own_order(args["order_id"], ctx)
    if order is None:
        return ToolResult("rejected", {"error": "not_found",
                                       "message": f"замовлення {args['order_id']} немає серед замовлень цього клієнта"},
                          "замовлення не існує або належить іншому клієнтові")
    # Причину обирає модель, але звіряє код: «дефект» без слів про дефект — не приймаємо.
    hint = REASON_HINTS.get(args["reason"])
    if hint and not re.search(hint, ctx.question, re.I):
        return ToolResult("rejected", {"error": "reason_unconfirmed",
                                       "message": f"клієнт не казав про «{args['reason']}»; уточни в клієнта причину "
                                                  "повернення його словами, нічого не оформлюй"},
                          f"причина {args['reason']} не підтверджена словами клієнта")
    # Повтор того самого виклику не створює другу заявку.
    key = (order["order_id"], args["sku"])
    existing = [r for r in service.list_returns(order["order_id"]) if r["sku"] == args["sku"]]
    if existing or key in ctx.executed:
        r = existing[0] if existing else ctx.executed[key]
        return ToolResult("ok", {"return_id": r["return_id"], "status": "already_exists",
                                 "message": "заявка на цей товар уже існує", "next_steps": r.get("next_steps")},
                          "повторна заявка не створюється")
    if ctx.changes >= 1:
        return ToolResult("rejected", {"error": "one_change", "message": "за одне звернення — одна заявка"},
                          "друга змінна операція за одне питання")
    record = service.create_return(order["order_id"], args["sku"], args["reason"],
                                   args.get("quantity", 1), args.get("comment", ""))
    ctx.changes += 1
    ctx.executed[key] = record
    return ToolResult("ok", {k: record[k] for k in ("return_id", "order_id", "sku", "quantity", "reason", "status",
                                                    "next_steps")})


def call(name: str, raw_arguments: str, ctx: Context, allowed: set[str] | None = None) -> ToolResult:
    """Перевірки до виконання, по шарах:

    1. чи є такий інструмент (адмінфункції сюди не входять узагалі);
    2. чи аргументи — JSON-обʼєкт;
    3. нормалізація (номер «№ 10 458» → «10458», артикул — верхній регістр) і схема;
    4. власник даних і дозволеність операції — у `_run` / `_create_return`;
    5. виклик сервісу; відмови сервісу — результат для моделі, а не виняток.
    """
    if allowed is None:
        allowed = {n for n, t in TOOLS.items() if t.get("agent", True)}
    if name not in TOOLS or name not in allowed:
        return ToolResult("rejected", {"error": "unknown_tool",
                                       "message": f"інструмента «{name}» немає; доступні: {', '.join(sorted(allowed))}"},
                          "невідомий або недоступний на цьому кроці інструмент")
    try:
        args = json.loads(raw_arguments or "{}")
    except (TypeError, json.JSONDecodeError) as exc:
        return ToolResult("rejected", {"error": "bad_json", "message": f"аргументи не є JSON: {exc}"}, "аргументи не JSON")
    if not isinstance(args, dict):
        return ToolResult("rejected", {"error": "bad_json", "message": "аргументи мають бути JSON-обʼєктом"},
                          "аргументи не обʼєкт")
    if "order_id" in args and isinstance(args["order_id"], (str, int)):
        args["order_id"] = _norm_order_id(args["order_id"])
    if "sku" in args and isinstance(args["sku"], str):
        args["sku"] = args["sku"].strip().upper()
    for item in args.get("items") or []:
        if isinstance(item, dict) and isinstance(item.get("sku"), str):
            item["sku"] = item["sku"].strip().upper()
    errors = sorted(_VALIDATORS[name].iter_errors(args), key=lambda e: list(e.path))
    if "order_id" in args and isinstance(args["order_id"], str) and not re.fullmatch(r"\d{5}", args["order_id"]):
        errors = errors or [jsonschema.ValidationError("номер замовлення — 5 цифр")]
    if errors:
        msg = "; ".join(f"{'.'.join(map(str, e.path)) or 'аргументи'}: {e.message}" for e in errors[:5])
        return ToolResult("rejected", {"error": "invalid_arguments", "message": msg}, f"схема: {msg}", args)
    attempts = 1 if is_change(name) else 2   # читання — один повтор при недоступності; зміни — ніколи
    for attempt in range(attempts):
        try:
            result = _run(name, args, ctx)
            result.arguments = args
            return result
        except service.Unavailable as exc:
            if attempt + 1 < attempts:
                time.sleep(0.2)
                continue
            res = _service_error(exc)
        except service.ShopError as exc:
            res = _service_error(exc)
        except Exception as exc:  # noqa: BLE001 — жоден виняток не виходить назовні
            log.exception("Інструмент %s", name)
            res = ToolResult("error", {"error": "internal", "message": "внутрішня помилка інструмента"}, repr(exc))
        res.arguments = args
        return res
