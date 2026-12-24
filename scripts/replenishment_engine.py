#!/usr/bin/env python3
"""Amazon FBA Inventory & Replenishment Diagnostic Engine (zero dependencies).

Supports three modes:
  - demo: Generate a fully synthetic dataset demonstrating all 11 statuses.
  - csv:  Run diagnostics on a user-supplied CSV (no SP-API required).
  - sync: Pull live read-only data from Amazon SP-API and compute diagnostics.

Outputs:
  - replenishment_latest.csv
  - replenishment_latest.json (consumed by build_dashboard.py)
  - Optionally invokes build_dashboard.py when --html is specified.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

Z_SCORES = {
    0.80: 0.842,
    0.85: 1.036,
    0.90: 1.282,
    0.95: 1.645,
    0.97: 1.881,
    0.98: 2.054,
    0.99: 2.326,
}

SEVERITY = {
    "OUT_OF_STOCK": 0,
    "CRITICAL": 1,
    "PARTIAL_REORDER": 2,
    "REORDER": 3,
    "REPLENISHED_OOS": 4,
    "REPLENISHED": 5,
    "DEAD_STOCK": 6,
    "OVERSTOCK": 7,
    "HEALTHY": 8,
    "RESALE": 9,
    "INACTIVE": 10,
}

STATUS_ZH = {
    "OUT_OF_STOCK": "已断货·待补货",
    "CRITICAL": "紧急补货",
    "PARTIAL_REORDER": "部分已补·需追补",
    "REORDER": "需要补货",
    "REPLENISHED_OOS": "已补货·待入库",
    "REPLENISHED": "已补货·在途充足",
    "DEAD_STOCK": "滞销清仓",
    "OVERSTOCK": "库存积压",
    "HEALTHY": "库存健康",
    "RESALE": "二手重售",
    "INACTIVE": "无库存归档",
}

URGENT_STATUSES = {"OUT_OF_STOCK", "CRITICAL", "PARTIAL_REORDER", "REORDER"}
REPLENISHED_STATUSES = {"REPLENISHED_OOS", "REPLENISHED"}
EXCLUDED_NOTES = {
    "RESALE": ("FBA 退货分级重售（Grade & Resell），不参与工厂补货计算。", "自然售罄或按库龄清理，无需下单补货。"),
    "INACTIVE": ("库存与近30天已采销量均为0。", "归档留查。"),
}

CUBIC_METERS_TO_CUBIC_FEET = 35.3146667
# US FBA monthly base storage rates (USD / cubic foot / month): (Jan-Sep off-peak, Oct-Dec peak)
US_BASE_STORAGE_RATES = {
    "oversize": (0.56, 1.40),
    "standard": (0.78, 2.40),
}

CORE_AGE_COLUMNS = (
    "inv-age-0-to-90-days",
    "inv-age-91-to-180-days",
    "inv-age-181-to-270-days",
    "inv-age-271-to-365-days",
    "inv-age-366-to-455-days",
    "inv-age-456-plus-days",
    "inv-age-365-plus-days",
)


def is_grade_and_resell(sku: str) -> bool:
    return sku.strip().casefold().startswith("amzn.gr.")


def has_inventory_or_sales(
    fulfillable: int, inbound: int, reserved: int, unfulfillable: int, sales_30d: int
) -> bool:
    return any((fulfillable, inbound, reserved, unfulfillable, sales_30d))


def as_int(value: object, default: int = 0) -> int:
    try:
        text = str(value or "").strip()
        return int(float(text)) if text else default
    except (TypeError, ValueError):
        return default


def as_float(value: object, default: float = 0.0) -> float:
    try:
        text = str(value or "").strip()
        return float(text) if text else default
    except (TypeError, ValueError):
        return default


def nearest_z(service_level: float) -> float:
    key = min(Z_SCORES, key=lambda candidate: abs(candidate - service_level))
    return Z_SCORES[key]


def round_order(quantity: float, minimum: int, case_pack: int) -> int:
    if quantity <= 0:
        return 0
    case_pack = max(1, case_pack)
    quantity = max(quantity, minimum)
    return int(math.ceil(quantity / case_pack) * case_pack)


def parse_volume_cuft(value: object, unit: object) -> float:
    volume = as_float(value)
    if volume <= 0:
        return 0.0
    unit_norm = str(unit or "").strip().lower()
    if "meter" in unit_norm or unit_norm in {"m3", "cbm", "cu m"}:
        return volume * CUBIC_METERS_TO_CUBIC_FEET
    return volume


def unit_storage_rates(storage_type: str) -> tuple[float, float] | None:
    norm = storage_type.strip().lower()
    if "oversize" in norm:
        return US_BASE_STORAGE_RATES["oversize"]
    if "standard" in norm:
        return US_BASE_STORAGE_RATES["standard"]
    return None


@dataclass
class ReplenishmentSettings:
    lead_time_days: int = 45
    target_cover_days: int = 60
    safety_stock_days: int = 7
    service_level: float = 0.95
    min_order_qty: int = 1
    case_pack: int = 1
    overstock_days: int = 180
    recent_shipment_grace_days: int = 21


@dataclass
class InventoryItem:
    seller_sku: str
    asin: str
    fn_sku: str
    product_name: str
    fulfillable: int
    reserved: int
    inbound_working: int
    inbound_shipped: int
    inbound_receiving: int
    unfulfillable: int
    model: str = ""
    category: str = "main"
    color: str = ""

    @property
    def inbound(self) -> int:
        return self.inbound_working + self.inbound_shipped + self.inbound_receiving

    @property
    def inventory_position(self) -> int:
        return self.fulfillable + self.inbound


@dataclass(frozen=True)
class AgeMetrics:
    snapshot_date: str = ""
    report_date: str = ""
    has_data: int = 0
    age_0_90: int = 0
    age_61_90: int | None = None
    age_91_180: int = 0
    age_181_270: int = 0
    age_271_365: int = 0
    age_365_plus: int = 0
    estimated_ais_usd: float = 0.0
    estimated_storage_cost_next_month: float = 0.0
    estimated_excess_qty: int = 0
    item_volume_cuft: float = 0.0
    storage_type: str = ""
    unit_storage_offpeak_usd: float = 0.0
    unit_storage_peak_usd: float = 0.0
    fba_health_status: str = ""
    fba_sell_through: float | None = None
    fba_reported_excess: int | None = None
    fba_ship_in_qty: int | None = None
    fba_ship_in_date: str = ""
    fba_shipped_90d: int | None = None


@dataclass
class Diagnosis:
    seller_sku: str
    asin: str
    fn_sku: str
    product_name: str
    model: str
    category: str
    color: str
    status: str
    status_zh: str
    sales_30d: int
    avg_daily_sales: float
    daily_sales_stddev: float
    fulfillable: int
    reserved: int
    inbound: int
    unfulfillable: int
    inventory_position: int
    on_hand_cover_days: float | None
    position_cover_days: float | None
    safety_stock: int
    reorder_point: int
    projected_stockout_date: str
    latest_reorder_date: str
    recommended_order_qty: int
    lead_time_days: int
    target_cover_days: int
    reason: str
    action: str
    shipped_untracked: int = 0
    effective_inbound: int = 0
    effective_position: int = 0
    next_eta_date: str = ""
    stockout_gap_days: int = 0
    inbound_batches_summary: str = ""
    shipping_match_source: str = ""
    domestic_stock: int = 0
    domestic_breakdown: str = ""
    factory_pending: int = 0
    factory_due_date: str = ""
    age_snapshot_date: str = ""
    age_has_data: int = 0
    age_0_90: int = 0
    age_61_90: int | None = None
    age_91_180: int = 0
    age_181_270: int = 0
    age_271_365: int = 0
    age_365_plus: int = 0
    age_181_plus: int = 0
    age_91_plus: int = 0
    slow_units: int | None = None
    aged_units: int | None = None
    estimated_ais_usd: float = 0.0
    estimated_storage_cost_next_month: float = 0.0
    estimated_excess_qty: int = 0
    item_volume_cuft: float = 0.0
    storage_type: str = ""
    unit_storage_offpeak_usd: float = 0.0
    unit_storage_peak_usd: float = 0.0
    fba_health_status: str = ""
    fba_sell_through: float | None = None
    fba_reported_excess: int | None = None
    fba_ship_in_qty: int | None = None
    fba_ship_in_date: str = ""
    fba_shipped_90d: int | None = None
    fba_report_date: str = ""
    daily_fulfillable_30d: str = ""
    overdue: bool = False


def arrival_hint(stockout: str, eta: str, gap: int, as_of: date) -> str:
    if eta == as_of.isoformat():
        return "已到预计到港日，请核实接收上架进度。"
    if gap > 0:
        return f"预计 {stockout} 断货至 {eta} 到港有 {gap} 天空窗，建议催促物流或控制销售节奏。"
    return f"最近一批预计 {eta} 到港。" if eta else "请核实在途批次到港时间。"


def reconcile_shipping(
    item: InventoryItem,
    settings: ReplenishmentSettings,
    as_of: date,
    dispatch_events: list[tuple[date, int]],
    stockout_date: date | None,
    match_source: str = "发货记录",
) -> dict:
    """Reconcile recent dispatch rows with SP-API inbound balance."""
    lookback = max(90, settings.lead_time_days + 30)
    filtered = sorted(
        ((day, qty) for day, qty in dispatch_events if qty > 0 and 0 <= (as_of - day).days <= lookback),
        reverse=True,
    )
    if not filtered:
        return {
            "shipped_untracked": 0,
            "effective_inbound": item.inbound,
            "effective_position": item.inventory_position,
            "next_eta_date": "",
            "stockout_gap_days": 0,
            "inbound_batches_summary": "",
            "shipping_match_source": "" if not dispatch_events else match_source,
        }

    recent = sum(qty for day, qty in filtered if (as_of - day).days <= settings.recent_shipment_grace_days)
    untracked = max(0, recent - item.inbound)
    effective_inbound = item.inbound + untracked
    remaining = effective_inbound
    summary: list[str] = []
    etas: list[date] = []
    for day, qty in filtered:
        if remaining <= 0:
            break
        allocated = min(remaining, qty)
        eta = day + timedelta(days=settings.lead_time_days)
        etas.append(eta)
        summary.append(f"{day:%m-%d}发{allocated}→{eta:%m-%d}到")
        remaining -= allocated
    if remaining > 0:
        summary.append(f"早期在途/未登记总表 {remaining} 件")
    next_eta = min((eta for eta in etas if eta >= as_of), default=(as_of if etas else None))
    if etas and all(eta < as_of for eta in etas):
        summary.append("预计已抵港待上架")
    gap = 0
    if next_eta and stockout_date:
        anchor = as_of if item.fulfillable <= 0 else stockout_date
        gap = max(0, (next_eta - anchor).days)
    return {
        "shipped_untracked": untracked,
        "effective_inbound": effective_inbound,
        "effective_position": item.fulfillable + effective_inbound,
        "next_eta_date": next_eta.isoformat() if next_eta else "",
        "stockout_gap_days": gap,
        "inbound_batches_summary": " · ".join(summary),
        "shipping_match_source": match_source,
    }


def diagnose_item(
    item: InventoryItem,
    *,
    sales_30d: int,
    avg_daily_sales: float,
    daily_sales_stddev: float,
    settings: ReplenishmentSettings,
    as_of: date,
    dispatch_events: list[tuple[date, int]] | None = None,
    age: AgeMetrics | None = None,
    domestic_stock: int = 0,
    domestic_breakdown: str = "",
    factory_pending: int = 0,
    factory_due_date: str = "",
    daily_fulfillable_30d: str = "",
) -> Diagnosis:
    activity = dict(
        fulfillable=item.fulfillable,
        inbound=item.inbound,
        reserved=item.reserved,
        unfulfillable=item.unfulfillable,
        sales_30d=sales_30d,
    )
    age_info = age or AgeMetrics()
    age_181_plus = age_info.age_181_270 + age_info.age_271_365 + age_info.age_365_plus
    age_91_plus = age_info.age_91_180 + age_181_plus
    age_total = age_info.age_0_90 + age_91_plus
    slow_units = (age_info.age_61_90 + age_91_plus) if (age_info.has_data and age_info.age_61_90 is not None) else None
    aged_units = age_total if slow_units is not None else None

    base = dict(
        seller_sku=item.seller_sku,
        asin=item.asin,
        fn_sku=item.fn_sku,
        product_name=item.product_name,
        model=item.model or item.seller_sku,
        category=item.category or "main",
        color=item.color,
        sales_30d=sales_30d,
        avg_daily_sales=round(avg_daily_sales, 3),
        daily_sales_stddev=round(daily_sales_stddev, 3),
        fulfillable=item.fulfillable,
        reserved=item.reserved,
        inbound=item.inbound,
        unfulfillable=item.unfulfillable,
        inventory_position=item.inventory_position,
        lead_time_days=settings.lead_time_days,
        target_cover_days=settings.target_cover_days,
        domestic_stock=domestic_stock,
        domestic_breakdown=domestic_breakdown,
        factory_pending=factory_pending,
        factory_due_date=factory_due_date,
        age_snapshot_date=age_info.snapshot_date or age_info.report_date,
        age_has_data=age_info.has_data,
        age_0_90=age_info.age_0_90,
        age_61_90=age_info.age_61_90,
        age_91_180=age_info.age_91_180,
        age_181_270=age_info.age_181_270,
        age_271_365=age_info.age_271_365,
        age_365_plus=age_info.age_365_plus,
        age_181_plus=age_181_plus,
        age_91_plus=age_91_plus,
        slow_units=slow_units,
        aged_units=aged_units,
        estimated_ais_usd=round(age_info.estimated_ais_usd, 2),
        estimated_storage_cost_next_month=round(age_info.estimated_storage_cost_next_month, 2),
        estimated_excess_qty=age_info.estimated_excess_qty,
        item_volume_cuft=round(age_info.item_volume_cuft, 4),
        storage_type=age_info.storage_type,
        unit_storage_offpeak_usd=round(age_info.unit_storage_offpeak_usd, 4),
        unit_storage_peak_usd=round(age_info.unit_storage_peak_usd, 4),
        fba_health_status=age_info.fba_health_status,
        fba_sell_through=age_info.fba_sell_through,
        fba_reported_excess=age_info.fba_reported_excess,
        fba_ship_in_qty=age_info.fba_ship_in_qty,
        fba_ship_in_date=age_info.fba_ship_in_date,
        fba_shipped_90d=age_info.fba_shipped_90d,
        fba_report_date=age_info.report_date,
        daily_fulfillable_30d=daily_fulfillable_30d,
    )

    if not has_inventory_or_sales(**activity):
        reason, action = EXCLUDED_NOTES["INACTIVE"]
        return Diagnosis(
            **base,
            status="INACTIVE",
            status_zh=STATUS_ZH["INACTIVE"],
            on_hand_cover_days=None,
            position_cover_days=None,
            safety_stock=0,
            reorder_point=0,
            projected_stockout_date="",
            latest_reorder_date="",
            recommended_order_qty=0,
            reason=reason,
            action=action,
            effective_inbound=item.inbound,
            effective_position=item.inventory_position,
        )

    if is_grade_and_resell(item.seller_sku):
        reason, action = EXCLUDED_NOTES["RESALE"]
        return Diagnosis(
            **base,
            status="RESALE",
            status_zh=STATUS_ZH["RESALE"],
            on_hand_cover_days=None,
            position_cover_days=None,
            safety_stock=0,
            reorder_point=0,
            projected_stockout_date="",
            latest_reorder_date="",
            recommended_order_qty=0,
            reason=reason,
            action=action,
            effective_inbound=item.inbound,
            effective_position=item.inventory_position,
        )

    on_hand_cover = item.fulfillable / avg_daily_sales if avg_daily_sales > 0 else None
    stockout_date = (
        as_of + timedelta(days=max(0, math.floor(on_hand_cover))) if on_hand_cover is not None else None
    )
    stockout_text = stockout_date.isoformat() if stockout_date else ""
    reorder_date_text = (
        (stockout_date - timedelta(days=settings.lead_time_days)).isoformat() if stockout_date else ""
    )

    ship = reconcile_shipping(item, settings, as_of, dispatch_events or [], stockout_date)
    inbound = ship["effective_inbound"]
    position = ship["effective_position"]
    eta = ship["next_eta_date"]
    gap = ship["stockout_gap_days"]
    position_cover = position / avg_daily_sales if avg_daily_sales > 0 else None
    gap_hint = arrival_hint(stockout_text, eta, gap, as_of)

    stat_safety = nearest_z(settings.service_level) * daily_sales_stddev * math.sqrt(settings.lead_time_days)
    days_safety = avg_daily_sales * settings.safety_stock_days
    safety_stock = int(math.ceil(max(stat_safety, days_safety)))
    reorder_point = int(math.ceil(avg_daily_sales * settings.lead_time_days + safety_stock))
    target_inventory = avg_daily_sales * (settings.lead_time_days + settings.target_cover_days) + safety_stock
    recommended = round_order(target_inventory - position, settings.min_order_qty, settings.case_pack)
    short_cover = on_hand_cover is not None and on_hand_cover <= settings.lead_time_days

    if avg_daily_sales > 0 and item.fulfillable <= 0 and inbound == 0:
        status = "OUT_OF_STOCK"
        reason = "近30天有销量，当前可售为0且无有效在途。"
        action = "立即下单或发货补货。"
    elif avg_daily_sales > 0 and item.fulfillable <= 0 and inbound > 0 and recommended == 0:
        status = "REPLENISHED_OOS"
        reason = f"当前可售为0，已有有效在途 {inbound} 件，可覆盖 {position_cover:.1f} 天，已达到补货目标。"
        action = "无需再补，跟进接收上架。" + gap_hint
    elif avg_daily_sales > 0 and inbound > 0 and recommended > 0 and (short_cover or position <= reorder_point):
        status = "PARTIAL_REORDER"
        if position > reorder_point:
            reason = (
                f"可售和在途共 {position:,} 件，可覆盖 {position_cover:.1f} 天。"
                f"目标为 {settings.lead_time_days + settings.target_cover_days} 天用量加 {safety_stock:,} 件安全库存，"
                f"按起订量 {settings.min_order_qty} 与装箱数 {settings.case_pack} 取整后仍需 {recommended:,} 件。"
            )
            action = f"近期已补过货，可随下一批追加 {recommended:,} 件。" + gap_hint
        else:
            reason = f"已有在途 {inbound:,} 件，总库存位 {position:,} 仍未超过补货点 {reorder_point:,}。"
            action = f"尽快追补 {recommended:,} 件。" + gap_hint
    elif avg_daily_sales > 0 and item.fulfillable > 0 and short_cover and inbound == 0:
        status = "CRITICAL"
        reason = f"当前无有效在途，可售仅覆盖 {on_hand_cover:.1f} 天，头程周期为 {settings.lead_time_days} 天。"
        action = "立即下单或发货，并评估加急头程。"
    elif avg_daily_sales > 0 and position <= reorder_point:
        status = "REORDER"
        reason = f"可售与有效在途合计 {position:,} 件，已触及补货点 {reorder_point:,}。"
        action = f"按建议量 {recommended:,} 件安排备货。"
    elif avg_daily_sales > 0 and inbound > 0 and short_cover and recommended == 0:
        status = "REPLENISHED"
        reason = (
            f"可售库存能维持 {on_hand_cover:.1f} 天。计入在途 {inbound:,} 件后，"
            f"合计可覆盖 {position_cover:.1f} 天，已达目标。"
        )
        action = "已补货在途，暂无需新下单。" + gap_hint
    elif avg_daily_sales == 0 and position > 0:
        status = "DEAD_STOCK"
        reason = "近30天无销量，但仍有库存。"
        action = "检查 Listing 状态、价格和广告；制定清仓、移除或促销计划。"
    elif avg_daily_sales > 0 and position_cover is not None and position_cover >= settings.overstock_days:
        status = "OVERSTOCK"
        reason = f"可售与在途合计约覆盖 {position_cover:.0f} 天，超过 {settings.overstock_days} 天积压阈值。"
        action = (
            f"按现行目标建议 {recommended:,} 件，请先复核目标库位与备货节奏。"
            if recommended
            else "暂停补货，检查价格与促销，分阶段降低库存。"
        )
    else:
        status = "HEALTHY"
        reason = (
            f"有效库存位 {position:,} 件，高于补货点 {reorder_point:,}。"
            if avg_daily_sales > 0
            else "近30天无销量，当前无可售与有效在途。"
        )
        action = (
            f"可在常规补货周期按目标安排 {recommended:,} 件。"
            if recommended
            else "维持当前节奏，按日监控销量与在途变化。"
        )
        if inbound > 0:
            action += gap_hint

    overdue = bool(status in URGENT_STATUSES and reorder_date_text and reorder_date_text < as_of.isoformat())
    return Diagnosis(
        **base,
        status=status,
        status_zh=STATUS_ZH[status],
        on_hand_cover_days=None if on_hand_cover is None else round(on_hand_cover, 1),
        position_cover_days=None if position_cover is None else round(position_cover, 1),
        safety_stock=safety_stock,
        reorder_point=reorder_point,
        projected_stockout_date=stockout_text,
        latest_reorder_date=reorder_date_text,
        recommended_order_qty=recommended,
        reason=reason,
        action=action,
        overdue=overdue,
        **ship,
    )


def load_settings(path: Path | None) -> tuple[ReplenishmentSettings, dict[str, ReplenishmentSettings]]:
    default = ReplenishmentSettings()
    overrides: dict[str, ReplenishmentSettings] = {}
    if path is None or not path.is_file():
        return default, overrides
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            sku = str(row.get("seller_sku") or "").strip()
            if not sku:
                continue
            cfg = ReplenishmentSettings(
                lead_time_days=as_int(row.get("lead_time_days"), 45),
                target_cover_days=as_int(row.get("target_cover_days"), 60),
                safety_stock_days=as_int(row.get("safety_stock_days"), 7),
                service_level=as_float(row.get("service_level"), 0.95),
                min_order_qty=max(1, as_int(row.get("min_order_qty"), 1)),
                case_pack=max(1, as_int(row.get("case_pack"), 1)),
                overstock_days=as_int(row.get("overstock_days"), 180),
                recent_shipment_grace_days=as_int(row.get("recent_shipment_grace_days"), 21),
            )
            if sku == "*":
                default = cfg
            else:
                overrides[sku] = cfg
    return default, overrides


def load_dispatch_csv(path: Path | None) -> dict[str, list[tuple[date, int]]]:
    events: dict[str, list[tuple[date, int]]] = defaultdict(list)
    if path is None or not path.is_file():
        return events
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            sku = str(row.get("seller_sku") or "").strip()
            raw_date = str(row.get("ship_date") or "").strip()
            qty = as_int(row.get("quantity"))
            if not sku or not raw_date or qty <= 0:
                continue
            try:
                events[sku].append((date.fromisoformat(raw_date[:10]), qty))
            except ValueError:
                continue
    return events


def parse_planning_tsv(path: Path) -> dict[str, AgeMetrics]:
    """Parse GET_FBA_INVENTORY_PLANNING_DATA TSV into a lookup keyed by lower SKU."""
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    reader = csv.DictReader(text.splitlines(), delimiter="\t")
    by_sku: dict[str, AgeMetrics] = {}
    for raw in reader:
        sku = str(raw.get("sku") or "").strip()
        if not sku:
            continue
        report_date = str(raw.get("snapshot-date") or "").strip()[:10]
        snapshot_date = str(raw.get("Inventory age snapshot date") or "").strip()[:10] or report_date
        has_data = 1 if any(str(raw.get(col) or "").strip() for col in CORE_AGE_COLUMNS) else 0
        age_0_90 = as_int(raw.get("inv-age-0-to-90-days"))
        splits = [str(raw.get(f"inv-age-{b}-days") or "").strip() for b in ("0-to-30", "31-to-60", "61-to-90")]
        older_bands = ["91-to-180", "181-to-270", "271-to-365"]
        older_bands += ["366-to-455", "456-plus"] if "inv-age-366-to-455-days" in raw else ["365-plus"]
        complete = all(
            str(raw.get(f"inv-age-{b}-days") or "").strip().isdecimal()
            for b in ["0-to-90", *older_bands]
        )
        age_61_90 = (
            int(splits[2])
            if complete and all(x.isdecimal() for x in splits) and sum(map(int, splits)) == age_0_90
            else None
        )
        if "inv-age-366-to-455-days" in raw or "inv-age-456-plus-days" in raw:
            age_365_plus = as_int(raw.get("inv-age-366-to-455-days")) + as_int(raw.get("inv-age-456-plus-days"))
        else:
            age_365_plus = as_int(raw.get("inv-age-365-plus-days"))
        estimated_ais = sum(as_float(v) for k, v in raw.items() if k and k.startswith("estimated-ais-"))
        raw_excess = str(raw.get("estimated-excess-quantity") or "").strip()
        raw_st = str(raw.get("sell-through") or "").strip()
        try:
            sell_through = float(raw_st)
            if not (0 <= sell_through < float("inf")):
                sell_through = None
        except ValueError:
            sell_through = None
        ship_qty_raw = str(raw.get("Recommended ship-in quantity") or "").strip()
        shipped_raw = str(raw.get("units-shipped-t90") or "").strip()
        ship_date_raw = str(raw.get("Recommended ship-in date") or "").strip()[:10]
        storage_type = str(raw.get("storage-type") or "").strip()
        vol_cuft = parse_volume_cuft(raw.get("item-volume"), raw.get("volume-unit-measurement"))
        rates = unit_storage_rates(storage_type)
        by_sku[sku.casefold()] = AgeMetrics(
            snapshot_date=snapshot_date,
            report_date=report_date,
            has_data=has_data,
            age_0_90=age_0_90,
            age_61_90=age_61_90,
            age_91_180=as_int(raw.get("inv-age-91-to-180-days")),
            age_181_270=as_int(raw.get("inv-age-181-to-270-days")),
            age_271_365=as_int(raw.get("inv-age-271-to-365-days")),
            age_365_plus=age_365_plus,
            estimated_ais_usd=round(estimated_ais, 2),
            estimated_storage_cost_next_month=round(as_float(raw.get("estimated-storage-cost-next-month")), 2),
            estimated_excess_qty=as_int(raw_excess),
            item_volume_cuft=round(vol_cuft, 4),
            storage_type=storage_type,
            unit_storage_offpeak_usd=round(vol_cuft * rates[0], 4) if (vol_cuft > 0 and rates) else 0.0,
            unit_storage_peak_usd=round(vol_cuft * rates[1], 4) if (vol_cuft > 0 and rates) else 0.0,
            fba_health_status=str(raw.get("fba-inventory-level-health-status") or "").strip(),
            fba_sell_through=sell_through,
            fba_reported_excess=int(raw_excess) if raw_excess.isdecimal() else None,
            fba_ship_in_qty=int(ship_qty_raw) if ship_qty_raw.isdecimal() else None,
            fba_ship_in_date=ship_date_raw if len(ship_date_raw) == 10 else "",
            fba_shipped_90d=int(shipped_raw) if shipped_raw.isdecimal() else None,
        )
    return by_sku


def _gen_history(current: int, avg_daily: float, pattern: list[int]) -> str:
    """Create a synthetic 30-day fulfillable stock series ending at `current`."""
    vals = []
    stock = current
    for offset in range(29, -1, -1):
        vals.append(max(0, int(round(stock))))
        delta = pattern[offset % len(pattern)] if avg_daily > 0 else 0
        stock += delta
        if offset in (10, 22) and current > 40:
            stock = max(current, stock - int(avg_daily * 18))
    vals.reverse()
    vals[-1] = current
    return ",".join(str(v) for v in vals)


def build_demo_dataset(as_of: date | None = None) -> dict:
    """100% synthetic demo dataset covering all 11 replenishment statuses."""
    today = as_of or date(2026, 12, 24)
    start_day = today - timedelta(days=30)
    end_day = today - timedelta(days=1)
    age_date = (today - timedelta(days=2)).isoformat()

    def s_series(pattern: list[int]) -> list[int]:
        return (pattern * 5)[:30]

    specs = [
        # (item, sales_list, settings_override, dispatch_offsets, age, supply)
        (
            InventoryItem("DEMO-LAMP-01-BLK", "B00DEMO001", "X00DEMO001", "Portable Camp Lantern - Matte Black", 0, 2, 0, 0, 0, 0, "CL-100（户外灯）", "main", "黑色"),
            s_series([2, 3, 2, 4, 3, 2]),
            ReplenishmentSettings(40, 60, 10, 0.95, 50, 10, 180, 21),
            [],
            AgeMetrics(age_date, age_date, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0.28, "Standard", 0.218, 0.672, "Out of stock", 3.42, 0, 280, (today - timedelta(days=3)).isoformat(), 310),
            (180, "主仓 120 · 备仓 60", 200, (today + timedelta(days=18)).isoformat()),
        ),
        (
            InventoryItem("DEMO-LAMP-01-OLV", "B00DEMO002", "X00DEMO002", "Portable Camp Lantern - Olive Green", 38, 9, 0, 0, 0, 1, "CL-100（户外灯）", "main", "棕色"),
            s_series([3, 4, 2, 3, 5, 3]),
            ReplenishmentSettings(40, 60, 10, 0.95, 50, 10, 180, 21),
            [],
            AgeMetrics(age_date, age_date, 1, 38, 6, 0, 0, 0, 0, 0, 25.54, 0, 0.28, "Standard", 0.218, 0.672, "Low stock", 2.95, 0, 260, (today + timedelta(days=4)).isoformat(), 280),
            (90, "主仓 90", 300, (today + timedelta(days=24)).isoformat()),
        ),
        (
            InventoryItem("DEMO-MUG-02-NVY", "B00DEMO003", "X00DEMO003", "Insulated Travel Mug - Navy", 46, 11, 0, 60, 0, 0, "TM-200（保温杯）", "main", "海军蓝"),
            s_series([4, 5, 3, 4, 6, 4]),
            ReplenishmentSettings(45, 60, 7, 0.95, 50, 20, 180, 21),
            [(today - timedelta(days=25), 60)],
            AgeMetrics(age_date, age_date, 1, 46, 8, 0, 0, 0, 0, 0, 17.66, 0, 0.16, "Standard", 0.125, 0.384, "Low stock", 2.60, 0, 240, (today + timedelta(days=7)).isoformat(), 360),
            (160, "主仓 100 · 备仓 60", 400, (today + timedelta(days=20)).isoformat()),
        ),
        (
            InventoryItem("DEMO-LAMP-01-WHT", "B00DEMO004", "X00DEMO004", "Portable Camp Lantern - Chalk White", 110, 15, 0, 80, 40, 0, "CL-100（户外灯）", "main", "白色"),
            s_series([3, 3, 2, 4, 3, 2]),
            ReplenishmentSettings(45, 60, 7, 0.95, 50, 10, 180, 21),
            [(today - timedelta(days=6), 160)],
            AgeMetrics(age_date, age_date, 1, 102, 12, 8, 0, 0, 0, 0, 73.92, 0, 0.28, "Standard", 0.218, 0.672, "Healthy", 1.85, 0, 0, "", 240),
            (220, "主仓 140 · 备仓 80", 0, ""),
        ),
        (
            InventoryItem("DEMO-PACK-03-BLK", "B00DEMO005", "X00DEMO005", "Modular Organizer Bag - Black", 132, 14, 0, 0, 0, 0, "MO-300（收纳包）", "main", "黑色"),
            s_series([2, 3, 3, 2, 4, 3]),
            ReplenishmentSettings(45, 60, 7, 0.95, 40, 10, 180, 21),
            [],
            AgeMetrics(age_date, age_date, 1, 120, 18, 12, 0, 0, 0, 0, 148.90, 0, 0.47, "Standard", 0.367, 1.128, "Healthy", 1.38, 0, 100, (today + timedelta(days=14)).isoformat(), 230),
            (150, "主仓 150", 120, (today + timedelta(days=32)).isoformat()),
        ),
        (
            InventoryItem("DEMO-STAND-04-BLK", "B00DEMO006", "X00DEMO006", "Foldable Gear Stand - Black", 0, 4, 0, 180, 0, 0, "GS-400（支架）", "main", "黑色"),
            s_series([1, 2, 1, 1, 2, 1]),
            ReplenishmentSettings(45, 60, 7, 0.95, 20, 10, 180, 21),
            [(today - timedelta(days=18), 180)],
            AgeMetrics(age_date, age_date, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1.25, "Oversize", 0.700, 1.750, "Out of stock", 2.15, 0, 120, today.isoformat(), 125),
            (60, "主仓 60", 0, ""),
        ),
        (
            InventoryItem("DEMO-MUG-02-BLK", "B00DEMO007", "X00DEMO007", "Insulated Travel Mug - Obsidian", 85, 18, 40, 240, 60, 0, "TM-200（保温杯）", "main", "黑色"),
            s_series([3, 3, 2, 4, 3, 2]),
            ReplenishmentSettings(45, 60, 7, 0.95, 50, 20, 180, 21),
            [(today - timedelta(days=20), 240), (today - timedelta(days=4), 100)],
            AgeMetrics(age_date, age_date, 1, 80, 5, 5, 0, 0, 0, 0, 32.64, 0, 0.16, "Standard", 0.125, 0.384, "Low stock", 2.02, 0, 0, "", 255),
            (310, "主仓 200 · 备仓 110", 0, ""),
        ),
        (
            InventoryItem("DEMO-MUG-02-BLU", "B00DEMO008", "X00DEMO008", "Insulated Travel Mug - Glacier Blue", 240, 12, 0, 100, 0, 0, "TM-200（保温杯）", "main", "蓝色"),
            s_series([2, 3, 2, 3, 2, 2]),
            ReplenishmentSettings(45, 60, 7, 0.95, 50, 20, 180, 21),
            [(today - timedelta(days=14), 100)],
            AgeMetrics(age_date, age_date, 1, 220, 24, 20, 0, 0, 0, 0, 92.16, 0, 0.16, "Standard", 0.125, 0.384, "Healthy", 1.48, 0, 0, "", 198),
            (280, "主仓 280", 0, ""),
        ),
        (
            InventoryItem("DEMO-PACK-03-GRY", "B00DEMO009", "X00DEMO009", "Modular Organizer Bag - Slate Grey", 315, 22, 0, 0, 0, 2, "MO-300（收纳包）", "main", "灰色"),
            s_series([2, 2, 3, 2, 2, 1]),
            ReplenishmentSettings(45, 60, 7, 0.95, 40, 10, 180, 21),
            [],
            AgeMetrics(age_date, age_date, 1, 280, 35, 35, 0, 0, 0, 0, 355.32, 0, 0.47, "Standard", 0.367, 1.128, "Healthy", 1.12, 0, 0, "", 186),
            (190, "主仓 190", 0, ""),
        ),
        (
            InventoryItem("DEMO-ACC-05-BLK", "B00DEMO010", "X00DEMO010", "Braided USB-C Cable 2m - Black", 480, 20, 0, 120, 0, 0, "CB-500（配件）", "accessory", "黑色"),
            s_series([3, 4, 3, 5, 4, 3]),
            ReplenishmentSettings(35, 50, 7, 0.95, 100, 50, 180, 14),
            [(today - timedelta(days=10), 120)],
            AgeMetrics(age_date, age_date, 1, 450, 42, 30, 0, 0, 0, 0, 69.12, 0, 0.06, "Standard", 0.047, 0.144, "Healthy", 1.94, 0, 0, "", 328),
            (600, "主仓 400 · 备仓 200", 0, ""),
        ),
        (
            InventoryItem("DEMO-ACC-05-RED", "B00DEMO011", "X00DEMO011", "Braided USB-C Cable 2m - Crimson", 360, 8, 0, 0, 0, 0, "CB-500（配件）", "accessory", "红色"),
            s_series([2, 2, 1, 3, 2, 2]),
            ReplenishmentSettings(35, 50, 7, 0.95, 100, 50, 180, 14),
            [],
            AgeMetrics(age_date, age_date, 1, 320, 30, 40, 0, 0, 0, 0, 51.84, 0, 0.06, "Standard", 0.047, 0.144, "Healthy", 0.96, 0, 0, "", 142),
            (250, "主仓 250", 0, ""),
        ),
        (
            InventoryItem("DEMO-STAND-04-SLV", "B00DEMO012", "X00DEMO012", "Foldable Gear Stand - Silver", 280, 5, 0, 0, 0, 3, "GS-400（支架）", "main", "灰色"),
            s_series([1, 0, 1, 1, 0, 1]),
            ReplenishmentSettings(45, 60, 7, 0.95, 20, 10, 180, 21),
            [],
            AgeMetrics(age_date, age_date, 1, 80, 30, 95, 78, 27, 0, 36.80, 490.00, 165, 1.25, "Oversize", 0.700, 1.750, "Excess", 0.34, 165, 0, "", 48),
            (40, "备仓 40", 0, ""),
        ),
        (
            InventoryItem("DEMO-ACC-06-BLU", "B00DEMO013", "X00DEMO013", "Silicone Bottle Sleeve - Deep Blue", 520, 6, 0, 0, 0, 0, "BS-600（配件）", "accessory", "深蓝"),
            s_series([1, 1, 0, 2, 1, 1]),
            ReplenishmentSettings(35, 50, 7, 0.90, 50, 25, 180, 14),
            [],
            AgeMetrics(age_date, age_date, 1, 210, 70, 180, 130, 0, 0, 0, 149.76, 310, 0.12, "Standard", 0.094, 0.288, "Excess", 0.41, 310, 0, "", 62),
            (0, "", 0, ""),
        ),
        (
            InventoryItem("DEMO-PACK-03-OLD", "B00DEMO014", "X00DEMO014", "Modular Organizer Bag - V1 Edition", 145, 2, 0, 0, 0, 4, "MO-300（收纳包）", "main", "白色"),
            [0] * 30,
            ReplenishmentSettings(45, 60, 7, 0.95, 40, 10, 180, 21),
            [],
            AgeMetrics(age_date, age_date, 1, 0, 0, 20, 45, 52, 28, 128.45, 163.56, 145, 0.47, "Standard", 0.367, 1.128, "Excess", 0.04, 145, 0, "", 6),
            (0, "", 0, ""),
        ),
        (
            InventoryItem("DEMO-ACC-07-CLR", "B00DEMO015", "X00DEMO015", "Adhesive Cable Clips 12pk", 82, 0, 0, 0, 0, 0, "CC-700（配件）", "accessory", "白色"),
            [0] * 30,
            ReplenishmentSettings(30, 45, 7, 0.90, 50, 25, 180, 14),
            [],
            AgeMetrics(age_date, age_date, 1, 18, 10, 34, 30, 0, 0, 0, 19.68, 82, 0.10, "Standard", 0.078, 0.240, "Excess", 0.00, 82, 0, "", 0),
            (0, "", 0, ""),
        ),
        (
            InventoryItem("DEMO-LAMP-01-RED", "B00DEMO016", "X00DEMO016", "Portable Camp Lantern - Ember Red", 215, 7, 0, 60, 0, 0, "CL-100（户外灯）", "main", "红色"),
            s_series([2, 2, 2, 3, 2, 1]),
            ReplenishmentSettings(45, 60, 7, 0.95, 50, 10, 180, 21),
            [(today - timedelta(days=12), 60)],
            AgeMetrics(age_date, age_date, 1, 215, 15, 0, 0, 0, 0, 0, 144.48, 0, 0.28, "Standard", 0.218, 0.672, "Healthy", 1.52, 0, 0, "", 165),
            (110, "主仓 110", 0, ""),
        ),
        # Inactive zero-stock archived items
        (
            InventoryItem("DEMO-OLD-00-BLK", "B00DEMO017", "X00DEMO017", "Discontinued Lantern Mount", 0, 0, 0, 0, 0, 0, "LM-000（已停售）", "accessory", "黑色"),
            [0] * 30,
            ReplenishmentSettings(45, 60, 7, 0.95, 1, 1, 180, 21),
            [],
            AgeMetrics(),
            (0, "", 0, ""),
        ),
        (
            InventoryItem("DEMO-OLD-00-GRY", "B00DEMO018", "X00DEMO018", "Legacy Travel Pouch", 0, 0, 0, 0, 0, 0, "TP-000（已停售）", "accessory", "灰色"),
            [0] * 30,
            ReplenishmentSettings(45, 60, 7, 0.95, 1, 1, 180, 21),
            [],
            AgeMetrics(),
            (0, "", 0, ""),
        ),
        # Grade & Resell (isolated from factory replenishment)
        (
            InventoryItem("AMZN.GR.DEMO-LAMP-01-BLK-VG", "B00DEMO001", "X00RESALE01", "Portable Camp Lantern - Matte Black (Used - Very Good)", 4, 1, 0, 0, 0, 1, "CL-100", "main", ""),
            [0] * 30,
            ReplenishmentSettings(),
            [],
            AgeMetrics(),
            (0, "", 0, ""),
        ),
        (
            InventoryItem("AMZN.GR.DEMO-MUG-02-NVY-GD", "B00DEMO003", "X00RESALE02", "Insulated Travel Mug - Navy (Used - Good)", 2, 0, 0, 0, 0, 0, "TM-200", "main", ""),
            [0] * 30,
            ReplenishmentSettings(),
            [],
            AgeMetrics(),
            (0, "", 0, ""),
        ),
        (
            InventoryItem("AMZN.GR.DEMO-OLD-00-BLK-AC", "B00DEMO017", "X00RESALE03", "Discontinued Lantern Mount (Used - Acceptable)", 0, 0, 0, 0, 0, 0, "LM-000", "accessory", ""),
            [0] * 30,
            ReplenishmentSettings(),
            [],
            AgeMetrics(),
            (0, "", 0, ""),
        ),
    ]

    diagnoses: list[Diagnosis] = []
    for item, sales_list, cfg, events, age, supply in specs:
        mean = statistics.fmean(sales_list) if sales_list else 0.0
        stddev = statistics.pstdev(sales_list) if len(sales_list) > 1 else 0.0
        history = _gen_history(item.fulfillable, mean, sales_list) if not is_grade_and_resell(item.seller_sku) else ""
        dom_stock, dom_break, fac_pending, fac_due = supply
        diagnoses.append(
            diagnose_item(
                item,
                sales_30d=sum(sales_list),
                avg_daily_sales=mean,
                daily_sales_stddev=stddev,
                settings=cfg,
                as_of=today,
                dispatch_events=events,
                age=age,
                domestic_stock=dom_stock,
                domestic_breakdown=dom_break,
                factory_pending=fac_pending,
                factory_due_date=fac_due,
                daily_fulfillable_30d=history,
            )
        )

    diagnoses.sort(
        key=lambda row: (
            SEVERITY[row.status],
            row.position_cover_days if row.position_cover_days is not None else 10**9,
            row.seller_sku,
        )
    )

    batches = [
        {
            "ship_date": (today - timedelta(days=4)).isoformat(),
            "total_qty": 100,
            "eta_range": (today + timedelta(days=41)).isoformat(),
            "lines": [
                {"code": "DEMO-MUG-02-BLK", "qty": 100, "eta": (today + timedelta(days=41)).isoformat(), "note": "SP-API 在途 340 件"},
            ],
        },
        {
            "ship_date": (today - timedelta(days=6)).isoformat(),
            "total_qty": 160,
            "eta_range": (today + timedelta(days=39)).isoformat(),
            "lines": [
                {"code": "DEMO-LAMP-01-WHT", "qty": 160, "eta": (today + timedelta(days=39)).isoformat(), "note": "SP-API 在途 120 件 · 总表新发 +40"},
            ],
        },
        {
            "ship_date": (today - timedelta(days=12)).isoformat(),
            "total_qty": 180,
            "eta_range": f"{(today + timedelta(days=23)).isoformat()} 至 {(today + timedelta(days=33)).isoformat()}",
            "lines": [
                {"code": "DEMO-ACC-05-BLK", "qty": 120, "eta": (today + timedelta(days=23)).isoformat(), "note": "SP-API 在途 120 件"},
                {"code": "DEMO-LAMP-01-RED", "qty": 60, "eta": (today + timedelta(days=33)).isoformat(), "note": "SP-API 在途 60 件"},
            ],
        },
        {
            "ship_date": (today - timedelta(days=18)).isoformat(),
            "total_qty": 180,
            "eta_range": (today + timedelta(days=27)).isoformat(),
            "lines": [
                {"code": "DEMO-STAND-04-BLK", "qty": 180, "eta": (today + timedelta(days=27)).isoformat(), "note": "SP-API 在途 180 件"},
            ],
        },
    ]

    return {
        "meta": {
            "title": "亚马逊库存与补货诊断（脱敏演示版）",
            "is_demo": True,
            "as_of": today.isoformat(),
            "collected_at": f"{today.isoformat()}T09:30",
            "sales_window_start": start_day.isoformat(),
            "sales_window_end": end_day.isoformat(),
            "age_snapshot_date": age_date,
            "source": (
                f"脱敏示例数据（Demo） · 库存采集 {today.isoformat()}T09:30 · "
                f"销量窗口 {start_day.isoformat()} — {end_day.isoformat()} · 库龄快照 {age_date}"
            ),
        },
        "rows": [asdict(r) for r in diagnoses],
        "dispatch_batches": batches,
    }


def run_from_csv(
    input_csv: Path,
    *,
    settings_csv: Path | None = None,
    dispatch_csv: Path | None = None,
    as_of: date,
) -> dict:
    default_cfg, overrides = load_settings(settings_csv)
    dispatch_map = load_dispatch_csv(dispatch_csv)
    diagnoses: list[Diagnosis] = []
    with input_csv.open("r", encoding="utf-8-sig", newline="") as handle:
        for raw in csv.DictReader(handle):
            sku = str(raw.get("seller_sku") or "").strip()
            if not sku:
                continue
            item = InventoryItem(
                seller_sku=sku,
                asin=str(raw.get("asin") or "").strip(),
                fn_sku=str(raw.get("fn_sku") or "").strip(),
                product_name=str(raw.get("product_name") or "").strip(),
                fulfillable=as_int(raw.get("fulfillable")),
                reserved=as_int(raw.get("reserved")),
                inbound_working=as_int(raw.get("inbound_working")),
                inbound_shipped=as_int(raw.get("inbound_shipped")),
                inbound_receiving=as_int(raw.get("inbound_receiving")),
                unfulfillable=as_int(raw.get("unfulfillable")),
                model=str(raw.get("model") or sku).strip(),
                category=str(raw.get("category") or "main").strip(),
                color=str(raw.get("color") or "").strip(),
            )
            daily_raw = str(raw.get("daily_sales_30d") or "").strip()
            if daily_raw:
                series = [as_int(x) for x in daily_raw.split(",") if x.strip() != ""]
                sales_30d = sum(series)
                mean = statistics.fmean(series) if series else 0.0
                stddev = statistics.pstdev(series) if len(series) > 1 else 0.0
            else:
                sales_30d = as_int(raw.get("sales_30d"))
                mean = as_float(raw.get("avg_daily_sales"), sales_30d / 30.0 if sales_30d else 0.0)
                stddev = as_float(raw.get("daily_sales_stddev"), 0.0)

            base_cfg = overrides.get(sku, default_cfg)
            cfg = ReplenishmentSettings(
                lead_time_days=as_int(raw.get("lead_time_days"), base_cfg.lead_time_days),
                target_cover_days=as_int(raw.get("target_cover_days"), base_cfg.target_cover_days),
                safety_stock_days=as_int(raw.get("safety_stock_days"), base_cfg.safety_stock_days),
                service_level=as_float(raw.get("service_level"), base_cfg.service_level),
                min_order_qty=max(1, as_int(raw.get("min_order_qty"), base_cfg.min_order_qty)),
                case_pack=max(1, as_int(raw.get("case_pack"), base_cfg.case_pack)),
                overstock_days=as_int(raw.get("overstock_days"), base_cfg.overstock_days),
                recent_shipment_grace_days=as_int(
                    raw.get("recent_shipment_grace_days"), base_cfg.recent_shipment_grace_days
                ),
            )
            storage_type = str(raw.get("storage_type") or "").strip()
            vol_cuft = as_float(raw.get("item_volume_cuft"))
            rates = unit_storage_rates(storage_type)
            age = AgeMetrics(
                snapshot_date=str(raw.get("age_snapshot_date") or "").strip(),
                report_date=str(raw.get("age_snapshot_date") or "").strip(),
                has_data=as_int(raw.get("age_has_data")),
                age_0_90=as_int(raw.get("age_0_90")),
                age_61_90=as_int(raw.get("age_61_90")) if str(raw.get("age_61_90") or "").strip() else None,
                age_91_180=as_int(raw.get("age_91_180")),
                age_181_270=as_int(raw.get("age_181_270")),
                age_271_365=as_int(raw.get("age_271_365")),
                age_365_plus=as_int(raw.get("age_365_plus")),
                estimated_ais_usd=as_float(raw.get("estimated_ais_usd")),
                estimated_storage_cost_next_month=as_float(raw.get("estimated_storage_cost_next_month")),
                estimated_excess_qty=as_int(raw.get("estimated_excess_qty")),
                item_volume_cuft=vol_cuft,
                storage_type=storage_type,
                unit_storage_offpeak_usd=round(vol_cuft * rates[0], 4) if (vol_cuft > 0 and rates) else 0.0,
                unit_storage_peak_usd=round(vol_cuft * rates[1], 4) if (vol_cuft > 0 and rates) else 0.0,
                fba_health_status=str(raw.get("fba_health_status") or "").strip(),
                fba_sell_through=as_float(raw.get("fba_sell_through")) if str(raw.get("fba_sell_through") or "").strip() else None,
                fba_reported_excess=as_int(raw.get("estimated_excess_qty")) if str(raw.get("estimated_excess_qty") or "").strip() else None,
                fba_ship_in_qty=as_int(raw.get("fba_recommended_ship_in_qty")) if str(raw.get("fba_recommended_ship_in_qty") or "").strip() else None,
                fba_ship_in_date=str(raw.get("fba_recommended_ship_in_date") or "").strip(),
                fba_shipped_90d=as_int(raw.get("fba_shipped_90d")) if str(raw.get("fba_shipped_90d") or "").strip() else None,
            )
            diagnoses.append(
                diagnose_item(
                    item,
                    sales_30d=sales_30d,
                    avg_daily_sales=mean,
                    daily_sales_stddev=stddev,
                    settings=cfg,
                    as_of=as_of,
                    dispatch_events=dispatch_map.get(sku, []),
                    age=age,
                    domestic_stock=as_int(raw.get("domestic_stock")),
                    domestic_breakdown=str(raw.get("domestic_breakdown") or "").strip(),
                    factory_pending=as_int(raw.get("factory_pending")),
                    factory_due_date=str(raw.get("factory_due_date") or "").strip(),
                    daily_fulfillable_30d=str(raw.get("daily_fulfillable_30d") or "").strip(),
                )
            )
    diagnoses.sort(
        key=lambda row: (
            SEVERITY[row.status],
            row.position_cover_days if row.position_cover_days is not None else 10**9,
            row.seller_sku,
        )
    )
    start_day = as_of - timedelta(days=30)
    end_day = as_of - timedelta(days=1)
    return {
        "meta": {
            "title": "亚马逊库存与补货诊断",
            "is_demo": False,
            "as_of": as_of.isoformat(),
            "collected_at": datetime.now().strftime("%Y-%m-%dT%H:%M"),
            "sales_window_start": start_day.isoformat(),
            "sales_window_end": end_day.isoformat(),
            "age_snapshot_date": max((r.age_snapshot_date for r in diagnoses if r.age_snapshot_date), default=""),
            "source": f"本地 CSV 导入（{input_csv.name}） · 销量窗口 {start_day.isoformat()} — {end_day.isoformat()}",
        },
        "rows": [asdict(r) for r in diagnoses],
        "dispatch_batches": _build_dispatch_batches(dispatch_map, diagnoses, as_of, default_cfg.lead_time_days),
    }


def _build_dispatch_batches(
    dispatch_map: dict[str, list[tuple[date, int]]],
    diagnoses: list[Diagnosis],
    as_of: date,
    default_lead_time: int,
    lookback_days: int = 90,
) -> list[dict]:
    by_sku = {r.seller_sku: r for r in diagnoses}
    cutoff = as_of - timedelta(days=lookback_days)
    grouped: dict[date, Counter] = defaultdict(Counter)
    for sku, events in dispatch_map.items():
        for day, qty in events:
            if cutoff <= day <= as_of and qty > 0:
                grouped[day][sku] += qty
    batches = []
    for day, counts in sorted(grouped.items(), reverse=True):
        lines = []
        etas = []
        for sku, qty in sorted(counts.items()):
            row = by_sku.get(sku)
            lt = row.lead_time_days if row else default_lead_time
            eta = day + timedelta(days=lt)
            etas.append(eta)
            note = f"SP-API 在途 {row.inbound:,} 件" if row else "未匹配 SKU"
            lines.append({"code": sku, "qty": qty, "eta": eta.isoformat(), "note": note})
        eta_range = str(min(etas)) if min(etas) == max(etas) else f"{min(etas)} 至 {max(etas)}"
        batches.append({"ship_date": day.isoformat(), "total_qty": sum(counts.values()), "eta_range": eta_range, "lines": lines})
    return batches


def run_sync_sp_api(
    *,
    marketplace: str | None,
    env_path: Path | None,
    settings_csv: Path | None,
    dispatch_csv: Path | None,
    lookback_days: int,
    time_zone: str,
    refresh_age: bool,
    cache_dir: Path,
    max_skus: int = 0,
) -> dict:
    from sp_api_client import (
        fetch_fba_inventory_summaries,
        fetch_inventory_planning_report,
        fetch_sku_daily_sales,
        get_access_token,
        load_config,
    )

    cfg = load_config(marketplace, env_path)
    token = get_access_token(cfg)
    as_of = datetime.now(ZoneInfo(time_zone)).date()
    default_cfg, overrides = load_settings(settings_csv)
    dispatch_map = load_dispatch_csv(dispatch_csv)

    raw_items = fetch_fba_inventory_summaries(cfg, token)
    items: list[InventoryItem] = []
    for raw in raw_items:
        details = raw.get("inventoryDetails") or {}
        reserved = details.get("reservedQuantity") or {}
        unfulfillable = details.get("unfulfillableQuantity") or {}
        sku = str(raw.get("sellerSku") or "").strip()
        if not sku:
            continue
        items.append(
            InventoryItem(
                seller_sku=sku,
                asin=str(raw.get("asin") or "").strip(),
                fn_sku=str(raw.get("fnSku") or "").strip(),
                product_name=str(raw.get("productName") or "").strip(),
                fulfillable=as_int(details.get("fulfillableQuantity")),
                reserved=as_int(reserved.get("totalReservedQuantity")),
                inbound_working=as_int(details.get("inboundWorkingQuantity")),
                inbound_shipped=as_int(details.get("inboundShippedQuantity")),
                inbound_receiving=as_int(details.get("inboundReceivingQuantity")),
                unfulfillable=as_int(unfulfillable.get("totalUnfulfillableQuantity")),
                model=sku,
                category="main",
            )
        )
    if max_skus > 0:
        items = items[:max_skus]

    age_map: dict[str, AgeMetrics] = {}
    age_date = ""
    try:
        tsv_path = fetch_inventory_planning_report(cfg, token, cache_dir / "planning_reports", force=refresh_age)
        age_map = parse_planning_tsv(tsv_path)
        age_date = max((m.snapshot_date for m in age_map.values() if m.snapshot_date), default="")
    except (RuntimeError, OSError) as exc:
        print(f"Warning: planning report skipped ({exc})", flush=True)

    sales_cache_path = cache_dir / f"sales_{cfg['marketplace_id']}_{as_of}_{lookback_days}.json"
    sales_cache_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        cached = json.loads(sales_cache_path.read_text(encoding="utf-8"))
        sales_by_sku = cached.get("sales", {}) if cached.get("time_zone") == time_zone else {}
    except (OSError, ValueError):
        sales_by_sku = {}

    pending = [item for item in items if not is_grade_and_resell(item.seller_sku) and item.seller_sku not in sales_by_sku]
    for idx, item in enumerate(pending, start=1):
        print(f"Fetching daily sales {idx}/{len(pending)}: {item.seller_sku}", flush=True)
        sales_by_sku[item.seller_sku] = fetch_sku_daily_sales(cfg, token, item.seller_sku, lookback_days, time_zone)
        sales_cache_path.write_text(
            json.dumps({"time_zone": time_zone, "sales": sales_by_sku}, ensure_ascii=False),
            encoding="utf-8",
        )
        time.sleep(0.55)

    collected_at = datetime.now().strftime("%Y-%m-%dT%H:%M")
    diagnoses: list[Diagnosis] = []
    for item in items:
        series = sales_by_sku.get(item.seller_sku, [])
        mean = statistics.fmean(series) if series else 0.0
        stddev = statistics.pstdev(series) if len(series) > 1 else 0.0
        diagnoses.append(
            diagnose_item(
                item,
                sales_30d=sum(series),
                avg_daily_sales=mean,
                daily_sales_stddev=stddev,
                settings=overrides.get(item.seller_sku, default_cfg),
                as_of=as_of,
                dispatch_events=dispatch_map.get(item.seller_sku, []),
                age=age_map.get(item.seller_sku.casefold()),
            )
        )
    diagnoses.sort(
        key=lambda row: (
            SEVERITY[row.status],
            row.position_cover_days if row.position_cover_days is not None else 10**9,
            row.seller_sku,
        )
    )
    start_day = as_of - timedelta(days=lookback_days)
    end_day = as_of - timedelta(days=1)
    age_note = f" · 库龄快照 {age_date}" if age_date else ""
    return {
        "meta": {
            "title": "亚马逊库存与补货诊断",
            "is_demo": False,
            "as_of": as_of.isoformat(),
            "collected_at": collected_at,
            "sales_window_start": start_day.isoformat(),
            "sales_window_end": end_day.isoformat(),
            "age_snapshot_date": age_date,
            "source": (
                f"Amazon SP-API ({cfg['marketplace_code']}) · 库存采集 {collected_at} · "
                f"销量窗口 {start_day.isoformat()} — {end_day.isoformat()}{age_note}"
            ),
        },
        "rows": [asdict(r) for r in diagnoses],
        "dispatch_batches": _build_dispatch_batches(dispatch_map, diagnoses, as_of, default_cfg.lead_time_days),
    }


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8-sig")
        return
    ordered = sorted(rows, key=lambda r: is_grade_and_resell(str(r.get("seller_sku", ""))))
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(ordered[0].keys()))
        writer.writeheader()
        writer.writerows(ordered)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_demo = sub.add_parser("demo", help="Generate desensitized demo JSON/CSV")
    p_demo.add_argument("--as-of", help="Override snapshot date (YYYY-MM-DD)")
    p_demo.add_argument("--out-dir", type=Path, default=Path("output"))
    p_demo.add_argument("--html", type=Path, help="Also build standalone HTML to this path")

    p_csv = sub.add_parser("csv", help="Run replenishment diagnostics from a local CSV")
    p_csv.add_argument("--input", type=Path, required=True)
    p_csv.add_argument("--settings", type=Path)
    p_csv.add_argument("--dispatch", type=Path)
    p_csv.add_argument("--as-of", help="Snapshot date (YYYY-MM-DD, defaults to today)")
    p_csv.add_argument("--out-dir", type=Path, default=Path("output"))
    p_csv.add_argument("--html", type=Path, help="Also build standalone HTML to this path")

    p_sync = sub.add_parser("sync", help="Fetch read-only Amazon SP-API data and diagnose")
    p_sync.add_argument("--marketplace", help="Marketplace code, e.g. US, UK, DE, JP")
    p_sync.add_argument("--env", type=Path)
    p_sync.add_argument("--settings", type=Path)
    p_sync.add_argument("--dispatch", type=Path)
    p_sync.add_argument("--lookback-days", type=int, default=30)
    p_sync.add_argument("--time-zone", default="America/Los_Angeles")
    p_sync.add_argument("--refresh-age", action="store_true")
    p_sync.add_argument("--max-skus", type=int, default=0)
    p_sync.add_argument("--cache-dir", type=Path, default=Path("data/runtime"))
    p_sync.add_argument("--out-dir", type=Path, default=Path("output"))
    p_sync.add_argument("--html", type=Path, help="Also build standalone HTML to this path")

    args = parser.parse_args()
    if args.command == "demo":
        as_of = date.fromisoformat(args.as_of) if args.as_of else None
        bundle = build_demo_dataset(as_of)
    elif args.command == "csv":
        as_of = date.fromisoformat(args.as_of) if args.as_of else date.today()
        bundle = run_from_csv(args.input, settings_csv=args.settings, dispatch_csv=args.dispatch, as_of=as_of)
    else:
        bundle = run_sync_sp_api(
            marketplace=args.marketplace,
            env_path=args.env,
            settings_csv=args.settings,
            dispatch_csv=args.dispatch,
            lookback_days=args.lookback_days,
            time_zone=args.time_zone,
            refresh_age=args.refresh_age,
            cache_dir=args.cache_dir,
            max_skus=args.max_skus,
        )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.out_dir / "replenishment_latest.json"
    csv_path = args.out_dir / "replenishment_latest.csv"
    json_path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    write_csv(csv_path, bundle["rows"])
    print(f"JSON: {json_path}")
    print(f"CSV:  {csv_path}")

    if args.html:
        from build_dashboard import build_html

        build_html(bundle, args.html)
        print(f"HTML: {args.html}")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
