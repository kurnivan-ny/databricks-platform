"""Tiny in-memory stand-in for a SparkSession, enough to unit-test SQL orchestration.

It records every SQL statement and answers COUNT queries from configurable
dictionaries; it does not execute SQL.
"""

from __future__ import annotations


class FakeResult:
    def __init__(self, spark: FakeSpark, rows: list[tuple]):
        self._spark, self._rows = spark, rows

    def collect(self) -> list[tuple]:
        return self._rows

    def createOrReplaceTempView(self, name: str) -> None:
        self._spark.temp_views.append(name)


class FakeCatalog:
    def __init__(self, existing: set[str]):
        self.existing = existing

    def tableExists(self, name: str) -> bool:
        return name in self.existing


class FakeSpark:
    def __init__(self, existing=(), counts=None, default_count=10, columns=()):
        self.statements: list[str] = []
        self.temp_views: list[str] = []
        self.catalog = FakeCatalog(set(existing))
        self.counts = counts or {}  # substring of the SQL -> COUNT(*) answer
        self.default_count = default_count
        self.columns = list(columns)  # what spark.table(<view>).columns returns

    def table(self, name: str):
        dtypes = [(c, "string") for c in self.columns]
        return type("Frame", (), {"columns": self.columns, "dtypes": dtypes})()

    def sql(self, statement: str) -> FakeResult:
        self.statements.append(statement)
        if statement.startswith("SELECT COUNT(*)"):
            for fragment, value in self.counts.items():
                if fragment in statement:
                    return FakeResult(self, [(value,)])
            violation = "WHERE NOT COALESCE" in statement
            return FakeResult(self, [(0 if violation else self.default_count,)])
        return FakeResult(self, [])

    def executed(self, prefix: str) -> list[str]:
        return [s for s in self.statements if s.startswith(prefix)]
