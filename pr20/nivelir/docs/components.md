# Ланки системи: джерело й ліцензія

| Ланка | Роль | Джерело | Ліцензія / умови |
|---|---|---|---|
| Gemini 3.1 Flash-Lite | розбір журналу, читання фото | Google AI Studio, OpenAI-сумісний API (`generativelanguage.googleapis.com/v1beta/openai/`) | Gemini API Additional Terms of Service; дані безкоштовного рівня можуть використовуватися для покращення продуктів Google — тому в журналі немає персональних даних, імена з фото замінюються |
| FastAPI 0.165.0 | веб-рівень | PyPI | MIT |
| Starlette 1.10.0 | основа FastAPI | PyPI | BSD-3-Clause |
| Uvicorn 0.55.0 | сервер | PyPI | BSD-3-Clause |
| Pydantic 2.14.4 | моделі даних, схема виходу | PyPI | MIT |
| openai 3.62.2 (+ httpx2) | клієнт OpenAI-сумісного API | PyPI | Apache-2.0 (httpx2 — BSD-3-Clause) |
| python-dotenv 1.2.4 | читання `.env` локально | PyPI | BSD-3-Clause |
| SQLite | сховище | стандартна бібліотека Python | public domain |
| Шрифт Caveat | лише для генерації синтетичних фото (`eval/make_images.py`), у репозиторії немає | Google Fonts | SIL Open Font License 1.1 |
| pytest, httpx, Pillow, pip-audit | тести, генерація зображень, аудит залежностей (лише розробка) | PyPI | MIT / BSD / MIT-CMU (Pillow) / Apache-2.0 |
| Python 3.12 | середовище виконання | python.org / образ `python:3.12.8-slim-bookworm` | PSF License |

Повний перелік із транзитивними залежностями та точними версіями —
`requirements.txt` (робочі) і `requirements-dev.txt` (розробка). Перевірка
вразливостей: `pip-audit -r requirements.txt` — результат у
`docs/evaluation.md`, розділ «Перевірки навколо моделі».
