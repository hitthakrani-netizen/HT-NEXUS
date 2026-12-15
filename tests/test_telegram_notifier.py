from types import SimpleNamespace

import pytest
import requests

from telegram_notifier import (
    TelegramNotificationError,
    format_scan_message,
    send_telegram_message,
)


class FakeResponse:
    def __init__(self, body=None, error=None):
        self.body = body or {"ok": True}
        self.error = error

    def raise_for_status(self):
        if self.error:
            raise self.error

    def json(self):
        return self.body


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def post(self, url, *, json, timeout):
        self.calls.append((url, json, timeout))
        return self.response


def test_signal_message_contains_validated_option_details():
    message = format_scan_message({
        "status": "SIGNAL",
        "generated_at_ist": "2026-12-14T15:20:00+05:30",
        "stock": "AAA",
        "direction": "LONG",
        "option_type": "CALL",
        "strike": 100,
        "expiry": "2026-12-31",
        "option_ltp": 5.5,
        "option_buy_ask": 5.6,
        "option_stop_loss": 4.7,
        "option_target_1": 6.4,
        "option_target_2": 7.2,
        "option_oi": 10000,
        "option_volume": 5000,
        "option_spread_pct": 2.0,
    })
    assert "AAA" in message
    assert "CALL" in message
    assert "Strike: 100" in message
    assert "Target 2: 7.2" in message
    assert "no orders placed" in message.lower()


def test_missing_credentials_skips_notification_without_network_call():
    session = FakeSession(FakeResponse())
    assert send_telegram_message({}, bot_token="", chat_id="", session=session) is False
    assert session.calls == []


def test_sends_telegram_message_with_timeout_and_chat_id():
    session = FakeSession(FakeResponse())
    assert send_telegram_message(
        {"status": "NO_TRADE"},
        bot_token="test-token",
        chat_id="12345",
        session=session,
    ) is True
    url, payload, timeout = session.calls[0]
    assert url.endswith("/bottest-token/sendMessage")
    assert payload["chat_id"] == "12345"
    assert "NO_TRADE" in payload["text"]
    assert timeout == (3, 10)


def test_telegram_api_rejection_is_reported_without_token_in_error():
    session = FakeSession(FakeResponse({"ok": False, "description": "Unauthorized"}))
    with pytest.raises(TelegramNotificationError) as exc:
        send_telegram_message(
            {},
            bot_token="secret-token",
            chat_id="12345",
            session=session,
        )
    assert "secret-token" not in str(exc.value)


def test_http_error_is_converted_to_safe_notification_error():
    session = FakeSession(FakeResponse(error=requests.HTTPError("bad response")))
    with pytest.raises(TelegramNotificationError, match="request failed"):
        send_telegram_message(
            {},
            bot_token="secret-token",
            chat_id="12345",
            session=session,
        )


def test_incomplete_scan_message_labels_candidate_provisional_and_not_final():
    message = format_scan_message({
        "status": "INCOMPLETE_SCAN",
        "generated_at_ist": "2026-12-15T15:20:00+05:30",
        "scan_coverage": {"processed": 218, "expected": 218, "failed": 14},
        "provisional_stock": "AAA",
        "provisional_direction": "LONG",
        "provisional_rank_score": 94,
        "provisional_setup_score": 90,
        "provisional_entry": 100,
        "provisional_stop_loss": 98,
        "provisional_target_1": 102,
        "provisional_target_2": 103,
        "provisional_option_type": "CALL",
        "provisional_strike": 100,
        "provisional_expiry": "2026-12-31",
        "provisional_option_ltp": 5.5,
        "provisional_option_buy_ask": 5.6,
        "provisional_option_stop_loss": 4.76,
        "provisional_option_target_1": 6.44,
        "provisional_option_target_2": 7.28,
        "provisional_option_oi": 10000,
        "provisional_option_volume": 5000,
        "provisional_option_spread_pct": 2.0,
    })
    assert "PROVISIONAL CANDIDATE" in message
    assert "AAA" in message
    assert "CALL 100" in message
    assert "NOT A FINAL TRADE SIGNAL" in message
