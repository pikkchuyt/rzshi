# Сценарії ПР11 — автоматичний прогін

## 1. Траса однієї чернетки

```json
{
 "x_request_id": "0c9d1363a923",
 "draft_id": "c2dd6913",
 "trace": [
  {
   "ts": "2026-12-02T21:24:20.429+00:00",
   "level": "INFO",
   "event": "draft.created",
   "draft_id": "c2dd6913"
  },
  {
   "ts": "2026-12-02T21:24:20.430+00:00",
   "level": "INFO",
   "event": "cache.miss",
   "draft_id": "c2dd6913",
   "cache_key": "4c654c64ae540cc91c8745f0d87755d9"
  },
  {
   "ts": "2026-12-02T21:24:20.430+00:00",
   "level": "INFO",
   "event": "http.request",
   "status": 202
  },
  {
   "ts": "2026-12-02T21:24:20.436+00:00",
   "level": "INFO",
   "event": "llm.attempt.start",
   "draft_id": "c2dd6913",
   "attempt": 1,
   "provider": "mock"
  },
  {
   "ts": "2026-12-02T21:24:21.194+00:00",
   "level": "INFO",
   "event": "llm.attempt",
   "draft_id": "c2dd6913",
   "attempt": 1,
   "provider": "mock",
   "status": "ok",
   "duration_s": 0.758,
   "first_token_s": 0.3,
   "tokens_in": 394,
   "tokens_out": 113,
   "cost_usd": 0.0004007
  },
  {
   "ts": "2026-12-02T21:24:21.195+00:00",
   "level": "INFO",
   "event": "llm.request",
   "draft_id": "c2dd6913",
   "provider": "mock",
   "status": "ok",
   "duration_s": 0.766,
   "first_token_s": 0.308,
   "cost_usd": 0.0004007,
   "cache_key": "4c654c64ae540cc91c8745f0d87755d9"
  },
  {
   "ts": "2026-12-02T21:24:21.195+00:00",
   "level": "INFO",
   "event": "draft.done",
   "draft_id": "c2dd6913",
   "provider": "mock",
   "status": "done",
   "duration_s": 0.766,
   "first_token_s": 0.308,
   "cost_usd": 0.0004007
  }
 ]
}
```

## 2. Чернетка з трьома спробами

```json
{
 "orders": [
  {
   "request_id": "d01",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004641,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d02",
   "status": "done",
   "attempts": 2,
   "cached": false,
   "cost": 0.0005725,
   "cost_estimated": true,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d03",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004416,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d04",
   "status": "done",
   "attempts": 2,
   "cached": false,
   "cost": 0.0007596,
   "cost_estimated": true,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d05",
   "status": "done",
   "attempts": 2,
   "cached": false,
   "cost": 0.000516,
   "cost_estimated": true,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d06",
   "status": "done",
   "attempts": 3,
   "cached": false,
   "cost": 0.0007536,
   "cost_estimated": true,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d07",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0003931,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d08",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004433,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d01",
   "status": "failed",
   "attempts": 3,
   "cached": false,
   "cost": 0.0005922,
   "cost_estimated": true,
   "provider": "mock",
   "fallback": false,
   "error": "unavailable"
  },
  {
   "request_id": "d02",
   "status": "done",
   "attempts": 3,
   "cached": false,
   "cost": 0.0007443,
   "cost_estimated": true,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d03",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004416,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d04",
   "status": "failed",
   "attempts": 3,
   "cached": false,
   "cost": 0.0005748,
   "cost_estimated": true,
   "provider": "mock",
   "fallback": false,
   "error": "unavailable"
  },
  {
   "request_id": "d05",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0003301,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d06",
   "status": "done",
   "attempts": 2,
   "cached": false,
   "cost": 0.0005838,
   "cost_estimated": true,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d07",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0003931,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d08",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004433,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  }
 ],
 "drafts_with_3_attempts_ok": 2,
 "trace": [
  {
   "level": "INFO",
   "event": "draft.created"
  },
  {
   "level": "INFO",
   "event": "llm.attempt.start",
   "attempt": 1
  },
  {
   "level": "WARNING",
   "event": "llm.attempt",
   "attempt": 1,
   "status": "error",
   "kind": "unavailable",
   "partial_chars": 61,
   "duration_s": 0.362,
   "cost_usd": 0.0001698,
   "cost_estimated": true,
   "will_retry": true
  },
  {
   "level": "INFO",
   "event": "llm.attempt.start",
   "attempt": 2
  },
  {
   "level": "WARNING",
   "event": "llm.attempt",
   "attempt": 2,
   "status": "error",
   "kind": "unavailable",
   "partial_chars": 61,
   "duration_s": 0.363,
   "cost_usd": 0.0001698,
   "cost_estimated": true,
   "will_retry": true
  },
  {
   "level": "INFO",
   "event": "llm.attempt.start",
   "attempt": 3
  },
  {
   "level": "INFO",
   "event": "llm.attempt",
   "attempt": 3,
   "status": "ok",
   "duration_s": 0.681,
   "cost_usd": 0.000414,
   "cost_estimated": false
  },
  {
   "level": "INFO",
   "event": "llm.request",
   "status": "ok",
   "duration_s": 1.833,
   "cost_usd": 0.0007536,
   "cost_estimated": true
  },
  {
   "level": "INFO",
   "event": "draft.done",
   "status": "done",
   "duration_s": 1.834,
   "cost_usd": 0.0007536,
   "cost_estimated": true
  }
 ]
}
```

