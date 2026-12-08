"""Запуск сервера однією командою: `python -m app`.

Адреса й порт — із `HOST`/`PORT`; автоперезавантаження й налагодження
вимкнено; один процес (події задач — у пам'яті, див. ADR 0001).
Конфігурація перевіряється до старту: чого бракує — видно одразу, а не на
першому запиті.
"""

import sys

import uvicorn

from .settings import ConfigError, get


def main() -> None:
    try:
        s = get()
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        sys.exit(2)
    from .main import create_app
    uvicorn.run(create_app(), host=s.host, port=s.port, workers=1, log_config=None, access_log=False,
                proxy_headers=True, forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
