# API-контракти

Повний машинний опис — `docs/openapi.json` (породжується з коду командою
`python -m eval.openapi_dump`; тест `tests/test_contract.py` порівнює його з
поточним). Моделі даних — `app/models.py`.

## Загальне

* Формат — JSON, UTF-8. Кожна відповідь має заголовок `X-Request-ID`
  (приймається вхідний `X-Request-ID` з `[A-Za-z0-9-]{1,40}`, інакше
  створюється новий).
* Власник — cookie `nv_owner` (видається автоматично). Чужий хід — `404`.
* Доступ — якщо задано `APP_ACCESS_TOKEN`, маршрути `/api/runs*` вимагають
  `Authorization: Bearer <код>` або cookie з `POST /api/login`; без нього —
  `401 forbidden`. `GET /api/health`, `GET /api/config`, `/` — відкриті.

## Єдиний формат помилки

```json
{"error": {"kind": "validation", "message": "Текст довший за 6000 символів.",
           "retryable": false, "request_id": "a1b2c3d4e5f6",
           "fields": [{"field": "text", "message": "Текст довший за 6000 символів."}]}}
```

| `kind` | HTTP | `retryable` | Коли |
|---|---|---|---|
| `validation` | 422 | ні | вхід не пройшов перевірку (поле — у `fields`) |
| `not_found` | 404 | ні | хід не існує або чужий; невідомий маршрут |
| `conflict` | 409 | ні | дія не відповідає стану ходу (редагувати не оброблений, прийняти не в допуску, застаріла версія) |
| `forbidden` | 401 | ні | немає або неправильний код доступу |
| `rate_limit` | 429 | так | власний ліміт на користувача; `Retry-After` |
| `budget` | 429 | ні | денний бюджет вичерпано; `Retry-After` до півночі UTC |
| `unavailable` | 503 | так | провайдер недоступний, запобіжник розімкнений, перезапуск сервера |
| `timeout` | 504 | так | дедлайн запиту вичерпано |
| `invalid_output` | 502 | так | відповідь моделі не пройшла перевірку після повтору |
| `ocr_failed` | 503 | так | фото не прочитано (наберіть текст) |
| `auth`, `bad_request` | 503, 502 | ні | ключ не прийнято / провайдер не прийняв запит |
| `cancelled` | 409 | ні | хід скасовано |
| `internal` | 500 | ні | непередбачене; деталі — лише в журналі за `request_id` |

Помилки фонової обробки — той самий об'єкт у полі `error` ходу і в події
`failed` (там `request_id` — `null`, ідентифікатор — у заголовку запиту, що
створив хід, і в журналі за `run_id`).

## Маршрути

