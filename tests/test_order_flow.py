from datetime import datetime
from zoneinfo import ZoneInfo

from order_flow import analyze_order_flow

IST = ZoneInfo("Asia/Kolkata")


def _quote(bids, asks, change=1.2):
    return {
        "last_trade_time": datetime.now(IST).isoformat(),
        "net_change_pct": change,
        "depth": {
            "buy": [{"price": 100-i*0.1, "quantity": q} for i, q in enumerate(bids)],
            "sell": [{"price": 100.2+i*0.1, "quantity": q} for i, q in enumerate(asks)],
        },
    }


def test_long_order_flow_aligned_adds_bounded_bonus():
    result = analyze_order_flow(_quote([5000, 3000, 2000], [500, 500, 500]), "LONG")
    assert result["available"] is True
    assert result["aligned"] is True
    assert result["score_bonus"] > 0
    assert result["score_bonus"] <= 6


def test_short_order_flow_aligned():
    result = analyze_order_flow(_quote([500, 500], [5000, 3000], change=-1.0), "SHORT")
    assert result["aligned"] is True
    assert result["conflict"] is False


def test_strong_opposing_depth_and_price_is_conflict():
    result = analyze_order_flow(_quote([500, 500], [8000, 7000], change=-1.0), "LONG")
    assert result["conflict"] is True
    assert result["score_bonus"] == 0


def test_missing_depth_is_neutral_not_exception():
    result = analyze_order_flow({"last_trade_time": datetime.now(IST).isoformat()}, "LONG")
    assert result["available"] is False
    assert result["score_bonus"] == 0
    assert result["conflict"] is False


def test_stale_depth_is_neutral():
    result = analyze_order_flow({
        "last_trade_time": "01/01/1980 00:00:00",
        "depth": {"buy": [{"price": 100, "quantity": 1000}], "sell": [{"price": 101, "quantity": 100}]},
    }, "LONG")
    assert result["available"] is False
    assert result["score_bonus"] == 0
