"""HT NEXUS — stock-only BTST/SWING scanner. Read-only Dhan data."""
import os
import time
import threading
import streamlit as st
import pandas as pd
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from market_data import DhanDataClient, DhanAPIError, generate_access_token, parse_universe
from backtest import run_backtest
from fno_universe import load_stock_fno_universe, UniverseError
from signal_ranking import select_strongest_signal
from scan_runner import run_stock_scan
from morning_sniper import run_morning_sniper, run_nifty_morning_backtest
from nifty_btst_rocket import run_nifty_btst_rocket
from order_block_intraday import run_order_block_intraday
from big_player_radar import parse_market_depth, depth_levels

IST=ZoneInfo("Asia/Kolkata")
st.set_page_config(page_title="HT NEXUS", page_icon="📈", layout="wide", initial_sidebar_state="collapsed")
# Responsive, app-like presentation for Android/mobile browsers. Streamlit remains a web app.
st.markdown("""
<style>
:root { color-scheme: light dark; }
.block-container { max-width: 1180px; padding-top: 1.15rem; padding-bottom: 2.5rem; }
[data-testid="stHeader"] { background: transparent; }
[data-testid="stMetric"] {
  border: 1px solid rgba(128,128,128,.22);
  border-radius: 14px;
  padding: 12px 14px;
  background: rgba(128,128,128,.055);
}
.stButton > button, .stDownloadButton > button, [data-testid="stFormSubmitButton"] > button {
  width: 100%; min-height: 46px; border-radius: 12px; font-weight: 650;
}
[data-testid="stDataFrame"] { border-radius: 12px; overflow: hidden; }
section[data-testid="stSidebar"] { min-width: 290px; }
@media (max-width: 768px) {
  .block-container { padding: .65rem .8rem 2rem; }
  h1 { font-size: 1.65rem !important; }
  h2 { font-size: 1.3rem !important; }
  h3 { font-size: 1.1rem !important; }
  [data-testid="stMetric"] { padding: 9px 10px; }
  .stButton > button, .stDownloadButton > button { min-height: 50px; }
  [data-testid="stHorizontalBlock"] { gap: .5rem; }
  [data-testid="stSidebar"] { width: min(88vw, 360px); }
}

[data-testid="stHeader"] { background:transparent; }
[data-testid="stAppViewContainer"] { background:linear-gradient(180deg,rgba(17,48,82,.045),transparent 320px); }
[data-testid="stMetric"] { border-radius:16px; box-shadow:0 5px 18px rgba(20,35,60,.055); }
[data-testid="stExpander"] { border-radius:15px; }

/* HT NEXUS neon market terminal */
.ht-radar-shell {background:radial-gradient(ellipse at 12% 0%,rgba(0,255,153,.12),transparent 38%),linear-gradient(145deg,#050b12,#091522 58%,#100d1d);border:1px solid rgba(0,255,160,.2);border-radius:22px;padding:18px;margin:8px 0 18px;box-shadow:0 0 34px rgba(0,255,150,.07),inset 0 0 28px rgba(0,180,130,.035);}
.ht-radar-kicker {color:#50ffc0;font-size:.68rem;letter-spacing:.2em;font-weight:900;}
.ht-radar-title {color:#f3fff9;font-size:1.55rem;font-weight:950;letter-spacing:.04em;margin:3px 0;}
.ht-radar-sub {color:#91a9b8;font-size:.78rem;}
.ht-tile-grid {display:grid;grid-template-columns:repeat(4,minmax(0,1fr));grid-auto-rows:88px;gap:9px;margin:12px 0 18px;}
.ht-stock-tile {position:relative;overflow:hidden;min-height:88px;border-radius:15px;padding:12px;background:linear-gradient(145deg,rgba(0,255,145,.18),rgba(5,24,31,.98));border:1px solid rgba(0,255,150,.55);box-shadow:inset 0 0 22px rgba(0,255,150,.08),0 0 15px rgba(0,255,150,.08);display:flex;flex-direction:column;justify-content:space-between;}
.ht-stock-tile.down {background:linear-gradient(145deg,rgba(255,35,100,.2),rgba(30,10,24,.98));border-color:rgba(255,55,105,.6);box-shadow:inset 0 0 22px rgba(255,35,100,.08),0 0 15px rgba(255,35,100,.07);}
.ht-stock-tile.flat {background:linear-gradient(145deg,rgba(110,150,170,.13),rgba(10,20,31,.97));border-color:rgba(140,180,200,.3);}
.ht-stock-tile.big {grid-column:span 2;grid-row:span 2;min-height:185px;padding:16px;}
.ht-stock-tile.medium {grid-column:span 2;min-height:88px;}
.ht-stock-name {color:#f4fff9;font-size:.9rem;font-weight:900;letter-spacing:.035em;}
.ht-stock-price {color:#fff;font-size:1.13rem;font-weight:850;margin-top:7px;}
.ht-stock-change {color:#5dffb0;font-size:.85rem;font-weight:950;}
.down .ht-stock-change {color:#ff6d91;}
.ht-stock-tile.big .ht-stock-name {font-size:1.15rem;}
.ht-stock-tile.big .ht-stock-price {font-size:1.8rem;}
.ht-stock-tile.big .ht-stock-change {font-size:1.35rem;}
.ht-stock-depth {color:#9bb4bf;font-size:.68rem;margin-top:5px;}
.ht-glow-line {height:3px;border-radius:8px;background:linear-gradient(90deg,#00ff9d,#12a6ff,transparent);margin:12px 0;}
@media(max-width:600px){.ht-radar-shell{padding:13px;border-radius:17px}.ht-tile-grid{grid-template-columns:repeat(2,minmax(0,1fr));grid-auto-rows:82px;gap:7px}.ht-stock-tile{min-height:82px;padding:9px}.ht-stock-tile.big{min-height:171px}.ht-stock-tile.medium{min-height:82px}}

.stButton > button { min-height:48px; border-radius:13px; font-weight:750; box-shadow:0 4px 12px rgba(25,65,110,.10); }
@media (max-width:768px) {
.block-container { padding:.55rem .65rem 1.5rem; }
h1 { font-size:1.55rem !important; } h2 { font-size:1.25rem !important; } h3 { font-size:1.08rem !important; }
[data-testid="stMetric"] { padding:9px 10px; }
[data-testid="stMetricValue"] { font-size:1.35rem; }
[data-testid="stHorizontalBlock"] { gap:.45rem; }
.stButton > button { min-height:52px; }
}

/* HT NEXUS LIGHT-BLUE PREMIUM THEME */
:root { color-scheme: dark; }
[data-testid="stAppViewContainer"] { background: radial-gradient(ellipse at 15% 0%,rgba(93,181,255,.16),transparent 34%),linear-gradient(180deg,#08172b 0%,#0b1d34 55%,#0d223b 100%) !important; color:#eaf5ff; }
[data-testid="stHeader"], [data-testid="stToolbar"] { background:transparent !important; }
.block-container { max-width:1180px; padding-top:.8rem; }
[data-testid="stMetric"], [data-testid="stExpander"], div[data-testid="stForm"], [data-testid="stDataFrame"] { background:rgba(24,52,82,.72) !important; border:1px solid rgba(143,204,255,.22) !important; border-radius:16px !important; }
.stButton>button, .stDownloadButton>button, [data-testid="stFormSubmitButton"]>button { background:linear-gradient(135deg,#b9e3ff,#72bdff) !important; color:#09213b !important; border:1px solid #a6d8ff !important; font-weight:850 !important; border-radius:14px !important; min-height:50px; }
.stButton>button:hover { background:linear-gradient(135deg,#d5efff,#91ceff) !important; border-color:#d5efff !important; }
[data-testid="stMarkdownContainer"] h1,[data-testid="stMarkdownContainer"] h2,[data-testid="stMarkdownContainer"] h3 { color:#eaf6ff; }
[data-testid="stCaptionContainer"], .stCaption { color:#a9c9e5 !important; }
[data-testid="stSidebar"] { background:#0b1b30; border-right:1px solid rgba(145,205,255,.2); }
[data-testid="stTextInput"] input,[data-testid="stNumberInput"] input { background:#102944; color:#eaf6ff; border-color:#4e83b1; }
.ht-radar-shell { background:radial-gradient(ellipse at 12% 0%,rgba(120,196,255,.22),transparent 38%),linear-gradient(145deg,#08172b,#123455 58%,#102b48) !important; border:1px solid rgba(145,205,255,.45) !important; box-shadow:0 0 32px rgba(90,175,255,.12) !important; }
.ht-radar-kicker,.ht-stock-change { color:#9bd6ff !important; }
.ht-radar-title,.ht-stock-name,.ht-stock-price { color:#eff8ff !important; }
.ht-stock-tile { background:linear-gradient(145deg,rgba(113,190,255,.24),rgba(10,31,52,.98)) !important; border-color:rgba(139,207,255,.55) !important; box-shadow:inset 0 0 20px rgba(104,183,255,.09),0 0 14px rgba(104,183,255,.07) !important; }
.ht-stock-tile.down { background:linear-gradient(145deg,rgba(255,90,120,.2),rgba(30,18,35,.98)) !important; }
.ht-glow-line { background:linear-gradient(90deg,#9bd6ff,#398bd1,transparent) !important; }

 /* MID-TONE BLUE THEME — balanced between dark and pale */
 :root { color-scheme: dark !important; }
 [data-testid="stAppViewContainer"] {
   background:linear-gradient(145deg,#365a7d 0%,#426b90 52%,#355b7d 100%) !important;
   color:#f2f7fc !important;
 }
 [data-testid="stApp"], [data-testid="stMain"], .main, .block-container { color:#f2f7fc !important; }
 [data-testid="stMarkdownContainer"], [data-testid="stMarkdownContainer"] p,
 [data-testid="stMarkdownContainer"] li, [data-testid="stMarkdownContainer"] label,
 [data-testid="stWidgetLabel"], [data-testid="stRadio"] label,
 [data-testid="stCheckbox"] label, [data-testid="stSelectbox"] label,
 [data-testid="stTextInput"] label, [data-testid="stNumberInput"] label { color:#f2f7fc !important; }
 [data-testid="stCaptionContainer"], .stCaption, small { color:#d2e2f0 !important; }
 [data-testid="stMetric"], [data-testid="stExpander"], div[data-testid="stForm"],
 [data-testid="stDataFrame"], [data-testid="stTable"] {
   background:#527697 !important; color:#f7fbff !important;
   border:1px solid rgba(210,232,250,.35) !important;
   box-shadow:0 4px 16px rgba(13,35,57,.14) !important;
 }
 [data-testid="stSidebar"] { background:#345775 !important; border-right:1px solid #789ab8 !important; }
 [data-testid="stTextInput"] input, [data-testid="stNumberInput"] input,
 [data-testid="stSelectbox"] div[data-baseweb="select"] > div, [data-testid="stDateInput"] input {
   background:#6889a7 !important; color:#ffffff !important; border-color:#a9c5dc !important;
 }
 [data-testid="stMetricLabel"], [data-testid="stMetricValue"], [data-testid="stMetricDelta"],
 [data-testid="stDataFrame"] * { color:#f7fbff !important; }
 .ht-radar-shell {
   background:linear-gradient(145deg,#456b8d,#527b9e 58%,#3e6688) !important;
   border:1px solid rgba(190,220,244,.48) !important;
   box-shadow:0 5px 18px rgba(13,35,57,.16) !important;
 }
 .ht-radar-kicker { color:#bce4ff !important; }
 .ht-radar-title, .ht-stock-name, .ht-stock-price { color:#f7fbff !important; }
 .ht-radar-sub, .ht-stock-depth { color:#d5e6f4 !important; }
 .ht-stock-tile {
   background:linear-gradient(145deg,#6689a8,#4c7192) !important;
   border-color:rgba(205,230,249,.48) !important;
   box-shadow:0 3px 12px rgba(13,35,57,.12) !important;
 }
 .ht-stock-tile.down { background:linear-gradient(145deg,#865f75,#694b65) !important; }
 .ht-stock-tile.flat { background:linear-gradient(145deg,#6b8297,#526d86) !important; }
 .ht-stock-change { color:#9ff0c5 !important; }
 .down .ht-stock-change { color:#ffd0dc !important; }

 /* Run buttons: pale sky-blue surface with dark readable lettering */
 .stButton > button, .stButton > button[kind="primary"],
 [data-testid="stFormSubmitButton"] > button, .stDownloadButton > button {
   background:linear-gradient(135deg,#d8efff 0%,#a9d9f7 100%) !important;
   color:#102b42 !important;
   -webkit-text-fill-color:#102b42 !important;
   border:1px solid #8fc5e9 !important;
   font-weight:900 !important;
   text-shadow:none !important;
   box-shadow:0 4px 12px rgba(12,48,78,.16) !important;
 }
 .stButton > button:hover, .stButton > button[kind="primary"]:hover {
   background:linear-gradient(135deg,#e9f6ff 0%,#c3e5fb 100%) !important;
   color:#081f33 !important;
   -webkit-text-fill-color:#081f33 !important;
   border-color:#6eafd9 !important;
 }
 /* Keep the premium blue-teal HT NEXUS header card */
 </style>
""", unsafe_allow_html=True)
st.markdown("""<div style="padding:22px 18px;border-radius:22px;background:linear-gradient(130deg,#101d38,#18527a,#07858a);color:white;margin:4px 0 18px"><div style="font-size:.72rem;letter-spacing:.16em;font-weight:800">DHAN LIVE DATA • TECHNICAL SCANNER</div><div style="font-size:2rem;font-weight:900;margin-top:5px">⚡ HT NEXUS</div><div style="font-size:.9rem">STOCK BTST · SWING · LIVE MARKET DATA</div><div style="margin-top:12px;font-size:.75rem;font-weight:750">LIVE DATA　•　TWO TARGETS + SL　•　READ-ONLY SIGNALS</div></div>""",unsafe_allow_html=True)

