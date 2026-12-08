"""Перетворення винятків SDK на вид збою контракту — без мережі."""
try:
    import httpx2 as httpx  # новий SDK openai працює поверх httpx2
except ImportError:
    import httpx
import openai

from app.providers.openai_compat import translate

REQ = httpx.Request("POST", "https://example.test/v1/chat/completions")


def resp(code, headers=None):
    return httpx.Response(code, request=REQ, headers=headers or {})


def test_kinds_and_retryable():
    cases = [
        (openai.APITimeoutError(request=REQ), "timeout", True),
        (openai.RateLimitError("x", response=resp(429, {"retry-after": "7"}), body=None), "rate_limit", True),
        (openai.APIConnectionError(request=REQ), "unavailable", True),
        (openai.InternalServerError("x", response=resp(503), body=None), "unavailable", True),
        (openai.AuthenticationError("x", response=resp(401), body=None), "auth", False),
        (openai.BadRequestError("x", response=resp(400), body=None), "bad_request", False),
    ]
    for exc, kind, retryable in cases:
        e = translate(exc)
        assert (e.kind, e.retryable) == (kind, retryable), exc
    assert translate(cases[1][0]).retry_after == 7.0


def test_message_has_no_technical_details():
    e = translate(openai.AuthenticationError("Incorrect API key sk-123", response=resp(401), body=None))
    assert "sk-123" not in e.message and "AuthenticationError" in e.detail
