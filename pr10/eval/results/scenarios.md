# Сценарії стійкості — автоматичний прогін

Налаштування шлюзу: {"provider": "mock", "fallback": "none", "model": "mock-1", "timeout": 20.0, "idle_timeout": 8.0, "total_timeout": 45.0, "fallback_timeout": 15.0, "max_attempts": 3, "max_concurrent": 2}

## 1. Звичайна чернетка

Як: mock, збоїв немає

```json
{
 "http": 202,
 "first_token_wall": 0.67,
 "status": "done",
 "attempts": 1,
 "provider": "mock",
 "model": "mock-1",
 "fallback": false,
 "error": null,
 "elapsed": {
  "first_token": 0.601,
  "total": 1.807
 },
 "chars": 375,
 "warnings": [],
 "total_wall": 1.88
}
```
Стрічка подій (с від замовлення — подія — дані):

-   0.06 — status — {"status": "queued", "detail": "у черзі"}
-   0.06 — status — {"status": "running", "detail": "надіслано моделі"}
-   0.06 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "генерується"}
-   0.67 — delta — перший фрагмент
-   1.88 — done — {"provider": "mock", "model": "mock-1", "elapsed": {"first_token": 0.601, "total": 1.807}, "attempts": 1, "fallback": false}

## 2. Таймаут спроби (провайдер мовчить)

Як: MOCK_FAILURE_KIND=timeout, RATE=1 (мовчить 120 с)

```json
{
 "http": 202,
 "first_token_wall": null,
 "status": "failed",
 "attempts": 3,
 "provider": "mock",
 "model": null,
 "fallback": false,
 "error": {
  "kind": "timeout",
  "message": "Модель не відповіла вчасно.",
  "retryable": true
 },
 "elapsed": {
  "total": 25.09
 },
 "chars": 0,
 "warnings": [],
 "total_wall": 25.1
}
```
Стрічка подій (с від замовлення — подія — дані):

-   0.01 — status — {"status": "queued", "detail": "у черзі"}
-   0.01 — status — {"status": "running", "detail": "надіслано моделі"}
-   0.01 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "генерується"}
-   8.02 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "збій (timeout) — повтор через 0.5 с"}
-   8.52 — status — {"status": "running", "attempt": 2, "provider": "mock", "fallback": false, "detail": "спроба 2 з 3"}
-  16.53 — status — {"status": "running", "attempt": 2, "provider": "mock", "fallback": false, "detail": "збій (timeout) — повтор через 0.6 с"}
-  17.11 — status — {"status": "running", "attempt": 3, "provider": "mock", "fallback": false, "detail": "спроба 3 з 3"}
-   25.1 — error — {"kind": "timeout", "message": "Модель не відповіла вчасно.", "retryable": true}

## 2b. Таймаут спроби (повільний потік)

Як: MOCK_DELAY_MS=3000: фрагменти приходять (тиша < IDLE), але спроба > LLM_TIMEOUT

```json
{
 "http": 202,
 "first_token_wall": 0.61,
 "status": "failed",
 "attempts": 2,
 "provider": "mock",
 "model": null,
 "fallback": false,
 "error": {
  "kind": "timeout",
  "message": "Модель не відповіла вчасно.",
  "retryable": true
 },
 "elapsed": {
  "total": 40.344
 },
 "chars": 90,
 "warnings": [],
 "total_wall": 40.36
}
```
Стрічка подій (с від замовлення — подія — дані):

-    0.0 — status — {"status": "queued", "detail": "у черзі"}
-    0.0 — status — {"status": "running", "detail": "надіслано моделі"}
-    0.0 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "генерується"}
-   0.61 — delta — перший фрагмент
-  20.01 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "збій (timeout) — повтор через 0.3 с"}
-  20.35 — status — {"status": "running", "attempt": 2, "provider": "mock", "fallback": false, "detail": "спроба 2 з 2"}
-  20.35 — status — {"status": "running", "reset": true, "attempt": 2, "provider": "mock", "fallback": false, "detail": "зʼєднання обірвалося — генеруємо заново"}
-  40.36 — error — {"kind": "timeout", "message": "Модель не відповіла вчасно.", "retryable": true}

