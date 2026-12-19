"""A 股交易日历封装。

使用 exchange_calendars 的 XSHG(日历标签为上交所)统一判断交易日。
日历不可用或日期超出日历范围时 fail closed，避免节假日误触发量化任务/开仓。
"""

from __future__ import annotations

import datetime as _dt
from functools import lru_cache

import pandas as pd
from loguru import logger


@lru_cache(maxsize=1)
def _xshg_calendar():
    """延迟加载并缓存上交所交易日历。"""
    import exchange_calendars as xcals

    return xcals.get_calendar("XSHG")


def is_a_share_trading_day(day: _dt.date | _dt.datetime | str) -> bool:
    """判断指定日期是否为上交所交易日；依赖缺失/查询失败时安全返回 False。"""
    try:
        if isinstance(day, _dt.datetime):
            day = day.date()
        session = pd.Timestamp(day).normalize()
        return bool(_xshg_calendar().is_session(session))
    except (ImportError, TypeError, ValueError, KeyError) as exc:
        logger.error(f"quant.calendar: XSHG calendar unavailable for {day!r}: {exc}")
        return False
