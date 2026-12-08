"""Пошук за ключовими словами — точка порівняння для семантичного.

Той самий набір фрагментів, той самий формат влучень (`Hit`), ті самі
фільтри — інший спосіб ранжувати. Без цього модуля не буде з чим
порівнювати семантичний пошук, а без порівняння — не буде відповіді на
питання, чи він узагалі потрібен для цієї колекції.

Функції нижче — заготовки. Реалізуйте їх самі, ухваливши рішення:

* як розбивати текст на слова: що робити з регістром, розділовими
  знаками, апострофом у «звʼязок», числами й артикулами на кшталт
  `OR-X2-BLK`;
* чи зводити слова до основи — і чим, якщо так; без цього «повернути»
  й «повернення» для пошуку різні слова;
* чим ранжувати: кількістю збігів, TF-IDF, BM25 (пакет `rank_bm25`
  вже в залежностях);
* у яких одиницях оцінка й чи можна її порівнювати з оцінкою
  семантичного пошуку.
"""

import os
import re
from dataclasses import dataclass, field

import numpy as np
from rank_bm25 import BM25Okapi

from .documents import Chunk, passage_text
from .index import DEFAULT_TOP_K, MAX_TOP_K, Hit, check_filters, matches, take_top

# 1 — зводити слова до основи (просте відсікання закінчень), 0 — ні.
STEMMING = os.getenv("KEYWORD_STEMMING", "1").strip() not in ("0", "false", "no", "")

_APOSTROPHES = str.maketrans({"'": "ʼ", "’": "ʼ", "`": "ʼ", "‘": "ʼ"})
# Слово: літери/цифри; дефіс і апостроф усередині («OR-X2-BLK», «звʼязок»).
_WORD = re.compile(r"[0-9a-zа-щьюяґєії]+(?:[ʼ-][0-9a-zа-щьюяґєії]+)*", re.I)

STOPWORDS = {
    "і", "й", "та", "а", "але", "в", "у", "на", "з", "із", "зі", "до", "від", "за", "по", "про", "для", "як",
    "що", "це", "чи", "не", "ні", "так", "є", "його", "її", "їх", "ви", "вас", "ваш", "я", "мені", "мій",
    "він", "вона", "воно", "вони", "або", "якщо", "то", "ж", "же", "би", "б", "при", "під", "над", "через", "можна", "мене", "мої", "моє", "моя",
    "the", "a", "an", "of", "to", "and", "or", "is", "in", "on", "for",
}

# Найпоширеніші закінчення й суфікси української, від довших до коротших.
# Це не повноцінний стемер, а грубе відсікання: «повернення» → «поверн»,
# «повернути» → «поверн», «навушники» → «навушник». Помилки є
# («доставка»/«доставки» → «доставк» — добре; «код»/«коди» — «код»), але
# для BM25 важливо, щоб різні форми давали ОДНУ основу.
_ENDINGS = sorted("""
ування ювання ення ання іння уванн ення ість ості ості істю ами ями ові еві ого ому ими іми ою ею
ися ись ться ться ешся ишся ете ите уть ють ать ять ний ній на ня не ні ну ню но ну ий ій их іх
ам ям ах ях ом ем ів їв ти ть ла ло ли ує ює ав ив ов а я о е у ю і ї и й ь
""".split(), key=len, reverse=True)
_MIN_STEM = 4


def stem(word: str) -> str:
    if not STEMMING or len(word) <= _MIN_STEM or not re.search(r"[а-щьюяґєії]", word):
        return word
    for ending in _ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= _MIN_STEM - 1:
            word = word[: -len(ending)]
            break
    # другий прохід — кінцевий голосний основи («поверну-ти» → «поверн»)
    if len(word) > _MIN_STEM and word[-1] in "аеєиіїоуюяьй":
        word = word[:-1]
    return word


@dataclass
class KeywordIndex:
    """BM25 над тими самими фрагментами; токени зберігаємо для пояснення збігів."""

    chunks: list[Chunk]
    extra: dict = field(default_factory=dict)


def tokenize(text: str) -> list[str]:
    """Однакове розбиття для фрагментів і запиту.

    * нижній регістр, усі апострофи → «ʼ»;
    * артикул «OR-X2-BLK» дає і цілий токен, і частини («or», «x2», «blk»),
      щоб знаходився і повністю, і частиною («X2»);
    * службові слова відкидаються, решта — до основи (`stem`).
    """
    text = text.lower().translate(_APOSTROPHES).replace("*", "")
    out: list[str] = []
    for m in _WORD.finditer(text):
        word = m.group(0)
        if "-" in word:
            out.append(word)
            parts = word.split("-")
        else:
            parts = [word]
        for part in parts:
            if part in STOPWORDS:
                continue
            out.append(stem(part))
    return out


def build(chunks: list[Chunk]) -> KeywordIndex:
    """BM25Okapi (k1=1.5, b=0.75 — значення пакета) над `passage_text` фрагментів."""
    tokens = [tokenize(passage_text(c)) for c in chunks]
    return KeywordIndex(chunks, {"bm25": BM25Okapi(tokens), "tokens": tokens, "stemming": STEMMING})


def search(
    index: KeywordIndex,
    query: str,
    top_k: int = DEFAULT_TOP_K,
    filters: dict | None = None,
) -> list[Hit]:
    """BM25: оцінка ≥ 0, у власних одиницях (не порівнюється з косинусом).

    Фільтр — до ранжування, як у векторному пошуку. Фрагменти з нульовою
    оцінкою (жодного спільного слова) не повертаються. Поріг схожості тут
    не застосовується: він виведений для косинусної схожості.
    """
    allowed = check_filters(filters)
    q = tokenize(query)
    if not q:
        return []
    scores = np.asarray(index.extra["bm25"].get_scores(q), dtype=np.float64)
    if allowed:
        scores = np.where([matches(c, allowed) for c in index.chunks], scores, -np.inf)
    order = [i for i in np.argsort(-scores, kind="stable") if scores[i] > 0]
    return take_top(order, scores, index.chunks, max(1, min(top_k, MAX_TOP_K)), None)


def matched_terms(index: KeywordIndex, chunk_pos: int, query: str) -> list[str]:
    tokens = set(index.extra["tokens"][chunk_pos])
    return [t for t in tokenize(query) if t in tokens]