def _secret_or_env(key: str) -> str:
    """Read optional Streamlit secret safely; fall back to environment."""
    try:
        value = st.secrets.get(key, "")
    except Exception:
        value = ""
    return str(value or os.getenv(key, ""))

with st.sidebar:
    st.subheader("Configuration")
    client_id=st.text_input("Dhan Client ID", value=_secret_or_env("DHAN_CLIENT_ID"))
    auto_auth = bool(_secret_or_env("DHAN_PIN") and _secret_or_env("DHAN_TOTP_SECRET"))
    if auto_auth:
        st.success("Automatic Dhan login is configured (TOTP).")
        token = ""
    else:
        token=st.text_input("Dhan Access Token", value=_secret_or_env("DHAN_ACCESS_TOKEN"), type="password")
        st.info("For daily automatic login, configure DHAN_PIN and DHAN_TOTP_SECRET once in Streamlit Secrets.")
    strategy=st.selectbox("Strategy",["BTST","SWING"])
    # BTST's 3:15 confirmation is a one-minute close. Larger bars cannot
    # close inside the 3:16–3:29 scan window, so keep BTST on 1-minute candles.
    interval_options = ["1"] if strategy == "BTST" else ["1","5","15"]
    interval=st.selectbox("Intraday candle interval (minutes)",interval_options,index=0)
    lookback=st.slider("Intraday history (days)",20,90,20)
    daily_lookback=st.slider("Daily history (calendar days)",250,1500,500,step=50)
    capital=st.number_input("Backtest capital (₹)",min_value=10000,value=100000,step=10000)
    risk=st.slider("Risk per trade (%)",0.25,1.0,0.5,step=0.25)/100
    st.markdown("**NSE + BSE Stock F&O Universe**")
    st.caption("Dhan instrument master માંથી NSE/BSE OPTSTK underlyings exchange-wise load થશે. દરેક exchangeના quotes અને option-chain અલગથી validate થશે.")


