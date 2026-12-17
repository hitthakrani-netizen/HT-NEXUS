"""Per-underlying stock evaluation adapter for HT NEXUS.

This module contains the broker-backed candle fetch and strategy confirmation
for one NSE F&O stock. It has no Streamlit dependency; callers inject the
Dhan client factory and daily-history loader.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable
from datetime import time as wall_time
from zoneinfo import ZoneInfo

import pandas as pd

from nse_confirmation import confirm_stock_with_nse
from order_flow import analyze_order_flow
from strategy_engine import evaluate_symbol, diagnose_symbol, validate_btst_confirmation
from tradingview_screener import confirm_with_tradingview

IST = ZoneInfo("Asia/Kolkata")


def _now_ist(provider: Callable[[], datetime]) -> datetime:
    value = pd.Timestamp(provider())
    if value.tzinfo is None:
        value = value.tz_localize(IST)
    else:
        value = value.tz_convert(IST)
    return value.to_pydatetime()


def scan_one_stock(
    item: dict,
    *,
    live_quotes: dict,
    live_quote_errors: dict,
    client,
    client_factory: Callable,
    daily_candles_loader: Callable,
    lookback_days: int,
    daily_start,
    interval: int | str,
    strategy: str,
    scan_started_at: datetime,
    stock_context: dict,
    nse_snapshot: dict,
    tv_screener=None,
    now_provider: Callable[[], datetime] = lambda: datetime.now(IST),
) -> tuple[dict, dict | None]:
    """Fetch completed candles and evaluate one stock, returning diagnostic + signal."""
    intra = pd.DataFrame()
    daily = pd.DataFrame()
    symbol = str(item.get("symbol", "UNKNOWN"))
    scan_key = str(item.get("scan_key") or symbol)
    exchange_segment = str(item.get("exchange_segment", "NSE_EQ")).upper()
    quote = live_quotes.get(scan_key)
    if quote is None:
        return {
            "Stock": symbol, "Intraday candles": 0, "Daily candles": 0,
            "Exchange": item.get("exchange", "NSE"),
            "Status": f"Rejected: no fresh {exchange_segment} live quote — "
                      + live_quote_errors.get(scan_key, "quote missing or stale")
        }, None

    try:
        worker_client = client_factory(client.client_id, client.access_token)
        request_end = _now_ist(now_provider).replace(tzinfo=None)
        intra = worker_client.intraday(
            item["security_id"], exchange_segment, "EQUITY", interval,
            request_end - timedelta(days=lookback_days), request_end
        )

        # Dhan labels candle timestamps by candle start. Only closed bars enter
        # the indicator calculation, including the 3:15 BTST confirmation.
        bar_delta = pd.Timedelta(minutes=int(interval))
        completed_cutoff = pd.Timestamp(_now_ist(now_provider)) - bar_delta
        intra = intra.loc[intra.index <= completed_cutoff]
        daily = daily_candles_loader(
            worker_client, client.client_id, item["security_id"], daily_start.isoformat(),
            exchange_segment
        )
        diagnostic = {
            "Stock": symbol, "Exchange": item.get("exchange", "NSE"),
            "Intraday candles": len(intra), "Daily candles": len(daily),
            "Status": "Data OK" if len(intra) >= 220 and len(daily) >= 205
            else f"Insufficient history: need 220 intraday / 205 daily; got {len(intra)} / {len(daily)}"
        }

        signal = evaluate_symbol(
            symbol, intra, daily, stock_context,
            strategy=strategy, sector_relative_strength=None, enforce_btst_window=False
        )
        if strategy == "BTST":
            scan_day = scan_started_at.date()
            today_mask = intra.index.date == scan_day
            pre_mask = today_mask & (intra.index.time >= wall_time(15, 0)) & (intra.index.time < wall_time(15, 15))
            post_mask = today_mask & (intra.index.time >= wall_time(15, 15))
            pre_rows = intra.loc[pre_mask]
            post_rows = intra.loc[post_mask]
            pre_signal = None
            if not pre_rows.empty and not post_rows.empty:
                pre_history = intra.loc[intra.index <= pre_rows.index[-1]]
                pre_signal = evaluate_symbol(
                    symbol, pre_history, daily, stock_context,
                    strategy="BTST", sector_relative_strength=None, enforce_btst_window=False
                )
            try:
                latest_ts = pd.Timestamp(intra.index[-1])
                scan_end = _now_ist(now_provider)
                if latest_ts.tzinfo is None:
                    latest_ts = latest_ts.tz_localize("Asia/Kolkata")
                candle_close_ts = latest_ts + pd.Timedelta(minutes=int(interval))
                candle_age = (scan_end - candle_close_ts.to_pydatetime()).total_seconds() / 60
            except Exception:
                candle_age = 999.0
            btst_ok, btst_reason = validate_btst_confirmation(
                pre_signal, signal, candle_age, int(interval)
            )
            if not btst_ok:
                diagnostic["Status"] = "Rejected: BTST confirmation — " + btst_reason
                signal = None
            else:
                signal["pre_confirmation_rank"] = float(pre_signal.get("rank_score", 0))
                signal["confirmation_candle_age_min"] = round(candle_age, 1)

        if signal:
            flow = analyze_order_flow(quote, signal["side"], now=_now_ist(now_provider))
            signal["order_flow"] = flow
            if flow.get("conflict"):
                diagnostic["Status"] = "Rejected: strong opposing order-book pressure — " + flow.get("reason", "")
                signal = None
            else:
                bonus = float(flow.get("score_bonus", 0) or 0)
                signal["score"] = min(100.0, float(signal.get("score", 0)) + bonus)
                signal["rank_score"] = min(100.0, float(signal.get("rank_score", 0)) + bonus)
                signal["reasons"] += "; Dhan visible order-book: " + flow.get("reason", "unavailable")
                if not flow.get("available"):
                    signal["reasons"] += " (neutral; no bonus)"

        if signal:
            nse_check = confirm_stock_with_nse(nse_snapshot, symbol, signal["side"])
            signal["nse_confirmation"] = nse_check
            # Public NSE pages are supplementary, not a substitute for Dhan data.
            if nse_check.get("conflict"):
                diagnostic["Status"] = "Rejected: NSE evidence conflicts — " + nse_check.get("reason", "NSE evidence conflicts with Dhan.")
                signal = None
            else:
                bonus = float(nse_check.get("score_bonus", 0) or 0) if nse_check.get("aligned") else 0.0
                signal["score"] = min(100.0, float(signal.get("score", 0)) + bonus)
                signal["rank_score"] = min(100.0, float(signal.get("rank_score", 0)) + bonus)
                label = "NSE confirmation" if nse_check.get("aligned") else "NSE corroboration unavailable/insufficient; Dhan technical checks used"
                signal["reasons"] += "; " + label + ": " + nse_check.get("reason", "")

        if signal and tv_screener is not None:
            tv_check = confirm_with_tradingview(signal, tv_screener)
            signal["tradingview_confirmation"] = tv_check
            if not tv_check.get("matched") or not tv_check.get("aligned"):
                diagnostic["Status"] = "Rejected: TradingView confirmation — " + tv_check.get("reason", "No confirmation")
                signal = None
            else:
                signal["score"] = min(100.0, float(signal.get("score", 0)) + 5.0)
                signal["reasons"] += "; TradingView: " + tv_check.get("reason", "")

        if signal is None and diagnostic["Status"] == "Data OK":
            details = diagnose_symbol(intra, daily, strategy=strategy)
            diagnostic.update(details)
            diagnostic["Status"] = "No setup: " + details.get(
                "Best-side diagnostic",
                "one or more stock confirmation checks did not pass."
            )

        if signal:
            signal["sector"] = item.get("sector", "UNKNOWN")
            signal["exchange"] = item.get("exchange", "NSE")
            signal["exchange_segment"] = exchange_segment
            signal["scan_key"] = scan_key
            # Engine validates the timestamp and refreshes levels after every
            # underlying has finished scanning, so the quote is still fresh.
            signal["_live_quote"] = quote
            if tv_screener is None:
                signal["tradingview_confirmation"] = {
                    "matched": False, "aligned": False, "score": 0,
                    "reason": "CSV not supplied; NSE public stock snapshot + Dhan candle confirmation used."
                }
        return diagnostic, signal
    except Exception as exc:
        return {
            "Stock": symbol,
            "Exchange": item.get("exchange", "NSE"),
            "Intraday candles": len(intra),
            "Daily candles": len(daily),
            "Status": f"SCAN ERROR: {type(exc).__name__}: {str(exc)[:450]}"
        }, None
