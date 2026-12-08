"""Порівняння семантичного пошуку з BM25 на наборі з відомими відповідями.

Запуск із папки pr5:

    python compare/run_compare.py run --label base                 # обидва способи
    python compare/run_compare.py run --label base --only keyword  # без моделі ембедінгів
    KEYWORD_STEMMING=0 python compare/run_compare.py run --label nostem --only keyword
    CHUNK_SIZE=300 python compare/run_compare.py run --label chunk300
    EMBEDDING_QUERY_PREFIX=none EMBEDDING_PASSAGE_PREFIX=none python compare/run_compare.py run --label noprefix
    python compare/run_compare.py report base nostem ...           # → results/report.md

Скрипт будує індекси в памʼяті з поточних налаштувань (а не читає index/),
тож «одна зміна» через змінну середовища гарантовано діє і на поділ, і на
вектори. Фільтри політики доступу тут НЕ накладаються — порівнюємо сирий
пошук: так видно, що без запобіжника внутрішній документ і архів
потрапляють у видачу. Запити з полем «фільтр» проганяються двічі: без
фільтра й з ним.

Фіксується: позиція очікуваного документа (1…top_k або «—»), оцінка
першого результату, оцінка очікуваного, що стоїть вище, час (семантичний —
разом із кодуванням запиту). Зведення: hit@1, hit@3, MRR і підказка для
порога: оцінки top-1 на запитах із відповіддю проти запитів поза колекцією.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import documents, index, keyword  # noqa: E402

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"


def evaluate(hits, expected: set[str]) -> dict:
    rank = next((i for i, h in enumerate(hits, 1) if h.chunk.source in expected), None)
    above = [f"{h.chunk.source} › {h.chunk.metadata.get('heading', '')} ({h.score:.3f})"
             for h in hits[: (rank - 1 if rank else len(hits))]]
    return {
        "rank": rank,
        "top1": round(hits[0].score, 4) if hits else None,
        "top1_doc": hits[0].chunk.source if hits else None,
        "expected_score": round(hits[rank - 1].score, 4) if rank else None,
        "above": above[:3],
        "results": [(h.chunk.source, h.chunk.metadata.get("heading"), round(h.score, 4)) for h in hits],
    }


def run(args) -> None:
    os.environ.setdefault("SEARCH_MAX_PER_DOC", "0")
    index.MAX_PER_DOC = int(os.environ["SEARCH_MAX_PER_DOC"])  # позиція документа — без обмеження на документ
    data = json.loads((HERE / args.queries).read_text(encoding="utf-8"))
    chunks = documents.load_chunks()
    kw = keyword.build(chunks)
    sem = None
    emb = None
    if args.only != "keyword":
        from app import embeddings as emb
        t = time.perf_counter()
        vectors = emb.embed_passages([documents.passage_text(c) for c in chunks])
        sem = index.build(chunks, vectors, emb.MODEL_NAME, extra=emb.describe())
        print(f"Векторів: {vectors.shape} за {time.perf_counter() - t:.1f} с")
    config = {"label": args.label, "chunks": len(chunks), "chunk_size": documents.CHUNK_SIZE,
              "chunk_overlap": documents.CHUNK_OVERLAP, "stemming": keyword.STEMMING, "top_k": args.top_k,
              "embedding": emb.describe() if emb else None, "started": time.strftime("%F %T")}
    rows = []
    for q in data["запити"]:
        expected = {q["очікуваний_документ"]} - {""} | set(q.get("також_правильні", []))
        variants = [("без фільтра", None)] + ([("з фільтром", q["фільтр"])] if q.get("фільтр") else [])
        for variant, flt in variants:
            row = {"id": q["id"], "вид": q["вид"], "запит": q["запит"], "variant": variant, "filter": flt,
                   "expected": sorted(expected)}
            t = time.perf_counter()
            hits = keyword.search(kw, q["запит"], top_k=args.top_k, filters=flt)
            row["keyword"] = {**evaluate(hits, expected), "ms": round((time.perf_counter() - t) * 1000, 2)}
            if sem is not None:
                t = time.perf_counter()
                vec = emb.embed_query(q["запит"])
                hits = index.search(sem, vec, top_k=args.top_k, filters=flt, threshold=None)
                row["semantic"] = {**evaluate(hits, expected), "ms": round((time.perf_counter() - t) * 1000, 2)}
            rows.append(row)
            r = lambda m: (row.get(m) or {}).get("rank")  # noqa: E731
            print(f"{q['id']:>4} {variant:<11} kw={r('keyword')} sem={r('semantic')}  {q['запит'][:50]}")
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{args.label}.json").write_text(json.dumps({"config": config, "rows": rows}, ensure_ascii=False,
                                                           indent=2), encoding="utf-8")
    print("Збережено:", RESULTS / f"{args.label}.json")


def summarize(rows, method):
    scored = [r for r in rows if r.get(method) and r["expected"] and r["variant"] == "без фільтра"]
    if not scored:
        return None
    ranks = [r[method]["rank"] for r in scored]
    ok_top1 = [r[method]["top1"] for r in scored if r[method]["rank"] == 1]
    out_of = [r[method]["top1"] for r in rows if r.get(method) and not r["expected"]]
    return {
        "n": len(scored),
        "hit1": sum(1 for x in ranks if x == 1), "hit3": sum(1 for x in ranks if x and x <= 3),
        "mrr": statistics.mean(1 / x if x else 0 for x in ranks),
        "min_ok_top1": min(ok_top1) if ok_top1 else None,
        "out_top1": [x for x in out_of if x is not None],
        "ms": statistics.mean(r[method]["ms"] for r in scored),
    }


def report(args) -> None:
    runs = [json.loads((RESULTS / f"{label}.json").read_text(encoding="utf-8")) for label in args.labels]
    L = ["# ПР5 — семантичний пошук проти BM25 (автоматичне зведення)", ""]
    for run_ in runs:
        c = run_["config"]
        e = c.get("embedding") or {}
        L.append(f"- **{c['label']}**: фрагментів {c['chunks']} (розмір {c['chunk_size']}, перекриття {c['chunk_overlap']}), "
                 f"стемінг {'так' if c['stemming'] else 'ні'}, модель {e.get('model', '—')}, "
                 f"префікси {e.get('query_prefix', '—')!r}/{e.get('passage_prefix', '—')!r}, top_k={c['top_k']}")
    L += ["", "## Підсумок", "", "| Прогін | Спосіб | hit@1 | hit@3 | MRR | Мін. top-1 серед влучань | top-1 поза колекцією | Сер. час, мс |",
          "|---|---|---|---|---|---|---|---|"]
    for run_ in runs:
        for method in ("semantic", "keyword"):
            s = summarize(run_["rows"], method)
            if s:
                L.append(f"| {run_['config']['label']} | {method} | {s['hit1']}/{s['n']} | {s['hit3']}/{s['n']} | {s['mrr']:.2f} "
                         f"| {s['min_ok_top1'] if s['min_ok_top1'] is not None else '—'} "
                         f"| {', '.join(str(x) for x in s['out_top1']) or '—'} | {s['ms']:.1f} |")
    for run_ in runs:
        L += ["", f"## Прогін {run_['config']['label']}", "",
              "| ID | Вид | Варіант | Спосіб | Позиція | top-1 (док.) | Оцінка очік. | Вище за очікуваний | мс |",
              "|---|---|---|---|---|---|---|---|---|"]
        for r in run_["rows"]:
            for method in ("semantic", "keyword"):
                m = r.get(method)
                if not m:
                    continue
                L.append(f"| {r['id']} | {r['вид']} | {r['variant']} | {method} | {m['rank'] or '—'} "
                         f"| {m['top1'] if m['top1'] is not None else '—'} ({m['top1_doc'] or '—'}) "
                         f"| {m['expected_score'] if m['expected_score'] is not None else '—'} "
                         f"| {'; '.join(m['above']) or '—'} | {m['ms']} |")
    (RESULTS / "report.md").write_text("\n".join(L), encoding="utf-8")
    print("Зведення:", RESULTS / "report.md")


def cli():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--label", required=True)
    r.add_argument("--only", choices=["keyword", "semantic", "both"], default="both")
    r.add_argument("--top-k", type=int, default=5)
    r.add_argument("--queries", default="queries.json")
    r.set_defaults(func=run)
    p = sub.add_parser("report")
    p.add_argument("labels", nargs="+")
    p.set_defaults(func=report)
    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    cli()
