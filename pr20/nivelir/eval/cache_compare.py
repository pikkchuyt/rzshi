"""Той самий потік запитів з кешем і без (ПР18).

    python -m eval.cache_compare --label cache-mock
    python -m eval.cache_compare --label cache-real --pause 2     # справжня модель (≈ 2 × 12 викликів)

Потік: 12 ходів, 4 різні журнали одного власника, частина — повторні
надсилання того самого (типова поведінка: перевірив, виправив параметри,
надіслав ще раз). Порівнюються виклики моделі, вартість і час.
"""

import argparse
import json
import time

from app import service, settings, storage, telemetry
from app.settings import ROOT

STREAM = ["n01", "n03", "n01", "e02", "n01", "n03", "n04", "e02", "n01", "n04", "n03", "n01"]


def run(cache: bool, pause: float) -> dict:
    s = settings.reload(_keep=True, cache_enabled=cache)
    storage.init()
    storage.cache_clear()
    cases = {c["id"]: c for c in json.load(open(ROOT / "eval" / "cases.json", encoding="utf-8"))}
    calls = cost = 0.0
    t0 = time.monotonic()
    times = []
    for i, cid in enumerate(STREAM):
        t = time.monotonic()
        out = service.run_scenario(text=cases[cid]["input"]["text"], run_id=f"cache-{cache}-{i}", owner="stream")
        times.append(time.monotonic() - t)
        p = out["provenance"]
        calls += p.attempts
        cost += p.cost_usd
        if pause and not p.cached:
            time.sleep(pause)
    return {"cache": cache, "requests": len(STREAM), "model_calls": int(calls), "cost_usd": round(cost, 6),
            "total_s": round(time.monotonic() - t0, 2), "mean_s": round(sum(times) / len(times), 3),
            "provider": s.llm_provider, "model": s.model_name}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--pause", type=float, default=0.0)
    args = ap.parse_args()
    s = settings.get()
    telemetry.setup(s.log_file, "WARNING")
    rows = [run(False, args.pause), run(True, args.pause)]
    md = [f"# Кеш: той самий потік з кешем і без «{args.label}»", "",
          "| Кеш | Запитів | Викликів моделі | Вартість, $ | Час усього, с | Середній час, с |", "|---|---|---|---|---|---|"]
    md += [f"| {'так' if r['cache'] else 'ні'} | {r['requests']} | {r['model_calls']} | {r['cost_usd']} | {r['total_s']} | "
           f"{r['mean_s']} |" for r in rows]
    out = ROOT / "eval" / "runs" / f"{args.label}.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    out.with_suffix(".md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
