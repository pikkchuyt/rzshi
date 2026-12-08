"""Перевірки ПР5 без справжньої моделі ембедінгів.

Модель підміняється детермінованою заглушкою (мішок слів → хеш-вектор):
вона не «розуміє» синонімів, але дає справжні вектори потрібної форми —
досить, щоб перевірити поділ, індекс, збереження, фільтри, політику доступу
та обробку помилок веб-рівня. Якість семантичного пошуку перевіряє
compare/run_compare.py зі справжньою моделлю.

Запуск із папки pr5:   python -m pytest -q
"""

import hashlib
import re
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app import access, documents, embeddings, index, keyword, main  # noqa: E402

DIM = 64


def fake_encode(texts):
    out = np.zeros((len(texts), DIM), dtype=np.float32)
    for i, t in enumerate(texts):
        for w in re.findall(r"\w+", t.lower()):
            out[i, int(hashlib.md5(w.encode()).hexdigest(), 16) % DIM] += 1
    n = np.linalg.norm(out, axis=1, keepdims=True)
    n[n == 0] = 1
    return out / n


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    path = tmp_path_factory.mktemp("index")
    chunks = documents.load_chunks()
    vecs = fake_encode([embeddings.PASSAGE_PREFIX + documents.passage_text(c) for c in chunks])
    idx = index.build(chunks, vecs, embeddings.MODEL_NAME, extra=embeddings.describe())
    index.save(idx, path)
    return path


@pytest.fixture
def api(built, monkeypatch):
    monkeypatch.setattr(embeddings, "_encode", fake_encode)
    monkeypatch.setattr(index, "INDEX_DIR", built)
    monkeypatch.setattr(index, "load", lambda path=built, expect=None, _l=index.load: _l(built, expect))
    with TestClient(main.app) as c:
        yield c


def test_chunks_have_sources_metadata_and_bounded_size():
    chunks = documents.load_chunks()
    assert len({c.source for c in chunks}) == 16
    assert all(c.metadata.get("title") and c.metadata.get("heading") for c in chunks)
    assert max(len(c.text) for c in chunks) <= documents.CHUNK_SIZE
    table = [c for c in chunks if c.source == "сервісні-центри.md" and c.text.startswith("|")]
    assert len(table) >= 2 and all(c.text.splitlines()[0].startswith("| Місто") for c in table)


def test_passage_text_has_title_and_heading():
    c = next(c for c in documents.load_chunks() if "E3" in c.text)
    assert "Сіріус R10" in documents.passage_text(c) and "Коди помилок" in documents.passage_text(c)


def test_index_roundtrip_and_model_mismatch(built):
    idx = index.load(built, expect=embeddings.describe())
    assert len(idx) == idx.vectors.shape[0] and idx.extra["model"] == embeddings.MODEL_NAME
    with pytest.raises(index.IndexMismatch):
        index.load(built, expect={**embeddings.describe(), "model": "інша-модель"})
    with pytest.raises(index.IndexNotFound):
        index.load(built / "нема")


def test_search_sorted_and_filter_before_ranking(built):
    idx = index.load(built)
    q = fake_encode(["query: скидання до заводських налаштувань"])[0]
    hits = index.search(idx, q, top_k=5, threshold=None)
    assert [h.score for h in hits] == sorted([h.score for h in hits], reverse=True)
    hits = index.search(idx, q, top_k=3, filters={"product": "Альтаїр AX3"}, threshold=None)
    assert len(hits) == 3 and all(h.chunk.metadata["product"] == "Альтаїр AX3" for h in hits)
    with pytest.raises(index.FilterError):
        index.search(idx, q, filters={"colour": "red"})


def test_keyword_tokenizer_and_article():
    assert "or-x2-blk" in keyword.tokenize("Артикул OR-X2-BLK")
    assert keyword.tokenize("повернути")[0] == keyword.tokenize("повернення")[0]
    kw = keyword.build(documents.load_chunks())
    assert keyword.search(kw, "OR-X2-BLK")[0].chunk.source == "інструкція-навушники-оріон-x2.md"


def test_policy_blocks_internal_and_defaults_to_current():
    flt, notes = access.apply({})
    assert flt["audience"] == "клієнти" and flt["status"] == "чинний" and notes
    with pytest.raises(access.AccessDenied):
        access.apply({"audience": "персонал"})
    assert access.apply({"status": "архів"})[0]["status"] == "архів"


def test_api_never_returns_internal_docs(api):
    r = api.post("/api/search", json={"query": "скільки бонусів можна нарахувати як вибачення", "top_k": 20})
    assert r.status_code == 200
    for m in ("semantic", "keyword"):
        assert all(h["metadata"]["audience"] == "клієнти" for h in r.json()[m])
        assert all(h["metadata"]["status"] == "чинний" for h in r.json()[m])
    assert api.post("/api/search", json={"query": "бонуси", "filters": {"audience": "персонал"}}).status_code == 403


@pytest.mark.parametrize("payload,status", [
    ({"query": ""}, 422), ({"query": "x", "mode": "fuzzy"}, 422), ({"query": "x", "top_k": 0}, 422),
    ({"query": "x", "filters": {"colour": "red"}}, 422), ({"query": "x", "threshold": 5}, 422),
    ({"query": "x", "top_k": "багато"}, 422),
])
def test_api_errors_are_clear(api, payload, status):
    r = api.post("/api/search", json=payload)
    assert r.status_code == status and isinstance(r.json()["detail"], str)


def test_api_threshold_and_timings(api):
    r = api.post("/api/search", json={"query": "помилка E3", "threshold": 0.99}).json()
    assert r["semantic"] == [] and "semantic" in r["elapsed"] and "keyword" in r["elapsed"]


def test_starts_without_index(monkeypatch, tmp_path):
    monkeypatch.setattr(index, "INDEX_DIR", tmp_path)
    monkeypatch.setattr(index, "load", lambda path=tmp_path, expect=None, _l=index.load: _l(tmp_path, expect))
    with TestClient(main.app) as c:
        assert c.get("/api/status").json()["ready"] is False
        assert c.post("/api/search", json={"query": "доставка"}).status_code == 503
