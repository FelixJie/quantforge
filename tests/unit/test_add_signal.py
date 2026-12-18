"""补仓信号算法移植验证（quantforge.analysis.add_signal）。

保真目标：与 goquant signal_service.py（真 talib 生产环境）语义一致。
参考实现直接内嵌原文件的 while 版 __filter_YXF 与 talib EMA 语义定义。
"""

import numpy as np
import pandas as pd
import pytest

from quantforge.analysis.add_signal import (
    _ema,
    _filter_yxf,
    compute_add_signals,
    daily_gain_stats,
)


# ── _ema: talib 语义（SMA 种子 + 递推，前 period-1 根 NaN） ──────────────────

def test_ema_warmup_and_seed():
    x = np.array([3.0, 5.0, 8.0, 4.0, 2.0, 9.0, 7.0, 1.0])
    out = _ema(x, 6)
    assert np.isnan(out[:5]).all()          # 前 period-1 根无输出
    assert out[5] == pytest.approx(x[:6].mean())  # 种子 = SMA(x[:period])
    # 递推式逐项核对
    alpha = 2.0 / 7.0
    for i in range(6, len(x)):
        assert out[i] == pytest.approx(out[i - 1] + alpha * (x[i] - out[i - 1]))


def test_ema_converges_to_pandas_ewm():
    """递推同 α，仅种子不同 -> 差异按 (1-α)^n 衰减，300 根后末值应重合。

    这证明「talib SMA 种子」与探针桩的 ewm 写法在有效区间内等价，
    不会改变近期信号。
    """
    rng = np.random.default_rng(7)
    x = np.cumsum(rng.normal(0, 1, 300)) + 100
    ours = _ema(x, 6)
    ewm = pd.Series(x).ewm(span=6, adjust=False).mean().to_numpy()
    assert abs(ours[-1] - ewm[-1]) < 1e-6
    assert abs(ours[-1] - ewm[-1]) < abs(ours[20] - ewm[20])  # 差异单调收敛


def test_ema_short_input_all_nan():
    out = _ema(np.array([1.0, 2.0]), 6)
    assert np.isnan(out).all()


def test_ema_matches_real_talib():
    """黄金对照：本机装有真 talib 时，前导 NaN / 中段 NaN / 干净输入都要逐位一致。"""
    talib = pytest.importorskip("talib")
    rng = np.random.default_rng(9)
    clean = np.cumsum(rng.normal(0, 1, 200))
    for x in (clean,
              np.concatenate([[np.nan] * 5, clean]),        # 前导 NaN（第二层 EMA 场景）
              np.concatenate([clean[:100], [np.nan], clean[101:]])):  # 中段 NaN 毒化
        got = _ema(x, 6)
        want = talib.EMA(x, timeperiod=6)
        np.testing.assert_allclose(got, want, equal_nan=True)


# ── _filter_yxf: 与原文件 while 版逐元素一致 ─────────────────────────────────

def filter_original(YXF):
    """goquant signal_service.py 原始 while 实现（探针文件验证过的参考版）。"""
    add, i, length = [], 0, YXF.size
    while i < length:
        if YXF[i] == 1:
            diff = min(4, length - 1 - i)
            add.extend([1] + [0] * diff)
            i += 1 + diff
        else:
            i += 1
            add.append(0)
    return np.array(add)


@pytest.mark.parametrize("yxf", [
    np.array([0, 1, 1, 1, 0, 1, 0, 0, 0, 0, 1]),
    np.array([1, 0, 0, 0, 0, 1]),
    np.array([1]),
    np.zeros(10, dtype=int),
    np.ones(50, dtype=int),
    np.array([0, 0, 1]),
])
def test_filter_yxf_matches_original(yxf):
    assert np.array_equal(_filter_yxf(yxf), filter_original(yxf))


def test_filter_yxf_random_gap_property():
    rng = np.random.default_rng(42)
    for _ in range(200):
        n = int(rng.integers(1, 120))
        yxf = (rng.random(n) < rng.uniform(0.02, 0.9)).astype(int)
        got = _filter_yxf(yxf)
        kept = np.flatnonzero(got == 1)
        assert got.size == n
        assert np.all(np.diff(kept) >= 5)      # 5 日去重性质
        assert np.array_equal(got, filter_original(yxf))


# ── compute_add_signals: 端到端性质 ──────────────────────────────────────────

def test_constant_price_no_signal_no_crash():
    for seq in (np.full(120, 10.0), np.zeros(120)):
        add = compute_add_signals(seq)
        assert add.shape == (120,)
        assert set(np.unique(add)).issubset({0, 1})
        assert (add == 0).all()


