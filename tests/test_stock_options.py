from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from stock_options import scan_stock_option_chain


IST = ZoneInfo("Asia/Kolkata")


def _leg(delta=0.55):
    return {
        "top_bid_price": 100.0,
        "top_ask_price": 102.0,
        "last_price": 101.0,
        "volume": 5000,
        "oi": 25000,
        "top_bid_quantity": 1200,
        "top_ask_quantity": 900,
        "greeks": {"delta": delta},
        "previous_oi": 20000,
        "previous_volume": 4000,
        "previous_close_price": 96.0,
        "security_id": 98765,
    }


class FakeDhan:
    def __init__(self, chain, expiries=None, quotes=None):
        self.chain = chain
        self.expiries = expiries
        self.quotes = quotes
        self.expiry_calls = []
        self.chain_calls = []
        self.quote_calls = []

    def option_expiries(self, security_id, segment):
        self.expiry_calls.append((security_id, segment))
        return self.expiries or [(datetime.now(IST).date() + timedelta(days=7)).isoformat()]

    def option_chain(self, security_id, expiry, segment):
        self.chain_calls.append((security_id, expiry, segment))
        return self.chain

    def quote(self, security_ids, segment):
        self.quote_calls.append((list(security_ids), segment))
        if self.quotes is not None:
            return self.quotes
        trade_time = datetime.now(IST).strftime("%d/%m/%Y %H:%M:%S")
        return {
            "status": "success",
            "data": {
                segment: {
                    str(security_id): {
                        "last_price": 101.5,
                        "last_trade_time": trade_time,
                        "volume": 7000,
                        "oi": 30000,
                        "depth": {
                            "buy": [{"price": 101.0, "quantity": 1500}],
                            "sell": [{"price": 102.0, "quantity": 1200}],
                        },
                    }
                    for security_id in security_ids
                }
            },
        }


def test_stock_option_chain_uses_equity_underlying_and_selects_call(monkeypatch):
    monkeypatch.setattr("stock_options.time.sleep", lambda _: None)
    client = FakeDhan({"data": {"last_price": 1000, "oc": {
        "1000": {"ce": _leg(), "pe": _leg(-0.55)}
    }}})
    result = scan_stock_option_chain(client, "RELIANCE", 2885, "LONG")
    assert client.expiry_calls[0] == (2885, "NSE_EQ")
    assert client.chain_calls[0][0] == 2885
    assert client.chain_calls[0][2] == "NSE_EQ"
    assert result["best"]["Type"] == "CALL"
    assert result["best"]["Strike"] == 1000.0
    assert result["best"]["BUY (Ask)"] == 102.0
    assert result["best"]["LTP"] == 101.5
    assert result["best"]["OI"] == 30000
    assert result["best"]["Volume"] == 7000
    assert result["best"]["Bid Qty"] == 1500
    assert result["best"]["Ask Qty"] == 1200
    assert result["best"]["Quote Source"] == "Dhan NSE_FNO /marketfeed/quote"
    assert result["best"]["Quote Age (s)"] >= 0
    assert client.quote_calls[0][1] == "NSE_FNO"
    assert len(client.quote_calls) == 1


def test_stock_option_chain_selects_put_for_short_bias(monkeypatch):
    monkeypatch.setattr("stock_options.time.sleep", lambda _: None)
    client = FakeDhan({"data": {"last_price": 1000, "oc": {
        "1000": {"ce": _leg(), "pe": _leg(-0.55)}
    }}})
    result = scan_stock_option_chain(client, "RELIANCE", 2885, "SHORT")
    assert result["best"]["Type"] == "PUT"


def test_stock_option_chain_returns_no_best_when_liquidity_fails(monkeypatch):
    monkeypatch.setattr("stock_options.time.sleep", lambda _: None)
    illiquid = _leg()
    illiquid.update({"top_bid_quantity": 0, "volume": 0})
    client = FakeDhan({"data": {"last_price": 1000, "oc": {
        "1000": {"ce": illiquid, "pe": illiquid}
    }}})
    result = scan_stock_option_chain(client, "RELIANCE", 2885, "LONG")
    assert result["best"] is None



