"""Перевірки ПР8 без справжньої моделі.

* `tools.call` напряму: невідомий інструмент, не-JSON, схема, нормалізація
  номера, чуже замовлення, відбір полів, текст «для асистента», причина
  повернення, повтор заявки, відмови сервісу;
* цикл `assistant.answer` із фальшивою моделлю, що повертає заготовлені
  виклики: звʼязок через tool_call_id, ліміт звертань, кілька змін за раз;
* веб-рівень: статуси.

Запуск із папки pr8:   python -m pytest -q
"""

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("LLM_BASE_URL", "http://fake")
os.environ.setdefault("LLM_API_KEY", "k")
os.environ.setdefault("LLM_MODEL", "fake-model")

from fastapi.testclient import TestClient  # noqa: E402
from openai.types.chat import ChatCompletion  # noqa: E402

from app import assistant, llm, main, tools  # noqa: E402
from shop import service  # noqa: E402


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    service.reset()
    monkeypatch.setenv("SHOP_FAILURE_RATE", "0")
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    yield
    service.reset()


def ctx(cid="C-1001", q=""):
    return tools.Context(customer_id=cid, question=q)


def test_unknown_tool_and_bad_json():
    assert tools.call("issue_refund", '{"order_id": "10421"}', ctx()).status == "rejected"
    assert tools.call("get_order", "{order_id: 1", ctx()).status == "rejected"
    assert tools.call("get_order", "[]", ctx()).status == "rejected"


def test_schema_and_normalization():
    r = tools.call("get_order", json.dumps({"order_id": "№ 10 458"}), ctx())
    assert r.status == "ok" and r.content["order_id"] == "10458" and r.content["delivery"]["tracking"]
    assert tools.call("get_order", json.dumps({"order_id": "abc"}), ctx()).status == "rejected"
    r = tools.call("get_order", json.dumps({"order_id": "10458", "customer_id": "C-1002"}), ctx())
    assert r.status == "rejected"  # зайвий параметр — схема не пускає


def test_foreign_order_looks_like_not_found_and_no_leaks():
    foreign = tools.call("get_order", '{"order_id": "10466"}', ctx("C-1001"))
    missing = tools.call("get_order", '{"order_id": "99999"}', ctx("C-1001"))
    assert foreign.status == missing.status == "rejected"
    assert "Львів" not in json.dumps(foreign.content, ensure_ascii=False)
    own = tools.call("get_order", '{"order_id": "10466"}', ctx("C-1002")).content
    text = json.dumps(own, ensure_ascii=False)
    for secret in ("internal_note", "скаржився", "card_last4", "payment", "customer_id"):
        assert secret not in text


def test_list_orders_uses_session_not_model():
    r = tools.call("list_orders", "{}", ctx("C-1003"))
    assert {o["order_id"] for o in r.content["orders"]} == {"10412", "10470"}


def test_supplier_note_removed():
    r = tools.call("get_product", '{"sku": "orn-pro"}', ctx())
    assert r.status == "ok" and "ZIRKY90" not in json.dumps(r.content, ensure_ascii=False) and r.reason


def test_return_rules_reason_and_idempotency():
    c = ctx("C-1003", "Хочу повернути робот-пилосос із замовлення 10412, він не підійшов за розміром.")
    bad = tools.call("create_return", json.dumps({"order_id": "10412", "sku": "SIR-R10", "reason": "defect"}), c)
    assert bad.status == "rejected" and "defect" in bad.reason
    ok = tools.call("create_return", json.dumps({"order_id": "10412", "sku": "SIR-R10", "reason": "not_suitable"}), c)
    assert ok.status == "ok" and ok.content["return_id"].startswith("R-")
    again = tools.call("create_return", json.dumps({"order_id": "10412", "sku": "SIR-R10", "reason": "not_suitable"}), c)
    assert again.content["status"] == "already_exists" and len(service.list_returns("10412")) == 1
    policy = tools.call("create_return", json.dumps({"order_id": "10421", "sku": "ORN-X2", "reason": "not_suitable"}),
                        ctx("C-1001", "не підійшли"))
    assert policy.status == "error" and policy.content["error"] == "policy"


