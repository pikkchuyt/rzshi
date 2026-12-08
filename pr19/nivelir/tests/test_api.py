"""Контракт API: форма відповідей, 422, формат помилок, тривала операція,
ідемпотентність, власник, підтвердження, повний шлях користувача."""

import base64
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import wait_run

CASES = {c["id"]: c for c in json.load(open("eval/cases.json", encoding="utf-8"))}
N01 = CASES["n01"]["input"]["text"]
E01 = CASES["e01"]["input"]["text"]

ERROR_KEYS = {"kind", "message", "retryable", "request_id"}


def assert_error(resp, status, kind):
    assert resp.status_code == status, resp.text
    body = resp.json()
    assert set(body) == {"error"} and ERROR_KEYS <= set(body["error"])
    assert body["error"]["kind"] == kind
    assert body["error"]["request_id"] == resp.headers["X-Request-ID"]
    return body["error"]


def test_health_shape_without_key_and_model_call(client, cfg, monkeypatch):
    from app import gateway
    monkeypatch.setattr(gateway, "call", lambda *a, **k: pytest.fail("health не повинен викликати модель"))
    cfg(llm_api_key="secret-key-xyz")
    body = client.get("/api/health").json()
    assert {"status", "version", "provider", "model", "mode", "storage", "extra", "breakers", "budget",
            "uptime_s"} <= set(body)
    assert body["storage"] == "ok" and body["mode"] == "mock" and body["extra"]["ocr"] == "ready"
    assert "secret-key-xyz" not in json.dumps(body)


def test_config_exposes_limits(client):
    lim = client.get("/api/config").json()["limits"]
    assert lim["max_text_chars"] > 0 and "image/png" in lim["image_types"]


@pytest.mark.parametrize("payload,field", [
    ({}, "text"),
    ({"text": "   "}, "text"),
    ({"text": "x" * 7000}, "text"),
    ({"text": "a", "image_base64": base64.b64encode(b"\x89PNG\r\n\x1a\nxx").decode()}, "image"),
    ({"image_base64": base64.b64encode(b"GIF89a....").decode()}, "image"),
    ({"image_base64": "@@@не base64@@@"}, "image"),
    ({"image_base64": ""}, "text"),
    ({"text": "a", "params": {"level_class": "II"}}, "params.level_class"),
    ({"text": "a", "params": {"start_height_m": 99999}}, "params.start_height_m"),
    ({"text": "a", "unknown": 1}, "unknown"),
])
def test_input_rejected_before_model(client, monkeypatch, payload, field):
    from app import gateway
    monkeypatch.setattr(gateway, "call", lambda *a, **k: pytest.fail("модель не має викликатися"))
    err = assert_error(client.post("/api/runs", json=payload), 422, "validation")
    assert any(f["field"] == field for f in err["fields"]), err


def test_image_too_big(client, cfg):
    cfg(max_image_mb=0.001)
    data = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 5000).decode()
    err = assert_error(client.post("/api/runs", json={"image_base64": data}), 422, "validation")
    assert "МБ" in err["message"]


def test_long_operation_contract_and_events(client):
    r = client.post("/api/runs", json={"text": N01})
    assert r.status_code == 202
    run = r.json()
    assert run["status"] in ("queued", "running", "done") and run["version"] == 1
    final = wait_run(client, run["id"])
    with client.stream("GET", f"/api/runs/{run['id']}/events") as s:
        body = "".join(s.iter_text())
    assert "event: stage" in body and "event: done" in body
    assert final["result"]["status"] == "ok"


def test_idempotent_submit(client):
    h = {"Idempotency-Key": "form-1"}
    a = client.post("/api/runs", json={"text": N01}, headers=h)
    b = client.post("/api/runs", json={"text": N01}, headers=h)
    assert a.status_code == 202 and b.status_code == 200 and a.json()["id"] == b.json()["id"]
    assert len(client.get("/api/runs").json()) == 1


def test_foreign_run_is_not_found(client, cfg):
    run = client.post("/api/runs", json={"text": N01}).json()
    other = TestClient(create_app())
    assert_error(other.get(f"/api/runs/{run['id']}"), 404, "not_found")
    assert_error(other.post(f"/api/runs/{run['id']}/confirm"), 404, "not_found")
    assert_error(other.put(f"/api/runs/{run['id']}/stations", json={"stations": [{"n": 1, "back_mm": 1}]}),
                 404, "not_found")
    assert other.get("/api/runs").json() == []


