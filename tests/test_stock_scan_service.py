from datetime import datetime
from zoneinfo import ZoneInfo

from stock_scan_service import scan_one_stock, _now_ist

IST = ZoneInfo("Asia/Kolkata")


class _Client:
    client_id = "test-client"
    access_token = "test-token"


def test_stock_service_excludes_missing_live_quote_without_fetching_candles():
    def forbidden_factory(*args):
        raise AssertionError("Dhan client should not be created for a missing quote.")

    diagnostic, signal = scan_one_stock(
        {"symbol": "AAA", "security_id": "1"},
        live_quotes={},
        live_quote_errors={"AAA": "DATA ERROR: missing quote"},
        client=_Client(),
        client_factory=forbidden_factory,
        daily_candles_loader=lambda *args: None,
        lookback_days=20,
        daily_start=datetime(2026, 11, 1).date(),
        interval=1,
        strategy="BTST",
        scan_started_at=datetime(2026, 12, 14, 15, 16, tzinfo=IST),
        stock_context={},
        nse_snapshot={},
    )

    assert signal is None
    assert diagnostic["Stock"] == "AAA"
    assert diagnostic["Status"].startswith("Rejected: no fresh NSE_EQ live quote")


def test_stock_service_normalizes_naive_clock_to_ist():
    current = _now_ist(lambda: datetime(2026, 12, 14, 15, 20))
    assert current.tzinfo is not None
    assert current.utcoffset().total_seconds() == 19800
