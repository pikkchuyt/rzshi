"""Таблиця вимірювань для docs/measurements.md з файлу прогону.

    python -m eval.measurements eval/runs/pr15-v1-flash-lite.json [--first 10]

Для кожного виклику моделі: приклад, компонент (розбір / фото), розмір входу,
повний час спроби, час до першого фрагмента, токени, вартість. Унизу — p50,
p90, max за компонентами (основа таймаутів, docs/reliability.md).
"""

import argparse
import json
from pathlib import Path

from app.settings import ROOT


def pct(v, q):
    v = sorted(v)
    return round(v[min(len(v) - 1, int(q * len(v)))], 2) if v else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--first", type=int, default=10)
    args = ap.parse_args()
    data = json.loads(Path(args.run).read_text(encoding="utf-8"))
    cases = {c["id"]: c for c in json.loads((ROOT / data["meta"]["cases_file"]).read_text(encoding="utf-8"))}
    rows, by = [], {}
    for r in data["results"]:
        inp = cases[r["id"]]["input"]
        size = f"фото {Path(inp['image']).name}" if inp.get("image") else f"{len(inp.get('text') or '')} симв."
        for a in r["attempts"]:
            for c in a.get("model_calls", []):
                if c.get("status") != "ok":
                    continue
                by.setdefault(c["component"], {"d": [], "f": [], "in": [], "out": [], "cost": []})
                b = by[c["component"]]
                b["d"].append(c["duration_s"] or 0)
                if c.get("first_token_s"):
                    b["f"].append(c["first_token_s"])
                b["in"].append(c.get("tokens_in") or 0)
                b["out"].append(c.get("tokens_out") or 0)
                b["cost"].append(c.get("cost_usd") or 0)
                rows.append(f"| {r['id']} | {'фото' if c['component'] == 'ocr' else 'розбір'} | {size} | {c['duration_s']} | "
                            f"{c.get('first_token_s')} | {c.get('tokens_in')} / {c.get('tokens_out')} | {c.get('cost_usd')} |")
    m = data["meta"]
    out = [f"Прогін «{m['label']}», {m['date'][:10]}, модель {m['model']}, шаблон {m['prompts']['parse']}.", "",
           "| Приклад | Виклик | Вхід | Повний час, с | Перший фрагмент, с | Токени вх. / вих. | Вартість, $ |",
           "|---|---|---|---|---|---|---|"] + rows[: args.first] + ["",
           "| Компонент | Викликів | Повний час p50 / p90 / max, с | Перший фрагмент p50 / p90, с | Токени вх. (сер.) | Токени вих. (сер.) | Вартість сер., $ |",
           "|---|---|---|---|---|---|---|"]
    for comp, b in by.items():
        n = len(b["d"])
        out.append(f"| {comp} | {n} | {pct(b['d'], .5)} / {pct(b['d'], .9)} / {max(b['d'])} | {pct(b['f'], .5)} / "
                   f"{pct(b['f'], .9)} | {round(sum(b['in']) / n)} | {round(sum(b['out']) / n)} | "
                   f"{round(sum(b['cost']) / n, 6)} |")
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
