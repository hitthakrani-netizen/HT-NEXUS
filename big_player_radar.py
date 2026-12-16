"""Read-only Dhan market-depth analytics for the separate Big Player Radar page."""
from __future__ import annotations

from typing import Any
import pandas as pd


def _number(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
        return result if result == result else default
    except (TypeError, ValueError):
        return default


def _instrument_payload(response: dict) -> dict:
    data = response.get("data", response) if isinstance(response, dict) else {}
    if isinstance(data, dict) and isinstance(data.get("NSE_EQ"), dict):
        return data["NSE_EQ"]
    return {}


def parse_market_depth(response: dict, universe: list[dict]) -> pd.DataFrame:
    """Normalize Dhan /marketfeed/quote response without guessing missing values."""
    raw = _instrument_payload(response)
    rows = []
    for item in universe:
        quote = raw.get(str(item.get("security_id", "")), {})
        if not isinstance(quote, dict) or not quote:
            continue
        depth = quote.get("depth") or {}
        bids = depth.get("buy") or depth.get("bids") or []
        asks = depth.get("sell") or depth.get("asks") or []
        bid_qty = sum(_number(x.get("quantity", x.get("qty", 0))) for x in bids if isinstance(x, dict))
        ask_qty = sum(_number(x.get("quantity", x.get("qty", 0))) for x in asks if isinstance(x, dict))
        # Dhan v2 uses buy_quantity/sell_quantity and nests close under ohlc.
        if not bid_qty:
            bid_qty = _number(quote.get("buy_quantity", quote.get("total_buy_qty", quote.get("total_buy_quantity", 0))))
        if not ask_qty:
            ask_qty = _number(quote.get("sell_quantity", quote.get("total_sell_qty", quote.get("total_sell_quantity", 0))))
        ltp = _number(quote.get("last_price", quote.get("ltp", 0)))
        ohlc = quote.get("ohlc") if isinstance(quote.get("ohlc"), dict) else {}
        close = _number(ohlc.get("close", quote.get("close", quote.get("previous_close", 0))))
        volume = _number(quote.get("volume", 0))
        total = bid_qty + ask_qty
        imbalance = ((bid_qty - ask_qty) / total * 100.0) if total else 0.0
        change = ((ltp - close) / close * 100.0) if ltp > 0 and close > 0 else 0.0
        rows.append({
            "Stock": item.get("symbol", ""),
            "Security ID": str(item.get("security_id", "")),
            "LTP": ltp,
            "Change %": change,
            "Volume": int(volume),
            "Bid Qty (5L)": int(bid_qty),
            "Ask Qty (5L)": int(ask_qty),
            "Depth Imbalance %": imbalance,
            "Bid Levels": bids,
            "Ask Levels": asks,
        })
    return pd.DataFrame(rows)


def depth_levels(frame: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """Return five bid/ask levels for one selected stock."""
    if frame.empty:
        return pd.DataFrame()
    selected = frame.loc[frame["Stock"] == symbol]
    if selected.empty:
        return pd.DataFrame()
    row = selected.iloc[0]
    bids, asks = row["Bid Levels"], row["Ask Levels"]
    result = []
    for index in range(5):
        bid = bids[index] if index < len(bids) and isinstance(bids[index], dict) else {}
        ask = asks[index] if index < len(asks) and isinstance(asks[index], dict) else {}
        result.append({
            "Level": index + 1,
            "Bid Qty": int(_number(bid.get("quantity", bid.get("qty", 0)))),
            "Bid Price": _number(bid.get("price", 0)),
            "Ask Price": _number(ask.get("price", 0)),
            "Ask Qty": int(_number(ask.get("quantity", ask.get("qty", 0)))),
        })
    return pd.DataFrame(result)
