# Запуск із чистого середовища

## 03.12.2026 — новий клон, нове venv, лише за README (підставний провайдер)

```
git clone <репозиторій> nivelir && cd nivelir
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
cp .env.example .env
.venv/bin/python -m app.init_data      → «Сховище готове: data/nivelir.sqlite3 (перервано незавершених задач: 0)»
.venv/bin/python -m pytest -q          → 123 passed, 7 skipped (skipped — live і записані відповіді)
PORT=8799 .venv/bin/python -m app
curl localhost:8799/api/health         → "status":"ok","mode":"mock"
.venv/bin/python -m eval.smoke http://localhost:8799 --cases n01,e01  → УСЕ ПРОЙШЛО
LLM_PROVIDER=openai .venv/bin/python -m app (без ключа)
                                       → «Конфігурація неповна: LLM_API_KEY не задано…», код 2
```

Знахідки й виправлення:

1. У режимі `mock` health і сторінка показували назву справжньої моделі з
   `.env.example` (`gemini-3.1-flash-lite`), хоча відповідав підставний
   провайдер — виправлено: у режимі `mock` модель завжди `mock-1`.

## Справжній провайдер (macOS, Python 3.12)

Записи — у `docs/measurements.md` (перші виміряні виклики) і
`eval/runs/` (прогони). Ключ — у `.env`, якого немає в репозиторії.

## Перевірка одногрупником

Заплановано на заняття: одногрупник клонує репозиторій і виконує розділ
«Швидкий запуск без ключа» з README; знахідки дописати сюди.