@st.cache_resource(show_spinner=False)
def _shared_dhan_auth_state():
    """One process-wide Dhan auth cache shared across Streamlit browser sessions."""
    return {"lock": threading.RLock(), "cached": {}, "last_attempt": 0.0}


def _dhan_client(force_refresh: bool = False):
    """Share one Dhan token across sessions and obey the provider's 2-minute login limit."""
    cid = str(client_id).strip()
    if not cid:
        raise ValueError("Set DHAN_CLIENT_ID in Streamlit Secrets.")
    pin = _secret_or_env("DHAN_PIN")
    totp_secret = _secret_or_env("DHAN_TOTP_SECRET")
    fallback_token = _secret_or_env("DHAN_ACCESS_TOKEN") or str(token or "").strip()

    if pin and totp_secret:
        state = _shared_dhan_auth_state()
        with state["lock"]:
            cached = state.get("cached", {})
            expiry_text = cached.get("expiryTime", "")
            valid_until = None
            if expiry_text:
                try:
                    valid_until = datetime.fromisoformat(str(expiry_text).replace("Z", "+00:00"))
                    if valid_until.tzinfo is None:
                        valid_until = valid_until.replace(tzinfo=IST)
                except (TypeError, ValueError):
                    valid_until = None

            same_client_token = cached.get("client_id") == cid and bool(cached.get("accessToken"))
            token_is_valid = bool(valid_until and valid_until > datetime.now(IST) + timedelta(minutes=5))
            if same_client_token and token_is_valid and not force_refresh:
                return DhanDataClient(cid, cached["accessToken"])

            seconds_since_attempt = time.time() - float(state.get("last_attempt", 0) or 0)
            if seconds_since_attempt < 120:
                wait_seconds = max(1, int(120 - seconds_since_attempt))
                if force_refresh:
                    # This token has just been rejected with HTTP 401. Do not
                    # retry the same rejected fallback/cached token as if it were
                    # a recovery; wait for the permitted fresh-login window.
                    raise ValueError(
                        f"Dhan rejected the current token and its 2-minute refresh cooldown has "
                        f"{wait_seconds}s remaining. The app will not reuse the rejected token "
                        "or send another TOTP request early."
                    )
                if fallback_token:
                    state["fallback_reason"] = (
                        "Dhan token generation is in its 2-minute cooldown; "
                        "using the configured access-token fallback for this initial connection."
                    )
                    return DhanDataClient(cid, fallback_token)
                raise ValueError(
                    f"Dhan token login is in its 2-minute cooldown ({wait_seconds}s remaining). "
                    "The app will not send another TOTP request during this period."
                )

            # A process-wide lock prevents simultaneous browser sessions from
            # issuing duplicate generateAccessToken requests.
            state["last_attempt"] = time.time()
            try:
                fresh = generate_access_token(cid, pin, totp_secret)
                state["cached"] = {
                    "client_id": cid,
                    "accessToken": fresh["accessToken"],
                    "expiryTime": fresh.get("expiryTime", ""),
                }
                state.pop("fallback_reason", None)
                return DhanDataClient(cid, fresh["accessToken"])
            except Exception as auth_error:
                if fallback_token:
                    state["fallback_reason"] = str(auth_error)
                    return DhanDataClient(cid, fallback_token)
                raise ValueError(f"Dhan automatic TOTP login failed: {auth_error}") from auth_error

    if not fallback_token:
        raise ValueError(
            "Configure DHAN_PIN and DHAN_TOTP_SECRET for automatic login, "
            "or provide a valid 24-hour DHAN_ACCESS_TOKEN."
        )
    return DhanDataClient(cid, fallback_token)


@st.cache_data(ttl=21600, show_spinner=False)
def _cached_fno_universe():
    return load_stock_fno_universe()

@st.cache_data(ttl=43200, show_spinner=False)
def _cached_daily_candles(_client, client_id: str, security_id: str, from_date: str, exchange_segment: str = "NSE_EQ"):
    """Cache completed daily history per Dhan account, exchange and stock."""
    return _client.daily(security_id, exchange_segment, "EQUITY", datetime.strptime(from_date, "%Y-%m-%d").date())

try:
    with st.spinner("Dhan masterમાંથી NSE + BSE Stock F&O શેર load થઈ રહ્યા છે..."):
        universe = _cached_fno_universe()
    universe_error = None
except Exception as universe_exc:
    universe = []
    universe_error = str(universe_exc)
    st.error(f"F&O universe unavailable: {universe_error}. જૂની 10-stock listથી scan ચલાવવામાં આવશે નહીં.")

c1,c2,c3=st.columns(3)
c1.metric("Strategy",strategy)
c2.metric("NSE + BSE F&O",len(universe))
c3.metric("IST",datetime.now(IST).strftime("%d %b %Y, %H:%M:%S"))


