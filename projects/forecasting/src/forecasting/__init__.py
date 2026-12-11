"""Weekly demand forecasting: features, model, scoring and evaluation (pure pandas/numpy).

Nothing in this package needs Spark: the job tasks in ``src/jobs/entrypoint.py`` read the
gold tables into pandas, call these functions and write the result back, so the logic is
unit tested locally on small synthetic data.
"""
