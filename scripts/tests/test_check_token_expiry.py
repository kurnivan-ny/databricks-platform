from check_token_expiry import report

DAY_MS = 86_400_000
NOW = 1_800_000_000.0


def token(comment, days):
    expiry = -1 if days is None else int(NOW * 1000 + days * DAY_MS)
    return {"comment": comment, "token_id": "abcdef1234", "expiry_time": expiry}


def test_tokens_expiring_within_the_window_fail():
    lines, expiring = report(
        [token("github", 45), token("ci-prod", 10), token("old", -2), token("local", None)],
        14,
        NOW,
    )
    assert expiring == 2
    text = "\n".join(lines)
    assert "[ROTATE] ci-prod" in text and "[EXPIRED] old" in text
    assert "[OK]   github" in text and "never expires" in text


def test_no_expiring_tokens_pass_and_values_are_never_printed():
    lines, expiring = report([token("github", 45)], 14, NOW)
    assert expiring == 0
    assert all("abcdef1234" not in line for line in lines)
