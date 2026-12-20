"""Reconciliation checks of the Retail Overview facts against the facts they are built from."""

from __future__ import annotations

from platform_common.identifiers import qualified_name
from platform_common.quality import Check, expect_at_most, expect_positive, expect_zero


def build_checks(catalog: str, gold_schema: str) -> list[Check]:
    def t(name: str) -> str:
        return qualified_name(catalog, gold_schema, name)

    store, pnl, alert = (
        t("fct_retail_overview_store_month"),
        t("fct_retail_overview_pnl_month"),
        t("fct_retail_overview_alert"),
    )
    rec, target = t("fct_retail_overview_recommendation"), t("retail_overview_kpi_target")
    finance_store, finance_company = t("fct_finance_store_month"), t("fct_finance_company_month")
    return [
        Check("store_month_not_empty", f"SELECT COUNT(*) FROM {store}", expect_positive()),
        Check(
            "net_sales_equals_finance_store_pnl",
            f"SELECT ROUND(ABS((SELECT SUM(net_sales) FROM {store})"
            f" - (SELECT SUM(net_sales) FROM {finance_store})), 6)",
            expect_at_most(0.01),
            "overview net sales = finance store P&L (one definition of net sales)",
        ),
        Check(
            "profit_after_losses_equals_finance_store_pnl",
            f"SELECT ROUND(ABS((SELECT SUM(operating_profit_after_losses) FROM {store})"
            f" - (SELECT SUM(operating_profit_after_losses) FROM {finance_store})), 6)",
            expect_at_most(0.01),
            "overview operating profit after losses = finance store P&L",
        ),
        Check(
            "health_weights_add_up_to_one",
            f"SELECT ROUND(ABS(COALESCE(SUM(health_weight), 0) - 1), 9) FROM {target} "
            "WHERE scope = 'store' AND period = 'default' AND health_weight IS NOT NULL",
            expect_at_most(1e-6),
            "the default store health-score weights add up to 1",
        ),
        Check(
            "health_score_between_0_and_100",
            f"SELECT COUNT(*) FROM {store} WHERE health_score < 0 OR health_score > 100",
            expect_zero(),
        ),
        Check(
            "pnl_store_lines_equal_finance_company_pnl",
            f"SELECT ROUND(ABS((SELECT SUM(net_sales_store) FROM {pnl})"
            f" - (SELECT SUM(net_sales) FROM {finance_company}))"
            f" + ABS((SELECT SUM(company_operating_profit) FROM {pnl})"
            f" - (SELECT SUM(company_operating_profit) FROM {finance_company})), 6)",
            expect_at_most(0.01),
            "the store and company lines of the overview P&L are the finance company P&L",
        ),
        Check(
            "pnl_online_equals_sales_online_channel",
            f"SELECT ROUND(ABS((SELECT SUM(net_sales_online) FROM {pnl})"
            f" - (SELECT COALESCE(SUM(net_sales), 0) FROM {t('fct_sales_channel_month')}"
            " WHERE channel = 'ONLINE' AND month IN (SELECT month FROM "
            f"{finance_company}))), 6)",
            expect_at_most(0.01),
            "online net sales of the P&L = ONLINE net sales of fct_sales_channel_month",
        ),
        Check(
            "pnl_pick_pack_equals_scm_online_cost",
            f"SELECT ROUND(ABS((SELECT SUM(pick_pack_cost) FROM {pnl})"
            f" - (SELECT COALESCE(SUM(est_pick_pack_cost), 0) FROM {t('fct_scm_online_cost_month')}"
            f" WHERE month IN (SELECT month FROM {finance_company}))), 6)",
            expect_at_most(0.01),
            "pick and pack cost of the P&L = scm estimated online cost",
        ),
        Check(
            "alerts_use_known_rules",
            f"SELECT COUNT(*) FROM {alert} WHERE rule_id NOT IN "
            f"(SELECT alert_rule FROM {target} WHERE alert_rule IS NOT NULL)",
            expect_zero(),
        ),
        Check(
            "replenish_forecast_equals_forecasting_gold",
            f"SELECT ROUND(ABS(COALESCE((SELECT SUM(forecast_units) FROM {rec}"
            " WHERE recommendation_type = 'REPLENISH'), 0)"
            f" - COALESCE((SELECT SUM(forecast_units) FROM {t('fct_forecasting_week')}"
            " WHERE is_latest_run AND horizon_weeks = 1 AND channel = 'STORE'), 0)), 3)",
            expect_at_most(0.01),
            "replenishment forecast = the latest 1-week store forecast of forecasting",
        ),
        Check(
            "dead_stock_units_equal_inventory_health",
            f"SELECT ABS(COALESCE((SELECT SUM(stock_units) FROM {rec}"
            " WHERE recommendation_type = 'MARKDOWN_DEAD_STOCK'), 0)"
            f" - COALESCE((SELECT SUM(aged_units_90) FROM {t('fct_inventory_health_day')}"
            " WHERE is_latest), 0))",
            expect_zero(),
            "dead-stock markdown units = aged stock over 90 days on the latest day",
        ),
    ]
