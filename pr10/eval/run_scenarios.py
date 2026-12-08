"""Прогін сценаріїв стійкості з eval/README.md — автоматично.

Запуск із папки pr10:

    python eval/run_scenarios.py            # усі сценарії на підставному провайдері
    python eval/run_scenarios.py --real     # + сценарій 16 і заміри на справжньому провайдері

Кожен сценарій виставляє налаштування (ті самі змінні, що в .env), замовляє
чернетку через веб-рівень (FastAPI TestClient — той самий код, що й під
uvicorn), записує часову стрічку подій (що бачила б сторінка) і кінцевий
стан. Результат — eval/results/scenarios.json і scenarios.md.

Сценарії 13 (перезавантаження) і 18 (редагування) частково про сторінку:
13 тут відтворено як нове підключення до потоку подій посеред генерації;
18 — поведінка сторінки (confirm перед повтором), перевіряється вручну.
"""

import argparse
import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from fastapi.testclient import TestClient  # noqa: E402

from app import gateway, jobs, limits  # noqa: E402
from app.main import app  # noqa: E402
from app.providers import mock  # noqa: E402

client = TestClient(app)
RESULTS = HERE / "results"

BASE = {  # відправна точка для сценаріїв на mock — значення з .env.example, але FIRST_DELAY 600 мс
    (gateway, "PROVIDER"): "mock", (gateway, "FALLBACK"): "none",
    (gateway, "TIMEOUT"): gateway.TIMEOUT, (gateway, "IDLE_TIMEOUT"): gateway.IDLE_TIMEOUT,
    (gateway, "TOTAL_TIMEOUT"): gateway.TOTAL_TIMEOUT, (gateway, "MAX_ATTEMPTS"): gateway.MAX_ATTEMPTS,
    (gateway, "BACKOFF_BASE"): gateway.BACKOFF_BASE, (gateway, "BACKOFF_MAX"): gateway.BACKOFF_MAX,
    (mock, "FIRST_DELAY_MS"): 600, (mock, "DELAY_MS"): 40, (mock, "FAILURE_RATE"): 0.0,
    (mock, "FAILURE_KIND"): "unavailable", (mock, "HANG_S"): 120.0, (mock, "RETRY_AFTER"): 2.0,
    (limits, "PER_MINUTE"): limits.PER_MINUTE,
}
NAMES = {gateway: "LLM_", mock: "MOCK_", limits: "RATE_LIMIT_"}


@contextmanager
def settings(**over):
    saved = {}
    values = dict(BASE)
    for key, value in over.items():
        mod = {"g": gateway, "m": mock, "l": limits}[key[0]]
        values[(mod, key[2:])] = value
    for (mod, attr), value in values.items():
        saved[(mod, attr)] = getattr(mod, attr)
        setattr(mod, attr, value)
    limits.reset()
    try:
        yield {f"{mod.__name__.split('.')[-1]}.{attr}": v for (mod, attr), v in values.items()
               if (mod, attr) in {(m, a) for m, a in saved} and BASE.get((mod, attr)) != v or attr in ("PROVIDER", "FALLBACK")}
    finally:
        for (mod, attr), value in saved.items():
            setattr(mod, attr, value)


def order(request_id="d01", client_id="eval"):
    t0 = time.monotonic()
    r = client.post("/api/drafts", json={"request_id": request_id, "client": client_id})
    return r, t0


def timeline(draft_id, t0, cancel_at=None, reconnect_at=None, timeout=200):
    """Слухає події (як сторінка) і повертає стрічку [(с, подія, коротко)]."""
    line, first = [], None
    end = time.monotonic() + timeout
    seen = 0
    cancelled = False
    while time.monotonic() < end:
        d = jobs.get(draft_id)
        events = d.events[seen:]
        for e in events:
            t = round(time.monotonic() - t0, 2)
            data = e["data"]
            if e["event"] == "delta":
                if first is None:
                    first = t
                    line.append((t, "delta", "перший фрагмент"))
                continue
            short = {k: v for k, v in data.items() if k not in ("text", "usage", "warnings")}
            line.append((t, e["event"], short))
        seen += len(events)
        if cancel_at is not None and not cancelled and time.monotonic() - t0 >= cancel_at:
            r = client.post(f"/api/drafts/{draft_id}/cancel")
            line.append((round(time.monotonic() - t0, 2), "→ cancel", r.status_code))
            cancelled = True
        if reconnect_at is not None and time.monotonic() - t0 >= reconnect_at:
            # «F5»: нове підключення до потоку з початку — чи відтворює все, що було
            # підписка з початку віддає спершу все, що вже сталося — беремо саме цю частину
            gen = jobs.subscribe(draft_id, 0, heartbeat=0.01)
            have = len(jobs.get(draft_id).events)
            kinds = [next(gen)["event"] for _ in range(have)]
            gen.close()
            line.append((round(time.monotonic() - t0, 2), "↻ reload",
                         f"відтворено подій {len(kinds)}: delta×{kinds.count('delta')}"))
            reconnect_at = None
        if d.status in jobs.TERMINAL and not d.events[seen:]:
            break
        time.sleep(0.02)
    d = jobs.get(draft_id)
    return line, first, d