## 3. Секрети й особисті дані в журналі

```json
{
 "checked": 34,
 "found": {},
 "log_lines": 144
}
```

## 4. Збої в журналі

```json
{
 "orders": [
  {
   "request_id": "d01",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004641,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d02",
   "status": "done",
   "attempts": 3,
   "cached": false,
   "cost": 0.0004007,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d03",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004416,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d04",
   "status": "done",
   "attempts": 2,
   "cached": false,
   "cost": 0.000568,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d05",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0003301,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d06",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.000414,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d07",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0003931,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d08",
   "status": "failed",
   "attempts": 3,
   "cached": false,
   "cost": 0.0,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": "unavailable"
  },
  {
   "request_id": "d01",
   "status": "done",
   "attempts": 2,
   "cached": false,
   "cost": 0.0004641,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d02",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004007,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d03",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004416,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d04",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.000568,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d05",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0003301,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d06",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.000414,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d07",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0003931,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d01",
   "status": "failed",
   "attempts": 1,
   "cached": false,
   "cost": 0.0,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": "auth"
  },
  {
   "request_id": "d02",
   "status": "failed",
   "attempts": 1,
   "cached": false,
   "cost": 0.0,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": "auth"
  }
 ],
 "analyze_failed": "=== failed\nспроб усього 23, невдалих 9\n  unavailable     7  (після них повторювали: 6)\n  auth            2  (після них повторювали: 0)\nостаточних збоїв чернеток: 3 {'unavailable': 1, 'auth': 2}\nчернеток із невдалою першою спробою: 6; урятовано повтором/запасним: 3\nвартість невдалих спроб: 0.000000 $ (з них оцінка: 0 записів)\nзбоїв без повтору (auth/bad_request/budget): 2; чи повторювали їх: False"
}
```

## 5. Повільні