st.markdown("### ⚡ QUICK RUN — MANUAL SCANNER")
st.caption("Automatic GitHub schedule ઉપરાંત અહીંથી તમે market window દરમિયાન જાતે scanner ચલાવી શકો છો. Manual run પણ એ જ Dhan live data અને signal rules વાપરે છે.")
run_col1, run_col2, run_col3, run_col4 = st.columns(4)
with run_col1:
    st.markdown("**NIFTY Morning Sniper**")
    if st.button("▶ RUN NIFTY SNIPER", key="manual_nifty_run", type="primary"):
        try:
            with st.spinner("Running NIFTY 5-minute live scan through Dhan..."):
                nifty_result = run_morning_sniper(client_override=_dhan_client())
            st.session_state["manual_nifty_result"] = nifty_result
        except Exception as manual_exc:
            st.session_state["manual_nifty_result"] = {"status":"DATA_ERROR","reason":f"{type(manual_exc).__name__}: manual NIFTY run failed."}
    nr = st.session_state.get("manual_nifty_result")
    if nr:
        status = nr.get("status","UNKNOWN")
        if status == "SIGNAL":
            st.success(f"NIFTY {nr.get('direction')} • {nr.get('strike')} • Entry ₹{nr.get('entry')} • SL ₹{nr.get('stop_loss')} • T1 ₹{nr.get('target_1')} • T2 ₹{nr.get('target_2')}")
            st.markdown("#### 📊 NIFTY Signal Chart — Why this trade?")
            st.info("Pattern: "+str(nr.get("pattern","Trend confirmation"))+" • Spot: ₹"+str(round(float(nr.get("spot",0)),2))+" • Relative volume: "+str(nr.get("relative_volume","N/A"))+"x")
            chart_rows = nr.get("chart_data", [])
            if chart_rows:
                chart_df = pd.DataFrame(chart_rows).set_index("time")
                st.line_chart(chart_df, height=230, use_container_width=True)
            evidence = nr.get("evidence", {})
            if evidence:
                st.markdown("**Signal confirmations**")
                st.write("  •  ".join(("✓ " if passed else "○ ") + name for name, passed in evidence.items()))
            st.caption(f"EMA21 ₹{nr.get('ema21',0):,.2f} · VWAP ₹{nr.get('vwap',0):,.2f} · VWMA20 ₹{nr.get('vwma20',0):,.2f} · Supertrend ₹{nr.get('supertrend',0):,.2f}")
        elif status == "NO_TRADE": st.warning("NIFTY NO_TRADE • "+str(nr.get("reason","No valid setup.")))
        else: st.error(f"NIFTY {status} • "+str(nr.get("reason","Outside scan window or data issue.")))
        with st.expander("NIFTY run details"): st.json(nr)
with run_col2:
    st.markdown("**BTST Stock Scanner**")
    st.caption("3:16 PM–3:29 PM IST • Full NSE + BSE stock-options scan; strongest exchange-validated CALL/PUT only")
    btst_run_clicked = st.button(
        "▶ RUN BTST STOCK SCANNER",
        key="manual_btst_run",
        type="primary",
        disabled=(not universe or strategy != "BTST"),
        use_container_width=True,
    )
    if strategy != "BTST":
        st.caption("પહેલાં ઉપર Strategy માં BTST પસંદ કરો.")
    elif not universe:
        st.caption("NSE F&O stock universe load થયા પછી button active થશે.")

with run_col3:
    st.markdown("**NIFTY BTST ROCKET**")
    st.caption("NIFTY 50 Index Options only • 3:15 PM–3:30 PM IST • next-session expiry")
    if st.button("🚀 RUN NIFTY BTST ROCKET", key="manual_nifty_btst_rocket", type="primary", use_container_width=True):
        try:
            with st.spinner("Checking NIFTY closing candles, futures-volume proxy and live option-chain depth..."):
                rocket_result = run_nifty_btst_rocket(client_override=_dhan_client())
            st.session_state["manual_nifty_btst_rocket_result"] = rocket_result
        except Exception as rocket_exc:
            st.session_state["manual_nifty_btst_rocket_result"] = {
                "status": "DATA_ERROR",
                "reason": f"{type(rocket_exc).__name__}: NIFTY BTST ROCKET run failed."
            }
    rr = st.session_state.get("manual_nifty_btst_rocket_result")
    if rr:
        rocket_status = rr.get("status", "UNKNOWN")
        if rocket_status == "SIGNAL":
            st.success(
                f"NIFTY {rr.get('direction')} {rr.get('strike')} • Expiry {rr.get('expiry')} • "
                f"Option LTP ₹{rr.get('option_ltp')} • Entry ₹{rr.get('entry')} • "
                f"SL ₹{rr.get('stop_loss')} • T1 ₹{rr.get('target_1')} • T2 ₹{rr.get('target_2')}"
            )
            st.caption(
                f"Spot ₹{rr.get('spot')} • Relative volume {rr.get('relative_volume')}x • "
                f"Spread {rr.get('spread_pct')}% • OI {rr.get('oi'):,} • "
                f"Volume {rr.get('option_volume'):,} • Quote age {rr.get('quote_age_seconds')}s"
            )
            if rr.get("chart_data"):
                st.line_chart(pd.DataFrame(rr["chart_data"]).set_index("time"), height=210, use_container_width=True)
            if rr.get("evidence"):
                st.write("  •  ".join(("✓ " if passed else "○ ") + name for name, passed in rr["evidence"].items()))
            st.caption("Read-only signal. BTST option contract is selected to remain valid beyond the overnight holding window; no order is placed.")
        elif rocket_status == "NO_TRADE":
            st.warning("NIFTY BTST ROCKET — NO TRADE • " + str(rr.get("reason", "No valid setup.")))
        elif rocket_status == "OUTSIDE_WINDOW":
            st.info("NIFTY BTST ROCKET • " + str(rr.get("reason", "")))
        else:
            st.error(f"NIFTY BTST ROCKET {rocket_status} • " + str(rr.get("reason", "Data issue.")))
        with st.expander("NIFTY BTST ROCKET diagnostics"):
            st.json(rr)


with run_col4:
    st.markdown("**ORDER BLOCK INTRADAY**")
    st.caption("NSE + BSE F&O • 09:25 AM–03:00 PM IST • Equity + Options")
    ob_clicked = st.button(
        "🧱 RUN ORDER BLOCK SCANNER",
        key="manual_order_block_intraday",
        type="primary",
        disabled=not universe,
        use_container_width=True,
    )
    if ob_clicked:
        try:
            with st.spinner("Scanning active F&O movers, 5-minute BOS, displacement, OB retest and live option liquidity..."):
                ob_result = run_order_block_intraday(_dhan_client(), universe)
            st.session_state["manual_order_block_intraday_result"] = ob_result
        except Exception as ob_exc:
            st.session_state["manual_order_block_intraday_result"] = {
                "status": "DATA_ERROR",
                "reason": f"{type(ob_exc).__name__}: Order Block scan failed."
            }
    ob = st.session_state.get("manual_order_block_intraday_result")
    if ob:
        ob_status = ob.get("status", "UNKNOWN")
        if ob_status == "SIGNAL":
            ob_side = "BUY" if ob.get("direction") == "LONG" else "SELL"
            st.success(
                f"{ob.get('symbol')} ({ob.get('exchange')}) • EQUITY {ob_side} • "
                f"Score {ob.get('score')}/100"
            )
            st.write(
                f"**{ob.get('pattern')}** · Entry ₹{ob.get('equity', {}).get('entry')} · "
                f"SL ₹{ob.get('equity', {}).get('stop_loss')} · "
                f"T1 ₹{ob.get('equity', {}).get('target_1')} · "
                f"T2 ₹{ob.get('equity', {}).get('target_2')}"
            )
            zone = ob.get("order_block", {})
            st.caption(
                f"Order Block ₹{zone.get('low')}–₹{zone.get('high')} · "
                f"Relative volume {ob.get('relative_volume')}x · "
                f"Scanned {ob.get('scanned_count')} active stocks"
            )
            opt = ob.get("options", {})
            if opt.get("status") == "VALID":
                st.info(
                    f"OPTIONS {opt.get('type')} {opt.get('strike')} • Expiry {opt.get('expiry')} · "
                    f"LTP ₹{opt.get('ltp')} · Entry ₹{opt.get('entry')} · "
                    f"SL ₹{opt.get('stop_loss')} · T1 ₹{opt.get('target_1')} · T2 ₹{opt.get('target_2')}"
                )
                st.caption(
                    f"OI {opt.get('oi'):,} · Volume {opt.get('volume'):,} · "
                    f"Spread {opt.get('spread_pct')}% · Delta {opt.get('delta')} · "
                    f"Quote age {opt.get('quote_age_seconds')}s"
                )
            else:
                st.warning("Equity setup valid; Options: " + str(opt.get("reason", opt.get("status", "No valid contract."))))
            st.write("  •  ".join(("✓ " if passed else "○ ") + name for name, passed in ob.get("evidence", {}).items()))
            st.caption("Read-only signal. Equity and option orders are never placed automatically.")
        elif ob_status == "NO_TRADE":
            st.warning("ORDER BLOCK — NO TRADE • " + str(ob.get("reason", "No confirmed retest.")))
        elif ob_status == "OUTSIDE_WINDOW":
            st.info("ORDER BLOCK • " + str(ob.get("reason", "")))
        else:
            st.error(f"ORDER BLOCK {ob_status} • " + str(ob.get("reason", "Data issue.")))
        with st.expander("Order Block scan diagnostics"):
            st.json(ob)

