"""A-share alpha 因子测试: 反转 / 低波 / 低换手。

方向约定统一 "高分=好": reversal 高分=超跌, low_vol 高分=低波, low_turnover 高分=低换手。
"""

import numpy as np
import pandas as pd

from quantforge.factor.library.technical import (
    LowTurnoverFactor,
    LowVolatilityFactor,
    MomentumFactor,
    ReversalFactor,
)
from quantforge.research.panel import list_available_factors


def _bars(prices, volume=None, float_share=None):
    n = len(prices)
    df = pd.DataFrame(
        {
            "datetime": pd.date_range("2024-01-01", periods=n, freq="D"),
            "open": prices,
            "high": [p * 1.01 for p in prices],
            "low": [p * 0.99 for p in prices],
            "close": prices,
            "volume": volume if volume is not None else [1000] * n,
        }
    )
    if float_share is not None:
        df["float_share"] = float_share
    return df


def _swing(n, amp):
    """确定性的震荡序列 (不用随机, 避免 flaky)。"""
    return [10 + amp * (1 if i % 2 == 0 else -1) for i in range(n)]


def test_reversal_is_negation_of_momentum():
    prices = [10, 11, 12, 11, 10, 13, 14, 12, 11, 13]
    df = _bars(prices)
    rev = ReversalFactor(5).compute(df)
    mom = MomentumFactor(5).compute(df)
    valid = rev.notna() & mom.notna()
    np.testing.assert_allclose(rev[valid].values, -mom[valid].values)


def test_low_volatility_high_score_for_calm_stock():
    calm = _bars(_swing(30, 0.1))   # 低波
    wild = _bars(_swing(30, 3.0))   # 高波
    lv = LowVolatilityFactor(20)
    # 低波 = 高分 (取负 std), 平稳股分更高
    assert lv.compute(calm).iloc[-1] > lv.compute(wild).iloc[-1]


def test_low_turnover_uses_float_share():
    prices = [10] * 30
    vol = [1000] * 30
    df = _bars(prices, volume=vol, float_share=1e8)
    s = LowTurnoverFactor(20).compute(df)
    last = s.iloc[-1]
    assert last == last  # not NaN
    # 低换手 = 高分 (取负), 值 = -mean(vol)/float_share
    expected = -(np.mean(vol[-20:]) / 1e8)
    assert abs(last - expected) < 1e-15


def test_low_turnover_nan_without_float_share():
    df = _bars([10] * 30)  # 无 float_share 列
    s = LowTurnoverFactor(20).compute(df)
    assert s.isna().all()


def test_low_turnover_low_volume_higher_score():
    prices = [10] * 30
    low_vol = _bars(prices, volume=[100] * 30, float_share=1e8)
    high_vol = _bars(prices, volume=[10000] * 30, float_share=1e8)
    lv = LowTurnoverFactor(20)
    # 低成交量 = 低换手 = 高分 (取负)
    assert lv.compute(low_vol).iloc[-1] > lv.compute(high_vol).iloc[-1]


def test_list_available_factors_includes_ashare():
    names = {f["name"] for f in list_available_factors()}
    for n in (
        "reversal_5",
        "reversal_10",
        "reversal_20",
        "low_vol_20",
        "low_vol_60",
        "low_turnover_20",
        "low_turnover_60",
    ):
        assert n in names, f"缺因子 {n}"


def test_instantiate_ashare_factors():
    """panel.instantiate_factors 能按名实例化新因子。"""
    from quantforge.research.panel import instantiate_factors

    factors = instantiate_factors(
        ["reversal_5", "low_vol_20", "low_turnover_60"]
    )
    names = [f.name for f in factors]
    assert names == ["reversal_5", "low_vol_20", "low_turnover_60"]
