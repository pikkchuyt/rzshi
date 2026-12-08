"""Відбір фрагментів для моделі та збирання контексту.

Між пошуком із ПР5 і мовною моделлю стоїть шар, якого в ПР5 не було: він
вирішує, *що саме* модель побачить. Пошук повертає влучення з оцінками —
стільки, скільки попросили; модель потребує тексту — обмеженого за
розміром, упорядкованого, з позначками джерел, на які вона зможе
послатися. Цей шар — тут.

Сам пошук сюди імпортується, а не переписується: `index.search` і
`keyword.search` — ваші модулі з ПР5. Веб-рівень сюди не звертається;
цей модуль викликає `app/rag.py`.

Функції нижче — заготовки. Реалізуйте їх самі, ухваливши рішення з
розділу 2 практичної роботи:

* яким пошуком добирати фрагменти — семантичним, за словами, обома
  (і як тоді злити дві видачі в одну);
* які фільтри накладає код **завжди**, незалежно від того, що просив
  користувач: аудиторія, статус документа;
* скільки фрагментів віддавати моделі, чи згортати кілька фрагментів
  одного документа й чи потрібен поріг «нижче — не віддавати»;
* у якому порядку ставити фрагменти в контекст і як їх позначати, щоб
  модель могла послатися на конкретний;
* як умістити контекст у бюджет і що відкидати, коли він не вміщується.
"""

import os
import re
import time
from dataclasses import dataclass, field

from dotenv import load_dotenv

from . import access, embeddings, index as vindex, keyword as kindex
from .documents import Chunk
from .index import Hit, SearchIndex
from .keyword import KeywordIndex

load_dotenv()


def _env(name: str, default: str) -> str:
    value = os.getenv(name)
    return default if value is None or not value.strip() else value.strip()


CONTEXT_CHUNKS = int(_env("RAG_CONTEXT_CHUNKS", "4"))
CONTEXT_BUDGET = int(_env("RAG_CONTEXT_BUDGET", "1500"))
# hybrid — семантичний + BM25, злиття за рангами (RRF); semantic; keyword.
RETRIEVAL_MODE = _env("RAG_RETRIEVAL", "hybrid")
# best_first — найкраще влучення першим; best_last — останнім (ближче до питання).
ORDER = _env("RAG_ORDER", "best_first")
SEARCH_TOP_K = int(_env("SEARCH_TOP_K", "8"))
RRF_K = 60
CHARS_PER_TOKEN = float(_env("LLM_CHARS_PER_TOKEN", "3.0"))
# Рік чинних правил: питання про попередні роки отримує й архівні редакції.
CURRENT_YEAR = int(_env("RAG_CURRENT_YEAR", time.strftime("%Y")))


@dataclass
class Source:
    """Джерело, показане моделі: `ref` — номер [n] у контексті."""

    ref: int
    chunk: Chunk
    score: float


@dataclass
class Retrieval:
    """Результат пошуку для конвеєра: влучення + те, з чого видно рішення."""

    hits: list[Hit]
    best_semantic: float | None = None
    below_threshold: bool = False
    filters: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    elapsed: float = 0.0


def estimate_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN) + 1


def _mandatory_filters(question: str, filters: dict | None) -> tuple[dict, list[str]]:
    """Фільтри, які код накладає ЗАВЖДИ (access.py з ПР5) + рішення щодо архіву.

    Архівні редакції: за замовчуванням не потрапляють до моделі (чинна
    відповідь не має змішуватися з застарілою). Якщо клієнт питає про
    період до поточного року («замовлення у 2025 році») — до контексту
    додаються й архівні, з явною позначкою дати й статусу.
    """
    years = [int(y) for y in re.findall(r"\b(20\d\d)\b", question)]
    wants_archive = any(y < CURRENT_YEAR for y in years)
    user = dict(filters or {})
    if wants_archive and not user.get("status"):
        user["status"] = ["чинний", "архів"]
    flt, notes = access.apply(user)
    if wants_archive and not (filters or {}).get("status"):
        notes = [f"питання про {min(years)} рік — до контексту додано архівні редакції з позначкою"]
    return flt, notes