if strategy=="BTST" and not (datetime.strptime("15:16","%H:%M").time()<=datetime.now(IST).time().replace(tzinfo=None)<=datetime.strptime("15:29","%H:%M").time()):
    st.info("BTST ONE-CLICK window: 3:16 PM–3:29 PM IST. Press after the 3:15 one-minute candle closes; the scanner checks the 3:00–3:14 shortlist plus the completed 3:15+ confirmation, then fetches the matching CALL/PUT automatically.")

if st.button("🔌 Test Dhan API Connection"):
    try:
        try:
            profile = _dhan_client().profile()
        except DhanAPIError as first_error:
            # A cached/secret token may have expired before its local expiry metadata.
            # Retry once through the guarded TOTP refresh path on an actual profile 401.
            if "(HTTP 401)" not in str(first_error):
                raise
            st.warning("Dhan rejected the current token. Trying one guarded automatic token refresh...")
            profile = _dhan_client(force_refresh=True).profile()
        st.success("Dhan API authentication successful.")
        st.write({"Client ID matches":str(profile.get("dhanClientId"))==str(client_id).strip(),
                  "Token validity":profile.get("tokenValidity","Not returned"),
                  "Data API plan":profile.get("dataPlan","Not returned"),
                  "Data validity":profile.get("dataValidity","Not returned")})
    except Exception as e:
        st.error(f"Dhan connection test failed: {e}")
        st.caption("If Dhan says token generation is limited to once every 2 minutes, wait for the cooldown and run this test again. A manually supplied DHAN_ACCESS_TOKEN must also be current and belong to this Client ID.")

if btst_run_clicked:
    scan_started_at = datetime.now(IST)
    # Never leave yesterday's/previous-strategy signal visible if this scan errors or returns NO TRADE.
    for stale_key in ("market_pulse", "stock_signals", "stock_signals_strategy", "stock_option_result",
                      "stock_option_error", "scan_duration_sec", "btst_phase_status",
                      "scan_integrity", "live_nse_eq_quote_fetched_at", "live_nse_eq_quote_count",
                      "nse_scan_snapshot", "nse_scan_errors", "nse_scan_fetched_at",
                      "nse_scan_available", "exchange_coverage"):
        st.session_state.pop(stale_key, None)
    try:
        client=_dhan_client()
        signals=[]; diagnostics=[]; progress=st.progress(0)
        with st.spinner("Fetching NSE + BSE live quotes, candles and exchange-matched option chains..."):
            output = run_stock_scan(
                client=client,
                universe=universe,
                strategy=strategy,
                interval=interval,
                lookback_days=lookback,
                daily_lookback_days=daily_lookback,
                scan_started_at=scan_started_at,
                tv_screener=None,
                progress_callback=progress.progress,
                daily_candles_loader=_cached_daily_candles,
                clock=lambda: datetime.now(IST),
                max_workers=4,
            )
            result = output.result
            st.session_state["market_pulse"] = output.market_pulse
            st.session_state["exchange_coverage"] = output.exchange_coverage
            st.session_state["live_nse_eq_quote_fetched_at"] = output.quote_fetched_at.strftime("%d-%b-%Y %H:%M:%S IST")
            st.session_state["live_nse_eq_quote_count"] = output.quote_count
            st.session_state["nse_scan_snapshot"] = output.nse_snapshot
            st.session_state["nse_scan_errors"] = output.nse_errors
            st.session_state["nse_scan_fetched_at"] = datetime.now(IST).strftime("%d-%b-%Y %H:%M:%S IST")
            st.session_state["nse_scan_available"] = output.nse_available
            st.session_state["scan_integrity"] = result.coverage
            st.session_state["stock_diagnostics"] = result.diagnostics
            st.session_state["btst_phase_status"] = result.phase
            st.session_state["stock_signals"] = result.signals
            st.session_state["stock_signals_strategy"] = strategy
            st.session_state["stock_option_result"] = result.option_result
            if result.option_error:
                st.session_state["stock_option_error"] = result.option_error
            st.session_state["scan_duration_sec"] = result.duration_seconds
    except Exception as e:
        st.error(f"Data/API error: {e}")

if "scan_duration_sec" in st.session_state:
    st.caption(f"Last one-click scan completed in {st.session_state['scan_duration_sec']:.1f} seconds (includes automatic option-chain check when a stock qualifies).")

exchange_coverage = st.session_state.get("exchange_coverage", {})
if exchange_coverage:
    fallbacks = [segment for segment, detail in exchange_coverage.items()
                 if detail.get("status") == "FALLBACK"]
    if fallbacks:
        healthy = [segment for segment, detail in exchange_coverage.items()
                   if detail.get("status") == "PASS"]
        st.warning(
            f"{', '.join(fallbacks)} live feed unavailable. Scanner safely continued with "
            f"{', '.join(healthy)} only; this result is not a cross-exchange comparison."
        )
    elif exchange_coverage.get("NSE_EQ", {}).get("status") == "PASS" and exchange_coverage.get("BSE_EQ", {}).get("status") == "PASS":
        st.success("NSE + BSE live equity feeds available. BTST winner is ranked across both exchanges.")
    elif exchange_coverage.get("BSE_EQ", {}).get("status") == "NO_OPTSTK":
        st.info("Dhan instrument master currently has no BSE stock-option underlyings; NSE stock-options scan remains active.")

