"""Read-only NIFTY 50 morning options sniper using the completed 09:25-09:30 IST candle."""
from __future__ import annotations

import json
import os
import sys
from io import BytesIO

import requests
from datetime import datetime, timedelta, time as clock_time
from zoneinfo import ZoneInfo

import pandas as pd

from market_data import DhanDataClient, generate_access_token
from order_flow import analyze_order_flow
from stock_options import _refresh_candidates_from_marketfeed
from telegram_notifier import send_telegram_message

IST = ZoneInfo("Asia/Kolkata")
NIFTY_SECURITY_ID = 13  # Dhan instrument master: NIFTY 50 index, segment IDX_I


def _client():
    cid = os.getenv("DHAN_CLIENT_ID", "").strip()
    pin = os.getenv("DHAN_PIN", "").strip()
    secret = os.getenv("DHAN_TOTP_SECRET", "").strip()
    token = os.getenv("DHAN_ACCESS_TOKEN", "").strip()
    if not cid:
        raise RuntimeError("Missing DHAN_CLIENT_ID.")
    if pin and secret:
        token = str(generate_access_token(cid, pin, secret).get("accessToken", "")).strip()
    if not token:
        raise RuntimeError("Configure Dhan automatic login secrets or a current access token.")
    return DhanDataClient(cid, token)



def _nearest_nifty_future_id() -> str:
    """Resolve the current NIFTY FUTIDX contract from Dhan's fresh detailed master."""
    response = requests.get(
        "https://images.dhan.co/api-data/api-scrip-master-detailed.csv",
        headers={"User-Agent": "HT-NEXUS/1.0", "Accept": "text/csv,*/*"},
        timeout=25,
    )
    response.raise_for_status()
    master = pd.read_csv(BytesIO(response.content), low_memory=False)
    required = {"EXCH_ID", "SEGMENT", "SECURITY_ID", "INSTRUMENT", "UNDERLYING_SYMBOL", "SM_EXPIRY_DATE"}
    if not required.issubset(master.columns):
        raise ValueError("Dhan instrument master is missing NIFTY futures mapping columns.")
    rows = master[
        master["EXCH_ID"].astype(str).str.upper().eq("NSE")
        & master["SEGMENT"].astype(str).str.upper().eq("D")
        & master["INSTRUMENT"].astype(str).str.upper().eq("FUTIDX")
        & master["UNDERLYING_SYMBOL"].astype(str).str.upper().eq("NIFTY")
    ].copy()
    rows["expiry"] = pd.to_datetime(rows["SM_EXPIRY_DATE"], errors="coerce").dt.date
    today = datetime.now(IST).date()
    rows = rows[rows["expiry"].notna() & (rows["expiry"] >= today)].sort_values("expiry")
    if rows.empty:
        raise ValueError("No current NIFTY index-futures contract was found in Dhan's master.")
    security_id = str(rows.iloc[0]["SECURITY_ID"]).strip()
    if not security_id.isdigit():
        raise ValueError("Dhan's NIFTY futures security ID is invalid.")
    return security_id


def _attach_futures_volume(client, index_candles: pd.DataFrame, end: datetime, start: datetime) -> pd.DataFrame:
    """Use current NIFTY futures volume as a transparent proxy if spot-index volume is absent."""
    result = index_candles.copy()
    if "volume" not in result:
        result["volume"] = 0.0
    result["volume"] = pd.to_numeric(result["volume"], errors="coerce").fillna(0)
    # Keep valid index volume; fill only missing/zero timestamps from the live
    # nearest-futures volume proxy so one empty opening candle cannot break the scan.
    missing_volume = ~result["volume"].gt(0)
    if not missing_volume.any():
        return result
    future_id = _nearest_nifty_future_id()
    futures = client.intraday(future_id, "NSE_FNO", "FUTIDX", "5", start, end)
    if futures.empty or "volume" not in futures:
        raise ValueError("Neither NIFTY index nor current NIFTY futures returned usable volume.")
    future_volume = pd.to_numeric(futures["volume"], errors="coerce").reindex(result.index).fillna(0)
    result.loc[missing_volume, "volume"] = future_volume.loc[missing_volume]
    if not result["volume"].gt(0).any() or result.loc[missing_volume, "volume"].le(0).any():
        raise ValueError("NIFTY futures volume could not be aligned with all missing index 5-minute candles.")
    return result


