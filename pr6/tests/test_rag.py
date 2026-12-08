"""Перевірки ПР6 без справжніх моделей: заглушка ембедінгів (хеш-мішок слів)
і фальшивий клієнт LLM із заготовленими відповідями.

Запуск із папки pr6:   python -m pytest -q
"""

import hashlib
import json
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("LLM_BASE_URL", "http://fake")
os.environ.setdefault("LLM_API_KEY", "k")
os.environ.setdefault("LLM_MODEL", "fake-model")

from fastapi.testclient import TestClient  # noqa: E402

from app import documents, embeddings, index, keyword, llm, main, rag, retrieval  # noqa: E402

DIM = 128


def fake_encode(texts):
    out = np.zeros((len(texts), DIM), dtype=np.float32)
    for i, t in enumerate(texts):
        for w in re.findall(r"\w+", t.lower()):
            out[i, int(hashlib.md5(w.encode()).hexdigest(), 16) % DIM] += 1
    n = np.linalg.norm(out, axis=1, keepdims=True)
    n[n == 0] = 1
    return out / n


def completion(obj, finish="stop"):
    text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
    return SimpleNamespace(model="fake-model",
                           choices=[SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=finish)],
                           usage=SimpleNamespace(prompt_tokens=1200, completion_tokens=80))


class FakeLLM:
    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return completion(item)


@pytest.fixture(scope="module")
def idx():
    chunks = documents.load_chunks()
    vecs = fake_encode([embeddings.PASSAGE_PREFIX + documents.passage_text(c) for c in chunks])
    i = index.build(chunks, vecs, embeddings.MODEL_NAME, extra=embeddings.describe())
    return i, keyword.build(i.chunks)


@pytest.fixture(autouse=True)
def stubs(monkeypatch):
    monkeypatch.setattr(embeddings, "_encode", fake_encode)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    monkeypatch.setattr(index, "SIMILARITY_THRESHOLD", None)


def install(monkeypatch, *script):
    c = FakeLLM(script)
    monkeypatch.setattr(llm, "get_client", lambda: c)
    return c


@pytest.fixture
def api(idx, monkeypatch):
    with TestClient(main.app) as c:
        main.app.state.index, main.app.state.keyword_index = idx
        yield c


def ctx_has(context, text):
    return text in context


def test_internal_and_archive_never_reach_model(idx):
    i, kw = idx
    for q in ["Скільки бонусів оператор може нарахувати як вибачення?", "від якої суми безкоштовна доставка"]:
        r = retrieval.search(q, i, kw)
        assert all(h.chunk.metadata["audience"] == "клієнти" for h in r.hits)
        assert all(h.chunk.metadata["status"] == "чинний" for h in r.hits)


def test_archive_added_for_past_year_question(idx):
    i, kw = idx
    r = retrieval.search("Замовлення у 2025 році: від якої суми була безкоштовна доставка?", i, kw)
    assert any(h.chunk.metadata["status"] == "архів" for h in r.hits)
    ctx, _ = retrieval.build_context(r.hits, budget=5000, max_chunks=8)
    assert "АРХІВНА" in ctx


def test_context_respects_chunks_and_budget(idx):
    i, kw = idx
    hits = retrieval.search("повернення товару гроші", i, kw).hits
    text, sources = retrieval.build_context(hits, budget=400, max_chunks=3)
    assert 1 <= len(sources) <= 3 and retrieval.estimate_tokens(text) <= 400 + 10
    assert [s.ref for s in sources] == list(range(1, len(sources) + 1))
    for s in sources:
        assert s.chunk.text in text  # дослівно


def test_verify_catches_bad_refs_and_invented_numbers(idx):
    i, kw = idx
    hits = retrieval.search("повернення товару 14 днів", i, kw).hits
    _, sources = retrieval.build_context(hits, budget=3000)
    shown = {s.ref: s for s in sources}
    p = rag.verify({"answer": "Можна повернути [9].", "sources": [9], "coverage": "full"}, shown, "q")
    assert any("не було в контексті" in x for x in p) and any("немає жодного посилання" in x for x in p)
    p = rag.verify({"answer": "Протягом 99 днів [1].", "sources": [1], "coverage": "full"}, shown, "q")
    assert any("99" in x for x in p)


