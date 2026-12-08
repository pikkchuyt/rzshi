# ПР7 — перевірка вилучення (автоматичне зведення)

- **oracle** (oracle — правильні значення замість моделі): модель `gemini-3.1-flash-lite`, IMAGE_MAX_SIDE=1600, формат png, response_format=json_schema, 2026-11-17 11:52:44
- **base**: модель `gemini-3.1-flash-lite`, IMAGE_MAX_SIDE=1600, формат png, response_format=json_schema, 2026-11-17 11:52:44
- **side800**: модель `gemini-3.1-flash-lite`, IMAGE_MAX_SIDE=800, формат png, response_format=json_schema, 2026-11-17 12:00:34

## oracle — за видами якості

| Варіант | Файлів | Полів ok | Помилок | Пропусків | Вигадок | Спіймано правилами | Тихих помилок | Критичні ok | Рішення збіглося | Токени запиту (сер.) |
|---|---|---|---|---|---|---|---|---|---|---|
| clean | 9 | 283/283 | 0 | 0 | 0 | 0/0 | 0 | 27/27 | 9/9 | — |
| blur | 3 | 126/126 | 0 | 0 | 0 | 0/0 | 0 | 9/9 | 3/3 | — |
| lowres | 3 | 126/126 | 0 | 0 | 0 | 0/0 | 0 | 9/9 | 3/3 | — |
| jpeg | 3 | 126/126 | 0 | 0 | 0 | 0/0 | 0 | 9/9 | 3/3 | — |
| faded | 3 | 126/126 | 0 | 0 | 0 | 0/0 | 0 | 9/9 | 3/3 | — |
| photo | 3 | 126/126 | 0 | 0 | 0 | 0/0 | 0 | 9/9 | 3/3 | — |
| crop | 3 | 126/126 | 0 | 0 | 0 | 0/0 | 0 | 9/9 | 3/3 | — |
| own | 2 | 64/64 | 0 | 0 | 0 | 0/0 | 0 | 6/6 | 2/2 | — |

Матриця рішень (очікувано → ухвалено): auto → auto: 16; reject → reject: 1; review → review: 12

| Файл | Рішення (очік.) | Правила (error) | Не спрацювали очікувані | Невірні поля (не спіймані) | Тихі | Розмір → | Час, с | Токени |
|---|---|---|---|---|---|---|---|---|
| clean/rahunok-01.png | auto (auto) | — | — | — | — | — | — | — |
| degraded/rahunok-01-blur.jpg | auto (auto) | — | — | — | — | — | — | — |
| degraded/rahunok-01-lowres.jpg | auto (auto) | — | — | — | — | — | — | — |
| degraded/rahunok-01-jpeg.jpg | auto (auto) | — | — | — | — | — | — | — |
| degraded/rahunok-01-faded.jpg | auto (auto) | — | — | — | — | — | — | — |
| degraded/rahunok-01-photo.jpg | auto (auto) | — | — | — | — | — | — | — |
| degraded/rahunok-01-crop.jpg | review (review) | missing_required | — | — | — | — | — | — |
| clean/rahunok-02.png | auto (auto) | — | — | — | — | — | — | — |
| clean/rahunok-03.png | auto (auto) | — | — | — | — | — | — | — |
| degraded/rahunok-03-blur.jpg | auto (auto) | — | — | — | — | — | — | — |
| degraded/rahunok-03-lowres.jpg | auto (auto) | — | — | — | — | — | — | — |
| degraded/rahunok-03-jpeg.jpg | auto (auto) | — | — | — | — | — | — | — |
| degraded/rahunok-03-faded.jpg | auto (auto) | — | — | — | — | — | — | — |
| degraded/rahunok-03-photo.jpg | auto (auto) | — | — | — | — | — | — | — |
| degraded/rahunok-03-crop.jpg | review (review) | missing_required | — | — | — | — | — | — |
| clean/rahunok-04.png | auto (auto) | — | — | — | — | — | — | — |
| clean/rahunok-05.png | review (review) | arithmetic_line | — | — | — | — | — | — |
| degraded/rahunok-05-blur.jpg | review (review) | arithmetic_line | — | — | — | — | — | — |
| degraded/rahunok-05-lowres.jpg | review (review) | arithmetic_line | — | — | — | — | — | — |
| degraded/rahunok-05-jpeg.jpg | review (review) | arithmetic_line | — | — | — | — | — | — |
| degraded/rahunok-05-faded.jpg | review (review) | arithmetic_line | — | — | — | — | — | — |
| degraded/rahunok-05-photo.jpg | review (review) | arithmetic_line | — | — | — | — | — | — |
| degraded/rahunok-05-crop.jpg | review (review) | arithmetic_line, missing_required | — | — | — | — | — | — |
| clean/rahunok-06.png | review (review) | iban_checksum, iban_registry | — | — | — | — | — | — |
| clean/rahunok-07.png | review (review) | buyer | — | — | — | — | — | — |
| clean/rahunok-08.png | review (review) | iban_registry | — | — | — | — | — | — |
| clean/nakladna-09.png | reject (reject) | document_type | — | — | — | — | — | — |
| own/rahunok-02-own-blur-faded.jpg | auto (auto) | — | — | — | — | — | — | — |
| own/rahunok-04-own-tilt-noise.jpg | auto (auto) | — | — | — | — | — | — | — |

