from app import drafting, limits, samples


def test_single_system_message_with_facts():
    r = drafting.build_request(samples.get("d01"))
    roles = [m["role"] for m in r.messages]
    assert roles == ["system", "user"] and "<facts>" in r.messages[0]["content"]
    assert "<customer_message>" in r.messages[1]["content"] and r.metadata["request_id"] == "d01"


def test_check_flags_missing_id_and_invented_numbers():
    s = samples.get("d01")
    w = drafting.check("Добрий день! Поверніть товар до 20 жовтня.", s)
    assert any("R-5001" in x for x in w) and any("20" in x for x in w)
    assert drafting.check(s["reply_example"], s) == []


def test_check_truncated():
    s = samples.get("d01")
    assert any("обірвано" in x for x in drafting.check("Заявку R-5001 оформлено, привезіть", s))


def test_sliding_window_honest_retry_after():
    limits.reset()
    limits.acquire("c", now=1000)
    limits.acquire("c", now=1010)
    old = limits.PER_MINUTE
    limits.PER_MINUTE = 2
    try:
        try:
            limits.acquire("c", now=1030)
            raise AssertionError
        except limits.RateLimited as exc:
            assert abs(exc.retry_after - 30) < 0.01     # найстаріше (t=0) вийде з вікна через 30 с
        limits.acquire("c", now=1061)
    finally:
        limits.PER_MINUTE = old