def test_below_threshold_does_not_call_model(api, monkeypatch):
    monkeypatch.setattr(index, "SIMILARITY_THRESHOLD", 0.99)
    c = install(monkeypatch)
    r = api.post("/api/ask", json={"question": "кредит на автомобіль"}).json()
    assert r["found"] is False and c.calls == [] and r["usage"] is None


def test_good_answer_with_sources(api, monkeypatch):
    c = install(monkeypatch, {"answer": "Товар можна повернути [1].", "sources": [1], "coverage": "full"})
    r = api.post("/api/ask", json={"question": "Скільки днів на повернення товару?"}).json()
    assert r["found"] is True and [s["ref"] for s in r["sources"]] == [1]
    assert r["retrieved"] and "generation" in r["elapsed"] and "retrieval" in r["elapsed"]
    msgs = c.calls[0]["messages"]
    # інструкція й контекст ідуть одним system-повідомленням (Gemini бачить лише останнє system)
    assert [m["role"] for m in msgs] == ["system", "user"] and "<context>" in msgs[0]["content"]
    assert msgs[0]["content"].index("<context>") > 0


def test_found_without_sources_is_retried_then_unverified(api, monkeypatch):
    bad = {"answer": "Звісно, можна.", "sources": [], "coverage": "full"}
    c = install(monkeypatch, bad, bad)
    r = api.post("/api/ask", json={"question": "Скільки днів на повернення товару?"}).json()
    assert r["found"] is False and r["answer"] == rag.UNVERIFIED and len(c.calls) == 2 and r["checks"]


def test_invalid_ref_fixed_on_retry(api, monkeypatch):
    install(monkeypatch, {"answer": "Так [7].", "sources": [7], "coverage": "full"},
            {"answer": "Так [1].", "sources": [1], "coverage": "full"})
    r = api.post("/api/ask", json={"question": "Скільки днів на повернення товару?"}).json()
    assert r["found"] is True and r["checks"] and r["usage"]["calls"] == 2


def test_none_coverage(api, monkeypatch):
    install(monkeypatch, {"answer": "У базі знань немає інформації про ціну.", "sources": [], "coverage": "none"})
    r = api.post("/api/ask", json={"question": "Скільки коштують навушники Оріон X2?"}).json()
    assert r["found"] is False and r["sources"] == []


@pytest.mark.parametrize("payload,status", [
    ({"question": ""}, 422), ({"question": "x" * 2000}, 422),
    ({"question": "бонуси", "filters": {"audience": "персонал"}}, 422),
    ({"question": "x", "filters": {"colour": "red"}}, 422), ({"q": 1}, 422),
])
def test_bad_requests(api, payload, status):
    r = api.post("/api/ask", json=payload)
    assert r.status_code == status and isinstance(r.json()["detail"], str)


def test_llm_errors_mapped(api, monkeypatch):
    import httpx
    import openai
    req = httpx.Request("POST", "http://fake")
    install(monkeypatch, *[openai.RateLimitError("q", response=httpx.Response(429, request=req), body=None)] * 3)
    assert api.post("/api/ask", json={"question": "повернення товару"}).status_code == 429
    install(monkeypatch, "не json", "теж не json")
    assert api.post("/api/ask", json={"question": "повернення товару"}).status_code == 502


def test_no_index(monkeypatch):
    with TestClient(main.app) as c:
        main.app.state.index = None
        main.app.state.index_error = "індекс не знайдено"
        assert c.post("/api/ask", json={"question": "доставка"}).status_code == 503


def test_reference_lists_are_not_numbers():
    """«[1, 2]» і «[1–3]» — посилання, а не числа у відповіді (справжній прогін: Q4/Q12/Q14)."""
    from app.rag import _numbers, _refs
    assert _refs("Від 2000 грн [1, 2]. Ще [4]; діапазон [1–3].") == {1, 2, 3, 4}
    assert _numbers("Від 2000 грн [1, 2], 3–5 днів [1–3].") == {"2000", "3", "5"}