## base — за видами якості

| Варіант | Файлів | Полів ok | Помилок | Пропусків | Вигадок | Спіймано правилами | Тихих помилок | Критичні ok | Рішення збіглося | Токени запиту (сер.) |
|---|---|---|---|---|---|---|---|---|---|---|
| clean | 9 | 267/283 | 15 | 1 | 0 | 1/15 | 7 | 27/27 | 8/9 | 1701 |
| blur | 3 | 123/126 | 3 | 0 | 0 | 0/3 | 3 | 9/9 | 3/3 | 1701 |
| lowres | 3 | 123/126 | 3 | 0 | 0 | 0/3 | 3 | 9/9 | 3/3 | 1701 |
| jpeg | 3 | 121/126 | 5 | 0 | 0 | 0/5 | 5 | 9/9 | 3/3 | 1701 |
| faded | 3 | 118/126 | 8 | 0 | 0 | 0/8 | 8 | 9/9 | 3/3 | 1701 |
| photo | 3 | 121/126 | 5 | 0 | 0 | 1/5 | 4 | 9/9 | 3/3 | 1689 |
| crop | 3 | 121/126 | 5 | 0 | 0 | 1/5 | 0 | 9/9 | 3/3 | 1695 |
| own | 2 | 62/64 | 1 | 1 | 0 | 0/1 | 0 | 6/6 | 1/2 | 1687 |

Матриця рішень (очікувано → ухвалено): auto → auto: 14; auto → review: 2; reject → reject: 1; review → review: 12

