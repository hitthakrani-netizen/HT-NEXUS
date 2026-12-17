"""Tredye-inspired F&O market pulse built only from verified Dhan NSE_EQ quotes.

This is contextual breadth/liquidity information, never a stock-signal gate.
Turnover and depth values are explicitly labelled as proxies, not institutional
flows or proof of executed orders.
"""
from __future__ import annotations

from math import isfinite
from statistics import median


def _number(value, default=0.0):
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return float(default)
    return result if isfinite(result) else float(default)


def _depth_totals(depth):
    if not isinstance(depth, dict):
        return 0, 0
    totals = []
    for key in ("buy", "sell"):
        levels = depth.get(key)
        if isinstance(levels, dict):
            levels = [levels]
        if not isinstance(levels, list):
            levels = []
        qty = 0
        for level in levels[:5]:
            if isinstance(level, dict):
                qty += max(0, int(_number(level.get("quantity"), 0)))
        totals.append(qty)
    return totals[0], totals[1]


def build_market_pulse(live_quotes: dict, universe: list[dict]) -> dict:
    """Summarise breadth, movers, sector strength and visible depth safely."""
    if not isinstance(live_quotes, dict):
        live_quotes = {}
    rows = []
    for item in universe or []:
        if not isinstance(item, dict):
            continue
        symbol = str(item.get("symbol", "")).strip().upper()
        scan_key = str(item.get("scan_key") or symbol)
        quote = live_quotes.get(scan_key)
        if not symbol or not isinstance(quote, dict):
            continue
        ltp = _number(quote.get("last_price"))
        change = _number(quote.get("net_change_pct"))
        volume = max(0, int(_number(quote.get("volume"))))
        if ltp <= 0:
            continue
        bid_qty, ask_qty = _depth_totals(quote.get("depth"))
        turnover = ltp * volume
        rows.append({
            "Stock": symbol,
            "Exchange": item.get("exchange", "NSE"),
            "LTP": round(ltp, 2),
            "Change %": round(change, 2),
            "Volume": volume,
            "Sector": str(item.get("sector") or "UNKNOWN").upper(),
            "Turnover Proxy (₹)": round(turnover, 2),
            "Bid Qty (5L)": bid_qty,
            "Ask Qty (5L)": ask_qty,
        })

    if not rows:
        return {
            "status": "UNAVAILABLE",
            "reason": "No valid Dhan NSE_EQ/BSE_EQ quotes were available for the F&O universe.",
            "stocks_covered": 0,
            "expected_stocks": len(universe or []),
        }

    changes = [row["Change %"] for row in rows]
    advances = sum(value > 0.05 for value in changes)
    declines = sum(value < -0.05 for value in changes)
    unchanged = len(rows) - advances - declines
    median_change = median(changes)
    breadth_pct = advances / len(rows) * 100.0
    for row in rows:
        row["Relative Strength vs F&O Median %"] = round(row["Change %"] - median_change, 2)

    up_turnover = sum(row["Turnover Proxy (₹)"] for row in rows if row["Change %"] > 0.05)
    down_turnover = sum(row["Turnover Proxy (₹)"] for row in rows if row["Change %"] < -0.05)
    directional_total = up_turnover + down_turnover
    turnover_imbalance = (
        (up_turnover - down_turnover) / directional_total * 100.0
        if directional_total > 0 else 0.0
    )

    bid_total = sum(row["Bid Qty (5L)"] for row in rows)
    ask_total = sum(row["Ask Qty (5L)"] for row in rows)
    depth_total = bid_total + ask_total
    depth_imbalance = (
        (bid_total - ask_total) / depth_total * 100.0
        if depth_total > 0 else None
    )

    if breadth_pct >= 60 and median_change > 0.20:
        pulse = "BULLISH BREADTH"
    elif breadth_pct <= 40 and median_change < -0.20:
        pulse = "BEARISH BREADTH"
    else:
        pulse = "MIXED BREADTH"

    sector_groups = {}
    for row in rows:
        sector = row["Sector"]
        if sector and sector != "UNKNOWN":
            sector_groups.setdefault(sector, []).append(row)
    sector_strength = []
    for sector, members in sector_groups.items():
        sector_strength.append({
            "Sector": sector,
            "Stocks": len(members),
            "Average Change %": round(sum(x["Change %"] for x in members) / len(members), 2),
            "Advances": sum(x["Change %"] > 0.05 for x in members),
            "Declines": sum(x["Change %"] < -0.05 for x in members),
        })
    sector_strength.sort(key=lambda x: x["Average Change %"], reverse=True)

    top_gainers = sorted(
        (row for row in rows if row["Change %"] > 0.05),
        key=lambda x: (x["Change %"], x["Volume"]), reverse=True
    )[:5]
    top_losers = sorted(
        (row for row in rows if row["Change %"] < -0.05),
        key=lambda x: (x["Change %"], -x["Volume"])
    )[:5]
    top_volume = sorted(rows, key=lambda x: x["Volume"], reverse=True)[:5]

    return {
        "status": "AVAILABLE",
        "pulse": pulse,
        "stocks_covered": len(rows),
        "expected_stocks": len(universe or []),
        "advances": advances,
        "declines": declines,
        "unchanged": unchanged,
        "breadth_pct": round(breadth_pct, 1),
        "average_change_pct": round(sum(changes) / len(changes), 2),
        "median_change_pct": round(median_change, 2),
        "up_turnover_proxy": round(up_turnover, 2),
        "down_turnover_proxy": round(down_turnover, 2),
        "turnover_imbalance_pct": round(turnover_imbalance, 1),
        "bid_qty_5l": bid_total,
        "ask_qty_5l": ask_total,
        "depth_imbalance_pct": round(depth_imbalance, 1) if depth_imbalance is not None else None,
        "sector_coverage": sum(len(v) for v in sector_groups.values()),
        "sector_strength": sector_strength,
        "top_gainers": top_gainers,
        "top_losers": top_losers,
        "top_volume": top_volume,
        "relative_strength_median_pct": round(median_change, 2),
        "limitations": [
            "F&O breadth is context only; it never blocks a valid stock setup.",
            "Turnover is LTP × day volume, a directional proxy rather than verified institutional net flow.",
            "Five-level depth is displayed liquidity and can be cancelled; it is not proof of executed orders.",
            "Sector strength is shown only when sector labels are present in the instrument universe.",
        ],
    }
