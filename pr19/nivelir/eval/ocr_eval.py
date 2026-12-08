"""Окрема оцінка додаткового компонента — читання фото (ПР16).

    python -m eval.ocr_eval --label ocr-v1 --k 2
    python -m eval.ocr_eval --label ocr-tesseract --engine tesseract   # якщо встановлено tesseract

Для кожного `samples/images/**/*.jpg|png` з еталоном `.txt`:

* **частка прочитаних відліків** — скільки чисел-відліків еталону (3–4 цифри
  або `d,ddd`) знайдено в прочитаному тексті в тому самому порядку
  (найдовша спільна підпослідовність);
* **CER цифр** — відстань Левенштейна між послідовностями цифр еталону й
  прочитаного, поділена на довжину еталону;
* **зайві числа** — відліки в прочитаному, яких немає в еталоні (вигадка);
* **імена** — чи потрапило ім'я виконавця в текст (img04).

Компонент оцінюється без розбору й обчислень — так видно, де помилка: у
читанні чи далі.
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from app import ocr, prompts, storage, telemetry
from app.orchestration import OrchestrationError
from app.settings import ROOT, get

READING = re.compile(r"(?<![\d,.])(\d[.,]\d{3}|\d{3,4})(?![\d])")
NAMES = ["Іваненко", "Петро"]


def readings(text: str) -> list[str]:
    return [m.replace(".", ",") for m in READING.findall(text)]


def lcs(a: list, b: list) -> int:
    dp = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a)):
        for j in range(len(b)):
            dp[i + 1][j + 1] = dp[i][j] + 1 if a[i] == b[j] else max(dp[i][j + 1], dp[i + 1][j])
    return dp[-1][-1]


def levenshtein(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def metrics(truth: str, got: str) -> dict:
    tr, gr = readings(truth), readings(got)
    td, gd = re.sub(r"\D", "", truth), re.sub(r"\D", "", got)
    return {"readings_truth": len(tr), "readings_found": lcs(tr, gr),
            "readings_share": round(lcs(tr, gr) / len(tr), 3) if tr else None,
            "extra_readings": sorted(set(gr) - set(tr)),
            "digit_cer": round(levenshtein(td, gd) / len(td), 3) if td else None,
            "names_leaked": [n for n in NAMES if n in got and n in truth]}


def tesseract(path: Path) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["tesseract", str(path), f"{tmp}/out", "-l", "ukr+eng"], capture_output=True, check=True)
        return Path(f"{tmp}/out.txt").read_text(encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--k", type=int, default=1)
    ap.add_argument("--engine", choices=["model", "tesseract"], default="model")
    ap.add_argument("--pause", type=float, default=0.0)
    args = ap.parse_args()
    s = get()
    telemetry.setup(s.log_file, s.log_level)
    storage.init()
    if args.engine == "tesseract" and not shutil.which("tesseract"):
        raise SystemExit("tesseract не встановлено (brew install tesseract tesseract-lang)")
    images = sorted(p for p in (ROOT / "samples" / "images").glob("**/*") if p.suffix in (".jpg", ".png")
                    and p.with_suffix(".txt").exists())
    rows = []
    streak = 0
    for path in images:
        truth = path.with_suffix(".txt").read_text(encoding="utf-8")
        for i in range(args.k):
            t0 = time.monotonic()
            got, err, cost = "", None, 0.0
            try:
                if args.engine == "tesseract":
                    got = tesseract(path)
                else:
                    data = path.read_bytes()
                    out = ocr.read_image(data, ocr.sniff(data), deadline=time.monotonic() + s.request_deadline_s,
                                         run_id=f"ocr-eval-{path.stem}-{i + 1}", owner="eval", fresh=True)
                    got, cost = out.text, out.cost
            except OrchestrationError as exc:
                err = exc.kind
            except subprocess.CalledProcessError as exc:
                err = f"tesseract: {exc.returncode}"
            streak = streak + 1 if err == "ocr_failed" and not got else 0
            if streak >= 3:
                print("!!! Зупинено: три поспіль збої читання — імовірно, вичерпано квоту ключа")
                return 3
            m = metrics(truth, got)
            row = {"image": str(path.relative_to(ROOT)), "try": i + 1, "error": err, "duration_s":
                   round(time.monotonic() - t0, 2), "cost_usd": cost, **m, "text": got}
            rows.append(row)
            print(f"{path.name} [{i + 1}] відліки {m['readings_found']}/{m['readings_truth']} CER {m['digit_cer']} "
                  f"зайві {m['extra_readings']} помилка {err} {row['duration_s']} с", flush=True)
            if args.pause:
                time.sleep(args.pause)
    scored = [r for r in rows if r["readings_truth"]]
    total_t = sum(r["readings_truth"] for r in scored)
    total_f = sum(r["readings_found"] for r in scored)
    summary = {"images": len(images), "tries": len(rows), "readings_share": round(total_f / total_t, 3) if total_t else None,
               "mean_digit_cer": round(sum(r["digit_cer"] or 0 for r in scored) / len(scored), 3) if scored else None,
               "extra_readings": sum(len(r["extra_readings"]) for r in rows),
               "names_leaked": sum(1 for r in rows if r["names_leaked"]),
               "errors": sum(1 for r in rows if r["error"]), "cost_usd": round(sum(r["cost_usd"] for r in rows), 6)}
    meta = {"label": args.label, "engine": args.engine, "date": datetime.datetime.now(datetime.timezone.utc).isoformat(
        timespec="seconds"), "provider": s.llm_provider, "model": s.ocr_model or s.model_name,
        "prompt": prompts.load("ocr").full_version, "k": args.k}
    out = ROOT / "eval" / "runs" / f"{args.label}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"meta": meta, "summary": summary, "rows": rows}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    md = [f"# Читання фото «{args.label}»", "", f"{meta['date']} · {meta['engine']} · {meta['provider']} · "
          f"{meta['model']} · {meta['prompt']} · k={args.k}", "",
          "| Зображення | Спроба | Відліки | CER цифр | Зайві | Імена | Помилка | Час, с |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        md.append(f"| {Path(r['image']).name} | {r['try']} | {r['readings_found']}/{r['readings_truth']} | {r['digit_cer']} "
                  f"| {', '.join(r['extra_readings']) or '—'} | {', '.join(r['names_leaked']) or '—'} | {r['error'] or '—'} "
                  f"| {r['duration_s']} |")
    md += ["", f"Разом: частка відліків {summary['readings_share']}, середній CER цифр {summary['mean_digit_cer']}, "
               f"зайвих відліків {summary['extra_readings']}, витоків імен {summary['names_leaked']}, помилок "
               f"{summary['errors']}, вартість {summary['cost_usd']} $"]
    out.with_suffix(".md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
