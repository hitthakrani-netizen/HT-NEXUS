from datetime import datetime
from zoneinfo import ZoneInfo

from scanner_engine import run_scan

IST = ZoneInfo("Asia/Kolkata")


def _ok_quote(candidate, quote, now):
    return True, "ok"


def test_engine_runs_universe_and_returns_only_strongest():
    universe = [{"symbol": "AAA"}, {"symbol": "BBB"}]

    def scan_one(item):
        score = 82 if item["symbol"] == "AAA" else 91
        return (
            {"Stock": item["symbol"], "Status": "Data OK"},
            {
                "symbol": item["symbol"],
                "rank_score": score,
                "score": score,
                "_live_quote": {"last_price": 100},
            },
        )

    result = run_scan(
        universe=universe,
        strategy="SWING",
        interval=5,
        scan_started_at=datetime(2026, 12, 14, 11, 0, tzinfo=IST),
        scan_one_stock=scan_one,
        live_quote_validator=_ok_quote,
        clock=lambda: datetime(2026, 12, 14, 11, 0, 5, tzinfo=IST),
    )

    assert result.coverage["complete"] is True
    assert len(result.signals) == 1
    assert result.signals[0]["symbol"] == "BBB"
    assert "_live_quote" not in result.signals[0]


def test_engine_withholds_signal_when_universe_scan_is_incomplete():
    universe = [{"symbol": "AAA"}, {"symbol": "BBB"}]

    def scan_one(item):
        if item["symbol"] == "AAA":
            return {"Stock": "AAA", "Status": "Data OK"}, {
                "symbol": "AAA", "rank_score": 99, "_live_quote": {}
            }
        return {"Stock": "BBB", "Status": "SCAN ERROR: API unavailable"}, None

    result = run_scan(
        universe=universe,
        strategy="SWING",
        interval=5,
        scan_started_at=datetime(2026, 12, 14, 11, 0, tzinfo=IST),
        scan_one_stock=scan_one,
        live_quote_validator=_ok_quote,
        clock=lambda: datetime(2026, 12, 14, 11, 0, 5, tzinfo=IST),
    )

    assert result.coverage["complete"] is False
    assert result.signals == []
    assert any(row["Stock"] == "SCAN INTEGRITY" for row in result.diagnostics)


def test_engine_rejects_unsupported_strategy():
    try:
        run_scan(
            universe=[{"symbol": "AAA"}],
            strategy="OPTIONS",
            interval=5,
            scan_started_at=datetime(2026, 12, 14, 11, 0, tzinfo=IST),
            scan_one_stock=lambda item: ({"Stock": "AAA", "Status": "Data OK"}, None),
            live_quote_validator=_ok_quote,
        )
    except ValueError as exc:
        assert "Only BTST and SWING" in str(exc)
    else:
        raise AssertionError("Unsupported strategy should fail.")
