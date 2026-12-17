"""Read-only Dhan stock option-chain screening for HT NEXUS."""
from datetime import datetime, timedelta
import time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


MAX_OPTION_QUOTE_AGE_SECONDS = 180


def _parse_quote_time(value):
    """Parse Dhan marketfeed last_trade_time into exchange-local time."""
    if value is None or not str(value).strip():
        raise ValueError("option quote has no last_trade_time")
    if isinstance(value, (int, float)) or str(value).strip().isdigit():
        return datetime.fromtimestamp(float(value), IST)
    text = str(value).strip()
    for fmt in ("%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d-%m-%Y %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=IST)
        except ValueError:
            continue
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=IST) if parsed.tzinfo is None else parsed.astimezone(IST)


def _top_of_book(quote, side):
    depth = quote.get("depth") if isinstance(quote, dict) else None
    levels = depth.get(side) if isinstance(depth, dict) else None
    if isinstance(levels, dict):
        levels = [levels]
    if not isinstance(levels, list):
        return 0.0, 0
    for level in levels:
        if not isinstance(level, dict):
            continue
        try:
            price = float(level.get("price", 0) or 0)
            quantity = int(float(level.get("quantity", 0) or 0))
        except (TypeError, ValueError, OverflowError):
            continue
        if price > 0 and quantity > 0:
            return price, quantity
    return 0.0, 0


def _refresh_candidates_from_marketfeed(client, candidates, now=None,
                                        max_age_seconds=MAX_OPTION_QUOTE_AGE_SECONDS,
                                        option_segment="NSE_FNO"):
    """Revalidate option-chain candidates with a timestamped NSE_FNO quote.

    The option-chain endpoint supplies strikes/Greeks and indicative prices,
    but does not expose a per-leg last-trade timestamp. A separate Dhan
    /marketfeed/quote snapshot verifies the selected contract's LTT, LTP,
    day volume, OI and current best bid/ask before it can be called tradable.
    """
    candidates = [row for row in (candidates or []) if isinstance(row, dict)]
    security_ids = []
    for row in candidates:
        try:
            sid = int(row.get("Security ID"))
        except (TypeError, ValueError, OverflowError):
            continue
        if sid > 0 and sid not in security_ids:
            security_ids.append(sid)
    if not security_ids:
        return []

    payload = client.quote(security_ids, option_segment)
    if not isinstance(payload, dict) or payload.get("status") == "failure":
        raise ValueError(f"Dhan {option_segment} option quote returned an invalid/failure response.")
    data = payload.get("data")
    segment = data.get(option_segment) if isinstance(data, dict) else None
    if not isinstance(segment, dict):
        raise ValueError(f"Dhan {option_segment} option quote is missing data.{option_segment}.")

    current = now or datetime.now(IST)
    if current.tzinfo is None:
        current = current.replace(tzinfo=IST)
    else:
        current = current.astimezone(IST)

    validated = []
    for original in candidates:
        try:
            security_id = int(original.get("Security ID"))
            quote = segment.get(str(security_id), segment.get(security_id))
            if not isinstance(quote, dict):
                continue
            trade_time = _parse_quote_time(quote.get("last_trade_time"))
            age = (current - trade_time).total_seconds()
            if age < -5 or age > max_age_seconds:
                continue

            ltp = float(quote.get("last_price", 0) or 0)
            volume = int(float(quote.get("volume", 0) or 0))
            oi = int(float(quote.get("oi", 0) or 0))
            bid, bid_qty = _top_of_book(quote, "buy")
            ask, ask_qty = _top_of_book(quote, "sell")
            if ltp <= 0 or volume <= 0 or oi <= 0:
                continue
            if bid <= 0 or ask < bid or ask_qty <= 0 or bid_qty <= 0:
                continue
            mid = (bid + ask) / 2
            spread = (ask - bid) / mid if mid > 0 else 999
            if spread > 0.12:
                continue

            row = dict(original)
            buy = ask
            stop = round(buy * 0.85, 2)
            risk = buy - stop
            previous_oi = int(row.get("Previous OI", 0) or 0)
            previous_close = float(row.get("Previous Close", 0) or 0)
            row.update({
                "LTP": round(ltp, 2),
                "BUY (Ask)": round(buy, 2),
                "SL": stop,
                "Target 1": round(buy + risk, 2),
                "Target 2": round(buy + 2 * risk, 2),
                "Spread %": round(spread * 100, 2),
                "Volume": volume,
                "OI": oi,
                "OI Change": oi - previous_oi if previous_oi > 0 else 0,
                "Premium Change %": round((ltp / previous_close - 1) * 100, 2) if previous_close > 0 else 0.0,
                "Bid Qty": bid_qty,
                "Ask Qty": ask_qty,
                "Depth Imbalance": round((bid_qty - ask_qty) / (bid_qty + ask_qty), 3),
                "Quote Time": trade_time.isoformat(),
                "Quote Age (s)": round(max(0.0, age), 1),
                "Quote Source": f"Dhan {option_segment} /marketfeed/quote",
                "Score": round(
                    30 + min(volume / 100000, 20) + min(oi / 1000000, 20)
                    + max(0, 20 - abs(abs(float(row.get("Delta", 0))) - 0.55) * 100)
                    + max(0, 10 - spread * 100), 1
                ),
            })
            validated.append(row)
        except (TypeError, ValueError, OverflowError):
            continue
    return validated


