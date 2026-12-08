"""Веб-рівень: формат помилок, статуси, фонова чернетка, скасування, ліміт."""
import time

from fastapi.testclient import TestClient

from app import jobs, limits
from app.main import app
from app.providers import mock

client = TestClient(app)


def wait(draft_id, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        d = client.get(f"/api/drafts/{draft_id}").json()
        if d["status"] in jobs.TERMINAL:
            return d
        time.sleep(0.05)
    raise AssertionError("не завершилась")


def test_create_returns_immediately_and_finishes():
    r = client.post("/api/drafts", json={"request_id": "d01", "client": "t1"})
    assert r.status_code == 202 and r.json()["status"] in ("queued", "running")
    d = wait(r.json()["draft_id"])
    assert d["status"] == "done" and "R-5001" in d["text"] and d["provider"] == "mock"
    events = client.get(f"/api/drafts/{d['draft_id']}/events").text
    assert "event: delta" in events and "event: done" in events


def test_unknown_request_404_unified():
    r = client.post("/api/drafts", json={"request_id": "zzz", "client": "t2"})
    e = r.json()["error"]
    assert r.status_code == 404 and e["kind"] == "unknown_request" and e["request_id"]


def test_bad_body_400():
    r = client.post("/api/drafts", json={"client": "t2"})
    assert r.status_code == 400 and r.json()["error"]["kind"] == "bad_request"


def test_rate_limit_429_with_retry_after(monkeypatch):
    monkeypatch.setattr(limits, "PER_MINUTE", 2)
    codes = [client.post("/api/drafts", json={"request_id": "d01", "client": "t3"}).status_code for _ in range(3)]
    r = client.post("/api/drafts", json={"request_id": "d01", "client": "t3"})
    assert codes == [202, 202, 429] and r.status_code == 429
    assert int(r.headers["Retry-After"]) >= 1 and r.json()["error"]["kind"] == "rate_limited"


def test_cancel_running_then_finished(monkeypatch):
    monkeypatch.setattr(mock, "DELAY_MS", 100)
    r = client.post("/api/drafts", json={"request_id": "d01", "client": "t4"})
    did = r.json()["draft_id"]
    time.sleep(0.3)
    assert client.post(f"/api/drafts/{did}/cancel").status_code == 200
    d = wait(did)
    assert d["status"] == "cancelled" and d["text"]          # що встигло — лишилося
    again = client.post(f"/api/drafts/{did}/cancel")
    assert again.status_code == 409 and again.json()["error"]["kind"] == "already_finished"


def test_cancel_unknown_404():
    assert client.post("/api/drafts/nope/cancel").status_code == 404
    assert client.get("/api/drafts/nope").status_code == 404


def test_failure_becomes_event_not_500(monkeypatch):
    monkeypatch.setattr(mock, "FAILURE_RATE", 1.0)
    monkeypatch.setattr(mock, "FAILURE_KIND", "auth")
    r = client.post("/api/drafts", json={"request_id": "d02", "client": "t5"})
    assert r.status_code == 202
    d = wait(r.json()["draft_id"])
    assert d["status"] == "failed" and d["error"]["kind"] == "auth" and d["error"]["retryable"] is False


def test_cancelled_never_becomes_done():
    d = jobs.new_draft("d01", "x")
    jobs._cancel[d.draft_id] = jobs.threading.Event()
    jobs._cancel[d.draft_id].set()
    jobs._finish(d, "done", "done", {"text": "t"})
    assert d.status == "cancelled"


def test_health_has_no_key():
    body = client.get("/api/health").text
    assert "LLM_API_KEY" not in body and "api_key" not in body
