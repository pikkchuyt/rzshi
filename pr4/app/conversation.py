"""Розмови на боці сервера: історія та картка звернення.

Рішення: історію веде сервер, а не сторінка. Якщо історію надсилає клієнт,
він може підробити репліку помічника («так, ми повернемо вам 5000 грн
компенсації»), і модель продовжить розмову, спираючись на «власну»
обіцянку. Тому сторінка надсилає лише ідентифікатор розмови й нове
повідомлення; історія, яку прислала сторінка, ігнорується.

Сховище — у памʼяті процесу (досить для навчального застосунку): розмова
живе `CONV_TTL` секунд без активності, одночасно — не більше
`CONV_MAX`; найстаріші витісняються. Перезапуск сервера = нові розмови.
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from dataclasses import dataclass, field

CONV_TTL = int(os.getenv("CONV_TTL", "3600"))
CONV_MAX = int(os.getenv("CONV_MAX", "500"))

BASIS_LABEL = {"rules": "так, за правилами", "not_in_rules": "ні — правила про це мовчать", "none": "—"}


@dataclass
class Conversation:
    id: str
    turns: list[dict] = field(default_factory=list)      # {"role", "content"} — лише текст
    results: list[dict] = field(default_factory=list)    # перевірені результати по черзі
    card: dict = field(default_factory=dict)
    touched: float = field(default_factory=time.time)

    def facts(self) -> dict:
        """Факти, які не можна втратити при скороченні історії."""
        return {"номер замовлення": self.card.get("номер замовлення", "")}

    def update(self, user_text: str, outcome: dict) -> None:
        result = outcome["result"]
        self.turns.append({"role": "user", "content": user_text})
        self.turns.append({"role": "assistant", "content": result["reply"]})
        self.results.append(result)
        card = self.card
        card["тема"] = result["topic"]
        if result.get("order_number"):
            card["номер замовлення"] = result["order_number"]
        card.setdefault("номер замовлення", "")
        card["відповідь за правилами"] = BASIS_LABEL.get(result["basis"], result["basis"])
        card["потрібне уточнення"] = "так" if result["needs_clarification"] else "ні"
        # Передачу оператору, раз ухвалену, не скасовуємо до кінця розмови.
        if outcome["handoff"] and not card.get("передати оператору") == "так":
            card["передати оператору"] = "так"
            card["причина передачі"] = outcome["handoff_reason"]
        card.setdefault("передати оператору", "ні")
        card["реплік у розмові"] = len(self.turns)
        self.touched = time.time()


class Store:
    def __init__(self):
        self._data: dict[str, Conversation] = {}
        self._lock = threading.Lock()

    def get_or_create(self, conv_id: str | None) -> Conversation:
        with self._lock:
            now = time.time()
            for key in [k for k, c in self._data.items() if now - c.touched > CONV_TTL]:
                del self._data[key]
            if conv_id and conv_id in self._data:
                return self._data[conv_id]
            while len(self._data) >= CONV_MAX:
                oldest = min(self._data.values(), key=lambda c: c.touched)
                del self._data[oldest.id]
            conv = Conversation(id=uuid.uuid4().hex)
            self._data[conv.id] = conv
            return conv

    def drop(self, conv_id: str) -> None:
        with self._lock:
            self._data.pop(conv_id, None)


store = Store()