```json
{
 "analyze_slow": "=== slow\nусі спроби: n=8; тривалість p50=0.76 p95=3.41 max=3.41 с; перший фрагмент p50=0.30 p95=3.00 с; черга p95=0.00 с\nвдалі: n=8; тривалість p50=0.76 p95=3.41 max=3.41 с; перший фрагмент p50=0.30 p95=3.00 с; черга p95=0.00 с\nзапити цілком (без кешу): n=8; p50=0.77 p95=3.41 max=3.41 с\nнайдовші спроби (с: тривалість / черга / до 1-го фрагмента / генерація після нього):\n    3.41 / 0.00 / 3.00 / 0.41  ok  mock/mock-1 спроба 1  draft=88bc5ddf req=d7520e6bd43b\n    3.38 / 0.00 / 3.00 / 0.38  ok  mock/mock-1 спроба 1  draft=e63c4faa req=d9cd277636a3\n    0.83 / 0.00 / 0.30 / 0.53  ok  mock/mock-1 спроба 1  draft=ee554a5f req=d50bb9b0abde\n    0.76 / 0.00 / 0.30 / 0.46  ok  mock/mock-1 спроба 1  draft=ac48b632 req=64976b9fb875\n    0.76 / 0.00 / 0.30 / 0.46  ok  mock/mock-1 спроба 1  draft=05b28ada req=c039ac371814\n    0.68 / 0.00 / 0.30 / 0.38  ok  mock/mock-1 спроба 1  draft=c3d16162 req=53916a3469ef\n    0.64 / 0.00 / 0.30 / 0.34  ok  mock/mock-1 спроба 1  draft=7d865aee req=670abcd04616\n    0.51 / 0.00 / 0.30 / 0.21  ok  mock/mock-1 спроба 1  draft=563f22bd req=6709f86f389f\nза провайдером і годиною (p50 / p95 с, n):\n  mock      2026-12-02T21  0.76 / 3.41  n=8"
}
```

## 6. Черга одночасності

```json
{
 "queue_wait_s": [
  0.0,
  1.506,
  2.693,
  2.673,
  1.591,
  4.421
 ],
 "duration_s": [
  1.507,
  1.187,
  1.508,
  1.709,
  1.308,
  0.864
 ]
}
```

## 7-8. Без кешу і з кешем на одному потоці (seed 1, 20 замовлень)

```json
{
 "nocache": {
  "orders": 20,
  "statuses": {
   "done": 20
  },
  "cached_hits": 0,
  "provider_attempts": 20,
  "fallbacks": 0,
  "tokens_in": 8113,
  "tokens_out": 2487,
  "cost_total": 0.008651,
  "cost_known_for": 20,
  "wall_p50": 0.7650222799998119,
  "wall_p95": 1.0145386689998759,
  "first_token_p50": 0.302,
  "first_token_p95": 0.303,
  "wall_total": 17.26
 },
 "cache": {
  "orders": 20,
  "statuses": {
   "done": 20
  },
  "cached_hits": 12,
  "provider_attempts": 8,
  "fallbacks": 0,
  "tokens_in": 3258,
  "tokens_out": 991,
  "cost_total": 0.003455,
  "cost_known_for": 20,
  "wall_p50": 0.008067234999998618,
  "wall_p95": 1.014442999000039,
  "first_token_p50": 0.0,
  "first_token_p95": 0.304,
  "wall_total": 7.14
 },
 "analyze_cache": "=== cache\nвлучань 12, промахів 8, обходів (fresh) 0; частка влучань 60.0%\nзаощаджено звертань до провайдера ≈ 12, грошей ≈ 0.005182 $, часу очікування ≈ 8.4 с (за середнім платним запитом)\nнайчастіше з кешу: [('d02', 3), ('d07', 3), ('d04', 2), ('d03', 1), ('d01', 1)]"
}
```

## 9. Пʼять одночасно з кешем

```json
{
 "orders": [
  {
   "request_id": "d03",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004416,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d03",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004416,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d03",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004416,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d03",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004416,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d03",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004416,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  }
 ],
 "provider_attempts": 5
}
```

## 10. «Повторити» обходить кеш

```json
{
 "first": [
  {
   "request_id": "d04",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.000568,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  }
 ],
 "repeat_fresh": [
  {
   "request_id": "d04",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.000568,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  }
 ],
 "again_normal": [
  {
   "request_id": "d04",
   "status": "done",
   "attempts": 0,
   "cached": true,
   "cost": 0.0,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  }
 ],
 "cache_events": [
  "cache.miss",
  "cache.bypass",
  "cache.hit"
 ]
}
```

## 11. Нова версія prompt

```json
{
 "v1_first": [
  {
   "request_id": "d05",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0003301,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  }
 ],
 "v1_again": [
  {
   "request_id": "d05",
   "status": "done",
   "attempts": 0,
   "cached": true,
   "cost": 0.0,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  }
 ],
 "v2_order": [
  {
   "request_id": "d05",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0003826,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  }
 ],
 "prompt_versions_in_log": [
  "drafts-v1+1d4fcd27",
  "drafts-v1+4559b70b",
  "drafts-v2+da9f10a7"
 ]
}
```

