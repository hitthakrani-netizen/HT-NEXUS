"""Command-line BTST worker for a persistent scheduler.

Required environment variables:
  DHAN_CLIENT_ID
  Either DHAN_ACCESS_TOKEN, or DHAN_PIN + DHAN_TOTP_SECRET

This worker prints a compact JSON result and never places orders or logs secrets.
Run it from a persistent scheduler at 3:16 PM IST on NSE/BSE trading days.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from fno_universe import load_stock_fno_universe
from market_data import DhanDataClient, generate_access_token
from scan_runner import run_stock_scan
from telegram_notifier import TelegramNotificationError, send_telegram_message

IST = ZoneInfo("Asia/Kolkata")


def _dhan_client() -> DhanDataClient:
    client_id = os.getenv("DHAN_CLIENT_ID", "").strip()
    if not client_id:
        raise RuntimeError("Missing DHAN_CLIENT_ID environment variable.")

    pin = os.getenv("DHAN_PIN", "").strip()
    totp_secret = os.getenv("DHAN_TOTP_SECRET", "").strip()
    access_token = os.getenv("DHAN_ACCESS_TOKEN", "").strip()

    if pin and totp_secret:
        token_response = generate_access_token(client_id, pin, totp_secret)
        access_token = str(token_response.get("accessToken", "")).strip()
    if not access_token:
        raise RuntimeError(
            "Configure DHAN_PIN + DHAN_TOTP_SECRET for automatic login, "
            "or provide a current DHAN_ACCESS_TOKEN."
        )
    return DhanDataClient(client_id, access_token)


def _public_summary(output) -> dict:
    result = output.result
    summary = {
        "generated_at_ist": datetime.now(IST).isoformat(),
        "strategy": "BTST",
        "status": "NO_TRADE",
        "scan_coverage": result.coverage,
        "duration_seconds": result.duration_seconds,
        "equity_quotes": output.quote_count,
        "diagnostic_count": len(result.diagnostics),
    }
    # Preserve only safe identifiers and exception classes for failed stocks.
    # Never forward raw provider exception text: it may contain request details.
    failures = []
    for row in result.diagnostics:
        if not isinstance(row, dict):
            continue
        status = str(row.get("Status", ""))
        if status.startswith("SCAN ERROR:"):
            detail = status[len("SCAN ERROR:"):].strip()
            error_type = detail.split(":", 1)[0].strip().split()[0] if detail else "UnknownError"
            failures.append({
                "stock": str(row.get("Stock", "UNKNOWN"))[:32],
                "error_type": error_type[:64],
            })
        elif status.startswith(("Dhan rejected", "Dhan HTTP", "Dhan API", "Network error", "Data/API error:")):
            failures.append({
                "stock": str(row.get("Stock", "UNKNOWN"))[:32],
                "error_type": "MarketDataError",
            })
    if failures:
        summary["scan_failures"] = failures[:30]
        summary["scan_failures_truncated"] = len(failures) > 30
    if result.phase == "OUTSIDE_WINDOW":
        summary["status"] = "OUTSIDE_WINDOW"
        return summary

    # An incomplete scan remains non-tradable, but may show the strongest
    # fully assessed stock from the successful subset as a PROVISIONAL candidate.
    coverage_complete = bool(result.coverage.get("complete"))
    if not coverage_complete:
        summary["status"] = "INCOMPLETE_SCAN"
        signal = getattr(result, "provisional_signal", None)
        option_result = getattr(result, "provisional_option_result", None)
        contract = option_result.get("best") if isinstance(option_result, dict) else None
        if isinstance(signal, dict):
            summary.update({
                "provisional_stock": signal.get("symbol"),
                "provisional_exchange": signal.get("exchange", "NSE"),
                "provisional_direction": signal.get("side"),
                "provisional_rank_score": signal.get("rank_score"),
                "provisional_setup_score": signal.get("score"),
                "provisional_entry": signal.get("entry"),
                "provisional_stop_loss": signal.get("stop_loss"),
                "provisional_target_1": signal.get("target1"),
                "provisional_target_2": signal.get("target2"),
                "provisional_reasons": signal.get("reasons"),
            })
        if isinstance(contract, dict):
            summary.update({
                "provisional_option_type": contract.get("Type"),
                "provisional_strike": contract.get("Strike"),
                "provisional_expiry": contract.get("Expiry"),
                "provisional_option_ltp": contract.get("LTP"),
                "provisional_option_buy_ask": contract.get("BUY (Ask)"),
                "provisional_option_stop_loss": contract.get("SL"),
                "provisional_option_target_1": contract.get("Target 1"),
                "provisional_option_target_2": contract.get("Target 2"),
                "provisional_option_spread_pct": contract.get("Spread %"),
                "provisional_option_oi": contract.get("OI"),
                "provisional_option_volume": contract.get("Volume"),
            })
        elif signal and getattr(result, "provisional_option_error", None):
            summary["provisional_option_validation"] = "FAILED"
        return summary

    if result.strongest_signal and result.option_result and result.option_result.get("best"):
        signal = result.strongest_signal
        contract = result.option_result["best"]
        summary.update({
            "status": "SIGNAL",
            "stock": signal["symbol"],
            "exchange": signal.get("exchange", "NSE"),
            "direction": signal["side"],
            "stock_entry": signal["entry"],
            "stock_stop_loss": signal["stop_loss"],
            "stock_target_1": signal.get("target1"),
            "stock_target_2": signal.get("target2"),
            "option_type": contract.get("Type"),
            "strike": contract.get("Strike"),
            "expiry": contract.get("Expiry"),
            "option_ltp": contract.get("LTP"),
            "option_buy_ask": contract.get("BUY (Ask)"),
            "option_stop_loss": contract.get("SL"),
            "option_target_1": contract.get("Target 1"),
            "option_target_2": contract.get("Target 2"),
            "option_spread_pct": contract.get("Spread %"),
            "option_oi": contract.get("OI"),
            "option_volume": contract.get("Volume"),
            "order_flow": signal.get("order_flow"),
        })
    elif result.option_error:
        summary["option_validation"] = "FAILED"
        summary["option_error"] = result.option_error
    return summary


def run_btst_worker() -> dict:
    started = datetime.now(IST)
    if not (time(15, 16) <= started.time().replace(tzinfo=None) <= time(15, 29)):
        return {
            "generated_at_ist": started.isoformat(),
            "strategy": "BTST",
            "status": "OUTSIDE_WINDOW",
            "message": "BTST worker must start between 3:16 PM and 3:29 PM IST.",
        }

    universe = load_stock_fno_universe()
    client = _dhan_client()
    output = run_stock_scan(
        client=client,
        universe=universe,
        strategy="BTST",
        interval=1,
        lookback_days=20,
        daily_lookback_days=500,
        scan_started_at=started,
        max_workers=4,
    )
    return _public_summary(output)


def main() -> int:
    try:
        result = run_btst_worker()
    except Exception as exc:
        # Do not echo arbitrary exception text: third-party errors can contain
        # request details or credentials. Keep the failure class only.
        result = {
            "generated_at_ist": datetime.now(IST).isoformat(),
            "strategy": "BTST",
            "status": "DATA_ERROR",
            "error": f"{type(exc).__name__}: scanner setup or market-data request failed.",
        }

    # Always attempt notification, including DATA_ERROR, so failures are visible.
    try:
        delivered = send_telegram_message(result)
        result["notification"] = "SENT" if delivered else "NOT_CONFIGURED"
    except Exception as exc:
        # Notification failure must not hide the scan result or expose credentials.
        result["notification"] = "FAILED"
        result["notification_error"] = type(exc).__name__

    print(json.dumps(result, ensure_ascii=False, default=str))
    return 0 if result.get("status") in {"SIGNAL", "NO_TRADE", "INCOMPLETE_SCAN", "OUTSIDE_WINDOW"} else 1


if __name__ == "__main__":
    sys.exit(main())