def summary(d, t0):
    return {"status": d.status, "attempts": d.attempts, "provider": d.provider, "model": d.model,
            "fallback": d.fallback, "error": d.error, "elapsed": d.elapsed, "chars": len(d.text),
            "warnings": d.warnings, "total_wall": round(time.monotonic() - t0, 2)}


def scenario(no, title, how, **over):
    def deco(fn):
        SCENARIOS.append((no, title, how, over, fn))
        return fn
    return deco


SCENARIOS = []


def simple(over_cancel=None, reconnect=None, request_id="d01"):
    def fn():
        r, t0 = order(request_id)
        if r.status_code != 202:
            return {"http": r.status_code, "body": r.json()}
        line, first, d = timeline(r.json()["draft_id"], t0, cancel_at=over_cancel, reconnect_at=reconnect)
        return {"http": 202, "first_token_wall": first, "timeline": line, **summary(d, t0)}
    return fn


scenario(1, "Звичайна чернетка", "mock, збоїв немає")(simple())
scenario(2, "Таймаут спроби (провайдер мовчить)", "MOCK_FAILURE_KIND=timeout, RATE=1 (мовчить 120 с)",
         m_FAILURE_RATE=1.0, m_FAILURE_KIND="timeout")(simple())
scenario("2b", "Таймаут спроби (повільний потік)", "MOCK_DELAY_MS=3000: фрагменти приходять (тиша < IDLE), але спроба > LLM_TIMEOUT",
         m_DELAY_MS=3000, g_MAX_ATTEMPTS=2, g_TOTAL_TIMEOUT=60.0)(simple())
scenario(3, "Таймаут бездіяльності", "MOCK_DELAY_MS=10000 > LLM_IDLE_TIMEOUT×1000 (тиша після 1-го фрагмента)",
         m_DELAY_MS=10000)(simple())
scenario(4, "Тимчасовий збій, повтор рятує", "MOCK_FAILURE_RATE=0.5, unavailable (5 чернеток)",
         m_FAILURE_RATE=0.5)(None)
scenario(5, "Збій назавжди", "MOCK_FAILURE_RATE=1, unavailable", m_FAILURE_RATE=1.0)(simple())
scenario(6, "Запасний варіант", "MOCK_FAILURE_RATE=1, LLM_FALLBACK=template",
         m_FAILURE_RATE=1.0, g_FALLBACK="template")(simple())
scenario(7, "Збій, який не повторюють", "MOCK_FAILURE_KIND=auth, RATE=1",
         m_FAILURE_RATE=1.0, m_FAILURE_KIND="auth")(simple())
scenario(8, "429 від провайдера", "MOCK_FAILURE_KIND=rate_limit, RATE=1, retry_after=2",
         m_FAILURE_RATE=1.0, m_FAILURE_KIND="rate_limit")(simple())
scenario("8b", "429 з Retry-After більшим за бюджет", "rate_limit, retry_after=90 > LLM_TOTAL_TIMEOUT",
         m_FAILURE_RATE=1.0, m_FAILURE_KIND="rate_limit", m_RETRY_AFTER=90.0)(simple())
scenario(9, "Обрив посеред потоку", "MOCK_FAILURE_KIND=mid_stream, RATE=0.5 (детерміновано: 1-ша спроба)",
         m_FAILURE_RATE=0.0)(None)
scenario(10, "Бюджет часу на запит", "мовчить завжди; LLM_MAX_ATTEMPTS=5, LLM_TOTAL_TIMEOUT=20 < 5×LLM_IDLE_TIMEOUT",
         m_FAILURE_RATE=1.0, m_FAILURE_KIND="timeout", g_MAX_ATTEMPTS=5, g_TOTAL_TIMEOUT=20.0)(simple())
scenario(11, "Скасування під час генерації", "MOCK_DELAY_MS=300, «скасувати» на 2-й секунді",
         m_DELAY_MS=300)(simple(over_cancel=2.0))
scenario(12, "Скасування завершеної", "після done — POST /cancel")(None)
scenario(13, "Перезавантаження сторінки", "нове підключення до подій посеред генерації",
         m_DELAY_MS=150)(simple(reconnect=2.0))
scenario(14, "Пʼять поспіль", "5 замовлень одночасно, LLM_MAX_CONCURRENT=2, RATE_LIMIT_PER_MINUTE=10",
         m_DELAY_MS=60)(None)
scenario(15, "Ліміт на клієнта", "RATE_LIMIT_PER_MINUTE=3, 5 замовлень", l_PER_MINUTE=3)(None)
scenario(17, "Без ключа", "LLM_PROVIDER=mock, LLM_API_KEY порожній")(simple())


def s4():
    out = []
    for i in range(5):
        r, t0 = order("d0%d" % (i % 8 + 1), f"eval4-{i}")
        _, _, d = timeline(r.json()["draft_id"], t0)
        out.append({"status": d.status, "attempts": d.attempts})
    return {"drafts": out, "done": sum(o["status"] == "done" for o in out),
            "attempts": [o["attempts"] for o in out]}