# Tredye-inspired market pulse: context only, never a NIFTY/index gate.
pulse = st.session_state.get("market_pulse", {})
if pulse.get("status") == "AVAILABLE":
    st.subheader("📡 HT NEXUS — F&O MARKET PULSE")
    st.caption("Dhan live NSE_EQ quotes across the scanned F&O stock universe. This is market context only; it never blocks a valid BTST/SWING stock setup.")
    p1, p2, p3, p4 = st.columns(4)
    p1.metric("Breadth", pulse.get("pulse", "MIXED"))
    p2.metric("Advances / Declines", f"{pulse.get('advances', 0)} / {pulse.get('declines', 0)}")
    p3.metric("Median stock move", f"{pulse.get('median_change_pct', 0):+.2f}%")
    p4.metric("Stocks covered", f"{pulse.get('stocks_covered', 0)} / {pulse.get('expected_stocks', 0)}")
    p5, p6, p7 = st.columns(3)
    p5.metric("Turnover pressure proxy", f"{pulse.get('turnover_imbalance_pct', 0):+.1f}%")
    depth_value = pulse.get("depth_imbalance_pct")
    p6.metric("Visible 5-level depth", "N/A" if depth_value is None else f"{depth_value:+.1f}%")
    p7.metric("Sector labels available", f"{pulse.get('sector_coverage', 0)}")
    with st.expander("F&O Radar — top movers and volume leaders", expanded=False):
        movers_col, losers_col = st.columns(2)
        gainers = pulse.get("top_gainers", [])
        losers = pulse.get("top_losers", [])
        volume_leaders = pulse.get("top_volume", [])
        with movers_col:
            st.markdown("**Top gainers**")
            if gainers:
                st.dataframe(pd.DataFrame(gainers)[["Stock", "LTP", "Change %", "Volume"]], use_container_width=True, hide_index=True)
            else:
                st.caption("No gainers in the current quote set.")
        with losers_col:
            st.markdown("**Top losers**")
            if losers:
                st.dataframe(pd.DataFrame(losers)[["Stock", "LTP", "Change %", "Volume"]], use_container_width=True, hide_index=True)
            else:
                st.caption("No losers in the current quote set.")
        st.markdown("**Highest day-volume stocks**")
        if volume_leaders:
            st.dataframe(pd.DataFrame(volume_leaders)[["Stock", "LTP", "Change %", "Volume"]], use_container_width=True, hide_index=True)
        sectors = pulse.get("sector_strength", [])
        if sectors:
            st.markdown("**Sector strength (only where reliable sector labels exist)**")
            st.dataframe(pd.DataFrame(sectors), use_container_width=True, hide_index=True)
        else:
            st.caption("Sector strength is not shown because the current Dhan F&O instrument universe does not provide verified sector labels.")
    st.caption("Turnover pressure = LTP × day volume, weighted by positive/negative movers; it is a proxy, not actual FII/DII flow. Visible depth can be cancelled and is not proof of institutional orders.")
elif pulse.get("status") == "UNAVAILABLE":
    st.warning("F&O Market Pulse unavailable: " + str(pulse.get("reason", "Dhan quote data missing.")))


if "stock_signals" in st.session_state and st.session_state.get("stock_signals_strategy") == strategy:
    signals=st.session_state["stock_signals"]
    st.subheader("Strongest NSE / BSE Stock BTST / SWING Signal")
    if signals:
        phase = st.session_state.get("btst_phase_status", "NORMAL")
        if strategy == "BTST" and phase == "CONFIRMED":
            st.info("BTST stock setup passed the 3:00–3:14 shortlist and fresh 3:15+ confirmation; Dhan option validation is required. NSE public data is supplementary corroboration when available.")
        # Keep exactly one highest-scoring qualifying stock; never mix weaker signals.
        best=select_strongest_signal(signals)
        df=pd.DataFrame([{"Stock":best["symbol"],"Exchange":best.get("exchange","NSE"),"Strategy":best["strategy"],"Side":best["side"],"Entry":round(best["entry"],2),"Stop Loss":round(best["stop_loss"],2),"Target 1":round(best.get("target1",best["target"]),2),"Target 2":round(best.get("target2",best["target"]),2),"R:R":round(best["risk_reward"],2),"Score":best["score"],"Rank Score":best.get("rank_score",0),"Status":best.get("score_label","WATCHLIST"),"Sector":best.get("sector","")}])
        st.dataframe(df,use_container_width=True,hide_index=True)
        st.write(best["reasons"])
        st.markdown("#### 📊 Stock Signal Chart — Why this trade?")
        st.info("Pattern: "+str(best.get("pattern","TREND CONTINUATION"))+" • Setup score: "+str(best.get("score","N/A"))+"/100 • Rank: "+str(best.get("rank_score","N/A")))
        chart_rows = best.get("chart_data", [])
        if chart_rows:
            chart_df = pd.DataFrame(chart_rows).set_index("time")
            st.line_chart(chart_df, height=230, use_container_width=True)
        evidence = best.get("evidence", {})
        if evidence:
            st.markdown("**Signal confirmations**")
            st.write("  •  ".join(("✓ " if passed else "○ ") + name for name, passed in evidence.items()))
        st.caption("Chart shows completed Dhan candles with EMA20/EMA50, VWAP and the relevant breakout/breakdown level. It explains the signal; it does not guarantee follow-through.")
        live_quote = best.get("live_quote", {})
        if live_quote:
            st.success(
                f"Dhan real-time {best.get('exchange_segment', 'NSE_EQ')} quote PASS • LTP ₹{live_quote['last_price']:.2f} • "
                f"last trade {live_quote['last_trade_time']} • age {live_quote['quote_age_seconds']:.0f}s • "
                f"day volume {live_quote['volume']:,} • candle deviation {live_quote['candle_deviation_atr']:.2f} ATR"
            )
        nsec = best.get("nse_confirmation", {})
        if nsec.get("aligned"):
            st.success("NSE stock corroboration: PASS • " + ", ".join(nsec.get("evidence", [])))
            st.caption(nsec.get("reason", ""))
        elif nsec.get("conflict"):
            st.error("NSE data conflicts with the Dhan stock direction. Candidate rejected. " + nsec.get("reason", ""))
        else:
            st.info("NSE public snapshot was unavailable or did not independently match this stock. Dhan candle checks remain primary; no NSE bonus was added. " + nsec.get("reason", ""))
        if best.get("strategy") == "BTST" and best.get("btst_quality"):
            st.markdown("**BTST Closing Quality**")
            st.json(best["btst_quality"])
        if best.get("score_label") in ("STRONG","QUALIFIED"):
            st.info(f"Stock setup passed technical checks: {best['symbol']} | Entry ₹{best['entry']:.2f} | SL ₹{best['stop_loss']:.2f} | Target ₹{best['target']:.2f}. Final trade still requires a liquid option contract.")
        else:
            st.warning(f"Best WATCHLIST candidate only: {best['symbol']} | Score {best['score']}/100 — not a confirmed trade.")
        st.caption(f"Scanned {len(universe)} NSE + BSE exchange listings; {len(signals)} passed stock confirmations. Winner is ranked across both exchanges.")
        option_result = st.session_state.get("stock_option_result")
        if option_result and option_result.get("best"):
            contract = option_result["best"]
            st.success(f"FINAL OPTION-CHECKED CANDIDATE: {best['symbol']} {contract['Type']} {contract['Strike']} • Expiry {contract['Expiry']} • LTP ₹{contract['LTP']:.2f} • Indicative buy ₹{contract['BUY (Ask)']:.2f} • Spread {contract['Spread %']:.2f}% • OI {contract['OI']:,} • Volume {contract['Volume']:,}")
            st.caption(f"Premium SL ₹{contract['SL']:.2f} • T1 ₹{contract['Target 1']:.2f} • T2 ₹{contract['Target 2']:.2f} • Delta {contract['Delta']:.3f} • Read-only; no order is placed.")
            st.caption(f"Option quote verified: {contract.get('Quote Time', 'N/A')} • age {contract.get('Quote Age (s)', 999):.0f}s • source {contract.get('Quote Source', 'Dhan F&O snapshot')}")
        elif st.session_state.get("stock_option_error"):
            st.error("NO TRADE — stock setup passed, but Dhan option validation failed. " + st.session_state["stock_option_error"])
        else:
            st.error("NO TRADE — no CALL/PUT contract passed fresh quote, premium, spread, OI, volume and two-sided depth validation.")
        st.divider()
        st.caption("Only BTST and Swing stock strategies are scanned. NIFTY is not a required stock filter. No auto orders.")
    else:
        diagnostics = st.session_state.get("stock_diagnostics", [])
        scan_errors = [
            d for d in diagnostics
            if str(d.get("Status", "")).startswith(
                ("SCAN ERROR:", "Dhan rejected", "Network error", "Dhan HTTP", "Dhan API", "INCOMPLETE SCAN:")
            )
        ]
        all_data_failed = bool(diagnostics) and len(scan_errors) == len(diagnostics)
        all_insufficient = bool(diagnostics) and all(str(d.get("Status", "")).startswith("Insufficient history") for d in diagnostics)
        integrity = st.session_state.get("scan_integrity", {})
        phase = st.session_state.get("btst_phase_status", "NORMAL")
        if strategy == "BTST" and phase == "OUTSIDE_WINDOW":
            st.warning("BTST scan was outside the 3:16–3:29 PM IST window. This is not a market NO TRADE result.")
        elif not integrity.get("complete", True):
            st.error(
                f"INCOMPLETE SCAN — {integrity.get('processed', 0)}/{integrity.get('expected', 0)} "
                f"stocks screened; {integrity.get('failed', 0)} data/history failures. "
                "This is NOT a genuine NO TRADE result. " + integrity.get("reason", "")
            )
        elif all_data_failed:
            st.error("DATA / SCAN ERROR — every stock worker failed before a complete technical evaluation. This is NOT a genuine NO TRADE result. Check the per-stock error details below.")
        elif scan_errors:
            st.warning(f"INCOMPLETE SCAN — {len(scan_errors)} of {len(diagnostics)} stock workers had data/API/processing errors. This result is NOT a verified NO TRADE; review the per-stock errors below.")
        elif all_insufficient:
            st.warning("INSUFFICIENT DATA — required candle histories were missing for every scanned stock. This is NOT a genuine NO TRADE result. Check the candle counts below.")
        else:
            inactive_quotes = int(integrity.get("inactive_quotes", 0))
            insufficient_history = int(integrity.get("insufficient_history", 0))
            if inactive_quotes > 0 and inactive_quotes == int(integrity.get("expected", -1)):
                st.warning("NO TRADE — no NSE/BSE stock-option underlying had a fresh, non-zero-volume quote at scan time.")
            else:
                st.warning("No stock passed the confirmation rules in this scan. This is a genuine NO TRADE result, not an index signal.")
            if inactive_quotes or insufficient_history:
                st.caption(
                    f"Eligibility exclusions: {inactive_quotes} stock(s) had stale/zero-volume NSE_EQ quotes; "
                    f"{insufficient_history} stock(s) lacked the required candle history. "
                    "These exclusions do not block otherwise complete screening of the remaining eligible stocks."
                )
    if st.session_state.get("stock_diagnostics"):
        with st.expander("Per-stock data diagnostics"):
            st.dataframe(pd.DataFrame(st.session_state["stock_diagnostics"]),use_container_width=True,hide_index=True)



