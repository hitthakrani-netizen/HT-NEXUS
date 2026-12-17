"""Build the complete NSE stock-option universe from Dhan's daily instrument master."""
from __future__ import annotations

from io import BytesIO
import re

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

def _retrying_session() -> requests.Session:
    """Retry transient DNS, connection, and throttling failures downloading Dhan's master."""
    session = requests.Session()
    retry = Retry(
        total=4, connect=4, read=2, status=2, backoff_factor=0.75,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(("GET",)),
        respect_retry_after_header=True,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=2, pool_maxsize=2)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session

MASTER_URL = "https://images.dhan.co/api-data/api-scrip-master-detailed.csv"


class UniverseError(RuntimeError):
    """Raised when the current Dhan master cannot produce a trustworthy F&O universe."""


def _clean_text(value) -> str:
    if pd.isna(value):
        return ""
    return str(value).strip().upper()


def _clean_security_id(value) -> str:
    """Normalize CSV numeric IDs such as 1333, 1333.0, or whitespace-padded values."""
    if pd.isna(value):
        return ""
    raw = str(value).strip()
    if not raw:
        return ""
    try:
        number = float(raw)
        if number.is_integer() and number > 0:
            return str(int(number))
    except (TypeError, ValueError, OverflowError):
        pass
    return ""


def load_stock_fno_universe(timeout: int = 30) -> list[dict]:
    """Return NSE and BSE cash underlyings backed by active OPTSTK contracts.

    Each row retains its own exchange-specific cash ID and segment. Matching is
    done within the same exchange only; index options and non-EQ cash series are
    excluded. The caller must still validate live quotes and option-chain legs.
    """
    try:
        response = _retrying_session().get(
            MASTER_URL,
            headers={"User-Agent": "HT-NEXUS/1.0", "Accept": "text/csv,*/*"},
            timeout=timeout,
        )
        response.raise_for_status()
        frame = pd.read_csv(BytesIO(response.content), low_memory=False)
    except Exception as exc:
        raise UniverseError(f"Dhan instrument master download/parse failed: {exc}") from exc

    required = {
        "EXCH_ID", "SEGMENT", "SECURITY_ID", "INSTRUMENT",
        "UNDERLYING_SECURITY_ID", "UNDERLYING_SYMBOL", "SYMBOL_NAME",
    }
    missing = required.difference(frame.columns)
    if missing:
        raise UniverseError(
            "Dhan detailed instrument master schema changed; missing columns: "
            + ", ".join(sorted(missing))
        )

    for col in ("EXCH_ID", "SEGMENT", "INSTRUMENT"):
        frame[col] = frame[col].map(_clean_text)

    rows = []
    for exchange, cash_segment, option_segment in (
        ("NSE", "NSE_EQ", "NSE_FNO"),
        ("BSE", "BSE_EQ", "BSE_FNO"),
    ):
        opt = frame[
            (frame["EXCH_ID"] == exchange)
            & (frame["SEGMENT"] == "D")
            & (frame["INSTRUMENT"] == "OPTSTK")
        ].copy()
        if opt.empty:
            continue

        cash_mask = (
            (frame["EXCH_ID"] == exchange)
            & (frame["SEGMENT"] == "E")
            & (frame["INSTRUMENT"] == "EQUITY")
        )
        if "SERIES" in frame.columns:
            cash_mask &= frame["SERIES"].map(_clean_text).eq("EQ")
        cash = frame.loc[cash_mask].copy()
        if cash.empty:
            continue

        cash["_security_id"] = cash["SECURITY_ID"].map(_clean_security_id)
        cash["_symbol"] = cash["SYMBOL_NAME"].map(_clean_text)
        cash = cash[(cash["_security_id"] != "") & (cash["_symbol"] != "")]
        cash = cash.drop_duplicates(subset=["_security_id"], keep="first")
        cash_by_id = {row["_security_id"]: row for _, row in cash.iterrows()}
        cash_by_symbol = {row["_symbol"]: row for _, row in cash.iterrows()}

        opt["_underlying_id"] = opt["UNDERLYING_SECURITY_ID"].map(_clean_security_id)
        opt["_underlying_symbol"] = opt["UNDERLYING_SYMBOL"].map(_clean_text)
        contract_counts = {}
        symbol_counts = {}
        for _, option in opt.iterrows():
            sid = option["_underlying_id"]
            sym = option["_underlying_symbol"]
            if sid:
                contract_counts[sid] = contract_counts.get(sid, 0) + 1
            if sym:
                symbol_counts[sym] = symbol_counts.get(sym, 0) + 1

        matched = {}
        for _, option in opt.iterrows():
            sid = option["_underlying_id"]
            sym = option["_underlying_symbol"]
            cash_row = cash_by_id.get(sid) if sid else None
            if cash_row is None and sym:
                cash_row = cash_by_symbol.get(sym)
            if cash_row is None:
                continue
            cash_id = cash_row["_security_id"]
            symbol = cash_row["_symbol"]
            matched[symbol] = {
                "symbol": symbol,
                "security_id": cash_id,
                "fno_security_id": cash_id,
                "exchange": exchange,
                "exchange_segment": cash_segment,
                "option_segment": option_segment,
                "scan_key": f"{exchange}:{symbol}",
                "sector": "UNKNOWN",
                "option_contract_count": (
                    contract_counts.get(sid, 0) if sid else symbol_counts.get(sym, 0)
                ),
            }
        rows.extend(matched.values())

    if not rows:
        raise UniverseError(
            "Dhan master contains no NSE/BSE OPTSTK contracts that map to EQ cash underlyings."
        )

    # Same company may be listed on both exchanges. Keep both exchange rows so
    # their live prices and option books can compete; scan_key keeps them distinct.
    return sorted(rows, key=lambda item: (item["exchange"], item["symbol"]))


def load_nse_stock_fno_universe(timeout: int = 30) -> list[dict]:
    """Backward-compatible NSE-only universe loader."""
    return [
        row for row in load_stock_fno_universe(timeout)
        if row.get("exchange") == "NSE"
    ]
