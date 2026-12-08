"""Сценарії навмисних збоїв (ПР18) — по одному на рядок карти збоїв.

    python -m eval.failure_scenarios --label failures-mock            # підставний провайдер
    python -m eval.failure_scenarios --label failures-real --real     # ключові — на справжньому провайдері

Кожен сценарій: свіжі налаштування з підміною → запит через API (тестовий
клієнт, увесь стек) → що зробив застосунок (стан ходу, походження), що
побачила б людина (повідомлення, вид, HTTP-статус) і які події з'явилися в
журналі. Очікування записано поруч, результат — `eval/runs/<мітка>.json|md`.
"""

from __future__ import annotations

import argparse
import base64
import json
import tempfile
import time
from collections import Counter
from pathlib import Path

from fastapi.testclient import TestClient

from app import breaker, jobs, limits, settings, storage
from app.settings import ROOT

TEXT = json.loads((ROOT / "eval" / "cases.json").read_text(encoding="utf-8"))[0]["input"]["text"]
IMG = base64.b64encode((ROOT / "samples" / "images" / "img01.jpg").read_bytes()).decode()

MOCK = [
    # (назва, підміни, тіло запиту, очікування: (стан, вид помилки або провайдер))
    ("1. провайдер 503 один раз → повтор", {"mock_plan": ["unavailable", None]}, {"text": TEXT}, ("done", "mock")),
    ("2. провайдер 503 завжди → розбір правилами", {"mock_failure_rate": 1.0, "mock_failure_kind": "unavailable"},
     {"text": TEXT}, ("done", "rules")),
    ("3. провайдер 503 завжди, без запасної сходинки", {"mock_failure_rate": 1.0, "mock_failure_kind": "unavailable",
                                                         "llm_fallback": "none"}, {"text": TEXT}, ("failed", "unavailable")),
    ("4. модель «зависла» → таймаут бездіяльності → правила", {"mock_failure_rate": 1.0, "mock_failure_kind": "hang",
                                                             "llm_idle_timeout_s": 0.5, "llm_max_attempts": 2},
     {"text": TEXT}, ("done", "rules")),
    ("5. 429 провайдера з Retry-After → повтор", {"mock_plan": ["rate_limit", None]}, {"text": TEXT}, ("done", "mock")),
    ("6. ключ не прийнято (401)", {"mock_failure_rate": 1.0, "mock_failure_kind": "auth"}, {"text": TEXT},
     ("failed", "auth")),
    ("7. обірваний JSON двічі → invalid_output", {"mock_failure_rate": 1.0, "mock_failure_kind": "invalid_json"},
     {"text": TEXT}, ("failed", "invalid_output")),
    ("8. JSON не за схемою → invalid_output", {"mock_failure_rate": 1.0, "mock_failure_kind": "wrong_schema"},
     {"text": TEXT}, ("failed", "invalid_output")),
    ("9. обрив потоку посередині → повтор", {"mock_plan": ["mid_stream", None]}, {"text": TEXT}, ("done", "mock")),
    ("10. запобіжник розімкнено → одразу правила", {"breaker_open": True}, {"text": TEXT}, ("done", "rules")),
    ("11. денний бюджет вичерпано", {"budget_daily_usd": 0.0}, {"text": TEXT}, ("http429", "budget")),
    ("12. ліміт користувача", {"rate_limit_per_minute": 1, "submit_twice": True}, {"text": TEXT}, ("http429", "rate_limit")),
    ("13. читання фото недоступне → ocr_failed (текст працює)", {"mock_failure_rate": 1.0,
                                                               "mock_failure_kind": "unavailable"},
     {"image_base64": IMG}, ("failed", "ocr_failed")),
    ("14. вимикач AI → лише правила, фото відхилено", {"ai_enabled": False}, {"text": TEXT}, ("done", "rules")),
    ("15. сховище недоступне → health degraded", {"db_broken": True}, None, ("health", "degraded")),
    ("16. перезапуск посеред обробки → хід не висить", {"restart": True, "mock_delay_ms": 2000}, {"text": TEXT},
     ("failed", "unavailable")),
    ("17. дедлайн запиту вичерпано (фото + розбір)", {"mock_delay_ms": 700, "request_deadline_s": 1.0,
                                                    "llm_fallback": "none", "llm_timeout_s": 1.0},
     {"image_base64": IMG}, ("failed", "timeout")),
]