def scan_stock_option_chain(client, symbol, security_id, bias=None, strategy="BTST",
                            underlying_segment="NSE_EQ", option_segment=None):
    """Return a liquid contract whose expiry survives the intended holding window."""
    strategy = str(strategy).upper()
    if strategy not in {"BTST", "SWING"}:
        raise ValueError("Only BTST and SWING option validation is supported.")
    underlying_segment = str(underlying_segment or "NSE_EQ").upper()
    option_segment = str(option_segment or (
        "BSE_FNO" if underlying_segment == "BSE_EQ" else "NSE_FNO"
    )).upper()
    if underlying_segment not in {"NSE_EQ", "BSE_EQ"}:
        raise ValueError(f"Unsupported stock underlying segment: {underlying_segment}")
    if option_segment not in {"NSE_FNO", "BSE_FNO"}:
        raise ValueError(f"Unsupported stock option segment: {option_segment}")
    expiries = client.option_expiries(security_id, underlying_segment)
    today = datetime.now(IST).date()
    # Never select an option expiring today or on the next calendar day for an overnight BTST position.
    # A Swing setup can remain open for up to three trading sessions, so keep
    # at least six calendar days to expiry; if none exists, do not force a contract.
    minimum_expiry = today + timedelta(days=2 if strategy == "BTST" else 6)
    valid = []
    for value in expiries:
        try:
            expiry = datetime.strptime(str(value), "%Y-%m-%d").date()
            if expiry >= minimum_expiry:
                valid.append(expiry)
        except ValueError:
            continue
    if not valid:
        raise ValueError(
            f"{symbol}: no stock-option expiry remains beyond the {strategy} holding window; "
            "refusing a same-day/near-expiry contract."
        )
    expiry = min(valid).isoformat()
    # Dhan Option Chain endpoint is limited to one request per 3 seconds.
    # Expiry-list lookup is performed immediately before this; leave a safe gap.
    time.sleep(3.05)
    chain = client.option_chain(security_id, expiry, underlying_segment)
    data = chain.get("data", {}) if isinstance(chain, dict) else {}
    spot = float(data.get("last_price", 0) or 0)
    oc = data.get("oc", {})
    if spot <= 0 or not isinstance(oc, dict):
        raise ValueError(f"{symbol}: Dhan returned no valid option-chain spot/strike data.")
    rows = []
    for strike_text, pair in oc.items():
        try:
            strike = float(strike_text)
        except (TypeError, ValueError):
            continue
        if not isinstance(pair, dict):
            continue
        for key, label in (("ce", "CALL"), ("pe", "PUT")):
            leg = pair.get(key)
            if not isinstance(leg, dict):
                continue
            bid = float(leg.get("top_bid_price", 0) or 0)
            ask = float(leg.get("top_ask_price", 0) or 0)
            ltp = float(leg.get("last_price", 0) or 0)
            volume = int(leg.get("volume", 0) or 0)
            oi = int(leg.get("oi", 0) or 0)
            greeks = leg.get("greeks") or {}
            try:
                delta = float(greeks.get("delta", 0) or 0)
            except (TypeError, ValueError):
                delta = 0.0
            mid = (bid + ask) / 2 if bid > 0 and ask > 0 else 0
            spread = (ask - bid) / mid if mid > 0 and ask >= bid else 999
            depth_ok = int(leg.get("top_bid_quantity", 0) or 0) > 0 and int(leg.get("top_ask_quantity", 0) or 0) > 0
            # Delta sign must agree with the actual contract type: calls are
            # positive-delta and puts are negative-delta. Absolute-delta-only
            # checks can accidentally accept a malformed/mismapped option leg.
            delta_ok = (0.30 <= delta <= 0.75) if label == "CALL" else (-0.75 <= delta <= -0.30)
            if not (bid > 0 and ask >= bid and ltp > 0 and volume > 0 and oi > 0 and depth_ok and spread <= 0.12 and delta_ok):
                continue
            buy = ask
            stop = round(buy * 0.85, 2)
            risk = buy - stop
            t1 = round(buy + risk, 2)
            t2 = round(buy + 2 * risk, 2)
            score = 30 + min(volume / 100000, 20) + min(oi / 1000000, 20) + max(0, 20 - abs(abs(delta) - 0.55) * 100) + max(0, 10 - spread * 100)
            previous_oi = int(leg.get("previous_oi", 0) or 0)
            previous_volume = int(leg.get("previous_volume", 0) or 0)
            previous_close = float(leg.get("previous_close_price", 0) or 0)
            oi_change = oi - previous_oi if previous_oi > 0 else 0
            premium_change_pct = ((ltp / previous_close) - 1) * 100 if previous_close > 0 else 0.0
            bid_qty = int(leg.get("top_bid_quantity", 0) or 0)
            ask_qty = int(leg.get("top_ask_quantity", 0) or 0)
            depth_imbalance = ((bid_qty - ask_qty) / (bid_qty + ask_qty)) if bid_qty + ask_qty else 0.0
            rows.append({
                "Type": label, "Strike": strike, "Expiry": expiry, "LTP": round(ltp, 2),
                "BUY (Ask)": round(buy, 2), "SL": stop, "Target 1": t1, "Target 2": t2,
                "Spread %": round(spread * 100, 2), "Delta": round(delta, 3),
                "Volume": volume, "Previous Volume": previous_volume, "OI": oi,
                "Previous OI": previous_oi, "OI Change": oi_change,
                "Premium Change %": round(premium_change_pct, 2), "Previous Close": previous_close,
                "Bid Qty": bid_qty, "Ask Qty": ask_qty, "Depth Imbalance": round(depth_imbalance, 3),
                "Score": round(score, 1), "Distance": abs(strike - spot),
                "Security ID": leg.get("security_id"),
            })
    preferred = "CALL" if bias == "LONG" else "PUT" if bias == "SHORT" else None

    # Do not truncate the option chain before the timestamped marketfeed check:
    # the highest chain-score strikes may have stale LTTs while a lower-ranked
    # strike is actively trading. Validate every chain-level candidate in one
    # NSE_FNO quote request, then rank only contracts with a fresh LTT, positive
    # volume/OI and a live two-sided book.
    validated_rows = _refresh_candidates_from_marketfeed(client, rows, option_segment=option_segment)
    calls = sorted((r for r in validated_rows if r["Type"] == "CALL"),
                   key=lambda r: (-r["Score"], r["Distance"]))[:5]
    puts = sorted((r for r in validated_rows if r["Type"] == "PUT"),
                  key=lambda r: (-r["Score"], r["Distance"]))[:5]
    best_list = calls if preferred == "CALL" else puts if preferred == "PUT" else []
    near_strikes = sorted({r["Strike"] for r in validated_rows}, key=lambda strike: abs(strike - spot))[:5]
    near_rows = [r for r in validated_rows if r["Strike"] in near_strikes]
    def flow(side):
        group = [r for r in near_rows if r["Type"] == side]
        if not group:
            return {"volume":0,"oi_change":0,"premium_change":0.0,"depth":0.0}
        depth_total = sum(r["Bid Qty"] + r["Ask Qty"] for r in group)
        return {"volume":sum(r["Volume"] for r in group),
                "oi_change":sum(r["OI Change"] for r in group),
                "premium_change":round(sum(r["Premium Change %"] for r in group)/len(group),2),
                "depth":round(sum(r["Depth Imbalance"]*(r["Bid Qty"]+r["Ask Qty"]) for r in group)/depth_total,3) if depth_total else 0.0}
    call_flow, put_flow = flow("CALL"), flow("PUT")
    flow_bias = "CALL SIDE STRONGER" if call_flow["premium_change"] > put_flow["premium_change"] and call_flow["oi_change"] > 0 and call_flow["depth"] > 0 else "PUT SIDE STRONGER" if put_flow["premium_change"] > call_flow["premium_change"] and put_flow["oi_change"] > 0 and put_flow["depth"] > 0 else "MIXED / NO CLEAR EDGE"
    return {"symbol": symbol, "spot": spot, "expiry": expiry, "bias": bias,
            "calls": calls, "puts": puts, "preferred": preferred, "call_flow":call_flow,
            "put_flow":put_flow, "flow_bias":flow_bias, "near_strikes":near_strikes,
            "best": best_list[0] if best_list else None}
