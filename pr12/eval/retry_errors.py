"""Повторити у збереженому прогоні лише ті спроби, де відповіді не було.

    python eval/retry_errors.py eval/runs/agent-v1.json
    DRAFTS_PROMPT=drafts-v2 python eval/retry_errors.py eval/runs/heldout.json

Навіщо: коли провайдер перевантажений (503) або вичерпано ліміт (429),
спроба закінчується без відповіді й рахується як провал, хоча про якість
функції нічого не каже.

* Повторюються лише спроби зі `status=error`. Спроба, де модель відповіла,
  але перевірки не пройшла, НЕ повторюється — інакше це був би підбір
  вдалих відповідей.
* Якщо відповідь є, а не відповів лише суддя, повторюються тільки перевірки.
* Кількість повторів записується у спробу (`retries`), час — у метадані
  прогону (`retried_at`).
* Код завершення 3 — спроби без відповіді ще лишилися, можна запустити знову.
"""

from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
load_dotenv(HERE.parent / ".env")
sys.path.insert(0, str(HERE))

import checks  # noqa: E402
import report  # noqa: E402
import targets  # noqa: E402
from run import file_sha256, slim  # noqa: E402


def no_answer(r: dict) -> bool:
    return (r.get("output") or {}).get("status") == "error"


def no_judge(r: dict) -> bool:
    return not no_answer(r) and any(c["name"] == "judge" and "JudgeUnavailable" in (c["detail"] or "")
                                    for c in r["checks"])


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    path = Path(sys.argv[1])
    run = json.loads(path.read_text(encoding="utf-8"))
    todo = [r for r in run["results"] if no_answer(r) or no_judge(r)]
    if not todo:
        print(f"{path.name}: спроб без відповіді немає")
        return 0
    cases_path = HERE.parent / run["meta"]["cases_file"]
    if file_sha256(cases_path) != run["meta"]["cases_sha256"]:
        raise SystemExit("набір змінився після прогону — потрібен новий прогін, а не повтор")
    cases = {c["id"]: c for c in json.loads(cases_path.read_text(encoding="utf-8"))}
    target = targets.load(run["meta"]["target"])
    config = target.setup()
    for key in ("model", "prompt_version", "temperature"):
        if config.get(key) != run["meta"]["config"].get(key):
            raise SystemExit(f"{key} інший, ніж у прогоні: {config.get(key)!r} проти {run['meta']['config'].get(key)!r}")
    for r in todo:
        case = cases[r["id"]]
        if no_answer(r):
            target.before_case(case)
            try:
                output = target.run(case)
            except Exception as exc:  # noqa: BLE001
                output = {"text": None, "status": "error", "calls": [],
                          "error": {"kind": "exception", "message": f"{type(exc).__name__}: {exc}"}}
        else:
            output = r["output"]
        verdicts = checks.run_checks(case, output)
        r["output"] = slim(output)
        r["checks"] = [{"name": v.name, "passed": v.passed, "detail": v.detail, "data": v.data} for v in verdicts]
        r["passed"] = all(v.passed for v in verdicts)
        r["retries"] = r.get("retries", 0) + 1
        state = "без відповіді" if no_answer(r) else "без судді" if no_judge(r) else "ок" if r["passed"] else "НІ"
        print(f"{r['id']:<6} {r['attempt']}  повтор {r['retries']}  {state}", flush=True)
    run["meta"]["retried_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    run["summary"] = report.summarize(run)
    path.write_text(json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")
    left = sum(no_answer(r) or no_judge(r) for r in run["results"])
    print(f"{path.name}: лишилося без відповіді {left} з {len(run['results'])}")
    return 3 if left else 0


if __name__ == "__main__":
    sys.exit(main())
