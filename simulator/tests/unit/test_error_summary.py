"""The error annotation of a failed run (no database needed)."""

from types import SimpleNamespace

from simulator.__main__ import error_summary


class UniqueViolation(Exception):
    sqlstate = "23505"
    diag = SimpleNamespace(
        schema_name="crm", table_name="vouchers", constraint_name="vouchers_pkey"
    )


def test_names_the_table_but_not_the_message():
    summary = error_summary(UniqueViolation("Key (voucher_id)=(V1) already exists"))
    assert summary == "UniqueViolation 23505 crm.vouchers vouchers_pkey"


def test_connection_error_does_not_show_the_host():
    assert error_summary(OSError("could not reach db.example.com")) == "OSError"
