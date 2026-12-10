"""Seeded randomness. Every random stream is named, so a re-run writes the same rows."""

from __future__ import annotations

import random
from datetime import date

from simulator.config import SEED


def make_rng(*parts: object) -> random.Random:
    """A stream that depends only on the global seed and ``parts`` (string seeds are hashed
    with SHA-512 by ``random.Random``, so this is stable across runs and platforms)."""
    return random.Random("|".join(str(p) for p in (SEED, *parts)))


def step_rng(day: date, step: int, *parts: object) -> random.Random:
    """The stream of one (day, step), optionally split further by ``parts`` (e.g. a store)."""
    return make_rng(day.isoformat(), f"step{step:02d}", *parts)
