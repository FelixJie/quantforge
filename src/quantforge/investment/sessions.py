"""Shanghai sessions and US context, including early closes. Reject missing calendars."""

from datetime import datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


@lru_cache(maxsize=1)
def calendar():
    import exchange_calendars

    return exchange_calendars.get_calendar(
        "XNYS", start="2000-01-01", end=f"{datetime.now(ET).year + 2}-12-31"
    )


def day(ts):
    return datetime.fromtimestamp(ts, ET).date().isoformat()


@lru_cache(maxsize=1024)
def bounds(d):
    cal = calendar()
    if not cal.is_session(d):
        return None
    return int(cal.session_open(d).timestamp()), int(cal.session_close(d).timestamp())


def session(ts):
    dt = datetime.fromtimestamp(ts, ET)
    d = day(ts)
    try:
        hours = bounds(d)
        phase = "休市"
        if hours:
            start, end = hours
            if start <= ts < end:
                phase = "盘中"
            elif ts < start and dt.hour >= 4:
                phase = "盘前"
            elif end <= ts < end + 4 * 3600:
                phase = "盘后"
        last = calendar().date_to_session(d, direction="previous")
        if hours and ts < hours[1]:
            last = calendar().previous_session(d)
        return dict(day=d, phase=phase, last=str(last.date()), hours=hours)
    except (ImportError, ValueError, OverflowError):
        return dict(day=d, phase="日历不可用", last=None, hours=None)


@lru_cache(maxsize=1024)
def following(d, n):
    dt = datetime.fromisoformat(d) + timedelta(days=1)
    start = calendar().date_to_session(dt.date(), direction="next")
    return [str(x.date()) for x in calendar().sessions_window(start, n)][:n]


CN = ZoneInfo("Asia/Shanghai")


@lru_cache(maxsize=1)
def cn_calendar():
    import exchange_calendars

    # XSHG holidays have a finite published range. Never extrapolate weekdays.
    return exchange_calendars.get_calendar("XSHG")


def cn_day(ts):
    return datetime.fromtimestamp(ts, CN).date().isoformat()


def cn_session(ts):
    dt = datetime.fromtimestamp(ts, CN)
    d = cn_day(ts)
    try:
        cal = cn_calendar()
        last = cal.date_to_session(d, direction="previous")
        phase = "休市"
        hours = None
        if cal.is_session(d):
            start = int(cal.session_open(d).timestamp())
            end = int(cal.session_close(d).timestamp())
            hours = [start, end]
            if ts < end:
                last = cal.previous_session(d)
            minute = dt.hour * 60 + dt.minute
            if minute < 555:
                phase = "盘前"
            elif minute < 565:
                phase = "开盘竞价"
            elif minute < 570:
                phase = "开盘前"
            elif minute < 690 or 780 <= minute < 897:
                phase = "盘中"
            elif minute < 780:
                phase = "午间休市"
            elif minute < 900:
                phase = "收盘竞价"
            else:
                phase = "盘后"
        return dict(day=d, phase=phase, last=str(last.date()), hours=hours, exchange="XSHG")
    except (ImportError, ValueError, OverflowError, IndexError):
        return dict(day=d, phase="日历不可用", last=None, hours=None, exchange="XSHG")


@lru_cache(maxsize=1024)
def cn_following(d, n):
    try:
        cal = cn_calendar()
        first = cal.sessions.searchsorted(d, side="right")
        dates = cal.sessions[first : first + n]
        return [str(x.date()) for x in dates] if len(dates) == n else []
    except (ImportError, ValueError, OverflowError, IndexError):
        return []
