# Нівелір-помічник — образ для розгортання (docs/deployment.md)
FROM python:3.12.8-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    HOST=0.0.0.0 PORT=8000 APP_ENV=prod DB_PATH=/data/nivelir.sqlite3 LOG_FILE=/data/logs/app.jsonl

WORKDIR /srv
# залежності — до коду: зміна коду не перевстановлює пакети
COPY requirements.txt .
RUN pip install --no-deps -r requirements.txt

COPY app ./app
COPY prompts ./prompts
COPY web ./web

# процес не від адміністратора; стан — у /data (том платформи або тимчасовий)
RUN useradd --create-home --uid 10001 app && mkdir -p /data/logs && chown -R app:app /data
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/api/health',timeout=2)"
# ініціалізація даних безпечна для повтору, потім один процес сервера
CMD ["sh", "-c", "python -m app.init_data && exec python -m app"]
