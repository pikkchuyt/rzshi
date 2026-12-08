"""Векторний індекс: зберігання векторів фрагментів і пошук найближчих.

Індекс — це вектори всіх фрагментів, самі фрагменти з метаданими й назва
моделі, якою вектори отримано. Він будується окремою командою
(`ingest.py`) і зберігається на диску, а застосунок при старті лише
читає його: перераховувати ембедінги колекції на кожен запуск — марна
трата часу, а на кожен запит — тим паче.

Веб-рівень (`app/main.py`) звертається сюди з вектором запиту й отримує
список влучень із оцінкою схожості. Звідки береться вектор — не справа
індексу; що показувати клієнтові — не його справа теж.

Функції нижче — заготовки. Реалізуйте їх самі, ухваливши рішення з
розділу 2 практичної роботи:

* яку міру схожості взяти й що зробити з векторами перед порівнянням;
* як шукати: перебір усіх векторів (для сотень фрагментів — цілком
  доречно) чи бібліотека наближеного пошуку;
* у якому вигляді зберігати індекс на диску і що обовʼязково покласти
  поруч із векторами, щоб потім не переплутати, чиї вони;
* де застосовувати фільтри за метаданими — до ранжування чи після — і що
  станеться з top-k у кожному з варіантів;
* що робити з кількома фрагментами одного документа у видачі;
* чи потрібен поріг схожості й звідки взяти його значення.
"""

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from dotenv import load_dotenv

from .documents import Chunk

load_dotenv()

INDEX_DIR = Path(os.getenv("INDEX_DIR") or Path(__file__).parent.parent / "index")
FORMAT_VERSION = 1

DEFAULT_TOP_K = int(os.getenv("SEARCH_TOP_K", "5"))
MAX_TOP_K = int(os.getenv("SEARCH_MAX_TOP_K", "20"))
_threshold = os.getenv("SIMILARITY_THRESHOLD", "").strip()
SIMILARITY_THRESHOLD: float | None = float(_threshold) if _threshold else None
# Скільки фрагментів одного документа може бути у видачі (0 — без обмеження).
MAX_PER_DOC = int(os.getenv("SEARCH_MAX_PER_DOC", "2"))

# Поля метаданих, за якими можна фільтрувати. Інші — помилка, а не
# «мовчки ігнорувати»: фільтр із одруківкою, який нічого не фільтрує,
# небезпечніший за зрозумілу відмову.
FILTER_FIELDS = ("category", "product", "audience", "status", "source")


class IndexError_(RuntimeError):
    """Базова помилка індексу (не плутати з вбудованим IndexError)."""


class IndexNotFound(IndexError_):
    pass


class IndexMismatch(IndexError_):
    """Індекс збудовано іншою моделлю / іншими префіксами."""


class FilterError(ValueError):
    pass


@dataclass
class Hit:
    """Одне влучення пошуку: фрагмент і оцінка його схожості із запитом."""

    chunk: Chunk
    score: float


@dataclass
class SearchIndex:
    """Індекс у памʼяті. `vectors[i]` відповідає `chunks[i]`, рядки нормалізовані."""

    chunks: list[Chunk]
    vectors: np.ndarray
    model_name: str
    extra: dict = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.chunks)


def docs_fingerprint(chunks: list[Chunk]) -> str:
    h = hashlib.sha256()
    for c in chunks:
        h.update(c.source.encode())
        h.update(c.text.encode())
    return h.hexdigest()[:16]