| Метод і шлях | Тіло запиту | Відповідь | Статуси |
|---|---|---|---|
| `GET /api/health` | — | `HealthOut` | 200 |
| `GET /api/config` | — | межі входу для інтерфейсу, режим, модель, версія | 200 |
| `POST /api/login` | `{"token"}` | `{"ok": true}` + cookie | 200, 401, 422 |
| `POST /api/runs` | `RunIn` + заголовок `Idempotency-Key` (необов'язковий) | `RunOut` | **202** створено, **200** вже був з тим самим ключем, 401, 422, 429 |
| `GET /api/runs` | — | `RunOut[]` (власника, нові спершу, до 50) | 200, 401 |
| `GET /api/runs/{id}` | — | `RunOut` | 200, 401, 404 |
| `GET /api/runs/{id}/events?since=N` | — | SSE: `stage`, `status`, `done`, `failed`, `cancelled` | 200, 401, 404 |
| `POST /api/runs/{id}/cancel` | — | `RunOut` | 200, 401, 404, 409 |
| `PUT /api/runs/{id}/stations` | `EditIn` | `RunOut` (версія +1, перерахунок, `original_result`) | 200, 401, 404, 409, 422 |
| `POST /api/runs/{id}/confirm` | `{"version": N}` | `RunOut` з `confirmed_at`; повторно — той самий | 200, 401, 404, 409 |
| `POST /api/runs/{id}/rerun` | — | новий `RunOut` (кеш оминається) | 202, 401, 404, 409, 429 |
| `GET /api/runs/{id}/export.csv` | — | CSV (`;`, UTF-8 з BOM) | 200, 401, 404, 409 |

### `RunIn`

```json
{"text": "ст.1 Рп12-ПК1 з 1532 п 0841 ...",          // або
 "image_base64": "iVBORw0KGgo...", "image_type": "image/png",
 "params": {"level_class": "technical", "start_height_m": null, "end_height_m": null}}
```

Рівно одне з `text` / `image_base64`. Межі (`/api/config`): текст до
`MAX_TEXT_CHARS`, фото JPEG/PNG до `MAX_IMAGE_MB` (тип визначається за
сигнатурою файлу), `level_class` ∈ {`technical`, `IV`}, відмітки −500…9000 м.

### `RunOut`

`id`, `status` (`queued` → `running` → `done` | `failed` | `cancelled`),
`stage` (`ocr` | `parse` | `compute` | null), `created_at`, `updated_at`,
`input_kind`, `input_text`, `ocr_text`, `params`, `result` (`LevelingResult`),
`original_result` (до правок), `provenance`, `error`, `confirmed_at`, `version`.

### `LevelingResult` (рахує код)

`status` (`ok` | `exceeds_tolerance` | `insufficient_data`), `stations[]`
(`n`, точки, `back_mm`, `fore_mm`, `distance_m`, `h_mm`, `correction_mm`,
`h_corrected_mm`), `points[]` (`name`, `height_m`), `start`, `end`,
`closed_loop`, `sum_h_mm`, `theoretical_mm`, `misclosure_mm`, `tolerance_mm`,
`tolerance_rule`, `length_km`, `missing[]`, `warnings[]`, `unclear_stations[]`.

### `provenance`

`provider` (`openai` | `mock` | `recorded` | `rules`), `model`,
`prompt_version`, `schema_version`, `ocr`, `ocr_model`, `fallback`, `cached`,
`attempts`, `cost_usd`, `edited`.

## Тривала операція

1. `POST /api/runs` → `202 {"id", "status": "queued"}`.
2. `GET /api/runs/{id}/events` — події до кінцевої (`done`/`failed`/
   `cancelled`); `since` — номер останньої отриманої події; серцебиття
   `: keep-alive` кожні 15 с.
3. Будь-коли: `GET /api/runs/{id}` — повний стан (після перезавантаження
   сторінки — спершу він, потім підписка).
4. `POST /api/runs/{id}/cancel` — для `queued`/`running`; скасований хід
   ніколи не стає `done`.

## Контракт провайдера (`app/providers/base.py`)

`Provider.stream(Request) -> Iterator[Chunk]`; `Request{messages, max_tokens,
temperature, model, response_format, metadata}`; `Chunk{text, usage,
finish_reason}`; збій — лише `ProviderError(kind, message, retryable,
retry_after, detail)` з видами `timeout`, `rate_limit`, `unavailable`
(тимчасові), `auth`, `bad_request`, `cancelled`, `budget`, `unknown`.

## Схема структурованого виходу `ParsedJournal@1`

```json
{"start": {"name": "Рп12" | null, "height_m": 152.34 | null},
 "end":   {"name": "Рп15" | null, "height_m": 153.905 | null},
 "closed_loop": false,
 "stations": [{"n": 1, "back_point": "Рп12" | null, "fore_point": "ПК1" | null,
               "back_mm": 1532 | null, "fore_mm": 841 | null, "distance_m": 62 | null}],
 "missing": ["readings" | "start_height" | "end_height" | "distances" | "end_point"],
 "unclear_stations": [3]}
```

Усі поля обов'язкові, зайві заборонені; «невідомо» — `null`.