def test_unknown_route_and_method(client):
    assert_error(client.get("/api/nope"), 404, "not_found")


def test_full_user_path_edit_confirm_export(client):
    run = wait_run(client, client.post("/api/runs", json={"text": E01}).json()["id"])
    assert run["result"]["status"] == "exceeds_tolerance"
    assert_error(client.post(f"/api/runs/{run['id']}/confirm", json={"version": 1}), 409, "conflict")
    stations = [{k: s[k] for k in ("n", "back_point", "fore_point", "back_mm", "fore_mm", "distance_m")}
                for s in run["result"]["stations"]]
    stations[1]["fore_mm"] = 1205  # людина виправила описку
    edited = client.put(f"/api/runs/{run['id']}/stations", json={"stations": stations})
    assert edited.status_code == 200
    e = edited.json()
    assert e["result"]["status"] == "ok" and e["result"]["misclosure_mm"] == 7 and e["version"] == 2
    assert e["original_result"]["misclosure_mm"] == -38 and e["provenance"]["edited"] is True
    assert_error(client.post(f"/api/runs/{run['id']}/confirm", json={"version": 1}), 409, "conflict")
    c1 = client.post(f"/api/runs/{run['id']}/confirm", json={"version": 2})
    c2 = client.post(f"/api/runs/{run['id']}/confirm", json={"version": 2})
    assert c1.status_code == c2.status_code == 200 and c1.json()["confirmed_at"] == c2.json()["confirmed_at"]
    csv = client.get(f"/api/runs/{run['id']}/export.csv")
    assert csv.status_code == 200 and "153.905" in csv.text and "нев'язка" in csv.text
    assert_error(client.put(f"/api/runs/{run['id']}/stations", json={"stations": stations}), 409, "conflict")
    listed = client.get("/api/runs").json()
    assert listed[0]["id"] == run["id"] and listed[0]["confirmed_at"]


def test_edit_validation(client):
    run = wait_run(client, client.post("/api/runs", json={"text": N01}).json()["id"])
    assert_error(client.put(f"/api/runs/{run['id']}/stations", json={"stations": [{"n": 1, "back_mm": 9000}]}),
                 422, "validation")
    assert_error(client.put(f"/api/runs/{run['id']}/stations",
                            json={"stations": [{"n": 1, "back_mm": 1}, {"n": 1, "back_mm": 2}]}), 422, "validation")


def test_cancel_and_rerun(client, cfg):
    cfg(mock_delay_ms=600)
    run = client.post("/api/runs", json={"text": N01}).json()
    c = client.post(f"/api/runs/{run['id']}/cancel")
    assert c.status_code == 200 and c.json()["status"] == "cancelled"
    time.sleep(0.8)
    assert client.get(f"/api/runs/{run['id']}").json()["status"] == "cancelled"  # не став done
    assert_error(client.post(f"/api/runs/{run['id']}/cancel"), 409, "conflict")
    cfg(mock_delay_ms=0)
    new = client.post(f"/api/runs/{run['id']}/rerun").json()
    assert new["id"] != run["id"]
    assert wait_run(client, new["id"])["status"] == "done"


def test_rate_limit_per_user(client, cfg):
    cfg(rate_limit_per_minute=2)
    for _ in range(2):
        assert client.post("/api/runs", json={"text": N01}).status_code == 202
    r = client.post("/api/runs", json={"text": N01})
    err = assert_error(r, 429, "rate_limit")
    assert err["retryable"] is True and int(r.headers["Retry-After"]) >= 1


def test_access_token(cfg):
    cfg(access_token="t0ken")
    from app.main import create_app as mk
    c = TestClient(mk())
    assert c.get("/api/health").status_code == 200
    assert_error(c.post("/api/runs", json={"text": N01}), 401, "forbidden")
    assert_error(c.get("/api/runs"), 401, "forbidden")
    assert_error(c.post("/api/login", json={"token": "wrong"}), 401, "forbidden")
    assert c.post("/api/login", json={"token": "t0ken"}).status_code == 200
    assert c.post("/api/runs", json={"text": N01}).status_code == 202
    c2 = TestClient(mk())
    assert c2.get("/api/runs", headers={"Authorization": "Bearer t0ken"}).status_code == 200


def test_page_and_static(client):
    assert "Нівелір-помічник" in client.get("/").text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/../app/settings.py").status_code == 404
