"""Read-only intraday Order Block scanner for NSE/BSE F&O stocks.

Scans liquid movers first, validates 5-minute BOS/displacement/OB retest,
then returns the strongest equity setup and (when available) a matching
liquid CALL/PUT contract. This module never places orders.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from stock_options import scan_stock_option_chain

IST = ZoneInfo("Asia/Kolkata")
SCAN_START = (9, 25)
SCAN_END = (15, 0)
SHORTLIST_SIZE = 48
MIN_RELATIVE_VOLUME = 1.20


def _market_is_open(now: datetime) -> bool:
    t = now.astimezone(IST).time()
    return (
        t >= datetime.strptime("09:25", "%H:%M").time()
        and t <= datetime.strptime("15:00", "%H:%M").time()
        and now.astimezone(IST).weekday() < 5
    )


def _quote_rows(client, universe: list[dict]) -> list[dict]:
    """Fetch one batched live quote snapshot per exchange and rank active movers."""
    rows = []
    for segment, option_segment in (("NSE_EQ", "NSE_FNO"), ("BSE_EQ", "BSE_FNO")):
        group = [x for x in universe if x.get("exchange_segment") == segment and x.get("security_id")]
        if not group:
            continue
        ids = [int(x["security_id"]) for x in group]
        payload = client.quote(ids, segment)
        data = payload.get("data", {}) if isinstance(payload, dict) else {}
        quotes = data.get(segment, {}) if isinstance(data, dict) else {}
        if not isinstance(quotes, dict):
            raise ValueError(f"Dhan live quote response is missing data.{segment}.")
        for item in group:
            q = quotes.get(str(item["security_id"]), quotes.get(int(item["security_id"])))
            if not isinstance(q, dict):
                continue
            ohlc = q.get("ohlc") if isinstance(q.get("ohlc"), dict) else {}
            try:
                ltp = float(q.get("last_price", 0) or 0)
                previous_close = float(q.get("previous_close", ohlc.get("close", 0)) or 0)
                volume = int(float(q.get("volume", 0) or 0))
            except (TypeError, ValueError, OverflowError):
                continue
            if ltp <= 0 or previous_close <= 0 or volume <= 0:
                continue
            change_pct = (ltp / previous_close - 1) * 100
            # Prioritise active movers without relying on a fixed stock watchlist.
            activity = abs(change_pct) * 2.0 + min(math.log10(volume + 1), 9.0)
            rows.append({
                **item, "ltp": ltp, "day_volume": volume,
                "day_change_pct": round(change_pct, 2),
                "activity_score": round(activity, 3),
                "option_segment": option_segment,
            })
    return sorted(rows, key=lambda x: x["activity_score"], reverse=True)


def evaluate_order_block(candles: pd.DataFrame, now: datetime | None = None) -> dict | None:
    """Detect a fresh 5m order-block retest confirmed by BOS, displacement and volume.

    The OB is the final opposite-colour candle before a displacement candle.
    A setup is valid only when the latest completed candle retests the zone
    and closes back through its midpoint in the displacement direction.
    """
    required = {"open", "high", "low", "close", "volume"}
    if candles is None or candles.empty or not required.issubset(candles.columns):
        return None
    df = candles.copy().sort_index()
    df = df[~df.index.duplicated(keep="last")]
    if len(df) < 8:
        return None

    # Dhan timestamps mark candle starts. Never analyse the currently-forming bar.
    current = now or datetime.now(IST)
    if current.tzinfo is None:
        current = current.replace(tzinfo=IST)
    current = current.astimezone(IST)
    completed_before = current.replace(minute=(current.minute // 5) * 5, second=0, microsecond=0) - timedelta(minutes=5)
    try:
        idx_tz = df.index.tz
        cutoff = completed_before if idx_tz else completed_before.replace(tzinfo=None)
        df = df.loc[df.index <= cutoff]
    except Exception:
        pass
    if len(df) < 8:
        return None

    # Keep structure and volume baselines inside today's session; yesterday's
    # closing candles must not be mistaken for today's intraday order flow.
    try:
        df = df.loc[df.index.date == current.date()]
    except Exception:
        pass
    if len(df) < 8:
        return None

    for col in required:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=list(required))
    if len(df) < 8:
        return None

    last = df.iloc[-1]
    prior = df.iloc[-21:-1]
    median_volume = float(prior["volume"].median())
    if median_volume <= 0:
        return None
    relative_volume = float(last["volume"]) / median_volume
    if relative_volume < MIN_RELATIVE_VOLUME:
        return None

    bodies = (df["close"] - df["open"]).abs()
    baseline_body = float(bodies.iloc[-21:-1].median())
    if baseline_body <= 0:
        return None

    n = len(df)
    matches = []
    # Only recent zones; a retest must occur on the latest completed candle.
    for displacement_i in range(max(6, n - 12), n - 1):
        displacement = df.iloc[displacement_i]
        retest = last
        disp_body = abs(float(displacement["close"]) - float(displacement["open"]))
        if disp_body < baseline_body * 1.4:
            continue

        # Find the nearest opposite-colour candle before displacement.
        disp_bull = float(displacement["close"]) > float(displacement["open"])
        ob_i = None
        for candidate_i in range(displacement_i - 1, max(-1, displacement_i - 5), -1):
            candidate = df.iloc[candidate_i]
            candidate_bull = float(candidate["close"]) > float(candidate["open"])
            candidate_bear = float(candidate["close"]) < float(candidate["open"])
            if (disp_bull and candidate_bear) or (not disp_bull and candidate_bull):
                ob_i = candidate_i
                break
        if ob_i is None:
            continue
        ob = df.iloc[ob_i]
        before = df.iloc[max(0, ob_i - 5):ob_i]
        if len(before) < 3:
            continue
        ob_low, ob_high = float(ob["low"]), float(ob["high"])
        midpoint = (ob_low + ob_high) / 2
        fvg_bull = displacement_i >= 2 and float(displacement["low"]) > float(df.iloc[displacement_i - 2]["high"])
        fvg_bear = displacement_i >= 2 and float(displacement["high"]) < float(df.iloc[displacement_i - 2]["low"])

        if float(ob["close"]) < float(ob["open"]):
            bos = float(displacement["close"]) > float(before["high"].max())
            retest_ok = (
                float(retest["low"]) <= ob_high
                and float(retest["close"]) > midpoint
                and float(retest["close"]) > float(retest["open"])
                and (float(retest["close"]) - float(retest["low"])) /
                    max(float(retest["high"]) - float(retest["low"]), 1e-9) >= 0.60
            )
            not_invalidated = not (df.iloc[displacement_i + 1:]["close"] < ob_low).any()
            if bos and retest_ok and not_invalidated:
                ratio = disp_body / baseline_body
                score = min(30, ratio * 8) + min(25, relative_volume * 12) + (10 if fvg_bull else 0) + 20
                matches.append({
                    "direction": "LONG", "side": "BUY", "zone_low": ob_low,
                    "zone_high": ob_high, "zone_mid": midpoint,
                    "displacement_ratio": round(ratio, 2), "relative_volume": round(relative_volume, 2),
                    "fvg": bool(fvg_bull), "score": round(min(score, 100), 1),
                    "pattern": "BULLISH OB RETEST + BOS",
                })

        if float(ob["close"]) > float(ob["open"]):
            bos = float(displacement["close"]) < float(before["low"].min())
            retest_ok = (
                float(retest["high"]) >= ob_low
                and float(retest["close"]) < midpoint
                and float(retest["close"]) < float(retest["open"])
                and (float(retest["high"]) - float(retest["close"])) /
                    max(float(retest["high"]) - float(retest["low"]), 1e-9) >= 0.60
            )
            not_invalidated = not (df.iloc[displacement_i + 1:]["close"] > ob_high).any()
            if bos and retest_ok and not_invalidated:
                ratio = disp_body / baseline_body
                score = min(30, ratio * 8) + min(25, relative_volume * 12) + (10 if fvg_bear else 0) + 20
                matches.append({
                    "direction": "SHORT", "side": "SELL", "zone_low": ob_low,
                    "zone_high": ob_high, "zone_mid": midpoint,
                    "displacement_ratio": round(ratio, 2), "relative_volume": round(relative_volume, 2),
                    "fvg": bool(fvg_bear), "score": round(min(score, 100), 1),
                    "pattern": "BEARISH OB RETEST + BOS",
                })
    if not matches:
        return None
    best = max(matches, key=lambda x: x["score"])
    last_close = float(last["close"])
    # A retest setup is invalid if the latest completed candle has already
    # travelled too far away from the zone; don't chase an extended move.
    if abs(last_close - best["zone_mid"]) > max(best["zone_high"] - best["zone_low"], last_close * 0.006):
        return None
    best.update({
        "entry": last_close,
        "candle_time": df.index[-1].isoformat(),
        "close": last_close,
        "volume": int(last["volume"]),
        "median_volume": round(median_volume, 1),
        "evidence": {
            "Break of Structure": True,
            "Displacement candle >= 1.4x median body": True,
            "Fresh Order Block retest": True,
            "Retest candle rejection": True,
            "Relative volume >= 1.20x": True,
            "Fair Value Gap": best["fvg"],
        },
    })
    if best["direction"] == "LONG":
        best["stop_loss"] = round(best["zone_low"] - max((best["zone_high"] - best["zone_low"]) * 0.15, last_close * 0.0005), 2)
    else:
        best["stop_loss"] = round(best["zone_high"] + max((best["zone_high"] - best["zone_low"]) * 0.15, last_close * 0.0005), 2)
    risk = abs(best["entry"] - best["stop_loss"])
    if risk <= 0:
        return None
    if best["direction"] == "LONG":
        best["target_1"] = round(best["entry"] + 1.5 * risk, 2)
        best["target_2"] = round(best["entry"] + 2.5 * risk, 2)
    else:
        best["target_1"] = round(best["entry"] - 1.5 * risk, 2)
        best["target_2"] = round(best["entry"] - 2.5 * risk, 2)
    return best


def run_order_block_intraday(client, universe: list[dict], now: datetime | None = None) -> dict:
    """Scan the full exchange-aware F&O universe; return strongest equity + option setup."""
    current = now or datetime.now(IST)
    if current.tzinfo is None:
        current = current.replace(tzinfo=IST)
    current = current.astimezone(IST)
    result = {
        "strategy": "ORDER_BLOCK_INTRADAY", "generated_at_ist": current.isoformat(),
        "status": "DATA_ERROR", "universe_count": len(universe or []),
    }
    if not _market_is_open(current):
        result.update(status="OUTSIDE_WINDOW", reason="Order Block Intraday runs 09:25 AM–03:00 PM IST on NSE trading weekdays.")
        return result
    try:
        ranked = _quote_rows(client, universe or [])
        if not ranked:
            result.update(status="NO_TRADE", reason="No active F&O stock quotes were returned by Dhan.")
            return result
        shortlist = ranked[:SHORTLIST_SIZE]
        setups = []
        errors = []
        candle_data_count = 0
        empty_candle_count = 0
        start = current.replace(tzinfo=None) - timedelta(days=3)
        end = current.replace(tzinfo=None)
        for item in shortlist:
            try:
                candles = client.intraday(
                    item["security_id"], item["exchange_segment"], "EQUITY", "5", start, end
                )
                if candles is None or candles.empty:
                    empty_candle_count += 1
                    continue
                candle_data_count += 1
                setup = evaluate_order_block(candles, current)
                if setup:
                    setup.update({
                        "symbol": item["symbol"], "exchange": item.get("exchange", "NSE"),
                        "exchange_segment": item["exchange_segment"],
                        "security_id": item["security_id"], "live_ltp": item["ltp"],
                        "day_change_pct": item["day_change_pct"],
                        "activity_score": item["activity_score"],
                    })
                    setups.append(setup)
            except Exception as exc:
                errors.append(f'{item.get("symbol", "UNKNOWN")}: {type(exc).__name__}')
        if not setups:
            result.update(
                status="NO_TRADE",
                reason=(
                    f"No confirmed Order Block setup. Dhan returned {len(ranked)} active F&O quotes; "
                    f"{len(shortlist)} highest-activity stocks were candle-screened "
                    f"({candle_data_count} with candle data, {empty_candle_count} empty, "
                    f"{len(errors)} data/API errors, 0 fully-qualified setups). "
                    "A valid BOS, displacement, fresh OB retest, rejection and relative volume are still required."
                ),
                scanned_count=len(shortlist), quote_candidates=len(ranked),
                candle_data_count=candle_data_count, empty_candle_count=empty_candle_count,
                qualified_setups=0, data_error_count=len(errors), data_errors=errors[:8],
            )
            if errors and len(errors) == len(shortlist):
                result["status"] = "DATA_ERROR"
                result["reason"] = "Dhan candle data failed for every shortlisted stock."
            return result

        setups.sort(key=lambda x: (x["score"], x["relative_volume"], x["activity_score"]), reverse=True)
        winner = setups[0]
        equity_entry = float(winner["live_ltp"])
        if ((winner["direction"] == "LONG" and equity_entry <= float(winner["stop_loss"]))
                or (winner["direction"] == "SHORT" and equity_entry >= float(winner["stop_loss"]))):
            result.update(
                status="NO_TRADE",
                reason="The live price has already crossed the Order Block stop-loss level; refusing a late entry.",
                scanned_count=len(shortlist), quote_candidates=len(ranked),
                candle_data_count=candle_data_count, qualified_setups=len(setups),
            )
            return result
        equity_risk = abs(equity_entry - float(winner["stop_loss"]))
        if winner["direction"] == "LONG":
            equity_t1, equity_t2 = round(equity_entry + 1.5 * equity_risk, 2), round(equity_entry + 2.5 * equity_risk, 2)
        else:
            equity_t1, equity_t2 = round(equity_entry - 1.5 * equity_risk, 2), round(equity_entry - 2.5 * equity_risk, 2)

        option_result = {"status": "NOT_CHECKED", "reason": "Equity setup selected; option-chain validation not yet completed."}
        try:
            option_data = scan_stock_option_chain(
                client, winner["symbol"], int(winner["security_id"]),
                "LONG" if winner["direction"] == "LONG" else "SHORT",
                strategy="BTST", underlying_segment=winner["exchange_segment"],
                option_segment=("BSE_FNO" if winner["exchange_segment"] == "BSE_EQ" else "NSE_FNO"),
            )
            best = option_data.get("best")
            if best:
                option_result = {
                    "status": "VALID", "type": best["Type"], "strike": best["Strike"],
                    "expiry": best["Expiry"], "ltp": best["LTP"], "entry": best["BUY (Ask)"],
                    "stop_loss": best["SL"], "target_1": best["Target 1"], "target_2": best["Target 2"],
                    "spread_pct": best["Spread %"], "oi": best["OI"], "volume": best["Volume"],
                    "bid_qty": best["Bid Qty"], "ask_qty": best["Ask Qty"],
                    "quote_age_seconds": best["Quote Age (s)"], "delta": best["Delta"],
                }
            else:
                option_result = {"status": "NO_VALID_CONTRACT", "reason": "No matching option passed fresh quote, delta, spread, OI, volume and two-sided depth checks."}
        except Exception as option_exc:
            option_result = {"status": "OPTION_DATA_ERROR", "reason": f"{type(option_exc).__name__}: {str(option_exc)[:180]}"}

        result.update({
            "status": "SIGNAL", "symbol": winner["symbol"], "exchange": winner["exchange"],
            "direction": winner["direction"], "pattern": winner["pattern"],
            "score": winner["score"], "relative_volume": winner["relative_volume"],
            "entry": round(equity_entry, 2), "stop_loss": winner["stop_loss"],
            "target_1": equity_t1, "target_2": equity_t2,
            "order_block": {"low": round(winner["zone_low"], 2), "high": round(winner["zone_high"], 2),
                            "mid": round(winner["zone_mid"], 2)},
            "candle_time": winner["candle_time"], "day_change_pct": winner["day_change_pct"],
            "equity": {"entry": round(equity_entry, 2), "stop_loss": winner["stop_loss"],
                       "target_1": equity_t1, "target_2": equity_t2},
            "options": option_result, "evidence": winner["evidence"],
            "scanned_count": len(shortlist), "quote_candidates": len(ranked),
            "candle_data_count": candle_data_count, "qualified_setups": len(setups),
            "data_error_count": len(errors), "data_errors": errors[:8],
        })
    except Exception as exc:
        result.update(status="DATA_ERROR", reason=f"{type(exc).__name__}: {str(exc)[:220]}")
    return result