def test_btst_skips_expiry_today(monkeypatch):
    monkeypatch.setattr("stock_options.time.sleep", lambda _: None)
    today = datetime.now(IST).date()
    client = FakeDhan(
        {"data": {"last_price": 1000, "oc": {"1000": {"ce": _leg(), "pe": _leg(-0.55)}}}},
        expiries=[today.isoformat(), (today + timedelta(days=1)).isoformat(), (today + timedelta(days=7)).isoformat()],
    )
    result = scan_stock_option_chain(client, "RELIANCE", 2885, "LONG", strategy="BTST")
    assert result["expiry"] == (today + timedelta(days=7)).isoformat()
    assert client.chain_calls[0][1] == result["expiry"]


def test_swing_skips_expiry_inside_three_session_buffer(monkeypatch):
    monkeypatch.setattr("stock_options.time.sleep", lambda _: None)
    today = datetime.now(IST).date()
    client = FakeDhan(
        {"data": {"last_price": 1000, "oc": {"1000": {"ce": _leg(), "pe": _leg(-0.55)}}}},
        expiries=[
            (today + timedelta(days=3)).isoformat(),
            (today + timedelta(days=7)).isoformat(),
        ],
    )
    result = scan_stock_option_chain(client, "RELIANCE", 2885, "LONG", strategy="SWING")
    assert result["expiry"] == (today + timedelta(days=7)).isoformat()


def test_swing_refuses_near_expiry_when_no_safe_contract_exists():
    today = datetime.now(IST).date()
    client = FakeDhan(
        {"data": {"last_price": 1000, "oc": {"1000": {"ce": _leg(), "pe": _leg(-0.55)}}}},
        expiries=[(today + timedelta(days=2)).isoformat()],
    )
    try:
        scan_stock_option_chain(client, "RELIANCE", 2885, "LONG", strategy="SWING")
        assert False, "expected no safe expiry"
    except ValueError as exc:
        assert "no stock-option expiry remains" in str(exc)


def test_stock_option_chain_rejects_call_with_negative_delta(monkeypatch):
    monkeypatch.setattr("stock_options.time.sleep", lambda _: None)
    wrong_call = _leg(-0.55)
    client = FakeDhan({"data": {"last_price": 1000, "oc": {
        "1000": {"ce": wrong_call, "pe": _leg(-0.55)}
    }}})
    result = scan_stock_option_chain(client, "RELIANCE", 2885, "LONG")
    assert result["calls"] == []
    assert result["best"] is None


def test_stock_option_chain_rejects_put_with_positive_delta(monkeypatch):
    monkeypatch.setattr("stock_options.time.sleep", lambda _: None)
    wrong_put = _leg(0.55)
    client = FakeDhan({"data": {"last_price": 1000, "oc": {
        "1000": {"ce": _leg(0.55), "pe": wrong_put}
    }}})
    result = scan_stock_option_chain(client, "RELIANCE", 2885, "SHORT")
    assert result["puts"] == []
    assert result["best"] is None



def test_stock_option_chain_rejects_stale_option_marketfeed_quote(monkeypatch):
    monkeypatch.setattr("stock_options.time.sleep", lambda _: None)
    stale_payload = {
        "status": "success",
        "data": {
            "NSE_FNO": {
                "98765": {
                    "last_price": 101.0,
                    "last_trade_time": "01/01/1980 00:00:00",
                    "volume": 5000,
                    "oi": 25000,
                    "depth": {
                        "buy": [{"price": 100.0, "quantity": 1200}],
                        "sell": [{"price": 102.0, "quantity": 900}],
                    },
                }
            }
        },
    }
    client = FakeDhan(
        {"data": {"last_price": 1000, "oc": {"1000": {"ce": _leg(), "pe": _leg(-0.55)}}}},
        quotes=stale_payload,
    )
    result = scan_stock_option_chain(client, "RELIANCE", 2885, "LONG")
    assert result["best"] is None
    assert result["calls"] == []


