"""Переоцінити вже збережені відповіді суддею — іншою моделлю, ніж генератор.

    python eval/rejudge.py eval/runs/drafts-v1.json eval/runs/drafts-v2.json ...

Навіщо: під час перших прогонів задумана модель-суддя (`gemini-3-flash-preview`)
майже весь час відповідала 503/429, і запасною ставала та сама модель, що
генерувала чернетки. Суддя-генератор схильний погоджуватися сам із собою.
Тепер `judge.py` не допускає моделей з `JUDGE_EXCLUDE_MODELS` (генератор), а
цей скрипт перевіряє вже записані відповіді заново — **без повторної
генерації**, тож квота генератора не витрачається.

* Решта перевірок (код) теж перераховується — вони детерміновані, модель не
  викликають.
* Результат: `<файл>-rejudged.json` (поруч), у метаданих — `rejudged_at` і
  моделі судді; зведення перераховується тим самим `report.summarize`.
* Можна продовжити після зупинки: відповіді, які вже має вердикт дозволеної
  моделі у `-rejudged.json`, не оцінюються вдруге.
* Якщо жодна дозволена модель судді не відповідає (квота) — зберігає, що є,
  і завершується з кодом 3.
"""

from __future__ import annotations

import collections
import datetime
import json
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
load_dotenv(HERE.parent / ".env")
sys.path.insert(0, str(HERE))

import checks  # noqa: E402
import judge  # noqa: E402
import report  # noqa: E402

PAUSE = 4.0  # між викликами судді: ліміт запитів за хвилину безкоштовного рівня


def ok_model(check: dict) -> bool:
    model = ((check.get("data") or {}).get("model")) or ""
    return bool(model) and not any(x in model for x in judge.JUDGE_EXCLUDE_MODELS)


def rejudge(path: Path) -> int:
    run = json.loads(path.read_text(encoding="utf-8"))
    out_path = path.with_name(path.stem + "-rejudged.json")
    done: dict[tuple, dict] = {}
    if out_path.exists():
        prev = json.loads(out_path.read_text(encoding="utf-8"))
        for r in prev["results"]:
            if all(ok_model(c) for c in r["checks"] if c["name"] == "judge"):
                done[(r["id"], r["attempt"])] = r
    cases = {c["id"]: c for c in json.loads((HERE.parent / run["meta"]["cases_file"]).read_text(encoding="utf-8"))}
    results, stopped = [], False
    for r in run["results"]:
        key = (r["id"], r["attempt"])
        if key in done:
            results.append(done[key])
            continue
        case = cases[r["id"]]
        has_judge = any(s.get("check") == "judge" for s in case.get("checks", []))
        if stopped or not has_judge or not isinstance((r.get("output") or {}).get("text"), str):
            if not stopped and not has_judge:
                results.append(r)
            elif not stopped:
                verdicts = checks.run_checks(case, r["output"])
                results.append({**r, "checks": [{"name": v.name, "passed": v.passed, "detail": v.detail,
                                                 "data": v.data} for v in verdicts],
                                "passed": all(v.passed for v in verdicts)})
            else:
                results.append(r)
            continue
        verdicts = checks.run_checks(case, r["output"])
        jd = next((v for v in verdicts if v.name == "judge"), None)
        if jd is not None and "JudgeUnavailable" in jd.detail:
            print(f"!!! {path.name}: жодна дозволена модель судді не відповідає — зупиняюсь, збережено частково")
            stopped = True
            results.append(r)
            continue
        new = {**r, "checks": [{"name": v.name, "passed": v.passed, "detail": v.detail, "data": v.data}
                               for v in verdicts], "passed": all(v.passed for v in verdicts)}
        results.append(new)
        print(f"{r['id']:<6} {r['attempt']}  {'ок' if new['passed'] else 'НІ'}  "
              f"суддя {(jd.data or {}).get('model') if jd else '—'}  {'' if new['passed'] else jd.detail[:90] if jd and not jd.passed else ''}",
              flush=True)
        time.sleep(PAUSE)
    models = collections.Counter((c.get("data") or {}).get("model") for r in results for c in r["checks"]
                                 if c["name"] == "judge" and c.get("data"))
    meta = dict(run["meta"])
    meta.update(label=(meta.get("label") or "") + " · переоцінено суддею",
                rejudged_at=datetime.datetime.now().isoformat(timespec="seconds"),
                judge_models=dict(models), judge_excluded=sorted(judge.JUDGE_EXCLUDE_MODELS),
                rejudge_partial=stopped)
    new_run = {**run, "meta": meta, "results": results}
    new_run["summary"] = report.summarize(new_run)
    out_path.write_text(json.dumps(new_run, ensure_ascii=False, indent=1), encoding="utf-8")
    report.print_summary(new_run["summary"], meta["k"])
    print(f"записано {out_path} · моделі судді: {dict(models)}" + (" · ЧАСТКОВО" if stopped else ""))
    return 3 if stopped else 0


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    rc = 0
    for name in sys.argv[1:]:
        rc = rejudge(Path(name))
        if rc == 3:
            return 3
    return rc


if __name__ == "__main__":
    sys.exit(main())
