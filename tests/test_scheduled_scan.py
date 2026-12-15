from datetime import datetime as RealDateTime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import scheduled_scan

IST = ZoneInfo("Asia/Kolkata")


def test_worker_refuses_to_run_outside_btst_window(monkeypatch):
    class FixedDateTime:
        @staticmethod
        def now(tz=None):
            return RealDateTime(2026, 12, 14, 14, 0, tzinfo=IST)

    monkeypatch.setattr(scheduled_scan, "datetime", FixedDateTime)
    monkeypatch.setattr(
        scheduled_scan, "load_nse_stock_fno_universe",
        lambda: (_ for _ in ()).throw(AssertionError("Universe must not load outside window.")),
    )

    result = scheduled_scan.run_btst_worker()
    assert result["status"] == "OUTSIDE_WINDOW"


def test_worker_summary_never_calls_stock_only_candidate_a_signal_without_option():
    signal = {
        "symbol": "AAA", "side": "LONG", "entry": 100,
        "stop_loss": 98, "target1": 102, "target2": 103,
    }
    scan_result = SimpleNamespace(
        coverage={"complete": True},
        duration_seconds=12.5,
        diagnostics=[{"Stock": "AAA", "Status": "Data OK"}],
        phase="CONFIRMED",
        strongest_signal=signal,
        option_result={"best": None},
        option_error="No liquid contract",
    )
    output = SimpleNamespace(result=scan_result, quote_count=200)

    summary = scheduled_scan._public_summary(output)
    assert summary["status"] == "NO_TRADE"
    assert summary["option_validation"] == "FAILED"
    assert "option_type" not in summary


def test_worker_summary_includes_contract_only_after_option_validation():
    signal = {
        "symbol": "AAA", "side": "LONG", "entry": 100,
        "stop_loss": 98, "target1": 102, "target2": 103,
    }
    contract = {
        "Type": "CALL", "Strike": 100, "Expiry": "2026-12-31",
        "LTP": 5.5, "BUY (Ask)": 5.6, "SL": 4.76,
        "Target 1": 6.44, "Target 2": 7.28,
        "Spread %": 2.0, "OI": 10000, "Volume": 5000,
    }
    scan_result = SimpleNamespace(
        coverage={"complete": True},
        duration_seconds=12.5,
        diagnostics=[],
        phase="CONFIRMED",
        strongest_signal=signal,
        option_result={"best": contract},
        option_error=None,
    )
    output = SimpleNamespace(result=scan_result, quote_count=200)

    summary = scheduled_scan._public_summary(output)
    assert summary["status"] == "SIGNAL"
    assert summary["stock"] == "AAA"
    assert summary["option_type"] == "CALL"
    assert summary["strike"] == 100



def test_incomplete_scan_never_promotes_candidate_to_signal():
    signal = {
        "symbol": "AAA", "side": "LONG", "entry": 100,
        "stop_loss": 98, "target1": 102, "target2": 103,
    }
    contract = {
        "Type": "CALL", "Strike": 100, "Expiry": "2026-12-31",
        "LTP": 5.5, "BUY (Ask)": 5.6,
    }
    scan_result = SimpleNamespace(
        coverage={"complete": False},
        duration_seconds=12.5,
        diagnostics=[],
        phase="CONFIRMED",
        strongest_signal=signal,
        option_result={"best": contract},
        option_error=None,
    )
    output = SimpleNamespace(result=scan_result, quote_count=200)

    summary = scheduled_scan._public_summary(output)
    assert summary["status"] == "INCOMPLETE_SCAN"
    assert "stock" not in summary
    assert "option_type" not in summary


def test_main_sends_data_error_notification_without_exposing_exception_text(monkeypatch, capsys):
    sent = []
    monkeypatch.setattr(
        scheduled_scan,
        "run_btst_worker",
        lambda: (_ for _ in ()).throw(RuntimeError("request failed with secret-token")),
    )
    monkeypatch.setattr(
        scheduled_scan,
        "send_telegram_message",
        lambda result: sent.append(result.copy()) or True,
    )

    exit_code = scheduled_scan.main()
    output = capsys.readouterr().out

    assert exit_code == 1
    assert len(sent) == 1
    assert sent[0]["status"] == "DATA_ERROR"
    assert "secret-token" not in output
    assert "secret-token" not in sent[0]["error"]


def test_worker_summary_reports_failed_symbols_without_raw_exception_text():
    scan_result = SimpleNamespace(
        coverage={"complete": False, "expected": 2, "processed": 2, "failed": 1},
        duration_seconds=12.5,
        diagnostics=[
            {"Stock": "AAA", "Status": "SCAN ERROR: RuntimeError: token=super-secret"},
            {"Stock": "BBB", "Status": "Data OK"},
        ],
        phase="NORMAL",
        strongest_signal=None,
        option_result=None,
        option_error=None,
    )
    output = SimpleNamespace(result=scan_result, quote_count=2)

    summary = scheduled_scan._public_summary(output)
    assert summary["status"] == "INCOMPLETE_SCAN"
    assert summary["scan_failures"] == [{"stock": "AAA", "error_type": "RuntimeError"}]
    assert "super-secret" not in str(summary)


def test_incomplete_scan_summary_includes_provisional_candidate_not_final_signal():
    signal = {
        "symbol": "AAA", "side": "LONG", "rank_score": 94, "score": 90,
        "entry": 100, "stop_loss": 98, "target1": 102, "target2": 103,
        "reasons": "volume and candle confirmation",
    }
    contract = {
        "Type": "CALL", "Strike": 100, "Expiry": "2026-12-31",
        "LTP": 5.5, "BUY (Ask)": 5.6, "SL": 4.76,
        "Target 1": 6.44, "Target 2": 7.28,
        "Spread %": 2.0, "OI": 10000, "Volume": 5000,
    }
    scan_result = SimpleNamespace(
        coverage={"complete": False, "expected": 3, "processed": 3, "failed": 1},
        duration_seconds=12.5, diagnostics=[], phase="NORMAL",
        strongest_signal=None, option_result=None, option_error=None,
        provisional_signal=signal,
        provisional_option_result={"best": contract},
        provisional_option_error=None,
    )
    output = SimpleNamespace(result=scan_result, quote_count=3)

    summary = scheduled_scan._public_summary(output)
    assert summary["status"] == "INCOMPLETE_SCAN"
    assert summary["provisional_stock"] == "AAA"
    assert summary["provisional_option_type"] == "CALL"
    assert "stock" not in summary
    assert "option_type" not in summary
