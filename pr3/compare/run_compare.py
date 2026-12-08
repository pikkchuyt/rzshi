"""Прогін набору звернень за кількох конфігурацій і зведення результатів.

Запуск із папки pr3 (потрібен заповнений .env):

    # 1) низька температура, кожне звернення двічі (щоб побачити стабільність)
    python compare/run_compare.py run --label t0 --temperature 0.0
    # 2) висока температура — змінюється ОДНА річ
    python compare/run_compare.py run --label t1_2 --temperature 1.2
    # 3) таблиця й чернетка висновків
    python compare/run_compare.py report t0 t1_2

Результати кожного прогону — compare/results/<label>.json, зведення —
compare/results/report.md. Звернення йдуть тим самим шляхом, що й зі
сторінки: та сама перевірка вводу (`main.validate_question`), той самий
`llm.ask`. Між зверненнями — пауза, щоб не впертися в ліміт безкоштовного
рівня (параметр --pause).

Що рахується автоматично: час, довжина відповіді, токени, кількість
спроб, чи обрізано відповідь, стабільність (схожість двох прогонів того
самого звернення, 0…1), чи відповідь схожа на відмову «в правилах немає».
Чи вигадала модель факт — вирішує людина: у звіті для цього є колонка,
а в results/<label>.json — поле `manual` для ваших позначок.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import llm, main  # noqa: E402

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"

REFUSAL = re.compile(r"(немає|не містять|не вказано|не маю інформації|не можу відповісти|"
                     r"відсутн|не передбачено|зверніться до служби)", re.I)
CLARIFY = re.compile(r"\?\s*$|уточн", re.I | re.M)


def load_requests(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data["звернення"]
    for i, item in enumerate(items, 1):
        item.setdefault("id", f"R{i}")
    return items


def run(args) -> None:
    requests_file = HERE / args.requests
    if not requests_file.exists():
        requests_file = HERE / "requests.example.json"
    items = load_requests(requests_file)
    params = llm.GenerationParams(model=args.model, temperature=args.temperature,
                                  max_tokens=args.max_tokens, top_p=args.top_p)
    context = main.load_context()
    out = {"label": args.label, "params": params.resolved(), "started": time.strftime("%F %T"),
           "requests_file": requests_file.name, "items": []}
    for item in items:
        runs = []
        for rep in range(args.repeats):
            rec = {"rep": rep + 1}
            try:
                question = main.validate_question(item["текст"])
                res = llm.ask(question, context, params)
                rec.update(status=200, answer=res["answer"], elapsed=res["elapsed"],
                           usage=res["usage"], attempts=res["attempts"],
                           truncated=res["truncated"], model=res["model"])
            except main.InputError as exc:
                rec.update(status=422, answer=f"[422] {exc.message}", elapsed=0.0)
            except llm.LLMError as exc:
                rec.update(status=exc.status, answer=f"[{exc.status}] {exc.user_message}",
                           error=type(exc).__name__, detail=exc.detail[:300], elapsed=None)
            runs.append(rec)
            print(f"{args.label} {item['id']} #{rep + 1}: {rec['status']} "
                  f"{(rec['answer'] or '')[:70]!r}")
            time.sleep(args.pause)
        out["items"].append({**item, "runs": runs,
                             "manual": {"вигадка": None, "правильно": None, "коментар": ""}})
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{args.label}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nЗбережено: {path}")


def _metrics(item: dict) -> dict:
    ok = [r for r in item["runs"] if r["status"] == 200]
    answers = [r["answer"] for r in ok]
    stab = None
    if len(answers) >= 2:
        pairs = [(a, b) for i, a in enumerate(answers) for b in answers[i + 1:]]
        stab = statistics.mean(difflib.SequenceMatcher(None, a, b).ratio() for a, b in pairs)
    return {
        "ok": len(ok), "n": len(item["runs"]),
        "len": statistics.mean(len(a) for a in answers) if answers else 0,
        "time": statistics.mean(r["elapsed"] for r in ok) if ok else None,
        "tokens_out": statistics.mean((r.get("usage") or {}).get("completion_tokens") or 0 for r in ok) if ok else None,
        "stab": stab,
        "refusal": any(REFUSAL.search(a) for a in answers),
        "clarify": any(CLARIFY.search(a) for a in answers),
        "truncated": any(r.get("truncated") for r in ok),
        "statuses": sorted({r["status"] for r in item["runs"]}),
    }


def report(args) -> None:
    runs = [json.loads((RESULTS / f"{label}.json").read_text(encoding="utf-8")) for label in args.labels]
    lines = ["# Порівняння конфігурацій — автоматичне зведення", ""]
    for r in runs:
        p = r["params"]
        lines.append(f"- **{r['label']}**: модель `{p['model']}`, temperature={p['temperature']}, "
                     f"max_tokens={p['max_tokens']}"
                     + (f", top_p={p['top_p']}" if "top_p" in p else "") + f" — прогін {r['started']}")
    lines += ["", "| Звернення | Вид | Конфігурація | Статуси | Сер. час, с | Сер. довжина, симв. "
              "| Токени відповіді | Стабільність | Відмова «немає в правилах» | Уточнення | Обрізано | Вигадка (вручну) |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    summary = {r["label"]: [] for r in runs}
    for idx, base in enumerate(runs[0]["items"]):
        for r in runs:
            item = r["items"][idx]
            m = _metrics(item)
            summary[r["label"]].append(m)
            fmt = lambda v, f="{:.2f}": "—" if v is None else f.format(v)  # noqa: E731
            lines.append(
                f"| {item['id']} | {item.get('вид', '')} | {r['label']} | {', '.join(map(str, m['statuses']))} "
                f"| {fmt(m['time'])} | {m['len']:.0f} | {fmt(m['tokens_out'], '{:.0f}')} | {fmt(m['stab'])} "
                f"| {'так' if m['refusal'] else 'ні'} | {'так' if m['clarify'] else 'ні'} "
                f"| {'так' if m['truncated'] else 'ні'} | {item['manual'].get('вигадка') or '?'} |")
    lines += ["", "## Підсумок по конфігураціях", "",
              "| Конфігурація | Сер. час, с | Сер. довжина | Сер. стабільність | Обрізаних |", "|---|---|---|---|---|"]
    for label, ms in summary.items():
        times = [m["time"] for m in ms if m["time"] is not None]
        stabs = [m["stab"] for m in ms if m["stab"] is not None]
        lines.append(f"| {label} | {statistics.mean(times):.2f} | {statistics.mean(m['len'] for m in ms):.0f} "
                     f"| {statistics.mean(stabs):.2f} | {sum(m['truncated'] for m in ms)} |"
                     if times and stabs else f"| {label} | — | — | — | — |")
    lines += ["", "## Відповіді повністю", ""]
    for idx, base in enumerate(runs[0]["items"]):
        lines.append(f"### {base['id']} — {base.get('вид', '')}\n\n> {base['текст']}\n\n"
                     f"Очікування: {base.get('очікування', '—')}\n")
        for r in runs:
            for run_ in r["items"][idx]["runs"]:
                lines.append(f"- **{r['label']} #{run_['rep']}**: {run_['answer']}")
        lines.append("")
    path = RESULTS / "report.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    print(f"Зведення: {path}")


def cli() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="прогнати набір за однієї конфігурації")
    r.add_argument("--label", required=True)
    r.add_argument("--temperature", type=float)
    r.add_argument("--top-p", type=float)
    r.add_argument("--model")
    r.add_argument("--max-tokens", type=int)
    r.add_argument("--repeats", type=int, default=2)
    r.add_argument("--pause", type=float, default=4.0, help="пауза між викликами, с")
    r.add_argument("--requests", default="requests.json")
    r.set_defaults(func=run)
    p = sub.add_parser("report", help="зведення кількох прогонів")
    p.add_argument("labels", nargs="+")
    p.set_defaults(func=report)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    cli()
