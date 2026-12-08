"""Перевірки ПР7 без справжньої моделі.

* зображення: порожній, не зображення, завеликий, замалий файл; EXIF; зменшення;
* правила й рішення на правильних значеннях усіх 27 зразків (як eval --oracle);
* API з фальшивою моделлю: відповідь «як надруковано» → нормалізація → рішення;
  відмова моделі, обрізана й невалідна відповідь → зрозумілі статуси.

Запуск із папки pr7:   python -m pytest -q
"""

import io
import json
import os
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "eval"))
os.environ.setdefault("LLM_BASE_URL", "http://fake")
os.environ.setdefault("LLM_API_KEY", "k")
os.environ.setdefault("LLM_MODEL", "fake-vision")

from fastapi.testclient import TestClient  # noqa: E402

from app import extraction, images, llm, main, rules, schema  # noqa: E402
from run_eval import oracle_output  # noqa: E402

EXPECTED = json.loads((ROOT / "samples" / "expected.json").read_text(encoding="utf-8"))
client = TestClient(main.app)


def png(w, h, exif_rotate=False):
    buf = io.BytesIO()
    img = Image.new("RGB", (w, h), "white")
    if exif_rotate:
        exif = Image.Exif()
        exif[0x0112] = 6  # повернуто на 90°
        img.save(buf, "JPEG", exif=exif)
    else:
        img.save(buf, "PNG")
    return buf.getvalue()


@pytest.mark.parametrize("content,status", [(b"", 422), (b"not an image at all", 415), (png(300, 400), 422)])
def test_bad_files(content, status):
    with pytest.raises(images.ImageError) as e:
        images.prepare(content)
    assert e.value.status == status


def test_too_big(monkeypatch):
    monkeypatch.setattr(images, "UPLOAD_MAX_BYTES", 100)
    with pytest.raises(images.ImageError) as e:
        images.prepare(png(800, 1000))
    assert e.value.status == 413


def test_resize_and_exif():
    p = images.prepare(png(2480, 3508))
    assert max(p.sent["width"], p.sent["height"]) == images.IMAGE_MAX_SIDE and p.original["width"] == 2480
    p = images.prepare(png(1000, 800, exif_rotate=True))
    assert (p.sent["width"], p.sent["height"]) == (800, 1000)


def test_normalize_as_printed():
    assert str(schema.parse_money("12 570,00")) == "12570.00"
    assert schema.parse_date("3 вересня 2026 р.") == date(2026, 9, 3)
    with pytest.raises(schema.NormError):
        schema.parse_date("31.02.2026")


@pytest.mark.parametrize("name", list(EXPECTED))
def test_rules_on_ground_truth(name):
    e = EXPECTED[name]
    doc, problems = schema.normalize(schema.validate(json.dumps(oracle_output(e["fields"]), ensure_ascii=False)))
    issues = rules.check(doc, problems, today=date(2026, 11, 17))
    decision, _ = extraction.decide(doc, issues)
    assert decision == e["expected_decision"]
    assert set(e["expected_checks"]) == {i.rule for i in issues if i.severity == "error"}


class FakeVision:
    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        text, finish = self.script.pop(0)
        return SimpleNamespace(model="fake-vision", usage=SimpleNamespace(prompt_tokens=1800, completion_tokens=600),
                               choices=[SimpleNamespace(finish_reason=finish,
                                                        message=SimpleNamespace(content=text, refusal=None))])


def install(monkeypatch, *script):
    c = FakeVision(script)
    monkeypatch.setattr(llm, "get_client", lambda: c)
    return c


def upload(path="clean/rahunok-08.png"):
    data = (ROOT / "samples" / path).read_bytes()
    return client.post("/api/extract", files={"image": ("x.png", data, "image/png")})


def printed(fields):
    """Як надрукувала б модель: суми з пробілами й комою, дата словами."""
    out = oracle_output(fields)
    for k in ("total_without_vat", "vat", "total"):
        if out[k]:
            out[k] = out[k].replace(".", ",")
    out["date"] = "18 вересня 2026 р."
    out["supplier"]["iban"] = " ".join(out["supplier"]["iban"][i:i + 4] for i in range(0, 29, 4))
    return json.dumps(out, ensure_ascii=False)


def test_api_rahunok08_never_auto(monkeypatch):
    c = install(monkeypatch, (printed(EXPECTED["clean/rahunok-08.png"]["fields"]), "stop"))
    r = upload().json()
    assert r["decision"] == "review" and any(i["rule"] == "iban_registry" for i in r["issues"])
    assert r["document"]["date"] == "2026-09-18" and r["document"]["supplier"]["iban"].startswith("UA70")
    assert set(r["elapsed"]) == {"prepare", "extraction", "checks"} and r["image"]["sent"]["width"]
    content = c.calls[0]["messages"][1]["content"]
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_api_invalid_then_valid(monkeypatch):
    install(monkeypatch, ("{}", "stop"), (printed(EXPECTED["clean/rahunok-08.png"]["fields"]), "stop"))
    assert upload().status_code == 200


def test_api_errors(monkeypatch):
    install(monkeypatch, ('{"document_type": "рахунок", "items": [', "length"))
    assert upload().status_code == 502
    install(monkeypatch, ("nope", "stop"), ("still nope", "stop"))
    assert upload().status_code == 502
    install(monkeypatch, ("", "content_filter"))
    assert upload().status_code == 422
    r = client.post("/api/extract", files={"image": ("x.txt", b"hello", "text/plain")})
    assert r.status_code == 415
