# Нівелір-помічник

Застосунок для техніка-геодезиста або студента на геодезичній практиці: із
польового журналу технічного нівелювання (набраний текст у вільній формі або
фото сторінки) він складає таблицю станцій, рахує перевищення, нев'язку
ходу, допуск, поправки й відмітки — і показує, де даних не вистачає.
**Модель лише читає журнал; усі числа рахує код; хід приймає людина.**

* Постановка — [docs/passport.md](docs/passport.md), план — [docs/backlog.md](docs/backlog.md)
* Архітектура — [docs/architecture.md](docs/architecture.md), рішення — [docs/adr/](docs/adr/),
  API — [docs/api.md](docs/api.md)
* Стани інтерфейсу — [docs/ui-states.md](docs/ui-states.md)
* Надійність — [docs/reliability.md](docs/reliability.md), вимірювання — [docs/measurements.md](docs/measurements.md)
* Оцінювання й безпека — [docs/evaluation.md](docs/evaluation.md)
* Розгортання — [docs/deployment.md](docs/deployment.md)
* Використання AI в роботі — [AI_USAGE.md](AI_USAGE.md)

## Швидкий запуск без ключа (підставний провайдер)

Потрібен Python 3.12+.

```bash
git clone <адреса репозиторію> nivelir && cd nivelir
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                     # LLM_PROVIDER=mock — ключ не потрібен
python -m app.init_data                                  # схема сховища (безпечно повторювати)
python -m app                                            # http://127.0.0.1:8000
```

Перевірка: `curl http://127.0.0.1:8000/api/health` → `"status": "ok"`, `"mode": "mock"`.
На сторінці натисніть «Вставити приклад» → «Обробити журнал».

## Зі справжньою моделлю

У `.env`:

```
LLM_PROVIDER=openai
LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
LLM_API_KEY=<ключ AI Studio — окремий для цього проєкту>
LLM_MODEL=gemini-3.1-flash-lite
BUDGET_DAILY_USD=1.00
```

Без ключа застосунок не стартує й пише, якої змінної бракує. Демонстрація на
записаних відповідях моделі (без ключа й мережі): `LLM_PROVIDER=recorded`,
`RECORD_MODE=replay`.

## Команди

| Що | Команда |
|---|---|
| сервер | `python -m app` |
| ініціалізація даних | `python -m app.init_data` |
| усі тести (мережа заблокована) | `pip install -r requirements-dev.txt && python -m pytest` |
| тести зі справжньою моделлю | `LIVE_TESTS=1 python -m pytest -m live` |
| прогін набору прикладів | `python -m eval.run --cases eval/cases.json --k 3 --label <мітка>` |
| оцінка читання фото | `python -m eval.ocr_eval` |
| аналіз журналу | `python -m eval.analyze logs/app.jsonl` |
| оновити опис API | `python -m eval.openapi_dump` |
| перевірка залежностей | `pip-audit -r requirements.txt` |

Змінні середовища — з поясненнями в [.env.example](.env.example).

## Структура

```
app/            сервер (шари — docs/architecture.md)
  providers/    контракт провайдера, mock, openai_compat, recorded
prompts/        шаблони інструкцій з версіями (parse, ocr)
web/            сторінка (HTML + JS без збирання)
eval/           набір прикладів, прогін, перевірки, аналіз журналу
tests/          pytest; recordings/ — записані відповіді моделі
samples/images/ зображення сторінок журналу з відомим текстом (ПР16)
docs/           паспорт, архітектура, рішення, контракти, вимірювання
```

## Розгортання

Docker-образ (`Dockerfile`) і Blueprint для Render (`render.yaml`); секрети
`LLM_API_KEY` (окремий ключ) і `APP_ACCESS_TOKEN` задаються в кабінеті
платформи. Перевірка після розгортання:

```bash
python -m eval.smoke https://<адреса> --token <код доступу>
```

Повна інструкція, рішення щодо стану, відкат — [docs/deployment.md](docs/deployment.md).

## Відомі обмеження

* Лише технічне нівелювання й IV клас, один горизонт, без подвійних ходів.
* Фото в наборі оцінювання — синтетичні (рукописний шрифт); на справжніх
  фото з тінню, закресленнями й поганим почерком якість читання нижча —
  тому прочитаний текст і таблицю завжди показано людині для перевірки.
* Перевірка «число є у вході» не ловить перестановку двох чисел, які обидва є
  в журналі (задній ↔ передній) — таку помилку видно лише за нев'язкою або очима.
* На безкоштовному Render сховище й лічильник бюджету скидаються під час
  перезапуску (компенсація — ліміт у кабінеті провайдера, див. deployment.md).
* Події обробки — у пам'яті одного процесу; кілька процесів не підтримуються.
