"""A 股交易日历测试。"""

import datetime as _dt

from quantforge.quant.calendar import is_a_share_trading_day
from quantforge.quant import live as ql
from quantforge.quant import pipeline as qp


def test_xshg_calendar_recognizes_regular_session():
    assert is_a_share_trading_day(_dt.date(2026, 12, 18)) is True


def test_xshg_calendar_rejects_weekend():
    assert is_a_share_trading_day(_dt.date(2026, 12, 19)) is False


def test_xshg_calendar_rejects_national_day_holiday():
    assert is_a_share_trading_day(_dt.date(2026, 10, 1)) is False


def test_pipeline_scheduler_skips_exchange_holiday():
    holiday = _dt.datetime(2026, 10, 1, 10, 0)
    assert qp._is_weekday(holiday) is False
    next_run = qp._next_run_time(holiday)
    assert next_run.date() > holiday.date()
    assert is_a_share_trading_day(next_run.date()) is True



def test_live_loop_rejects_exchange_holiday_even_during_market_hours():
    holiday = _dt.datetime(2026, 10, 1, 10, 0)
    assert ql.is_market_open(holiday) is False


def test_live_loop_accepts_regular_exchange_session():
    session = _dt.datetime(2026, 12, 18, 10, 0)
    assert ql.is_market_open(session) is True


import pytest


@pytest.mark.asyncio
async def test_pipeline_run_once_skips_holiday_without_running_collectors(monkeypatch):
    holiday = "2026-10-01"
    monkeypatch.setattr(qp, "is_a_share_trading_day", lambda _day: False)
    monkeypatch.setattr(qp, "_load_status", lambda _date: None)

    async def unexpected_collect(_date):
        raise AssertionError("collect_all must not run on a market holiday")

    monkeypatch.setattr(qp, "collect_all", unexpected_collect)
    result = await qp.run_once(holiday)
    assert result == {
        "date": holiday, "stage": "skipped", "reason": "non_trading_day"
    }


def test_pipeline_scheduler_fails_closed_if_calendar_never_finds_session(monkeypatch):
    monkeypatch.setattr(qp, "_is_weekday", lambda _day: False)
    with pytest.raises(RuntimeError, match="no trading session"):
        qp._next_run_time(_dt.datetime(2026, 10, 1, 16, 0))



def test_live_market_window_normalizes_utc_to_shanghai():
    utc_morning = _dt.datetime(
        2026, 12, 18, 2, 0, tzinfo=_dt.timezone.utc
    )
    assert ql.is_market_open(utc_morning) is True


def test_live_quote_freshness_normalizes_mixed_timezones():
    now = _dt.datetime(2026, 12, 18, 10, 0)
    quote = {
        "600519": {
            "price": 100.0,
            "updated_at": "2026-12-18T02:00:00+00:00",
        }
    }
    assert ql._fresh_quote_prices(quote, now) == {"600519": 100.0}


def test_live_snapshot_skips_exchange_holiday(monkeypatch):
    holiday = _dt.datetime(2026, 10, 1, 16, 0)
    monkeypatch.setattr(ql, "_now", lambda: holiday)
    monkeypatch.setattr(ql._paper, "load_portfolio", lambda: {
        "status": "running", "positions": {}
    })
    called = []
    monkeypatch.setattr(ql._paper, "maybe_daily_snapshot", lambda *_args: called.append(True))
    ql._snapshot_if_due()
    assert called == []


def test_pipeline_clock_uses_shanghai_timezone():
    assert qp._now_cn().utcoffset() == _dt.timedelta(hours=8)
