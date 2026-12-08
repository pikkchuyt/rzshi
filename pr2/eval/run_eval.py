"""Порівняння результату детектора з очікуваним вмістом набору.

Запуск із папки pr2:

    python eval/run_eval.py                  пороги за замовчуванням
    python eval/run_eval.py 0.25 0.5 0.7     власний перелік порогів

Для кожного зображення й кожного порога скрипт рахує, скільки обʼєктів
кожного класу очікувалося і скільки знайдено:

* знайдено менше, ніж очікувалося, — **пропуски**;
* знайдено більше — **зайві** (це або хибне спрацювання, або неправильний
  клас, або дубль — що саме, видно з рамок, тож остаточно вирішує людина);
* дві рамки, що сильно перекриваються, позначаються як **підозра на дубль**.

Скрипт користується тим самим модулем `app.detector`, що й веб-застосунок,
тобто оцінюється саме той код, який працює на сторінці.
"""

import json
import sys
from collections import Counter
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(EVAL_DIR.parent))

from app import detector  # noqa: E402

DEFAULT_THRESHOLDS = (0.10, 0.25, 0.50, 0.70)
OVERLAP_IOU = 0.45  # вище цього дві рамки вважаємо «про один і той самий обʼєкт»


def iou(a: dict, b: dict) -> float:
    """Частка перетину двох рамок від їхнього обʼєднання (0 — окремо, 1 — збіг)."""
    width = min(a["x2"], b["x2"]) - max(a["x1"], b["x1"])
    height = min(a["y2"], b["y2"]) - max(a["y1"], b["y1"])
    if width <= 0 or height <= 0:
        return 0.0
    intersection = width * height
    area_a = (a["x2"] - a["x1"]) * (a["y2"] - a["y1"])
    area_b = (b["x2"] - b["x1"]) * (b["y2"] - b["y1"])
    return intersection / (area_a + area_b - intersection)


def overlapping_pairs(objects: list[dict]) -> list[str]:
    pairs = []
    for i, first in enumerate(objects):
        for second in objects[i + 1:]:
            value = iou(first["box"], second["box"])
            if value >= OVERLAP_IOU:
                pairs.append(
                    f'{first["class_name"]} {first["confidence"]:.2f} / '
                    f'{second["class_name"]} {second["confidence"]:.2f} (IoU {value:.2f})'
                )
    return pairs


def compare(expected: list[str], objects: list[dict]) -> dict:
    want = Counter(expected)
    got = Counter(item["class_name"] for item in objects)
    missed = want - got   # Counter віднімає без відʼємних значень
    extra = got - want
    return {
        "expected": len(expected),
        "found": len(objects),
        "matched": sum((want & got).values()),
        "missed": dict(missed),
        "extra": dict(extra),
        "overlaps": overlapping_pairs(objects),
    }


def fmt(counter: dict) -> str:
    return ", ".join(f"{name}×{n}" for name, n in sorted(counter.items())) or "—"


def main() -> int:
    thresholds = tuple(float(arg) for arg in sys.argv[1:]) or DEFAULT_THRESHOLDS
    expected_path = EVAL_DIR / "expected.json"
    if not expected_path.exists():
        print("Немає eval/expected.json — скопіюйте expected.example.json і заповніть.")
        return 1

    entries = json.loads(expected_path.read_text(encoding="utf-8"))["images"]
    report = []

    for entry in entries:
        image_bytes = (EVAL_DIR / entry["file"]).read_bytes()
        print(f'\n{entry["file"]} — {entry["note"]}')
        print(f'  очікується: {fmt(Counter(entry["expected"]))}')

        for threshold in thresholds:
            result = detector.detect(image_bytes, confidence=threshold)
            summary = compare(entry["expected"], result["objects"])
            print(
                f'  поріг {threshold:.2f}: знайдено {summary["found"]}, збіглося '
                f'{summary["matched"]}/{summary["expected"]} | пропуски: {fmt(summary["missed"])} '
                f'| зайві: {fmt(summary["extra"])} | {result["inference_ms"]:.0f} мс'
            )
            for pair in summary["overlaps"]:
                print(f"      підозра на дубль: {pair}")
            report.append(
                {
                    "file": entry["file"],
                    "threshold": threshold,
                    "inference_ms": result["inference_ms"],
                    **summary,
                    "objects": result["objects"],
                }
            )

    print("\nПідсумок за порогами:")
    for threshold in thresholds:
        rows = [row for row in report if row["threshold"] == threshold]
        expected = sum(row["expected"] for row in rows)
        matched = sum(row["matched"] for row in rows)
        missed = sum(sum(row["missed"].values()) for row in rows)
        extra = sum(sum(row["extra"].values()) for row in rows)
        print(
            f"  поріг {threshold:.2f}: збіглося {matched}/{expected}, "
            f"пропусків {missed}, зайвих {extra}"
        )

    output = EVAL_DIR / "results.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nПовний результат із рамками: {output.relative_to(EVAL_DIR.parent)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
