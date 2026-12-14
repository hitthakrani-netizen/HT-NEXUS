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



def test_main_sends_telegram_notification_for_data_error(monkeypatch, capsys):
    sent = []

    def fail_scan():
        raise RuntimeError("Missing DHAN_CLIENT_ID environment variable.")

    monkeypatch.setattr(scheduled_scan, "run_btst_worker", fail_scan)
    monkeypatch.setattr(
        scheduled_scan, "send_telegram_message",
        lambda result: sent.append(result.copy()) or True,
    )

    exit_code = scheduled_scan.main()
    output = capsys.readouterr().out

    assert exit_code == 1
    assert len(sent) == 1
    assert sent[0]["status"] == "DATA_ERROR"
    assert sent[0]["notification"] == "SENT"
    assert '"status": "DATA_ERROR"' in output
