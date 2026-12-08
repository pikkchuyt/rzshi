"""Колекція документів: читання, метадані, поділ на фрагменти.

Це єдине місце, яке знає, як влаштовані файли в `docs/`: де в них
метадані, як розмічено текст, за якими межами його ділити. Решта
застосунку працює з готовими фрагментами (`Chunk`) і не читає файлів.

Розбір блоку метаданих реалізовано: це формат файлів, а не предмет
роботи. Поділ на фрагменти — заготовка: розмір, межі, перекриття і те,
що саме потрапляє в кожен фрагмент, — рішення з розділу 2 практичної
роботи.
"""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DOCS_DIR = Path(__file__).parent.parent / "docs"

# Параметри поділу — відправна точка, а не рекомендація. У чому їх
# рахувати (символи, слова, токени моделі) і як застосовувати, коли
# ділите за заголовками, — ваше рішення.
CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "600"))
CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "100"))


@dataclass
class Chunk:
    """Фрагмент документа — одиниця індексування й пошуку.

    `text` — те, що перетворюється на вектор і показується в результатах.
    `source` — імʼя файлу, з якого взято фрагмент.
    `metadata` — поля з блоку метаданих файлу (title, category, product,
    audience, updated, status) плюс те, що ви вирішите додати самі:
    заголовок розділу, порядковий номер фрагмента, позицію в документі.
    Фільтри пошуку працюють саме з цим словником.
    """

    text: str
    source: str
    metadata: dict = field(default_factory=dict)


def parse_front_matter(raw: str) -> tuple[dict, str]:
    """Відокремити блок метаданих від тексту документа.

    Блок — рядки `ключ: значення` між двома рядками `---` на початку
    файлу. Повертає словник метаданих і решту тексту. Порожні значення
    (`product:` без нічого) стають порожнім рядком. Якщо блоку немає —
    порожній словник і текст як є.
    """
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, raw
    metadata: dict = {}
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            body = "\n".join(lines[i + 1:]).lstrip("\n")
            return metadata, body
        if ":" in line:
            key, _, value = line.partition(":")
            metadata[key.strip()] = value.strip()
    return {}, raw


def load_documents(docs_dir: Path = DOCS_DIR) -> list[tuple[str, dict, str]]:
    """Прочитати всі документи колекції.

    Повертає список трійок (імʼя файлу, метадані, текст) для кожного
    `*.md` у папці, крім `README.md` — він описує колекцію, а не є її
    частиною. Порядок — за іменем файлу, щоб індекс будувався однаково
    від запуску до запуску.
    """
    documents = []
    for path in sorted(docs_dir.glob("*.md")):
        if path.name.lower() == "readme.md":
            continue
        metadata, body = parse_front_matter(path.read_text(encoding="utf-8"))
        documents.append((path.name, metadata, body))
    return documents


HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")


def _sections(text: str) -> list[tuple[str, str]]:
    """Поділити документ на розділи за заголовками `##` (заголовок, тіло).

    Заголовок першого рівня — назва документа, вона й так є в метаданих;
    текст до першого `##` (вступ) стає розділом із заголовком документа.
    """
    sections: list[tuple[str, list[str]]] = [("", [])]
    for line in text.splitlines():
        m = HEADING_RE.match(line)
        if m and len(m.group(1)) == 1:
            continue
        if m and len(m.group(1)) >= 2:
            sections.append((m.group(2).strip(), []))
            continue
        sections[-1][1].append(line)
    out = []
    for heading, lines in sections:
        body = "\n".join(lines).strip()
        if body:
            out.append((heading, body))
    return out


def _blocks(body: str) -> list[str]:
    """Неподільні блоки розділу: абзаци, пункти списку, таблиці.

    Пункт списку разом із рядками-продовженнями — один блок (код помилки
    «E3 — контейнер не встановлено» не розірветься). Таблиця — один блок,
    який за потреби ділиться за рядками з повтором шапки (`_split_table`).
    """
    blocks: list[str] = []
    current: list[str] = []
    kind = None  # "para" | "list" | "table"

    def flush():
        nonlocal current, kind
        if current:
            blocks.append("\n".join(current).strip())
        current, kind = [], None

    for line in body.splitlines():
        stripped = line.strip()
        if not stripped:
            if kind != "table":
                flush()
            else:
                flush()
            continue
        if stripped.startswith("|"):
            if kind != "table":
                flush()
                kind = "table"
            current.append(stripped)
        elif re.match(r"^([-*]|\d+\.)\s+", stripped):
            flush()
            kind = "list"
            current.append(stripped)
        else:
            if kind == "table":
                flush()
            if kind is None:
                kind = "para"
            current.append(stripped)
    flush()
    return [b for b in blocks if b]


