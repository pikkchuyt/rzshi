"""Цикл помічника: від питання клієнта до відповіді, спертої на дані
магазину.

Єдине місце, яке знає послідовність: спитати модель з описами
інструментів (`llm.chat`), виконати виклики, які вона запропонувала
(`tools.call`), повернути їй результати і спитати ще раз — доки вона не
відповість текстом або доки не вичерпано обмеження. Учасники одне про
одного не знають: модель — про сервіс магазину, інструменти — про API
моделі, веб-рівень — ні про що з цього.

Функція `answer` — заготовка. Рішення з розділу 2 практичної роботи:

* скільки разів можна повернутися до моделі і що робити, коли ліміт
  вичерпано, а відповіді текстом так і немає;
* що робити, якщо модель запропонувала кілька викликів одразу: виконати
  всі, частину, жодного? Чи залежить це від того, що саме вони роблять?
* як звʼязати результат із викликом, до якого він належить;
* що потрапляє в журнал викликів (`ToolTrace`) і що з нього показувати
  на сторінці;
* що рахувати окремо: час моделі й час інструментів — це різні витрати.
"""

import json
import logging
import os
import time
from dataclasses import dataclass, field

from dotenv import load_dotenv

from . import llm, tools

load_dotenv()
log = logging.getLogger("app.assistant")

MAX_ROUNDS = int(os.getenv("TOOL_MAX_ROUNDS", "3") or 3)
LIMIT_TEXT = ("Не вдалося зібрати відповідь за відведену кількість кроків. Спробуйте поставити питання "
              "конкретніше (наприклад, з номером замовлення) або зверніться до оператора підтримки.")


@dataclass
class ToolTrace:
    """Запис про один виклик (див. опис у каркасі)."""

    round: int
    name: str
    arguments: str
    status: str
    reason: str | None = None
    result: dict | list | str | None = None
    elapsed: float | None = None


@dataclass
class Answer:
    """Результат циклу (див. опис у каркасі)."""

    text: str
    calls: list[ToolTrace] = field(default_factory=list)
    rounds: int = 0
    stopped: str = "answer"
    model: str | None = None
    elapsed: dict = field(default_factory=dict)
    usage: dict | None = None


def answer(question: str, customer_id: str, max_rounds: int | None = None) -> Answer:
    """Цикл: модель → перевірені виклики → результати → модель … до тексту або ліміту.

    * `max_rounds` — скільки звертань до моделі за питання (TOOL_MAX_ROUNDS).
      Останнє звертання — з `tool_choice="none"`: модель мусить відповісти
      текстом за тим, що вже зібрано. Якщо й тоді тексту немає — клієнт
      бачить LIMIT_TEXT, а сторінка — `stopped: limit`.
    * Кілька викликів в одній відповіді: читання виконуються всі;
      змінна операція (create_return) — щонайбільше одна за питання
      (решту `tools.call` відхиляє), і лише якщо в тій самій відповіді
      немає іншої змінної операції.
    * Результат звʼязано з викликом через `tool_call_id`.
    """
    max_rounds = max_rounds or MAX_ROUNDS
    ctx = tools.Context(customer_id=customer_id, question=question)
    messages = llm.build_messages(question)
    specs = tools.specs()
    trace: list[ToolTrace] = []
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    t_model = t_tools = 0.0
    model = None
    for rnd in range(1, max_rounds + 1):
        last = rnd == max_rounds
        reply = llm.chat(messages, specs, tool_choice="none" if last else "auto")
        t_model += reply["elapsed"]
        usage = {k: usage[k] + reply["usage"][k] for k in usage}
        model = reply["model"]
        if not reply["tool_calls"]:
            text = reply["text"] or LIMIT_TEXT
            return Answer(text, trace, rnd, "answer" if reply["text"] else "empty", model,
                          {"model": round(t_model, 3), "tools": round(t_tools, 3)}, {**usage, "calls": rnd})
        if last:
            log.warning("Ліміт звертань: модель знову просить інструменти %s", [c["name"] for c in reply["tool_calls"]])
            return Answer(LIMIT_TEXT, trace, rnd, "limit", model,
                          {"model": round(t_model, 3), "tools": round(t_tools, 3)}, {**usage, "calls": rnd})
        messages.append(reply["message"])
        changes_here = [c for c in reply["tool_calls"] if tools.is_change(c["name"])]
        for c in reply["tool_calls"]:
            started = time.perf_counter()
            if tools.is_change(c["name"]) and len(changes_here) > 1:
                res = tools.ToolResult("rejected", {"error": "one_change",
                                                    "message": "кілька змінних операцій в одній відповіді не виконуються"},
                                       "кілька змінних операцій в одній відповіді")
            else:
                res = tools.call(c["name"], c["arguments"], ctx)
            elapsed = time.perf_counter() - started
            t_tools += elapsed
            trace.append(ToolTrace(rnd, c["name"], c["arguments"], res.status, res.reason, res.content, round(elapsed, 4)))
            messages.append({"role": "tool", "tool_call_id": c["id"],
                             "content": json.dumps({"status": res.status, **(res.content if isinstance(res.content, dict)
                                                                             else {"data": res.content})},
                                                   ensure_ascii=False)})
            log.info("tool %s → %s %s", c["name"], res.status, res.reason or "")
    raise AssertionError("недосяжно")
