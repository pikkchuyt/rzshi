"""Аналіз журналу (розширений скрипт ПР11).

    python -m eval.analyze logs/app.jsonl
    python -m eval.analyze logs/app.jsonl --runs eval-20261203   # лише ходи з таким префіксом run_id
    python -m eval.analyze logs/app.jsonl --md docs/_analysis.md

Звіт:

* тривалість за етапами (`ocr`, `llm` — кожна спроба; сценарій — `scenario.done`
  не має тривалості, тому береться `llm.request`/HTTP): p50, p90, max;
* збої за видом і компонентом; частка спроб, що закінчились повтором, і чим
  закінчився повтор (ефект повторів);
* кеш: влучання / промахи / обхід і зекономлена вартість (за середньою
  вартістю промаху);
* запасні сходинки (`llm.fallback`, `parse.rules_fallback`), запобіжник;
* витрати за днем UTC;
* невалідні відповіді моделі (`parse.invalid`) і чи врятував повтор.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter, defaultdict


def pct(values: list[float], q: float):
    if not values:
        return None
    values = sorted(values)
    return round(values[min(len(values) - 1, int(q * len(values)))], 3)


def load(path: str, prefix: str | None) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if prefix and not str(rec.get("run_id") or "").startswith(prefix) and rec.get("event") != "http.request":
                continue
            rows.append(rec)
    return rows


def analyze(rows: list[dict]) -> dict:
    attempts = [r for r in rows if r["event"] == "llm.attempt"]
    requests = [r for r in rows if r["event"] == "llm.request"]
    by_comp = defaultdict(list)
    for a in attempts:
        if a.get("status") == "ok":
            by_comp[a.get("component", "llm")].append(a.get("duration_s") or 0)
    durations = {c: {"n": len(v), "p50": pct(v, .5), "p90": pct(v, .9), "max": max(v)} for c, v in by_comp.items()}
    first = [a["first_token_s"] for a in attempts if a.get("first_token_s")]
    req_d = [r["duration_s"] for r in requests if r.get("status") == "ok" and not r.get("cached")]

    failures = Counter((a.get("component"), a.get("kind")) for a in attempts if a.get("status") == "error")
    retried = [a for a in attempts if a.get("will_retry")]
    # ефект повторів: запити, де була невдала спроба, і чим вони закінчились
    by_req = defaultdict(list)
    for a in attempts:
        by_req[(a.get("run_id"), a.get("component"))].append(a)
    with_retry = [v for v in by_req.values() if any(x.get("will_retry") for x in v)]
    saved_by_retry = sum(1 for v in with_retry if v[-1].get("status") == "ok")

    hits = [r for r in rows if r["event"] == "cache.hit"]
    misses = [r for r in rows if r["event"] == "cache.miss"]
    bypass = [r for r in rows if r["event"] == "cache.bypass"]
    miss_costs = [r.get("cost_usd") or 0 for r in requests if r.get("status") == "ok" and not r.get("cached")]
    avg_cost = statistics.mean(miss_costs) if miss_costs else 0.0

    days = defaultdict(float)
    for a in attempts:
        days[a["ts"][:10]] += a.get("cost_usd") or 0.0

    invalid = [r for r in rows if r["event"] == "parse.invalid"]
    invalid_first = {r.get("run_id") for r in invalid if r.get("attempt") == 1}
    valid_after = {r.get("run_id") for r in rows if r["event"] == "parse.valid" and r.get("attempt") == 2}
    return {
        "attempts": len(attempts), "requests": len(requests),
        "duration_by_component": durations,
        "first_token": {"n": len(first), "p50": pct(first, .5), "p90": pct(first, .9)},
        "request_duration": {"n": len(req_d), "p50": pct(req_d, .5), "p90": pct(req_d, .9)},
        "failures": {f"{c}:{k}": n for (c, k), n in failures.most_common()},
        "retries": {"attempts_with_retry": len(retried), "requests_with_retry": len(with_retry),
                    "saved_by_retry": saved_by_retry},
        "cache": {"hit": len(hits), "miss": len(misses), "bypass": len(bypass),
                  "hit_rate": round(len(hits) / (len(hits) + len(misses)), 3) if hits or misses else None,
                  "saved_usd_est": round(len(hits) * avg_cost, 6)},
        "fallback": {"model": sum(1 for r in rows if r["event"] == "llm.fallback"),
                     "rules": sum(1 for r in rows if r["event"] == "parse.rules_fallback")},
        "breaker": Counter(r["event"] for r in rows if r["event"].startswith("breaker.")),
        "invalid_output": {"invalid_first": len(invalid_first), "fixed_by_retry": len(invalid_first & valid_after)},
        "cost_by_day": {d: round(v, 6) for d, v in sorted(days.items())},
        "budget_events": Counter(r["event"] for r in rows if r["event"].startswith("budget.")),
    }


def to_md(a: dict) -> str:
    lines = ["| Показник | Значення |", "|---|---|"]
    for comp, d in a["duration_by_component"].items():
        lines.append(f"| тривалість спроби `{comp}`, с (n={d['n']}) | p50 {d['p50']} · p90 {d['p90']} · max {d['max']} |")
    lines.append(f"| перший фрагмент, с | p50 {a['first_token']['p50']} · p90 {a['first_token']['p90']} |")
    lines.append(f"| виклик шлюзу без кешу, с | p50 {a['request_duration']['p50']} · p90 {a['request_duration']['p90']} |")
    lines.append(f"| збої за видом | {a['failures'] or '—'} |")
    r = a["retries"]
    lines.append(f"| повтори | запитів із повтором {r['requests_with_retry']}, врятовано повтором {r['saved_by_retry']} |")
    c = a["cache"]
    lines.append(f"| кеш | влучань {c['hit']}, промахів {c['miss']}, обхід {c['bypass']}, частка {c['hit_rate']}, "
                 f"зекономлено ≈ {c['saved_usd_est']} $ |")
    lines.append(f"| запасні сходинки | модель {a['fallback']['model']}, правила {a['fallback']['rules']} |")
    lines.append(f"| невалідні відповіді | з першої спроби {a['invalid_output']['invalid_first']}, виправлено повтором "
                 f"{a['invalid_output']['fixed_by_retry']} |")
    lines.append(f"| витрати за днями, $ | {a['cost_by_day']} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--runs", default=None, help="префікс run_id")
    ap.add_argument("--md", default=None)
    args = ap.parse_args()
    result = analyze(load(args.log, args.runs))
    print(json.dumps(result, ensure_ascii=False, indent=1, default=dict))
    md = to_md(result)
    print(md)
    if args.md:
        with open(args.md, "w", encoding="utf-8") as f:
            f.write(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