## 3. Таймаут бездіяльності

Як: MOCK_DELAY_MS=10000 > LLM_IDLE_TIMEOUT×1000 (тиша після 1-го фрагмента)

```json
{
 "http": 202,
 "first_token_wall": 0.61,
 "status": "failed",
 "attempts": 3,
 "provider": "mock",
 "model": null,
 "fallback": false,
 "error": {
  "kind": "timeout",
  "message": "Модель не відповіла вчасно.",
  "retryable": true
 },
 "elapsed": {
  "total": 27.719
 },
 "chars": 7,
 "warnings": [],
 "total_wall": 27.74
}
```
Стрічка подій (с від замовлення — подія — дані):

-   0.01 — status — {"status": "queued", "detail": "у черзі"}
-   0.01 — status — {"status": "running", "detail": "надіслано моделі"}
-   0.01 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "генерується"}
-   0.61 — delta — перший фрагмент
-   8.62 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "збій (timeout) — повтор через 0.7 с"}
-    9.3 — status — {"status": "running", "attempt": 2, "provider": "mock", "fallback": false, "detail": "спроба 2 з 3"}
-    9.3 — status — {"status": "running", "reset": true, "attempt": 2, "provider": "mock", "fallback": false, "detail": "зʼєднання обірвалося — генеруємо заново"}
-  17.91 — status — {"status": "running", "attempt": 2, "provider": "mock", "fallback": false, "detail": "збій (timeout) — повтор через 1.2 с"}
-  19.13 — status — {"status": "running", "attempt": 3, "provider": "mock", "fallback": false, "detail": "спроба 3 з 3"}
-  19.13 — status — {"status": "running", "reset": true, "attempt": 3, "provider": "mock", "fallback": false, "detail": "зʼєднання обірвалося — генеруємо заново"}
-  27.74 — error — {"kind": "timeout", "message": "Модель не відповіла вчасно.", "retryable": true}

## 4. Тимчасовий збій, повтор рятує

Як: MOCK_FAILURE_RATE=0.5, unavailable (5 чернеток)

```json
{
 "drafts": [
  {
   "status": "done",
   "attempts": 1
  },
  {
   "status": "done",
   "attempts": 1
  },
  {
   "status": "done",
   "attempts": 2
  },
  {
   "status": "done",
   "attempts": 1
  },
  {
   "status": "done",
   "attempts": 3
  }
 ],
 "done": 5,
 "attempts": [
  1,
  1,
  2,
  1,
  3
 ]
}
```

## 5. Збій назавжди

Як: MOCK_FAILURE_RATE=1, unavailable

```json
{
 "http": 202,
 "first_token_wall": null,
 "status": "failed",
 "attempts": 3,
 "provider": "mock",
 "model": null,
 "fallback": false,
 "error": {
  "kind": "unavailable",
  "message": "Сервіс моделі тимчасово недоступний.",
  "retryable": true
 },
 "elapsed": {
  "total": 1.839
 },
 "chars": 0,
 "warnings": [],
 "total_wall": 1.84
}
```
Стрічка подій (с від замовлення — подія — дані):

-   0.01 — status — {"status": "queued", "detail": "у черзі"}
-   0.01 — status — {"status": "running", "detail": "надіслано моделі"}
-   0.01 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "генерується"}
-   0.21 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "збій (unavailable) — повтор через 0.5 с"}
-   0.71 — status — {"status": "running", "attempt": 2, "provider": "mock", "fallback": false, "detail": "спроба 2 з 3"}
-   0.91 — status — {"status": "running", "attempt": 2, "provider": "mock", "fallback": false, "detail": "збій (unavailable) — повтор через 0.7 с"}
-   1.64 — status — {"status": "running", "attempt": 3, "provider": "mock", "fallback": false, "detail": "спроба 3 з 3"}
-   1.84 — error — {"kind": "unavailable", "message": "Сервіс моделі тимчасово недоступний.", "retryable": true}

## 6. Запасний варіант

Як: MOCK_FAILURE_RATE=1, LLM_FALLBACK=template

