"""Reusable, UI-independent orchestration for HT NEXUS stock scans.

The Streamlit page supplies data/evaluation adapters; this module owns the
concurrent universe run, scan-integrity gate, quote freshness gate, single-best
selection, BTST timing gate and optional contract validation.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, time
from typing import Callable, Optional
from zoneinfo import ZoneInfo

import pandas as pd

from scan_integrity import assess_scan_coverage
from signal_ranking import select_strongest_signal

IST = ZoneInfo("Asia/Kolkata")


@dataclass
class ScanResult:
    """Complete result of one stock-universe scan; safe outside Streamlit."""

    signals: list[dict] = field(default_factory=list)
    diagnostics: list[dict] = field(default_factory=list)
    coverage: dict = field(default_factory=dict)
    phase: str = "NORMAL"
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    duration_seconds: float = 0.0
    option_result: Optional[dict] = None
    option_error: Optional[str] = None
    provisional_signal: Optional[dict] = None
    provisional_option_result: Optional[dict] = None
    provisional_option_error: Optional[str] = None

    @property
    def strongest_signal(self) -> Optional[dict]:
        return select_strongest_signal(self.signals)


def _as_ist(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=IST)
    return value.astimezone(IST)


def run_scan(
    *,
    universe: list[dict],
    strategy: str,
    interval: int | str,
    scan_started_at: datetime,
    scan_one_stock: Callable[[dict], tuple[dict, Optional[dict]]],
    live_quote_validator: Callable[[dict, object, datetime], tuple[bool, str]],
    option_validator: Optional[Callable[[dict], dict]] = None,
    progress_callback: Optional[Callable[[float], None]] = None,
    max_workers: int = 4,
    clock: Callable[[], datetime] = lambda: datetime.now(IST),
) -> ScanResult:
    """Run a full-universe scan without importing or depending on Streamlit.

    scan_one_stock owns broker/data/strategy-specific work for one underlying
    and returns (diagnostic, candidate_or_none). An incomplete scan never
    publishes a candidate.
    """
    strategy = str(strategy).upper()
    if strategy not in {"BTST", "SWING"}:
        raise ValueError("Only BTST and SWING strategies are supported.")
    if not universe:
        raise ValueError("NSE/BSE Stock F&O universe is empty.")
    if max_workers < 1:
        raise ValueError("max_workers must be at least 1.")

    started = _as_ist(scan_started_at)
    diagnostics: list[dict] = []
    candidates: list[dict] = []

    with ThreadPoolExecutor(
        max_workers=max_workers, thread_name_prefix="htnexus-scan"
    ) as pool:
        futures = [pool.submit(scan_one_stock, item) for item in universe]
        for index, future in enumerate(as_completed(futures), start=1):
            try:
                diagnostic, signal = future.result()
                if not isinstance(diagnostic, dict):
                    raise TypeError("Stock worker returned a non-dictionary diagnostic.")
                if signal is not None and not isinstance(signal, dict):
                    raise TypeError("Stock worker returned a non-dictionary signal.")
            except Exception as exc:
                diagnostic, signal = ({
                    "Stock": "UNKNOWN",
                    "Intraday candles": 0,
                    "Daily candles": 0,
                    "Status": f"SCAN ERROR: {type(exc).__name__}: {str(exc)[:450]}",
                }, None)
            diagnostics.append(diagnostic)
            if signal:
                candidates.append(signal)
            if progress_callback:
                progress_callback(index / max(len(universe), 1))

    finished = _as_ist(clock())
    coverage = assess_scan_coverage(diagnostics, expected_count=len(universe))
    provisional_signal = None
    provisional_option_result = None
    provisional_option_error = None
    if not coverage["complete"]:
        # A partial scan may rank only stocks that completed all their own
        # checks. Keep this explicitly provisional; never publish as SIGNAL.
        fresh_candidates = []
        for raw_candidate in candidates:
            candidate = dict(raw_candidate)
            quote = candidate.pop("_live_quote", None)
            try:
                quote_ok, quote_reason = live_quote_validator(candidate, quote, finished)
            except Exception as exc:
                quote_ok, quote_reason = False, f"validator error: {type(exc).__name__}"
            if not quote_ok:
                diagnostics.append({
                    "Stock": candidate.get("symbol", "UNKNOWN"),
                    "Intraday candles": 0,
                    "Daily candles": 0,
                    "Status": "Rejected provisional candidate: live quote — " + str(quote_reason),
                })
                continue
            if strategy == "BTST":
                try:
                    signal_time = pd.Timestamp(candidate.get("signal_time"))
                    if signal_time.tzinfo is None:
                        signal_time = signal_time.tz_localize(IST)
                    candle_close = signal_time + pd.Timedelta(minutes=int(interval))
                    candle_age = (finished - candle_close.to_pydatetime()).total_seconds() / 60
                except Exception:
                    candle_age = 999.0
                if not (
                    time(15, 16) <= started.time().replace(tzinfo=None) <= time(15, 29)
                    and finished.time().replace(tzinfo=None) <= time(15, 29, 59)
                    and 0 <= candle_age <= int(interval) + 7
                ):
                    continue
                candidate["confirmation_candle_age_min"] = round(candle_age, 1)
            candidate["_raw_live_quote"] = quote
            fresh_candidates.append(candidate)
        provisional_signal = select_strongest_signal(fresh_candidates)
        candidates = []
        diagnostics.append({
            "Stock": "SCAN INTEGRITY",
            "Intraday candles": 0,
            "Daily candles": 0,
            "Status": "INCOMPLETE SCAN: " + coverage["reason"],
        })
    else:
        fresh_candidates = []
        for raw_candidate in candidates:
            # Keep the worker's original record intact for diagnostics/retries.
            candidate = dict(raw_candidate)
            quote = candidate.pop("_live_quote", None)
            try:
                quote_ok, quote_reason = live_quote_validator(candidate, quote, finished)
            except Exception as exc:
                quote_ok, quote_reason = False, f"validator error: {type(exc).__name__}: {str(exc)[:250]}"
            if not quote_ok:
                diagnostics.append({
                    "Stock": candidate.get("symbol", "UNKNOWN"),
                    "Intraday candles": 0,
                    "Daily candles": 0,
                    "Status": "Rejected: live equity quote — " + str(quote_reason),
                })
                continue
            # Retain the source snapshot only inside the engine so the final
            # selected underlying can be freshness-checked after option-chain work.
            candidate["_raw_live_quote"] = quote

            if strategy == "BTST":
                try:
                    signal_time = pd.Timestamp(candidate.get("signal_time"))
                    if signal_time.tzinfo is None:
                        signal_time = signal_time.tz_localize(IST)
                    candle_close = signal_time + pd.Timedelta(minutes=int(interval))
                    candle_age = (
                        finished - candle_close.to_pydatetime()
                    ).total_seconds() / 60
                except Exception:
                    candle_age = 999.0
                if not (0 <= candle_age <= int(interval) + 7):
                    diagnostics.append({
                        "Stock": candidate.get("symbol", "BTST"),
                        "Intraday candles": 0,
                        "Daily candles": 0,
                        "Status": (
                            "Rejected after full scan: confirmation candle became stale ("
                            + str(round(candle_age, 1)) + " minutes old)."
                        ),
                    })
                    continue
                candidate["confirmation_candle_age_min"] = round(candle_age, 1)
            fresh_candidates.append(candidate)
        candidates = fresh_candidates

    phase = "NORMAL"
    if strategy == "BTST":
        scan_clock = started.time().replace(tzinfo=None)
        finish_clock = finished.time().replace(tzinfo=None)
        if not (
            time(15, 16) <= scan_clock <= time(15, 29)
            and finish_clock <= time(15, 29, 59)
        ):
            phase = "OUTSIDE_WINDOW"
            candidates = []
            diagnostics.append({
                "Stock": "BTST",
                "Intraday candles": 0,
                "Daily candles": 0,
                "Status": (
                    "Run the one-click BTST scan between 3:16 PM and 3:29 PM IST, "
                    "after the 3:15 candle has closed."
                ),
            })
        else:
            phase = "CONFIRMED" if candidates else "NO_TRADE"

    strongest = select_strongest_signal(candidates)
    signals = [strongest] if strongest is not None else []
    option_result = None
    option_error = None
    selected_quote = signals[0].pop("_raw_live_quote", None) if signals else None
    provisional_quote = (
        provisional_signal.pop("_raw_live_quote", None)
        if provisional_signal is not None else None
    )
    if provisional_signal is not None and option_validator:
        try:
            provisional_option_result = option_validator(provisional_signal)
            if not isinstance(provisional_option_result, dict):
                raise TypeError("Option validator returned an invalid result.")
            if not isinstance(provisional_option_result.get("best"), dict):
                provisional_option_error = "No option contract passed the live liquidity and quote checks."
        except Exception as exc:
            provisional_option_error = str(exc)
    if signals and option_validator and (strategy != "BTST" or phase == "CONFIRMED"):
        try:
            option_result = option_validator(strongest)
            if not isinstance(option_result, dict):
                raise TypeError("Option validator returned an invalid result.")
            if not isinstance(option_result.get("best"), dict):
                option_error = "No option contract passed the live liquidity and quote checks."
        except Exception as exc:
            option_error = str(exc)

    # The BTST deadline covers the complete scan, including the final option
    # chain + live quote validation. Never release a signal after the cutoff.
    completed = _as_ist(clock())
    if provisional_signal is not None:
        try:
            provisional_ok, provisional_reason = live_quote_validator(
                dict(provisional_signal), provisional_quote, completed
            )
        except Exception as exc:
            provisional_ok, provisional_reason = False, f"final quote validator error: {type(exc).__name__}"
        if not provisional_ok:
            provisional_signal = None
            provisional_option_result = None
            provisional_option_error = "Underlying quote failed final freshness validation: " + str(provisional_reason)
        if strategy == "BTST" and completed.time().replace(tzinfo=None) > time(15, 29, 59):
            provisional_signal = None
            provisional_option_result = None
            provisional_option_error = "BTST provisional validation finished after 3:29:59 PM IST."
    if signals:
        try:
            final_quote_ok, final_quote_reason = live_quote_validator(
                dict(signals[0]), selected_quote, completed
            )
        except Exception as exc:
            final_quote_ok, final_quote_reason = False, (
                f"final quote validator error: {type(exc).__name__}: {str(exc)[:250]}"
            )
        if not final_quote_ok:
            signals = []
            option_result = None
            option_error = "Underlying equity quote failed final freshness validation: " + str(final_quote_reason)
            diagnostics.append({
                "Stock": strongest.get("symbol", "UNKNOWN"),
                "Intraday candles": 0,
                "Daily candles": 0,
                "Status": "NO TRADE: " + option_error,
            })
    if strategy == "BTST" and signals and completed.time().replace(tzinfo=None) > time(15, 29, 59):
        phase = "OUTSIDE_WINDOW"
        signals = []
        option_result = None
        option_error = None
        diagnostics.append({
            "Stock": "BTST",
            "Intraday candles": 0,
            "Daily candles": 0,
            "Status": "NO TRADE: complete stock + option validation finished after 3:29:59 PM IST.",
        })
    return ScanResult(
        signals=signals,
        diagnostics=diagnostics,
        coverage=coverage,
        phase=phase,
        started_at=started,
        finished_at=completed,
        duration_seconds=round((completed - started).total_seconds(), 1),
        option_result=option_result,
        option_error=option_error,
        provisional_signal=provisional_signal,
        provisional_option_result=provisional_option_result,
        provisional_option_error=provisional_option_error,
    )
