"""Програмні правила: перевірка змісту вилучених даних.

Схема (`app/schema.py`) каже, що IBAN — рядок, а сума — число. Чи це
справжній IBAN і чи сходиться сума з позиціями, схема не знає. Це знає
документ: у рахунку багато надлишковості — контрольні розряди в кодах,
підсумки, що мають дорівнювати сумі рядків, ПДВ, що має дорівнювати
п'ятій частині. Модель, яка прочитала 8 замість 3, цю надлишковість
порушує, і код це бачить. Правила тут не знають ні про модель, ні про
веб-рівень: на вході — перевірений за схемою словник, на виході — перелік
знайдених проблем.

Набір правил задано (розділ 2 практичної роботи):

* IBAN: формат і контрольне число за ISO 13616 (залишок mod 97);
* код постачальника й покупця: 8 цифр ЄДРПОУ з контрольним розрядом
  або 10 цифр РНОКПП;
* арифметика: кількість × ціна = сума в кожному рядку; сума рядків =
  разом без ПДВ; ПДВ = 20 % (або нуль для неплатника); разом + ПДВ =
  до сплати — з допуском на округлення, який ви оберете й обґрунтуєте;
* дати: існують, не з майбутнього, строк дії не раніше дати рахунку;
* покупець — ваша компанія (`reference/company.json`);
* постачальник відомий, і IBAN збігається з довідником
  (`reference/suppliers.json`);
* обовʼязкові поля присутні.

Рішення — ваші: які правила дають помилку, а які — попередження; чи
перевіряти правило, якщо потрібного поля немає; як рахувати гроші, щоб
0,1 + 0,2 не дало 0,30000000000000004.
"""

import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path

REFERENCE_DIR = Path(__file__).resolve().parent.parent / "reference"


@dataclass
class Issue:
    """Проблема, знайдена правилом.

    `field` — шлях до поля, наприклад `supplier.iban` чи `items.1.amount`
    (другий рядок: індекс — з нуля); сторінка підсвічує поле з таким
    шляхом. `rule` — коротка назва
    правила. `message` — пояснення для людини, яка перевірятиме документ.
    `severity` — `error` або `warning`; що з цього випливає для рішення,
    вирішує `app/extraction.py`.
    """

    field: str
    rule: str
    message: str
    severity: str = "error"


@lru_cache(maxsize=1)
def load_reference() -> tuple[dict, list[dict]]:
    """Прочитати реквізити своєї компанії й довідник постачальників."""
    company = json.loads((REFERENCE_DIR / "company.json").read_text(encoding="utf-8"))
    suppliers = json.loads((REFERENCE_DIR / "suppliers.json").read_text(encoding="utf-8"))
    return company, suppliers


TOLERANCE = Decimal("0.01")   # одна копійка: усі суми — Decimal, похибка лише від округлення ціни
VAT_RATE = Decimal("0.20")
REQUIRED = ["number", "date", "supplier.name", "supplier.code", "supplier.iban",
            "buyer.name", "buyer.code", "total"]


def iban_valid(iban: str) -> tuple[bool, str]:
    """ISO 13616: UA + 2 контрольні + 25 символів (29 разом), залишок mod 97 = 1."""
    if not re.fullmatch(r"UA\d{27}", iban):
        return False, "формат IBAN України — UA і 27 цифр (29 символів)"
    rearranged = iban[4:] + iban[:4]
    digits = "".join(str(int(ch, 36)) for ch in rearranged)
    if int(digits) % 97 != 1:
        return False, "контрольне число IBAN не сходиться (mod 97 ≠ 1) — схоже на помилку в цифрах"
    return True, ""