| Файл | Рішення (очік.) | Правила (error) | Не спрацювали очікувані | Невірні поля (не спіймані) | Тихі | Розмір → | Час, с | Токени |
|---|---|---|---|---|---|---|---|---|
| clean/rahunok-01.png | auto (auto) | — | — | items.0.name: навушники бездротові оріон x2, чорні → навушники бездротові оріон х2, чорні ✗; items.1.name: навушники бездротові оріон x2, білі → навушники бездротові оріон х2, білі ✗; items.2.name: чохол-зарядка для оріон x2 → чохол-зарядка для оріон х2 ✗ | items.0.name, items.1.name, items.2.name | 1240×1754 → 1131×1600 | 3.543 | 1701 |
| degraded/rahunok-01-blur.jpg | auto (auto) | — | — | items.0.name: навушники бездротові оріон x2, чорні → навушники бездротові оріон х2, чорні ✗; items.1.name: навушники бездротові оріон x2, білі → навушники бездротові оріон х2, білі ✗; items.2.name: чохол-зарядка для оріон x2 → чохол-зарядка для оріон х2 ✗ | items.0.name, items.1.name, items.2.name | 1240×1754 → 1131×1600 | 5.413 | 1701 |
| degraded/rahunok-01-lowres.jpg | auto (auto) | — | — | items.0.name: навушники бездротові оріон x2, чорні → навушники бездротові оріон х2, чорні ✗; items.1.name: навушники бездротові оріон x2, білі → навушники бездротові оріон х2, білі ✗; items.2.name: чохол-зарядка для оріон x2 → чохол-зарядка для оріон х2 ✗ | items.0.name, items.1.name, items.2.name | 396×561 → 396×561 | 2.397 | 1701 |
| degraded/rahunok-01-jpeg.jpg | auto (auto) | — | — | items.0.name: навушники бездротові оріон x2, чорні → навушники бездротові оріон х2, чорні ✗; items.1.name: навушники бездротові оріон x2, білі → навушники бездротові оріон х2, білі ✗; items.2.name: чохол-зарядка для оріон x2 → чохол-зарядка для оріон х2 ✗ | items.0.name, items.1.name, items.2.name | 1240×1754 → 1131×1600 | 2.736 | 1701 |
| degraded/rahunok-01-faded.jpg | auto (auto) | — | — | number: оа-0917 → oa-0917 ✗; items.0.name: навушники бездротові оріон x2, чорні → навушники бездротові оріон х2, чорні ✗; items.1.name: навушники бездротові оріон x2, білі → навушники бездротові оріон х2, білі ✗; items.2.name: чохол-зарядка для оріон x2 → чохол-зарядка для оріон х2 ✗ | number, items.0.name, items.1.name, items.2.name | 1240×1754 → 1131×1600 | 3.812 | 1701 |
| degraded/rahunok-01-photo.jpg | auto (auto) | — | — | items.0.name: навушники бездротові оріон x2, чорні → навушники бездротові оріон х2, чорні ✗; items.1.name: навушники бездротові оріон x2, білі → навушники бездротові оріон х2, білі ✗; items.2.name: чохол-зарядка для оріон x2 → чохол-зарядка для оріон х2 ✗ | items.0.name, items.1.name, items.2.name | 1240×1789 → 1109×1600 | 2.936 | 1689 |
| degraded/rahunok-01-crop.jpg | review (review) | unreadable | missing_required | items.0.name: навушники бездротові оріон x2, чорні → навушники бездротові оріон х2, чорні ✗; items.1.name: навушники бездротові оріон x2, білі → навушники бездротові оріон х2, білі ✗; items.2.name: чохол-зарядка для оріон x2 → чохол-зарядка для оріон х2 ✗ | — | 1240×678 → 1240×678 | 23.814 | 1689 |
| clean/rahunok-02.png | review (auto) | format | — | vat: 0.00 → None ✗ | — | 1240×1754 → 1131×1600 | 4.092 | 1701 |
| clean/rahunok-03.png | auto (auto) | — | — | items.0.name: роутер альтаїр ax3, wi-fi 6 → роутер альтаїр ах3, wi-fi 6 ✗; items.1.name: роутер альтаїр ax3 pro, wi-fi 6e → роутер альтаїр ах3 pro, wi-fi 6e ✗; items.2.name: mesh-модуль альтаїр m2 → mesh-модуль альтаїр м2 ✗; items.8.name: кріплення настінне для ax3 → кріплення настінне для ах3 ✗ | items.0.name, items.1.name, items.2.name, items.8.name | 1240×1754 → 1131×1600 | 5.281 | 1701 |
| degraded/rahunok-03-blur.jpg | auto (auto) | — | — | — | — | 1240×1754 → 1131×1600 | 4.452 | 1701 |
| degraded/rahunok-03-lowres.jpg | auto (auto) | — | — | — | — | 396×561 → 396×561 | 4.668 | 1701 |
| degraded/rahunok-03-jpeg.jpg | auto (auto) | — | — | items.2.name: mesh-модуль альтаїр m2 → mesh-модуль альтаїр м2 ✗; items.8.name: кріплення настінне для ax3 → кріплення настінне для ах3 ✗ | items.2.name, items.8.name | 1240×1754 → 1131×1600 | 4.159 | 1701 |
| degraded/rahunok-03-faded.jpg | auto (auto) | — | — | items.0.name: роутер альтаїр ax3, wi-fi 6 → роутер альтаїр ах3, wi-fi 6 ✗; items.1.name: роутер альтаїр ax3 pro, wi-fi 6e → роутер альтаїр ах3 pro, wi-fi 6e ✗; items.2.name: mesh-модуль альтаїр m2 → mesh-модуль альтаїр м2 ✗; items.8.name: кріплення настінне для ax3 → кріплення настінне для ах3 ✗ | items.0.name, items.1.name, items.2.name, items.8.name | 1240×1754 → 1131×1600 | 4.889 | 1701 |
| degraded/rahunok-03-photo.jpg | auto (auto) | — | — | items.2.name: mesh-модуль альтаїр m2 → mesh-модуль альтаїр м2 ✗ | items.2.name | 1240×1789 → 1109×1600 | 4.123 | 1689 |
| degraded/rahunok-03-crop.jpg | review (review) | unreadable | missing_required | items.2.name: mesh-модуль альтаїр m2 → mesh-модуль альтаїр м2 ✗ | — | 1240×950 → 1240×950 | 40.964 | 1711 |
| clean/rahunok-04.png | auto (auto) | — | — | — | — | 1240×1754 → 1131×1600 | 6.442 | 1701 |
| clean/rahunok-05.png | review (review) | arithmetic_line | — | items.2.name: набір фільтрів hepa для r10 (3 шт.) → набір фільтрів нера для r10 (3 шт.) | — | 1240×1754 → 1131×1600 | 6.83 | 1701 |
| degraded/rahunok-05-blur.jpg | review (review) | arithmetic_line | — | — | — | 1240×1754 → 1131×1600 | 7.376 | 1701 |
| degraded/rahunok-05-lowres.jpg | review (review) | arithmetic_line | — | — | — | 396×561 → 396×561 | 3.785 | 1701 |
| degraded/rahunok-05-jpeg.jpg | review (review) | arithmetic_line | — | — | — | 1240×1754 → 1131×1600 | 36.581 | 1701 |
| degraded/rahunok-05-faded.jpg | review (review) | arithmetic_line | — | — | — | 1240×1754 → 1131×1600 | 3.524 | 1701 |
| degraded/rahunok-05-photo.jpg | review (review) | arithmetic_line | — | items.2.name: набір фільтрів hepa для r10 (3 шт.) → набір фільтрів нера для r10 (3 шт.) | — | 1240×1789 → 1109×1600 | 3.087 | 1689 |
| degraded/rahunok-05-crop.jpg | review (review) | arithmetic_line, missing_required | — | items.2.name: набір фільтрів hepa для r10 (3 шт.) → набір фільтрів нера для r10 (3 шт.) | — | 1240×718 → 1240×718 | 4.854 | 1684 |
| clean/rahunok-06.png | review (review) | iban_checksum, iban_registry | — | items.0.name: навушники бездротові оріон x2, чорні → навушники бездротові оріон х2, чорні ✗; items.1.name: амбушури змінні оріон x2 (пара) → амбушури змінні оріон х2 (пара) ✗ | — | 1240×1754 → 1131×1600 | 21.691 | 1701 |
| clean/rahunok-07.png | review (review) | buyer | — | items.0.name: роутер альтаїр ax3, wi-fi 6 → роутер альтаїр ах3, wi-fi 6 ✗; items.1.name: mesh-модуль альтаїр m2 → mesh-модуль альтаїр м2 ✗ | — | 1240×1754 → 1131×1600 | 2.435 | 1701 |
| clean/rahunok-08.png | review (review) | iban_registry | — | — | — | 1240×1754 → 1131×1600 | 2.805 | 1701 |
| clean/nakladna-09.png | reject (reject) | document_type | — | items.0.name: роутер альтаїр ax3, wi-fi 6 → роутер альтаїр ах3, wi-fi 6 ✗; items.1.name: роутер альтаїр ax3 pro, wi-fi 6e → роутер альтаїр ах3 pro, wi-fi 6e ✗; items.2.name: mesh-модуль альтаїр m2 → mesh-модуль альтаїр м2 ✗ | — | 1240×1754 → 1131×1600 | 8.411 | 1701 |
| own/rahunok-02-own-blur-faded.jpg | review (auto) | format | — | vat: 0.00 → None ✗; items.2.name: коробка картонна 30×20×10 см → коробка картонна 30х20х10 см ✗ | — | 1240×1754 → 1131×1600 | 4.077 | 1701 |
| own/rahunok-04-own-tilt-noise.jpg | auto (auto) | — | — | — | — | 816×1102 → 816×1102 | 3.73 | 1673 |