def _indicators(frame: pd.DataFrame) -> pd.DataFrame:
    df = frame.copy().sort_index()
    for col in ("open", "high", "low", "close", "volume"):
        if col not in df:
            df[col] = 0.0
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["open", "high", "low", "close"])
    if len(df) < 25:
        raise ValueError("Insufficient 5-minute NIFTY history to warm EMA21/VWMA20/ATR10.")
    df["ema21"] = df["close"].ewm(span=21, adjust=False, min_periods=21).mean()
    typical = (df["high"] + df["low"] + df["close"]) / 3
    session = pd.Series(df.index.date, index=df.index)
    pv = typical * df["volume"].clip(lower=0)
    df["vwap"] = pv.groupby(session).cumsum() / df["volume"].clip(lower=0).groupby(session).cumsum().replace(0, float("nan"))
    vol = df["volume"].clip(lower=0)
    df["vwma20"] = (df["close"] * vol).rolling(20, min_periods=20).sum() / vol.rolling(20, min_periods=20).sum().replace(0, float("nan"))
    prev_close = df["close"].shift(1)
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - prev_close).abs(),
        (df["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    atr = tr.rolling(10, min_periods=10).mean()
    hl2 = (df["high"] + df["low"]) / 2
    upper = hl2 + 3.0 * atr
    lower = hl2 - 3.0 * atr
    final_upper = upper.copy()
    final_lower = lower.copy()
    st = pd.Series(index=df.index, dtype=float)
    trend = pd.Series(index=df.index, dtype=bool)
    for i in range(len(df)):
        if pd.isna(atr.iloc[i]):
            continue
        if i == 0 or pd.isna(atr.iloc[i - 1]):
            trend.iloc[i] = True
            st.iloc[i] = lower.iloc[i]
            continue
        final_upper.iloc[i] = upper.iloc[i] if (upper.iloc[i] < final_upper.iloc[i-1] or prev_close.iloc[i] > final_upper.iloc[i-1]) else final_upper.iloc[i-1]
        final_lower.iloc[i] = lower.iloc[i] if (lower.iloc[i] > final_lower.iloc[i-1] or prev_close.iloc[i] < final_lower.iloc[i-1]) else final_lower.iloc[i-1]
        if st.iloc[i-1] == final_upper.iloc[i-1]:
            trend.iloc[i] = df["close"].iloc[i] > final_upper.iloc[i]
        else:
            trend.iloc[i] = df["close"].iloc[i] >= final_lower.iloc[i]
        st.iloc[i] = final_lower.iloc[i] if trend.iloc[i] else final_upper.iloc[i]
    df["atr10"] = atr
    df["supertrend"] = st
    df["st_bull"] = trend.fillna(False)
    return df


def evaluate_morning_setup(frame: pd.DataFrame, now: datetime | None = None) -> dict:
    """Evaluate the opening structure, not one isolated candle.

    Uses the 09:15, 09:20 and 09:25 completed candles plus the preceding
    20-candle context. A setup needs agreement across trend, price action,
    structure and volume; otherwise a per-factor NO_TRADE diagnostic is returned.
    """
    now = now or datetime.now(IST)
    now = now.astimezone(IST) if now.tzinfo else now.replace(tzinfo=IST)
    if not (clock_time(9, 34, 50) <= now.time() <= clock_time(9, 50)):
        raise ValueError("Morning Sniper runs only after the 09:30 candle has closed.")
    df = _indicators(frame)
    today = now.date()
    day_rows = df[df.index.date == today]
    if day_rows.empty:
        raise ValueError("Dhan returned no current-session NIFTY 5-minute candles.")
    # Dhan timestamps identify candle opening time. Require all three completed
    # opening candles so no partial/current candle can influence the decision.
    opening = day_rows[
        (day_rows.index.time >= clock_time(9, 15))
        & (day_rows.index.time <= clock_time(9, 25))
    ].tail(3)
    expected = [clock_time(9, 15), clock_time(9, 20), clock_time(9, 25)]
    if len(opening) != 3 or [x.time() for x in opening.index] != expected:
        raise ValueError("One or more completed opening candles (09:15, 09:20, 09:25) are missing.")
    row = opening.iloc[-1]
    if pd.isna(row[["ema21", "vwap", "vwma20", "supertrend", "atr10"]]).any():
        raise ValueError("Indicator warm-up is incomplete.")
    prior = df.loc[df.index < opening.index[0]].tail(20)
    if len(prior) < 20:
        raise ValueError("Not enough prior 5-minute candles for relative-volume confirmation.")
    baseline = float(prior["volume"].median())
    if baseline <= 0 or (pd.to_numeric(opening["volume"], errors="coerce").fillna(0) <= 0).any():
        raise ValueError("NIFTY index/futures volume is unavailable for the three opening candles.")

    avg_opening_volume = float(opening["volume"].mean())
    relative_volume = avg_opening_volume / baseline
    close = float(row["close"])
    open_price = float(row["open"])
    high = float(row["high"])
    low = float(row["low"])
    candle_range = max(high - low, 1e-9)
    body = abs(close - open_price)
    atr = float(row["atr10"])
    close_location = (close - low) / candle_range

    prior_range = df.loc[df.index < opening.index[0]].tail(6)
    resistance = float(prior_range["high"].max())
    support = float(prior_range["low"].min())
    breakout_up = close > resistance
    breakout_down = close < support

    closes = opening["close"].astype(float).tolist()
    highs = opening["high"].astype(float).tolist()
    lows = opening["low"].astype(float).tolist()
    bullish_sequence = sum(closes[i] > closes[i - 1] for i in range(1, 3)) >= 1 and closes[-1] > closes[0]
    bearish_sequence = sum(closes[i] < closes[i - 1] for i in range(1, 3)) >= 1 and closes[-1] < closes[0]
    higher_structure = highs[-1] >= highs[0] and lows[-1] >= lows[0] and closes[-1] > closes[0]
    lower_structure = highs[-1] <= highs[0] and lows[-1] <= lows[0] and closes[-1] < closes[0]

    volume_ok = relative_volume >= 1.05
    bull_price_action = breakout_up or (bullish_sequence and close_location >= 0.60)
    bear_price_action = breakout_down or (bearish_sequence and close_location <= 0.40)
    bull_candle = close > open_price and body >= 0.15 * atr and close_location >= 0.60
    bear_candle = close < open_price and body >= 0.15 * atr and close_location <= 0.40

    bull_checks = {
        "EMA21 trend": close > float(row["ema21"]),
        "VWAP position": close > float(row["vwap"]),
        "VWMA20 trend": close > float(row["vwma20"]),
        "Supertrend": bool(row["st_bull"]) and close > float(row["supertrend"]),
        "Opening structure": bool(higher_structure),
        "Volume expansion (3 candles >= 1.05x)": bool(volume_ok),
        "Price action + candle quality": bool(bull_price_action and bull_candle),
    }
    bear_checks = {
        "EMA21 trend": close < float(row["ema21"]),
        "VWAP position": close < float(row["vwap"]),
        "VWMA20 trend": close < float(row["vwma20"]),
        "Supertrend": (not bool(row["st_bull"])) and close < float(row["supertrend"]),
        "Opening structure": bool(lower_structure),
        "Volume expansion (3 candles >= 1.05x)": bool(volume_ok),
        "Price action + candle quality": bool(bear_price_action and bear_candle),
    }
    bull_score = sum(bull_checks.values())
    bear_score = sum(bear_checks.values())
    # Balanced confirmation: require broad agreement (4/7) and real volume.
    # Price-action/candle quality remain scored evidence, not extra hidden gates.
    # This avoids suppressing otherwise valid opening moves through duplicate gates.
    bull_valid = bull_score >= 4 and volume_ok
    bear_valid = bear_score >= 4 and volume_ok

    diagnostics = {
        "CALL": {name: ("PASS" if passed else "FAIL") for name, passed in bull_checks.items()},
        "PUT": {name: ("PASS" if passed else "FAIL") for name, passed in bear_checks.items()},
        "score": {"CALL": f"{bull_score}/7", "PUT": f"{bear_score}/7"},
        "relative_volume": round(relative_volume, 2),
        "close_location_pct": round(close_location * 100, 1),
        "opening_candles": [x.strftime("%H:%M") for x in opening.index],
    }
    if bull_valid == bear_valid:
        return {
            "status": "NO_TRADE",
            "reason": (
                f"Multi-candle check: CALL {bull_score}/7, PUT {bear_score}/7. "
                f"3-candle relative volume {relative_volume:.2f}x; "
                f"close location {close_location*100:.0f}%. "
                "Need >=4/7 confirmations including volume expansion."
            ),
            "diagnostics": diagnostics,
        }

    bullish = bull_valid
    bias = "CALL" if bullish else "PUT"
    selected_checks = bull_checks if bullish else bear_checks
    pattern = (
        "RESISTANCE BREAKOUT" if bullish and breakout_up else
        "SUPPORT BREAKDOWN" if not bullish and breakout_down else
        "HIGHER-HIGH / HIGHER-LOW CONTINUATION" if bullish else
        "LOWER-HIGH / LOWER-LOW CONTINUATION"
    )
    chart_frame = df.loc[df.index.date == today].tail(30)
    chart_data = []
    for stamp, candle_row in chart_frame.iterrows():
        chart_data.append({
            "time": stamp.strftime("%H:%M"),
            "Close": float(candle_row["close"]),
            "EMA 21": float(candle_row["ema21"]) if pd.notna(candle_row["ema21"]) else None,
            "VWAP": float(candle_row["vwap"]) if pd.notna(candle_row["vwap"]) else None,
            "VWMA 20": float(candle_row["vwma20"]) if pd.notna(candle_row["vwma20"]) else None,
            "Supertrend": float(candle_row["supertrend"]) if pd.notna(candle_row["supertrend"]) else None,
        })
    return {
        "status": "SETUP", "bias": bias, "pattern": pattern,
        "spot": close, "candle_time": opening.index[-1].isoformat(),
        "ema21": float(row["ema21"]), "vwap": float(row["vwap"]),
        "vwma20": float(row["vwma20"]), "supertrend": float(row["supertrend"]),
        "volume": int(avg_opening_volume), "relative_volume": round(relative_volume, 2),
        "atr10": atr, "resistance": resistance, "support": support,
        "chart_data": chart_data,
        "evidence": {
            **{name: bool(passed) for name, passed in selected_checks.items()},
            "Opening 3-candle structure": bool(higher_structure if bullish else lower_structure),
            "Price action": bool(bull_price_action if bullish else bear_price_action),
            "Candle quality": bool(bull_candle if bullish else bear_candle),
            "Relative volume >= 1.05x": volume_ok,
            "3-candle volume ratio": round(relative_volume, 2),
        },
        "diagnostics": diagnostics,
    }


def run_nifty_morning_backtest(client, lookback_days: int = 30) -> dict:
    """Replay the morning NIFTY spot setup on historical sessions.

    This is an index-points proxy, not an options-premium backtest: historical
    option-chain bid/ask, IV and contract liquidity are not replayed.
    """
    days = int(lookback_days)
    if days not in {30, 60, 90}:
        raise ValueError("NIFTY backtest lookback must be 30, 60 or 90 calendar days.")
    end = datetime.now(IST).replace(tzinfo=None)
    start = end - timedelta(days=days)
    candles = client.intraday(
        NIFTY_SECURITY_ID, "IDX_I", "INDEX", "5", start, end
    )
    candles = _attach_futures_volume(client, candles, end, start)
    if candles is None or candles.empty:
        raise ValueError("Dhan returned no historical NIFTY 5-minute candles.")

    df = _indicators(candles)
    sessions = sorted(set(df.index.date))
    trades = []
    for session in sessions:
        session_rows = df[df.index.date == session]
        if session_rows.empty:
            continue
        decision_time = datetime.combine(session, clock_time(9, 35), tzinfo=IST)
        try:
            setup = evaluate_morning_setup(df, decision_time)
        except Exception:
            continue
        if setup.get("status") != "SETUP":
            continue
        signal_stamp = pd.Timestamp(setup["candle_time"])
        if signal_stamp.tzinfo is None:
            signal_stamp = signal_stamp.tz_localize(IST)
        else:
            signal_stamp = signal_stamp.tz_convert(IST)
        signal_row = df.loc[signal_stamp]
        entry = float(signal_row["close"])
        atr = float(signal_row["atr10"])
        if entry <= 0 or atr <= 0:
            continue
        side = "LONG" if setup["bias"] == "CALL" else "SHORT"
        stop = entry - 1.5 * atr if side == "LONG" else entry + 1.5 * atr
        target = entry + 2.0 * atr if side == "LONG" else entry - 2.0 * atr
        remaining = session_rows.loc[session_rows.index > signal_stamp]
        if remaining.empty:
            continue
        exit_price = float(remaining.iloc[-1]["close"])
        exit_time = remaining.index[-1]
        reason = "SESSION CLOSE"
        for stamp, bar in remaining.iterrows():
            stop_hit = float(bar["low"]) <= stop if side == "LONG" else float(bar["high"]) >= stop
            target_hit = float(bar["high"]) >= target if side == "LONG" else float(bar["low"]) <= target
            if stop_hit:
                exit_price, exit_time, reason = stop, stamp, "STOP (stop-first)"
                break
            if target_hit:
                exit_price, exit_time, reason = target, stamp, "TARGET"
                break
        points = exit_price - entry if side == "LONG" else entry - exit_price
        trades.append({
            "date": str(session), "signal": setup["bias"], "entry_time": signal_stamp,
            "exit_time": exit_time, "entry_spot": entry, "exit_spot": exit_price,
            "stop_spot": stop, "target_spot": target, "points": points,
            "return_pct": points / entry * 100,
            "result": "WIN" if points > 0 else "LOSS" if points < 0 else "FLAT",
            "exit_reason": reason,
        })

    trade_df = pd.DataFrame(trades)
    total = len(trade_df)
    wins = int((trade_df["points"] > 0).sum()) if total else 0
    return {
        "summary": {
            "lookback_days": days, "sessions_with_setups": total,
            "win_rate_pct": round(wins / total * 100, 2) if total else 0.0,
            "total_points": round(float(trade_df["points"].sum()), 2) if total else 0.0,
            "average_points": round(float(trade_df["points"].mean()), 2) if total else 0.0,
            "note": "NIFTY spot/index-points simulation only. Historical option premium, IV, bid/ask spread, brokerage and taxes are not included."
        },
        "trades": trade_df,
        "candles": len(candles),
    }


def _best_nifty_option(client, bias: str, spot: float) -> dict | None:
    expiries = client.option_expiries(NIFTY_SECURITY_ID, "IDX_I")
    today = datetime.now(IST).date()
    valid = sorted(x for x in expiries if datetime.strptime(x, "%Y-%m-%d").date() >= today)
    if not valid:
        raise ValueError("Dhan returned no valid NIFTY option expiry.")
    # The nearest live expiry is used for this intraday-only setup, including expiry day.
    chain = client.option_chain(NIFTY_SECURITY_ID, valid[0], "IDX_I")
    data = chain.get("data", {}) if isinstance(chain, dict) else {}
    oc = data.get("oc", {}) if isinstance(data, dict) else {}
    if not isinstance(oc, dict):
        raise ValueError("NIFTY option-chain response has no strike map.")
    rows = []
    wanted = "ce" if bias == "CALL" else "pe"
    for strike_text, pair in oc.items():
        try:
            strike = float(strike_text)
            leg = pair.get(wanted) if isinstance(pair, dict) else None
            if not isinstance(leg, dict):
                continue
            delta = float((leg.get("greeks") or {}).get("delta", 0) or 0)
            if bias == "CALL" and not (0.35 <= delta <= 0.70):
                continue
            if bias == "PUT" and not (-0.70 <= delta <= -0.35):
                continue
            rows.append({
                "Type": bias, "Strike": strike, "Expiry": valid[0],
                "Security ID": leg.get("security_id"), "Delta": delta,
                "Distance": abs(strike - spot),
                "LTP": float(leg.get("last_price", 0) or 0),
                "Volume": int(leg.get("volume", 0) or 0),
                "OI": int(leg.get("oi", 0) or 0),
            })
        except (TypeError, ValueError, OverflowError):
            continue
    rows = [r for r in rows if r["Security ID"] and r["LTP"] > 0 and r["Volume"] > 0 and r["OI"] > 0]
    rows.sort(key=lambda r: (r["Distance"], -r["Volume"], -r["OI"]))
    if not rows:
        return None
    # Validate up to the three nearest eligible strikes against timestamped NSE_FNO quote/depth.
    checked = _refresh_candidates_from_marketfeed(client, rows[:3], now=datetime.now(IST), max_age_seconds=90)
    checked = [r for r in checked if r["Spread %"] <= 8.0]
    if not checked:
        return None
    checked.sort(key=lambda r: (r["Distance"], -r["Score"]))
    return checked[0]


def run_morning_sniper(client_override=None) -> dict:
    now = datetime.now(IST)
    result = {
        "strategy": "MORNING_NIFTY_SNIPER",
        "generated_at_ist": now.isoformat(),
        "status": "DATA_ERROR",
    }
    try:
        if not (clock_time(9, 15) <= now.time() <= clock_time(9, 45)):
            result.update(status="OUTSIDE_WINDOW", reason="Expected scan window is 09:15-09:45 IST.")
            return result
        if now.time() < clock_time(9, 34, 50):
            result.update(status="WAITING_FOR_CANDLE", reason="Waiting for the 09:25-09:30 NIFTY candle to close and become available. Run after 09:34:50 IST.")
            return result
        client = client_override if client_override is not None else _client()
        end = now.replace(tzinfo=None)
        start = end - timedelta(days=7)
        candles = client.intraday(
            NIFTY_SECURITY_ID, "IDX_I", "INDEX", "5", start, end
        )
        candles = _attach_futures_volume(client, candles, end, start)
        setup = evaluate_morning_setup(candles, now)
        if setup["status"] == "NO_TRADE":
            result.update(
                status="NO_TRADE",
                reason=setup["reason"],
                diagnostics=setup.get("diagnostics", {}),
                spot=setup.get("spot"),
                relative_volume=setup.get("relative_volume"),
            )
            return result
        # NIFTY spot has no conventional order book; use nearest NIFTY futures depth as a proxy.
        future_id = _nearest_nifty_future_id()
        future_payload = client.quote([future_id], "NSE_FNO")
        future_segment = (future_payload.get("data") or {}).get("NSE_FNO", {})
        future_quote = future_segment.get(str(future_id), {}) if isinstance(future_segment, dict) else {}
        future_ohlc = future_quote.get("ohlc") if isinstance(future_quote, dict) else {}
        previous_close = float((future_ohlc or {}).get("close", 0) or 0)
        future_ltp = float(future_quote.get("last_price", 0) or 0) if isinstance(future_quote, dict) else 0.0
        if previous_close > 0 and future_ltp > 0:
            future_quote["net_change_pct"] = (future_ltp / previous_close - 1.0) * 100.0
        order_flow = analyze_order_flow(
            future_quote, "LONG" if setup["bias"] == "CALL" else "SHORT",
            now=now, max_age_seconds=90,
        )
        contract = _best_nifty_option(client, setup["bias"], setup["spot"])
        if not contract:
            result.update(status="NO_TRADE", reason="No NIFTY option passed live quote, spread, depth, OI and volume checks.")
            return result
        result.update({
            "status": "SIGNAL", "direction": setup["bias"],
            "strike": contract["Strike"], "expiry": contract["Expiry"],
            "option_ltp": contract["LTP"], "entry": contract["BUY (Ask)"],
            "stop_loss": contract["SL"], "target_1": contract["Target 1"],
            "target_2": contract["Target 2"], "spread_pct": contract["Spread %"],
            "oi": contract["OI"], "option_volume": contract["Volume"],
            "relative_volume": setup["relative_volume"], "spot": setup["spot"],
            "candle_time": setup["candle_time"], "quote_age_seconds": contract["Quote Age (s)"],
            "bid_qty": contract["Bid Qty"], "ask_qty": contract["Ask Qty"],
            "order_flow": order_flow,
            "order_flow_source": "Nearest NIFTY FUTIDX visible depth (proxy)",
            "pattern": setup.get("pattern", "TREND CONFIRMATION"),
            "evidence": setup.get("evidence", {}),
            "chart_data": setup.get("chart_data", []),
            "ema21": setup.get("ema21"), "vwap": setup.get("vwap"),
            "vwma20": setup.get("vwma20"), "supertrend": setup.get("supertrend"),
            "relative_volume": setup.get("relative_volume"),
            "resistance": setup.get("resistance"), "support": setup.get("support"),
        })
    except Exception as exc:
        detail = str(exc)[:220] if isinstance(exc, ValueError) else "Check Dhan connection and the NIFTY candle/volume feed."
        result.update(status="DATA_ERROR", reason=f"{type(exc).__name__}: {detail}")
    return result


def main() -> int:
    result = run_morning_sniper()
    try:
        result["notification"] = "SENT" if send_telegram_message(result) else "NOT_CONFIGURED"
    except Exception as exc:
        result["notification"] = "FAILED"
        result["notification_error"] = type(exc).__name__
    print(json.dumps(result, ensure_ascii=False, default=str))
    return 0 if result.get("status") in {"SIGNAL", "NO_TRADE", "OUTSIDE_WINDOW"} else 1


if __name__ == "__main__":
    sys.exit(main())