def edrpou_valid(code: str) -> bool:
    """ЄДРПОУ: 8 цифр, 8-ма — контрольна (методика Мінстату)."""
    if not re.fullmatch(r"\d{8}", code):
        return False
    d = [int(c) for c in code]
    num = int(code)
    w1 = [7, 1, 2, 3, 4, 5, 6] if 30000000 <= num <= 60000000 else [1, 2, 3, 4, 5, 6, 7]
    ctrl = sum(a * b for a, b in zip(d[:7], w1)) % 11
    if ctrl >= 10:
        ctrl = sum(a * (b + 2) for a, b in zip(d[:7], w1)) % 11
        if ctrl >= 10:
            ctrl = 0
    return ctrl == d[7]


def rnokpp_valid(code: str) -> bool:
    """РНОКПП: 10 цифр, 10-та — контрольна (ваги −1,5,7,9,4,6,10,5,7; mod 11 mod 10)."""
    if not re.fullmatch(r"\d{10}", code):
        return False
    d = [int(c) for c in code]
    w = [-1, 5, 7, 9, 4, 6, 10, 5, 7]
    return sum(a * b for a, b in zip(d[:9], w)) % 11 % 10 == d[9]


def code_issue(path: str, code: str) -> Issue | None:
    if len(code) == 8:
        return None if edrpou_valid(code) else Issue(path, "code_checksum", f"ЄДРПОУ {code}: контрольний розряд не сходиться")
    if len(code) == 10:
        return None if rnokpp_valid(code) else Issue(path, "code_checksum", f"РНОКПП {code}: контрольний розряд не сходиться")
    return Issue(path, "code_format", f"код «{code}» — не ЄДРПОУ (8 цифр) і не РНОКПП (10 цифр)")


def _get(doc: dict, path: str):
    node = doc
    for part in path.split("."):
        node = node.get(part) if isinstance(node, dict) else None
    return node


def _dec(value) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _canon(name: str | None) -> str:
    return re.sub(r"[^0-9a-zа-щьюяґєії]", "", (name or "").lower().replace("ʼ", ""))


