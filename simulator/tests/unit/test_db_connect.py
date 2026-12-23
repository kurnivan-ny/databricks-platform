"""Connection retry of the simulator (no database needed)."""

import pytest

from simulator.db import RETRY_WAITS, connect_with_retry


class Unreachable(Exception):
    pass


def attempts(*outcomes):
    """A connect function that raises or returns the given outcomes in order."""
    left = list(outcomes)

    def connect():
        outcome = left.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return connect


def test_connects_after_a_short_outage():
    waits = []
    connect = attempts(Unreachable("timeout"), Unreachable("timeout"), "connection")
    assert connect_with_retry(connect, Unreachable, waits.append) == "connection"
    assert waits == list(RETRY_WAITS)


def test_gives_up_after_the_last_attempt():
    connect = attempts(*[Unreachable("timeout")] * 3)
    with pytest.raises(Unreachable):
        connect_with_retry(connect, Unreachable, lambda _: None)


def test_wrong_password_is_not_retried_and_the_message_is_not_printed(capsys):
    connect = attempts(Unreachable("password authentication failed for user x"), "unused")
    with pytest.raises(Unreachable):
        connect_with_retry(connect, Unreachable, lambda _: None)
    assert capsys.readouterr().out == ""
