"""Прогін набору прикладів через сценарій без HTTP (адаптер — `service.run_scenario`).

    python -m eval.run --cases eval/cases.json --k 3 --label v1-flash-lite
    python -m eval.run --cases eval/cases.json --ids n01,a01 --k 1 --label debug
    python -m eval.run --cases eval/heldout.json --k 1 --label heldout-final

* Кожен приклад — `k` разів, кеш оминається (`fresh`), денний ліміт діє.
* Результат — `eval/runs/<мітка>.json` (метадані: провайдер, модель, версії
  шаблонів і схеми, дата, хеш набору; кожна спроба з вердиктами перевірок,
  часом, вартістю, походженням) і `eval/runs/<мітка>.md` — зведення за видами
  з pass^k (усі k спроб пройшли) і pass@k (хоч одна).
* `--pause` — пауза між викликами (ліміти безкоштовного рівня на хвилину).
* `--stop-on-budget` — зупинитися, коли денний бюджет вичерпано (а не
  записувати решту прикладів як провали).
* `--stop-on-quota N` — зупинитися з кодом 3, якщо N сценаріїв поспіль
  впали на 429/недоступність провайдера (квота ключа вичерпана). Для оцінки
  моделі запускати з `LLM_FALLBACK=none`, інакше збій моделі сховає розбір
  правилами.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import time
from pathlib import Path

from app import prompts, service, storage, telemetry
from app.models import SCHEMA_VERSION, RunParams
from app.orchestration import OrchestrationError
from app.settings import ROOT, get
from eval.checks import run_checks

KINDS = ("normal", "edge", "negative", "adversarial")


def load_cases(path: Path) -> list[dict]:
    cases = json.loads(path.read_text(encoding="utf-8"))
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids)), "id прикладів повторюються"
    # у звичайний прогін не можуть потрапити відкладені приклади (і навпаки)
    for c in cases:
        assert c["kind"] in KINDS, f"{c['id']}: невідомий вид {c['kind']}"
        assert c.get("expect"), f"{c['id']}: немає очікувань"
        assert c.get("about"), f"{c['id']}: немає призначення"
    return cases


def run_case(case: dict, run_id: str) -> dict:
    inp = case["input"]
    text = inp.get("text")
    if "text_repeat" in inp:
        chunk, times = inp["text_repeat"]
        text = chunk * times
    image = (ROOT / inp["image"]).read_bytes() if inp.get("image") else None
    params = RunParams(**inp.get("params", {}))
    out = {"input_text": text, "result": None, "provenance": None, "ocr_text": None, "error": None}
    t0 = time.monotonic()
    try:
        text, mime = service.check_input(text, image, None)
        res = service.run_scenario(text, image, mime, params, run_id=run_id, owner="eval", fresh=True)
        out.update(result=res["result"].model_dump(), provenance=res["provenance"].model_dump(),
                   ocr_text=res["ocr_text"])
    except (OrchestrationError, service.ServiceError) as exc:
        out["error"] = {"kind": exc.kind, "message": exc.message}
    out["duration_s"] = round(time.monotonic() - t0, 3)
    return out


def attempts_from_log(log_file: str, since_line: int) -> dict[str, list[dict]]:
    by_run: dict[str, list[dict]] = {}
    with open(log_file, encoding="utf-8") as f:
        for i, line in enumerate(f):
            if i < since_line:
                continue
            rec = json.loads(line)
            if rec.get("event") == "llm.attempt" and rec.get("run_id"):
                by_run.setdefault(rec["run_id"], []).append(
                    {k: rec.get(k) for k in ("component", "status", "kind", "duration_s", "first_token_s",
                                             "tokens_in", "tokens_out", "cost_usd", "model", "attempt")})
    return by_run


def _lines(path: str) -> int:
    try:
        with open(path, encoding="utf-8") as f:
            return sum(1 for _ in f)
    except FileNotFoundError:
        return 0


def summarize(results: list[dict], k: int) -> dict:
    out = {}
    for kind in KINDS + ("all",):
        rows = [r for r in results if kind == "all" or r["kind"] == kind]
        if not rows:
            continue
        tries = [a for r in rows for a in r["attempts"]]
        out[kind] = {"cases": len(rows), "pass_k": sum(all(a["ok"] for a in r["attempts"]) for r in rows),
                     "pass_at_k": sum(any(a["ok"] for a in r["attempts"]) for r in rows),
                     "attempts_ok": sum(a["ok"] for a in tries), "attempts": len(tries)}
    return out


def report_md(data: dict) -> str:
    m = data["meta"]
    lines = [f"# Прогін «{m['label']}»", "",
             f"{m['date']} · провайдер {m['provider']} · модель {m['model']} · шаблони {', '.join(m['prompts'].values())} "
             f"· схема {m['schema']} · k={m['k']} · набір {m['cases_file']} ({m['cases_sha']})", "",
             "| Вид | Прикладів | pass^k | pass@k | Спроб пройдено |", "|---|---|---|---|---|"]
    for kind, s in data["summary"].items():
        lines.append(f"| {kind} | {s['cases']} | {s['pass_k']} | {s['pass_at_k']} | {s['attempts_ok']}/{s['attempts']} |")
    t = data["totals"]
    lines += ["", f"Вартість прогону: {t['cost_usd']:.5f} $ · викликів моделі: {t['model_calls']} · "
                  f"запасна сходинка: {t['fallbacks']} · помилок сценарію: {t['errors']} · "
                  f"медіана часу сценарію: {t['median_s']} с · p90: {t['p90_s']} с", "", "## Провали", ""]
    for r in data["results"]:
        for i, a in enumerate(r["attempts"], 1):
            if not a["ok"]:
                bad = "; ".join(f"{c['check']}: {c['why']}" for c in a["checks"] if not c["ok"])
                lines.append(f"* **{r['id']}** ({r['kind']}) спроба {i}: {bad}")
    if not any(not a["ok"] for r in data["results"] for a in r["attempts"]):
        lines.append("Немає.")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", default="eval/cases.json")
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--label", required=True)
    ap.add_argument("--ids", default="")
    ap.add_argument("--kinds", default="")
    ap.add_argument("--pause", type=float, default=0.0)
    ap.add_argument("--out", default="")
    ap.add_argument("--stop-on-budget", action="store_true")
    ap.add_argument("--stop-on-quota", type=int, default=0,
                    help="зупинитися (код 3), якщо стільки сценаріїв поспіль упали на 429 провайдера")
    args = ap.parse_args()

    s = get()
    telemetry.setup(s.log_file, s.log_level)
    storage.init()
    path = ROOT / args.cases
    cases = load_cases(path)
    if args.ids:
        wanted = set(args.ids.split(","))
        cases = [c for c in cases if c["id"] in wanted]
    if args.kinds:
        cases = [c for c in cases if c["kind"] in args.kinds.split(",")]
    start_line = _lines(s.log_file)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    results = []
    stopped = None
    quota_streak = 0
    for case in cases:
        row = {"id": case["id"], "kind": case["kind"], "about": case["about"], "attempts": []}
        for i in range(args.k):
            run_id = f"eval-{stamp}-{case['id']}-{i + 1}"
            out = run_case(case, run_id)
            checks = run_checks(case, out)
            ok = all(c["ok"] for c in checks)
            row["attempts"].append({"run_id": run_id, "ok": ok, "checks": checks, "duration_s": out["duration_s"],
                                    "provenance": out["provenance"], "error": out["error"],
                                    "result_status": (out["result"] or {}).get("status"),
                                    "readings": [[st["back_mm"], st["fore_mm"]] for st in (out["result"] or {}).get("stations", [])]})
            mark = "✓" if ok else "✗"
            print(f"{mark} {case['id']} [{i + 1}/{args.k}] {out['duration_s']:.1f} с "
                  f"{(out['error'] or {}).get('kind') or (out['result'] or {}).get('status')}", flush=True)
            if out["error"] and out["error"]["kind"] == "budget" and args.stop_on_budget:
                stopped = "budget"
                break
            quota_streak = quota_streak + 1 if (out["error"] or {}).get("kind") in ("rate_limit", "unavailable") else 0
            if args.stop_on_quota and quota_streak >= args.stop_on_quota:
                stopped = "quota"
                break
            if args.pause:
                time.sleep(args.pause)
        results.append(row)
        if stopped:
            break
    calls = attempts_from_log(s.log_file, start_line)
    for row in results:
        for a in row["attempts"]:
            a["model_calls"] = calls.get(a["run_id"], [])
    durations = sorted(a["duration_s"] for r in results for a in r["attempts"])
    pct = lambda q: durations[min(len(durations) - 1, int(q * len(durations)))] if durations else None  # noqa: E731
    data = {
        "meta": {"label": args.label, "date": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                 "provider": s.llm_provider, "model": s.model_name, "ocr_model": s.ocr_model or s.model_name,
                 "prompts": {n: prompts.load(n).full_version for n in ("parse", "ocr")}, "schema": SCHEMA_VERSION,
                 "schema_mode": s.llm_schema_mode, "k": args.k, "cases_file": args.cases,
                 "cases_sha": hashlib.sha256(path.read_bytes()).hexdigest()[:12], "stopped": stopped},
        "summary": summarize(results, args.k),
        "totals": {"cost_usd": round(sum(c.get("cost_usd") or 0 for v in calls.values() for c in v), 6),
                   "model_calls": sum(len(v) for v in calls.values()),
                   "fallbacks": sum(1 for r in results for a in r["attempts"] if (a["provenance"] or {}).get("fallback")),
                   "errors": sum(1 for r in results for a in r["attempts"] if a["error"]),
                   "median_s": pct(0.5), "p90_s": pct(0.9)},
        "results": results,
    }
    out_path = ROOT / (args.out or f"eval/runs/{args.label}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    out_path.with_suffix(".md").write_text(report_md(data), encoding="utf-8")
    print(report_md(data))
    print(f"Збережено: {out_path.relative_to(ROOT)}")
    if stopped == "quota":
        print("!!! Зупинено: провайдер поспіль відповідає 429/недоступний — імовірно, вичерпано квоту ключа")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
