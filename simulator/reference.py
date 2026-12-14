"""Fictional master data and simulator knobs (traffic, conversion, popularity).

Store open dates cover every comparable-store situation in the 2025-01-01.. window:
long-standing stores, S005 (comparable from 2026-10), S006 and S008 (not yet comparable)
and the virtual online store S900 (never comparable).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date

from simulator.config import ONLINE_STORE_ID, START_DATE


@dataclass(frozen=True)
class SupplierRef:
    supplier_id: str
    name: str
    lead_time_days: int
    reliability: float


@dataclass(frozen=True)
class BrandRef:
    brand_id: str
    name: str
    supplier_id: str
    is_own_brand: bool = False  # private label


@dataclass(frozen=True)
class DcRef:
    dc_id: str
    name: str
    city: str
    regions: tuple[str, ...]
    capacity_units_day: int
    rent_month: int
    utilities_month: int


@dataclass(frozen=True)
class TransporterRef:
    transporter_id: str
    name: str
    cities: tuple[str, ...]


@dataclass(frozen=True)
class StoreRef:
    store_id: str
    name: str
    region: str | None
    city: str | None
    selling_area_m2: int | None
    open_date: date
    base_traffic: int  # average daily visitors before seasonality (generator-only knob)
    base_conversion: float  # share of visitors who buy (generator-only knob)
    dc_id: str | None

    @property
    def is_online(self) -> bool:
        return self.store_id == ONLINE_STORE_ID


@dataclass(frozen=True)
class ProductRef:
    product_id: str
    name: str
    category: str
    subcategory: str
    brand_id: str
    unit_price: float
    unit_cost: float
    popularity: float  # relative pick weight
    case_size: int
    season: str | None = None  # "W" winter, "S" summer, None year-round
    launch_date: date = START_DATE
    shelf_life_days: int | None = None  # None = does not expire


SUPPLIERS = (
    SupplierRef("SUP01", "Northwind Textiles", 7, 0.95),
    SupplierRef("SUP02", "Lumen Trading", 10, 0.90),
    SupplierRef("SUP03", "Harbor Goods", 14, 0.85),
    SupplierRef("SUP04", "Orchard Provisions", 3, 0.93),  # fresh and grocery: short lead time
)

BRANDS = (
    BrandRef("B01", "Northwind", "SUP01"),
    BrandRef("B02", "Lumen", "SUP02"),
    BrandRef("B03", "Harbor Home", "SUP03", is_own_brand=True),
    BrandRef("B04", "Meadow Fresh", "SUP04", is_own_brand=True),  # grocery own brand
    BrandRef("B05", "Sunrise Pantry", "SUP04"),
)

DCS = (
    DcRef("DC01", "Northport DC", "Northport", ("North", "East"), 6000, 52_000, 9_500),
    DcRef("DC02", "Southbay DC", "Southbay", ("South", "West"), 5000, 44_000, 8_200),
)

TRANSPORTERS = (
    TransporterRef("T01", "Swift Freight", ("Northport", "Eastfield")),
    TransporterRef("T02", "Coastal Logistics", ("Southbay", "Westlake")),
    TransporterRef("T03", "Nationwide Express", ("Northport", "Eastfield", "Southbay", "Westlake")),
)

_DC_OF_REGION = {region: dc.dc_id for dc in DCS for region in dc.regions}


def _store(sid, name, region, city, area, opened, traffic, conv) -> StoreRef:
    return StoreRef(sid, name, region, city, area, opened, traffic, conv, _DC_OF_REGION[region])


STORES: tuple[StoreRef, ...] = (
    _store("S001", "Central Plaza", "North", "Northport", 1200, date(2019, 3, 15), 300, 0.24),
    _store("S002", "Riverside", "North", "Northport", 650, date(2021, 6, 1), 190, 0.22),
    _store("S003", "Harbor Point", "South", "Southbay", 900, date(2020, 9, 10), 250, 0.23),
    _store("S004", "Old Town", "East", "Eastfield", 480, date(2022, 11, 20), 160, 0.26),
    _store("S005", "Lakeside Mall", "West", "Westlake", 1000, date(2025, 9, 15), 230, 0.21),
    _store("S006", "Airport Outlet", "South", "Southbay", 550, date(2026, 3, 1), 170, 0.20),
    _store("S007", "Greenfield", "East", "Eastfield", 800, date(2023, 4, 10), 210, 0.23),
    _store("S008", "Summit Square", "West", "Westlake", 700, date(2026, 8, 3), 190, 0.22),
)

ONLINE_STORE = StoreRef(
    ONLINE_STORE_ID, "Online", None, None, None, START_DATE, 0, 0.0, None
)  # virtual store: no visitors, no rent, never comparable

ALL_STORES: tuple[StoreRef, ...] = (*STORES, ONLINE_STORE)
STORE_BY_ID = {s.store_id: s for s in ALL_STORES}
DC_BY_ID = {d.dc_id: d for d in DCS}
BRAND_BY_ID = {b.brand_id: b for b in BRANDS}


GROCERY = "Food & Grocery"


def _p(
    pid, name, cat, sub, brand, price, cost, pop, case, season=None, launch=START_DATE, shelf=None
):
    return ProductRef(pid, name, cat, sub, brand, price, cost, pop, case, season, launch, shelf)


PRODUCTS: tuple[ProductRef, ...] = (
    _p("P001", "Classic Tee", "Apparel", "Tops", "B01", 19.90, 7.50, 9.0, 12),
    _p("P002", "Slim Jeans", "Apparel", "Bottoms", "B01", 59.90, 24.00, 6.0, 6),
    _p("P003", "Hooded Sweatshirt", "Apparel", "Tops", "B01", 44.90, 17.00, 5.0, 6, "W"),
    _p("P004", "Rain Jacket", "Apparel", "Outerwear", "B01", 89.90, 38.00, 2.5, 4, "W"),
    _p("P005", "Linen Shirt", "Apparel", "Tops", "B01", 39.90, 15.50, 4.0, 6, "S"),
    _p("P006", "Running Shoe", "Footwear", "Sport", "B01", 99.90, 52.00, 3.5, 4),
    _p("P007", "Canvas Sneaker", "Footwear", "Casual", "B01", 54.90, 26.00, 4.5, 6),
    _p("P008", "Leather Boot", "Footwear", "Boots", "B01", 129.90, 68.00, 1.5, 4, "W"),
    _p("P009", "Sandal", "Footwear", "Casual", "B01", 29.90, 13.00, 3.0, 6, "S"),
    _p("P010", "Leather Belt", "Accessories", "Belts", "B02", 24.90, 8.00, 3.5, 12),
    _p("P011", "Wool Scarf", "Accessories", "Scarves", "B02", 22.90, 7.00, 3.0, 12, "W"),
    _p("P012", "Backpack", "Accessories", "Bags", "B02", 49.90, 21.00, 2.5, 6),
    _p("P013", "Sunglasses", "Accessories", "Eyewear", "B02", 34.90, 9.50, 2.5, 12, "S"),
    _p("P014", "Face Cream", "Beauty", "Skincare", "B02", 18.90, 4.80, 5.0, 12),
    _p("P015", "Shampoo", "Beauty", "Haircare", "B02", 8.90, 2.60, 7.0, 24),
    _p("P016", "Eau de Parfum", "Beauty", "Fragrance", "B02", 64.90, 19.00, 1.5, 6),
    _p("P017", "Lip Balm", "Beauty", "Makeup", "B02", 4.90, 1.20, 6.0, 24),
    _p("P018", "Scented Candle", "Home", "Decor", "B03", 16.90, 7.80, 4.0, 12),
    _p("P019", "Cotton Towel", "Home", "Bath", "B03", 14.90, 7.20, 4.5, 12),
    _p("P020", "Ceramic Mug", "Home", "Kitchen", "B03", 9.90, 4.40, 5.0, 12),
    _p("P021", "Throw Blanket", "Home", "Bedroom", "B03", 39.90, 21.00, 2.0, 6, "W"),
    _p("P022", "Denim Jacket", "Apparel", "Outerwear", "B01", 79.90, 33.00, 2.0, 4, "W"),
    _p("P023", "Chino Shorts", "Apparel", "Bottoms", "B01", 34.90, 13.50, 3.0, 6, "S"),
    _p("P024", "Wool Sweater", "Apparel", "Tops", "B01", 69.90, 29.00, 2.0, 6, "W"),
    _p("P025", "Polo Shirt", "Apparel", "Tops", "B01", 27.90, 10.00, 4.0, 12),
    _p("P026", "Summer Dress", "Apparel", "Dresses", "B01", 49.90, 19.00, 2.5, 6, "S"),
    _p("P027", "Flip Flop", "Footwear", "Casual", "B01", 14.90, 5.50, 3.0, 12, "S"),
    _p(
        "P028",
        "Ankle Boot",
        "Footwear",
        "Boots",
        "B01",
        109.90,
        57.00,
        1.5,
        4,
        "W",
        date(2025, 10, 1),
    ),
    _p("P029", "Baseball Cap", "Accessories", "Hats", "B02", 17.90, 5.50, 3.0, 12, "S"),
    _p("P030", "Leather Wallet", "Accessories", "Belts", "B02", 39.90, 14.00, 2.5, 12),
    _p("P031", "Winter Gloves", "Accessories", "Scarves", "B02", 19.90, 6.50, 2.5, 12, "W"),
    _p("P032", "Tote Bag", "Accessories", "Bags", "B02", 29.90, 10.50, 2.5, 6),
    _p("P033", "Hand Cream", "Beauty", "Skincare", "B02", 9.90, 2.80, 5.0, 24),
    _p("P034", "Body Lotion", "Beauty", "Skincare", "B02", 12.90, 3.60, 4.5, 12),
    _p("P035", "Sunscreen", "Beauty", "Skincare", "B02", 14.90, 4.20, 3.0, 12, "S"),
    _p("P036", "Mascara", "Beauty", "Makeup", "B02", 16.90, 4.40, 3.0, 12, None, date(2025, 6, 1)),
    _p("P037", "Table Lamp", "Home", "Decor", "B03", 44.90, 22.00, 1.5, 4),
    _p("P038", "Photo Frame", "Home", "Decor", "B03", 12.90, 5.20, 3.0, 12, None, date(2025, 9, 1)),
    _p(
        "P039",
        "Bed Sheet Set",
        "Home",
        "Bedroom",
        "B03",
        59.90,
        29.00,
        1.5,
        6,
        None,
        date(2026, 5, 1),
    ),
    _p(
        "P040",
        "Storage Basket",
        "Home",
        "Storage",
        "B03",
        24.90,
        10.80,
        2.5,
        6,
        None,
        date(2026, 2, 1),
    ),
    # Phase 12: Food & Grocery with its own shelf lives (fresh 3-10 days, chilled 14-45 days,
    # packaged 180-540 days): low price and margin, high purchase frequency.
    _p("P041", "Fresh Bread Loaf", GROCERY, "Bakery", "B04", 2.90, 2.00, 8.0, 12, shelf=4),
    _p("P042", "Garden Salad Pack", GROCERY, "Produce", "B04", 3.50, 2.40, 6.0, 12, shelf=5),
    _p("P043", "Cut Fruit Cup", GROCERY, "Produce", "B05", 2.90, 1.90, 6.0, 12, shelf=3),
    _p("P044", "Chicken Fillet", GROCERY, "Meat", "B05", 6.50, 5.00, 5.0, 6, shelf=7),
    _p("P045", "Fresh Milk 1L", GROCERY, "Dairy", "B04", 1.90, 1.45, 9.0, 12, shelf=14),
    _p("P046", "Plain Yoghurt", GROCERY, "Dairy", "B05", 1.50, 1.05, 6.0, 24, shelf=28),
    _p("P047", "Cheddar Cheese Block", GROCERY, "Dairy", "B05", 4.90, 3.60, 3.0, 12, shelf=45),
    _p("P048", "Instant Noodles", GROCERY, "Pantry", "B05", 0.90, 0.62, 8.0, 40, shelf=300),
    _p("P049", "Butter Biscuits", GROCERY, "Pantry", "B04", 2.20, 1.50, 5.0, 24, shelf=365),
    _p("P050", "Ground Coffee 250g", GROCERY, "Pantry", "B05", 6.90, 4.90, 3.0, 12, shelf=540),
)

# Shelf life of the older lines that expire (packaged beauty and home products).
_SHELF_LIFE = {
    "P014": 540, "P015": 540, "P016": 540, "P017": 365, "P018": 540,
    "P033": 450, "P034": 450, "P035": 300, "P036": 180,
}  # fmt: skip
PRODUCTS = tuple(
    replace(p, shelf_life_days=_SHELF_LIFE.get(p.product_id, p.shelf_life_days)) for p in PRODUCTS
)
PERISHABLE_IDS = frozenset(p.product_id for p in PRODUCTS if p.shelf_life_days)
PRODUCT_BY_ID = {p.product_id: p for p in PRODUCTS}
TOTAL_POPULARITY = sum(p.popularity for p in PRODUCTS)

# Products taken off the master list for a while (soft delete in mdm / pos): from, relaunch.
DISCONTINUED: dict[str, tuple[date, date | None]] = {
    "P013": (date(2025, 8, 15), date(2026, 3, 1)),
    "P009": (date(2025, 11, 3), date(2026, 4, 15)),
    "P021": (date(2026, 6, 15), None),
}

# Fixed-date holidays (month, day, name, traffic factor). Peak season: 15 Nov .. 31 Dec.
HOLIDAYS: tuple[tuple[int, int, str, float], ...] = (
    (1, 1, "New Year's Day", 0.60),
    (5, 1, "Labour Day", 1.10),
    (8, 15, "Summer Holiday", 1.10),
    (12, 24, "Christmas Eve", 1.25),
    (12, 25, "Christmas Day", 0.50),
    (12, 31, "New Year's Eve", 1.10),
)
