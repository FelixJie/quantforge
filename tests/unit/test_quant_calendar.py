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