REAL = [
    ("R1. неправильний ключ", {"llm_api_key": "invalid-key-for-test", "llm_fallback": "none"}, {"text": TEXT},
     ("failed", "auth")),
    ("R2. провайдер недосяжний → правила", {"llm_base_url": "http://127.0.0.1:9/v1/"}, {"text": TEXT}, ("done", "rules")),
    ("R3. таймаут спроби 0,3 с → правила", {"llm_timeout_s": 0.3, "llm_idle_timeout_s": 0.3}, {"text": TEXT},
     ("done", "rules")),
    ("R4. бюджет 0", {"budget_daily_usd": 0.0}, {"text": TEXT}, ("http429", "budget")),
    ("R5. справжній виклик без збоїв", {}, {"text": TEXT}, ("done", "openai")),
]


def run(name, overrides, body, expect, base) -> dict:
    tmp = tempfile.mkdtemp()
    o = dict(overrides)
    plan = o.pop("mock_plan", None)
    open_breaker = o.pop("breaker_open", False)
    twice = o.pop("submit_twice", False)
    broken = o.pop("db_broken", False)
    restart = o.pop("restart", False)
    s = settings.reload(**{**base, "db_path": f"{tmp}/db.sqlite3", "log_file": f"{tmp}/app.jsonl",
                           "llm_backoff_base_s": 0.05, "breaker_cooldown_s": 60, **o})
    breaker.reset(); limits.reset(); jobs.reset()
    from app.main import create_app
    client = TestClient(create_app())
    if plan:
        import app.providers.mock as mock_mod
        orig = mock_mod.MockProvider.stream

        def patched(self, request):
            request.metadata["mock"] = {"fail": plan}
            return orig(self, request)
        mock_mod.MockProvider.stream = patched
    if open_breaker:
        b = breaker.get_breaker("llm")
        b.state, b.opened_at = "open", time.monotonic()
    out = {"scenario": name, "expect": list(expect)}
    try:
        if broken:
            settings.reload(**{**base, "db_path": "/proc/nivelir/db.sqlite3", "log_file": f"{tmp}/app.jsonl"})
            h = client.get("/api/health").json()
            out.update(app_action=f"health.status={h['status']}, storage={h['storage']}", user_sees="—",
                       got=["health", h["status"]])
        else:
            if twice:
                client.post("/api/runs", json=body)
            r = client.post("/api/runs", json=body)
            if r.status_code >= 400:
                err = r.json()["error"]
                out.update(app_action=f"HTTP {r.status_code}, Retry-After={r.headers.get('Retry-After')}",
                           user_sees=err["message"], got=[f"http{r.status_code}", err["kind"]])
            else:
                rid = r.json()["id"]
                if restart:
                    time.sleep(0.3)
                    storage.init()  # те, що робить старт нового процесу
                end = time.monotonic() + 30
                while time.monotonic() < end:
                    run_ = client.get(f"/api/runs/{rid}").json()
                    if run_["status"] in ("done", "failed", "cancelled"):
                        break
                    time.sleep(0.05)
                prov = run_.get("provenance") or {}
                err = run_.get("error") or {}
                out.update(app_action=f"хід {run_['status']}; провайдер {prov.get('provider')}, запасна сходинка "
                                      f"{prov.get('fallback')}, спроб {prov.get('attempts')}",
                           user_sees=err.get("message") or ((run_.get("result") or {}).get("warnings") or ["результат"])[0],
                           got=[run_["status"], err.get("kind") or prov.get("provider")])
                if restart:
                    jobs.cancel_flag(rid).set()
    finally:
        if plan:
            mock_mod.MockProvider.stream = orig
    time.sleep(0.1)
    events = Counter()
    for line in Path(f"{tmp}/app.jsonl").read_text(encoding="utf-8").splitlines():
        ev = json.loads(line)["event"]
        if ev not in ("http.request", "app.start", "context.built"):
            events[ev] += 1
    out["log"] = dict(events)
    out["ok"] = out["got"] == list(expect)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--real", action="store_true")
    args = ap.parse_args()
    base = {"cache_enabled": False, "llm_max_attempts": 3}
    if not args.real:
        base["llm_provider"] = "mock"
    else:
        base["llm_provider"] = "openai"
    rows = [run(*sc, base) for sc in (REAL if args.real else MOCK)]
    md = [f"# Сценарії збоїв «{args.label}»", "", "| Сценарій | Що зробив застосунок | Що бачить людина | Журнал | Очікування |",
          "|---|---|---|---|---|"]
    for r in rows:
        log = ", ".join(f"{k}×{v}" for k, v in r["log"].items())
        md.append(f"| {r['scenario']} | {r['app_action']} | {r['user_sees'][:110]} | {log} | "
                  f"{'✓' if r['ok'] else '✗ очікували ' + '/'.join(r['expect'])} |")
    text = "\n".join(md) + "\n"
    out = ROOT / "eval" / "runs" / f"{args.label}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    out.with_suffix(".md").write_text(text, encoding="utf-8")
    print(text)
    return 0 if all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
