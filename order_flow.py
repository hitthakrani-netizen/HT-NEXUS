"""Read-only order-book pressure analysis for Dhan market-depth snapshots.

This measures visible liquidity imbalance, not the identity or intent of institutions.
A single snapshot can be spoofed or cancelled; it is supplementary evidence only.
"""
from __future__ import annotations

from datetime import datetime
from math import isfinite
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def _trade_time(value):
    if value is None or not str(value).strip():
        raise ValueError("quote has no last_trade_time")
    if isinstance(value, (int, float)) or str(value).strip().isdigit():
        return datetime.fromtimestamp(float(value), IST)
    text = str(value).strip()
    for fmt in ("%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d-%m-%Y %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=IST)
        except ValueError:
            pass
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=IST) if parsed.tzinfo is None else parsed.astimezone(IST)


def _levels(depth, key):
    raw = depth.get(key) if isinstance(depth, dict) else None
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    result = []
    for item in raw[:5]:
        if not isinstance(item, dict):
            continue
        try:
            price = float(item.get("price", 0) or 0)
            qty = int(float(item.get("quantity", 0) or 0))
        except (TypeError, ValueError, OverflowError):
            continue
        if isfinite(price) and price > 0 and qty > 0:
            result.append((price, qty))
    return result


def analyze_order_flow(quote: dict, side: str, now=None, max_age_seconds=180) -> dict:
    """Summarise a fresh visible 5-level book for LONG/SHORT bias.

    Missing/stale depth is neutral (no bonus), never fabricated as confirmation.
    """
    side = str(side).upper()
    if side not in {"LONG", "SHORT"}:
        raise ValueError("side must be LONG or SHORT")
    if not isinstance(quote, dict):
        return {"available": False, "aligned": False, "conflict": False,
                "score_bonus": 0.0, "reason": "No quote snapshot."}
    try:
        current = now or datetime.now(IST)
        if current.tzinfo is None:
            current = current.replace(tzinfo=IST)
        else:
            current = current.astimezone(IST)
        stamp = _trade_time(quote.get("last_trade_time"))
        age = (current - stamp).total_seconds()
        if age < -5 or age > max_age_seconds:
            raise ValueError(f"depth quote stale ({age:.0f}s)")
        depth = quote.get("depth")
        bids = _levels(depth, "buy")
        asks = _levels(depth, "sell")
        if not bids or not asks:
            raise ValueError("two-sided market depth unavailable")
        bid_qty = sum(q for _, q in bids)
        ask_qty = sum(q for _, q in asks)
        total = bid_qty + ask_qty
        if total <= 0:
            raise ValueError("empty market depth")
        imbalance = (bid_qty - ask_qty) / total
        best_bid = max(p for p, _ in bids)
        best_ask = min(p for p, _ in asks)
        if best_ask < best_bid:
            raise ValueError("crossed market depth")
        mid = (best_bid + best_ask) / 2
        spread_pct = ((best_ask - best_bid) / mid * 100) if mid else 999.0
        largest_bid = max(q for _, q in bids)
        largest_ask = max(q for _, q in asks)
        wall_side = "BID" if largest_bid > largest_ask else "ASK" if largest_ask > largest_bid else "BALANCED"
        wall_concentration = max(largest_bid, largest_ask) / total
        raw_change = quote.get("net_change_pct")
        if raw_change is None:
            raw_change = quote.get("net_change")
        price_change = float(raw_change or 0.0)
        if not isfinite(price_change):
            price_change = 0.0
        directional_imbalance = imbalance if side == "LONG" else -imbalance
        price_aligned = price_change > 0 if side == "LONG" else price_change < 0
        aligned = directional_imbalance >= 0.15 and price_aligned
        conflict = directional_imbalance <= -0.50 and not price_aligned
        bonus = 0.0
        if directional_imbalance >= 0.15:
            bonus += 3.0
        if price_aligned:
            bonus += 1.0
        if aligned and wall_side == ("BID" if side == "LONG" else "ASK") and wall_concentration >= 0.20:
            bonus += 2.0
        return {
            "available": True, "aligned": bool(aligned), "conflict": bool(conflict),
            "score_bonus": min(6.0, bonus), "side": side,
            "bid_qty_5": bid_qty, "ask_qty_5": ask_qty,
            "depth_imbalance": round(imbalance, 3),
            "directional_imbalance": round(directional_imbalance, 3),
            "best_bid": best_bid, "best_ask": best_ask,
            "spread_pct": round(spread_pct, 3),
            "wall_side": wall_side, "wall_concentration": round(wall_concentration, 3),
            "price_change_pct": round(price_change, 3),
            "quote_age_seconds": round(max(0.0, age), 1),
            "reason": ("Visible depth and price direction align." if aligned else
                       "Visible depth strongly opposes price direction." if conflict else
                       "Order-book snapshot is mixed; no institutional-flow confirmation."),
            "limitation": "Single visible-depth snapshot; not proof of institutional orders and not persistence-validated.",
        }
    except (TypeError, ValueError, OverflowError) as exc:
        return {"available": False, "aligned": False, "conflict": False,
                "score_bonus": 0.0, "reason": str(exc),
                "limitation": "Missing or stale depth is neutral, not a signal."}