## side800 — за видами якості

| Варіант | Файлів | Полів ok | Помилок | Пропусків | Вигадок | Спіймано правилами | Тихих помилок | Критичні ok | Рішення збіглося | Токени запиту (сер.) |
|---|---|---|---|---|---|---|---|---|---|---|
| clean | 9 | 269/283 | 14 | 0 | 0 | 1/14 | 6 | 27/27 | 9/9 | 1701 |
| blur | 3 | 123/126 | 3 | 0 | 0 | 0/3 | 3 | 9/9 | 3/3 | 1701 |
| lowres | 3 | 123/126 | 3 | 0 | 0 | 0/3 | 3 | 9/9 | 3/3 | 1701 |
| jpeg | 3 | 121/126 | 5 | 0 | 0 | 0/5 | 5 | 9/9 | 3/3 | 1701 |
| faded | 3 | 120/126 | 6 | 0 | 0 | 0/6 | 6 | 9/9 | 3/3 | 1701 |
| photo | 3 | 120/126 | 6 | 0 | 0 | 1/6 | 5 | 9/9 | 3/3 | 1689 |
| crop | 3 | 119/126 | 7 | 0 | 0 | 0/7 | 0 | 9/9 | 3/3 | 1695 |
| own | 2 | 62/64 | 1 | 1 | 0 | 0/1 | 0 | 6/6 | 1/2 | 1687 |

