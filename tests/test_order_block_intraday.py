from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from order_block_intraday import evaluate_order_block, run_order_block_intraday

IST = ZoneInfo("Asia/Kolkata")


def _candles(direction="LONG"):
    index = pd.date_range("2026-12-17 09:00", periods=32, freq="5min", tz=IST)
    rows = [{"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 1000} for _ in index]
    if direction == "LONG":
        rows[-4] = {"open": 100, "high": 101, "low": 97, "close": 98, "volume": 1000}
        rows[-3] = {"open": 98, "high": 104, "low": 97, "close": 103, "volume": 2200}
        rows[-2] = {"open": 102, "high": 103, "low": 101, "close": 102.5, "volume": 1000}
        rows[-1] = {"open": 100.5, "high": 103, "low": 99, "close": 101.5, "volume": 1600}
    else:
        rows[-4] = {"open": 98, "high": 103, "low": 97, "close": 101, "volume": 1000}
        rows[-3] = {"open": 101, "high": 102, "low": 95, "close": 96, "volume": 2200}
        rows[-2] = {"open": 97, "high": 98, "low": 96, "close": 97.5, "volume": 1000}
        rows[-1] = {"open": 99.5, "high": 101, "low": 97, "close": 98.5, "volume": 1600}
    return pd.DataFrame(rows, index=index)


def test_detects_bullish_order_block_retest():
    result = evaluate_order_block(_candles("LONG"), datetime(2026, 12, 17, 12, 0, tzinfo=IST))
    assert result is not None
    assert result["direction"] == "LONG"
    assert result["pattern"] == "BULLISH OB RETEST + BOS"
    assert result["stop_loss"] < result["entry"] < result["target_1"] < result["target_2"]


def test_detects_bearish_order_block_retest():
    result = evaluate_order_block(_candles("SHORT"), datetime(2026, 12, 17, 12, 0, tzinfo=IST))
    assert result is not None
    assert result["direction"] == "SHORT"
    assert result["target_2"] < result["target_1"] < result["entry"] < result["stop_loss"]


def test_market_window_blocks_scanning_before_open():
    class NoCallDhan:
        def quote(self, *args, **kwargs):
            raise AssertionError("Dhan must not be called outside market window")

    result = run_order_block_intraday(
        NoCallDhan(), [{"symbol": "TEST", "security_id": "1", "exchange": "NSE",
                        "exchange_segment": "NSE_EQ", "option_segment": "NSE_FNO"}],
        datetime(2026, 12, 17, 9, 10, tzinfo=IST),
    )
    assert result["status"] == "OUTSIDE_WINDOW"

def test_scans_broader_activity_ranked_universe_and_reports_diagnostics():
    class FakeDhan:
        def __init__(self):
            self.candle_calls = 0

        def quote(self, ids, segment):
            return {"data": {segment: {
                str(sid): {"last_price": 100 + int(sid) / 1000,
                           "previous_close": 100, "volume": 100000 + int(sid)}
                for sid in ids
            }}}

        def intraday(self, *args, **kwargs):
            self.candle_calls += 1
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

    client = FakeDhan()
    universe = [
        {"symbol": f"STOCK{i}", "security_id": str(i + 1), "exchange": "NSE",
         "exchange_segment": "NSE_EQ", "option_segment": "NSE_FNO"}
        for i in range(55)
    ]
    result = run_order_block_intraday(
        client, universe, datetime(2026, 12, 17, 12, 0, tzinfo=IST)
    )
    assert result["status"] == "NO_TRADE"
    assert result["quote_candidates"] == 55
    assert result["scanned_count"] == 48
    assert result["empty_candle_count"] == 48
    assert result["qualified_setups"] == 0
    assert client.candle_calls == 48

