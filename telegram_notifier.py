"""Optional Telegram delivery for scheduled HT NEXUS scan results.

Credentials are read only from environment variables. Never log the bot token.
"""
from __future__ import annotations

import os
from typing import Any

import requests

TELEGRAM_API = "https://api.telegram.org"


class TelegramNotificationError(RuntimeError):
    """Raised when Telegram rejects or cannot deliver a notification."""


def _order_flow_lines(result: dict[str, Any]) -> list[str]:
    flow = result.get("order_flow")
    if not isinstance(flow, dict):
        return []
    if not flow.get("available"):
        return [f"Order flow: UNAVAILABLE / NEUTRAL — {flow.get('reason', 'No usable depth snapshot')}"]
    status = "ALIGNED" if flow.get("aligned") else "OPPOSING" if flow.get("conflict") else "MIXED"
    return [
        f"Order flow: {status}",
        f"5-level imbalance: {flow.get('depth_imbalance')} | Bid qty: {flow.get('bid_qty_5')} | Ask qty: {flow.get('ask_qty_5')}",
        f"Depth spread: {flow.get('spread_pct')}% | Price change: {flow.get('price_change_pct')}%",
        f"Visible wall: {flow.get('wall_side')} ({flow.get('wall_concentration')}) | Quote age: {flow.get('quote_age_seconds')}s",
        "Visible order-book snapshot only; not proof of institutional orders.",
    ]