def search(question: str, index: SearchIndex, keyword_index: KeywordIndex | None,
           filters: dict | None = None) -> Retrieval:
    started = time.perf_counter()
    flt, notes = _mandatory_filters(question, filters)
    sem_hits: list[Hit] = []
    kw_hits: list[Hit] = []
    best = None
    if RETRIEVAL_MODE in ("hybrid", "semantic"):
        vector = embeddings.embed_query(question)
        sem_hits = vindex.search(index, vector, top_k=SEARCH_TOP_K, filters=flt, threshold=None)
        best = sem_hits[0].score if sem_hits else None
    if RETRIEVAL_MODE in ("hybrid", "keyword") and keyword_index is not None:
        kw_hits = kindex.search(keyword_index, question, top_k=SEARCH_TOP_K, filters=flt)
    threshold = vindex.SIMILARITY_THRESHOLD
    below = RETRIEVAL_MODE != "keyword" and threshold is not None and (best is None or best < threshold)

    if RETRIEVAL_MODE == "hybrid":
        fused: dict[int, float] = {}
        by_id: dict[int, Chunk] = {}
        for hits in (sem_hits, kw_hits):
            for rank, h in enumerate(hits, 1):
                key = id(h.chunk)
                fused[key] = fused.get(key, 0.0) + 1.0 / (RRF_K + rank)
                by_id[key] = h.chunk
        # однакові обʼєкти Chunk в обох індексах (keyword будується з index.chunks)
        hits = [Hit(by_id[k], round(v, 5)) for k, v in sorted(fused.items(), key=lambda kv: -kv[1])]
    else:
        hits = sem_hits or kw_hits
    # семантичну оцінку зберігаємо для показу поруч з RRF
    sem_score = {id(h.chunk): h.score for h in sem_hits}
    for h in hits:
        h.semantic = sem_score.get(id(h.chunk))
    return Retrieval(hits[:SEARCH_TOP_K], best, below, flt, notes, time.perf_counter() - started)


def retrieve(query: str, index: SearchIndex, keyword_index: KeywordIndex | None,
             filters: dict | None = None) -> list[Hit]:
    """Влучення для моделі (порожньо — «у базі знань немає», зокрема нижче порога)."""
    result = search(query, index, keyword_index, filters)
    return [] if result.below_threshold else result.hits


def label(ref: int, chunk: Chunk) -> str:
    m = chunk.metadata
    status = "АРХІВНА редакція, не чинна" if m.get("status") == "архів" else "чинна"
    heading = m.get("heading") or ""
    head = f"«{m.get('title', chunk.source)}»" + (f" › {heading}" if heading and heading != m.get("title") else "")
    return f"[{ref}] {head} · редакція {m.get('updated', '?')} · {status}"


def build_context(hits: list[Hit], budget: int = CONTEXT_BUDGET,
                  max_chunks: int = CONTEXT_CHUNKS) -> tuple[str, list[Source]]:
    """Не більше `max_chunks` фрагментів у межах `budget` токенів.

    Беремо фрагменти за спаданням релевантності; той, що не вміщується,
    пропускаємо (а не обрізаємо — обрізаний фрагмент може втратити число
    чи умову) і пробуємо наступний. Нумерація [1..n] — у порядку
    релевантності; порядок у тексті — RAG_ORDER (best_first за
    замовчуванням). Текст фрагмента — дослівно.
    """
    chosen: list[Source] = []
    used = 0
    for hit in hits:
        if len(chosen) >= max_chunks:
            break
        block_tokens = estimate_tokens(label(len(chosen) + 1, hit.chunk) + "\n" + hit.chunk.text) + 4
        if used + block_tokens > budget:
            continue
        chosen.append(Source(len(chosen) + 1, hit.chunk, hit.score))
        used += block_tokens
    ordered = chosen if ORDER == "best_first" else list(reversed(chosen))
    text = "\n\n".join(f"{label(s.ref, s.chunk)}\n{s.chunk.text}" for s in ordered)
    return text, chosen
