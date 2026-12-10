"""Versioned SQL migrations: ``sql/V<NNN>__<name>.sql``, applied once, in order.

Applied versions are recorded in ``public.schema_migrations`` with a checksum; editing an
applied migration is an error (add a new one instead), so DEV and PROD can never silently
diverge.

This is a clean V001.. set for the multi-domain simulator. It does not continue the history
of the retired ``sales.oltp`` package (V001-V005 there): Neon is re-seeded from scratch, so
drop the old schemas and ``public.schema_migrations`` before the first run (runbook).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).parent / "sql"
_NAME = re.compile(r"V(\d{3})__([a-z0-9_]+)\.sql")


@dataclass(frozen=True)
class Migration:
    version: str
    name: str
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode("utf-8")).hexdigest()


def discover(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    migrations = []
    for path in sorted(directory.glob("*.sql")):
        match = _NAME.fullmatch(path.name)
        if not match:
            raise ValueError(f"{path.name}: migration files must be named V<NNN>__<name>.sql")
        # LF line endings, so the checksum is the same on every OS
        text = path.read_bytes().decode("utf-8").replace("\r\n", "\n")
        migrations.append(Migration(match[1], match[2], text))
    versions = [m.version for m in migrations]
    if len(versions) != len(set(versions)):
        raise ValueError(f"duplicate migration versions: {versions}")
    return migrations


def pending(migrations: list[Migration], applied: Mapping[str, str]) -> list[Migration]:
    """Migrations not applied yet. ``applied`` maps version -> recorded checksum."""
    for migration in migrations:
        recorded = applied.get(migration.version)
        if recorded is not None and recorded != migration.checksum:
            raise ValueError(
                f"migration V{migration.version}__{migration.name} was edited after it was "
                "applied; add a new migration instead"
            )
    unknown = set(applied) - {m.version for m in migrations}
    if unknown:
        raise ValueError(f"database has migrations this code does not know: {sorted(unknown)}")
    return [m for m in migrations if m.version not in applied]