st.divider()
st.subheader("🐋 HT NEXUS — BIG PLAYER RADAR")
st.caption("Separate read-only market-depth dashboard. It does not change or call the NIFTY Morning Sniper or BTST/SWING signal engines.")
st.info("Live view uses Dhan NSE_EQ quote + five-level market depth snapshots. Auto-refresh runs every 5 seconds only while this page is open and the NSE market is open. Large visible quantity is liquidity, not proof of FII identity or an executed block trade.")
radar_auto = st.toggle("Enable live auto-refresh (5 seconds)", value=True, key="radar_auto_refresh")

@st.fragment(run_every="5s")
def _render_big_player_radar():
    now = datetime.now(IST)
    market_open = (now.weekday() < 5 and
                   datetime.strptime("09:15", "%H:%M").time() <= now.time().replace(tzinfo=None) <=
                   datetime.strptime("15:30", "%H:%M").time())
    st.caption("Market status: " + ("OPEN • NSE" if market_open else "CLOSED • last snapshot can be viewed; live refresh is paused"))
    if not universe:
        st.warning("NSE Stock F&O universe is unavailable. Radar will not use a guessed stock list.")
        return
    if not market_open and "radar_snapshot" not in st.session_state:
        st.info("Open during NSE market hours (09:15–15:30 IST) to start live depth snapshots.")
        return
    should_fetch = market_open and radar_auto
    if should_fetch or "radar_snapshot" not in st.session_state:
        try:
            radar_client = _dhan_client()
            radar_universe = [x for x in universe if x.get("exchange", "NSE") == "NSE"]
            ids = [str(x["security_id"]) for x in radar_universe if x.get("security_id")]
            with st.spinner("Fetching Dhan live market depth for NSE Stock F&O..."):
                try:
                    raw = radar_client.quote(ids, "NSE_EQ")
                except DhanAPIError as quote_error:
                    # A cached token can be revoked/invalidated before its stated expiry.
                    # On HTTP 401, discard it and perform exactly one fresh TOTP login.
                    if "HTTP 401" not in str(quote_error) or not (_secret_or_env("DHAN_PIN") and _secret_or_env("DHAN_TOTP_SECRET")):
                        raise
                    st.session_state.pop("dhan_auto_auth", None)
                    st.session_state.pop("dhan_auth_fallback_reason", None)
                    radar_client = _dhan_client(force_refresh=True)
                    raw = radar_client.quote(ids, "NSE_EQ")
            radar_frame = parse_market_depth(raw, radar_universe)
            if radar_frame.empty:
                st.warning("Dhan returned no usable NSE_EQ depth rows. Check the Dhan Data API entitlement and market status.")
            else:
                st.session_state["radar_snapshot"] = radar_frame
                st.session_state["radar_snapshot_time"] = datetime.now(IST).strftime("%d-%b-%Y %H:%M:%S IST")
                st.session_state.pop("radar_error", None)
        except Exception as radar_exc:
            st.session_state["radar_error"] = str(radar_exc)
    if st.session_state.get("radar_error"):
        st.error("Radar data error: " + st.session_state["radar_error"])
    frame = st.session_state.get("radar_snapshot")
    if frame is None or frame.empty:
        st.info("No market-depth snapshot is available yet.")
        return
    st.markdown("""
    <div class="ht-radar-shell">
      <div class="ht-radar-kicker">NSE • DHAN MARKETFEED • READ ONLY</div>
      <div class="ht-radar-title">🐋 BIG PLAYER RADAR</div>
      <div class="ht-radar-sub">LIVE LIQUIDITY MAP · STOCK MOMENTUM · FIVE-LEVEL DEPTH</div>
      <div class="ht-glow-line"></div>
    </div>
    """, unsafe_allow_html=True)
    st.caption("Last Dhan snapshot: " + st.session_state.get("radar_snapshot_time", "unknown"))
    buy_total = int(frame["Bid Qty (5L)"].sum())
    sell_total = int(frame["Ask Qty (5L)"].sum())
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Stocks with depth", len(frame))
    m2.metric("5-level Bid Qty", f"{buy_total:,}")
    m3.metric("5-level Ask Qty", f"{sell_total:,}")
    m4.metric("Net depth", f"{(buy_total-sell_total):+,}")
    # Percentage leaders first: larger cards represent larger absolute day moves.
    tile_frame = frame.copy()
    tile_frame["_move"] = pd.to_numeric(tile_frame["Change %"], errors="coerce").fillna(0).abs()
    tile_frame = tile_frame.sort_values(["_move", "Volume"], ascending=False).head(36)
    tile_cards = []
    for rank, (_, item) in enumerate(tile_frame.iterrows()):
        change = float(item["Change %"])
        imbalance = float(item["Depth Imbalance %"])
        tile_class = "up" if change > 0.15 else ("down" if change < -0.15 else "flat")
        size_class = "big" if rank < 2 else ("medium" if rank < 8 else "")
        sign = "+" if change > 0 else ""
        tile_cards.append(
            f'<div class="ht-stock-tile {tile_class} {size_class}">'
            f'<div><div class="ht-stock-name">#{rank+1} · {item["Stock"]}</div>'
            f'<div class="ht-stock-price">₹{float(item["LTP"]):,.2f}</div></div>'
            f'<div><div class="ht-stock-change">{sign}{change:.2f}%</div>'
            f'<div class="ht-stock-depth">DEPTH IMBALANCE {imbalance:+.1f}% · VOL {int(item["Volume"]):,}</div></div>'
            f'</div>'
        )
    if tile_cards:
        st.markdown("**TOP PERCENTAGE MOVERS · BIGGER MOVE = BIGGER TILE**", help="Ranked by absolute daily percentage change. Green = positive move; red = negative move. Values come from Dhan's live NSE_EQ snapshot.")
        st.markdown('<div class="ht-tile-grid">' + "".join(tile_cards) + '</div>', unsafe_allow_html=True)
    symbols = sorted(frame["Stock"].dropna().astype(str).unique().tolist())
    if symbols:
        chosen = st.selectbox("Inspect five-level order book", symbols, key="radar_selected_symbol")
        levels = depth_levels(frame, chosen)
        st.markdown("**" + chosen + " • five-level market depth**")
        st.dataframe(levels, use_container_width=True, hide_index=True)
    st.caption("Interpretation: positive depth imbalance = more displayed bid quantity; negative = more displayed ask quantity. Orders can be cancelled/changed. This is not participant identity, guaranteed support/resistance, or proof of a block deal. FII/DII cash-market figures and exchange-reported block/bulk deals are separate datasets and are not tick-by-tick participant feeds.")

