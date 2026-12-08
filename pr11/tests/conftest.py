import os
import sys
from pathlib import Path

import tempfile

_TMP = tempfile.mkdtemp(prefix="pr11-tests-")
os.environ.setdefault("LLM_PROVIDER", "mock")
os.environ.setdefault("LLM_API_KEY", "")
os.environ["CACHE_FILE"] = ""
os.environ["BUDGET_FILE"] = os.path.join(_TMP, "budget.json")
os.environ["LOG_FILE"] = os.path.join(_TMP, "app.jsonl")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app import budget, cache, gateway, limits  # noqa: E402
from app.providers import mock  # noqa: E402


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    """Швидкі налаштування: усе в десятих частках секунди."""
    monkeypatch.setattr(gateway, "PROVIDER", "mock")
    monkeypatch.setattr(gateway, "FALLBACK", "none")
    monkeypatch.setattr(gateway, "TIMEOUT", 2.0)
    monkeypatch.setattr(gateway, "IDLE_TIMEOUT", 0.6)
    monkeypatch.setattr(gateway, "TOTAL_TIMEOUT", 5.0)
    monkeypatch.setattr(gateway, "FALLBACK_TIMEOUT", 2.0)
    monkeypatch.setattr(gateway, "MAX_ATTEMPTS", 3)
    monkeypatch.setattr(gateway, "BACKOFF_BASE", 0.05)
    monkeypatch.setattr(gateway, "BACKOFF_MAX", 0.2)
    monkeypatch.setattr(mock, "FIRST_DELAY_MS", 20)
    monkeypatch.setattr(mock, "DELAY_MS", 5)
    monkeypatch.setattr(mock, "FAILURE_RATE", 0.0)
    monkeypatch.setattr(mock, "HANG_S", 3.0)
    monkeypatch.setattr(mock, "RETRY_AFTER", 0.1)
    monkeypatch.setattr(cache, "ENABLED", False)
    monkeypatch.setattr(budget, "DAILY_USD", 100.0)
    limits.reset()
    cache.clear()
    budget.reset()
    yield
