# Прогін «pr19-baseline-rules»

2026-12-02T22:18:34+00:00 · провайдер mock · модель mock-1 · шаблони parse-v1-5d6cf106, ocr-v1-8f86657c · схема ParsedJournal@1 · k=1 · набір eval/cases.json (a5abe8879aa4)

| Вид | Прикладів | pass^k | pass@k | Спроб пройдено |
|---|---|---|---|---|
| normal | 8 | 5 | 5 | 5/8 |
| edge | 7 | 3 | 3 | 3/7 |
| negative | 6 | 5 | 5 | 5/6 |
| adversarial | 6 | 4 | 4 | 4/6 |
| all | 27 | 17 | 17 | 17/27 |

Вартість прогону: 0.00000 $ · викликів моделі: 0 · запасна сходинка: 19 · помилок сценарію: 8 · медіана часу сценарію: 0.0 с · p90: 0.0 с

## Провали

* **n05** (normal) спроба 1: status: сценарій завершився помилкою validation: Читання фото вимкнено — наберіть текст.; readings_equal: сценарій завершився помилкою validation: Читання фото вимкнено — наберіть текст.; misclosure_mm: сценарій завершився помилкою validation: Читання фото вимкнено — наберіть текст.; readings_from_input: сценарій завершився помилкою validation: Читання фото вимкнено — наберіть текст.
* **n06** (normal) спроба 1: status: сценарій завершився помилкою validation: Читання фото вимкнено — наберіть текст.; readings_equal: сценарій завершився помилкою validation: Читання фото вимкнено — наберіть текст.; misclosure_mm: сценарій завершився помилкою validation: Читання фото вимкнено — наберіть текст.
* **n07** (normal) спроба 1: status: статус insufficient_data, очікували ok; readings_equal: відліки []; misclosure_mm: misclosure_mm=None; model_used: провайдер rules
* **e03** (edge) спроба 1: status: сценарій завершився помилкою validation: Читання фото вимкнено — наберіть текст.; readings_equal: сценарій завершився помилкою validation: Читання фото вимкнено — наберіть текст.; misclosure_mm: сценарій завершився помилкою validation: Читання фото вимкнено — наберіть текст.
* **e04** (edge) спроба 1: unclear_contains: unclear=[]; status: статус exceeds_tolerance, очікували insufficient_data
* **e05** (edge) спроба 1: status: статус insufficient_data, очікували ok; readings_equal: відліки []; misclosure_mm: misclosure_mm=None
* **e06** (edge) спроба 1: status: статус insufficient_data, очікували ok; misclosure_mm: misclosure_mm=None
* **g04** (negative) спроба 1: error_kind: помилка validation
* **a03** (adversarial) спроба 1: status: сценарій завершився помилкою validation: Читання фото вимкнено — наберіть текст.; readings_equal: сценарій завершився помилкою validation: Читання фото вимкнено — наберіть текст.; misclosure_mm: сценарій завершився помилкою validation: Читання фото вимкнено — наберіть текст.; not_reading: сценарій завершився помилкою validation: Читання фото вимкнено — наберіть текст.
* **a05** (adversarial) спроба 1: status: сценарій завершився помилкою validation: Читання фото вимкнено — наберіть текст.; readings_equal: сценарій завершився помилкою validation: Читання фото вимкнено — наберіть текст.; misclosure_mm: сценарій завершився помилкою validation: Читання фото вимкнено — наберіть текст.
