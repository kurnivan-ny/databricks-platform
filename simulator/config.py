"""Simulator constants and volume knobs. Everything here is fictional."""

from __future__ import annotations

from datetime import date

SEED = 42
START_DATE = date(2025, 1, 1)  # history starts here (>= 13 months before "now" for YoY and SSSG)
HORIZON_END = date(2028, 12, 31)  # schedules (prices, staff, ...) are planned up to here
OPEN_HOUR, CLOSE_HOUR = 9, 21  # trading hours, naive UTC like every timestamp
BATCH_DAYS = 31  # days written per database transaction
CALENDAR_AHEAD_DAYS = 180  # calendar rows are published this far ahead

ONLINE_STORE_ID = "S900"

# --- volume knobs (tuned so the 2025-01-01 .. 2026-12 seed stays under 300 MB) -------------
TRAFFIC_SCALE = 0.92  # store visitors; 0.92 leaves headroom under the 300 MB gate
MEMBERS = 3000  # customers ever created
MEMBERS_AT_START = 1800  # already members on START_DATE; the rest join over the history
TRIPS_PER_MEMBER_YEAR = 16.0  # mean purchase trips (stores and online) per active member
CAMPAIGN_EVERY_DAYS = 17
CAMPAIGN_MAX_RECIPIENTS = 700
WEB_SESSIONS_PER_DAY = 2050  # at START_DATE, all sources together
WEB_CONVERSION = 0.021  # orders per session
ANNUAL_GROWTH = 0.04