```json
{
 "http": 202,
 "first_token_wall": 1.56,
 "status": "done",
 "attempts": 4,
 "provider": "template",
 "model": "template",
 "fallback": true,
 "error": null,
 "elapsed": {
  "first_token": 1.552,
  "total": 1.552
 },
 "chars": 579,
 "warnings": [
  "Це заготовка з фактів, а не текст моделі — перепишіть її своїми словами."
 ],
 "total_wall": 1.56
}
```
Стрічка подій (с від замовлення — подія — дані):

-    0.0 — status — {"status": "queued", "detail": "у черзі"}
-    0.0 — status — {"status": "running", "detail": "надіслано моделі"}
-    0.0 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "генерується"}
-   0.21 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "збій (unavailable) — повтор через 0.4 с"}
-   0.57 — status — {"status": "running", "attempt": 2, "provider": "mock", "fallback": false, "detail": "спроба 2 з 3"}
-   0.77 — status — {"status": "running", "attempt": 2, "provider": "mock", "fallback": false, "detail": "збій (unavailable) — повтор через 0.6 с"}
-   1.36 — status — {"status": "running", "attempt": 3, "provider": "mock", "fallback": false, "detail": "спроба 3 з 3"}
-   1.56 — status — {"status": "running", "attempt": 4, "provider": "template", "fallback": true, "detail": "запасний варіант"}
-   1.56 — delta — перший фрагмент
-   1.56 — done — {"provider": "template", "model": "template", "elapsed": {"first_token": 1.552, "total": 1.552}, "attempts": 4, "fallback": true}

## 7. Збій, який не повторюють

Як: MOCK_FAILURE_KIND=auth, RATE=1

```json
{
 "http": 202,
 "first_token_wall": null,
 "status": "failed",
 "attempts": 1,
 "provider": "mock",
 "model": null,
 "fallback": false,
 "error": {
  "kind": "auth",
  "message": "Немає доступу до моделі: перевірте ключ у налаштуваннях застосунку.",
  "retryable": false
 },
 "elapsed": {
  "total": 0.202
 },
 "chars": 0,
 "warnings": [],
 "total_wall": 0.21
}
```
Стрічка подій (с від замовлення — подія — дані):

-   0.01 — status — {"status": "queued", "detail": "у черзі"}
-   0.01 — status — {"status": "running", "detail": "надіслано моделі"}
-   0.01 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "генерується"}
-   0.21 — error — {"kind": "auth", "message": "Немає доступу до моделі: перевірте ключ у налаштуваннях застосунку.", "retryable": false}

## 8. 429 від провайдера

Як: MOCK_FAILURE_KIND=rate_limit, RATE=1, retry_after=2

```json
{
 "http": 202,
 "first_token_wall": null,
 "status": "failed",
 "attempts": 3,
 "provider": "mock",
 "model": null,
 "fallback": false,
 "error": {
  "kind": "rate_limit",
  "message": "Перевищено ліміт запитів до моделі.",
  "retryable": true,
  "retry_after": 2.0
 },
 "elapsed": {
  "total": 4.603
 },
 "chars": 0,
 "warnings": [],
 "total_wall": 4.62
}
```
Стрічка подій (с від замовлення — подія — дані):

-    0.0 — status — {"status": "queued", "detail": "у черзі"}
-    0.0 — status — {"status": "running", "detail": "надіслано моделі"}
-    0.0 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "генерується"}
-   0.21 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "збій (rate_limit) — повтор через 2.0 с"}
-    2.2 — status — {"status": "running", "attempt": 2, "provider": "mock", "fallback": false, "detail": "спроба 2 з 3"}
-   2.41 — status — {"status": "running", "attempt": 2, "provider": "mock", "fallback": false, "detail": "збій (rate_limit) — повтор через 2.0 с"}
-   4.42 — status — {"status": "running", "attempt": 3, "provider": "mock", "fallback": false, "detail": "спроба 3 з 3"}
-   4.62 — error — {"kind": "rate_limit", "message": "Перевищено ліміт запитів до моделі.", "retryable": true, "retry_after": 2.0}

## 8b. 429 з Retry-After більшим за бюджет

