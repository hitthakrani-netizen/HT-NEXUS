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



def test_worker_exception_marks_scan_incomplete_and_withholds_candidate():
    def broken_worker(item):
        if item["symbol"] == "AAA":
            raise RuntimeError("temporary Dhan failure")
        return {"Stock": "BBB", "Status": "Data OK"}, None

    result = run_scan(
        universe=[{"symbol": "AAA"}, {"symbol": "BBB"}],
        strategy="SWING",
        interval=5,
        scan_started_at=datetime(2026, 12, 14, 11, 0, tzinfo=IST),
        scan_one_stock=broken_worker,
        live_quote_validator=_ok_quote,
        clock=lambda: datetime(2026, 12, 14, 11, 0, 5, tzinfo=IST),
    )

    assert result.coverage["complete"] is False
    assert result.signals == []
    assert any("RuntimeError: temporary Dhan failure" in row["Status"] for row in result.diagnostics)


def test_btst_withholds_signal_if_option_validation_finishes_after_deadline():
    clock_values = iter([
        datetime(2026, 12, 14, 15, 17, tzinfo=IST),  # all stock workers finished
        datetime(2026, 12, 14, 15, 30, tzinfo=IST),  # option validation finished late
    ])
    original_candidate = {
        "symbol": "AAA",
        "side": "LONG",
        "rank_score": 90,
        "score": 90,
        "risk_reward": 1.5,
        "signal_time": "2026-12-14 15:15:00+05:30",
        "_live_quote": {"last_price": 100},
    }

    result = run_scan(
        universe=[{"symbol": "AAA"}],
        strategy="BTST",
        interval=1,
        scan_started_at=datetime(2026, 12, 14, 15, 16, tzinfo=IST),
        scan_one_stock=lambda item: ({"Stock": "AAA", "Status": "Data OK"}, original_candidate),
        live_quote_validator=_ok_quote,
        option_validator=lambda signal: {"best": {"Type": "CALL", "Strike": 100}},
        clock=lambda: next(clock_values),
    )

    assert result.phase == "OUTSIDE_WINDOW"
    assert result.signals == []
    assert result.option_result is None
    assert "_live_quote" in original_candidate


def test_engine_marks_missing_liquid_option_as_no_trade_error():
    result = run_scan(
        universe=[{"symbol": "AAA"}],
        strategy="SWING",
        interval=5,
        scan_started_at=datetime(2026, 12, 14, 11, 0, tzinfo=IST),
        scan_one_stock=lambda item: (
            {"Stock": "AAA", "Status": "Data OK"},
            {"symbol": "AAA", "rank_score": 95, "score": 90, "_live_quote": {}},
        ),
        live_quote_validator=_ok_quote,
        option_validator=lambda signal: {"best": None, "calls": [], "puts": []},
        clock=lambda: datetime(2026, 12, 14, 11, 0, 5, tzinfo=IST),
    )

    assert len(result.signals) == 1  # stock candidate retained for diagnostics
    assert result.option_error == "No option contract passed the live liquidity and quote checks."



def test_engine_rechecks_underlying_quote_after_option_chain_latency():
    clock_values = iter([
        datetime(2026, 12, 14, 11, 0, 5, tzinfo=IST),
        datetime(2026, 12, 14, 11, 3, 30, tzinfo=IST),
    ])

    def quote_validator(candidate, quote, now):
        if now.minute >= 3:
            return False, "quote exceeded maximum age"
        return True, "fresh"

    result = run_scan(
        universe=[{"symbol": "AAA"}],
        strategy="SWING",
        interval=5,
        scan_started_at=datetime(2026, 12, 14, 11, 0, tzinfo=IST),
        scan_one_stock=lambda item: (
            {"Stock": "AAA", "Status": "Data OK"},
            {"symbol": "AAA", "rank_score": 95, "score": 90, "_live_quote": {"last_price": 100}},
        ),
        live_quote_validator=quote_validator,
        option_validator=lambda signal: {"best": {"Type": "CALL", "Strike": 100}},
        clock=lambda: next(clock_values),
    )

    assert result.signals == []
    assert result.option_result is None
    assert "final freshness validation" in result.option_error


def test_incomplete_scan_keeps_best_fully_assessed_candidate_as_provisional_only():
    universe = [{"symbol": "AAA"}, {"symbol": "BBB"}, {"symbol": "CCC"}]

    def scan_one(item):
        if item["symbol"] == "CCC":
            return {"Stock": "CCC", "Status": "SCAN ERROR: Dhan timeout"}, None
        score = 88 if item["symbol"] == "AAA" else 96
        return (
            {"Stock": item["symbol"], "Status": "Data OK"},
            {"symbol": item["symbol"], "side": "LONG", "rank_score": score,
             "score": score, "entry": 100, "_live_quote": {"last_price": 100}},
        )

    result = run_scan(
        universe=universe,
        strategy="SWING",
        interval=5,
        scan_started_at=datetime(2026, 12, 14, 11, 0, tzinfo=IST),
        scan_one_stock=scan_one,
        live_quote_validator=_ok_quote,
        option_validator=lambda signal: {"best": {"Type": "CALL", "Strike": 100}},
        clock=lambda: datetime(2026, 12, 14, 11, 0, 5, tzinfo=IST),
    )

    assert result.coverage["complete"] is False
    assert result.signals == []
    assert result.provisional_signal["symbol"] == "BBB"
    assert result.provisional_option_result["best"]["Type"] == "CALL"
