"""Перевірка конвеєра на всіх зразках: поле за полем, правила, рішення, тихі помилки.

Запуск із папки pr7:

    python eval/run_eval.py run --label base                 # усі зразки через модель (потрібен ключ)
    IMAGE_MAX_SIDE=800 python eval/run_eval.py run --label side800      # одна зміна
    python eval/run_eval.py run --label oracle --oracle      # без моделі: «ідеальне вилучення» = expected.json
    python eval/run_eval.py report base side800              # → eval/results/report.md

Режим --oracle підставляє замість відповіді моделі правильні значення з
expected.json і проганяє ту саму нормалізацію, правила й рішення: так
окремо перевіряються правила (чи спрацьовують саме ті, що мали) без
жодної похибки моделі.

Зразки: samples/expected.json (27 файлів) + samples/own/expected.json
(власні, той самий формат). Сира відповідь моделі, перевірки й рішення
зберігаються для кожного файлу — щоб не платити за повторний прогін.

Нормалізація для порівняння: суми → Decimal із двома знаками; дати → ISO;
IBAN і коди — без пробілів, верхній регістр; назви — апострофи «ʼ'’» →
«ʼ», лапки "…" → «…», пробіли стиснуто, регістр не важить. Назви
позицій і одиниці — так само. Нормалізація НЕ ховає цифр: «12570.00» і
«12750.00» лишаються різними.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import extraction, images, llm, rules, schema  # noqa: E402

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
SAMPLES = ROOT / "samples"
SCALARS = ["document_type", "number", "date", "valid_until", "supplier.name", "supplier.code", "supplier.iban",
           "buyer.name", "buyer.code", "total_without_vat", "vat", "total"]
ITEM_FIELDS = ["name", "unit", "quantity", "price", "amount"]
CRITICAL = {"supplier.iban", "supplier.code", "total"}
MONEY = {"total_without_vat", "vat", "total", "price", "amount"}


def load_expected() -> dict:
    exp = json.loads((SAMPLES / "expected.json").read_text(encoding="utf-8"))
    own = SAMPLES / "own" / "expected.json"
    if own.exists():
        exp.update({k: {**v, "variant": v.get("variant", "own")}
                    for k, v in json.loads(own.read_text(encoding="utf-8")).items()})
    return exp


def get(d, path):
    for part in path.split("."):
        d = d.get(part) if isinstance(d, dict) else None
    return d


def canon(path: str, value):
    if value is None:
        return None
    leaf = path.split(".")[-1]
    try:
        if leaf in MONEY:
            return str(schema.parse_money(str(value)))
        if leaf == "quantity":
            return str(Decimal(str(value).replace(",", ".").replace(" ", "")).normalize())
        if leaf in ("date", "valid_until"):
            return schema.parse_date(str(value)).isoformat()
    except (schema.NormError, ArithmeticError, ValueError):
        return f"?{value}"
    if leaf in ("code", "iban"):
        return re.sub(r"\s", "", str(value)).upper()
    return (schema.norm_name(str(value)) or "").casefold()


def mark(exp, got) -> str:
    if exp is None:
        return "ok" if got is None else "вигадка"
    if got is None:
        return "пропуск"
    return "ok" if exp == got else "помилка"


def compare(expected_fields: dict, doc: dict | None) -> list[dict]:
    rows = []
    for path in SCALARS:
        e, g = canon(path, get(expected_fields, path)), canon(path, get(doc, path) if doc else None)
        rows.append({"field": path, "expected": e, "got": g, "mark": mark(e, g)})
    exp_items = expected_fields.get("items") or []
    got_items = (doc or {}).get("items") or []
    for i in range(max(len(exp_items), len(got_items))):
        for f in ITEM_FIELDS:
            path = f"items.{i}.{f}"
            e = canon(f, exp_items[i].get(f)) if i < len(exp_items) else None
            g = canon(f, got_items[i].get(f)) if i < len(got_items) else None
            rows.append({"field": path, "expected": e, "got": g, "mark": mark(e, g)})
    return rows


def oracle_output(f: dict) -> dict:
    s = lambda v: None if v is None else str(v)  # noqa: E731
    dt = f["document_type"]
    return {"document_type": dt if dt in schema.DOC_TYPES else "інше", "number": f.get("number"),
            "date": f.get("date"), "valid_until": f.get("valid_until"),
            "supplier": {k: f["supplier"].get(k) for k in ("name", "code", "iban")},
            "buyer": {k: f["buyer"].get(k) for k in ("name", "code")},
            "items": [{k: s(it.get(k)) for k in ITEM_FIELDS} for it in f.get("items") or []],
            "total_without_vat": f.get("total_without_vat"), "vat": f.get("vat"), "total": f.get("total"),
            "unreadable": []}


def run(args) -> None:
    exp = load_expected()
    cfg = {"label": args.label, "oracle": args.oracle, "model": llm.MODEL, "image_max_side": images.IMAGE_MAX_SIDE,
           "image_format": images.IMAGE_FORMAT, "response_format": llm.RESPONSE_FORMAT, "started": time.strftime("%F %T")}
    rows = []
    for name, e in exp.items():
        rec = {"file": name, "variant": e.get("variant"), "source": e.get("source"),
               "expected_decision": e["expected_decision"], "expected_checks": e["expected_checks"]}
        try:
            if args.oracle:
                data = schema.validate(json.dumps(oracle_output(e["fields"]), ensure_ascii=False))
                doc, problems = schema.normalize(data)
                issues = rules.check(doc, problems)
                decision, reasons = extraction.decide(doc, issues)
                res = extraction.Result(decision, reasons, doc, issues, raw=None)
            else:
                res = extraction.process((SAMPLES / name).read_bytes())
        except images.ImageError as exc:
            rec.update(decision="(відхилено до моделі)", error=str(exc))
            rows.append(rec)
            print(f"{name}: відхилено — {exc}")
            continue
        except llm.LLMError as exc:
            rec.update(decision="(помилка)", error=f"{type(exc).__name__}: {exc.detail[:200]}")
            rows.append(rec)
            print(f"{name}: {rec['error']}")
            time.sleep(args.pause)
            continue
        fields = compare(e["fields"], res.document)
        error_rules = sorted({i.rule for i in res.issues if i.severity == "error"})
        flagged = {i.field for i in res.issues if i.severity == "error"}
        wrong = [f for f in fields if f["mark"] in ("помилка", "вигадка")]
        for f in wrong:
            f["caught"] = any(f["field"] == p or f["field"].startswith(p + ".") or p.startswith(f["field"]) for p in flagged) \
                or (bool(error_rules) and f["field"].split(".")[0] in ("items", "total", "total_without_vat", "vat")
                    and any(r.startswith("arithmetic") for r in error_rules))
        rec.update(decision=res.decision, reasons=res.reasons, rules=error_rules,
                   warnings=sorted({i.rule for i in res.issues if i.severity == "warning"}),
                   missed_checks=sorted(set(e["expected_checks"]) - set(error_rules)),
                   fields=fields, silent=[f["field"] for f in wrong if res.decision == "auto"],
                   uncaught=[f["field"] for f in wrong if not f.get("caught")],
                   image=res.image, elapsed=res.elapsed, usage=res.usage, raw=res.raw)
        rows.append(rec)
        counts = {m: sum(f["mark"] == m for f in fields) for m in ("ok", "помилка", "пропуск", "вигадка")}
        print(f"{name}: {res.decision} (очік. {e['expected_decision']}) правила={error_rules} {counts}"
              + (f" ТИХІ: {rec['silent']}" if rec["silent"] else ""))
        if not args.oracle:
            time.sleep(args.pause)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{args.label}.json").write_text(json.dumps({"config": cfg, "rows": rows}, ensure_ascii=False, indent=1),
                                               encoding="utf-8")
    print("Збережено:", RESULTS / f"{args.label}.json")


def report(args) -> None:
    runs = [json.loads((RESULTS / f"{lb}.json").read_text(encoding="utf-8")) for lb in args.labels]
    L = ["# ПР7 — перевірка вилучення (автоматичне зведення)", ""]
    for r in runs:
        c = r["config"]
        L.append(f"- **{c['label']}**{' (oracle — правильні значення замість моделі)' if c['oracle'] else ''}: модель `{c['model']}`, "
                 f"IMAGE_MAX_SIDE={c['image_max_side']}, формат {c['image_format']}, response_format={c['response_format']}, {c['started']}")
    for r in runs:
        L += ["", f"## {r['config']['label']} — за видами якості", "",
              "| Варіант | Файлів | Полів ok | Помилок | Пропусків | Вигадок | Спіймано правилами | Тихих помилок | Критичні ok | Рішення збіглося | Токени запиту (сер.) |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
        groups: dict[str, list] = {}
        for x in r["rows"]:
            groups.setdefault(x.get("variant") or "?", []).append(x)
        for variant, xs in groups.items():
            done = [x for x in xs if "fields" in x]
            fs = [f for x in done for f in x["fields"]]
            wrong = [f for f in fs if f["mark"] in ("помилка", "вигадка")]
            crit = [f for f in fs if f["field"] in CRITICAL]
            pt = [x["usage"]["prompt_tokens"] for x in done if x.get("usage")]
            L.append(f"| {variant} | {len(xs)} | {sum(f['mark'] == 'ok' for f in fs)}/{len(fs)} | {sum(f['mark'] == 'помилка' for f in fs)} "
                     f"| {sum(f['mark'] == 'пропуск' for f in fs)} | {sum(f['mark'] == 'вигадка' for f in fs)} "
                     f"| {sum(bool(f.get('caught')) for f in wrong)}/{len(wrong)} | {sum(len(x['silent']) for x in done)} "
                     f"| {sum(f['mark'] == 'ok' for f in crit)}/{len(crit)} "
                     f"| {sum(x['decision'] == x['expected_decision'] for x in xs)}/{len(xs)} "
                     f"| {sum(pt) / len(pt):.0f} |" if pt else
                     f"| {variant} | {len(xs)} | {sum(f['mark'] == 'ok' for f in fs)}/{len(fs)} | {sum(f['mark'] == 'помилка' for f in fs)} "
                     f"| {sum(f['mark'] == 'пропуск' for f in fs)} | {sum(f['mark'] == 'вигадка' for f in fs)} "
                     f"| {sum(bool(f.get('caught')) for f in wrong)}/{len(wrong)} | {sum(len(x['silent']) for x in done)} "
                     f"| {sum(f['mark'] == 'ok' for f in crit)}/{len(crit)} | {sum(x['decision'] == x['expected_decision'] for x in xs)}/{len(xs)} | — |")
        dec = {}
        for x in r["rows"]:
            dec[(x["expected_decision"], x["decision"])] = dec.get((x["expected_decision"], x["decision"]), 0) + 1
        L += ["", "Матриця рішень (очікувано → ухвалено): " + "; ".join(f"{a} → {b}: {n}" for (a, b), n in sorted(dec.items()))]
        L += ["", "| Файл | Рішення (очік.) | Правила (error) | Не спрацювали очікувані | Невірні поля (не спіймані) | Тихі | Розмір → | Час, с | Токени |",
              "|---|---|---|---|---|---|---|---|---|"]
        for x in r["rows"]:
            if "fields" not in x:
                L.append(f"| {x['file']} | {x['decision']} ({x['expected_decision']}) | {x.get('error', '')} | | | | | | |")
                continue
            wrong = [f"{f['field']}: {f['expected']} → {f['got']}" + ("" if f.get("caught") else " ✗") for f in x["fields"]
                     if f["mark"] != "ok"]
            im = x.get("image") or {}
            size = f"{im['original']['width']}×{im['original']['height']} → {im['sent']['width']}×{im['sent']['height']}" if im else "—"
            L.append(f"| {x['file']} | {x['decision']} ({x['expected_decision']}) | {', '.join(x['rules']) or '—'} "
                     f"| {', '.join(x['missed_checks']) or '—'} | {'; '.join(wrong) or '—'} | {', '.join(x['silent']) or '—'} "
                     f"| {size} | {(x.get('elapsed') or {}).get('extraction', '—')} | {(x.get('usage') or {}).get('prompt_tokens', '—')} |")
    (RESULTS / "report.md").write_text("\n".join(L), encoding="utf-8")
    print("Зведення:", RESULTS / "report.md")


def cli():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--label", required=True)
    r.add_argument("--oracle", action="store_true")
    r.add_argument("--pause", type=float, default=5.0)
    r.set_defaults(func=run)
    p = sub.add_parser("report")
    p.add_argument("labels", nargs="+")
    p.set_defaults(func=report)
    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    cli()