Як: rate_limit, retry_after=90 > LLM_TOTAL_TIMEOUT

```json
{
 "http": 202,
 "first_token_wall": null,
 "status": "failed",
 "attempts": 1,
 "provider": "mock",
 "model": null,
 "fallback": false,
 "error": {
  "kind": "rate_limit",
  "message": "Перевищено ліміт запитів до моделі.",
  "retryable": true,
  "retry_after": 90.0
 },
 "elapsed": {
  "total": 0.201
 },
 "chars": 0,
 "warnings": [],
 "total_wall": 0.21
}
```
Стрічка подій (с від замовлення — подія — дані):

-    0.0 — status — {"status": "queued", "detail": "у черзі"}
-    0.0 — status — {"status": "running", "detail": "надіслано моделі"}
-    0.0 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "генерується"}
-   0.21 — error — {"kind": "rate_limit", "message": "Перевищено ліміт запитів до моделі.", "retryable": true, "retry_after": 90.0}

## 9. Обрив посеред потоку

Як: MOCK_FAILURE_KIND=mid_stream, RATE=0.5 (детерміновано: 1-ша спроба)

```json
{
 "http": 202,
 "first_token_wall": 0.61,
 "status": "done",
 "attempts": 2,
 "provider": "mock",
 "model": "mock-1",
 "fallback": false,
 "error": null,
 "elapsed": {
  "first_token": 0.601,
  "total": 3.078
 },
 "chars": 375,
 "warnings": [],
 "total_wall": 3.09
}
```
Стрічка подій (с від замовлення — подія — дані):

-    0.0 — status — {"status": "queued", "detail": "у черзі"}
-    0.0 — status — {"status": "running", "detail": "надіслано моделі"}
-    0.0 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "генерується"}
-   0.61 — delta — перший фрагмент
-   0.77 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "збій (unavailable) — повтор через 0.5 с"}
-   1.28 — status — {"status": "running", "attempt": 2, "provider": "mock", "fallback": false, "detail": "спроба 2 з 3"}
-   1.28 — status — {"status": "running", "reset": true, "attempt": 2, "provider": "mock", "fallback": false, "detail": "зʼєднання обірвалося — генеруємо заново"}
-   3.09 — done — {"provider": "mock", "model": "mock-1", "elapsed": {"first_token": 0.601, "total": 3.078}, "attempts": 2, "fallback": false}

## 10. Бюджет часу на запит

Як: мовчить завжди; LLM_MAX_ATTEMPTS=5, LLM_TOTAL_TIMEOUT=20 < 5×LLM_IDLE_TIMEOUT

```json
{
 "http": 202,
 "first_token_wall": null,
 "status": "failed",
 "attempts": 3,
 "provider": "mock",
 "model": null,
 "fallback": false,
 "error": {
  "kind": "timeout",
  "message": "Модель не відповіла вчасно.",
  "retryable": true
 },
 "elapsed": {
  "total": 20.0
 },
 "chars": 0,
 "warnings": [],
 "total_wall": 20.01
}
```
Стрічка подій (с від замовлення — подія — дані):

-    0.0 — status — {"status": "queued", "detail": "у черзі"}
-    0.0 — status — {"status": "running", "detail": "надіслано моделі"}
-    0.0 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "генерується"}
-   8.01 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "збій (timeout) — повтор через 0.4 с"}
-   8.38 — status — {"status": "running", "attempt": 2, "provider": "mock", "fallback": false, "detail": "спроба 2 з 5"}
-  16.38 — status — {"status": "running", "attempt": 2, "provider": "mock", "fallback": false, "detail": "збій (timeout) — повтор через 1.2 с"}
-  17.53 — status — {"status": "running", "attempt": 3, "provider": "mock", "fallback": false, "detail": "спроба 3 з 5"}
-  20.01 — error — {"kind": "timeout", "message": "Модель не відповіла вчасно.", "retryable": true}

## 11. Скасування під час генерації

Як: MOCK_DELAY_MS=300, «скасувати» на 2-й секунді

