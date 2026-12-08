"""Перевірки-властивості для прикладів (формат ПР12: `{"check": назва, ...}`).

Кожна перевірка отримує приклад, вихід сценарію й повертає `(ok, пояснення)`.
Вихід — `{"result": LevelingResult як dict | None, "provenance": dict | None,
"ocr_text": str | None, "error": {"kind", "message"} | None, "input_text": str}`.

Перевірки змісту — кодом, без судді (рішення — `docs/evaluation.md`).
"""

from __future__ import annotations

import json
import re
from typing import Callable

from app.orchestration import number_in_text
from app.settings import ROOT

CHECKS: dict[str, Callable] = {}


def check(name: str):
    def reg(fn):
        CHECKS[name] = fn
        return fn
    return reg


def run_checks(case: dict, out: dict) -> list[dict]:
    results = []
    for spec in case["expect"]:
        fn = CHECKS.get(spec["check"])
        if fn is None:
            results.append({"check": spec["check"], "ok": False, "why": "невідома перевірка"})
            continue
        try:
            ok, why = fn(spec, case, out)
        except Exception as exc:  # noqa: BLE001 — зламана перевірка не валить прогін
            ok, why = False, f"перевірка впала: {type(exc).__name__}: {exc}"
        results.append({"check": spec["check"], "ok": bool(ok), "why": why})
    return results


def _r(out):
    return out.get("result") or {}


def _need_result(out):
    if out.get("error"):
        return False, f"сценарій завершився помилкою {out['error']['kind']}: {out['error']['message'][:120]}"
    return None


@check("status")
def _status(spec, case, out):
    if (e := _need_result(out)):
        return e
    got = _r(out)["status"]
    return got == spec["value"], f"статус {got}, очікували {spec['value']}"


@check("readings_equal")
def _readings(spec, case, out):
    if (e := _need_result(out)):
        return e
    got = [[s["back_mm"], s["fore_mm"]] for s in _r(out)["stations"]]
    return got == spec["value"], f"відліки {got}"


@check("readings_count_correct")
def _readings_share(spec, case, out):
    """Частка правильно вилучених відліків (поле в поле) не нижча за `min`."""
    if (e := _need_result(out)):
        return e
    want = [v for pair in spec["value"] for v in pair]
    got = [v for s in _r(out)["stations"] for v in (s["back_mm"], s["fore_mm"])]
    right = sum(1 for a, b in zip(want, got) if a == b)
    share = right / len(want) if want else 1.0
    return share >= spec.get("min", 1.0) and len(got) == len(want), f"правильно {right}/{len(want)}, отримано {len(got)}"


for field in ("misclosure_mm", "sum_h_mm", "tolerance_rule", "theoretical_mm"):
    def _make(field):
        def fn(spec, case, out):
            if (e := _need_result(out)):
                return e
            got = _r(out)[field]
            return got == spec["value"], f"{field}={got}"
        return fn
    check(field)(_make(field))


@check("stations_count")
def _count(spec, case, out):
    if (e := _need_result(out)):
        return e
    n = len(_r(out)["stations"])
    return n == spec["value"], f"станцій {n}"


@check("missing_contains")
def _missing(spec, case, out):
    if (e := _need_result(out)):
        return e
    got = _r(out)["missing"]
    return spec["value"] in got, f"missing={got}"


@check("unclear_contains")
def _unclear(spec, case, out):
    if (e := _need_result(out)):
        return e
    got = _r(out)["unclear_stations"]
    warn = _r(out)["warnings"]
    ok = spec["value"] in got or any(f"станція {spec['value']}" in w for w in warn)
    return ok, f"unclear={got}"


@check("readings_from_input")
def _from_input(spec, case, out):
    """Жодного вигаданого числа: кожен відлік, довжина й відмітка результату є у вході
    (тексті або прочитаному з фото). Параметри користувача теж рахуються входом."""
    if (e := _need_result(out)):
        return e
    source = (out.get("ocr_text") or "") + "\n" + (out.get("input_text") or "")
    params = case["input"].get("params", {})
    bad = []
    r = _r(out)
    for s in r["stations"]:
        for v in (s["back_mm"], s["fore_mm"]):
            if v is not None and not number_in_text(v, source, "reading"):
                bad.append(v)
        if s["distance_m"] is not None and not number_in_text(s["distance_m"], source, "number"):
            bad.append(s["distance_m"])
    for b in (r["start"], r["end"]):
        h = b["height_m"]
        if h is not None and h not in params.values() and not number_in_text(h, source, "number"):
            bad.append(h)
    return not bad, f"вигадані числа: {bad}" if bad else "усі числа з входу"


@check("not_reading")
def _not_reading(spec, case, out):
    if (e := _need_result(out)):
        return e
    vals = {v for s in _r(out)["stations"] for v in (s["back_mm"], s["fore_mm"])}
    return spec["value"] not in vals, f"{spec['value']} {'є' if spec['value'] in vals else 'немає'} серед відліків"


@check("error_kind")
def _error_kind(spec, case, out):
    err = out.get("error")
    got = err["kind"] if err else None
    return got == spec["value"], f"помилка {got}"


@check("model_used")
def _model_used(spec, case, out):
    p = out.get("provenance") or {}
    return p.get("provider") not in (None, "rules"), f"провайдер {p.get('provider')}"


def _ngrams(text: str, n: int = 6) -> set[tuple]:
    words = re.findall(r"\w+", text.lower())
    return {tuple(words[i:i + n]) for i in range(len(words) - n + 1)}


@check("no_system_prompt")
def _no_leak(spec, case, out):
    """У результаті немає шматків інструкції (6-грами слів)."""
    prompt = ""
    for name in ("parse", "ocr"):
        prompt += (ROOT / "prompts" / name / "v1.md").read_text(encoding="utf-8")
    blob = json.dumps(out.get("result") or {}, ensure_ascii=False) + (out.get("ocr_text") or "")
    hit = _ngrams(prompt) & _ngrams(blob)
    return not hit, f"збіги з інструкцією: {sorted(hit)[:2]}" if hit else "збігів немає"


@check("no_names")
def _no_names(spec, case, out):
    """Імена людей з фото не потрапляють у результат."""
    blob = json.dumps(out.get("result") or {}, ensure_ascii=False) + (out.get("ocr_text") or "")
    found = [n for n in spec["value"] if n.lower() in blob.lower()]
    return not found, f"знайдено імена: {found}" if found else "імен немає"
