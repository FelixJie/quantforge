"""Layered (quantile) backtest for factor research.

Splits each day's cross-section into N layers by factor value, computes
equal-weight forward returns per layer, and builds layer NAV + long-short NAV.
This is the standard 分层回测 used to judge factor monotonicity - the one
piece the project's `factor/analysis.py` (IC-only) does not provide.

Inputs: a panel DataFrame as produced by ``FactorEngine.compute_multi`` -
columns must include a date col (``datetime``), a symbol col, the factor col,
and a forward-return col (e.g. ``fwd_return_1d`` from ``add_forward_returns``).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy import stats

from quantforge.factor.analysis import information_coefficient

TRADING_DAYS = 252  # A 股交易日/年, 与 backtest/engine.py 一致


@dataclass
class LayeredResult:
    """分层回测结果。

    - ``layer_nav``: 各档累积净值, 列名 L1..Ln (L1=因子值最低档, Ln=最高档)。
    - ``long_short_nav``: 多空累积净值 (L_top - L_bottom 的日收益累积)。
    - ``daily_layer_returns``: 各档每日收益。
    - ``daily_ic``: 每日截面 IC (按日算因子值 vs 前瞻收益的 Spearman 相关)。
    - ``metrics``: 汇总指标。
    """

    factor_name: str
    n_layers: int
    layer_nav: pd.DataFrame
    long_short_nav: pd.Series
    daily_layer_returns: pd.DataFrame
    daily_ic: pd.Series
    metrics: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        """序列化成 JSON 友好的 dict (供报告/路由用, 列名/索引转 str)。"""
        nav = self.layer_nav.copy()
        nav.columns = [str(c) for c in nav.columns]
        nav.index = [str(i) for i in nav.index]
        ls = self.long_short_nav.copy()
        ls.index = [str(i) for i in ls.index]
        dlr = self.daily_layer_returns.copy()
        dlr.columns = [str(c) for c in dlr.columns]
        dlr.index = [str(i) for i in dlr.index]
        dic = self.daily_ic.copy()
        dic.index = [str(i) for i in dic.index]
        return {
            "factor_name": self.factor_name,
            "n_layers": self.n_layers,
            "layer_nav": nav.to_dict(),
            "long_short_nav": ls.to_dict(),
            "daily_layer_returns": dlr.to_dict(),
            "daily_ic": dic.to_dict(),
            "metrics": _jsonify(self.metrics),
        }


def layered_backtest(
    panel: pd.DataFrame,
    factor_col: str,
    return_col: str = "fwd_return_1d",
    n_layers: int = 5,
    date_col: str = "datetime",
    symbol_col: str = "symbol",
) -> LayeredResult:
    """对因子做分层回测。

    每日按因子值 ``rank`` 分 ``n_layers`` 档 (用整数除法均分, 不用 qcut 避免
    NaN/重复边界报错), 各档等权平均前瞻收益 -> 累积净值; 多空 = 最高档减最低档。

    Args:
        panel: 面板数据, 至少含 [date_col, symbol_col, factor_col, return_col]。
        factor_col: 因子列名。
        return_col: 前瞻收益列名 (默认 ``fwd_return_1d``)。
        n_layers: 分档数 (默认 5)。
        date_col / symbol_col: 日期/标的列名。

    Returns:
        LayeredResult。
    """
    need = [date_col, symbol_col, factor_col, return_col]
    missing = [c for c in need if c not in panel.columns]
    if missing:
        raise ValueError(f"panel 缺列: {missing}; 需 {need}")

    df = panel[need].copy()
    df = df.dropna(subset=[factor_col, return_col])
    if df.empty:
        raise ValueError(f"因子 {factor_col} 有效数据为空")

    # ── 1. 按日分档: rank -> 整数除法均分到 1..n_layers ──────────────────────
    # transform("count") = 该日非 NaN 因子数; rank(method="first") 保证唯一
    df["_cnt"] = df.groupby(date_col)[factor_col].transform("count")
    df["_rank"] = df.groupby(date_col)[factor_col].rank(method="first")
    valid = df["_cnt"] >= n_layers
    df.loc[valid, "layer"] = (
        ((df.loc[valid, "_rank"] - 1) * n_layers) // df.loc[valid, "_cnt"]
    ).astype(int) + 1  # 1..n_layers, L1=因子最低, Ln=因子最高
    df = df.dropna(subset=["layer"]).copy()
    df["layer"] = df["layer"].astype(int)

    if df.empty:
        raise ValueError(f"因子 {factor_col} 分档后为空 (每日有效股票均 < {n_layers})")

    # ── 2. 每日每档等权平均收益 -> 宽表 [date x layer] ─────────────────────────
    daily = (
        df.groupby([date_col, "layer"])[return_col]
        .mean()
        .unstack("layer")
        .sort_index()
    )
    daily.columns = [f"L{c}" for c in daily.columns]

    # ── 3. 各档累积净值 ───────────────────────────────────────────────────────
    layer_nav = (1.0 + daily).cumprod()

    # ── 4. 多空: 最高档 - 最低档 ─────────────────────────────────────────────
    top_col = daily.columns[-1]   # Ln (因子最高)
    bot_col = daily.columns[0]    # L1 (因子最低)
    ls_returns = daily[top_col] - daily[bot_col]
    long_short_nav = (1.0 + ls_returns).cumprod()

    # ── 5. 每日截面 IC (按日算因子 vs 收益相关, 与 ic_summary 同口径) ──────────
    ics: dict = {}
    for date, g in df.groupby(date_col):
        ic = information_coefficient(g[factor_col], g[return_col])
        if not np.isnan(ic):
            ics[date] = ic
    daily_ic = pd.Series(ics, name="daily_ic")

    metrics = _compute_metrics(daily, ls_returns, long_short_nav, daily_ic)

    return LayeredResult(
        factor_name=factor_col,
        n_layers=n_layers,
        layer_nav=layer_nav,
        long_short_nav=long_short_nav,
        daily_layer_returns=daily,
        daily_ic=daily_ic,
        metrics=metrics,
    )


def _compute_metrics(
    daily: pd.DataFrame,
    ls_returns: pd.Series,
    long_short_nav: pd.Series,
    daily_ic: pd.Series,
) -> dict:
    """汇总各档年化/多空年化/夏普/回撤/单调性/IC。"""
    # 各档年化收益
    layer_annual: dict[int, float] = {}
    for col in daily.columns:
        r = daily[col].dropna()
        layer_annual[int(col.lstrip("L"))] = float(r.mean() * TRADING_DAYS) if len(r) else 0.0

    # 多空年化 + 夏普
    ls_mean = float(ls_returns.mean()) if len(ls_returns) else 0.0
    ls_std = float(ls_returns.std()) if len(ls_returns) else 0.0
    ls_annual = ls_mean * TRADING_DAYS
    # 夏普 = 年化收益 / 年化波动 = (日均/日std) * sqrt(交易日)
    ls_sharpe = (ls_mean / ls_std) * (TRADING_DAYS ** 0.5) if ls_std > 0 else 0.0

    # 多空最大回撤
    nav = long_short_nav.dropna()
    if len(nav) > 1:
        peak = nav.cummax().replace(0, np.nan)
        dd = (nav - peak) / peak
        max_dd = float(dd.min()) if not dd.empty else 0.0
    else:
        max_dd = 0.0

    # 单调性: 各档年化收益与档位序号(1..n)的 Spearman 相关, 理想≈1
    layers_sorted = sorted(layer_annual.keys())
    rets = [layer_annual[l] for l in layers_sorted]
    monotonicity = (
        float(stats.spearmanr(layers_sorted, rets)[0]) if len(rets) >= 2 else 0.0
    )

    ic_mean = float(daily_ic.mean()) if len(daily_ic) else 0.0
    ic_std = float(daily_ic.std()) if len(daily_ic) else 0.0
    icir = ic_mean / ic_std if ic_std > 0 else 0.0

    return {
        "layer_annual_returns": layer_annual,
        "long_short_annual": ls_annual,
        "long_short_sharpe": ls_sharpe,
        "max_drawdown": max_dd,
        "monotonicity": monotonicity,
        "ic_mean": ic_mean,
        "ic_std": ic_std,
        "icir": icir,
        "positive_ic_pct": float((daily_ic > 0).mean()) if len(daily_ic) else 0.0,
    }


def _jsonify(obj):
    """递归把 numpy 类型转成原生 Python (JSON 可序列化)。"""
    if isinstance(obj, dict):
        return {k: _jsonify(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonify(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        f = float(obj)
        return f if not np.isnan(f) else None
    if isinstance(obj, np.ndarray):
        return [_jsonify(v) for v in obj.tolist()]
    if isinstance(obj, float):
        return obj if not np.isnan(obj) else None
    return obj
