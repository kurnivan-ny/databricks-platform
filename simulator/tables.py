"""Write model: which columns the simulator writes per table, and how conflicts are handled.

* ``update=False``  insert-only: ``ON CONFLICT DO NOTHING`` (the row never changes).
* ``update=True``   mutable: ``ON CONFLICT DO UPDATE ... WHERE <values differ>``, so a re-run
                    changes nothing and ``updated_at`` only moves when a value changed.
* ``cached=True``   the World keeps the database state of the table in memory and ``Out``
                    only emits rows that differ from it (small master-data tables).

``TABLES`` is in foreign-key order: it is the order rows are written.
"""

from __future__ import annotations

from dataclasses import dataclass

from simulator import fiscal


@dataclass(frozen=True)
class Table:
    name: str  # schema.table
    columns: tuple[str, ...]  # business columns, in the order of the row tuples
    key: tuple[str, ...]
    update: bool = False
    cached: bool = False

    @property
    def key_index(self) -> tuple[int, ...]:
        return tuple(self.columns.index(c) for c in self.key)


def _t(name: str, columns: str, key: str, update: bool = False, cached: bool = False) -> Table:
    return Table(name, tuple(columns.split()), tuple(key.split()), update, cached)


TABLES: tuple[Table, ...] = (
    # --- mdm
    _t(
        "mdm.suppliers",
        "supplier_id supplier_name lead_time_days reliability",
        "supplier_id",
        True,
        True,
    ),
    _t("mdm.brands", "brand_id brand_name supplier_id is_own_brand", "brand_id", True, True),
    _t(
        "mdm.distribution_centers",
        "dc_id dc_name city regions capacity_units_day",
        "dc_id",
        True,
        True,
    ),
    _t("mdm.transporters", "transporter_id transporter_name cities", "transporter_id", True, True),
    _t(
        "mdm.stores",
        "store_id store_name region city selling_area_m2 open_date is_virtual dc_id is_deleted",
        "store_id",
        True,
        True,
    ),
    _t(
        "mdm.products",
        "product_id product_name category subcategory brand_id unit_price unit_cost case_size "
        "is_deleted deleted_at shelf_life_days",
        "product_id",
        True,
        True,
    ),
    _t("mdm.calendar", "date is_holiday holiday_name retail_week is_peak", "date", True),
    _t(
        "mdm.holidays",
        "holiday_date holiday_code holiday_name holiday_type is_store_closed reduced_hours",
        "holiday_date holiday_code",
        True,
        True,
    ),
    _t("mdm.fiscal_calendar", fiscal.COLUMNS, "date", True, True),
    # --- pos (till copy first: transactions reference it)
    _t(
        "pos.stores",
        "store_id store_name region city selling_area_m2 open_date is_virtual is_deleted deleted_at",  # noqa: E501
        "store_id",
        True,
        True,
    ),
    _t(
        "pos.products",
        "product_id product_name category unit_price unit_cost is_deleted deleted_at",
        "product_id",
        True,
        True,
    ),
    # --- crm master
    _t(
        "crm.customers",
        "customer_id full_name email phone birth_date home_store_id city tier joined_at "
        "consent_marketing is_deleted deleted_at",
        "customer_id",
        True,
        True,
    ),
    # --- merch
    _t("merch.price_history", "product_id valid_from unit_price reason", "product_id valid_from"),
    _t(
        "merch.promotions",
        "promo_id promo_name mechanism discount_pct start_date end_date funding_pct",
        "promo_id",
        True,
        True,
    ),
    _t("merch.promotion_items", "item_id promo_id product_id store_id", "item_id"),
    _t(
        "merch.rafaksi_terms",
        "supplier_id claim_type support_pct valid_from valid_to",
        "supplier_id claim_type valid_from",
        True,
        True,
    ),
    _t(
        "merch.product_terms",
        "product_id purchase_type commission_pct valid_from valid_to",
        "product_id valid_from",
        True,
        True,
    ),
    _t(
        "merch.supplier_terms",
        "supplier_id year listing_fee_per_sku display_fee_per_promo rebate_threshold rebate_pct",
        "supplier_id year",
        True,
        True,
    ),
    _t(
        "merch.supplier_income",
        "income_id supplier_id income_type period_start period_end basis_amount rate amount "
        "invoiced_date status settled_date settlement_method",
        "income_id",
        True,
    ),
    _t(
        "merch.assortment",
        "store_id product_id is_listed listed_from delisted_at",
        "store_id product_id",
        True,
        True,
    ),
    _t(
        "merch.supplier_claims",
        "claim_id supplier_id claim_type promo_id product_id price_valid_from period_start "
        "period_end claimed_amount submitted_date status approved_amount approved_date "
        "settled_amount settled_date settlement_method reject_reason",
        "claim_id",
        True,
    ),
    _t(
        "merch.competitor_prices",
        "price_week product_id competitor competitor_price",
        "price_week product_id competitor",
    ),
    _t("merch.otb_plan", "category plan_month otb_budget_cost", "category plan_month"),
    # --- pos facts
    _t("pos.store_traffic", "store_id business_date visitors", "store_id business_date", True),
    _t(
        "pos.web_traffic",
        "business_date source sessions product_views add_to_cart",
        "business_date source",
        True,
    ),
    _t(
        "pos.transactions",
        "txn_id store_id business_date txn_ts txn_type original_txn_id channel customer_id "
        "fulfillment_type payment_method order_origin ordering_store_id ordering_employee_id "
        "return_channel",
        "txn_id",
    ),
    _t(
        "pos.transaction_lines",
        "txn_id line_no product_id quantity unit_price discount_amount unit_cost promo_id",
        "txn_id line_no",
    ),
    _t(
        "pos.web_sessions_day",
        "business_date device source sessions product_views add_to_cart checkouts_started "
        "orders cancelled_orders",
        "business_date device source",
    ),
    _t(
        "pos.voids",
        "void_id store_id business_date void_ts void_type employee_id product_id amount",
        "void_id",
    ),
    _t(
        "pos.online_order_cancellations",
        "order_id store_id business_date ordered_at cancelled_at reason customer_id "
        "fulfillment_type payment_method units order_value",
        "order_id",
    ),
    _t(
        "pos.gift_cards",
        "card_id issued_at issuing_store_id issuing_channel card_type initial_value expiry_date "
        "status",
        "card_id",
        True,
    ),
    _t("pos.gift_card_ledger", "entry_id card_id entry_date entry_type amount txn_id", "entry_id"),
    _t(
        "pos.cash_counts",
        "store_id business_date cashier_id supervisor_id opening_float cash_sales cash_refunds "
        "expected_cash counted_cash difference counted_at",
        "store_id business_date cashier_id",
    ),
    # --- crm facts
    _t(
        "crm.loyalty_ledger",
        "entry_id customer_id txn_id points entry_type business_date",
        "entry_id",
    ),
    _t(
        "crm.vouchers",
        "voucher_id customer_id campaign_id issuing_channel issuing_store_id voucher_type "
        "discount_value max_discount min_spend issue_date issued_at expiry_date status",
        "voucher_id",
        True,
    ),
    _t(
        "crm.voucher_redemptions",
        "voucher_id txn_id business_date redeemed_at redemption_channel store_id discount_amount",
        "voucher_id",
    ),
    _t("crm.campaigns", "campaign_id name channel segment sent_at cost", "campaign_id", True),
    _t(
        "crm.campaign_responses",
        "campaign_id customer_id opened converted_txn_id",
        "campaign_id customer_id",
    ),
    _t(
        "crm.service_tickets",
        "ticket_id customer_id store_id channel reason opened_at resolved_at csat",
        "ticket_id",
        True,
    ),
    _t(
        "crm.nps_responses",
        "response_id response_date store_id channel txn_id customer_id score",
        "response_id",
    ),
    # --- inventory
    _t(
        "inventory.stock_movements",
        "location_id product_id movement_type quantity business_date source_ref",
        "movement_type source_ref location_id product_id",
    ),
    _t(
        "inventory.stock_on_hand",
        "location_id product_id quantity on_order last_movement_date",
        "location_id product_id",
        True,
    ),
    _t(
        "inventory.stock_counts",
        "count_id location_id product_id count_date system_qty counted_qty",
        "count_id",
    ),
    _t(
        "inventory.lost_sales",
        "store_id product_id business_date lost_units saved_units",
        "store_id product_id business_date",
    ),
    _t(
        "inventory.consignment_chargebacks",
        "business_date supplier_id product_id movement_type units amount",
        "business_date product_id movement_type",
    ),
    _t(
        "inventory.expiry_checks",
        "location_type location_id product_id check_date units_expiring_7d units_expiring_30d "
        "earliest_expiry_date",
        "location_id product_id check_date",
    ),
    # --- scm (part B)
    _t("scm.sla", "process step target_hours valid_from", "process step", True),
    _t(
        "scm.targets",
        "dc_id brand_id month target_qty output_per_hour budget capacity_units",
        "dc_id brand_id month",
        True,
    ),
    _t(
        "scm.dc_capacity",
        "dc_id capacity_month capacity_units_day pallet_positions",
        "dc_id capacity_month",
    ),
    _t(
        "scm.purchase_orders",
        "po_id supplier_id dc_id ordered_at released_at expected_at status",
        "po_id",
        True,
    ),
    _t(
        "scm.po_lines",
        "po_id line_no product_id po_qty checked_qty received_qty gr_at purchase_type",
        "po_id line_no",
        True,
    ),
    _t("scm.inbound_events", "event_id po_id step event_ts qty", "event_id"),
    _t("scm.store_orders", "sto_id store_id dc_id ordered_at reason", "sto_id", True),
    _t(
        "scm.delivery_orders",
        "do_id sto_id transporter_id eta ata gi_at store_gr_at pod_back_at status transport_cost",
        "do_id",
        True,
    ),
    _t(
        "scm.do_lines",
        "do_id line_no product_id ordered_qty picked_qty shipped_qty received_qty",
        "do_id line_no",
        True,
    ),
    _t(
        "scm.truck_trips",
        "trip_id dc_id trip_date transporter_id vehicle_type capacity_units capacity_m3 "
        "loaded_units loaded_m3 stops distance_km fill_rate",
        "trip_id",
    ),
    _t("scm.truck_trip_stops", "trip_id stop_no do_id store_id units_loaded", "trip_id stop_no"),
    _t("scm.outbound_events", "event_id do_id step event_ts", "event_id"),
    _t(
        "scm.fulfillment_orders",
        "order_id fulfilled_from promised_at picked_at shipped_at delivered_at status",
        "order_id",
        True,
    ),
    _t("scm.store_feedback", "feedback_id do_id product_id type qty", "feedback_id"),
    _t(
        "scm.manpower_shifts",
        "dc_id work_date area brand_id hours output_qty cost",
        "dc_id work_date area brand_id",
    ),
    # --- hr
    _t(
        "hr.employees",
        "employee_id full_name email phone location_id role contract hourly_rate hired_at left_at",
        "employee_id",
        True,
        True,
    ),
    _t(
        "hr.shifts",
        "shift_id employee_id location_id work_date planned_start planned_end actual_start "
        "actual_end status overtime_hours",
        "shift_id",
        True,
    ),
    _t("hr.trainings", "training_id employee_id course completed_at", "training_id"),
    _t(
        "hr.store_audits",
        "store_id audit_month audit_type audit_date checklist_items failed_items score",
        "store_id audit_month audit_type",
    ),
    _t(
        "hr.safety_incidents",
        "incident_id location_type location_id incident_date incident_type severity employee_id "
        "lost_time_hours",
        "incident_id",
    ),
    # --- finance
    _t(
        "finance.store_expenses",
        "store_id expense_month category amount",
        "store_id expense_month category",
        True,
        True,
    ),
    _t(
        "finance.dc_expenses",
        "dc_id expense_month category amount",
        "dc_id expense_month category",
        True,
        True,
    ),
    _t(
        "finance.sales_budget",
        "store_id budget_month budget_net_sales",
        "store_id budget_month",
        True,
        True,
    ),
    _t(
        "finance.opex_budget",
        "store_id budget_month category budget_amount",
        "store_id budget_month category",
    ),
    _t(
        "finance.store_capex",
        "capex_id store_id capex_date capex_type asset_type amount useful_life_months",
        "capex_id",
    ),
    _t(
        "finance.depreciation",
        "capex_id depreciation_month store_id amount net_book_value",
        "capex_id depreciation_month",
    ),
)

