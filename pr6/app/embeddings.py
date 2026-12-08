"""Модуль ембедінгів: єдине місце застосунку, яке знає, яка модель
перетворює текст на вектор і як її викликати.

Індекс (`app/index.py`) і веб-рівень (`app/main.py`) отримують звідси
готові вектори й не знають, локальна це модель чи API. Замінивши модель
тут, ви не змінюєте решту коду — але маєте перебудувати індекс: вектори
різних моделей непорівнянні.

Функції нижче — заготовки. Реалізуйте їх самі, ухваливши рішення з
розділу 2 практичної роботи:

* яку модель узяти й чому саме її: мови, розмірність, довжина входу,
  розмір, швидкість на CPU;
* чи потрібні моделі префікси для запиту й для тексту (у деяких моделей
  запит і документ кодуються по-різному — дивіться картку моделі);
* чи нормалізувати вектори і де — тут чи в індексі;
* як кодувати кілька сотень фрагментів: по одному чи пакетами.

Назва моделі читається з `.env`; значення за замовчуванням — відправна
точка, а не рекомендація.
"""

import os
from functools import lru_cache

import numpy as np
from dotenv import load_dotenv

load_dotenv()

# Назва моделі ембедінгів. Для локальної моделі — ідентифікатор на
# Hugging Face Hub; для моделі через API — назва в провайдера.
MODEL_NAME = os.getenv("EMBEDDING_MODEL", "intfloat/multilingual-e5-small")

# local — sentence-transformers на своєму CPU; api — OpenAI-сумісний
# ендпоінт (ключ і адреса — як у ПР3).
BACKEND = os.getenv("EMBEDDING_BACKEND", "local").strip() or "local"
BATCH_SIZE = int(os.getenv("EMBEDDING_BATCH_SIZE", "32"))


def _default_prefixes(model: str) -> tuple[str, str]:
    """Префікси за карткою моделі.

    Моделі сімейства E5 навчено на парах «query: …» / «passage: …»; без
    префіксів якість помітно падає (картка intfloat/multilingual-e5-*).
    Моделям sentence-transformers paraphrase-*/MiniLM префікси не потрібні.
    """
    name = model.lower()
    if "e5" in name:
        return "query: ", "passage: "
    return "", ""


_q, _p = _default_prefixes(MODEL_NAME)
# Явне значення в .env має перевагу; "none" — вимкнути префікс (для порівняння).
QUERY_PREFIX = os.getenv("EMBEDDING_QUERY_PREFIX") or _q
PASSAGE_PREFIX = os.getenv("EMBEDDING_PASSAGE_PREFIX") or _p
if QUERY_PREFIX.lower() == "none":
    QUERY_PREFIX = ""
if PASSAGE_PREFIX.lower() == "none":
    PASSAGE_PREFIX = ""


class EmbeddingError(RuntimeError):
    """Модель недоступна: не встановлено пакет, не завантажилися ваги, збій API."""


@lru_cache(maxsize=1)
def get_model():
    """Повернути готову до роботи модель (або клієнт API) — один раз на процес.

    Локальна модель вантажиться секунди й займає сотні мегабайт памʼяті,
    тому кешується. При першому запуску ваги завантажуються з Hugging Face
    (~470 МБ для e5-small) і далі беруться з локального кешу.
    """
    if BACKEND == "api":
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise EmbeddingError("для EMBEDDING_BACKEND=api потрібен пакет openai") from exc
        base_url, key = os.getenv("LLM_BASE_URL"), os.getenv("LLM_API_KEY")
        if not (base_url and key):
            raise EmbeddingError("для EMBEDDING_BACKEND=api задайте LLM_BASE_URL і LLM_API_KEY")
        return OpenAI(base_url=base_url, api_key=key, timeout=30)
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise EmbeddingError("не встановлено sentence-transformers: pip install -r requirements.txt") from exc
    try:
        return SentenceTransformer(MODEL_NAME, device="cpu")
    except Exception as exc:  # noqa: BLE001 — мережа, відсутні ваги, невідома модель
        raise EmbeddingError(f"не вдалося завантажити модель {MODEL_NAME}: {exc}") from exc


def _normalize(vectors: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (vectors / norms).astype(np.float32)


def _encode(texts: list[str]) -> np.ndarray:
    model = get_model()
    if BACKEND == "api":
        out = []
        for i in range(0, len(texts), BATCH_SIZE):
            resp = model.embeddings.create(model=MODEL_NAME, input=texts[i:i + BATCH_SIZE])
            out.extend(item.embedding for item in resp.data)
        return _normalize(np.asarray(out, dtype=np.float32))
    vectors = model.encode(texts, batch_size=BATCH_SIZE, normalize_embeddings=True,
                           convert_to_numpy=True, show_progress_bar=len(texts) > 64)
    return np.asarray(vectors, dtype=np.float32)


def embed_passages(texts: list[str]) -> np.ndarray:
    """Вектори фрагментів (пакетами по BATCH_SIZE), нормалізовані до довжини 1.

    Нормалізуємо тут, а не в індексі: тоді скалярний добуток = косинусна
    схожість, і індекс не мусить знати, звідки вектори.
    """
    if not texts:
        return np.zeros((0, 0), dtype=np.float32)
    return _encode([PASSAGE_PREFIX + t for t in texts])


def embed_query(text: str) -> np.ndarray:
    """Вектор запиту тієї самої моделі, з префіксом запиту (для E5 — «query: »)."""
    return _encode([QUERY_PREFIX + text])[0]


def describe() -> dict:
    """Що зберегти в індексі, щоб потім не переплутати, чиї вектори."""
    return {"model": MODEL_NAME, "backend": BACKEND,
            "query_prefix": QUERY_PREFIX, "passage_prefix": PASSAGE_PREFIX}