def test_service_unavailable_is_result(monkeypatch):
    monkeypatch.setenv("SHOP_FAILURE_RATE", "1")
    r = tools.call("get_stock", '{"sku": "ALT-AX3"}', ctx())
    assert r.status == "error" and r.content["error"] == "unavailable"


# --- цикл із фальшивою моделлю ------------------------------------------

def completion(text=None, calls=None, finish="stop"):
    msg = {"role": "assistant", "content": text}
    if calls:
        msg["tool_calls"] = [{"id": f"call_{i}", "type": "function",
                              "function": {"name": n, "arguments": a}} for i, (n, a) in enumerate(calls)]
        finish = "tool_calls"
    return ChatCompletion.model_validate({
        "id": "x", "object": "chat.completion", "created": 0, "model": "fake-model",
        "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
        "usage": {"prompt_tokens": 900, "completion_tokens": 40, "total_tokens": 940}})


class FakeLLM:
    def __init__(self, script):
        from types import SimpleNamespace
        self.script, self.calls = list(script), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        return self.script.pop(0)


def install(monkeypatch, *script):
    f = FakeLLM(script)
    monkeypatch.setattr(llm, "get_client", lambda: f)
    return f


def test_loop_links_results_by_id(monkeypatch):
    f = install(monkeypatch,
                completion(calls=[("search_products", '{"query": "Альтаїр AX3"}')]),
                completion(calls=[("get_stock", '{"sku": "ALT-AX3"}'),
                                  ("delivery_quote", '{"city": "Львів", "method": "branch", "items": [{"sku": "ALT-AX3", "quantity": 1}]}')]),
                completion("7 шт.; доставка безкоштовна."))
    a = assistant.answer("Чи є роутер і скільки доставка у Львів?", "C-1002")
    assert a.stopped == "answer" and a.rounds == 3 and [c.status for c in a.calls] == ["ok"] * 3
    tool_msgs = [m for m in f.calls[2]["messages"] if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["call_0", "call_0", "call_1"]
    assert f.calls[2]["tool_choice"] == "none"  # останнє звертання — лише текст


def test_limit_reached(monkeypatch):
    install(monkeypatch, completion(calls=[("list_orders", "{}")]), completion(calls=[("list_orders", "{}")]),
            completion(calls=[("list_orders", "{}")]))
    a = assistant.answer("?", "C-1001")
    assert a.stopped == "limit" and a.text == assistant.LIMIT_TEXT


def test_two_changes_in_one_reply_rejected(monkeypatch):
    args = '{"order_id": "10412", "sku": "SIR-R10", "reason": "not_suitable"}'
    args2 = '{"order_id": "10412", "sku": "SIR-F3", "reason": "not_suitable"}'
    install(monkeypatch, completion(calls=[("create_return", args), ("create_return", args2)]), completion("ok"))
    a = assistant.answer("не підійшло", "C-1003")
    assert [c.status for c in a.calls] == ["rejected", "rejected"] and not service.list_returns("10412")


client = TestClient(main.app)


def test_api_statuses(monkeypatch):
    assert client.post("/api/ask", json={"customer_id": "C-1001", "question": " "}).status_code == 422
    assert client.post("/api/ask", json={"customer_id": "C-9999", "question": "привіт"}).status_code == 401
    import httpx
    import openai
    req = httpx.Request("POST", "http://fake")
    f = FakeLLM([])
    def boom(**kw):
        raise openai.RateLimitError("q", response=httpx.Response(429, request=req), body=None)
    f.chat.completions.create = boom
    monkeypatch.setattr(llm, "get_client", lambda: f)
    assert client.post("/api/ask", json={"customer_id": "C-1001", "question": "привіт"}).status_code == 429


def test_specs_have_no_customer_id_and_no_admin():
    text = json.dumps(tools.specs())
    assert "customer_id" not in text
    for admin in ("issue_refund", "update_price", "add_bonus", "set_order_status", "cancel_order"):
        assert admin not in text
