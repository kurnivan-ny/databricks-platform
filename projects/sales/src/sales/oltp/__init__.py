"""Neon (PostgreSQL) OLTP source for the sales project.

A simulated point-of-sale system writes receipts, door-counter traffic and master data into
Neon; the lakehouse ingests it over JDBC. Run from GitHub Actions (``oltp-simulator.yml``)::

    PYTHONPATH=projects/sales/src python -m sales.oltp migrate|seed|tick

Only ``postgres.py`` needs psycopg; everything else is pure Python and unit-tested with a fake.
"""