def test_warmup_bars_never_signal():
    rng = np.random.default_rng(3)
    closes = np.cumsum(rng.normal(0, 1, 200)) + 100
    add = compute_add_signals(closes)
    assert (add[:11] == 0).all()  # 双层 EMA(6) 的 warmup 区 DX 尚未有效


def test_random_walk_invariants():
    rng = np.random.default_rng(11)
    for _ in range(30):
        n = int(rng.integers(40, 320))
        closes = np.cumsum(rng.normal(0, 1, n)) + 100
        add = compute_add_signals(closes)
        assert add.shape == (n,)
        assert set(np.unique(add)).issubset({0, 1})
        kept = np.flatnonzero(add == 1)
        if kept.size:
            assert kept[0] >= 16  # warmup 内不可能有信号
            assert np.all(np.diff(kept) >= 5)


def test_deterministic():
    rng = np.random.default_rng(5)
    closes = np.cumsum(rng.normal(0, 1, 250)) + 100
    a = compute_add_signals(closes)
    b = compute_add_signals(closes.copy())
    assert np.array_equal(a, b)


# ── daily_gain_stats：历史信号后 D1..D5 逐日涨幅聚合 ──────────────────────────

def test_daily_gain_stats_single_sample_math():
    dates = [f"2026-01-{d:02d}" for d in range(1, 11)]
    closes = [10.0, 10.0, 11.0, 12.0, 12.0, 13.0, 12.0, 11.0, 12.0, 13.0]
    # 信号 2026-01-03（idx2, close=11）：D1..D5 逐日 = 12/11-1, 12/12-1, 13/12-1, 12/13-1, 11/12-1
    stat = daily_gain_stats(dates, closes, ["2026-01-03"])
    assert stat is not None and stat["samples"] == 1
    assert [d["d"] for d in stat["days"]] == [1, 2, 3, 4, 5]
    expect = [12 / 11 - 1, 12 / 12 - 1, 13 / 12 - 1, 12 / 13 - 1, 11 / 12 - 1]
    for got, exp in zip(stat["days"], expect):
        assert got["avg_pct"] == round(exp * 100, 2)
    d1 = stat["days"][0]
    assert d1["win_pct"] == 100.0  # 样本内该日上涨占比


def test_daily_gain_stats_incomplete_window_and_missing_date():
    dates = [f"2026-01-{d:02d}" for d in range(1, 11)]
    closes = [10.0, 10.0, 11.0, 12.0, 12.0, 13.0, 12.0, 11.0, 12.0, 13.0]
    # 信号 idx7（2026-01-08）：i+5=12 >= len(10) → 前瞻窗口未走满，整条剔除
    assert daily_gain_stats(dates, closes, ["2026-01-08"]) is None
    # 信号日不在 K 线内
    assert daily_gain_stats(dates, closes, ["2025-12-01"]) is None
    # 混合：有效 + 未走满 → 只统计有效样本
    stat = daily_gain_stats(dates, closes, ["2026-01-03", "2026-01-08"])
    assert stat["samples"] == 1


def test_daily_gain_stats_aggregates_multiple_samples():
    # 两段完全相同的走势，两个信号 → 每日两样本，均值=单样本值，胜率=100%
    dates = [f"2026-0{m}-0{d}" if d < 10 else f"2026-0{m}-{d}" for m, d in (
        (1, 2), (1, 3), (1, 4), (1, 5), (1, 6), (1, 9),
        (1, 12), (1, 13), (1, 14), (1, 15), (1, 16), (1, 19), (1, 20))]
    closes = [10.0, 10.0, 11.0, 12.0, 12.0, 13.0,
              10.0, 10.0, 11.0, 12.0, 12.0, 13.0, 10.0]
    stat = daily_gain_stats(dates, closes, ["2026-01-03", "2026-01-13"])
    assert stat["samples"] == 2
    d1 = stat["days"][0]
    # 两个信号日次收盘都是 11、信号日收盘都是 10 → D1 均值=10%，胜率 100%
    assert d1["avg_pct"] == round((11 / 10 - 1) * 100, 2)
    assert d1["win_pct"] == 100.0


def test_daily_gain_stats_zero_price_guard():
    dates = [f"2026-01-{d:02d}" for d in range(1, 11)]
    closes = [10.0, 10.0, 0.0, 12.0, 12.0, 13.0, 12.0, 11.0, 12.0, 13.0]
    assert daily_gain_stats(dates, closes, ["2026-01-02"]) is None
