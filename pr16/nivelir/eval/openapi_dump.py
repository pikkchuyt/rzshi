"""Зберегти поточний опис OpenAPI у docs/openapi.json: `python -m eval.openapi_dump`.
Тест `tests/test_contract.py` падає, якщо код і збережений опис розійшлися —
тоді контракт змінено свідомо, і файл треба оновити цією командою."""

import json
import os
import tempfile

os.environ.setdefault("LLM_PROVIDER", "mock")


def current() -> dict:
    from app import settings
    tmp = tempfile.mkdtemp()
    settings.reload(db_path=f"{tmp}/db.sqlite3", log_file=f"{tmp}/app.jsonl", app_version="contract")
    from app.main import create_app
    return create_app().openapi()


if __name__ == "__main__":
    from app.settings import ROOT
    (ROOT / "docs" / "openapi.json").write_text(json.dumps(current(), ensure_ascii=False, indent=2) + "\n",
                                                encoding="utf-8")
    print("docs/openapi.json оновлено")
