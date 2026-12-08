"""Обчислення ходу технічного нівелювання — лише код, без моделі.

Позначення:

* перевищення на станції `h = a − b` (задній мінус передній відлік), мм;
* сума `Σh`; теоретична сума `Σh_т = H_кін − H_поч` (для замкненого ходу 0);
* нев'язка `f = Σh − Σh_т`;
* допуск: технічне нівелювання `f_доп = 50·√L` мм (L — довжина ходу в км,
  якщо відомі довжини всіх станцій), інакше `10·√n` мм (n — кількість
  станцій); IV клас — `20·√L` мм (довжини обов'язкові);
* поправки `v_i = −f·w_i / Σw`, де `w_i` — довжина станції (або 1, якщо
  довжин немає); округлення до мм із розподілом залишку, щоб `Σv = −f`
  точно;
* відмітки: `H_i = H_{i−1} + (h_i + v_i)/1000`.

`distance_m` — довжина станції (сума плечей), як її записують у журналі.

Поправки й відмітки рахуються лише для ходу в допуску: розкидати нев'язку,
що перевищує допуск, — приховати помилку вимірювань.
"""

from __future__ import annotations

import math

from .models import Benchmark, LevelingResult, ParsedJournal, PointOut, StationOut

READING_MIN, READING_MAX = 0, 4500


def tolerance(level_class: str, length_km: float | None, n: int) -> tuple[float | None, str | None]:
    if level_class == "IV":
        if length_km is None:
            return None, None
        return round(20 * math.sqrt(length_km), 1), "20√L"
    if length_km is not None:
        return round(50 * math.sqrt(length_km), 1), "50√L"
    if n > 0:
        return round(10 * math.sqrt(n), 1), "10√n"
    return None, None


def distribute(total: int, weights: list[float]) -> list[int]:
    """Розкласти ціле `total` пропорційно вагам на цілі, сума — рівно `total`
    (метод найбільших залишків; при рівних залишках — більша вага, потім
    пізніша станція)."""
    if not weights:
        return []
    s = sum(weights)
    raw = [total * w / s for w in weights]
    base = [math.trunc(x) for x in raw]
    rest = total - sum(base)
    step = 1 if rest > 0 else -1
    order = sorted(range(len(raw)), key=lambda i: (-abs(raw[i] - base[i]), -weights[i], -i))
    for i in order[:abs(rest)]:
        base[i] += step
    return base


def compute(parsed: ParsedJournal, *, level_class: str = "technical", start_height_m: float | None = None,
            end_height_m: float | None = None) -> LevelingResult:
    warnings: list[str] = []
    missing: list[str] = []
    stations = sorted(parsed.stations, key=lambda s: s.n)

    seen = set()
    for s in stations:
        if s.n in seen:
            warnings.append(f"номер станції {s.n} повторюється")
        seen.add(s.n)
    for prev, nxt in zip(stations, stations[1:]):
        if prev.fore_point and nxt.back_point and prev.fore_point != nxt.back_point:
            warnings.append(f"розрив ходу між станціями {prev.n} і {nxt.n}: {prev.fore_point} ≠ {nxt.back_point}")

    hs: list[int | None] = []
    for s in stations:
        if s.back_mm is None or s.fore_mm is None:
            hs.append(None)
        else:
            hs.append(s.back_mm - s.fore_mm)
    if not stations or any(h is None for h in hs):
        missing.append("readings")
    sum_h = sum(hs) if stations and all(h is not None for h in hs) else None  # type: ignore[arg-type]

    start = Benchmark(name=parsed.start.name,
                      height_m=start_height_m if start_height_m is not None else parsed.start.height_m)
    closed = parsed.closed_loop
    if closed:
        end = Benchmark(name=parsed.end.name or start.name, height_m=start.height_m)
    else:
        end = Benchmark(name=parsed.end.name,
                        height_m=end_height_m if end_height_m is not None else parsed.end.height_m)
    if start.height_m is None:
        missing.append("start_height")
    if not closed and end.height_m is None:
        missing.append("end_height")

    theoretical = None
    if closed:
        theoretical = 0
    elif start.height_m is not None and end.height_m is not None:
        theoretical = round((end.height_m - start.height_m) * 1000)
    misclosure = sum_h - theoretical if sum_h is not None and theoretical is not None else None

    dists = [s.distance_m for s in stations]
    length_km = round(sum(dists) / 1000, 4) if stations and all(d for d in dists) else None  # type: ignore[arg-type]
    tol, rule = tolerance(level_class, length_km, len(stations))
    if rule is None and stations:
        missing.append("distances")

    for code in parsed.missing:  # модель могла помітити те, чого код не бачить (наприклад, кінцеву точку)
        if code not in missing and code in ("end_point",):
            missing.append(code)

    status = "ok"
    if any(m in missing for m in ("readings", "start_height", "end_height", "distances")):
        status = "insufficient_data"
    elif misclosure is not None and tol is not None and abs(misclosure) > tol:
        status = "exceeds_tolerance"
        warnings.append(f"нев'язка {misclosure:+d} мм перевищує допуск ±{tol} мм — поправки не розподілено, "
                        "перевірте відліки або перевиміряйте хід")

    corrections: list[int | None] = [None] * len(stations)
    points: list[PointOut] = []
    if status == "ok" and misclosure is not None and start.height_m is not None:
        weights = [d or 1.0 for d in dists] if length_km is not None else [1.0] * len(stations)
        corrections = distribute(-misclosure, weights)  # type: ignore[assignment]
        height = start.height_m
        for i, s in enumerate(stations):
            height = round(height + (hs[i] + corrections[i]) / 1000, 3)  # type: ignore[operator]
            name = s.fore_point or (end.name if i == len(stations) - 1 and end.name else f"т.{s.n}")
            points.append(PointOut(name=name, height_m=height))

    for n in parsed.unclear_stations:
        warnings.append(f"станція {n}: запис неоднозначний — перевірте відліки")

    out = []
    for i, s in enumerate(stations):
        v = corrections[i]
        out.append(StationOut(n=s.n, back_point=s.back_point, fore_point=s.fore_point, back_mm=s.back_mm,
                              fore_mm=s.fore_mm, distance_m=s.distance_m, h_mm=hs[i], correction_mm=v,
                              h_corrected_mm=hs[i] + v if hs[i] is not None and v is not None else None))
    return LevelingResult(status=status, level_class=level_class, stations=out, points=points, start=start, end=end,
                          closed_loop=closed, sum_h_mm=sum_h, theoretical_mm=theoretical, misclosure_mm=misclosure,
                          tolerance_mm=tol, tolerance_rule=rule, length_km=length_km, missing=missing,
                          warnings=warnings, unclear_stations=list(parsed.unclear_stations))
