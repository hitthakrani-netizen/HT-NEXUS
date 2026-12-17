"""Read-only NIFTY 50 end-of-day BTST options scanner (3:15–3:30 PM IST)."""
from __future__ import annotations

from datetime import datetime, timedelta, time as clock_time
from zoneinfo import ZoneInfo
import time

import pandas as pd

from morning_sniper import NIFTY_SECURITY_ID, _attach_futures_volume, _indicators
from stock_options import _refresh_candidates_from_marketfeed

IST = ZoneInfo("Asia/Kolkata")


def _evaluate_close(frame: pd.DataFrame, now: datetime) -> dict:
    """Evaluate the completed 14:45–15:15 five-minute structure and volume."""
    df = _indicators(frame)
    today = now.date()
    day = df[df.index.date == today]
    if day.empty:
        raise ValueError("Dhan returned no current-session NIFTY candles.")
    close_window = day[
        (day.index.time >= clock_time(14, 45))
        & (day.index.time <= clock_time(15, 10))
    ].tail(6)
    if len(close_window) != 6 or close_window.index[-1].time() != clock_time(15, 10):
        raise ValueError("Completed 14:45–15:15 NIFTY five-minute candles are not fully available yet.")
    row = close_window.iloc[-1]
    if pd.isna(row[["ema21", "vwap", "vwma20", "supertrend", "atr10"]]).any():
        raise ValueError("NIFTY indicator warm-up is incomplete.")
    prior = df.loc[df.index < close_window.index[0]].tail(20)
    if len(prior) < 20:
        raise ValueError("Need 20 prior five-minute candles for closing volume comparison.")
    baseline = float(prior["volume"].median())
    recent_volume = pd.to_numeric(close_window.tail(3)["volume"], errors="coerce").fillna(0)
    if baseline <= 0 or (recent_volume <= 0).any():
        raise ValueError("NIFTY closing volume is unavailable; refusing an unverified setup.")
    relvol = float(recent_volume.mean() / baseline)

    close = float(row["close"])
    opn = float(row["open"])
    high = float(row["high"])
    low = float(row["low"])
    rng = max(high - low, 1e-9)
    location = (close - low) / rng
    body = abs(close - opn)
    atr = float(row["atr10"])

    prior_structure = df.loc[df.index < close_window.index[0]].tail(6)
    resistance = float(prior_structure["high"].max())
    support = float(prior_structure["low"].min())
    up_break = close > resistance
    down_break = close < support

    highs = close_window["high"].astype(float).tolist()
    lows = close_window["low"].astype(float).tolist()
    closes = close_window["close"].astype(float).tolist()
    higher = highs[-1] >= highs[0] and lows[-1] >= lows[0] and closes[-1] > closes[0]
    lower = highs[-1] <= highs[0] and lows[-1] <= lows[0] and closes[-1] < closes[0]
    bull_pa = up_break or (closes[-1] > closes[0] and location >= 0.60)
    bear_pa = down_break or (closes[-1] < closes[0] and location <= 0.40)
    bull_candle = close > opn and body >= 0.15 * atr and location >= 0.60
    bear_candle = close < opn and body >= 0.15 * atr and location <= 0.40
    volume_ok = relvol >= 1.05

    call_checks = {
        "EMA21 trend": close > float(row["ema21"]),
        "VWAP position": close > float(row["vwap"]),
        "VWMA20 trend": close > float(row["vwma20"]),
        "Supertrend": bool(row["st_bull"]) and close > float(row["supertrend"]),
        "Closing structure": bool(higher),
        "Relative volume >= 1.05x": volume_ok,
        "Price action + candle quality": bool(bull_pa and bull_candle),
    }
    put_checks = {
        "EMA21 trend": close < float(row["ema21"]),
        "VWAP position": close < float(row["vwap"]),
        "VWMA20 trend": close < float(row["vwma20"]),
        "Supertrend": (not bool(row["st_bull"])) and close < float(row["supertrend"]),
        "Closing structure": bool(lower),
        "Relative volume >= 1.05x": volume_ok,
        "Price action + candle quality": bool(bear_pa and bear_candle),
    }
    call_score, put_score = sum(call_checks.values()), sum(put_checks.values())
    diagnostics = {
        "CALL": {k: ("PASS" if v else "FAIL") for k, v in call_checks.items()},
        "PUT": {k: ("PASS" if v else "FAIL") for k, v in put_checks.items()},
        "score": {"CALL": f"{call_score}/7", "PUT": f"{put_score}/7"},
        "relative_volume": round(relvol, 2),
        "close_location_pct": round(location * 100, 1),
        "candles": [x.strftime("%H:%M") for x in close_window.index],
    }
    call_valid, put_valid = call_score >= 4 and volume_ok, put_score >= 4 and volume_ok
    if call_valid == put_valid:
        return {
            "status": "NO_TRADE",
            "reason": f"Closing confirmation: CALL {call_score}/7, PUT {put_score}/7; relative volume {relvol:.2f}x. Need one clear 4/7 direction with volume.",
            "diagnostics": diagnostics,
            "spot": close,
            "relative_volume": round(relvol, 2),
        }
    bias = "CALL" if call_valid else "PUT"
    checks = call_checks if call_valid else put_checks
    chart = []
    for stamp, candle in day.tail(24).iterrows():
        chart.append({
            "time": stamp.strftime("%H:%M"),
            "Close": float(candle["close"]),
            "EMA 21": float(candle["ema21"]) if pd.notna(candle["ema21"]) else None,
            "VWAP": float(candle["vwap"]) if pd.notna(candle["vwap"]) else None,
            "VWMA 20": float(candle["vwma20"]) if pd.notna(candle["vwma20"]) else None,
            "Supertrend": float(candle["supertrend"]) if pd.notna(candle["supertrend"]) else None,
        })
    return {
        "status": "SETUP", "bias": bias, "spot": close,
        "pattern": "EOD RESISTANCE BREAKOUT" if bias == "CALL" and up_break else
                   "EOD SUPPORT BREAKDOWN" if bias == "PUT" and down_break else
                   "EOD BULLISH CONTINUATION" if bias == "CALL" else "EOD BEARISH CONTINUATION",
        "relative_volume": round(relvol, 2),
        "candle_time": close_window.index[-1].isoformat(),
        "ema21": float(row["ema21"]), "vwap": float(row["vwap"]),
        "vwma20": float(row["vwma20"]), "supertrend": float(row["supertrend"]),
        "evidence": {k: bool(v) for k, v in checks.items()},
        "diagnostics": diagnostics, "chart_data": chart,
    }