def format_scan_message(result: dict[str, Any]) -> str:
    status = str(result.get("status", "UNKNOWN"))
    if str(result.get("strategy", "")).upper() == "MORNING_NIFTY_SNIPER":
        lines = [
            "🌅 HT NEXUS — NIFTY MORNING SNIPER (5M)",
            f"Status: {status}",
            f"Time (IST): {result.get('generated_at_ist', 'N/A')}",
        ]
        if status == "SIGNAL":
            lines.extend([
                "",
                f"Action: BUY NIFTY {result.get('strike')} {result.get('direction')}",
                f"Expiry: {result.get('expiry')}",
                f"Option LTP: {result.get('option_ltp')}",
                f"Entry (Ask): {result.get('entry')}",
                f"Stop Loss: {result.get('stop_loss')}",
                f"Target 1: {result.get('target_1')}",
                f"Target 2: {result.get('target_2')}",
                f"NIFTY Spot: {result.get('spot')}",
                f"Confirmation candle: {result.get('candle_time')}",
                f"Relative volume: {result.get('relative_volume')}x",
                f"OI: {result.get('oi')} | Option volume: {result.get('option_volume')}",
                f"Spread: {result.get('spread_pct')}% | Quote age: {result.get('quote_age_seconds')}s",
            ])
            lines.extend(_order_flow_lines(result))
            lines.extend([
                "",
                "Signal only — no order placed. Verify live price before acting.",
            ])
        elif status == "NO_TRADE":
            lines.extend(["", result.get("reason", "No valid setup; no trade signal issued.")])
        elif status == "DATA_ERROR":
            lines.extend(["", result.get("reason", "Market-data validation failed; no signal issued.")])
        elif status == "OUTSIDE_WINDOW":
            lines.extend(["", result.get("reason", "Outside the Morning Sniper scan window.")])
        return "\n".join(lines)
    lines = [
        "🔔 HT NEXUS — BTST SCANNER",
        f"Status: {status}",
        f"Time (IST): {result.get('generated_at_ist', 'N/A')}",
    ]
    if status == "SIGNAL":
        lines.extend([
            "",
            f"Stock: {result.get('stock', 'N/A')}",
            f"Direction: {result.get('direction', 'N/A')}",
            f"Option: {result.get('option_type', 'N/A')}",
            f"Strike: {result.get('strike', 'N/A')}",
            f"Expiry: {result.get('expiry', 'N/A')}",
            f"Option LTP: {result.get('option_ltp', 'N/A')}",
            f"Buy Ask: {result.get('option_buy_ask', 'N/A')}",
            f"Option SL: {result.get('option_stop_loss', 'N/A')}",
            f"Target 1: {result.get('option_target_1', 'N/A')}",
            f"Target 2: {result.get('option_target_2', 'N/A')}",
            f"OI: {result.get('option_oi', 'N/A')} | Volume: {result.get('option_volume', 'N/A')}",
            f"Spread: {result.get('option_spread_pct', 'N/A')}%",
        ])
        lines.extend(_order_flow_lines(result))
        lines.extend([
            "",
            "Signal only — no orders placed. Verify prices before acting.",
        ])
    elif status == "NO_TRADE":
        lines.extend(["", "No stock option setup passed all validation checks."])
    elif status == "INCOMPLETE_SCAN":
        lines.extend(["", "Scan incomplete. No FINAL trade signal is being issued."])
        provisional = result.get("provisional_stock")
        if provisional:
            lines.extend([
                "",
                "⚠️ PROVISIONAL CANDIDATE — NOT A FINAL TRADE SIGNAL",
                f"Stock: {provisional}",
                f"Direction: {result.get('provisional_direction', 'N/A')}",
                f"Rank / setup score: {result.get('provisional_rank_score', 'N/A')} / {result.get('provisional_setup_score', 'N/A')}",
                f"Stock entry / SL: {result.get('provisional_entry', 'N/A')} / {result.get('provisional_stop_loss', 'N/A')}",
                f"Stock targets: {result.get('provisional_target_1', 'N/A')} / {result.get('provisional_target_2', 'N/A')}",
            ])
            if result.get("provisional_option_type"):
                lines.extend([
                    f"Option: {result.get('provisional_option_type')} {result.get('provisional_strike')} | Expiry: {result.get('provisional_expiry')}",
                    f"Option LTP / Ask: {result.get('provisional_option_ltp')} / {result.get('provisional_option_buy_ask')}",
                    f"Option SL / T1 / T2: {result.get('provisional_option_stop_loss')} / {result.get('provisional_option_target_1')} / {result.get('provisional_option_target_2')}",
                    f"OI: {result.get('provisional_option_oi')} | Volume: {result.get('provisional_option_volume')} | Spread: {result.get('provisional_option_spread_pct')}%",
                ])
            lines.append("Do not treat this as a confirmed trade: failed stocks were not ranked.")
        coverage = result.get("scan_coverage", {})
        if coverage:
            lines.append(
                f"Coverage: {coverage.get('processed', 0)}/{coverage.get('expected', 0)} "
                f"| Failed: {coverage.get('failed', 0)}"
            )
        failures = result.get("scan_failures", [])
        if failures:
            lines.append("Failed stocks (symbol / error class):")
            lines.extend(
                f"• {item.get('stock', 'UNKNOWN')} / {item.get('error_type', 'UnknownError')}"
                for item in failures[:10]
            )
            if result.get("scan_failures_truncated"):
                lines.append("Additional failures omitted; see scan artifact.")
    elif status == "DATA_ERROR":
        lines.extend(["", f"Data error: {result.get('error', 'Unknown error')}"])
    elif status == "OUTSIDE_WINDOW":
        lines.extend(["", result.get("message", "Worker ran outside the BTST window.")])
    return "\n".join(lines)


def send_telegram_message(
    result: dict[str, Any],
    *,
    bot_token: str | None = None,
    chat_id: str | None = None,
    session=requests,
) -> bool:
    token = (bot_token if bot_token is not None else os.getenv("TELEGRAM_BOT_TOKEN", "")).strip()
    destination = (chat_id if chat_id is not None else os.getenv("TELEGRAM_CHAT_ID", "")).strip()
    if not token or not destination:
        return False

    url = f"{TELEGRAM_API}/bot{token}/sendMessage"
    payload = {
        "chat_id": destination,
        "text": format_scan_message(result),
        "disable_web_page_preview": True,
    }
    try:
        response = session.post(url, json=payload, timeout=(3, 10))
        response.raise_for_status()
        body = response.json()
    except requests.RequestException as exc:
        raise TelegramNotificationError("Telegram request failed.") from exc
    except (ValueError, TypeError) as exc:
        raise TelegramNotificationError("Telegram returned an invalid response.") from exc

    if not isinstance(body, dict) or body.get("ok") is not True:
        raise TelegramNotificationError("Telegram did not accept the notification.")
    return True
