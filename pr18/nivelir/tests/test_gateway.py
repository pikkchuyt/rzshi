"""Шлюз: повтори, дедлайн, межа звертань, запобіжник, бюджет, кеш, запасні
сходинки — на підставному провайдері з детермінованими збоями."""

import json
import time

import pytest

from app import budget, gateway, service
from app.providers.base import ProviderError, Request

TEXT = "Рп1 Н=100,000\nст.1 з 1532 п 0841 62 м\nРп2 Н=100,691"


def req(fail=None, **meta):
    m = {"run_id": "t", "prompt_version": "p-v1"}
    if fail is not None:
        m["mock"] = {"fail": fail}
    m.update(meta)
    return Request(messages=[{"role": "user", "content": "<<<\n" + TEXT + "\n>>>"}], max_tokens=100,
                   temperature=0, metadata=m)


def call(r, **kw):
    return gateway.call(r, component="llm", deadline=time.monotonic() + kw.pop("budget", 8), **kw)


def test_retry_then_success(cfg):
    cfg(cache_enabled=False)
    res = call(req(["unavailable", "rate_limit", None]))
    assert res.attempts == 3 and json.loads(res.text)["stations"][0]["back_mm"] == 1532


def test_attempt_limit_total_calls(cfg):
    cfg(cache_enabled=False, llm_max_attempts=3, llm_fallback="none")
    with pytest.raises(ProviderError) as exc:
        call(req(["unavailable"] * 10))
    assert exc.value.kind == "unavailable"
    # межа спроб: рівно 3 звертання на один виклик шлюзу (повтори SDK вимкнено)
    lines = [json.loads(x) for x in open(_log(), encoding="utf-8")]
    assert sum(1 for x in lines if x["event"] == "llm.attempt") == 3


def test_non_retryable_is_final(cfg):
    cfg(cache_enabled=False)
    for kind in ("auth", "bad_request"):
        with pytest.raises(ProviderError) as exc:
            call(req([kind, None]))
        assert exc.value.kind == kind


def test_idle_timeout_and_deadline(cfg):
    cfg(cache_enabled=False, llm_idle_timeout_s=0.3, llm_timeout_s=2, llm_max_attempts=5)
    t0 = time.monotonic()
    with pytest.raises(ProviderError) as exc:
        call(req(["hang"] * 5), budget=1.0)
    assert exc.value.kind == "timeout" and time.monotonic() - t0 < 1.6


def test_retry_after_longer_than_deadline_stops(cfg):
    cfg(cache_enabled=False)
    with pytest.raises(ProviderError) as exc:
        call(req(["rate_limit", None]), budget=0.8)  # підставний 429 просить 1 с
    assert "exceeds deadline" in (exc.value.detail or "")


def test_cancel(cfg):
    cfg(cache_enabled=False, mock_delay_ms=300)
    with pytest.raises(ProviderError) as exc:
        call(req(), is_cancelled=lambda: True)
    assert exc.value.kind == "cancelled"


def test_breaker_opens_and_ignores_bad_request(cfg):
    cfg(cache_enabled=False, breaker_threshold=2, llm_max_attempts=1, llm_fallback="none", breaker_cooldown_s=0.3)
    for _ in range(3):
        with pytest.raises(ProviderError):
            call(req(["bad_request"]))
    assert gateway.breakers.get_breaker("llm").state == "closed"  # помилки запиту не рахуються
    for _ in range(2):
        with pytest.raises(ProviderError):
            call(req(["unavailable"]))
    assert gateway.breakers.get_breaker("llm").state == "open"
    with pytest.raises(ProviderError) as exc:
        call(req([None]))
    assert "circuit open" in exc.value.detail and exc.value.retry_after
    time.sleep(0.35)
    call(req([None]))  # пробна спроба вдала → закрито
    assert gateway.breakers.get_breaker("llm").state == "closed"


def test_budget_blocks_and_survives(cfg):
    cfg(cache_enabled=False, budget_daily_usd=0.000001)
    call(req())  # перша спроба проходить і перевищує ліміт
    with pytest.raises(ProviderError) as exc:
        call(req())
    assert exc.value.kind == "budget" and exc.value.retry_after > 0
    assert budget.status()["spent_usd"] > 0.000001


def test_cache_hit_bypass_and_owner(cfg):
    cfg()
    a = call(req(), owner="u1")
    gateway.store(a)
    b = call(req(), owner="u1")
    assert b.cached and b.cost == 0
    assert not call(req(), owner="u2").cached          # інший власник — інший ключ
    assert not call(req(), owner="u1", fresh=True).cached  # повтор з інтерфейсу оминає кеш
    r2 = req(prompt_version="p-v2")
    assert not call(r2, owner="u1").cached              # інша версія шаблону


def test_failures_not_cached(cfg):
    cfg(llm_fallback="none", llm_max_attempts=1)
    with pytest.raises(ProviderError):
        call(req(["unavailable"]), owner="x")
    assert not call(req(), owner="x").cached


def test_rules_fallback_marked(cfg):
    cfg(cache_enabled=False, mock_failure_rate=1.0, mock_failure_kind="unavailable", llm_max_attempts=2)
    out = service.run_scenario(text=TEXT)
    assert out["provenance"].provider == "rules" and out["provenance"].fallback is True
    assert out["result"].stations[0].back_mm == 1532
    assert "правилами" in out["result"].warnings[0]


def test_ai_kill_switch(cfg, monkeypatch):
    cfg(ai_enabled=False)
    monkeypatch.setattr(gateway, "call", lambda *a, **k: pytest.fail("AI вимкнено"))
    out = service.run_scenario(text=TEXT)
    assert out["provenance"].provider == "rules"


def test_fallback_model(cfg, monkeypatch):
    cfg(cache_enabled=False, llm_fallback="mock-backup", llm_max_attempts=1)
    res = call(req(["unavailable", None]))
    assert res.fallback and res.model == "mock-backup" and res.attempts == 2


def test_concurrency_limit_waits(cfg):
    import threading
    cfg(cache_enabled=False, llm_max_concurrent=1, mock_delay_ms=200)
    out = []
    threads = [threading.Thread(target=lambda: out.append(call(req()))) for _ in range(2)]
    t0 = time.monotonic()
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(out) == 2 and time.monotonic() - t0 >= 0.38


def _log():
    from app.settings import get
    return get().log_file