def _split_table(table: str, limit: int) -> list[str]:
    """Поділити таблицю на шматки ≤ limit символів, повторюючи шапку.

    Рядок таблиці без шапки («Полтава | вул. Європейська, 62 | …») втрачає
    сенс колонок — тому шапка йде в кожен шматок.
    """
    rows = table.splitlines()
    header = rows[:2] if len(rows) > 1 and set(rows[1].replace("|", "").strip()) <= set("-: ") else rows[:1]
    body = rows[len(header):]
    pieces, current = [], []
    for row in body:
        candidate = "\n".join(header + current + [row])
        if current and len(candidate) > limit:
            pieces.append("\n".join(header + current))
            current = []
        current.append(row)
    if current or not pieces:
        pieces.append("\n".join(header + current))
    return pieces


def _window(blocks: list[str], limit: int, overlap: int) -> list[str]:
    """Скласти блоки в шматки ≤ limit символів з перекриттям ≈ overlap.

    Межі — лише між блоками: абзац чи пункт списку не розрізається. Блок,
    довший за limit сам по собі, ділиться за реченнями. Перекриття —
    останній блок попереднього шматка, якщо він не довший за overlap.
    """
    units: list[str] = []
    for block in blocks:
        if block.startswith("|"):
            units.extend(_split_table(block, limit))
        elif len(block) > limit:
            sentences = re.split(r"(?<=[.!?…])\s+", block)
            buf = ""
            for sentence in sentences:
                if buf and len(buf) + 1 + len(sentence) > limit:
                    units.append(buf)
                    buf = sentence
                else:
                    buf = f"{buf} {sentence}".strip()
            if buf:
                units.append(buf)
        else:
            units.append(block)

    pieces: list[str] = []
    current: list[str] = []
    for unit in units:
        size = sum(len(u) + 2 for u in current) + len(unit)
        if current and size > limit:
            pieces.append("\n\n".join(current))
            tail = current[-1]
            current = [tail] if (overlap and len(tail) <= overlap and not tail.startswith("|")) else []
        current.append(unit)
    if current:
        pieces.append("\n\n".join(current))
    return pieces


def split(text: str, source: str, metadata: dict) -> list[Chunk]:
    """Поділити текст документа на фрагменти.

    Рішення:

    * межі — розділи `##`: у цій колекції розділ — це одна тема («Коди
      помилок», «Вартість доставки»), і саме його хоче побачити клієнт;
    * розділ, довший за CHUNK_SIZE символів, ділиться за абзацами / пунктами
      списку / рядками таблиці (з повтором шапки), з перекриттям в один
      короткий блок (≤ CHUNK_OVERLAP символів);
    * розмір у символах: 600 символів української ≈ 150–250 токенів моделі,
      з запасом менше межі e5 (512 токенів), і досить, щоб уміщати цілий
      розділ інструкції або 3–4 коди помилок;
    * у тексті фрагмента лишається сам уривок (його бачить користувач), а
      назва документа й заголовок розділу — в метаданих (`title`,
      `heading`) і додаються до тексту для кодування (`passage_text`):
      «Утримуйте кнопку 10 секунд» без назви товару не каже, про який
      пристрій ідеться.
    """
    chunks: list[Chunk] = []
    doc_title = metadata.get("title", source)
    for heading, body in _sections(text):
        pieces = _window(_blocks(body), CHUNK_SIZE, CHUNK_OVERLAP)
        for part, piece in enumerate(pieces, 1):
            meta = dict(metadata)
            meta.update({
                "title": doc_title,
                "heading": heading or doc_title,
                "chunk": len(chunks) + 1,
                "part": f"{part}/{len(pieces)}" if len(pieces) > 1 else "",
            })
            chunks.append(Chunk(text=piece, source=source, metadata=meta))
    return chunks


def passage_text(chunk: Chunk) -> str:
    """Текст, який іде в модель ембедінгів і в індекс за словами.

    Назва документа й заголовок розділу + сам уривок. Вектор фрагмента
    «Коди помилок» тоді «знає», що це пилосос «Сіріус R10»; а товар у
    назві розрізняє чотири майже однакові розділи «Скидання налаштувань».
    """
    title = chunk.metadata.get("title", chunk.source)
    heading = chunk.metadata.get("heading", "")
    head = title if not heading or heading == title else f"{title}. {heading}"
    return f"{head}\n{chunk.text}"


def load_chunks(docs_dir: Path = DOCS_DIR) -> list[Chunk]:
    """Прочитати колекцію й повернути всі її фрагменти."""
    chunks: list[Chunk] = []
    for source, metadata, body in load_documents(docs_dir):
        chunks.extend(split(body, source, metadata))
    return chunks
