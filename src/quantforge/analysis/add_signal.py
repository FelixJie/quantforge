"""补仓（加仓）信号 —— 从外部 signal_service.py 逐行移植的纯算法版。

原实现是 goquant 项目的 SignalService（依赖 talib / Redis / 东财增量服务）。
这里只取它的核心算法，数据装配由 routes/add_signal.py 用本项目自己的
K 线（market._kline_cached，腾讯前复权）+ 实时行情（datasource.quotes）完成。

信号口径（与原文件一致，勿改语义）：
  MTM   = close − prev_close（首元素减 0）
  DX    = 100 * EMA(EMA(MTM, 6)) / EMA(EMA(|MTM|, 6))
  YXF   = (DX 创 rolling(2).min == rolling(7).min)
        & (DX < 0 在最近 2 根内出现过)
        & (DX 上穿 MA(DX, 2))
  add   = FILTER(YXF=1, 5)：5 日内仅保留第一个信号

talib 语义保真：生产端跑的是真 talib，其 EMA = SMA 种子 + 递推，前
period-1 根为 NaN；与 pandas ewm(adjust=False)（首值种子）在 warmup 区不同。
本模块手写 talib 语义的 EMA，避免在服务器上编译安装 TA-Lib。
"""

import numpy as np
import pandas as pd

# 与原文件 __calc_dx / talib.MA 的参数一致
_DX_PERIOD = 6
_MADX_PERIOD = 2
# FILTER(YXF=1,5)：5 日内仅保留第一个信号
_FILTER_GAP = 5


def _ema(x: np.ndarray, period: int) -> np.ndarray:
    """talib 语义 EMA（已对照真 talib 0.6.8 实证，误差 1e-16）：

    - 跳过**前导** NaN：从第一个有效值起算，SMA 种子，alpha = 2/(period+1) 递推，
      前导 NaN 位置输出保持 NaN（第二层 EMA 的输入天然带 warmup NaN，必须跳过）；
    - **中段** NaN 会毒化其后所有输出（与真 talib 一致，勿"修复"）；
    - 前 period-1 根无输出。
    """
    x = np.asarray(x, dtype=float)
    out = np.full(x.size, np.nan)
    if x.size < period:
        return out
    lead = int(np.argmax(~np.isnan(x)))  # 全 NaN 时 lead=0，种子为 NaN -> 全 NaN
    start = lead + period
    if start > x.size:
        return out
    alpha = 2.0 / (period + 1)
    out[start - 1] = x[lead:start].mean()
    for i in range(start, x.size):
        out[i] = out[i - 1] + alpha * (x[i] - out[i - 1])
    return out


def _filter_yxf(yxf: np.ndarray) -> np.ndarray:
    """对应原文件 __filter_YXF（VBA FILTER(YXF=1,5) 的等价实现）。"""
    add = np.zeros(yxf.size, dtype=int)
    last_kept = -5  # 哨兵：必须让第 0 个信号（i - last_kept == 5）总能被保留
    for i in np.flatnonzero(yxf == 1):
        if i - last_kept >= _FILTER_GAP:
            add[i] = 1
            last_kept = i
    return add


def compute_add_signals(closes: np.ndarray) -> np.ndarray:
    """输入收盘价序列（升序），输出每根 K 线的补仓信号 0/1。

    逐行对应原文件 SignalService.__calculate_the_increasing_positions，
    语义差异（如有）都是 bug —— 改这里之前先对照原实现。
    """
    closes = np.asarray(closes, dtype=float)

    # 原文件：CYSMAX = [0] + close[:-1]（注意首元素减 0，不是减 NaN）
    cysmax = np.append(np.array([0.0]), closes[: closes.size - 1])
    mtm = closes - cysmax

    # 原文件 __calc_dx：DX = 100*num/den，den==0 置 NaN
    num = _ema(_ema(mtm, _DX_PERIOD), _DX_PERIOD)
    den = _ema(_ema(np.abs(mtm), _DX_PERIOD), _DX_PERIOD)
    with np.errstate(divide="ignore", invalid="ignore"):
        dx = 100 * num / den
    dx = np.where(den == 0, np.nan, dx)

    dx_series = pd.Series(dx)
    # 原文件：MADX = talib.MA(DX, 2) —— 简单均值，warmup 与 rolling(2).mean() 一致
    madx_series = dx_series.rolling(window=_MADX_PERIOD).mean()

    # 三条件，表达式与原文件逐项对应（NaN 参与比较得 False，与 talib 行为一致）
    llv_equal = dx_series.rolling(window=2).min() == dx_series.rolling(window=7).min()
    count = ((dx_series < 0).rolling(window=2).sum()) > 0
    cross = (dx_series > madx_series) & (
        dx_series.shift(1) <= madx_series.shift(1)
    )

    yxf = np.where(np.bitwise_and(np.bitwise_and(llv_equal, count), cross), 1, 0)
    return _filter_yxf(yxf)


# 历史信号前瞻统计窗口（交易日数）：信号后第 1..5 日的逐日涨幅
GAIN_HORIZON = 5


def daily_gain_stats(dates, closes, signal_dates, horizon: int = GAIN_HORIZON) -> dict | None:
    """历史信号后逐日涨幅聚合（纯计算，add_signal / ai_picks 两路由共用）。

    口径：D_k = 信号日后第 k 个交易日的**当日**涨幅（收盘对收盘，D1 即信号次日），
    对该股全部历史信号样本逐日取平均(avg_pct)与上涨占比(win_pct)。

    约束：dates/closes 为升序日 K，调用方须只传**已完成** K 线（当日进行中 K 线的
    盘中价不可作结算价）；signal_dates 为历史信号触发日，信号日不在 K 线内、或其后
    horizon 根未走满的样本整条剔除（前瞻窗口未走完无法结算）。无有效样本返回 None。
    """
    idx = {d: i for i, d in enumerate(dates)}
    per_day: list[list[float]] = [[] for _ in range(horizon)]
    samples = 0
    for d in signal_dates:
        i = idx.get(d)
        if i is None or i + horizon >= len(closes):
            continue
        seg = closes[i : i + horizon + 1]
        if min(seg) <= 0:  # 价格非正（脏数据）整条剔除
            continue
        samples += 1
        for k in range(1, horizon + 1):
            per_day[k - 1].append(closes[i + k] / closes[i + k - 1] - 1.0)
    if not samples:
        return None
    days = []
    for k, rets in enumerate(per_day, 1):
        if not rets:
            continue
        arr = np.asarray(rets)
        days.append({
            "d": k,
            "avg_pct": round(float(arr.mean()) * 100, 2),
            "win_pct": round(float((arr > 0).mean()) * 100, 1),
        })
    return {"samples": samples, "days": days}
