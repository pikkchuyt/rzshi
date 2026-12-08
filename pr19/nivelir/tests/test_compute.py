"""Обчислення — порівняння з розрахунками вручну (паспорт: 100 % збіг)."""

import pytest

from app.compute import compute, distribute, tolerance
from app.models import Benchmark, ParsedJournal, ParsedStation


def journal(stations, start=(None, None), end=(None, None), closed=False):
    return ParsedJournal(start=Benchmark(name=start[0], height_m=start[1]), end=Benchmark(name=end[0], height_m=end[1]),
                         closed_loop=closed, missing=[], unclear_stations=[],
                         stations=[ParsedStation(n=i + 1, back_point=None, fore_point=None, back_mm=a, fore_mm=b,
                                                 distance_m=d) for i, (a, b, d) in enumerate(stations)])


def test_open_traverse_between_benchmarks():
    # Ручний розрахунок: h = 691, 705, −729, 905; Σh = 1572; Σh_т = 153,905 − 152,340 = 1,565 м → f = +7 мм;
    # L = 255 м → f_доп = 50·√0,255 = 25,2 мм; v = −7·d/255 → −1,70 −1,92 −1,51 −1,87 → −2 −2 −1 −2.
    r = compute(journal([(1532, 841, 62), (1910, 1205, 70), (874, 1603, 55), (2140, 1235, 68)],
                        ("Рп12", 152.340), ("Рп15", 153.905)))
    assert [s.h_mm for s in r.stations] == [691, 705, -729, 905]
    assert (r.sum_h_mm, r.theoretical_mm, r.misclosure_mm) == (1572, 1565, 7)
    assert (r.tolerance_mm, r.tolerance_rule, r.length_km) == (25.2, "50√L", 0.255)
    assert [s.correction_mm for s in r.stations] == [-2, -2, -1, -2]
    assert sum(s.correction_mm for s in r.stations) == -7
    assert [p.height_m for p in r.points] == [153.029, 153.732, 153.002, 153.905]
    assert r.status == "ok"


def test_closed_loop_theoretical_zero():
    r = compute(journal([(2015, 1110, 50), (1840, 975, 45), (950, 2718, 60)], ("Рп1", 152.0), ("Рп1", None),
                        closed=True))
    assert r.theoretical_mm == 0 and r.misclosure_mm == 2
    assert r.points[-1].height_m == 152.0


def test_tolerance_by_station_count_without_distances():
    r = compute(journal([(1405, 987, None), (1622, 1310, None), (1188, 720, None), (950, 1540, None)],
                        ("Рп7", 98.415), ("Рп8", 99.027)))
    assert (r.misclosure_mm, r.tolerance_mm, r.tolerance_rule) == (-4, 20.0, "10√n")
    assert [s.correction_mm for s in r.stations] == [1, 1, 1, 1]


def test_exceeds_tolerance_no_corrections():
    r = compute(journal([(1532, 841, 62), (1910, 1250, 70), (874, 1603, 55), (2140, 1235, 68)],
                        ("Рп12", 152.340), ("Рп15", 153.905)))
    assert r.status == "exceeds_tolerance" and r.misclosure_mm == -38
    assert r.points == [] and all(s.correction_mm is None for s in r.stations)


@pytest.mark.parametrize("start,end,missing", [((None, None), ("Рп2", 10.0), "start_height"),
                                              (("Рп1", 10.0), ("Рп2", None), "end_height")])
def test_missing_heights(start, end, missing):
    r = compute(journal([(1500, 1400, 50)], start, end))
    assert r.status == "insufficient_data" and missing in r.missing
    assert r.sum_h_mm == 100 and r.misclosure_mm is None


def test_missing_reading_and_empty():
    r = compute(journal([(1500, None, 50)], ("Рп1", 10.0), ("Рп2", 10.1)))
    assert r.status == "insufficient_data" and "readings" in r.missing and r.sum_h_mm is None
    assert compute(journal([])).missing[0] == "readings"


def test_iv_class_requires_distances():
    r = compute(journal([(1500, 1400, None)], ("Рп1", 10.0), ("Рп2", 10.1)), level_class="IV")
    assert "distances" in r.missing and r.status == "insufficient_data"
    r = compute(journal([(1500, 1400, 1000)], ("Рп1", 10.0), ("Рп2", 10.1)), level_class="IV")
    assert (r.tolerance_mm, r.tolerance_rule) == (20.0, "20√L")


def test_params_override_heights_and_continuity_warning():
    j = journal([(1500, 1400, 50), (1300, 1250, 50)])
    j.stations[0].fore_point, j.stations[1].back_point = "ПК1", "ПК2"
    r = compute(j, start_height_m=100.0, end_height_m=100.150)
    assert r.misclosure_mm == 0 and r.status == "ok"
    assert any("розрив" in w for w in r.warnings)


def test_distribute_exact_sum():
    for total in (-7, 7, 0, 1, -13, 25):
        for weights in ([1, 1, 1], [62, 70, 55, 68], [5]):
            parts = distribute(total, weights)
            assert sum(parts) == total and len(parts) == len(weights)


def test_tolerance_rules():
    assert tolerance("technical", 1.0, 10) == (50.0, "50√L")
    assert tolerance("technical", None, 16) == (40.0, "10√n")
    assert tolerance("IV", None, 4) == (None, None)