def test_stock_option_chain_rejects_option_quote_without_two_sided_depth(monkeypatch):
    monkeypatch.setattr("stock_options.time.sleep", lambda _: None)
    no_ask = {
        "status": "success",
        "data": {
            "NSE_FNO": {
                "98765": {
                    "last_price": 101.0,
                    "last_trade_time": datetime.now(IST).strftime("%d/%m/%Y %H:%M:%S"),
                    "volume": 5000,
                    "oi": 25000,
                    "depth": {
                        "buy": [{"price": 100.0, "quantity": 1200}],
                        "sell": [],
                    },
                }
            }
        },
    }
    client = FakeDhan(
        {"data": {"last_price": 1000, "oc": {"1000": {"ce": _leg(), "pe": _leg(-0.55)}}}},
        quotes=no_ask,
    )
    result = scan_stock_option_chain(client, "RELIANCE", 2885, "LONG")
    assert result["best"] is None


def test_stock_option_chain_fails_closed_when_option_quote_segment_is_missing(monkeypatch):
    monkeypatch.setattr("stock_options.time.sleep", lambda _: None)
    client = FakeDhan(
        {"data": {"last_price": 1000, "oc": {"1000": {"ce": _leg(), "pe": _leg(-0.55)}}}},
        quotes={"status": "success", "data": {"NSE_EQ": {}}},
    )
    try:
        scan_stock_option_chain(client, "RELIANCE", 2885, "LONG")
        assert False, "expected missing NSE_FNO quote segment to fail closed"
    except ValueError as exc:
        assert "missing data.NSE_FNO" in str(exc)



def test_stock_option_chain_checks_beyond_top_five_for_a_fresh_contract(monkeypatch):
    monkeypatch.setattr("stock_options.time.sleep", lambda _: None)
    now_text = datetime.now(IST).strftime("%d/%m/%Y %H:%M:%S")
    option_legs = {}
    market_quotes = {}
    expected_ids = []
    for index in range(6):
        security_id = 98765 + index
        expected_ids.append(security_id)
        leg = _leg()
        leg["security_id"] = security_id
        if index < 5:
            # These five have the strongest option-chain score, but their
            # marketfeed last-trade timestamps are stale.
            leg["volume"] = 50000
            leg["oi"] = 500000
            quote_time = "01/01/1980 00:00:00"
        else:
            # The sixth contract is lower-ranked by chain statistics but has
            # a current timestamp and a valid two-sided market.
            leg["volume"] = 1000
            leg["oi"] = 1000
            quote_time = now_text
        option_legs[str(1000 + index)] = {"ce": leg}
        market_quotes[str(security_id)] = {
            "last_price": 101.5,
            "last_trade_time": quote_time,
            "volume": 1200,
            "oi": 1500,
            "depth": {
                "buy": [{"price": 101.0, "quantity": 100}],
                "sell": [{"price": 102.0, "quantity": 120}],
            },
        }

    client = FakeDhan(
        {"data": {"last_price": 1000, "oc": option_legs}},
        quotes={"status": "success", "data": {"NSE_FNO": market_quotes}},
    )
    result = scan_stock_option_chain(client, "RELIANCE", 2885, "LONG")

    assert client.quote_calls[0][0] == expected_ids
    assert result["best"] is not None
    assert result["best"]["Security ID"] == 98770
    assert result["best"]["Quote Age (s)"] <= 180


def test_bse_stock_option_chain_routes_underlying_and_contract_quotes(monkeypatch):
    monkeypatch.setattr("stock_options.time.sleep", lambda _: None)
    client = FakeDhan({"data": {"last_price": 500, "oc": {
        "500": {"ce": _leg(), "pe": _leg(-0.55)}
    }}})
    result = scan_stock_option_chain(
        client, "BBB", 200, "LONG", underlying_segment="BSE_EQ",
        option_segment="BSE_FNO"
    )
    assert client.expiry_calls[0] == (200, "BSE_EQ")
    assert client.chain_calls[0][2] == "BSE_EQ"
    assert client.quote_calls[0][1] == "BSE_FNO"
    assert result["best"]["Type"] == "CALL"
    assert result["best"]["Quote Source"] == "Dhan BSE_FNO /marketfeed/quote"
