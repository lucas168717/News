from datetime import date, datetime, time

from newsbot import market
from newsbot.trading_calendar import ET


class _Resp:
    def __init__(self, bars):
        self._bars = bars

    def raise_for_status(self):
        pass

    def json(self):
        stamps = [int(datetime.combine(d, time(9, 30), ET).timestamp()) for d, _ in self._bars]
        return {"chart": {"result": [{"timestamp": stamps, "indicators": {"quote": [{"close": [c for _, c in self._bars]}]}}]}}


def _patch(monkeypatch, bars):
    monkeypatch.setattr(market.requests, "get", lambda *a, **k: _Resp(bars))


def test_change_from_previous_trading_day(monkeypatch):
    _patch(monkeypatch, [(date(2026, 12, 21), 100.0), (date(2026, 12, 22), 110.0)])
    q = market.quote("X", "X", date(2026, 12, 22))
    assert q["date"] == "2026-12-22" and q["change_pct"] == 10.0


def test_missing_previous_close_uses_recorded_close(monkeypatch):
    # Yahoo returned a null close for 12-22; do not measure 12-23 against 12-21.
    _patch(monkeypatch, [(date(2026, 12, 21), 141.44), (date(2026, 12, 22), None), (date(2026, 12, 23), 140.81)])
    q = market.quote("NVDA", "NVDA", date(2026, 12, 23), {"NVDA": 134.93})
    assert q["change_pct"] == 4.36
    q = market.quote("NVDA", "NVDA", date(2026, 12, 23))
    assert q["change_pct"] is None and q["change"] is None and q["close"] == 140.81


def test_recorded_closes_only_takes_that_days_closes():
    report = {
        "date": "2026-12-22",
        "market": [{"symbol": "^GSPC", "date": "2026-12-22", "close": 7318.07}],
        "sectors": [{"symbol": "SMH", "date": "2026-12-19", "close": 1.0}],
        "coverage_quotes": {"NVDA": {"symbol": "NVDA", "date": "2026-12-22", "close": 134.93}},
    }
    assert market.recorded_closes(report) == {"^GSPC": 7318.07, "NVDA": 134.93}
    assert market.recorded_closes(None) == {}


def test_symbols_that_trade_on_weekends_use_the_prior_bar(monkeypatch):
    # Bitcoin has a Sunday bar; Monday's change is from Sunday, not a "missing" Friday.
    _patch(monkeypatch, [(date(2026, 12, 24), 90.0), (date(2026, 12, 27), 100.0), (date(2026, 12, 28), 95.0)])
    q = market.quote("BTC-USD", "BTC", date(2026, 12, 28))
    assert q["change_pct"] == -5.0
