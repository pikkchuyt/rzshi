# Сценарії збоїв «pr18-failures-mock»

| Сценарій | Що зробив застосунок | Що бачить людина | Журнал | Очікування |
|---|---|---|---|---|
| 1. провайдер 503 один раз → повтор | хід done; провайдер mock, запасна сходинка False, спроб 2 | результат | llm.attempt×2, llm.request×1, parse.valid×1, scenario.done×1, run.done×1 | ✓ |
| 2. провайдер 503 завжди → розбір правилами | хід done; провайдер rules, запасна сходинка True, спроб 0 | розібрано правилами без моделі — перевірте таблицю уважніше | llm.attempt×3, llm.request×1, parse.rules_fallback×1, scenario.done×1, run.done×1 | ✓ |
| 3. провайдер 503 завжди, без запасної сходинки | хід failed; провайдер None, запасна сходинка None, спроб None | Модель тимчасово недоступна (підставний збій). | llm.attempt×3, llm.request×1, run.failed×1 | ✓ |
| 4. модель «зависла» → таймаут бездіяльності → правила | хід done; провайдер rules, запасна сходинка True, спроб 0 | розібрано правилами без моделі — перевірте таблицю уважніше | llm.attempt×2, llm.request×1, parse.rules_fallback×1, scenario.done×1, run.done×1 | ✓ |
| 5. 429 провайдера з Retry-After → повтор | хід done; провайдер mock, запасна сходинка False, спроб 2 | результат | llm.attempt×2, llm.request×1, parse.valid×1, scenario.done×1, run.done×1 | ✓ |
| 6. ключ не прийнято (401) | хід failed; провайдер None, запасна сходинка None, спроб None | Ключ доступу до моделі не прийнято (підставний збій). | llm.attempt×1, llm.request×1, run.failed×1 | ✓ |
| 7. обірваний JSON двічі → invalid_output | хід failed; провайдер None, запасна сходинка None, спроб None | Не вдалося надійно розібрати журнал: відповідь моделі не пройшла перевірку. Спробуйте ще раз або перепишіть жу | llm.attempt×2, llm.request×2, parse.invalid×2, run.failed×1 | ✓ |
| 8. JSON не за схемою → invalid_output | хід failed; провайдер None, запасна сходинка None, спроб None | Не вдалося надійно розібрати журнал: відповідь моделі не пройшла перевірку. Спробуйте ще раз або перепишіть жу | llm.attempt×2, llm.request×2, parse.invalid×2, run.failed×1 | ✓ |
| 9. обрив потоку посередині → повтор | хід done; провайдер mock, запасна сходинка False, спроб 2 | результат | llm.attempt×2, llm.request×1, parse.valid×1, scenario.done×1, run.done×1 | ✓ |
| 10. запобіжник розімкнено → одразу правила | хід done; провайдер rules, запасна сходинка True, спроб 0 | розібрано правилами без моделі — перевірте таблицю уважніше | llm.request×1, parse.rules_fallback×1, scenario.done×1, run.done×1 | ✓ |
| 11. денний бюджет вичерпано | HTTP 429, Retry-After=6180 | Денний ліміт витрат на модель вичерпано. Ліміт відновиться 2026-12-03 00:00 UTC. |  | ✓ |
| 12. ліміт користувача | HTTP 429, Retry-After=60 | Забагато ходів за хвилину. Спробуйте через 60 с. | llm.attempt×1, llm.request×1, parse.valid×1, scenario.done×1, run.done×1 | ✓ |
| 13. читання фото недоступне → ocr_failed (текст працює) | хід failed; провайдер None, запасна сходинка None, спроб None | Фото не вдалося прочитати: сервіс читання зараз недоступний. Наберіть текст журналу вручну або спробуйте пізні | llm.attempt×3, llm.request×1, run.failed×1 | ✓ |
| 14. вимикач AI → лише правила, фото відхилено | хід done; провайдер rules, запасна сходинка True, спроб 0 | розібрано правилами без моделі — перевірте таблицю уважніше | parse.rules_fallback×1, scenario.done×1, run.done×1 | ✓ |
| 15. сховище недоступне → health degraded | health.status=degraded, storage=error | — |  | ✓ |
| 16. перезапуск посеред обробки → хід не висить | хід failed; провайдер None, запасна сходинка None, спроб None | Обробку перервано перезапуском сервера. Повторіть, будь ласка. | llm.attempt×1, llm.request×1, run.cancelled×1 | ✓ |
| 17. дедлайн запиту вичерпано (фото + розбір) | хід failed; провайдер None, запасна сходинка None, спроб None | Модель не відповіла вчасно. | llm.attempt×2, llm.request×2, ocr.done×1, run.failed×1 | ✓ |
