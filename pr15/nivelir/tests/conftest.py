"""Спільне для тестів.

* Провайдер за замовчуванням — підставний; сховище, журнал і лічильник
  бюджету — у тимчасовому каталозі.
* Мережа заблокована: будь-яка спроба з'єднатися з іншим хостом, ніж
  локальний, падає. Справжній провайдер — лише з `LIVE_TESTS=1` (маркер
  `live`), тож жоден тест без прапорця не має шансу викликати платний API.
"""

import os
import socket

import pytest

os.environ.update({"LLM_PROVIDER": "mock", "LLM_API_KEY": "", "APP_ACCESS_TOKEN": "", "APP_ENV": "dev",
                   "AI_ENABLED": "1", "OCR_ENABLED": "1", "LLM_FALLBACK": "rules", "CACHE_ENABLED": "1",
                   "MOCK_FAILURE_RATE": "0", "MOCK_DELAY_MS": "0"})

LIVE = os.getenv("LIVE_TESTS") == "1"
_real_connect = socket.socket.connect


def _guarded_connect(self, address):
    host = address[0] if isinstance(address, tuple) else address
    if not LIVE and host not in ("127.0.0.1", "::1", "localhost") and not str(host).startswith("/"):
        raise RuntimeError(f"тест намагався вийти в мережу ({host}) без LIVE_TESTS=1")
    return _real_connect(self, address)


socket.socket.connect = _guarded_connect


def pytest_collection_modifyitems(config, items):
    if LIVE:
        return
    skip = pytest.mark.skip(reason="потрібен LIVE_TESTS=1")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)


@pytest.fixture()
def cfg(tmp_path):
    """Свіжі налаштування й стан для тесту; повертає функцію для підмін."""
    from app import breaker, jobs, limits, settings, storage, telemetry

    base = {"db_path": str(tmp_path / "db.sqlite3"), "log_file": str(tmp_path / "app.jsonl"),
            "llm_backoff_base_s": 0.01, "llm_backoff_max_s": 0.05, "llm_idle_timeout_s": 1.0, "llm_timeout_s": 3.0,
            "request_deadline_s": 8.0, "breaker_cooldown_s": 0.5}

    def apply(**overrides):
        s = settings.reload(**{**base, **overrides})
        breaker.reset()
        limits.reset()
        jobs.reset()
        storage.init()
        telemetry.setup(s.log_file, "INFO")
        return s

    apply()
    yield apply
    import threading
    for t in threading.enumerate():  # фонові задачі тесту мають завершитися до видалення тимчасового каталогу
        if t.name.startswith("run-"):
            t.join(timeout=5)
    settings.reload(**base)


@pytest.fixture()
def client(cfg):
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app()) as c:
        yield c


def wait_run(client, run_id, timeout=10.0):
    import time
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] in ("done", "failed", "cancelled"):
            return run
        time.sleep(0.03)
    raise AssertionError("хід не завершився вчасно")