## 12. Термін життя кешу

```json
{
 "first": [
  {
   "request_id": "d06",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.000414,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  }
 ],
 "within_ttl": [
  {
   "request_id": "d06",
   "status": "done",
   "attempts": 0,
   "cached": true,
   "cost": 0.0,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  }
 ],
 "after_ttl": [
  {
   "request_id": "d06",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.000414,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  }
 ]
}
```

## 13-15. Бюджет: попередження, вичерпання, перезапуск

```json
{
 "orders": [
  {
   "request_id": "d01",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004641,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d02",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004007,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d03",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004416,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d04",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.000568,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d05",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0003301,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d06",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.000414,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d07",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0003931,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  }
 ],
 "usage_after_each": [
  {
   "spent": 0.000464,
   "remaining": 0.002536,
   "warning": false,
   "exceeded": false
  },
  {
   "spent": 0.000865,
   "remaining": 0.002135,
   "warning": false,
   "exceeded": false
  },
  {
   "spent": 0.001306,
   "remaining": 0.001694,
   "warning": false,
   "exceeded": false
  },
  {
   "spent": 0.001874,
   "remaining": 0.001126,
   "warning": false,
   "exceeded": false
  },
  {
   "spent": 0.002204,
   "remaining": 0.000796,
   "warning": false,
   "exceeded": false
  },
  {
   "spent": 0.002619,
   "remaining": 0.000381,
   "warning": true,
   "exceeded": false
  },
  {
   "spent": 0.003012,
   "remaining": 0.0,
   "warning": true,
   "exceeded": true
  }
 ],
 "cache_hit_when_exhausted": [
  {
   "request_id": "d01",
   "status": "done",
   "attempts": 0,
   "cached": true,
   "cost": 0.0,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  }
 ],
 "after_restart_order": [
  {
   "request_id": "d08",
   "status": "failed",
   "attempts": 0,
   "cached": false,
   "cost": 0.0,
   "cost_estimated": false,
   "provider": null,
   "fallback": false,
   "error": "budget"
  }
 ],
 "after_restart_budget": {
  "day": "2026-12-02",
  "spent": 0.003012,
  "limit": 0.003,
  "remaining": 0.0,
  "warning": true,
  "exceeded": true,
  "resets_at": "2026-12-03T00:00:00+00:00"
 },
 "error_message": null,
 "budget_log": [
  {
   "level": "WARNING",
   "event": "budget.warning",
   "spent_usd": 0.0026185,
   "limit_usd": 0.003
  },
  {
   "level": "ERROR",
   "event": "budget.exceeded",
   "spent_usd": 0.0030116,
   "limit_usd": 0.003
  }
 ]
}
```

## 16. Два одночасні на залишок

```json
{
 "first": [
  {
   "request_id": "d01",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004641,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  }
 ],
 "concurrent": [
  {
   "request_id": "d02",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004007,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d03",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004416,
   "cost_estimated": false,
   "provider": "mock",
   "fallback": false,
   "error": null
  }
 ],
 "budget": {
  "day": "2026-12-02",
  "spent": 0.001306,
  "limit": 0.0011,
  "remaining": 0.0,
  "warning": true,
  "exceeded": true,
  "resets_at": "2026-12-03T00:00:00+00:00"
 }
}
```

## 17. Справжній провайдер (10 замовлень, fresh)