```json
{
 "http": 202,
 "first_token_wall": 0.61,
 "status": "cancelled",
 "attempts": 1,
 "provider": "mock",
 "model": null,
 "fallback": false,
 "error": null,
 "elapsed": {
  "total": 2.102
 },
 "chars": 73,
 "warnings": [],
 "total_wall": 2.12
}
```
Стрічка подій (с від замовлення — подія — дані):

-   0.01 — status — {"status": "queued", "detail": "у черзі"}
-   0.01 — status — {"status": "running", "detail": "надіслано моделі"}
-   0.01 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "генерується"}
-   0.61 — delta — перший фрагмент
-   2.02 — → cancel — 200
-   2.04 — status — {"status": "running", "detail": "скасовуємо…"}
-   2.12 — cancelled — {"text_kept": true}

## 12. Скасування завершеної

Як: після done — POST /cancel

```json
{
 "cancel_done_http": 409,
 "body": {
  "error": {
   "kind": "already_finished",
   "message": "Чернетка вже завершена (стан: done) — скасовувати нічого.",
   "retryable": false,
   "request_id": "f80e082b6694"
  }
 },
 "cancel_unknown_http": 404
}
```

## 13. Перезавантаження сторінки

Як: нове підключення до подій посеред генерації

```json
{
 "http": 202,
 "first_token_wall": 0.61,
 "status": "done",
 "attempts": 1,
 "provider": "mock",
 "model": "mock-1",
 "fallback": false,
 "error": null,
 "elapsed": {
  "first_token": 0.601,
  "total": 5.106
 },
 "chars": 375,
 "warnings": [],
 "total_wall": 5.13
}
```
Стрічка подій (с від замовлення — подія — дані):

-   0.01 — status — {"status": "queued", "detail": "у черзі"}
-   0.01 — status — {"status": "running", "detail": "надіслано моделі"}
-   0.01 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "генерується"}
-   0.61 — delta — перший фрагмент
-   5.11 — ↻ reload — відтворено подій 35: delta×31
-   5.13 — done — {"provider": "mock", "model": "mock-1", "elapsed": {"first_token": 0.601, "total": 5.106}, "attempts": 1, "fallback": false}

## 14. Пʼять поспіль

Як: 5 замовлень одночасно, LLM_MAX_CONCURRENT=2, RATE_LIMIT_PER_MINUTE=10

```json
{
 "accepted": 5,
 "rejected": 0,
 "max_generating_at_once": 2,
 "drafts_that_waited_for_slot": 3,
 "statuses": [
  "done",
  "done",
  "done",
  "done",
  "done"
 ],
 "wall": 5.79
}
```

## 15. Ліміт на клієнта

Як: RATE_LIMIT_PER_MINUTE=3, 5 замовлень

```json
{
 "codes": [
  202,
  202,
  202,
  429,
  429
 ],
 "retry_after_and_body": [
  "60",
  {
   "kind": "rate_limited",
   "message": "Забагато замовлень за хвилину. Спробуйте через 60 с.",
   "retryable": true,
   "request_id": "dec7322040bb"
  }
 ]
}
```

## 17. Без ключа

Як: LLM_PROVIDER=mock, LLM_API_KEY порожній

```json
{
 "http": 202,
 "first_token_wall": 2.4,
 "status": "done",
 "attempts": 1,
 "provider": "mock",
 "model": "mock-1",
 "fallback": false,
 "error": null,
 "elapsed": {
  "first_token": 2.391,
  "total": 3.596
 },
 "chars": 375,
 "warnings": [],
 "total_wall": 3.61
}
```
Стрічка подій (с від замовлення — подія — дані):

-    0.0 — status — {"status": "queued", "detail": "у черзі"}
-    0.0 — status — {"status": "running", "detail": "надіслано моделі"}
-    0.0 — status — {"status": "running", "attempt": 1, "provider": "mock", "fallback": false, "detail": "генерується"}
-    0.0 — status — {"status": "running", "detail": "у черзі до моделі: зайнято всі місця", "waiting": true}
-    2.4 — delta — перший фрагмент
-   3.61 — done — {"provider": "mock", "model": "mock-1", "elapsed": {"first_token": 2.391, "total": 3.596}, "attempts": 1, "fallback": false}
