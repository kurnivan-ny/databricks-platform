"""psycopg (v3) implementation of ``simulator.PosDatabase`` for Neon.

The connection runs in autocommit mode; every write method opens its own transaction, so a
failed day leaves nothing half-written. Bulk rows go through COPY into a temporary table and
then ``INSERT ... ON CONFLICT DO NOTHING``: fast over the network and safe to repeat.
"""

from __future__ import annotations

import socket
from datetime import date
from typing import Any

from sales.oltp.migrations import Migration
from sales.oltp.simulator import DayRows, Mutation

TRAFFIC_COLUMNS = "store_id, business_date, visitors"
TXN_COLUMNS = "txn_id, store_id, business_date, txn_ts, txn_type, original_txn_id"
LINE_COLUMNS = "txn_id, line_no, product_id, quantity, unit_price, discount_amount, unit_cost"


def ipv4_address(host: str | None, port: int = 5432) -> str | None:
    """First IPv4 address of ``host``, or None. GitHub runners have no IPv6 route; without
    this libpq may try an IPv6 address last and report "Network is unreachable" instead of
    the real error (e.g. a failed password) from the IPv4 attempt."""
    if not host or "," in host or host.startswith("/"):
        return None
    try:
        return socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
    except (OSError, IndexError):
        return None


class PostgresPos:
    def __init__(self, connection: Any) -> None:
        self.conn = connection

    @classmethod
    def connect(cls, url: str) -> PostgresPos:
        import psycopg  # only needed where the simulator runs (GitHub Actions)
        from psycopg.conninfo import conninfo_to_dict

        params = conninfo_to_dict(url)
        address = ipv4_address(params.get("host"), int(params.get("port") or 5432))
        # hostaddr pins the IPv4 address; host still drives TLS SNI and certificate checks.
        extra = {"hostaddr": address} if address and "hostaddr" not in params else {}
        # connect_timeout: a scaled-to-zero Neon compute takes a few seconds to wake up.
        return cls(
            psycopg.connect(
                url,
                autocommit=True,
                connect_timeout=30,
                application_name="sales-oltp-simulator",
                **extra,
            )
        )

    def close(self) -> None:
        self.conn.close()

    # -------------------------------------------------------------- migrations

    def applied_migrations(self) -> dict[str, str]:
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS public.schema_migrations ("
            " version text PRIMARY KEY, name text NOT NULL, checksum text NOT NULL,"
            " applied_at timestamptz NOT NULL DEFAULT now())"
        )
        rows = self.conn.execute(
            "SELECT version, checksum FROM public.schema_migrations"
        ).fetchall()
        return {version: checksum for version, checksum in rows}

    def apply_migration(self, migration: Migration) -> None:
        with self.conn.transaction():
            self.conn.execute(migration.sql)  # no parameters -> several statements allowed
            self.conn.execute(
                "INSERT INTO public.schema_migrations (version, name, checksum)"
                " VALUES (%s, %s, %s)",
                (migration.version, migration.name, migration.checksum),
            )

    # -------------------------------------------------------------- master data

    def insert_reference(self, stores: list[dict], products: list[dict]) -> None:
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO pos.stores (store_id, store_name, region, city, selling_area_m2,"
                " open_date) VALUES (%(store_id)s, %(store_name)s, %(region)s, %(city)s,"
                " %(selling_area_m2)s, %(open_date)s) ON CONFLICT (store_id) DO NOTHING",
                stores,
            )
            cur.executemany(
                "INSERT INTO pos.products (product_id, product_name, category, unit_price,"
                " unit_cost) VALUES (%(product_id)s, %(product_name)s, %(category)s,"
                " %(unit_price)s, %(unit_cost)s) ON CONFLICT (product_id) DO NOTHING",
                products,
            )

    def products(self) -> list[dict]:
        cur = self.conn.execute(
            "SELECT product_id, product_name, category, unit_price, unit_cost, is_deleted"
            " FROM pos.products ORDER BY product_id"
        )
        names = [c.name for c in cur.description]
        return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]

    def last_business_date(self) -> date | None:
        return self.conn.execute("SELECT max(business_date) FROM pos.transactions").fetchone()[0]

    def apply_mutation(self, mutation: Mutation) -> None:
        if mutation.kind == "price":
            sql = "UPDATE pos.products SET unit_price = %s WHERE product_id = %s"
            params: tuple = (mutation.unit_price, mutation.product_id)
        elif mutation.kind == "discontinue":
            sql = (
                "UPDATE pos.products SET is_deleted = true, deleted_at = now()"
                " WHERE product_id = %s AND NOT is_deleted"
            )
            params = (mutation.product_id,)
        elif mutation.kind == "relaunch":
            sql = (
                "UPDATE pos.products SET is_deleted = false, deleted_at = NULL"
                " WHERE product_id = %s AND is_deleted"
            )
            params = (mutation.product_id,)
        else:
            raise ValueError(f"unknown mutation {mutation.kind!r}")
        self.conn.execute(sql, params)

    # -------------------------------------------------------------- back office

    def sync_back_office(self, today: date) -> dict[str, int]:
        """Derive inventory and finance rows from the POS data (sales.oltp.backoffice), in one
        transaction. Returns rows inserted or changed per step."""
        from sales.oltp.backoffice import CASE_SIZE, STATEMENTS

        params = {"today": today, "case_size": CASE_SIZE}
        changed: dict[str, int] = {}
        with self.conn.transaction(), self.conn.cursor() as cur:
            for step, sql in STATEMENTS:
                cur.execute(sql, {k: v for k, v in params.items() if f"%({k})s" in sql})
                changed[step] = cur.rowcount
        return changed

    # -------------------------------------------------------------- daily rows

    def write_day(self, rows: DayRows) -> tuple[int, int, int]:
        """Upsert traffic, insert missing receipts and lines in one transaction (any number of
        days). Returns rows changed per table. Each table costs ~3 round trips, not one per row."""
        with self.conn.transaction(), self.conn.cursor() as cur:
            traffic = self._copy_insert(
                cur,
                "store_traffic",
                TRAFFIC_COLUMNS,
                "store_id, business_date",
                rows.traffic,
                on_conflict="DO UPDATE SET visitors = EXCLUDED.visitors"
                " WHERE pos.store_traffic.visitors <> EXCLUDED.visitors",
            )
            transactions = self._copy_insert(
                cur, "transactions", TXN_COLUMNS, "txn_id", rows.transactions
            )
            lines = self._copy_insert(
                cur, "transaction_lines", LINE_COLUMNS, "txn_id, line_no", rows.lines
            )
        return traffic, transactions, lines

    @staticmethod
    def _copy_insert(
        cur: Any,
        table: str,
        columns: str,
        key: str,
        rows: list[tuple],
        on_conflict: str = "DO NOTHING",
    ) -> int:
        if not rows:
            return 0
        staging = f"staging_{table}"
        cur.execute(
            f"CREATE TEMP TABLE {staging} (LIKE pos.{table} INCLUDING DEFAULTS) ON COMMIT DROP"
        )
        with cur.copy(f"COPY {staging} ({columns}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)
        cur.execute(
            f"INSERT INTO pos.{table} ({columns}) SELECT {columns} FROM {staging}"
            f" ON CONFLICT ({key}) {on_conflict}"
        )
        return cur.rowcount
