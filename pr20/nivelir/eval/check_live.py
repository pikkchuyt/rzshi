"""Перевірка справжнього провайдера одним-двома викликами (без збереження в набір).

    python -m eval.check_live

* ключ, адреса, модель — з .env (у вивід не потрапляють);
* чи приймає провайдер строгий `json_schema` (якщо ні — порада
  `LLM_SCHEMA_MODE=json_object`);
* час виклику, токени, вартість — для docs/measurements.md.
"""

import json
import time

from app import gateway, storage, telemetry
from app.models import SCHEMA_VERSION, provider_schema
from app.orchestration import build_messages, validate
from app.providers.base import ProviderError, Request
from app.settings import get, reload

TEXT = json.load(open("eval/cases.json", encoding="utf-8"))[0]["input"]["text"]


def one(mode: str) -> bool:
    s = reload(_keep=True, llm_schema_mode=mode, cache_enabled=False)
    msgs, tpl, _ = build_messages(TEXT, "technical", None, None)
    req = Request(messages=msgs, max_tokens=tpl.max_tokens, temperature=tpl.temperature,
                  response_format={"name": SCHEMA_VERSION.replace("@", "_v"), "schema": provider_schema()},
                  metadata={"run_id": f"check-live-{mode}", "prompt_version": tpl.full_version, "component": "llm"})
    t0 = time.monotonic()
    try:
        res = gateway.call(req, component="llm", deadline=time.monotonic() + s.request_deadline_s, fresh=True)
    except ProviderError as exc:
        print(f"[ !! ] {mode}: {exc.kind} — {exc.message} ({exc.detail})")
        return False
    took = time.monotonic() - t0
    try:
        p = validate(res.text, TEXT)
        verdict = f"валідно, станцій {len(p.stations)}"
    except ValueError as exc:
        verdict = f"НЕ пройшло перевірку: {exc}"
    print(f"[ OK ] {mode}: модель {res.model}, {took:.2f} с (перший фрагмент {res.first_token} с), "
          f"usage {res.usage}, вартість {res.cost:.6f} $ — {verdict}")
    return True





def bad_key_probe() -> None:
    """Що повертає провайдер на неправильний ключ (для перекладу в `auth`).
    Друкує тип винятку й початок тексту помилки — ключ тут свідомо фальшивий."""
    import openai
    s = get()
    client = openai.OpenAI(base_url=s.llm_base_url, api_key="invalid-key-for-probe", max_retries=0, timeout=20)
    try:
        client.chat.completions.create(model=s.llm_model, messages=[{"role": "user", "content": "ok"}], max_tokens=3)
    except Exception as exc:  # noqa: BLE001
        from app.providers.openai_compat import translate
        print(type(exc).__name__, getattr(exc, "status_code", None), str(exc)[:300])
        print("переклад:", translate(exc).kind)


if __name__ == "__main__":
    import sys
    if "--bad-key" in sys.argv:
        bad_key_probe()
        raise SystemExit(0)
    s = get()
    telemetry.setup(s.log_file, "WARNING")
    storage.init()
    print(f"провайдер {s.llm_provider}, модель {s.llm_model}, адреса задана: {bool(s.llm_base_url)}, "
          f"ключ заданий: {bool(s.llm_api_key)}")
    if not one("json_schema"):
        print("Пробую json_object…")
        if one("json_object"):
            print("Порада: LLM_SCHEMA_MODE=json_object у .env")
