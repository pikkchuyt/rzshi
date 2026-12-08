"""Які помилки читання ловлять правила, а які пройдуть тихо — без моделі.

Беремо правильні значення clean-зразків, що мають рішення auto, і вносимо
по ОДНІЙ типовій помилці читання (як це робить модель на поганому
знімку). Далі — та сама нормалізація, правила й рішення. Якщо документ
із помилкою все одно отримав auto — це тиха помилка.

Запуск із папки pr7:   python eval/mutation_test.py   → eval/results/mutations.md
"""

from __future__ import annotations

import copy
import json
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app import extraction, rules, schema  # noqa: E402
from run_eval import oracle_output  # noqa: E402

HERE = Path(__file__).resolve().parent
SWAP = {"3": "8", "8": "3", "1": "7", "7": "1", "5": "6", "6": "5", "0": "9", "9": "0", "2": "7", "4": "9"}


def swap_digit(s: str, from_end: int = 3) -> str:
    chars = list(s)
    idx = [i for i, c in enumerate(chars) if c.isdigit()][-from_end]
    chars[idx] = SWAP[chars[idx]]
    return "".join(chars)


def transpose(s: str, pos: int = 10) -> str:
    chars = list(s)
    digits = [i for i, c in enumerate(chars) if c.isdigit()]
    for k in range(pos, len(digits) - 1):
        a, b = digits[k], digits[k + 1]
        if chars[a] != chars[b]:
            chars[a], chars[b] = chars[b], chars[a]
            break
    return "".join(chars)


def consistent_wrong_line(d):
    """Модель хибно прочитала ціну, а суму рядка «підігнала» під неї (внутрішньо узгоджено)."""
    item = d["items"][0]
    item["price"] = swap_digit(item["price"], 4)
    item["amount"] = str((Decimal(item["quantity"]) * Decimal(item["price"])).quantize(Decimal("0.01")))


MUTATIONS = {
    "IBAN: одна цифра (3↔8)": lambda d: d["supplier"].__setitem__("iban", swap_digit(d["supplier"]["iban"], 5)),
    "IBAN: переставлено сусідні цифри": lambda d: d["supplier"].__setitem__("iban", transpose(d["supplier"]["iban"])),
    "код постачальника: одна цифра": lambda d: d["supplier"].__setitem__("code", swap_digit(d["supplier"]["code"], 2)),
    "до сплати: одна цифра": lambda d: d.__setitem__("total", swap_digit(d["total"], 4)),
    "сума рядка 1: одна цифра": lambda d: d["items"][0].__setitem__("amount", swap_digit(d["items"][0]["amount"], 4)),
    "ціна й сума рядка 1 узгоджено хибні": lambda d: consistent_wrong_line(d),
    "кількість рядка 1: одна цифра": lambda d: d["items"][0].__setitem__("quantity", str(int(d["items"][0]["quantity"]) + 1)),
    "номер рахунку: одна цифра": lambda d: d.__setitem__("number", swap_digit(d["number"], 1)),
    "дата: на день раніше": lambda d: d.__setitem__("date", (date.fromisoformat(d["date"]) - timedelta(days=1)).isoformat()),
    "вигаданий строк дії (+7 днів)": lambda d: d.__setitem__("valid_until", "2026-09-17"),
    "строк дії пропущено": lambda d: d.__setitem__("valid_until", None),
    "назва позиції: помилка в слові": lambda d: d["items"][0].__setitem__("name", d["items"][0]["name"].replace("а", "о", 1)),
    "одиниця виміру: інша": lambda d: d["items"][0].__setitem__("unit", "уп"),
    "пропущено останню позицію (підсумки як надруковано)": lambda d: d["items"].pop(),
    "пропущено IBAN": lambda d: d["supplier"].__setitem__("iban", None),
}


def main() -> None:
    exp = json.loads((ROOT / "samples" / "expected.json").read_text(encoding="utf-8"))
    base = {k: v for k, v in exp.items() if v["variant"] == "clean" and v["expected_decision"] == "auto"}
    table = []
    for mname, mutate in MUTATIONS.items():
        outcome = []
        for file, e in base.items():
            data = oracle_output(e["fields"])
            mutated = copy.deepcopy(data)
            try:
                mutate(mutated)
            except (IndexError, TypeError, KeyError, ValueError):
                continue
            if mutated == data:
                continue
            doc, problems = schema.normalize(schema.validate(json.dumps(mutated, ensure_ascii=False)))
            issues = rules.check(doc, problems, today=date(2026, 11, 17))
            decision, _ = extraction.decide(doc, issues)
            outcome.append((file.split("/")[-1], decision, sorted({i.rule for i in issues if i.severity == "error"})))
        caught = sum(d != "auto" for _, d, _ in outcome)
        table.append((mname, caught, len(outcome), outcome))
    L = ["# Мутаційна перевірка правил (без моделі)", "",
         f"Основа: {len(base)} clean-рахунків з очікуваним auto ({', '.join(f.split('/')[-1] for f in base)}). "
         "У кожен внесено одну помилку читання; «тихо» — документ із помилкою отримав auto.", "",
         "| Помилка читання | Спіймано (не auto) | Тихо (auto) | Які правила спрацювали |", "|---|---|---|---|"]
    for mname, caught, n, outcome in table:
        rules_hit = sorted({r for _, _, rs in outcome for r in rs})
        L.append(f"| {mname} | {caught}/{n} | {n - caught} | {', '.join(rules_hit) or '—'} |")
    out = HERE / "results" / "mutations.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