_render_big_player_radar()

with st.expander("📊 NIFTY SNIPER BACKTEST"):
    st.caption("NIFTY morning setupનું historical replay. આ NIFTY spot/index points આધારિત backtest છે; historical option premium/IV/spread નો backtest નથી.")
    nifty_bt_days = st.selectbox("NIFTY history (calendar days)", [30, 60, 90], index=2, key="nifty_bt_days")
    if st.button("▶ RUN NIFTY SNIPER BACKTEST", key="run_nifty_backtest"):
        try:
            with st.spinner(f"Downloading NIFTY 5-minute history for {nifty_bt_days} days and replaying 09:30 setups..."):
                nifty_bt = run_nifty_morning_backtest(_dhan_client(), nifty_bt_days)
            st.metric("Historical 5-minute candles", nifty_bt["candles"])
            st.json(nifty_bt["summary"])
            if nifty_bt["trades"].empty:
                st.warning("આ સમયગાળામાં કોઈ valid NIFTY morning setup મળ્યો નથી.")
            else:
                st.dataframe(nifty_bt["trades"], use_container_width=True, hide_index=True)
                st.download_button("Download NIFTY backtest CSV", nifty_bt["trades"].to_csv(index=False), file_name="HT_NEXUS_NIFTY_Sniper_Backtest.csv", mime="text/csv")
        except Exception as e:
            st.error(f"NIFTY backtest error: {type(e).__name__}: {e}")

with st.expander("📈 BTST STOCK SCANNER BACKTEST"):
    st.caption("Full NSE Stock F&O universeમાંથી પસંદ કરેલા stockનું BTST-only 1-minute OHLC backtest. Historical option-chain premium replay ઉપલબ્ધ નથી.")
    bt_symbols = [f"{x['symbol']} ({x.get('exchange', 'NSE')})" for x in universe]
    if bt_symbols:
        bt_symbol = st.selectbox("BTST backtest stock", bt_symbols, key="btst_backtest_symbol")
        bt_days = st.selectbox("BTST history (calendar days)", [30, 60, 90], index=2, key="btst_backtest_days")
        bt_daily_days = st.selectbox("Daily trend history (calendar days)", [250, 365, 500, 750], index=2, key="btst_daily_history")
        if st.button("▶ RUN BTST STOCK BACKTEST", key="run_btst_backtest"):
            try:
                item = next(x for x in universe if f"{x['symbol']} ({x.get('exchange', 'NSE')})" == bt_symbol)
                client = _dhan_client()
                end = datetime.now(IST).replace(tzinfo=None)
                with st.spinner(f"Downloading {bt_symbol} 1-minute + daily candles and replaying BTST setups..."):
                    exchange_segment = item.get("exchange_segment", "NSE_EQ")
                    intra = client.intraday(item["security_id"], exchange_segment, "EQUITY", "1", end-timedelta(days=bt_days), end)
                    daily = client.daily(item["security_id"], exchange_segment, "EQUITY", datetime.now(IST).date()-timedelta(days=bt_daily_days))
                a, b = st.columns(2)
                a.metric("1-minute candles", len(intra))
                b.metric("Daily candles", len(daily))
                if intra.empty or daily.empty:
                    st.error("Dhan historical candle data is empty. Verify data API access and selected history.")
                else:
                    bt_result = run_backtest(bt_symbol, intra, daily, "BTST", capital, risk)
                    st.json(bt_result["summary"])
                    if bt_result["summary"]["total_trades"] == 0:
                        st.warning("આ સમયગાળામાં હાલના BTST rules મુજબ કોઈ historical entry મળી નથી. Zero trades એ performance result નથી.")
                    if not bt_result["trades"].empty:
                        st.dataframe(bt_result["trades"], use_container_width=True, hide_index=True)
                        st.download_button("Download BTST backtest CSV", bt_result["trades"].to_csv(index=False), file_name=f"{bt_symbol}_BTST_backtest.csv", mime="text/csv")
            except Exception as e:
                st.error(f"BTST backtest error: {type(e).__name__}: {e}")
    else:
        st.warning("NSE/BSE Stock F&O universe unavailable; BTST backtest cannot load a verified stock.")

with st.expander("Paper Trading Journal"):
    with st.form("paper_form"):
        sym=st.text_input("Stock symbol"); side=st.selectbox("Side",["LONG","SHORT"])
        entry=st.number_input("Entry",min_value=0.0,format="%.2f"); stop=st.number_input("Stop Loss",min_value=0.0,format="%.2f"); target=st.number_input("Target",min_value=0.0,format="%.2f")
        submitted=st.form_submit_button("Add paper trade")
    if submitted and sym and entry>0 and stop>0 and target>0:
        st.session_state.setdefault("paper_trades",[]).append({"time":datetime.now(IST).isoformat(),"symbol":sym.upper(),"side":side,"entry":entry,"stop":stop,"target":target,"status":"OPEN"})
    if st.session_state.get("paper_trades"): st.dataframe(pd.DataFrame(st.session_state["paper_trades"]),use_container_width=True)
st.divider()
st.caption("Read-only analytics. No automatic order placement. Signals are not guaranteed; validate on paper before live use.")
