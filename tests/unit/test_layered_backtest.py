"""分层回测引擎单测。

构造「完美单调」与「随机」两种假面板, 验证 monotonicity 方向、多空收益、
结构正确性、缺列/空数据报错、to_json 可序列化。
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from quantforge.research.layered import LayeredResult, layered_backtest


def _make_panel(factor_kind: str, n_codes: int = 50, n_days: int = 80, seed: int = 42):
    """构造假面板。

    - ``monotonic``: 每只股票一个稳定因子值(跨日不变), 收益与因子正相关 ->
      每日截面因子排序稳定, top 档收益最高。
    - ``random``: 因子值与收益均为随机, 无关系。
    """
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2024-01-01", periods=n_days, freq="B")
    codes = [f"stock{i:03d}" for i in range(n_codes)]
    rows = []
    for code in codes:
        base = int(code[-3:])  # 0..n_codes-1
        for d in dates:
            if factor_kind == "monotonic":
                factor = base + rng.normal(0, 0.01)
                ret = base * 0.001 + rng.normal(0, 0.002)
            else:  # random
                factor = rng.normal(0, 1)
                ret = rng.normal(0, 0.01)
            rows.append(
                {
                    "datetime": d,
                    "symbol": code,
                    "the_factor": factor,
                    "fwd_return_1d": ret,
                }
            )
    return pd.DataFrame(rows)


def test_monotonic_factor_high_monotonicity():
    """完美单调因子: monotonicity 接近 1, top 档年化 > bottom 档, 多空为正。"""
    panel = _make_panel("monotonic")
    res = layered_backtest(panel, "the_factor", n_layers=5)

    assert isinstance(res, LayeredResult)
    assert res.metrics["monotonicity"] > 0.7, res.metrics["monotonicity"]
    annual = res.metrics["layer_annual_returns"]
    assert annual[5] > annual[1], annual  # L5(因子最高) > L1(因子最低)
    assert res.metrics["long_short_annual"] > 0
    assert res.metrics["ic_mean"] > 0


def test_random_factor_low_monotonicity():
    """随机因子: |monotonicity| 较低, 多空年化接近 0。"""
    panel = _make_panel("random")
    res = layered_backtest(panel, "the_factor", n_layers=5)

    assert abs(res.metrics["monotonicity"]) < 0.6, res.metrics["monotonicity"]
    # 多空年化不应显著为正(随机)
    assert res.metrics["long_short_annual"] < 0.5


def test_structure_n_layers():
    """layer_nav 列数 == n_layers, long_short_nav 是 Series, 索引对齐。"""
    panel = _make_panel("monotonic", n_codes=40, n_days=60)
    res = layered_backtest(panel, "the_factor", n_layers=5)

    assert res.layer_nav.shape[1] == 5
    assert list(res.layer_nav.columns) == [f"L{i}" for i in range(1, 6)]
    assert isinstance(res.long_short_nav, pd.Series)
    assert isinstance(res.daily_ic, pd.Series)
    assert len(res.daily_ic) > 0
    assert res.n_layers == 5


def test_missing_column_raises():
    """缺因子列报错并提示缺哪列。"""
    panel = _make_panel("monotonic").drop(columns=["the_factor"])
    with pytest.raises(ValueError, match="panel 缺列"):
        layered_backtest(panel, "the_factor")


def test_empty_data_raises():
    """因子全 NaN 报错。"""
    panel = _make_panel("monotonic")
    panel["the_factor"] = np.nan
    with pytest.raises(ValueError, match="有效数据为空"):
        layered_backtest(panel, "the_factor")


def test_to_json_serializable():
    """to_json 可被 json.dumps 序列化, 无 NaN/inf 漏网。"""
    panel = _make_panel("monotonic", n_codes=30, n_days=50)
    res = layered_backtest(panel, "the_factor", n_layers=5)
    data = res.to_json()
    # 必须能 dump, 不能有 NaN(否则 json 默认输出 NaN 非合法 JSON)
    s = json.dumps(data)
    assert "NaN" not in s
    assert "Infinity" not in s
    assert data["factor_name"] == "the_factor"
    assert data["n_layers"] == 5
    assert "layer_nav" in data
    assert "metrics" in data
