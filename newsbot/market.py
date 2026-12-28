"""Closing prices for the market snapshot (Yahoo Finance chart API, best effort)."""

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

import requests

from .fetch import USER_AGENT
from .trading_calendar import ET, previous_trading_day

log = logging.getLogger(__name__)
CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=1mo&interval=1d"


def quote(symbol: str, name: str, day: date, prev_closes: dict[str, float] | None = None) -> dict | None:
    """Latest close on or before `day` and its change from the previous trading day's close.

    Yahoo sometimes returns a null daily close for a session. When the bar before the
    latest one is older than the previous trading day, the change is taken from `prev_closes`
    (closes recorded when that day was built) or left out, never measured across the gap.
    """
    try:
        resp = requests.get(CHART_URL.format(symbol=symbol), headers={"User-Agent": USER_AGENT}, timeout=15)
        resp.raise_for_status()
        result = resp.json()["chart"]["result"][0]
        stamps = result["timestamp"]
        closes = result["indicators"]["quote"][0]["close"]
    except (requests.RequestException, KeyError, IndexError, TypeError, ValueError) as exc:
        log.warning("quote failed: %s (%s)", symbol, exc)
        return None
    bars = [(datetime.fromtimestamp(t, ET).date(), c) for t, c in zip(stamps, closes) if c is not None]
    bars = [b for b in bars if b[0] <= day]
    if len(bars) < 2:
        return None
    (bar_day, close), (prev_day, prev) = bars[-1], bars[-2]
    if prev_day < previous_trading_day(bar_day):  # a missing session; weekend bars (crypto) are fine
        prev = (prev_closes or {}).get(symbol)
        log.warning("quote %s: no %s close from Yahoo; %s", symbol, previous_trading_day(bar_day),
                    "using the recorded close" if prev else "change left out")
    return {
        "symbol": symbol,
        "name": name,
        "date": bar_day.isoformat(),
        "close": round(close, 4),
        "change": round(close - prev, 4) if prev else None,
        "change_pct": round((close - prev) / prev * 100, 2) if prev else None,
    }


def recorded_closes(report: dict | None) -> dict[str, float]:
    """Closes stored in a built day's report, keyed by symbol."""
    if not report:
        return {}
    quotes = [*report.get("market", []), *report.get("sectors", []), *report.get("coverage_quotes", {}).values()]
    return {q["symbol"]: q["close"] for q in quotes if q.get("date") == report["date"] and q.get("close")}


def snapshot(symbols: list[tuple[str, str]], day: date, prev_closes: dict[str, float] | None = None) -> list[dict]:
    with ThreadPoolExecutor(max_workers=6) as pool:
        quotes = pool.map(lambda s: quote(s[0], s[1], day, prev_closes), symbols)
    return [q for q in quotes if q]
