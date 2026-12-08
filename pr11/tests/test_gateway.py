"""Шлюз на підставному провайдері: спроби, паузи, таймаути, запасний варіант, скасування."""
import time

import pytest

from app import gateway
from app.providers import mock
from app.providers.base import ProviderError, Request

TEXT = "Добрий день, Ірино! Заявку R-5001 оформлено. Привезіть товар до 13 жовтня. З повагою, служба підтримки."


def req(fail=None):
    meta = {"request_id": "d01", "mock_text": TEXT, "fallback_text": "ЗАГОТОВКА"}
    if fail is not None:
        meta["mock"] = {"fail": fail}
    return Request(messages=[{"role": "user", "content": "x"}], max_tokens=100, temperature=0.3, metadata=meta)


def run(r, cancel_after=None):
    deltas, statuses = [], []
    t0 = time.monotonic()
    cancelled = (lambda: time.monotonic() - t0 > cancel_after) if cancel_after else (lambda: False)
    try:
        res = gateway.generate(r, deltas.append, statuses.append, cancelled)
        return res, None, deltas, statuses
    except ProviderError as exc:
        return None, exc, deltas, statuses


def test_normal_streams_chunks():
    res, err, deltas, _ = run(req())
    assert err is None and res.text == TEXT and len(deltas) > 3 and res.attempts == 1
    assert res.first_token is not None and not res.fallback


def test_transient_failure_retried_with_growing_pause():
    res, err, _, statuses = run(req(["unavailable", "unavailable"]))
    assert err is None and res.attempts == 3
    pauses = [s["detail"] for s in statuses if "повтор через" in s.get("detail", "")]
    assert len(pauses) == 2


def test_permanent_failure_exact_attempts():
    res, err, _, statuses = run(req(["unavailable"] * 9))
    assert err.kind == "unavailable" and err.retryable
    assert max(s.get("attempt", 0) for s in statuses) == 3


def test_auth_not_retried():
    res, err, _, statuses = run(req(["auth"] * 3))
    assert err.kind == "auth" and not err.retryable
    assert max(s.get("attempt", 0) for s in statuses) == 1
    assert "key" not in err.message.lower()


def test_rate_limit_respects_retry_after(monkeypatch):
    monkeypatch.setattr(mock, "RETRY_AFTER", 0.5)
    t0 = time.monotonic()
    res, err, _, _ = run(req(["rate_limit"]))
    assert err is None and time.monotonic() - t0 >= 0.5


def test_retry_after_beyond_budget_stops_early(monkeypatch):
    monkeypatch.setattr(mock, "RETRY_AFTER", 90)
    t0 = time.monotonic()
    res, err, _, statuses = run(req(["rate_limit"] * 3))
    assert err.kind == "rate_limit" and time.monotonic() - t0 < 2
    assert "не вміщується" in err.detail


def test_attempt_timeout_then_success():
    t0 = time.monotonic()
    res, err, _, _ = run(req(["timeout"]))   # перша спроба мовчить
    assert err is None and res.attempts == 2
    assert time.monotonic() - t0 < 2.5        # перервано за IDLE_TIMEOUT, не за HANG_S


def test_idle_timeout_mid_stream(monkeypatch):
    monkeypatch.setattr(mock, "DELAY_MS", 900)   # після першого фрагмента — тиша
    monkeypatch.setattr(gateway, "MAX_ATTEMPTS", 1)
    res, err, deltas, _ = run(req())
    assert err.kind == "timeout" and "idle" in err.detail and deltas


def test_total_budget_limits_attempts(monkeypatch):
    monkeypatch.setattr(gateway, "TOTAL_TIMEOUT", 1.0)
    monkeypatch.setattr(gateway, "MAX_ATTEMPTS", 10)
    t0 = time.monotonic()
    res, err, _, statuses = run(req(["timeout"] * 10))
    assert err.kind == "timeout" and time.monotonic() - t0 < 1.6
    assert max(s.get("attempt", 0) for s in statuses) < 10


def test_mid_stream_break_restarts_with_reset():
    res, err, deltas, statuses = run(req(["mid_stream"]))
    assert err is None and res.text == TEXT and res.attempts == 2
    assert any(s.get("reset") for s in statuses)


def test_fallback_marked(monkeypatch):
    monkeypatch.setattr(gateway, "FALLBACK", "template")
    res, err, _, _ = run(req(["unavailable"] * 3))
    assert err is None and res.fallback and res.provider == "template" and res.text == "ЗАГОТОВКА"


def test_no_fallback_for_bad_request(monkeypatch):
    monkeypatch.setattr(gateway, "FALLBACK", "mock")
    res, err, _, _ = run(req(["bad_request"]))
    assert err.kind == "bad_request"


def test_cancel_between_chunks(monkeypatch):
    monkeypatch.setattr(mock, "DELAY_MS", 100)
    res, err, deltas, _ = run(req(), cancel_after=0.3)
    assert err.kind == "cancelled" and 0 < len(deltas) < 10


def test_backoff_grows_and_capped():
    import random
    r = random.Random(1)
    vals = [gateway.backoff(n, r) for n in (1, 2, 3, 10)]
    assert vals[0] < 0.08 and vals[-1] <= 0.2 * 1.5