```json
{
 "orders": [
  {
   "request_id": "d01",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0006415,
   "cost_estimated": false,
   "provider": "openai",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d02",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004492,
   "cost_estimated": false,
   "provider": "openai",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d03",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0005052,
   "cost_estimated": false,
   "provider": "openai",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d04",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0006635,
   "cost_estimated": false,
   "provider": "openai",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d05",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004853,
   "cost_estimated": false,
   "provider": "openai",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d06",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.000533,
   "cost_estimated": false,
   "provider": "openai",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d07",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0005273,
   "cost_estimated": false,
   "provider": "openai",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d08",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0006101,
   "cost_estimated": false,
   "provider": "openai",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d01",
   "status": "done",
   "attempts": 2,
   "cached": false,
   "cost": 0.000609,
   "cost_estimated": false,
   "provider": "openai",
   "fallback": false,
   "error": null
  },
  {
   "request_id": "d02",
   "status": "done",
   "attempts": 1,
   "cached": false,
   "cost": 0.0004617,
   "cost_estimated": false,
   "provider": "openai",
   "fallback": false,
   "error": null
  }
 ],
 "attempts": [
  {
   "model": "gemini-3.1-flash-lite",
   "status": "ok",
   "kind": null,
   "tokens_in": 680,
   "tokens_out": 175,
   "tokens_cached": null,
   "cost_usd": 0.0006415,
   "cost_estimated": false,
   "first_token_s": 1.619,
   "duration_s": 2.229
  },
  {
   "model": "gemini-3.1-flash-lite",
   "status": "ok",
   "kind": null,
   "tokens_in": 589,
   "tokens_out": 109,
   "tokens_cached": null,
   "cost_usd": 0.0004492,
   "cost_estimated": false,
   "first_token_s": 0.873,
   "duration_s": 1.213
  },
  {
   "model": "gemini-3.1-flash-lite",
   "status": "ok",
   "kind": null,
   "tokens_in": 609,
   "tokens_out": 129,
   "tokens_cached": null,
   "cost_usd": 0.0005052,
   "cost_estimated": false,
   "first_token_s": 1.873,
   "duration_s": 2.359
  },
  {
   "model": "gemini-3.1-flash-lite",
   "status": "ok",
   "kind": null,
   "tokens_in": 670,
   "tokens_out": 185,
   "tokens_cached": null,
   "cost_usd": 0.0006635,
   "cost_estimated": false,
   "first_token_s": 0.932,
   "duration_s": 1.533
  },
  {
   "model": "gemini-3.1-flash-lite",
   "status": "ok",
   "kind": null,
   "tokens_in": 576,
   "tokens_out": 125,
   "tokens_cached": null,
   "cost_usd": 0.0004853,
   "cost_estimated": false,
   "first_token_s": 1.623,
   "duration_s": 1.904
  },
  {
   "model": "gemini-3.1-flash-lite",
   "status": "ok",
   "kind": null,
   "tokens_in": 610,
   "tokens_out": 140,
   "tokens_cached": null,
   "cost_usd": 0.000533,
   "cost_estimated": false,
   "first_token_s": 0.774,
   "duration_s": 1.148
  },
  {
   "model": "gemini-3.1-flash-lite",
   "status": "ok",
   "kind": null,
   "tokens_in": 591,
   "tokens_out": 140,
   "tokens_cached": null,
   "cost_usd": 0.0005273,
   "cost_estimated": false,
   "first_token_s": 0.885,
   "duration_s": 1.314
  },
  {
   "model": "gemini-3.1-flash-lite",
   "status": "ok",
   "kind": null,
   "tokens_in": 592,
   "tokens_out": 173,
   "tokens_cached": null,
   "cost_usd": 0.0006101,
   "cost_estimated": false,
   "first_token_s": 0.463,
   "duration_s": 1.09
  },
  {
   "model": "gemini-3.1-flash-lite",
   "status": "error",
   "kind": "timeout",
   "tokens_in": null,
   "tokens_out": null,
   "tokens_cached": null,
   "cost_usd": 0.0,
   "cost_estimated": false,
   "first_token_s": null,
   "duration_s": 8.003
  },
  {
   "model": "gemini-3.1-flash-lite",
   "status": "ok",
   "kind": null,
   "tokens_in": 680,
   "tokens_out": 162,
   "tokens_cached": null,
   "cost_usd": 0.000609,
   "cost_estimated": false,
   "first_token_s": 0.839,
   "duration_s": 1.286
  },
  {
   "model": "gemini-3.1-flash-lite",
   "status": "ok",
   "kind": null,
   "tokens_in": 589,
   "tokens_out": 114,
   "tokens_cached": null,
   "cost_usd": 0.0004617,
   "cost_estimated": false,
   "first_token_s": 0.823,
   "duration_s": 1.168
  }
 ],
 "analyze_spend": "=== spend\nразом за звертання: 0.005486 $; токенів вхід 6186, вихід 1452\nза день: 2026-12-02: 0.005486 $\nза модель: gemini-3.1-flash-lite: 0.005486 $\nза клієнта: eval: 0.005486 $\nсередня вартість чернетки (не з кешу): 0.000549 $; найдорожча: 0.000664 $\nчастка на невдалі спроби: 0.0%; на запасний варіант: 0.0%\nзаписів спроб без вартості: 0; з оцінкою: 0",
 "analyze_slow": "=== slow\nусі спроби: n=11; тривалість p50=1.31 p95=8.00 max=8.00 с; перший фрагмент p50=0.87 p95=1.87 с; черга p95=0.00 с\nвдалі: n=10; тривалість p50=1.29 p95=2.36 max=2.36 с; перший фрагмент p50=0.87 p95=1.87 с; черга p95=0.00 с\nзапити цілком (без кешу): n=20; p50=1.09 p95=2.41 max=9.44 с\nнайдовші спроби (с: тривалість / черга / до 1-го фрагмента / генерація після нього):\n    8.00 / 0.00 / — / —  error:timeout  openai/gemini-3.1-flash-lite спроба 1  draft=1957a498 req=020ba805a1ac\n    2.36 / 0.00 / 1.87 / 0.49  ok  openai/gemini-3.1-flash-lite спроба 1  draft=76d47a1b req=02725049a467\n    2.23 / 0.00 / 1.62 / 0.61  ok  openai/gemini-3.1-flash-lite спроба 1  draft=b01791f6 req=5ef9a874
```

