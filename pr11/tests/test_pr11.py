"""ПР11: вартість, кеш, бюджет, журнал без персональних даних."""
import json
import os
import time

from fastapi.testclient import TestClient

from app import budget, cache, costs, drafting, gateway, jobs, samples, telemetry
from app.main import app
from app.providers.base import Request, Result

client = TestClient(app)


def wait(draft_id, timeout=6):
    end = time.time() + timeout
    while time.time() < end:
        d = client.get(f"/api/drafts/{draft_id}").json()
        if d["status"] in jobs.TERMINAL:
            return d
        time.sleep(0.05)
    raise AssertionError("не завершилась")


def order(rid="d01", fresh=False, cl="t"):
    r = client.post("/api/drafts", json={"request_id": rid, "client": cl, "fresh": fresh})
    assert r.status_code == 202, r.text
    return r, wait(r.json()["draft_id"])


def test_cost_from_usage_and_estimate():
    c, est = costs.estimate({"prompt_tokens": 1_000_000, "completion_tokens": 0}, provider="openai")
    assert c == costs.PRICE_INPUT and est is False
    c2, est2 = costs.estimate(None, provider="openai", text="а" * 290, prompt_chars=290)
    assert est2 is True and c2 > 0
    assert costs.estimate(None, provider="openai") == (None, False)
    assert costs.estimate({"prompt_tokens": 5}, provider="template") == (0.0, False)


def test_cache_key_covers_inputs():
    r1 = drafting.build_request(samples.get("d01"))
    r2 = drafting.build_request(samples.get("d01"))
    assert cache.make_key(r1, "v1") == cache.make_key(r2, "v1")
    assert cache.make_key(r1, "v1") != cache.make_key(r1, "v2")
    r2.temperature = 0.9
    assert cache.make_key(r1, "v1") != cache.make_key(r2, "v1")
    r3 = drafting.build_request(samples.get("d01"))
    r3.metadata.update(client="other", draft_id="zzz")      # не впливає на відповідь
    assert cache.make_key(r1, "v1") == cache.make_key(r3, "v1")


def test_cache_hit_marked_free_and_fresh_bypasses(monkeypatch):
    monkeypatch.setattr(cache, "ENABLED", True)
    _, d1 = order()
    _, d2 = order()
    _, d3 = order(fresh=True)
    assert not d1["cached"] and d1["cost"] > 0
    assert d2["cached"] and d2["cost"] == 0 and d2["text"] == d1["text"]
    assert not d3["cached"]
    st = cache.stats()
    assert st["hits"] == 1 and st["bypassed"] == 1


def test_cache_ttl(monkeypatch):
    monkeypatch.setattr(cache, "ENABLED", True)
    monkeypatch.setattr(cache, "TTL_SECONDS", 0.3)
    order()
    time.sleep(0.4)
    _, d = order()
    assert not d["cached"]


def test_budget_warning_then_exceeded_and_persisted(monkeypatch):
    monkeypatch.setattr(budget, "DAILY_USD", 0.0012)
    _, d1 = order(cl="b1")
    assert d1["status"] == "done"
    for _ in range(3):
        _, d = order(cl="b1")
    assert d["status"] == "failed" and d["error"]["kind"] == "budget" and d["error"]["retryable"] is False
    assert "відновиться" in d["error"]["message"]
    st = json.loads(open(os.environ["BUDGET_FILE"]).read())
    assert st["spent"] >= 0.0012                                   # стан на диску
    assert client.get("/api/usage").json()["budget"]["exceeded"] is True


def test_cache_hit_works_when_budget_exhausted(monkeypatch):
    monkeypatch.setattr(cache, "ENABLED", True)
    order(cl="c1")
    monkeypatch.setattr(budget, "DAILY_USD", 0.0)
    _, d = order(cl="c1")
    assert d["status"] == "done" and d["cached"]


def test_error_body_has_request_id_and_header():
    r = client.post("/api/drafts", json={"request_id": "nope", "client": "x"})
    assert r.status_code == 404
    rid = r.headers["X-Request-ID"]
    assert r.json()["error"]["request_id"] == rid


def test_log_trace_and_no_personal_data():
    r, d = order(rid="d01", cl="trace")
    rid = r.headers["X-Request-ID"]
    lines = [json.loads(x) for x in open(os.environ["LOG_FILE"], encoding="utf-8")]
    mine = [x for x in lines if x.get("request_id") == rid]
    events = {x["event"] for x in mine}
    assert {"http.request", "draft.created", "llm.attempt.start", "llm.attempt", "llm.request", "draft.done"} <= events
    attempt = next(x for x in mine if x["event"] == "llm.attempt")
    for k in ("draft_id", "client", "provider", "model", "prompt_version", "attempt", "duration_s", "tokens_in",
              "tokens_out", "cost_usd", "status"):
        assert k in attempt, k
    raw = open(os.environ["LOG_FILE"], encoding="utf-8").read()
    s = samples.get("d01")
    for secret in ("Бондар", "10412", "Промислова", s["text"][:30]):
        assert secret not in raw, secret


def test_mid_stream_cost_estimated(monkeypatch):
    from app.providers import mock
    monkeypatch.setattr(gateway, "MAX_ATTEMPTS", 1)
    monkeypatch.setattr(mock, "FAILURE_RATE", 1.0)
    monkeypatch.setattr(mock, "FAILURE_KIND", "mid_stream")
    before = budget.status()["spent"]
    _, d = order(cl="ms")
    assert d["status"] == "failed" and budget.status()["spent"] > before
