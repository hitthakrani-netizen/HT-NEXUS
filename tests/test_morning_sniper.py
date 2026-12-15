from telegram_notifier import format_scan_message


def test_morning_sniper_message_is_separate_and_contains_option_risk_levels():
    message = format_scan_message({
        "strategy": "MORNING_NIFTY_SNIPER",
        "status": "SIGNAL",
        "generated_at_ist": "2026-12-16T09:35:05+05:30",
        "direction": "CALL",
        "strike": 26000,
        "expiry": "2026-12-17",
        "option_ltp": 120.0,
        "entry": 121.0,
        "stop_loss": 102.85,
        "target_1": 139.15,
        "target_2": 157.3,
        "spot": 25980.0,
        "candle_time": "2026-12-16T09:25:00+05:30",
        "relative_volume": 1.45,
        "oi": 100000,
        "option_volume": 50000,
        "spread_pct": 2.5,
        "quote_age_seconds": 3.0,
    })
    assert "NIFTY MORNING SNIPER (5M)" in message
    assert "BUY NIFTY 26000 CALL" in message
    assert "Stop Loss: 102.85" in message
    assert "Target 2: 157.3" in message
    assert "BTST SCANNER" not in message


def test_morning_sniper_no_trade_message_explains_reason():
    message = format_scan_message({
        "strategy": "MORNING_NIFTY_SNIPER",
        "status": "NO_TRADE",
        "reason": "Volume confirmation missing.",
    })
    assert "NO_TRADE" in message
    assert "Volume confirmation missing." in message
