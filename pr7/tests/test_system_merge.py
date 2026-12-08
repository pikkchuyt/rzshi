"""Gemini (OpenAI-сумісний ендпоінт) бачить лише останнє system-повідомлення,
тому перед відправленням усі system-частини склеюються в одне."""
from app.llm import merge_system_messages


def test_several_system_parts_become_one_in_order():
    msgs = [{"role": "system", "content": "інструкція"},
            {"role": "system", "content": "правила"},
            {"role": "user", "content": "питання"},
            {"role": "assistant", "content": "відповідь"},
            {"role": "system", "content": "факти"},
            {"role": "user", "content": "ще питання"}]
    out = merge_system_messages(msgs)
    assert [m["role"] for m in out] == ["system", "user", "assistant", "user"]
    assert out[0]["content"] == "інструкція\n\nправила\n\nфакти"
    assert out[1:] == [m for m in msgs if m["role"] != "system"]


def test_single_system_untouched():
    msgs = [{"role": "system", "content": "a"}, {"role": "user", "content": "b"}]
    assert merge_system_messages(msgs) is msgs
