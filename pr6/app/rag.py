"""Конвеєр відповіді за базою знань: від питання до відповіді з джерелами.

Це єдине місце, яке знає всі кроки послідовно: знайти фрагменти
(`retrieval.retrieve`), зібрати з них контекст (`retrieval.build_context`),
спитати модель (`llm.ask`), перевірити те, що вона повернула, і скласти
результат для веб-рівня. Модулі-учасники одне про одного не знають:
пошук не знає про модель, модель — про індекс, веб-рівень — ні про що з
цього.

Функція `answer` — заготовка. Порядок кроків очевидний; рішення — ні:

* що робити, коли пошук не повернув нічого придатного: не викликати
  модель і відповісти наперед заданим текстом, чи викликати все одно —
  і чому;
* чи довіряти полю «відповідь знайдено», яке заповнила сама модель, і
  чим його перевірити: наприклад, чи існують названі нею номери джерел
  серед показаних, чи не порожній їх перелік;
* що показувати як джерела: лише ті фрагменти, на які модель послалася,
  чи всі, які їй показали;
* що потрапляє в `retrieved` — те, що бачила модель, — і чи віддавати
  це користувачеві чи лише вам для налагодження;
* що рахувати окремо: час пошуку і час генерації — це різні витрати, і
  на сторінці вони показуються окремо.
"""

import logging
import re
import time
from dataclasses import dataclass, field

from . import llm, retrieval
from .index import Hit, SearchIndex
from .keyword import KeywordIndex
from .retrieval import Source

log = logging.getLogger("app.rag")

NOT_FOUND = ("У базі знань магазину немає інформації, щоб відповісти на це питання. "
             "Зверніться, будь ласка, до служби підтримки (пн–пт, 9:00–18:00).")
UNVERIFIED = ("Не вдалося підтвердити відповідь документами бази знань. Щоб не ввести вас в оману, "
              "передаю питання оператору служби підтримки.")


@dataclass
class Answer:
    """Результат конвеєра (див. опис полів у каркасі) + службові `checks` і `coverage`."""

    text: str
    found: bool
    sources: list[Source] = field(default_factory=list)
    retrieved: list[Hit] = field(default_factory=list)
    model: str | None = None
    elapsed: dict = field(default_factory=dict)
    usage: dict | None = None
    coverage: str = "none"
    checks: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    context: str = ""


# Посилання: [1], а також списки й діапазони, які модель пише сама: [1, 2], [1; 3], [1–3].
# Без цього «[1, 2]» читалося як числа 1 і 2 у тексті відповіді — і правильна відповідь
# відкидалась як «вигадка» (виявлено на справжньому прогоні, Q4/Q12/Q14).
_REF_RE = re.compile(r"\[(\d+(?:\s*[,;–-]\s*\d+)*)\]")


def _refs(text: str) -> set[int]:
    out: set[int] = set()
    for group in _REF_RE.findall(text):
        for part in re.split(r"\s*[,;]\s*", group):
            if re.search(r"[–-]", part):
                a, b = (int(x) for x in re.split(r"\s*[–-]\s*", part))
                out.update(range(min(a, b), max(a, b) + 1))
            else:
                out.add(int(part))
    return out
_NUM_RE = re.compile(r"\d[\d\s]*\d|\d")


def _numbers(text: str) -> set[str]:
    return {re.sub(r"\s", "", n) for n in _NUM_RE.findall(_REF_RE.sub(" ", text))}


