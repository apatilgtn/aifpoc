from guardrails import estimate_tokens, truncate_rows


def test_truncate_rows_cuts_and_sets_next():
    rows = [{"name": "x" * 50} for _ in range(2000)]
    kept, truncated, nxt = truncate_rows(rows, max_tokens=4000)
    assert truncated is True
    assert nxt.startswith("offset=")
    assert nxt == f"offset={len(kept)}"
    assert estimate_tokens(kept) <= 4000
    assert 0 < len(kept) < 2000


def test_truncate_rows_small_untouched():
    rows = [{"a": 1}, {"b": 2}, {"c": 3}]
    assert truncate_rows(rows) == (rows, False, None)


def test_estimate_tokens_is_chars_over_four():
    assert estimate_tokens({"a": "b" * 100}) == len('{"a": "' + "b" * 100 + '"}') // 4
