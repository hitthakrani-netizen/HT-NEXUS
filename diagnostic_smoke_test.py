"""Live connectivity smoke test for HT NEXUS (never creates a trade signal)."""
from __future__ import annotations

import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

from fno_universe import load_nse_stock_fno_universe
from market_data import DhanDataClient, generate_access_token
from telegram_notifier import send_telegram_message

IST = ZoneInfo("Asia/Kolkata")


def main() -> int:
    checks = {}
    errors = []
    client_id = os.getenv("DHAN_CLIENT_ID", "").strip()
    pin = os.getenv("DHAN_PIN", "").strip()
    totp_secret = os.getenv("DHAN_TOTP_SECRET", "").strip()
    access_token = os.getenv("DHAN_ACCESS_TOKEN", "").strip()

    try:
        if not client_id:
            raise RuntimeError("DHAN_CLIENT_ID is missing")
        if pin and totp_secret:
            access_token = str(
                generate_access_token(client_id, pin, totp_secret).get("accessToken", "")
            ).strip()
        if not access_token:
            raise RuntimeError("No current Dhan access token or automatic-login secrets")
        client = DhanDataClient(client_id, access_token)
        profile = client.profile()
        checks["dhan_profile"] = "PASS"
        checks["dhan_client_match"] = (
            "PASS" if str(profile.get("dhanClientId", "")).strip() == client_id else "FAIL"
        )
        if checks["dhan_client_match"] != "PASS":
            raise RuntimeError("Dhan profile Client ID does not match configured Client ID")

        universe = load_nse_stock_fno_universe()
        checks["fno_universe"] = "PASS"
        checks["fno_stock_count"] = len(universe)
        if not universe:
            raise RuntimeError("NSE stock F&O universe is empty")

        sample = universe[:10]
        quote = client.quote([row["security_id"] for row in sample], "NSE_EQ")
        segment = (quote.get("data") or {}).get("NSE_EQ", {})
        if not isinstance(segment, dict) or not segment:
            raise RuntimeError("Dhan NSE_EQ quote endpoint returned no usable quote rows")
        checks["dhan_nse_eq_quote"] = "PASS"
        checks["quote_rows"] = len(segment)

    except Exception as exc:
        checks["dhan_and_universe"] = "FAIL"
        errors.append(f"{type(exc).__name__}: {str(exc)[:240]}")

    result = {
        "strategy": "MORNING_NIFTY_SNIPER",
        "generated_at_ist": datetime.now(IST).isoformat(),
        "status": "NO_TRADE",
        "reason": "SYSTEM DIAGNOSTIC ONLY — no market scan and no trade signal were generated. "
                  + "; ".join(f"{key}={value}" for key, value in checks.items())
                  + ("; ERROR: " + " | ".join(errors) if errors else "; Dhan, F&O universe and quote connectivity passed."),
    }
    try:
        delivered = send_telegram_message(result)
        checks["telegram_delivery"] = "PASS" if delivered else "FAIL_NOT_CONFIGURED"
        if not delivered:
            errors.append("Telegram bot token or chat ID is missing")
    except Exception as exc:
        checks["telegram_delivery"] = "FAIL"
        errors.append(f"Telegram {type(exc).__name__}: {str(exc)[:180]}")

    print(json.dumps({"checks": checks, "errors": errors, "notification": checks.get("telegram_delivery")}, ensure_ascii=False))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