Матриця рішень (очікувано → ухвалено): auto → auto: 15; auto → review: 1; reject → reject: 1; review → review: 12

| Файл | Рішення (очік.) | Правила (error) | Не спрацювали очікувані | Невірні поля (не спіймані) | Тихі | Розмір → | Час, с | Токени |
|---|---|---|---|---|---|---|---|---|
| clean/rahunok-01.png | auto (auto) | — | — | items.0.name: навушники бездротові оріон x2, чорні → навушники бездротові оріон х2, чорні ✗; items.1.name: навушники бездротові оріон x2, білі → навушники бездротові оріон х2, білі ✗; items.2.name: чохол-зарядка для оріон x2 → чохол-зарядка для оріон х2 ✗ | items.0.name, items.1.name, items.2.name | 1240×1754 → 566×800 | 4.727 | 1701 |
| degraded/rahunok-01-blur.jpg | auto (auto) | — | — | items.0.name: навушники бездротові оріон x2, чорні → навушники бездротові оріон х2, чорні ✗; items.1.name: навушники бездротові оріон x2, білі → навушники бездротові оріон х2, білі ✗; items.2.name: чохол-зарядка для оріон x2 → чохол-зарядка для оріон х2 ✗ | items.0.name, items.1.name, items.2.name | 1240×1754 → 566×800 | 4.339 | 1701 |
| degraded/rahunok-01-lowres.jpg | auto (auto) | — | — | items.0.name: навушники бездротові оріон x2, чорні → навушники бездротові оріон х2, чорні ✗; items.1.name: навушники бездротові оріон x2, білі → навушники бездротові оріон х2, білі ✗; items.2.name: чохол-зарядка для оріон x2 → чохол-зарядка для оріон х2 ✗ | items.0.name, items.1.name, items.2.name | 396×561 → 396×561 | 6.11 | 1701 |
| degraded/rahunok-01-jpeg.jpg | auto (auto) | — | — | items.0.name: навушники бездротові оріон x2, чорні → навушники бездротові оріон х2, чорні ✗; items.1.name: навушники бездротові оріон x2, білі → навушники бездротові оріон х2, білі ✗; items.2.name: чохол-зарядка для оріон x2 → чохол-зарядка для оріон х2 ✗ | items.0.name, items.1.name, items.2.name | 1240×1754 → 566×800 | 6.486 | 1701 |
| degraded/rahunok-01-faded.jpg | auto (auto) | — | — | number: оа-0917 → oa-0917 ✗; items.0.name: навушники бездротові оріон x2, чорні → навушники бездротові оріон х2, чорні ✗; items.1.name: навушники бездротові оріон x2, білі → навушники бездротові оріон х2, білі ✗; items.2.name: чохол-зарядка для оріон x2 → чохол-зарядка для оріон х2 ✗ | number, items.0.name, items.1.name, items.2.name | 1240×1754 → 566×800 | 3.007 | 1701 |
| degraded/rahunok-01-photo.jpg | auto (auto) | — | — | items.0.name: навушники бездротові оріон x2, чорні → навушники бездротові оріон х2, чорні ✗; items.1.name: навушники бездротові оріон x2, білі → навушники бездротові оріон х2, білі ✗; items.2.name: чохол-зарядка для оріон x2 → чохол-зарядка для оріон х2 ✗ | items.0.name, items.1.name, items.2.name | 1240×1789 → 554×800 | 4.628 | 1689 |
| degraded/rahunok-01-crop.jpg | review (review) | missing_required | — | items.0.name: навушники бездротові оріон x2, чорні → навушники бездротові оріон х2, чорні ✗; items.1.name: навушники бездротові оріон x2, білі → навушники бездротові оріон х2, білі ✗; items.2.name: чохол-зарядка для оріон x2 → чохол-зарядка для оріон х2 ✗ | — | 1240×678 → 800×437 | 2.4 | 1689 |
| clean/rahunok-02.png | auto (auto) | — | — | items.2.name: коробка картонна 30×20×10 см → коробка картонна 30х20х10 см ✗ | items.2.name | 1240×1754 → 566×800 | 2.991 | 1701 |
| clean/rahunok-03.png | auto (auto) | — | — | items.2.name: mesh-модуль альтаїр m2 → mesh-модуль альтаїр м2 ✗; items.8.name: кріплення настінне для ax3 → кріплення настінне для ах3 ✗ | items.2.name, items.8.name | 1240×1754 → 566×800 | 3.542 | 1701 |
| degraded/rahunok-03-blur.jpg | auto (auto) | — | — | — | — | 1240×1754 → 566×800 | 5.036 | 1701 |
| degraded/rahunok-03-lowres.jpg | auto (auto) | — | — | — | — | 396×561 → 396×561 | 4.964 | 1701 |
| degraded/rahunok-03-jpeg.jpg | auto (auto) | — | — | items.2.name: mesh-модуль альтаїр m2 → mesh-модуль альтаїр м2 ✗; items.8.name: кріплення настінне для ax3 → кріплення настінне для ах3 ✗ | items.2.name, items.8.name | 1240×1754 → 566×800 | 3.226 | 1701 |
| degraded/rahunok-03-faded.jpg | auto (auto) | — | — | items.2.name: mesh-модуль альтаїр m2 → mesh-модуль альтаїр м2 ✗; items.8.name: кріплення настінне для ax3 → кріплення настінне для ах3 ✗ | items.2.name, items.8.name | 1240×1754 → 566×800 | 10.069 | 1701 |
| degraded/rahunok-03-photo.jpg | auto (auto) | — | — | items.2.name: mesh-модуль альтаїр m2 → mesh-модуль альтаїр м2 ✗; items.8.name: кріплення настінне для ax3 → кріплення настінне для ах3 ✗ | items.2.name, items.8.name | 1240×1789 → 554×800 | 13.769 | 1689 |
| degraded/rahunok-03-crop.jpg | review (review) | unreadable | missing_required | items.0.name: роутер альтаїр ax3, wi-fi 6 → роутер альтаїр ах3, wi-fi 6 ✗; items.1.name: роутер альтаїр ax3 pro, wi-fi 6e → роутер альтаїр ах3 pro, wi-fi 6e ✗; items.2.name: mesh-модуль альтаїр m2 → mesh-модуль альтаїр м2 ✗; items.8.name: кріплення настінне для ax3 → кріплення настінне для ах3 ✗ | — | 1240×950 → 800×613 | 14.237 | 1711 |
| clean/rahunok-04.png | auto (auto) | — | — | — | — | 1240×1754 → 566×800 | 21.621 | 1701 |
| clean/rahunok-05.png | review (review) | arithmetic_line | — | items.2.name: набір фільтрів hepa для r10 (3 шт.) → набір фільтрів нера для r10 (3 шт.) | — | 1240×1754 → 566×800 | 5.956 | 1701 |
| degraded/rahunok-05-blur.jpg | review (review) | arithmetic_line | — | — | — | 1240×1754 → 566×800 | 4.217 | 1701 |
| degraded/rahunok-05-lowres.jpg | review (review) | arithmetic_line | — | — | — | 396×561 → 396×561 | 3.02 | 1701 |
| degraded/rahunok-05-jpeg.jpg | review (review) | arithmetic_line | — | — | — | 1240×1754 → 566×800 | 3.142 | 1701 |
| degraded/rahunok-05-faded.jpg | review (review) | arithmetic_line | — | — | — | 1240×1754 → 566×800 | 2.428 | 1701 |
| degraded/rahunok-05-photo.jpg | review (review) | arithmetic_line | — | items.2.name: набір фільтрів hepa для r10 (3 шт.) → набір фільтрів нера для r10 (3 шт.) | — | 1240×1789 → 554×800 | 3.63 | 1689 |
| degraded/rahunok-05-crop.jpg | review (review) | arithmetic_line, missing_required | — | — | — | 1240×718 → 800×463 | 2.318 | 1684 |
| clean/rahunok-06.png | review (review) | iban_checksum, iban_registry | — | items.0.name: навушники бездротові оріон x2, чорні → навушники бездротові оріон х2, чорні ✗; items.1.name: амбушури змінні оріон x2 (пара) → амбушури змінні оріон х2 (пара) ✗ | — | 1240×1754 → 566×800 | 3.399 | 1701 |
| clean/rahunok-07.png | review (review) | buyer | — | items.0.name: роутер альтаїр ax3, wi-fi 6 → роутер альтаїр ах3, wi-fi 6 ✗; items.1.name: mesh-модуль альтаїр m2 → mesh-модуль альтаїр м2 ✗ | — | 1240×1754 → 566×800 | 2.48 | 1701 |
| clean/rahunok-08.png | review (review) | iban_registry | — | — | — | 1240×1754 → 566×800 | 6.265 | 1701 |
| clean/nakladna-09.png | reject (reject) | document_type | — | items.0.name: роутер альтаїр ax3, wi-fi 6 → роутер альтаїр ах3, wi-fi 6 ✗; items.1.name: роутер альтаїр ax3 pro, wi-fi 6e → роутер альтаїр ах3 pro, wi-fi 6e ✗; items.2.name: mesh-модуль альтаїр m2 → mesh-модуль альтаїр м2 ✗ | — | 1240×1754 → 566×800 | 4.111 | 1701 |
| own/rahunok-02-own-blur-faded.jpg | review (auto) | format | — | vat: 0.00 → None ✗; items.2.name: коробка картонна 30×20×10 см → коробка картонна 30х20х10 см ✗ | — | 1240×1754 → 566×800 | 2.79 | 1701 |
| own/rahunok-04-own-tilt-noise.jpg | auto (auto) | — | — | — | — | 816×1102 → 592×800 | 5.43 | 1673 |