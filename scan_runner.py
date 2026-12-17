"""UI-independent end-to-end coordinator for HT NEXUS stock + option scans.

Exchange coverage is verified independently before cross-exchange ranking.

A Streamlit page, CLI worker or scheduled job can call run_stock_scan with a
configured read-only Dhan client. No Streamlit imports or session state here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable, Optional
from zoneinfo import ZoneInfo

import pandas as pd

from live_market_data import extract_dhan_nse_eq_quotes, apply_live_quote_to_signal
from market_data import DhanDataClient
from nse_market_data import NSEMarketData
from scanner_engine import ScanResult, run_scan
from stock_options import scan_stock_option_chain
from stock_scan_service import scan_one_stock
from market_pulse import build_market_pulse

IST = ZoneInfo("Asia/Kolkata")


@dataclass
class StockScanOutput:
    result: ScanResult
    quote_fetched_at: datetime
    quote_count: int
    quote_errors: dict
    nse_snapshot: dict
    nse_errors: dict
    nse_available: bool
    market_pulse: dict = field(default_factory=dict)
    exchange_coverage: dict = field(default_factory=dict)


def _now_ist(clock: Callable[[], datetime]) -> datetime:
    stamp = pd.Timestamp(clock())
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize(IST)
    else:
        stamp = stamp.tz_convert(IST)
    return stamp.to_pydatetime()


def _default_daily_loader(client, client_id, security_id, from_date, exchange_segment="NSE_EQ"):
    return client.daily(
        security_id, exchange_segment, "EQUITY",
        datetime.strptime(from_date, "%Y-%m-%d").date()
    )


def run_stock_scan(
    *,
    client,
    universe: list[dict],
    strategy: str,
    interval: int | str,
    lookback_days: int,
    daily_lookback_days: int,
    scan_started_at: datetime,
    tv_screener=None,
    progress_callback: Optional[Callable[[float], None]] = None,
    daily_candles_loader: Optional[Callable] = None,
    client_factory: Callable = DhanDataClient,
    nse_client_factory: Callable = NSEMarketData,
    clock: Callable[[], datetime] = lambda: datetime.now(IST),
    max_workers: int = 4,
) -> StockScanOutput:
    """Run live quote -> full-universe stock scan -> final option validation."""
    strategy = str(strategy).upper()
    if strategy not in {"BTST", "SWING"}:
        raise ValueError("Only BTST and SWING strategies are supported.")
    if not universe:
        raise ValueError("NSE/BSE Stock F&O universe is empty.")

    # Dhan marketfeed accepts one exchange segment per request. Query each
    # available cash segment independently so a BSE data issue never blocks NSE.
    quote_data = {}
    quote_request_errors = {}
    exchange_coverage = {}
    by_segment = {}
    for item in universe:
        segment = str(item.get("exchange_segment", "NSE_EQ")).upper()
        by_segment.setdefault(segment, []).append(item)
    for segment, items in by_segment.items():
        try:
            payload = client.quote([item["security_id"] for item in items], segment)
            segment_data = payload.get("data", {}).get(segment, {}) if isinstance(payload, dict) else {}
            if isinstance(segment_data, dict) and segment_data:
                quote_data[segment] = segment_data
                exchange_coverage[segment] = {
                    "status": "PASS",
                    "underlyings": len(items),
                    "quotes_returned": len(segment_data),
                }
            else:
                quote_request_errors[segment] = "Dhan returned an empty exchange quote object."
        except Exception as exc:
            quote_request_errors[segment] = str(exc)

    # If an entire exchange endpoint is unavailable, explicitly fall back to
    # the healthy exchange. A partial response remains an integrity failure.
    active_segments = set(quote_data)
    active_universe = [
        item for item in universe
        if str(item.get("exchange_segment", "NSE_EQ")).upper() in active_segments
    ]
    for segment, reason in quote_request_errors.items():
        exchange_coverage[segment] = {
            "status": "FALLBACK",
            "underlyings": len(by_segment.get(segment, [])),
            "reason": reason[:240],
        }
    for segment in ("NSE_EQ", "BSE_EQ"):
        if segment not in by_segment:
            exchange_coverage[segment] = {
                "status": "NO_OPTSTK",
                "underlyings": 0,
                "quotes_returned": 0,
            }
    if not active_universe:
        details = "; ".join(f"{key}: {value}" for key, value in quote_request_errors.items())
        raise ValueError("No NSE_EQ/BSE_EQ quote segment was available. " + details)

    if len(active_universe) < len(universe):
        universe = active_universe

    quote_payload = {"status": "success", "data": quote_data}
    quote_fetched_at = _now_ist(clock)
    live_quotes, live_quote_errors = extract_dhan_nse_eq_quotes(
        quote_payload, universe, now=quote_fetched_at
    )
    if not live_quotes:
        examples = "; ".join(
            f"{key}: {value}" for key, value in list(live_quote_errors.items())[:4]
        )
        raise ValueError(
            "No fresh NSE_EQ/BSE_EQ live quotes were available; scan withheld. " + examples
        )

    nse = nse_client_factory()
    nse_snapshot = {}
    nse_errors = {}
    for key, fetch in (
        ("Most Active Underlying", nse.most_active_underlying),
        ("Volume Gainers", nse.volume_gainers),
        ("OI Spurts", nse.oi_spurts),
    ):
        try:
            nse_snapshot[key] = fetch()
        except Exception as exc:
            nse_errors[key] = str(exc)

    nse_sources_ready = sum(
        isinstance(frame, pd.DataFrame) and not frame.empty
        for frame in nse_snapshot.values()
    )
    stock_context = {
        "regime": "STOCK_ONLY",
        "reason": "NIFTY/index is not fetched or used as a stock filter.",
    }
    market_pulse = build_market_pulse(live_quotes, universe)
    daily_start = _now_ist(clock).date() - timedelta(days=int(daily_lookback_days))
    daily_loader = daily_candles_loader or _default_daily_loader

    def scan_one(item):
        return scan_one_stock(
            item,
            live_quotes=live_quotes,
            live_quote_errors=live_quote_errors,
            client=client,
            client_factory=client_factory,
            daily_candles_loader=daily_loader,
            lookback_days=int(lookback_days),
            daily_start=daily_start,
            interval=interval,
            strategy=strategy,
            scan_started_at=scan_started_at,
            stock_context=stock_context,
            nse_snapshot=nse_snapshot,
            tv_screener=tv_screener,
            now_provider=lambda: _now_ist(clock),
        )

    def validate_selected_option(strongest):
        underlying = next(
            (item for item in universe
             if item["symbol"] == strongest["symbol"]
             and item.get("exchange", "NSE") == strongest.get("exchange", "NSE")), None
        )
        if underlying is None:
            raise ValueError(
                "Selected stock is missing from the current NSE/BSE Stock F&O instrument-master mapping."
            )
        return scan_stock_option_chain(
            client,
            strongest["symbol"],
            underlying.get("fno_security_id", underlying["security_id"]),
            strongest["side"],
            strategy=strategy,
            underlying_segment=underlying.get("exchange_segment", "NSE_EQ"),
            option_segment=underlying.get("option_segment", "NSE_FNO"),
        )

    result = run_scan(
        universe=universe,
        strategy=strategy,
        interval=interval,
        scan_started_at=scan_started_at,
        scan_one_stock=scan_one,
        live_quote_validator=lambda candidate, quote, now: apply_live_quote_to_signal(
            candidate, quote, now=now
        ),
        option_validator=validate_selected_option,
        progress_callback=progress_callback,
        max_workers=max_workers,
        clock=lambda: _now_ist(clock),
    )
    return StockScanOutput(
        result=result,
        quote_fetched_at=quote_fetched_at,
        quote_count=len(live_quotes),
        quote_errors=live_quote_errors,
        nse_snapshot=nse_snapshot,
        nse_errors=nse_errors,
        nse_available=nse_sources_ready >= 2,
        market_pulse=market_pulse,
        exchange_coverage=exchange_coverage,
    )
