"""Розбір журналу правилами — baseline без моделі.

Навіщо він у застосунку:

* точка відліку в оцінюванні (паспорт, «Навіщо тут AI»): скільки прикладів
  набору покриває код без моделі;
* сходинка погіршення (ПР18): модель недоступна, запобіжник розімкнений
  або AI вимкнено (`AI_ENABLED=false`) — хід усе одно розбирається, якщо
  записаний у звичному форматі; результат позначено `fallback`;
* основа підставного провайдера (ПР14): детермінований структурований вихід
  саме для поданого входу, а не одна й та сама відповідь.

Що розпізнає (рядок за рядком):

* репер з відміткою: `Рп12 Н=152,340`, `Рп7 (Н 98,415)`, `Рп1 152.000`;
* станцію: `ст.1 Рп12-ПК1 з 1532 п 0841 відст 62 м`,
  `1) задня 1405, передня 0987`, `1 2015 1110 50`, `1 | 1,247 | 0,982 | 40`;
* замкнений хід — слово «замкн».

Чого не розпізнає (і для чого модель): довільний порядок слів, відліки без
позначок серед інших чисел, пропущені номери, рукописні виправлення,
кілька станцій в одному рядку.
"""

from __future__ import annotations

import re

from .models import Benchmark, ParsedJournal, ParsedStation

POINT = r"(?:Рп|RP|Rp|ПК|PK|т\.?|Т\.?)\s*\d+[а-яa-z]?"
NUM_READING = r"\d[.,]\d{3}|\d{4}|\d{3}"

_bench_h = re.compile(rf"({POINT})[^\n\dНH]*?\(?\s*[НH]\s*[=:]?\s*(\d{{1,4}}[.,]\d{{1,3}})", re.I)
_bench_bare = re.compile(rf"^\s*({POINT})\s+(\d{{1,4}}[.,]\d{{3}})\b", re.I)
_points = re.compile(rf"({POINT})\s*(?:-|–|—|→|->)\s*({POINT})", re.I)
_labeled = re.compile(rf"\bз(?:адн\w*)?\.?\s*[:=]?\s*({NUM_READING})\b.*?\bп(?:еред\w*)?\.?\s*[:=]?\s*({NUM_READING})\b",
                      re.I)
_columns = re.compile(rf"^\s*(?:ст\.?\s*)?(\d{{1,3}})\s*[).]?\s*[|;\s]\s*({NUM_READING})\s*[|;\s]\s*({NUM_READING})"
                      r"(?:\s*[|;\s]\s*(\d{1,3}(?:[.,]\d+)?))?\s*$", re.I)
_station_no = re.compile(r"(?:ст(?:анція)?\.?\s*|^\s*)(\d{1,3})\s*[).]?", re.I)
_distance = re.compile(r"(?:відст\w*\.?\s*|d\s*=\s*)(\d{1,3}(?:[.,]\d+)?)\s*м?|\b(\d{1,3}(?:[.,]\d+)?)\s*м\b", re.I)


def reading_mm(token: str) -> int:
    token = token.strip()
    if "," in token or "." in token:
        return round(float(token.replace(",", ".")) * 1000)
    return int(token)


def _num(token: str) -> float:
    return float(token.replace(",", "."))


def _norm_point(p: str) -> str:
    return re.sub(r"\s+", "", p)


def parse(text: str) -> ParsedJournal:
    benches: list[tuple[str, float]] = []
    stations: list[ParsedStation] = []
    closed = bool(re.search(r"замкн", text, re.I))
    seen_station = False
    bench_after: list[tuple[str, float]] = []
    for line in text.splitlines():
        line_benches = [(_norm_point(m.group(1)), _num(m.group(2))) for m in _bench_h.finditer(line)]
        bare = _bench_bare.match(line)
        if bare and not _columns.match(line):
            line_benches.append((_norm_point(bare.group(1)), _num(bare.group(2))))

        back = fore = None
        dist = None
        n = None
        m = _labeled.search(line)
        c = _columns.match(line)
        if m:
            back, fore = reading_mm(m.group(1)), reading_mm(m.group(2))
            no = _station_no.search(line)
            n = int(no.group(1)) if no else None
            tail = line[m.end():]
            d = _distance.search(tail) or re.search(r"\b(\d{1,3})\s*$", tail)
            if d:
                dist = _num(next(g for g in d.groups() if g))
        elif c:
            n = int(c.group(1))
            back, fore = reading_mm(c.group(2)), reading_mm(c.group(3))
            dist = _num(c.group(4)) if c.group(4) else None

        if back is not None:
            seen_station = True
            pts = _points.search(line)
            stations.append(ParsedStation(
                n=n or len(stations) + 1,
                back_point=_norm_point(pts.group(1)) if pts else None,
                fore_point=_norm_point(pts.group(2)) if pts else None,
                back_mm=back, fore_mm=fore, distance_m=dist))
        if line_benches:
            (bench_after if seen_station else benches).extend(line_benches)

    start_name = stations[0].back_point if stations and stations[0].back_point else None
    end_name = stations[-1].fore_point if stations and stations[-1].fore_point else None
    start = Benchmark(name=start_name, height_m=None)
    end = Benchmark(name=end_name, height_m=None)
    all_benches = benches + bench_after
    if all_benches:
        first = all_benches[0]
        start = Benchmark(name=start_name or first[0], height_m=first[1])
        if not start_name or start_name == first[0]:
            start = Benchmark(name=first[0], height_m=first[1])
        last = next((b for b in reversed(all_benches) if b is not first), None)
        if last and (end_name is None or last[0] == end_name):
            end = Benchmark(name=last[0], height_m=last[1])
    if closed:
        end = Benchmark(name=start.name, height_m=start.height_m)
    missing = [] if stations else ["readings"]
    return ParsedJournal(start=start, end=end, closed_loop=closed, stations=stations, missing=missing,
                         unclear_stations=[])
