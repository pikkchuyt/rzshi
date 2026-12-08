"""Три тести каркаса (ПР14): API з підставним провайдером, сервіс без HTTP,
збій провайдера → контрольована помилка; журнал з одним ідентифікатором."""

import json

from app import service
from app.models import RunParams
from app.settings import get
from tests.conftest import wait_run

N01 = json.load(open("eval/cases.json", encoding="utf-8"))[0]["input"]["text"]


def test_api_happy_path_mock(client):
    r = client.post("/api/runs", json={"text": N01})
    assert r.status_code == 202, r.text
    run = wait_run(client, r.json()["id"])
    assert run["status"] == "done"
    res = run["result"]
    assert res["status"] == "ok"
    assert [(s["back_mm"], s["fore_mm"]) for s in res["stations"]][0] == (1532, 841)
    assert res["misclosure_mm"] == 7
    assert run["provenance"]["provider"] == "mock"


def test_service_without_http(cfg):
    out = service.run_scenario(text=N01, params=RunParams())
    assert out["result"].status == "ok"
    assert out["result"].points[-1].height_m == 153.905


def test_provider_failure_is_controlled_error(cfg, client):
    cfg(llm_fallback="none", mock_failure_rate=1.0, mock_failure_kind="unavailable", llm_max_attempts=2)
    r = client.post("/api/runs", json={"text": N01}, headers={"X-Request-ID": "test-rid-1"})
    run = wait_run(client, r.json()["id"])
    assert run["status"] == "failed"
    err = run["error"]
    assert set(err) >= {"kind", "message", "retryable", "request_id"}
    assert err["kind"] == "unavailable" and err["retryable"] is True
    lines = [json.loads(line) for line in open(get().log_file, encoding="utf-8")]
    mine = [line for line in lines if line.get("request_id") == "test-rid-1"]
    layers = {line["logger"] for line in mine}
    assert {"app.main", "app.orchestration", "app.gateway"} <= layers, layers
    assert any(line["event"] == "llm.attempt" and line.get("run_id") == run["id"] for line in mine)
