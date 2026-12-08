"""Конфігурація застосунку — єдине місце, де читаються змінні середовища.

Решта модулів отримує налаштування через `get()`, а не через
`os.getenv`: так одна перевірка на старті ловить усі помилки
конфігурації, а тести підміняють налаштування викликом `reload(...)`.

Правила перевірки (`Settings.check`):

* `LLM_PROVIDER` — із переліку `PROVIDERS`;
* для справжнього провайдера (`openai`, а також `recorded` у режимі
  `record`/`passthrough`) обов'язкові `LLM_API_KEY`, `LLM_BASE_URL`,
  `LLM_MODEL` — інакше застосунок не стартує й пише, якої змінної бракує;
* числа — додатні, таймаути узгоджені (спроба ≤ запит).

Ключа немає в `public()` — це те, що бачать health, сторінка й журнал.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field, fields, replace
from pathlib import Path

try:  # .env — лише для локальної роботи; на платформі змінні задає вона
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # pragma: no cover
    pass

ROOT = Path(__file__).resolve().parent.parent
PROVIDERS = ("mock", "openai", "recorded")
RECORD_MODES = ("replay", "record", "passthrough")
FALLBACKS = ("none", "rules")  # або назва іншої моделі того самого провайдера
LEVEL_CLASSES = ("technical", "IV")


class ConfigError(Exception):
    """Конфігурація неповна або суперечлива; повідомлення — для людини."""


def _git_version() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                             text=True, timeout=2)
        return out.stdout.strip() or "dev"
    except Exception:  # noqa: BLE001 — git може бути відсутній (контейнер)
        return "dev"


def _env(name: str, default: str) -> str:
    value = os.getenv(name)
    return default if value is None or value == "" else value


@dataclass(frozen=True)
class Settings:
    # Застосунок
    app_version: str = "dev"
    app_env: str = "dev"                 # dev | prod
    host: str = "127.0.0.1"
    port: int = 8000
    cors_origins: tuple[str, ...] = ()
    access_token: str = ""               # порожній — доступ без токена (локально)
    ai_enabled: bool = True              # вимикач AI: false → лише розбір правилами

    # Провайдер моделі
    llm_provider: str = "mock"
    llm_base_url: str = ""
    llm_api_key: str = field(default="", repr=False)
    llm_model: str = ""
    llm_fallback: str = "rules"
    llm_temperature: float = 0.0
    llm_max_tokens: int = 2000
    llm_schema_mode: str = "json_schema"  # json_schema (строгий) | json_object (схема в інструкції)
    record_mode: str = "replay"
    recordings_dir: str = "tests/recordings"

    # Таймаути й повтори (обґрунтування — docs/reliability.md)
    llm_timeout_s: float = 20.0          # одна спроба
    llm_idle_timeout_s: float = 10.0     # тиша в потоці, і до першого фрагмента
    request_deadline_s: float = 45.0     # увесь запит: фото + розбір + повтори
    llm_max_attempts: int = 3
    llm_backoff_base_s: float = 0.5
    llm_backoff_max_s: float = 8.0
    llm_max_concurrent: int = 2
    breaker_threshold: int = 5
    breaker_cooldown_s: float = 30.0

    # Ціни (за 1 млн токенів) і обмеження витрат
    price_input: float = 0.30
    price_output: float = 2.50
    budget_daily_usd: float = 1.0
    rate_limit_per_minute: int = 10

    # Фото (додатковий компонент, ПР16)
    ocr_enabled: bool = True
    ocr_model: str = ""                  # порожній — та сама модель, що й для розбору
    max_image_mb: float = 5.0

    # Вхід
    max_text_chars: int = 6000
    max_stations: int = 40

    # Стан
    db_path: str = "data/nivelir.sqlite3"
    log_file: str = "logs/app.jsonl"
    log_level: str = "INFO"
    cache_ttl_s: int = 24 * 3600
    cache_enabled: bool = True

    # Підставний провайдер
    mock_delay_ms: int = 0
    mock_failure_rate: float = 0.0
    mock_failure_kind: str = "unavailable"

    def check(self) -> "Settings":
        problems = []
        if self.llm_provider not in PROVIDERS:
            problems.append(f"LLM_PROVIDER={self.llm_provider!r}: має бути одне з {', '.join(PROVIDERS)}")
        if self.record_mode not in RECORD_MODES:
            problems.append(f"RECORD_MODE={self.record_mode!r}: має бути одне з {', '.join(RECORD_MODES)}")
        if self.needs_network:
            for name, value in (("LLM_API_KEY", self.llm_api_key), ("LLM_BASE_URL", self.llm_base_url),
                                ("LLM_MODEL", self.llm_model)):
                if not value:
                    problems.append(f"{name} не задано, а провайдер {self.llm_provider!r} звертається до моделі "
                                    "(для роботи без ключа: LLM_PROVIDER=mock)")
        if self.llm_schema_mode not in ("json_schema", "json_object"):
            problems.append("LLM_SCHEMA_MODE має бути json_schema або json_object")
        if self.llm_timeout_s > self.request_deadline_s:
            problems.append("LLM_TIMEOUT_S більший за REQUEST_DEADLINE_S")
        for name in ("llm_timeout_s", "llm_idle_timeout_s", "request_deadline_s", "max_text_chars",
                     "max_stations", "llm_max_attempts", "llm_max_concurrent", "rate_limit_per_minute"):
            if getattr(self, name) <= 0:
                problems.append(f"{name.upper()} має бути додатним")
        if self.budget_daily_usd < 0:
            problems.append("BUDGET_DAILY_USD не може бути від'ємним")
        if self.app_env == "prod" and not self.access_token:
            problems.append("APP_ACCESS_TOKEN обов'язковий у APP_ENV=prod: маршрути з моделлю не можна лишати відкритими")
        if problems:
            raise ConfigError("Конфігурація неповна:\n  - " + "\n  - ".join(problems))
        return self

    @property
    def needs_network(self) -> bool:
        return self.llm_provider == "openai" or (self.llm_provider == "recorded" and self.record_mode != "replay")

    @property
    def mode(self) -> str:
        if not self.ai_enabled:
            return "rules-only"
        return {"mock": "mock", "recorded": f"recorded-{self.record_mode}"}.get(self.llm_provider, "live")

    @property
    def model_name(self) -> str:
        return "mock-1" if self.llm_provider == "mock" else self.llm_model

    def public(self) -> dict:
        """Те, що можна показати: без ключа й токена."""
        hidden = {"llm_api_key", "access_token"}
        data = {f.name: getattr(self, f.name) for f in fields(self) if f.name not in hidden}
        data["access_protected"] = bool(self.access_token)
        data["cors_origins"] = list(self.cors_origins)
        return data


def _bool(name: str, default: bool) -> bool:
    return _env(name, "1" if default else "0").lower() in ("1", "true", "yes", "on")


def from_env() -> Settings:
    d = Settings()
    try:
        s = Settings(
            app_version=_env("APP_VERSION", "") or _env("RENDER_GIT_COMMIT", "")[:7] or _git_version(),
            app_env=_env("APP_ENV", d.app_env),
            host=_env("HOST", d.host),
            port=int(_env("PORT", str(d.port))),
            cors_origins=tuple(o.strip() for o in _env("CORS_ORIGINS", "").split(",") if o.strip()),
            access_token=_env("APP_ACCESS_TOKEN", ""),
            ai_enabled=_bool("AI_ENABLED", d.ai_enabled),
            llm_provider=_env("LLM_PROVIDER", d.llm_provider),
            llm_base_url=_env("LLM_BASE_URL", ""),
            llm_api_key=_env("LLM_API_KEY", ""),
            llm_model=_env("LLM_MODEL", ""),
            llm_fallback=_env("LLM_FALLBACK", d.llm_fallback),
            llm_temperature=float(_env("LLM_TEMPERATURE", str(d.llm_temperature))),
            llm_max_tokens=int(_env("LLM_MAX_TOKENS", str(d.llm_max_tokens))),
            llm_schema_mode=_env("LLM_SCHEMA_MODE", d.llm_schema_mode),
            record_mode=_env("RECORD_MODE", d.record_mode),
            recordings_dir=_env("RECORDINGS_DIR", d.recordings_dir),
            llm_timeout_s=float(_env("LLM_TIMEOUT_S", str(d.llm_timeout_s))),
            llm_idle_timeout_s=float(_env("LLM_IDLE_TIMEOUT_S", str(d.llm_idle_timeout_s))),
            request_deadline_s=float(_env("REQUEST_DEADLINE_S", str(d.request_deadline_s))),
            llm_max_attempts=int(_env("LLM_MAX_ATTEMPTS", str(d.llm_max_attempts))),
            llm_backoff_base_s=float(_env("LLM_BACKOFF_BASE_S", str(d.llm_backoff_base_s))),
            llm_backoff_max_s=float(_env("LLM_BACKOFF_MAX_S", str(d.llm_backoff_max_s))),
            llm_max_concurrent=int(_env("LLM_MAX_CONCURRENT", str(d.llm_max_concurrent))),
            breaker_threshold=int(_env("BREAKER_THRESHOLD", str(d.breaker_threshold))),
            breaker_cooldown_s=float(_env("BREAKER_COOLDOWN_S", str(d.breaker_cooldown_s))),
            price_input=float(_env("LLM_PRICE_INPUT_PER_1M", str(d.price_input))),
            price_output=float(_env("LLM_PRICE_OUTPUT_PER_1M", str(d.price_output))),
            budget_daily_usd=float(_env("BUDGET_DAILY_USD", str(d.budget_daily_usd))),
            rate_limit_per_minute=int(_env("RATE_LIMIT_PER_MINUTE", str(d.rate_limit_per_minute))),
            ocr_enabled=_bool("OCR_ENABLED", d.ocr_enabled),
            ocr_model=_env("OCR_MODEL", ""),
            max_image_mb=float(_env("MAX_IMAGE_MB", str(d.max_image_mb))),
            max_text_chars=int(_env("MAX_TEXT_CHARS", str(d.max_text_chars))),
            max_stations=int(_env("MAX_STATIONS", str(d.max_stations))),
            db_path=_env("DB_PATH", d.db_path),
            log_file=_env("LOG_FILE", d.log_file),
            log_level=_env("LOG_LEVEL", d.log_level).upper(),
            cache_ttl_s=int(_env("CACHE_TTL_S", str(d.cache_ttl_s))),
            cache_enabled=_bool("CACHE_ENABLED", d.cache_enabled),
            mock_delay_ms=int(_env("MOCK_DELAY_MS", "0")),
            mock_failure_rate=float(_env("MOCK_FAILURE_RATE", "0")),
            mock_failure_kind=_env("MOCK_FAILURE_KIND", d.mock_failure_kind),
        )
    except ValueError as exc:
        raise ConfigError(f"Конфігурація: число не розпізнано ({exc})") from None
    return s.check()


_current: Settings | None = None


def get() -> Settings:
    global _current
    if _current is None:
        _current = from_env()
    return _current


def reload(**overrides) -> Settings:
    """Перечитати середовище й застосувати підміни (для тестів)."""
    global _current
    base = from_env() if not overrides.pop("_keep", False) or _current is None else _current
    _current = replace(base, **overrides).check()
    return _current
