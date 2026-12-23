"""psycopg (v3) access for Neon / local Postgres.

The connection runs in autocommit mode; every write method opens its own transaction, so a
failed batch of days leaves nothing half-written. Bulk rows go through COPY into a temporary
table and then ``INSERT ... ON CONFLICT``: fast over the network and safe to repeat.
"""

from __future__ import annotations

import socket
import time
from typing import Any

from simulator.migrations import Migration
from simulator.tables import TABLE_BY_NAME, TABLES, Out, Table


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


def upsert_sql(table: Table, staging: str) -> str:
    cols = ", ".join(table.columns)
    sql = f"INSERT INTO {table.name} AS t ({cols}) SELECT {cols} FROM {staging} ON CONFLICT ({', '.join(table.key)})"  # noqa: E501
    if not table.update:
        return sql + " DO NOTHING"
    changing = [c for c in table.columns if c not in table.key]
    sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in changing)
    old = ", ".join(f"t.{c}" for c in changing)
    new = ", ".join(f"EXCLUDED.{c}" for c in changing)
    return f"{sql} DO UPDATE SET {sets} WHERE ({old}) IS DISTINCT FROM ({new})"


RETRY_WAITS = (5, 15)  # seconds before the second and third connection attempt


def connect_with_retry(connect: Any, error: type[Exception], sleep: Any = time.sleep) -> Any:
    """Call ``connect``, again after a short wait if the server cannot be reached. A wrong
    password fails at once. Nothing has been written yet, so a repeat is safe."""
    for wait in RETRY_WAITS:
        try:
            return connect()
        except error as exc:
            if "authentication failed" in str(exc):
                raise
            print(f"database not reachable ({type(exc).__name__}), next attempt in {wait} s")
            sleep(wait)
    return connect()


class Postgres:
    def __init__(self, connection: Any) -> None:
        self.conn = connection

    @classmethod
    def connect(cls, url: str) -> Postgres:
        import psycopg  # only needed where the simulator runs (GitHub Actions, local)
        from psycopg.conninfo import conninfo_to_dict

        params = conninfo_to_dict(url)
        address = ipv4_address(params.get("host"), int(params.get("port") or 5432))
        # hostaddr pins the IPv4 address; host still drives TLS SNI and certificate checks.
        extra = {"hostaddr": address} if address and "hostaddr" not in params else {}
        # connect_timeout: a scaled-to-zero Neon compute takes a few seconds to wake up.
        return cls(
            connect_with_retry(
                lambda: psycopg.connect(
                    url,
                    autocommit=True,
                    connect_timeout=30,
                    application_name="retail-simulator",
                    **extra,
                ),
                psycopg.OperationalError,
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
                "INSERT INTO public.schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",  # noqa: E501
                (migration.version, migration.name, migration.checksum),
            )

    # -------------------------------------------------------------- reading

    def query(self, sql: str, params: tuple | dict | None = None) -> list[tuple]:
        return self.conn.execute(sql, params).fetchall()

    def table_rows(self, table: Table) -> list[tuple]:
        return self.query(f"SELECT {', '.join(table.columns)} FROM {table.name}")

    # -------------------------------------------------------------- writing

    def flush(self, out: Out) -> dict[str, int]:
        """Write everything in ``out`` in one transaction (foreign-key order); returns rows
        inserted or changed per table, then clears ``out``."""
        changed: dict[str, int] = {}
        with self.conn.transaction(), self.conn.cursor() as cur:
            for table in TABLES:
                rows = out.rows(table.name)
                if rows:
                    changed[table.name] = self._write(cur, table, rows)
        out.clear()
        return changed

    @staticmethod
    def _write(cur: Any, table: Table, rows: list[tuple]) -> int:
        staging = "stg_" + table.name.replace(".", "_")
        cols = ", ".join(table.columns)
        cur.execute(
            f"CREATE TEMP TABLE {staging} ON COMMIT DROP AS SELECT {cols} FROM {table.name} WITH NO DATA"  # noqa: E501
        )
        with cur.copy(f"COPY {staging} ({cols}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)
        cur.execute(upsert_sql(table, staging))
        return cur.rowcount

    # -------------------------------------------------------------- reporting

    def size_report(self) -> tuple[int, list[tuple[str, int, int]]]:
        """(database size in bytes, [(table, rows, total bytes incl. indexes)])."""
        total = self.query("SELECT pg_database_size(current_database())")[0][0]
        report = []
        for name in sorted(TABLE_BY_NAME):
            rows = self.query(f"SELECT count(*) FROM {name}")[0][0]
            size = self.query("SELECT pg_total_relation_size(%s::regclass)", (name,))[0][0]
            report.append((name, rows, size))
        return total, report

    def empty_size_mb(self) -> float:
        """Fixed part of the size that does not grow with the days: catalog, master data, the
        opening members and stock. Calibrated: 60 days = 35.7 MB, 710 days = 260 MB."""
        return 15.0

    def drop_all(self) -> None:
        """Drop all simulator schemas and the migration log (used by ``reseed``)."""
        for schema in ("pos", "mdm", "merch", "crm", "inventory", "scm", "hr", "finance"):
            self.conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        self.conn.execute("DROP TABLE IF EXISTS public.schema_migrations")