def _select_next_session_option(client, bias: str, spot: float) -> dict | None:
    expiries = client.option_expiries(NIFTY_SECURITY_ID, "IDX_I")
    today = datetime.now(IST).date()
    valid = []
    for value in expiries:
        try:
            expiry = datetime.strptime(str(value), "%Y-%m-%d").date()
            # A BTST contract must survive the next trading session; avoid today's
            # expiry and near-expiry contracts rather than forcing a poor contract.
            if expiry >= today + timedelta(days=2):
                valid.append(expiry)
        except ValueError:
            continue
    if not valid:
        raise ValueError("No NIFTY expiry remains beyond the overnight holding window.")
    expiry = min(valid).isoformat()
    time.sleep(3.05)  # Dhan option-chain API: one unique request per 3 seconds.
    chain = client.option_chain(NIFTY_SECURITY_ID, expiry, "IDX_I")
    data = chain.get("data", {}) if isinstance(chain, dict) else {}
    oc = data.get("oc", {}) if isinstance(data, dict) else {}
    if not isinstance(oc, dict):
        raise ValueError("Dhan NIFTY option chain did not return a valid strike map.")
    wanted = "ce" if bias == "CALL" else "pe"
    candidates = []
    for strike_text, pair in oc.items():
        try:
            strike = float(strike_text)
            leg = pair.get(wanted) if isinstance(pair, dict) else None
            if not isinstance(leg, dict):
                continue
            delta = float((leg.get("greeks") or {}).get("delta", 0) or 0)
            if bias == "CALL" and not 0.35 <= delta <= 0.70:
                continue
            if bias == "PUT" and not -0.70 <= delta <= -0.35:
                continue
            candidates.append({
                "Type": bias, "Strike": strike, "Expiry": expiry,
                "Security ID": leg.get("security_id"), "Delta": delta,
                "Distance": abs(strike - spot),
                "LTP": float(leg.get("last_price", 0) or 0),
                "Volume": int(leg.get("volume", 0) or 0),
                "OI": int(leg.get("oi", 0) or 0),
            })
        except (TypeError, ValueError, OverflowError):
            continue
    candidates = [r for r in candidates if r["Security ID"] and r["LTP"] > 0 and r["Volume"] > 0 and r["OI"] > 0]
    candidates.sort(key=lambda r: (r["Distance"], -r["Volume"], -r["OI"]))
    if not candidates:
        return None
    checked = _refresh_candidates_from_marketfeed(
        client, candidates[:3], now=datetime.now(IST), max_age_seconds=90,
        option_segment="NSE_FNO",
    )
    checked = [r for r in checked if r.get("Spread %", 999) <= 8.0]
    if not checked:
        return None
    checked.sort(key=lambda r: (r["Distance"], -r["Score"]))
    return checked[0]


