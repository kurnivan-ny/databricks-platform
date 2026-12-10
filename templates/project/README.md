# __PROJECT__ project

TODO(new-project): what this project answers, for whom, and from which source.

* **Bundle:** `__PROJECT__`, targets `dev` (catalog `dev`, bronze = frozen copy of PROD) and
  `prod` (catalog `prod`, ingests from the source).
* **Job `__PROJECT___daily`** (`resources/__init__.py`, shared factory
  `platform_common.bundle`): `ingest_neon` → `build_silver` → `dq_silver` (gate) →
  `build_gold` → `data_quality` + `publish_metric_views` (+ `quality_checks` once the
  entrypoint has that command). Failures email the deploying user.
* **Config:** `src/ingestion/sources.yml`, `src/tables/tables.yml` (+ SQL),
  `src/quality/dq_checks.yml`, `src/metric_views/`.

Created with `bash scripts/new_project.sh __PROJECT__`. Run the tests with
`pytest shared/tests/test_projects.py projects/__PROJECT__`; `test_scaffold_is_filled_in`
lists what is still a TODO.
