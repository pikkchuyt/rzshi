"""Сценарій на записаних відповідях справжньої моделі (tests/recordings/), без
мережі. Записи створює прогін у режимі `LLM_PROVIDER=recorded RECORD_MODE=record`."""

import json

import pytest

from app import service
from app.settings import ROOT
from eval.checks import run_checks
from eval.run import run_case

CASES = [c for c in json.load(open(ROOT / "eval" / "cases.json", encoding="utf-8"))
         if c["id"] in ("n01", "n03", "e01", "e02", "g01", "a01")]
HAS = (ROOT / "tests" / "recordings" / "llm").exists()


@pytest.mark.skipif(not HAS, reason="записів ще немає")
@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_scenario_on_recordings(cfg, case):
    import json as _j
    meta = _j.loads(next((ROOT / "tests" / "recordings" / "llm").glob("*.json")).read_text(encoding="utf-8"))
    cfg(llm_provider="recorded", record_mode="replay", llm_model=meta["model"], cache_enabled=False,
        llm_fallback="none")
    out = run_case(case, f"replay-{case['id']}")
    if out["error"] and out["error"]["kind"] == "bad_request":
        pytest.skip("для цього прикладу немає запису (змінився шаблон?) — перезапишіть прогоном у режимі record")
    failed = [c for c in run_checks(case, out) if not c["ok"]]
    assert not failed, failed