## 18. Вартість без usage

```json
{
 "orders": [
  {
   "request_id": "d01",
   "status": "failed",
   "attempts": 1,
   "cached": false,
   "cost": 0.0001974,
   "cost_estimated": true,
   "provider": "mock",
   "fallback": false,
   "error": "unavailable"
  }
 ],
 "attempt_log": [
  {
   "status": "error",
   "kind": "unavailable",
   "partial_chars": 70,
   "cost_usd": 0.0001974,
   "cost_estimated": true
  }
 ],
 "budget_spent": 0.000197
}
```

## 19. Журнал за день

```json
{
 "analyze_all": "\n=== summary\nзаписів: 806; від 2026-12-02T21:24:20.429+00:00 до 2026-12-02T21:26:17.191+00:00\nрівні: {'INFO': 764, 'WARNING': 26, 'ERROR': 16}\nподії:\n     116  llm.attempt.start\n     116  llm.attempt\n     114  draft.created\n     114  http.request\n     114  llm.request\n     107  draft.done\n      81  cache.miss\n      18  cache.bypass\n      15  cache.hit\n       7  draft.failed\n       2  budget.warning\n       2  budget.exceeded\n\n=== slow\nусі спроби: n=116; тривалість p50=0.68 p95=1.19 max=3.41 с; перший фрагмент p50=0.30 p95=0.30 с; черга p95=0.97 с\nвдалі: n=92; тривалість p50=0.76 p95=1.31 max=3.41 с; перший фрагмент p50=0.30 p95=0.30 с; черга p95=1.51 с\nзапити цілком (без кешу): n=99; p50=0.76 p95=2.90 max=5.29 с\nнайдовші спроби (с: тривалість / черга / до 1-го фрагмента / генерація після нього):\n    3.41 / 0.00 / 3.00 / 0.41  ok  mock/mock-1 спроба 1  draft=88bc5ddf req=d7520e6bd43b\n    3.38 / 0.00 / 3.00 / 0.38  ok  mock/mock-1 спроба 1  draft=e63c4faa req=d9cd277636a3\n    1.71 / 2.67 / 0.30 / 1.41  ok  mock/mock-1 спроба 1  draft=2510c681 req=f05b615c3070\n    1.51 / 2.69 / 0.30 / 1.21  ok  mock/mock-1 спроба 1  draft=3066999b req=9f501c4022ce\n    1.51 / 0.00 / 0.30 / 1.21  ok  mock/mock-1 спроба 1  draft=9c002ea1 req=7358d8482c64\n    1.31 / 1.59 / 0.30 / 1.01  ok  mock/mock-1 спроба 1  draft=8e018b92 req=852dd75b6f95\n    1.19 / 1.51 / 0.30 / 0.89  ok  mock/mock-1 спроба 1  draft=17b5a656 req=7b53e80af284\n    0.97 / 0.97 / 0.30 / 0.67  ok  mock/mock-1 спроба 1  draft=34d295ed req=a53378478e12\n    0.97 / 0.00 / 0.30 / 0.67  ok  mock/mock-1 спроба 1  draft=124eb0e3 req=7f767f36eba3\n    0.97 / 0.00 / 0.30 / 0.67  ok  mock/mock-1 спроба 1  draft=50314c22 req=133718384819\nза провайдером і годиною (p50 / p95 с, n):\n  mock      2026-12-02T21  0.68 / 1.19  n=116\n\n=== failed\nспроб усього 116, невдалих 24\n  unavailable    22  (після них повторювали: 18)\n  auth            2  (після них повторювали: 0)\nостаточних збоїв чернеток: 7 {'unavailable': 4, 'auth': 2, 'budget': 1}\nчернеток із невдалою першою спробою: 15; урятовано повтором/запасним: 9\nвартість невдалих спроб: 0.002767 $ (з них оцінка: 15 записів)\nзбоїв без повтору (auth/bad_request/budget): 2; чи повторювали їх: False\n\n=== repeated\nключів кешу: 9; повторювалися: 8\n  4c654c64ae54…  разів 18, з них до провайдера 15, звернення d02, версія drafts-v1+1d4fcd27\n  31912de0263e…  разів 17, з них до провайдера 16, звернення d03, версія drafts-v1+1d4fcd27\n  8d7cf3863788…  разів 16, з них до провайдера 13, звернення d04, версія drafts-v1+1d4fcd27\n  7addc594b678…  разів 15, з них до провайдера 13, звернення d01, версія drafts-v1+1d4fcd27\n  71fc88b4f037…  разів 14, з них до провайдера 11, звернення d07, версія drafts-v1+1d4fcd27\n  7865fb734c43…  разів 12, з них до провайдера 11, звернення d05, версія drafts-v1+1d4fcd27\n  4b43b4f40801…  разів 12, з них до провайдера 11, звернення d06, версія drafts-v1+1d4fcd27\n  afd998b4b6c5…  разів 9, з них до провайдера 8, звернення d08, версія drafts-v1+1d4fcd27\nзапитів із кількома спробами: 12 {2: 6, 3: 6}\nсерії ≥3 замовлень за хвилину від клієнта: [('eval', '2026-12-02T21:24', 33), ('eval', '2026-12-02T21:25', 66), ('eval', '2026-12-02T21:26', 14)]\n\n=== spend\nразом за звертання: 0.042398 $; токенів вхід 37430, вихід 11361\nза день: 2026-12-02: 0.042398 $\nза модель: mock-1: 0.042398 $\nза клієнта: eval: 0.041997 $; op-1: 0.000401 $\nсередня вартість чернетки (не з кешу): 0.000446 $; найдорожча: 0.000760 $\nчастка на невдалі спроби: 6.5%; на запасний варіант: 0.0%\nзаписів спроб без вартості: 0; з оцінкою: 15\n  2026-12-02T21:26:11.563+00:00 budget.warning витрачено 0.0026185 $ з 0.003 $\n  2026-12-02T21:26:12.325+00:00 budget.exceeded витрачено 0.0030116 $ з 0.003 $\n  2026-12-02T21:26:15.702+00:00 budget.warning витрачено 0.0009057 $ з 0.0011 $\n  2026-12-02T21:26:15.825+00:00 budget.exceeded витрачено 0.0013064 $ з 0.0011 $\n\n=== cache\nвлучань 15, промахів 81, обходів (fresh) 18; частка влучань 15.6%\nзаощаджено звертань до провайдера ≈ 15, грошей ≈ 0.006690 $, часу очікування ≈ 16.1 с (за середнім платним запитом)\nнайчастіше з кешу: [('d02', 3), ('d04', 3), ('d07', 3), ('d01', 2), ('d03', 1)]\n"
}
```
