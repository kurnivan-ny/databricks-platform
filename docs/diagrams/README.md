# Diagram style

Every diagram in this folder is an SVG that uses only the colours below, so the same thing has
the same colour everywhere. `scripts/tests/test_diagrams.py` fails on any other colour.

Font: Segoe UI (system fallbacks). Sizes: title 18 bold, subtitle 12, box title 13 bold, box
text 12, small labels 11 (the smallest size). Do not hard-code times or counts in a diagram.

Layout: data flows left to right, arrows are straight or have right angles and never cross text, text
keeps 16 px from the left edge of its box. The domain data flows (CRM, merchandising, SCM, store
operations) share one layout: source, bronze and silver, gold, metric views, dashboard, and below them
the rules, the inputs and the projects that read the result.

| Role | Fill | Stroke |
|---|---|---|
| Source system (Neon) | `#f8fafc` | `#94a3b8` |
| Bronze | `#f6e7d8` | `#a0693a` |
| Silver | `#eceff4` | `#7b8494` |
| Gold (dimensions, facts) | `#fbf0c9` | `#b8901a` |
| Semantic (metric views), Genie | `#e6eefc` | `#3563c9` |
| Dashboard, BI consumer | `#e7f6ee` | `#2a8c55` |
| Job, process step, CI step | `#ffffff` | `#cbd5e1` |
| Note, callout, governance (ABAC) | `#fff7f3` | `#e0a084` |
| Cross-project read (dashed) | `#ffffff` | `#c2410c` |
| Optional (dashed box) | `#f5f3ff` | `#7c3aed` |
| Approval / failure, rejected rows | `#fff4e5` / `#fdf2f2` | `#c77700` / `#b42318` |

Neutrals: canvas `#ffffff`, titles `#0f172a`, body text and arrows `#475569`, muted text
`#64748b`, panels `#f8fafc`, dividers `#cbd5e1`.
