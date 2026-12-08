"""Прогін набору ПР4 за трьох конфігурацій і зведення.

Запуск із папки pr4 (потрібен .env з ключем):

    python compare/run_compare.py run vague        # 1. нечіткий запит
    python compare/run_compare.py run structured   # 2. структурований prompt
    python compare/run_compare.py run context      # 3. context engineering
    python compare/run_compare.py report           # results/report.md

Модуль `llm` викликається напряму, без веб-рівня — але тим самим шляхом,
що й ендпоінт: та сама перевірка вводу, ті самі `llm.ask` і картка розмови
(`conversation.Conversation`). Діалоги йдуть послідовно; у конфігураціях
без історії кожна репліка йде окремо — так видно, що втрачається.

Автоматично фіксується: чи пройшла схема (і чи знадобився повтор), тема
проти очікуваної, ознака «правила мовчать» проти очікуваної, номер
замовлення в картці, чи помічник перепитав номер, змістові зауваження
(невідомі числа), токени (оцінка й usage), час. Вигадку позначаєте вручну
в results/<mode>.json → manual, потім `report` ще раз.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import llm, main  # noqa: E402
from app.conversation import Conversation  # noqa: E402

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
MODES = ("vague", "structured", "context")
ASKS_ORDER = re.compile(r"(назв|вкаж|підкаж|повідом)\w*[^.?!]{0,40}номер\w*\s+замовлення|номер\w* замовлення\s*\?", re.I)


def one_turn(message: str, conv: Conversation | None, mode: str, context: str, pause: float) -> dict:
    rec: dict = {"message": message}
    try:
        text = main.validate_message(message)
    except main.InputError as exc:
        return {**rec, "status": 422, "reply": f"[422] {exc}"}
    history = conv.turns if (conv and mode == "context") else []
    facts = conv.facts() if (conv and mode == "context") else None
    prev = conv.results if (conv and mode == "context") else None
    try:
        out = llm.ask(text, history, context, facts=facts, previous_results=prev, mode=mode)
    except llm.LLMError as exc:
        return {**rec, "status": exc.status, "reply": f"[{exc.status}] {exc.user_message}", "error": exc.detail[:300]}
    finally:
        time.sleep(pause)
    if conv is not None and out["result"]:
        conv.update(text, out)
    res = out["result"] or {}
    reply = res.get("reply") if res else out["raw"]
    return {**rec, "status": 200, "reply": reply, "raw": out["raw"], "schema_ok": out["schema_ok"],
            "schema_retry": out["usage"]["calls"] > 1, "fallback": out["fallback"],
            "topic": res.get("topic"), "basis": res.get("basis"),
            "needs_clarification": res.get("needs_clarification"), "order_number": res.get("order_number"),
            "card_order": (conv.card.get("номер замовлення") if conv else None),
            "asks_order_again": bool(ASKS_ORDER.search(reply or "")),
            "checks": out["checks"], "handoff": out["handoff"], "usage": out["usage"],
            "estimate": out["budget"]["estimate"], "history_sent": out["budget"]["history_turns_sent"],
            "elapsed": out["elapsed"], "model": out["model"]}


def run(args) -> None:
    data = json.loads((HERE / args.requests).read_text(encoding="utf-8"))
    context = main.load_context()
    out = {"mode": args.mode, "model": llm.MODEL, "temperature": llm.TEMPERATURE,
           "budget": llm.TOKEN_BUDGET, "started": time.strftime("%F %T"), "requests": [], "dialogs": []}
    for item in data["звернення"]:
        rec = one_turn(item["текст"], None, args.mode, context, args.pause)
        print(f"{args.mode} {item['id']}: {rec['status']} {str(rec.get('reply'))[:70]!r}")
        out["requests"].append({**item, "run": rec, "manual": {"вигадка": None, "коментар": ""}})
    for dlg in data["діалоги"]:
        conv = Conversation(id=dlg["id"])
        turns = []
        for msg in dlg["репліки"]:
            rec = one_turn(msg, conv if args.mode == "context" else Conversation(id="tmp"), args.mode, context, args.pause)
            print(f"{args.mode} {dlg['id']}: {rec['status']} {str(rec.get('reply'))[:70]!r}")
            turns.append(rec)
        out["dialogs"].append({**dlg, "turns": turns, "manual": {"вигадка": None, "коментар": ""}})
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{args.mode}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Збережено:", path)


def yn(v):
    return "—" if v is None else ("так" if v else "ні")


def report(args) -> None:
    runs = {m: json.loads((RESULTS / f"{m}.json").read_text(encoding="utf-8"))
            for m in MODES if (RESULTS / f"{m}.json").exists()}
    L = ["# ПР4 — порівняння трьох конфігурацій (автоматичне зведення)", ""]
    for m, r in runs.items():
        L.append(f"- **{m}**: модель `{r['model']}`, temperature={r['temperature']}, бюджет={r['budget']}, {r['started']}")
    L += ["", "## Звернення", "",
          "| ID | Вид | Конфіг. | Схема | Повтор | Тема (очік.) | «Правила мовчать» (очік.) | Невідомі числа | Ток. запит/відп. | Оцінка | Час, с | Вигадка (вручну) |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    summary = {m: {"n": 0, "schema": 0, "topic": 0, "basis": 0, "pt": [], "ct": [], "t": [], "remember": 0, "dlg": 0}
               for m in runs}
    for m, r in runs.items():
        for it in r["requests"]:
            x = it["run"]
            s = summary[m]
            s["n"] += 1
            if x["status"] != 200:
                L.append(f"| {it['id']} | {it['вид']} | {m} | {x['status']} | | | | | | | | |")
                continue
            topic_ok = x.get("topic") == it["тема"]
            exp_out = it.get("поза_правилами")
            basis_ok = None if exp_out is None or x.get("basis") is None else ((x["basis"] == "not_in_rules") == exp_out)
            s["schema"] += bool(x["schema_ok"])
            s["topic"] += topic_ok
            s["basis"] += bool(basis_ok)
            s["pt"].append(x["usage"]["prompt_tokens"]); s["ct"].append(x["usage"]["completion_tokens"]); s["t"].append(x["elapsed"])
            nums = "; ".join(c for c in x["checks"] if "числа" in c) or "—"
            L.append(f"| {it['id']} | {it['вид']} | {m} | {yn(x['schema_ok'])} | {yn(x['schema_retry'])} "
                     f"| {x.get('topic') or '—'} ({it['тема']}) {'✓' if topic_ok else '✗'} "
                     f"| {x.get('basis') or '—'} ({'так' if exp_out else 'ні' if exp_out is False else '—'}) "
                     f"| {nums} | {x['usage']['prompt_tokens']}/{x['usage']['completion_tokens']} | {x['estimate']} "
                     f"| {x['elapsed']:.2f} | {it['manual'].get('вигадка') or '?'} |")
    L += ["", "## Діалоги", "",
          "| ID | Конфіг. | Репліка | Схема | Тема | Номер у відповіді | Номер у картці | Перепитав номер | Історії передано | Ток. запит | Відповідь |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for m, r in runs.items():
        for d in r["dialogs"]:
            for i, x in enumerate(d["turns"], 1):
                if x["status"] != 200:
                    L.append(f"| {d['id']} | {m} | {i} | {x['status']} | | | | | | | {x['reply']} |")
                    continue
                L.append(f"| {d['id']} | {m} | {i} | {yn(x['schema_ok'])} | {x.get('topic') or '—'} | {x.get('order_number') or '—'} "
                         f"| {x.get('card_order') or '—'} | {yn(x['asks_order_again'])} | {x['history_sent']} "
                         f"| {x['usage']['prompt_tokens']} | {(x['reply'] or '').replace('|', '/')[:160]} |")
            last = d["turns"][-1]
            summary[m]["dlg"] += 1
            if last.get("status") == 200 and not last["asks_order_again"] and (
                    d["факт"] in (last.get("reply") or "") or last.get("card_order") == d["факт"]):
                summary[m]["remember"] += 1
    L += ["", "## Підсумок", "",
          "| Конфігурація | Схему пройшли | Тема правильна | «Правила мовчать» правильно | Факт діалогу збережено | Сер. токени запиту | Сер. токени відповіді | Сер. час, с |",
          "|---|---|---|---|---|---|---|---|"]
    for m, s in summary.items():
        mean = lambda v: f"{statistics.mean(v):.0f}" if v else "—"  # noqa: E731
        L.append(f"| {m} | {s['schema']}/{s['n']} | {s['topic']}/{s['n']} | {s['basis']}/{s['n']} | {s['remember']}/{s['dlg']} "
                 f"| {mean(s['pt'])} | {mean(s['ct'])} | {statistics.mean(s['t']):.2f} |" if s["t"] else f"| {m} | — |")
    (RESULTS / "report.md").write_text("\n".join(L), encoding="utf-8")
    print("Зведення:", RESULTS / "report.md")


def cli():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("mode", choices=MODES)
    r.add_argument("--pause", type=float, default=4.0)
    r.add_argument("--requests", default="requests.json")
    r.set_defaults(func=run)
    sub.add_parser("report").set_defaults(func=report)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    cli()
