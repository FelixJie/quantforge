"""趋势预测结算 - 到期后用实际收益验证方向预测命中与否。

结算口径(与荐股 tracker 不同,趋势预测无止盈/止损,只看方向):
- entry = 预测日 ``date`` 之后首个交易日开盘价(买入基准)。
- 窗口末收盘 = entry 起第 ``horizon_days`` 个交易日的收盘价。
- actual_return_pct = (close_end - entry) / entry * 100。
- outcome:
    * 窗口未满(entry 起算后不足 horizon_days 个交易日) -> ``open``(待续)
    * |actual_return_pct| < HIT_RETURN_PCT -> ``neutral``(毛刺,震荡)
    * direction=up 且 return>0 -> ``hit``;direction=up 且 return<0 -> ``miss``
    * direction=down 且 return<0 -> ``hit``;direction=down 且 return>0 -> ``miss``
    * direction=flat -> ``neutral``(震荡预测不计命中,只记录收益)
- bench_change_pct:同期基准涨跌(可空),用于横向对比。

bars 须为升序 OHLCV(date/open/high/low/close)。
"""

from __future__ import annotations

import logging

from quantforge.analysis.trend_engine import HIT_RETURN_PCT, _path_from_outlooks

logger = logging.getLogger("quantforge.analysis.trend_settle")


def _find_entry_idx(bars: list[dict], pred_date: str) -> int:
    """预测日之后首个交易日的下标(严格大于,不含当日)。

    预测在收盘后生成,当日 bar 已存在且走势已实现--若取当日,entry=当日开盘
    会把「已走完的今天」当作 D+1 结算(事后预测偏差)。故 D+1 必须从次一交易日起。
    """
    for i, b in enumerate(bars):
        d = str(b.get("date") or "")[:10]
        if d > pred_date:
            return i
    return -1


def settle_trend(pred: dict, bars: list[dict], benchmark_bars: list[dict] | None = None) -> dict | None:
    """对一个趋势预测做 2 日路径结算。

    结算口径(2 日日线路径):
    - entry = 预测日 ``date`` 之后首个交易日(D+1)开盘价。
    - D+1 日内涨跌 = (D+1 收盘 - D+1 开盘) / D+1 开盘;D+2 同理(当日开盘->收盘)。
    - actual_path:D+1/D+2 日内方向组合(先涨后跌/先跌后涨/单边涨/单边跌/震荡)。
    - outcome:
        * 窗口未满(不足 D+1、D+2 两个交易日)-> ``open``
        * predicted path 为「震荡」或 actual path 为「震荡」-> ``neutral``(震荡不计命中)
        * actual_path == predicted path -> ``hit``;否则 ``miss``
    - actual_return_pct = (D+2 收盘 - D+1 开盘) / D+1 开盘 * 100(整体 2 日收益)。
    - bench_change_pct:基准同期 2 日收益(可空)。

    bars 须为升序 OHLCV(date/open/high/low/close)。
    """
    if not bars:
        return None
    pred_date = str(pred.get("date") or "")[:10]
    entry_idx = _find_entry_idx(bars, pred_date)
    if entry_idx < 0:
        return None
    # 需 D+1(entry_idx) 与 D+2(entry_idx+1) 两个交易日
    if entry_idx + 1 >= len(bars):
        # 窗口未满 -> open,但仍记录当前 entry
        entry_price = bars[entry_idx].get("open") or bars[entry_idx].get("close")
        return {
            "verified": False,
            "entry_price": entry_price,
            "actual_close": None,
            "actual_return_pct": None,
            "bench_change_pct": None,
            "outcome": "open",
        }

    d1 = bars[entry_idx]
    d2 = bars[entry_idx + 1]
    d1_open = d1.get("open") or d1.get("close")
    d1_close = d1.get("close")
    d2_open = d2.get("open") or d2.get("close")
    d2_close = d2.get("close")
    if d1_open is None or d1_close is None or d2_open is None or d2_close is None or not d1_open:
        return None

    # D+1 / D+2 日内涨跌(收盘 vs 当日开盘),小阈值过滤毛刺
    ret1 = (d1_close - d1_open) / d1_open * 100.0
    ret2 = (d2_close - d2_open) / d2_open * 100.0 if d2_open else 0.0
    d1_dir = "up" if ret1 > HIT_RETURN_PCT else "down" if ret1 < -HIT_RETURN_PCT else "flat"
    d2_dir = "up" if ret2 > HIT_RETURN_PCT else "down" if ret2 < -HIT_RETURN_PCT else "flat"

    actual_path = _path_from_outlooks(d1_dir, d2_dir)
    pred_path = pred.get("path")

    if actual_path == "震荡" or not pred_path or pred_path == "震荡":
        outcome = "neutral"
    elif actual_path == pred_path:
        outcome = "hit"
    else:
        outcome = "miss"

    # 整体 2 日收益(相对 D+1 开盘)
    ret_total = (d2_close - d1_open) / d1_open * 100.0

    # 基准同期 2 日收益
    bench_chg = None
    if benchmark_bars:
        b_entry = _find_entry_idx(benchmark_bars, pred_date)
        if b_entry >= 0 and b_entry + 1 < len(benchmark_bars):
            be = benchmark_bars[b_entry].get("open") or benchmark_bars[b_entry].get("close")
            bc = benchmark_bars[b_entry + 1].get("close")
            if be and bc is not None:
                bench_chg = (bc - be) / be * 100.0

    return {
        "verified": True,
        "entry_price": round(d1_open, 4),
        "actual_close": round(d2_close, 4),
        "actual_return_pct": round(ret_total, 3),
        "bench_change_pct": round(bench_chg, 3) if bench_chg is not None else None,
        "outcome": outcome,
    }


if __name__ == "__main__":
    # 自测:up 预测命中
    bars = [{"date": f"2025-01-{d:02d}", "open": 10 + d * 0.1,
             "high": 11, "low": 9, "close": 10 + d * 0.15, "volume": 1e6}
            for d in range(1, 21)]
    pred = {"date": "2025-01-01", "direction": "up", "horizon_days": 5}
    print(settle_trend(pred, bars))