def s9():
    sample = dict(__import__("app.samples", fromlist=["get"]).get("d01"))
    import app.drafting as drafting
    orig = drafting.build_request

    def patched(s):
        req = orig(s)
        req.metadata["mock"] = {"fail": ["mid_stream"]}
        return req
    drafting.build_request = patched
    try:
        return simple()()
    finally:
        drafting.build_request = orig


def s12():
    r, t0 = order()
    did = r.json()["draft_id"]
    timeline(did, t0)
    c = client.post(f"/api/drafts/{did}/cancel")
    u = client.post("/api/drafts/zzz/cancel")
    return {"cancel_done_http": c.status_code, "body": c.json(), "cancel_unknown_http": u.status_code}


def s14():
    accepted, rejected, ids = 0, 0, []
    t0 = time.monotonic()
    for i in range(5):
        r = client.post("/api/drafts", json={"request_id": "d0%d" % (i + 1), "client": "burst"})
        if r.status_code == 202:
            accepted += 1
            ids.append(r.json()["draft_id"])
        else:
            rejected += 1
    max_running, waiting_seen = 0, 0
    while True:
        ds = [jobs.get(i) for i in ids]
        generating = sum(1 for d in ds if d.status == "running" and d.text)
        max_running = max(max_running, generating)
        waiting_seen = max(waiting_seen, sum(1 for d in ds if any(e["data"].get("waiting") for e in d.events)))
        if all(d.status in jobs.TERMINAL for d in ds):
            break
        time.sleep(0.02)
    return {"accepted": accepted, "rejected": rejected, "max_generating_at_once": max_running,
            "drafts_that_waited_for_slot": waiting_seen, "statuses": [d.status for d in ds],
            "wall": round(time.monotonic() - t0, 2)}


def s15():
    codes, retry = [], None
    for _ in range(5):
        r = client.post("/api/drafts", json={"request_id": "d01", "client": "limit-me"})
        codes.append(r.status_code)
        if r.status_code == 429:
            retry = (r.headers.get("Retry-After"), r.json()["error"])
    return {"codes": codes, "retry_after_and_body": retry}


SPECIAL = {4: s4, 9: s9, 12: s12, 14: s14, 15: s15}


def real_measure(n=5):
    """Сценарій 16: справжній провайдер, заміри часу на кількох зверненнях."""
    rows = []
    for i in range(n):
        rid = "d0%d" % (i + 1)
        r, t0 = order(rid, f"real-{i}")
        line, first, d = timeline(r.json()["draft_id"], t0, timeout=120)
        rows.append({"request_id": rid, "status": d.status, "first_token": d.elapsed.get("first_token"),
                     "total": d.elapsed.get("total"), "attempts": d.attempts, "model": d.model,
                     "usage": d.usage, "warnings": d.warnings, "error": d.error, "text": d.text})
        time.sleep(4)
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true", help="також сценарій 16 на справжньому провайдері")
    ap.add_argument("--only", help="номери через кому")
    args = ap.parse_args()
    only = set(args.only.split(",")) if args.only else None
    results = []
    for no, title, how, over, fn in SCENARIOS:
        if only and str(no) not in only:
            continue
        print(f"--- {no}. {title}", flush=True)
        with settings(**over):
            res = (SPECIAL.get(no) or fn)()
        print(json.dumps({k: v for k, v in res.items() if k != "timeline"}, ensure_ascii=False)[:400], flush=True)
        results.append({"no": no, "title": title, "how": how, "result": res})
    if args.real:
        print("--- 16. Справжній провайдер", flush=True)
        with settings(g_PROVIDER="openai"):
            rows = real_measure()
        for r in rows:
            print(r["request_id"], r["status"], r["first_token"], r["total"], r["attempts"], r["warnings"])
        results.append({"no": 16, "title": "Справжній провайдер", "how": f"LLM_PROVIDER=openai, {gateway.MODEL}",
                        "result": {"rows": rows}})
    RESULTS.mkdir(exist_ok=True)
    name = "scenarios-real.json" if args.real and only == {"16"} else "scenarios.json"
    (RESULTS / name).write_text(json.dumps(results, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    md = ["# Сценарії стійкості — автоматичний прогін", "",
          f"Налаштування шлюзу: {json.dumps(gateway.settings(), ensure_ascii=False)}", ""]
    for r in results:
        md.append(f"## {r['no']}. {r['title']}\n\nЯк: {r['how']}\n")
        res = r["result"]
        tl = res.pop("timeline", None) if isinstance(res, dict) else None
        md.append("```json\n" + json.dumps(res, ensure_ascii=False, indent=1, default=str)[:3000] + "\n```")
        if tl:
            md.append("Стрічка подій (с від замовлення — подія — дані):\n")
            md += [f"- {t:>6} — {ev} — {json.dumps(info, ensure_ascii=False) if not isinstance(info, str) else info}"
                   for t, ev, info in tl]
        md.append("")
    (RESULTS / name.replace(".json", ".md")).write_text("\n".join(md), encoding="utf-8")
    print("Збережено:", RESULTS / name)


if __name__ == "__main__":
    main()