def build(chunks: list[Chunk], vectors: np.ndarray, model_name: str, extra: dict | None = None) -> SearchIndex:
    """Зібрати індекс; перевірити розміри; нормалізувати рядки (косинус = добуток)."""
    vectors = np.asarray(vectors, dtype=np.float32)
    if vectors.ndim != 2 or vectors.shape[0] != len(chunks):
        raise ValueError(f"векторів {vectors.shape}, а фрагментів {len(chunks)}")
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    meta = {"format": FORMAT_VERSION, "model": model_name, "dim": int(vectors.shape[1]),
            "chunks": len(chunks), "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "fingerprint": docs_fingerprint(chunks)}
    meta.update(extra or {})
    return SearchIndex(chunks, vectors / norms, model_name, meta)


def save(index: SearchIndex, path: Path = INDEX_DIR) -> None:
    """vectors.npy + chunks.json + meta.json; запис через тимчасові файли."""
    path.mkdir(parents=True, exist_ok=True)
    tmp_vec = path / "vectors.tmp.npy"
    np.save(tmp_vec, index.vectors)
    (path / "chunks.tmp.json").write_text(json.dumps(
        [{"text": c.text, "source": c.source, "metadata": c.metadata} for c in index.chunks],
        ensure_ascii=False, indent=1), encoding="utf-8")
    (path / "meta.tmp.json").write_text(json.dumps(index.extra, ensure_ascii=False, indent=2), encoding="utf-8")
    for name in ("vectors.npy", "chunks.json", "meta.json"):
        tmp = path / name.replace(".", ".tmp.", 1)
        os.replace(tmp, path / name)


def load(path: Path = INDEX_DIR, expect: dict | None = None) -> SearchIndex:
    """Прочитати індекс; `expect` — опис поточної моделі (embeddings.describe()).

    Якщо індекс збудовано іншою моделлю або з іншими префіксами — помилка:
    вектори різних моделей непорівнянні, а пошук мовчки повертав би сміття.
    """
    files = [path / n for n in ("vectors.npy", "chunks.json", "meta.json")]
    if not all(f.exists() for f in files):
        raise IndexNotFound(f"індекс не знайдено в {path} — виконайте python ingest.py")
    vectors = np.load(files[0])
    raw = json.loads(files[1].read_text(encoding="utf-8"))
    meta = json.loads(files[2].read_text(encoding="utf-8"))
    chunks = [Chunk(r["text"], r["source"], r["metadata"]) for r in raw]
    if len(chunks) != vectors.shape[0]:
        raise IndexMismatch("індекс пошкоджено: кількість векторів і фрагментів різна — перебудуйте")
    if expect:
        for key in ("model", "query_prefix", "passage_prefix"):
            if key in meta and key in expect and meta[key] != expect[key]:
                raise IndexMismatch(f"індекс збудовано з {key}={meta[key]!r}, а зараз налаштовано "
                                    f"{expect[key]!r} — перебудуйте: python ingest.py")
    return SearchIndex(chunks, vectors.astype(np.float32), meta.get("model", "?"), meta)


def check_filters(filters: dict | None) -> dict:
    """Перевірити фільтри: лише відомі поля, значення — рядок або список рядків."""
    clean: dict = {}
    for key, value in (filters or {}).items():
        if key not in FILTER_FIELDS:
            raise FilterError(f"невідоме поле фільтра «{key}»; доступні: {', '.join(FILTER_FIELDS)}")
        if value in (None, "", []):
            continue
        values = value if isinstance(value, list) else [value]
        if not all(isinstance(v, str) for v in values):
            raise FilterError(f"значення фільтра «{key}» має бути рядком або списком рядків")
        clean[key] = {v.strip().casefold() for v in values}
    return clean


def matches(chunk: Chunk, filters: dict) -> bool:
    for key, allowed in filters.items():
        value = chunk.source if key == "source" else str(chunk.metadata.get(key, ""))
        if value.strip().casefold() not in allowed:
            return False
    return True


def take_top(order, scores, chunks, top_k: int, threshold: float | None) -> list[Hit]:
    """Спільне для обох способів: поріг, обмеження на документ, top-k.

    Обмеження MAX_PER_DOC урізноманітнює видачу (не 5 розділів однієї
    інструкції), але не має її збіднювати: якщо дозволених документів
    мало (фільтр за товаром лишив один), видача добирається пропущеними
    фрагментами в порядку оцінки.
    """
    picked: list[int] = []
    skipped: list[int] = []
    per_doc: dict[str, int] = {}
    for i in order:
        if threshold is not None and float(scores[i]) < threshold:
            break
        src = chunks[i].source
        if MAX_PER_DOC and per_doc.get(src, 0) >= MAX_PER_DOC:
            skipped.append(i)
            continue
        per_doc[src] = per_doc.get(src, 0) + 1
        picked.append(i)
        if len(picked) >= top_k:
            break
    if len(picked) < top_k and skipped:
        picked = sorted(picked + skipped[: top_k - len(picked)], key=lambda i: -float(scores[i]))
    return [Hit(chunks[i], float(scores[i])) for i in picked]


def search(
    index: SearchIndex,
    query_vector: np.ndarray,
    top_k: int = DEFAULT_TOP_K,
    filters: dict | None = None,
    threshold: float | None = SIMILARITY_THRESHOLD,
) -> list[Hit]:
    """Повний перебір, косинусна схожість, фільтр ДО ранжування.

    Фільтр до ранжування: спершу відбираємо дозволені фрагменти, потім
    ранжуємо лише їх — тоді top-k заповнюється дозволеними, а не
    «top-5, з яких після фільтра лишився один». Для 130 фрагментів
    повний перебір — мікросекунди; ANN-бібліотека тут нічого не дає.
    """
    allowed = check_filters(filters)
    q = np.asarray(query_vector, dtype=np.float32).ravel()
    if q.shape[0] != index.vectors.shape[1]:
        raise IndexMismatch(f"розмірність запиту {q.shape[0]} ≠ розмірності індексу {index.vectors.shape[1]}")
    norm = np.linalg.norm(q) or 1.0
    scores = index.vectors @ (q / norm)
    mask = np.array([matches(c, allowed) for c in index.chunks], dtype=bool) if allowed else None
    if mask is not None:
        scores = np.where(mask, scores, -np.inf)
    order = np.argsort(-scores, kind="stable")
    if mask is not None:
        order = [i for i in order if mask[i]]
    return take_top(order, scores, index.chunks, max(1, min(top_k, MAX_TOP_K)), threshold)
