from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

import scan_runner

IST = ZoneInfo("Asia/Kolkata")


class _DhanClient:
    client_id = "test-client"
    access_token = "test-token"

    def quote(self, security_ids, segment):
        assert security_ids == ["100"]
        assert segment == "NSE_EQ"
        return {"data": {"NSE_EQ": {}}}


class _NSE:
    def most_active_underlying(self):
        return pd.DataFrame()

    def volume_gainers(self):
        return pd.DataFrame()

    def oi_spurts(self):
        return pd.DataFrame()


def test_runner_connects_quote_worker_engine_and_option_validation(monkeypatch):
    monkeypatch.setattr(
        scan_runner, "extract_dhan_nse_eq_quotes",
        lambda payload, universe, now: (
            {"AAA": {"last_price": 100, "last_trade_time": now.isoformat(), "volume": 1000}},
            {},
        ),
    )
    monkeypatch.setattr(
        scan_runner, "scan_one_stock",
        lambda item, **kwargs: (
            {"Stock": "AAA", "Status": "Data OK"},
            {
                "symbol": "AAA", "side": "LONG", "strategy": "SWING",
                "entry": 100, "stop_loss": 98, "target": 104,
                "target1": 102, "target2": 103, "risk_reward": 2,
                "rank_score": 92, "score": 90, "_live_quote": {"last_price": 100},
            },
        ),
    )
    monkeypatch.setattr(
        scan_runner, "apply_live_quote_to_signal",
        lambda candidate, quote, now=None: (True, "fresh"),
    )
    monkeypatch.setattr(
        scan_runner, "scan_stock_option_chain",
        lambda client, symbol, security_id, bias, strategy, **kwargs: {
            "symbol": symbol, "best": {"Type": "CALL", "Strike": 100},
        },
    )

    output = scan_runner.run_stock_scan(
        client=_DhanClient(),
        universe=[{"symbol": "AAA", "security_id": "100", "fno_security_id": "100"}],
        strategy="SWING",
        interval=5,
        lookback_days=20,
        daily_lookback_days=500,
        scan_started_at=datetime(2026, 12, 14, 11, 0, tzinfo=IST),
        client_factory=lambda *args: None,
        nse_client_factory=_NSE,
        clock=lambda: datetime(2026, 12, 14, 11, 0, 5, tzinfo=IST),
    )

    assert output.result.coverage["complete"] is True
    assert output.result.strongest_signal["symbol"] == "AAA"
    assert output.result.option_result["best"]["Type"] == "CALL"
    assert output.quote_count == 1


def test_runner_rejects_empty_universe_before_broker_request():
    with pytest.raises(ValueError, match="universe is empty"):
        scan_runner.run_stock_scan(
            client=_DhanClient(),
            universe=[],
            strategy="SWING",
            interval=5,
            lookback_days=20,
            daily_lookback_days=500,
            scan_started_at=datetime(2026, 12, 14, 11, 0, tzinfo=IST),
        )