def verify(data: dict, shown: dict[int, Source], question: str) -> list[str]:
    """Змістова перевірка відповіді моделі кодом. Повертає перелік проблем.

    * кожне посилання (у полі sources і в тексті [n]) — серед показаних;
    * coverage ≠ none ⇒ є хоча б одне чинне посилання;
    * кожне число у відповіді є в процитованих фрагментах (або в питанні).
      Число з непроцитованого фрагмента — хибне посилання; число, якого
      немає в жодному фрагменті, — вигадка.
    """
    problems = []
    refs = set(data["sources"]) | _refs(data["answer"])
    bad = sorted(r for r in refs if r not in shown)
    if bad:
        problems.append(f"посилання на джерела, яких не було в контексті: {bad}; показано лише [1]–[{max(shown)}]")
    good = [r for r in refs if r in shown]
    if data["coverage"] != "none" and not good:
        problems.append("coverage ≠ none, але немає жодного посилання на показаний фрагмент")
    if data["coverage"] != "none":
        src_text = {r: retrieval.label(r, s.chunk) + "\n" + s.chunk.text for r, s in shown.items()}
        cited_nums = set().union(*(_numbers(src_text[r]) for r in good)) if good else set()
        all_nums = set().union(*(_numbers(t) for t in src_text.values()))
        q_nums = _numbers(question)
        missing = sorted(_numbers(data["answer"]) - cited_nums - q_nums)
        invented = [n for n in missing if n not in all_nums]
        miscited = [n for n in missing if n in all_nums]
        if invented:
            problems.append(f"числа, яких немає в жодному фрагменті: {invented}")
        if miscited:
            problems.append(f"числа є в контексті, але не в процитованих фрагментах: {miscited} — додай правильні посилання")
    return problems


def answer(question: str, index: SearchIndex, keyword_index: KeywordIndex | None,
           filters: dict | None = None) -> Answer:
    """знайти → відібрати → контекст → модель → перевірка кодом (+1 повтор) → Answer."""
    started = time.perf_counter()
    found_hits = retrieval.search(question, index, keyword_index, filters)
    t_retrieval = time.perf_counter() - started
    elapsed = {"retrieval": round(t_retrieval, 4)}
    best = found_hits.best_semantic
    notes = list(found_hits.notes)
    if best is not None:
        notes.append(f"найкраща семантична схожість {best:.3f}"
                     + (f" (поріг {retrieval.vindex.SIMILARITY_THRESHOLD})" if retrieval.vindex.SIMILARITY_THRESHOLD is not None else ""))

    # Нічого придатного — модель НЕ викликаємо: це дешевше, швидше й не дає
    # моделі шансу відповісти «з голови». Ціна — питання, на яке відповідь
    # є, але схожість нижча за поріг, отримає відмову (поріг виведено в ПР5).
    if not found_hits.hits or found_hits.below_threshold:
        log.info("Відмова до виклику моделі: hits=%d best=%s", len(found_hits.hits), best)
        return Answer(NOT_FOUND, False, elapsed=elapsed, notes=notes + ["модель не викликалась"],
                      retrieved=found_hits.hits[:retrieval.CONTEXT_CHUNKS])

    context, sources = retrieval.build_context(found_hits.hits)
    shown = {s.ref: s for s in sources}
    t_gen = time.perf_counter()
    result = llm.ask(question, context)
    data = result["data"]
    usage = dict(result["usage"])
    calls = result["calls"]
    problems = verify(data, shown, question)
    if problems:
        log.warning("Перевірка посилань/фактів: %s — повтор", problems)
        retry = llm.ask(question, context, feedback="; ".join(problems), previous=result["raw"])
        calls += retry["calls"]
        usage = {k: usage[k] + retry["usage"][k] for k in usage}
        data = retry["data"]
        problems_after = verify(data, shown, question)
        checks = [f"1-ша відповідь: {p}" for p in problems] + [f"після повтору: {p}" for p in problems_after]
        problems = problems_after
    else:
        checks = []
    elapsed["generation"] = round(time.perf_counter() - t_gen, 3)
    usage["calls"] = calls

    retrieved = [Hit(s.chunk, s.score) for s in sources]  # те, що бачила модель
    if problems:
        log.error("Відповідь не пройшла перевірку після повтору: %s", problems)
        return Answer(UNVERIFIED, False, [], retrieved, result["model"], elapsed, usage, "none",
                      checks, notes, context)

    refs = sorted(set(data["sources"]) | _refs(data["answer"]))
    cited = [shown[r] for r in refs if r in shown]
    found = data["coverage"] != "none" and bool(cited)
    text = data["answer"]
    if data["coverage"] == "none":
        cited = []
        text = _REF_RE.sub("", text).strip() or NOT_FOUND
    return Answer(text, found, cited, retrieved, result["model"], elapsed, usage, data["coverage"],
                  checks, notes, context)
