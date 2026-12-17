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
        return {"data": {"NSE_EQ": {"100": {"last_price": 100}}}}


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



def test_runner_scans_both_exchanges_and_ranks_the_strongest_candidate(monkeypatch):
    class BothExchangeClient:
        client_id = "test-client"
        access_token = "test-token"
        def __init__(self):
            self.segments = []
        def quote(self, security_ids, segment):
            self.segments.append(segment)
            return {"data": {segment: {str(sid): {"last_price": 100} for sid in security_ids}}}

    client = BothExchangeClient()
    universe = [
        {"symbol": "AAA", "security_id": "100", "exchange": "NSE",
         "exchange_segment": "NSE_EQ", "option_segment": "NSE_FNO", "scan_key": "NSE:AAA"},
        {"symbol": "AAA", "security_id": "200", "exchange": "BSE",
         "exchange_segment": "BSE_EQ", "option_segment": "BSE_FNO", "scan_key": "BSE:AAA"},
    ]
    monkeypatch.setattr(
        scan_runner, "extract_dhan_nse_eq_quotes",
        lambda payload, universe, now: (
            {
                "NSE:AAA": {"last_price": 100, "last_trade_time": now.isoformat(), "volume": 1000},
                "BSE:AAA": {"last_price": 100, "last_trade_time": now.isoformat(), "volume": 2000},
            }, {}
        ),
    )
    def fake_scan(item, **kwargs):
        score = 95 if item["exchange"] == "BSE" else 85
        return (
            {"Stock": item["symbol"], "Exchange": item["exchange"], "Status": "Data OK"},
            {"symbol": item["symbol"], "exchange": item["exchange"], "side": "LONG",
             "strategy": "SWING", "entry": 100, "atr": 1, "stop_loss": 98,
             "target": 104, "target1": 102, "target2": 103, "risk_reward": 2,
             "rank_score": score, "score": score, "_live_quote": {"last_price": 100}},
        )
    monkeypatch.setattr(scan_runner, "scan_one_stock", fake_scan)
    monkeypatch.setattr(scan_runner, "apply_live_quote_to_signal", lambda *args, **kwargs: (True, "fresh"))
    option_segments = []
    def fake_options(client, symbol, security_id, bias, strategy, **kwargs):
        option_segments.append(kwargs.get("option_segment"))
        return {"symbol": symbol, "best": {"Type": "CALL", "Strike": 100}}
    monkeypatch.setattr(scan_runner, "scan_stock_option_chain", fake_options)

    output = scan_runner.run_stock_scan(
        client=client, universe=universe, strategy="SWING", interval=5,
        lookback_days=20, daily_lookback_days=500,
        scan_started_at=datetime(2026, 12, 14, 11, 0, tzinfo=IST),
        client_factory=lambda *args: None, nse_client_factory=_NSE,
        clock=lambda: datetime(2026, 12, 14, 11, 0, 5, tzinfo=IST),
    )
    assert set(client.segments) == {"NSE_EQ", "BSE_EQ"}
    assert output.result.coverage["complete"] is True
    assert output.result.strongest_signal["exchange"] == "BSE"
    assert option_segments == ["BSE_FNO"]
    assert output.quote_count == 2


def test_runner_falls_back_to_nse_when_bse_quote_endpoint_fails(monkeypatch):
    class FallbackClient:
        client_id = "test-client"
        access_token = "test-token"
        def quote(self, security_ids, segment):
            if segment == "BSE_EQ":
                raise RuntimeError("BSE quote endpoint unavailable")
            return {"data": {"NSE_EQ": {"100": {"last_price": 100}}}}

    universe = [
        {"symbol": "AAA", "security_id": "100", "exchange": "NSE",
         "exchange_segment": "NSE_EQ", "scan_key": "NSE:AAA"},
        {"symbol": "BBB", "security_id": "200", "exchange": "BSE",
         "exchange_segment": "BSE_EQ", "scan_key": "BSE:BBB"},
    ]
    monkeypatch.setattr(
        scan_runner, "extract_dhan_nse_eq_quotes",
        lambda payload, universe, now: (
            {"NSE:AAA": {"last_price": 100, "last_trade_time": now.isoformat(), "volume": 1000}}, {}
        ),
    )
    monkeypatch.setattr(
        scan_runner, "scan_one_stock",
        lambda item, **kwargs: (
            {"Stock": item["symbol"], "Status": "Data OK"},
            {"symbol": item["symbol"], "exchange": item["exchange"], "side": "LONG",
             "rank_score": 90, "score": 90, "entry": 100, "atr": 1,
             "stop_loss": 98, "target": 104, "target1": 102, "target2": 103,
             "risk_reward": 2, "_live_quote": {"last_price": 100}},
        ),
    )
    monkeypatch.setattr(scan_runner, "apply_live_quote_to_signal", lambda *args, **kwargs: (True, "fresh"))
    monkeypatch.setattr(
        scan_runner, "scan_stock_option_chain",
        lambda *args, **kwargs: {"best": {"Type": "CALL", "Strike": 100}},
    )
    output = scan_runner.run_stock_scan(
        client=FallbackClient(), universe=universe, strategy="SWING", interval=5,
        lookback_days=20, daily_lookback_days=500,
        scan_started_at=datetime(2026, 12, 14, 11, 0, tzinfo=IST),
        client_factory=lambda *args: None, nse_client_factory=_NSE,
        clock=lambda: datetime(2026, 12, 14, 11, 0, 5, tzinfo=IST),
    )
    assert output.result.coverage["complete"] is True
    assert output.result.strongest_signal["exchange"] == "NSE"
    assert output.exchange_coverage["BSE_EQ"]["status"] == "FALLBACK"