def run_nifty_btst_rocket(client_override=None) -> dict:
    """Run NIFTY 50 index-options BTST scan only during 15:15–15:30 IST."""
    now = datetime.now(IST)
    result = {"strategy": "NIFTY_BTST_ROCKET", "generated_at_ist": now.isoformat(), "status": "DATA_ERROR"}
    if not (clock_time(15, 15) <= now.time() <= clock_time(15, 30)):
        result.update(status="OUTSIDE_WINDOW", reason="NIFTY BTST ROCKET runs only from 15:15 to 15:30 IST.")
        return result
    try:
        if client_override is None:
            raise ValueError("Dhan client was not supplied by the app.")
        end = now.replace(tzinfo=None)
        start = end - timedelta(days=7)
        candles = client_override.intraday(NIFTY_SECURITY_ID, "IDX_I", "INDEX", "5", start, end)
        candles = _attach_futures_volume(client_override, candles, end, start)
        setup = _evaluate_close(candles, now)
        if setup["status"] == "NO_TRADE":
            result.update(status="NO_TRADE", reason=setup["reason"], diagnostics=setup.get("diagnostics", {}),
                          spot=setup.get("spot"), relative_volume=setup.get("relative_volume"))
            return result
        contract = _select_next_session_option(client_override, setup["bias"], setup["spot"])
        if not contract:
            result.update(status="NO_TRADE", reason="NIFTY setup formed, but no option passed fresh quote, premium, spread, OI, volume and two-sided depth checks.")
            return result
        result.update({
            "status": "SIGNAL", "direction": setup["bias"],
            "strike": contract["Strike"], "expiry": contract["Expiry"],
            "option_ltp": contract["LTP"], "entry": contract["BUY (Ask)"],
            "stop_loss": contract["SL"], "target_1": contract["Target 1"],
            "target_2": contract["Target 2"], "spread_pct": contract["Spread %"],
            "oi": contract["OI"], "option_volume": contract["Volume"],
            "quote_age_seconds": contract["Quote Age (s)"],
            "bid_qty": contract["Bid Qty"], "ask_qty": contract["Ask Qty"],
            "spot": setup["spot"], "relative_volume": setup["relative_volume"],
            "pattern": setup["pattern"], "candle_time": setup["candle_time"],
            "evidence": setup["evidence"], "diagnostics": setup["diagnostics"],
            "chart_data": setup["chart_data"], "ema21": setup["ema21"],
            "vwap": setup["vwap"], "vwma20": setup["vwma20"],
            "supertrend": setup["supertrend"],
        })
    except Exception as exc:
        detail = str(exc)[:240] if isinstance(exc, ValueError) else "Check Dhan NIFTY index/futures candles and option-chain feed."
        result.update(status="DATA_ERROR", reason=f"{type(exc).__name__}: {detail}")
    return result
