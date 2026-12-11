"""Every SVG diagram uses only the shared palette (docs/diagrams/README.md, "Diagram style")."""

import re
from pathlib import Path

import pytest

DIAGRAMS = sorted((Path(__file__).resolve().parents[2] / "docs" / "diagrams").glob("*.svg"))

# Keep in step with the tables in docs/diagrams/README.md.
NEUTRALS = {"#ffffff", "#0f172a", "#475569", "#64748b", "#f8fafc", "#cbd5e1", "#94a3b8"}
ROLES = {
    # bronze, silver, gold, semantic, dashboard, note, cross-project read, planned
    "#f6e7d8", "#a0693a", "#eceff4", "#7b8494", "#fbf0c9", "#b8901a",
    "#e6eefc", "#3563c9", "#e7f6ee", "#2a8c55", "#fff7f3", "#e0a084",
    "#c2410c", "#f5f3ff", "#7c3aed",
}  # fmt: skip
STATUS = {"#fff4e5", "#c77700", "#fdf2f2", "#b42318"}  # warning, failure (success = dashboard)
PALETTE = NEUTRALS | ROLES | STATUS


def test_diagrams_exist():
    assert DIAGRAMS


@pytest.mark.parametrize("svg", DIAGRAMS, ids=lambda p: p.name)
def test_only_palette_colours(svg):
    colours = set(re.findall(r"#[0-9a-f]{3,8}\b", svg.read_text(encoding="utf-8").lower()))
    assert colours <= PALETTE, f"{svg.name}: not in the palette: {sorted(colours - PALETTE)}"
