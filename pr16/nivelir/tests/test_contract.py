"""Збережений опис OpenAPI збігається з поточним кодом."""

import json

from app.settings import ROOT


def test_openapi_matches_saved(cfg):
    from eval.openapi_dump import current
    saved = json.loads((ROOT / "docs" / "openapi.json").read_text(encoding="utf-8"))
    assert current() == saved, "контракт змінився — оновіть: python -m eval.openapi_dump"
