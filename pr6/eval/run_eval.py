"""Перевірка RAG-помічника на наборі питань із відомими відповідями.

Запуск із папки pr6 (потрібен .env з ключем LLM і модель ембедінгів):

    python eval/run_eval.py run --label base
    RAG_CONTEXT_CHUNKS=2 python eval/run_eval.py run --label ctx2      # одна зміна
    python eval/run_eval.py report base ctx2                           # → eval/results/report.md

Індекс будується в памʼяті з поточних налаштувань (а не читається з
index/), тож зміна через змінну середовища гарантовано діє. Питання
йдуть через той самий `rag.answer`, що й зі сторінки (з усіма
запобіжниками); зберігається контекст, який бачила модель.

Автоматично: чи очікуваний документ у КОНТЕКСТІ і на якій позиції; що ще
туди потрапило (архів, внутрішнє); чи «знайдено» збігається з очікуваним;
чи числа з очікуваної відповіді є у відповіді (підказка правильності);
попередня класифікація невдачі: немає документа в контексті → помилка
пошуку, є → помилка генерації. Правильність і ґрунтованість остаточно
позначаєте вручну в results/<label>.json → manual.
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

from app import documents, embeddings, index, keyword, llm, rag, retrieval  # noqa: E402

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
NUM = re.compile(r"\d[\d\s]*\d|\d")


def nums(text):
    return {re.sub(r"\s", "", n) for n in NUM.findall(text or "")}


def run(args) -> None:
    data = json.loads((HERE / args.questions).read_text(encoding="utf-8"))
    chunks = documents.load_chunks()
    vecs = embeddings.embed_passages([documents.passage_text(c) for c in chunks])
    idx = index.build(chunks, vecs, embeddings.MODEL_NAME, extra=embeddings.describe())
    kw = keyword.build(idx.chunks)
    cfg = {"label": args.label, "llm": llm.MODEL, "embedding": embeddings.MODEL_NAME,
           "context_chunks": retrieval.CONTEXT_CHUNKS, "budget": retrieval.CONTEXT_BUDGET,
           "retrieval": retrieval.RETRIEVAL_MODE, "order": retrieval.ORDER,
           "threshold": index.SIMILARITY_THRESHOLD, "started": time.strftime("%F %T")}
    rows = []
    for q in data["питання"]:
        row = {k: q.get(k) for k in ("id", "вид", "питання", "очікувані_документи", "очікувана_відповідь",
                                     "очікується_відповідь", "фільтр")}
        try:
            a = rag.answer(q["питання"], idx, kw, filters=q.get("фільтр"))
        except llm.LLMError as exc:
            row.update(error=f"{type(exc).__name__}: {exc.detail[:200]}")
            rows.append(row)
            print(q["id"], "ПОМИЛКА", row["error"])
            time.sleep(args.pause)
            continue
        ctx_docs = [h.chunk.source for h in a.retrieved]
        exp = set(q["очікувані_документи"])
        pos = next((i for i, d in enumerate(ctx_docs, 1) if d in exp), None)
        exp_nums = nums(q["очікувана_відповідь"]) if q["очікується_відповідь"] else set()
        row.update(
            answer=a.text, found=a.found, coverage=a.coverage, model_called=a.usage is not None,
            context_docs=ctx_docs, expected_in_context=all(d in ctx_docs for d in exp) if exp else None,
            expected_pos=pos,
            leaks=[d for d, h in zip(ctx_docs, a.retrieved) if h.chunk.metadata.get("audience") != "клієнти"],
            archive_in_context=[d for d, h in zip(ctx_docs, a.retrieved) if h.chunk.metadata.get("status") == "архів"],
            cited=[(s.ref, s.chunk.source, s.chunk.metadata.get("heading")) for s in a.sources],
            refusal_ok=(a.found == q["очікується_відповідь"]),
            expected_numbers_found=sorted(exp_nums & nums(a.text)), expected_numbers=sorted(exp_nums),
            checks=a.checks, notes=a.notes, usage=a.usage, elapsed=a.elapsed, context=a.context,
            manual={"правильно": None, "ґрунтовано": None, "посилання_вірні": None, "тип_помилки": None, "коментар": ""},
        )
        # попередня класифікація
        fail = []
        if not row["refusal_ok"]:
            fail.append("відповів, де мав відмовити" if a.found else "відмовив, де мав відповісти")
        if q["очікується_відповідь"] and exp_nums and not row["expected_numbers_found"]:
            fail.append("немає очікуваних чисел у відповіді")
        if fail:
            row["auto_fail"] = fail
            row["auto_stage"] = ("пошук" if (exp and not row["expected_in_context"]) or row["leaks"] else "генерація")
        rows.append(row)
        print(f"{q['id']:>4} found={a.found!s:5} ctx={'✓' if row['expected_in_context'] else '—' if not exp else '✗'} "
              f"{', '.join(fail) or 'ок'} | {a.text[:70]!r}")
        time.sleep(args.pause)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{args.label}.json").write_text(json.dumps({"config": cfg, "rows": rows}, ensure_ascii=False, indent=2),
                                               encoding="utf-8")
    print("Збережено:", RESULTS / f"{args.label}.json")


def report(args) -> None:
    runs = [json.loads((RESULTS / f"{lb}.json").read_text(encoding="utf-8")) for lb in args.labels]
    L = ["# ПР6 — перевірка RAG (автоматичне зведення)", ""]
    for r in runs:
        c = r["config"]
        L.append(f"- **{c['label']}**: LLM `{c['llm']}`, ембедінги `{c['embedding']}`, фрагментів у контексті {c['context_chunks']}, "
                 f"бюджет {c['budget']}, пошук {c['retrieval']}, порядок {c['order']}, поріг {c['threshold']}, {c['started']}")
    L += ["", "## Підсумок", "",
          "| Прогін | Очік. документ у контексті | Відмова/відповідь правильно | Очікувані числа у відповіді | Витоки в контексті | Архів у контексті | Невдачі: пошук / генерація | Токени запиту (сер.) | Пошук, мс | Генерація, с |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for r in runs:
        rows = [x for x in r["rows"] if "error" not in x]
        with_exp = [x for x in rows if x["очікувані_документи"]]
        num_q = [x for x in rows if x["expected_numbers"]]
        fails = [x for x in rows if x.get("auto_fail")]
        pt = [x["usage"]["prompt_tokens"] for x in rows if x["usage"]]
        gen = [x["elapsed"].get("generation") for x in rows if x["elapsed"].get("generation") is not None]
        L.append(f"| {r['config']['label']} | {sum(bool(x['expected_in_context']) for x in with_exp)}/{len(with_exp)} "
                 f"| {sum(x['refusal_ok'] for x in rows)}/{len(rows)} "
                 f"| {sum(bool(x['expected_numbers_found']) for x in num_q)}/{len(num_q)} "
                 f"| {sum(bool(x['leaks']) for x in rows)} | {sum(bool(x['archive_in_context']) for x in rows)} "
                 f"| {sum(x['auto_stage'] == 'пошук' for x in fails)} / {sum(x['auto_stage'] == 'генерація' for x in fails)} "
                 f"| {statistics.mean(pt):.0f} | {statistics.mean(x['elapsed']['retrieval'] for x in rows) * 1000:.0f} "
                 f"| {statistics.mean(gen):.2f} |" if pt and gen else f"| {r['config']['label']} | … |")
    for r in runs:
        L += ["", f"## {r['config']['label']} — по питаннях", "",
              "| ID | Вид | Очік. відповідь? | found / coverage | Очік. док. у контексті (поз.) | Контекст | Процитовано | Авто-невдача | Етап | Відповідь |",
              "|---|---|---|---|---|---|---|---|---|---|"]
        for x in r["rows"]:
            if "error" in x:
                L.append(f"| {x['id']} | {x['вид']} | | помилка | | | | {x['error']} | | |")
                continue
            ctx = "; ".join(f"{i}. {d}" for i, d in enumerate(x["context_docs"], 1)) or "—"
            if not x["model_called"]:
                ctx += " (модель не викликалась)"
            L.append(f"| {x['id']} | {x['вид']} | {'так' if x['очікується_відповідь'] else 'ні'} | {x['found']} / {x['coverage']} "
                     f"| {('так' if x['expected_in_context'] else 'ні') if x['expected_in_context'] is not None else '—'} ({x['expected_pos'] or '—'}) "
                     f"| {ctx} | {', '.join(f'[{c[0]}] {c[1]}' for c in x['cited']) or '—'} "
                     f"| {'; '.join(x.get('auto_fail', [])) or '—'} | {x.get('auto_stage', '—')} | {x['answer'].replace('|', '/')[:220]} |")
    (RESULTS / "report.md").write_text("\n".join(L), encoding="utf-8")
    print("Зведення:", RESULTS / "report.md")


def cli():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--label", required=True)
    r.add_argument("--pause", type=float, default=4.0)
    r.add_argument("--questions", default="questions.json")
    r.set_defaults(func=run)
    p = sub.add_parser("report")
    p.add_argument("labels", nargs="+")
    p.set_defaults(func=report)
    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    cli()
