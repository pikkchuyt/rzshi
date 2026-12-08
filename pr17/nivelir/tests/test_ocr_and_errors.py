"""Додатковий компонент (фото) і каталог помилок."""

import base64
import json
from pathlib import Path

import pytest

from app import ocr, service
from app.orchestration import OrchestrationError
from app.settings import ROOT
from tests.conftest import wait_run

IMG = (ROOT / "samples" / "images" / "img01.jpg").read_bytes()
EMPTY = (ROOT / "samples" / "images" / "img06.jpg").read_bytes()


def test_sniff():
    assert ocr.sniff(IMG) == "image/jpeg" and ocr.sniff(b"\x89PNG\r\n\x1a\n...") == "image/png"
    assert ocr.sniff(b"GIF89a") is None


def test_image_scenario_through_api(client):
    r = client.post("/api/runs", json={"image_base64": base64.b64encode(IMG).decode(), "image_type": "image/jpeg"})
    run = wait_run(client, r.json()["id"])
    assert run["status"] == "done" and run["input_kind"] == "image"
    assert "1532" in run["ocr_text"] and run["provenance"]["ocr"] is True
    assert run["input_text"] is None


def test_image_without_readings_is_ocr_failed(cfg):
    with pytest.raises(OrchestrationError) as exc:
        service.run_scenario(image=EMPTY, image_type="image/jpeg")
    assert exc.value.kind == "ocr_failed" and "вручну" in exc.value.message


def test_ocr_down_degrades_to_text(cfg):
    cfg(mock_failure_rate=1.0, mock_failure_kind="unavailable")
    with pytest.raises(OrchestrationError) as exc:
        service.run_scenario(image=IMG, image_type="image/jpeg")
    assert exc.value.kind == "ocr_failed" and exc.value.retryable
    cfg()
    assert service.run_scenario(text="Рп1 Н=1,000\nст.1 з 1500 п 1400 50\nРп2 Н=1,100")["result"].status == "ok"


def test_ocr_disabled_rejects_image_before_model(cfg):
    cfg(ocr_enabled=False)
    with pytest.raises(service.ServiceError) as exc:
        service.check_input(None, IMG, "image/jpeg")
    assert exc.value.kind == "validation"


def test_ocr_text_truncated_with_warning(cfg, monkeypatch):
    cfg(max_text_chars=60)
    from app.providers import mock
    monkeypatch.setattr(mock, "sample_text", lambda data: "ст.1 з 1532 п 0841\n" * 10)
    out = ocr.read_image(IMG, "image/jpeg", deadline=__import__("time").monotonic() + 5)
    assert len(out.text) == 60 and "відкинуто" in out.warnings[0]


@pytest.mark.parametrize("kind,status", [(k, v[0]) for k, v in service.ERRORS.items()])
def test_error_catalog_format(kind, status, client, monkeypatch):
    def boom(*a, **k):
        raise service.ServiceError(kind, f"повідомлення {kind}", retry_after=3 if kind in ("rate_limit", "budget") else None)
    monkeypatch.setattr(service, "get_run", boom)
    r = client.get("/api/runs/abc")
    assert r.status_code == status
    err = r.json()["error"]
    expected_kind = kind if kind != "unknown" else "internal"
    assert err["kind"] == expected_kind and err["message"] and isinstance(err["retryable"], bool)
    assert err["request_id"] == r.headers["X-Request-ID"]
    if kind in ("rate_limit", "budget"):
        assert r.headers["Retry-After"] == "3"


def test_unhandled_exception_is_internal(client, monkeypatch):
    monkeypatch.setattr(service, "get_run", lambda *a, **k: 1 / 0)
    from fastapi.testclient import TestClient
    from app.main import create_app
    c = TestClient(create_app(), raise_server_exceptions=False)
    r = c.get("/api/runs/abc")
    assert r.status_code == 500 and r.json()["error"]["kind"] == "internal"
    assert "ZeroDivision" not in r.text
