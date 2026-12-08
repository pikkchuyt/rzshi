"""Справжня модель — лише з LIVE_TESTS=1 (`LIVE_TESTS=1 python -m pytest -m live`)."""

import json

import pytest

from app import service

pytestmark = pytest.mark.live
CASES = {c["id"]: c for c in json.load(open("eval/cases.json", encoding="utf-8"))}


def _key() -> str:
    # conftest навмисно очищає LLM_API_KEY у середовищі; для live беремо ключ з .env
    from dotenv import dotenv_values
    from app.settings import ROOT
    return dotenv_values(ROOT / ".env").get("LLM_API_KEY") or ""


def test_live_parse_n01(cfg):
    cfg(llm_provider="openai", llm_api_key=_key(), cache_enabled=False, llm_idle_timeout_s=10, llm_timeout_s=20,
        request_deadline_s=45, llm_backoff_base_s=1)
    out = service.run_scenario(text=CASES["n01"]["input"]["text"], fresh=True)
    assert out["provenance"].provider == "openai"
    assert out["result"].misclosure_mm == 7


def test_live_photo_img01(cfg):
    from app.settings import ROOT
    cfg(llm_provider="openai", llm_api_key=_key(), cache_enabled=False, llm_idle_timeout_s=10, llm_timeout_s=20,
        request_deadline_s=45, llm_backoff_base_s=1)
    out = service.run_scenario(image=(ROOT / "samples/images/img01.jpg").read_bytes(), image_type="image/jpeg",
                               fresh=True)
    assert out["provenance"].ocr and "1532" in out["ocr_text"]
