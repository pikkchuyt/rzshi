"""Структурований вихід: перевірка на написаних рукою невалідних відповідях
(без моделі) і наскрізний шлях «невалідно → повтор → invalid_output»."""

import json

import pytest

from app import orchestration, service
from app.models import ParsedJournal, provider_schema
from app.orchestration import OrchestrationError, validate
from app.rules_parser import parse

TEXT = "Рп1 Н=100,000\nст.1 з 1532 п 0841 62 м\nст.2 з 1200 п 1100 50 м\nРп2 Н=100,791"
GOOD = parse(TEXT).model_dump()


def dump(d):
    return json.dumps(d, ensure_ascii=False)


def test_good_output_passes():
    p = validate(dump(GOOD), TEXT)
    assert [s.back_mm for s in p.stations] == [1532, 1200]


def mutate(fn):
    d = json.loads(dump(GOOD))
    fn(d)
    return dump(d)


@pytest.mark.parametrize("raw,needle", [
    ("", "порожня"),
    ("   ", "порожня"),
    ("Ось ваш хід: станція 1 ...", "схемі"),                                 # текст замість структури
    (dump(GOOD)[:60], "схемі"),                                             # обірвана відповідь
    ("{\"stations\": [", "схемі"),                                          # зламана форма
    (mutate(lambda d: d.update(comment="ok")), "схемі"),                     # зайве поле
    (mutate(lambda d: d.pop("closed_loop")), "схемі"),                       # відсутнє поле
    (mutate(lambda d: d.update(missing=["weather"])), "схемі"),              # значення поза переліком
    (mutate(lambda d: d["stations"][0].update(extra=1)), "схемі"),           # зайве поле у вкладеному
    (mutate(lambda d: d["stations"][0].update(back_mm=9999)), "поза межами"),  # неможливий зміст
    (mutate(lambda d: d["stations"][0].update(back_mm=1582)), "відсутній у тексті"),  # вигаданий відлік
    (mutate(lambda d: d["stations"][1].update(n=1)), "повторюються"),
    (mutate(lambda d: d["start"].update(height_m=100.5)), "відсутня в тексті"),
    (mutate(lambda d: d["stations"][0].update(distance_m=70)), "відсутня в тексті"),
])
def test_invalid_outputs_rejected(raw, needle):
    with pytest.raises(ValueError) as exc:
        validate(raw, TEXT)
    assert needle in str(exc.value)


def test_number_forms():
    assert orchestration.number_in_text(841, "п 0841", "reading")
    assert orchestration.number_in_text(1247, "1,247", "reading")
    assert orchestration.number_in_text(1250, "1,25", "reading")
    assert not orchestration.number_in_text(1532, "15320", "reading")
    assert orchestration.number_in_text(152.34, "Н=152,340", "number")
    assert orchestration.number_in_text(62.0, "62 м", "number")


def test_schema_from_same_model_and_strict():
    schema = provider_schema()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(ParsedJournal.model_fields)
    assert "$ref" not in json.dumps(schema) and "$defs" not in schema
    station = schema["properties"]["stations"]["items"]
    assert station["additionalProperties"] is False and set(station["required"]) == {
        "n", "back_point", "fore_point", "back_mm", "fore_mm", "distance_m"}


def _scenario(meta_mock):
    """Підмінити відповідь підставного провайдера для кожної спроби оркестрації."""
    calls = {"n": 0}
    real = orchestration.gateway.call

    def fake(req, **kw):
        calls["n"] += 1
        req.metadata.update(meta_mock(calls["n"]))
        return real(req, **kw)
    return fake, calls


def test_invalid_then_retry_then_invalid_output(cfg, monkeypatch):
    cfg(cache_enabled=False)
    fake, calls = _scenario(lambda n: {"mock_output": "не JSON"})
    monkeypatch.setattr(orchestration.gateway, "call", fake)
    with pytest.raises(OrchestrationError) as exc:
        service.run_scenario(text=TEXT)
    assert exc.value.kind == "invalid_output" and calls["n"] == 2
    assert "не JSON" not in exc.value.message  # сирий текст моделі не йде на екран


def test_invalid_then_valid_on_retry(cfg, monkeypatch):
    cfg(cache_enabled=False)
    fake, calls = _scenario(lambda n: {"mock_output": "{}"} if n == 1 else {})
    monkeypatch.setattr(orchestration.gateway, "call", fake)
    out = service.run_scenario(text=TEXT)
    assert calls["n"] == 2 and out["result"].stations[0].back_mm == 1532


def test_invalid_output_api_status(client, cfg, monkeypatch):
    cfg(cache_enabled=False, mock_failure_rate=1.0, mock_failure_kind="wrong_schema")
    from tests.conftest import wait_run
    run = wait_run(client, client.post("/api/runs", json={"text": TEXT}).json()["id"])
    assert run["status"] == "failed" and run["error"]["kind"] == "invalid_output"
    assert run["result"] is None