TABLE_BY_NAME = {t.name: t for t in TABLES}


class Out:
    """Rows produced by the steps of a batch of days, written by ``Postgres.flush``.

    ``insert`` appends to an insert-only table; ``upsert`` is for mutable tables (the last
    row per key wins). ``known`` is the World's cache of cached tables: a row equal to the
    database state is dropped here instead of being sent.
    """

    def __init__(self, known: dict[str, dict[tuple, tuple]] | None = None) -> None:
        self.known = known if known is not None else {}
        self._inserts: dict[str, list[tuple]] = {}
        self._upserts: dict[str, dict[tuple, tuple]] = {}

    def insert(self, table: str, row: tuple) -> None:
        if TABLE_BY_NAME[table].update:
            raise ValueError(f"{table} is mutable: use out.upsert")
        self._inserts.setdefault(table, []).append(row)

    def upsert(self, table: str, row: tuple) -> bool:
        """Queue ``row``; returns False when it equals the known database state."""
        spec = TABLE_BY_NAME[table]
        if not spec.update:
            raise ValueError(f"{table} is insert-only: use out.insert")
        key = tuple(row[i] for i in spec.key_index)
        if spec.cached:
            cache = self.known.setdefault(table, {})
            if cache.get(key) == row:
                return False
            cache[key] = row
        self._upserts.setdefault(table, {})[key] = row
        return True

    def rows(self, table: str) -> list[tuple]:
        spec = TABLE_BY_NAME[table]
        if spec.update:
            return list(self._upserts.get(table, {}).values())
        return self._inserts.get(table, [])

    def clear(self) -> None:
        self._inserts.clear()
        self._upserts.clear()

    def __bool__(self) -> bool:
        return any(self._inserts.values()) or any(self._upserts.values())