def check(document: dict, norm_problems: list[tuple[str, str]] | None = None,
          today: date | None = None) -> list[Issue]:
    """Застосувати правила до НОРМАЛІЗОВАНОГО документа (schema.normalize).

    Помилка (`error`) — документ не може піти в реєстр без людини.
    Попередження (`warning`) — показується, але auto не блокує: строк дії
    минув (рахунок могли надіслати вчасно, оплата — рішення бухгалтера),
    назва трохи відрізняється від довідника за збігу коду.

    Правило, для якого бракує поля, не перевіряється (а відсутність
    обовʼязкового поля — окрема помилка `missing_required`): інакше одна
    відсутня сума дала б пʼять похідних «арифметичних» помилок.
    """
    today = today or date.today()
    issues: list[Issue] = []
    for path, message in norm_problems or []:
        issues.append(Issue(path, "format", message))

    if document.get("document_type") != "рахунок":
        issues.append(Issue("document_type", "document_type",
                            f"це не рахунок на оплату, а «{document.get('document_type')}»"))

    for path in document.get("unreadable") or []:
        issues.append(Issue(path, "unreadable", "модель позначила поле як нечитабельне"))

    unreadable = set(document.get("unreadable") or [])
    for path in REQUIRED:
        if _get(document, path) in (None, "") and path not in unreadable:
            issues.append(Issue(path, "missing_required", "обовʼязкового поля немає в документі або на знімку"))
    if not document.get("items"):
        issues.append(Issue("items", "missing_required", "немає жодної позиції"))

    # --- IBAN і коди ------------------------------------------------------
    company, suppliers = load_reference()
    iban = document["supplier"].get("iban")
    if iban:
        ok, why = iban_valid(iban)
        if not ok:
            issues.append(Issue("supplier.iban", "iban_checksum", why))
    for path in ("supplier.code", "buyer.code"):
        code = _get(document, path)
        if code:
            issue = code_issue(path, code)
            if issue:
                issues.append(issue)

    # --- покупець ---------------------------------------------------------
    buyer_code = document["buyer"].get("code")
    if buyer_code and buyer_code != company["code"]:
        issues.append(Issue("buyer.code", "buyer",
                            f"рахунок виставлено іншому покупцеві (код {buyer_code}, а наш — {company['code']})"))
    elif buyer_code and _canon(document["buyer"].get("name")) != _canon(company["name"]):
        issues.append(Issue("buyer.name", "buyer_name", "назва покупця відрізняється від нашої при правильному коді",
                            "warning"))

    # --- постачальник і довідник ------------------------------------------
    supplier = None
    sup_code = document["supplier"].get("code")
    if sup_code:
        supplier = next((s for s in suppliers if s["code"] == sup_code), None)
        if supplier is None:
            issues.append(Issue("supplier.code", "supplier_registry", f"постачальника з кодом {sup_code} немає в довіднику"))
        else:
            if iban and iban != supplier["iban"]:
                issues.append(Issue("supplier.iban", "iban_registry",
                                    f"IBAN не збігається з довідником ({supplier['iban']}) — можлива підміна реквізитів; "
                                    "звірте з постачальником НЕ за контактами з цього рахунку"))
            if _canon(document["supplier"].get("name")) != _canon(supplier["name"]):
                issues.append(Issue("supplier.name", "supplier_name",
                                    f"назва відрізняється від довідника («{supplier['name']}»)", "warning"))

    # --- арифметика (Decimal) ---------------------------------------------
    line_sum = Decimal("0")
    lines_complete = bool(document.get("items"))
    for i, item in enumerate(document.get("items") or []):
        q, p, a = _dec(item.get("quantity")), _dec(item.get("price")), _dec(item.get("amount"))
        if a is None:
            lines_complete = False
        else:
            line_sum += a
        if None in (q, p, a):
            continue
        expected = (q * p).quantize(Decimal("0.01"), ROUND_HALF_UP)
        if abs(expected - a) > TOLERANCE:
            issues.append(Issue(f"items.{i}.amount", "arithmetic_line",
                                f"рядок {i + 1}: {q} × {p} = {expected}, а в документі {a}"))
    net, vat, total = _dec(document.get("total_without_vat")), _dec(document.get("vat")), _dec(document.get("total"))
    if lines_complete and net is not None and abs(line_sum - net) > TOLERANCE:
        issues.append(Issue("total_without_vat", "arithmetic_total",
                            f"сума позицій {line_sum} ≠ «разом без ПДВ» {net}"))
    vat_payer = supplier["vat_payer"] if supplier else None
    if net is not None and vat is not None:
        if vat_payer is False and vat != 0:
            issues.append(Issue("vat", "arithmetic_vat", f"постачальник не платник ПДВ, а ПДВ {vat}"))
        elif vat != 0 or vat_payer:
            expected_vat = (net * VAT_RATE).quantize(Decimal("0.01"), ROUND_HALF_UP)
            if abs(expected_vat - vat) > TOLERANCE:
                issues.append(Issue("vat", "arithmetic_vat", f"ПДВ 20 % від {net} = {expected_vat}, а в документі {vat}"))
    if total is not None and net is not None and abs(net + (vat or 0) - total) > TOLERANCE:
        issues.append(Issue("total", "arithmetic_total", f"{net} + ПДВ {vat or 0} = {net + (vat or 0)}, а до сплати {total}"))
    if total is not None and total <= 0:
        issues.append(Issue("total", "amount_positive", "сума до сплати має бути додатною"))

    # --- дати -------------------------------------------------------------
    d, until = document.get("date"), document.get("valid_until")
    if d:
        dd = date.fromisoformat(d)
        if dd > today:
            issues.append(Issue("date", "date_future", f"дата рахунку {d} — у майбутньому"))
        if until:
            uu = date.fromisoformat(until)
            if uu < dd:
                issues.append(Issue("valid_until", "date_order", f"строк дії {until} раніший за дату рахунку {d}"))
            elif uu < today:
                issues.append(Issue("valid_until", "expired", f"строк дії рахунку минув {until}", "warning"))
    return issues
