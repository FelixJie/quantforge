"""Factor research pipeline orchestration.

把 panel 构建 -> 每个因子的 IC / 分层回测 / 衰减 / 相关性 串成一条研究流程,
产出 ResearchResult (可序列化成 JSON 供路由/报告用)。

复用 factor/analysis.py 的 IC 函数 + research/layered.py 的分层回测,
不重复造轮子。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Callable

import numpy as np
import pandas as pd
from loguru import logger

from quantforge.factor.analysis import (
    factor_correlation_matrix,
    factor_decay,
    ic_summary,
)
from quantforge.research.layered import layered_backtest
from quantforge.research.panel import (
    PanelConfig,
    build_factor_panel,
    instantiate_factors,
)

ProgressFn = Callable[[str, int, int], None]  # (phase, done, total)


@dataclass
class ResearchConfig:
    """因子研究配置。"""

    factor_names: list[str]
    universe: str = "all"  # "all" | "custom"  (板块成分留后续)
    codes: list[str] | None = None  # universe="custom" 时用
    start_date: str | None = None
    end_date: str | None = None
    lookback_days: int = 250
    n_layers: int = 5
    return_horizons: list[int] = field(default_factory=lambda: [1, 5, 10, 20])
    fetch_concurrency: int = 8


@dataclass
class FactorReport:
    """单因子研究报告。"""

    name: str
    description: str
    category: str
    window: int
    ic_summary: dict  # IC_mean/IC_std/ICIR/positive_pct/abs_IC_mean
    daily_ic: list[dict]  # [{date, ic}] 滚动/每日 IC
    decay: list[dict]  # [{horizon, IC}]
    layered: dict  # LayeredResult.to_json()
    correlations: dict  # {其他因子名: corr}

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ResearchResult:
    """整体研究结果。"""

    config: ResearchConfig
    factors: list[FactorReport]
    factor_names: list[str]
    correlation_matrix: dict  # {factor: {factor: corr}}
    n_stocks: int
    n_days: int
    panel_rows: int
    generated_at: str

    def to_dict(self) -> dict:
        return {
            "config": asdict(self.config),
            "factors": [f.to_dict() for f in self.factors],
            "factor_names": self.factor_names,
            "correlation_matrix": self.correlation_matrix,
            "n_stocks": self.n_stocks,
            "n_days": self.n_days,
            "panel_rows": self.panel_rows,
            "generated_at": self.generated_at,
        }


class FactorResearchRunner:
    """因子研究流程编排。"""

    async def run(
        self,
        config: ResearchConfig,
        on_progress: ProgressFn | None = None,
    ) -> ResearchResult:
        if not config.factor_names:
            raise ValueError("factor_names 不能为空")

        # ── 1. 解析股票池 ──────────────────────────────────────────────────
        codes = await self._resolve_universe(config)
        logger.info(f"研究股票池: {len(codes)} 只, 因子: {config.factor_names}")

        # ── 2. 构建面板 ────────────────────────────────────────────────────
        panel_cfg = PanelConfig(
            codes=codes,
            factor_names=config.factor_names,
            lookback_days=config.lookback_days,
            start_date=config.start_date,
            end_date=config.end_date,
            return_horizons=config.return_horizons,
            fetch_concurrency=config.fetch_concurrency,
        )
        panel = await build_factor_panel(
            panel_cfg,
            on_progress=lambda d, t: _emit(on_progress, "panel", d, t),
        )

        # 清理异常前瞻收益: A 股 |ret|>0.2 多为数据错误(停牌/除权/复权),
        # 置 NaN 不剔行, 保留其他 horizon; IC/分层会自动 dropna
        _winsorize_returns(panel, config.return_horizons)

        # 面板统计
        n_stocks = panel["symbol"].nunique() if "symbol" in panel.columns else 0
        n_days = panel["datetime"].nunique() if "datetime" in panel.columns else 0
        factor_cols = list(config.factor_names)

        # ── 3. 每个因子: IC / 分层 / 衰减 ──────────────────────────────────
        # 一次算全部因子的 IC 汇总(按日截面 IC 聚合)
        ic_df = ic_summary(panel, factor_cols, "fwd_return_1d")
        corr_full = factor_correlation_matrix(panel, factor_cols)

        reports: list[FactorReport] = []
        for i, fname in enumerate(factor_cols):
            # IC 汇总行
            ic_row = (
                ic_df.loc[fname].to_dict() if fname in ic_df.index else {}
            )
            # 衰减
            decay_df = factor_decay(panel, fname, config.return_horizons)
            decay = decay_df.to_dict("records") if not decay_df.empty else []
            # 分层回测
            lr = layered_backtest(
                panel, fname, "fwd_return_1d", config.n_layers
            )
            lr_json = lr.to_json()
            # 每日 IC 序列(来自分层结果, 与 ic_summary 同口径但保留时序)
            daily_ic = [
                {"date": k, "ic": v}
                for k, v in lr_json["daily_ic"].items()
            ]
            # 与其他因子的相关
            corr_row = (
                corr_full.loc[fname].to_dict() if fname in corr_full.index else {}
            )
            # 因子元信息
            meta = self._factor_meta(fname)

            reports.append(
                FactorReport(
                    name=fname,
                    description=meta.get("description", fname),
                    category=meta.get("category", "technical"),
                    window=meta.get("window", 0),
                    ic_summary=_clean_floats(ic_row),
                    daily_ic=daily_ic,
                    decay=_clean_floats(decay),
                    layered=lr_json,
                    correlations=_clean_floats(corr_row),
                )
            )
            _emit(on_progress, "analysis", i + 1, len(factor_cols))

        # ── 4. 全因子相关矩阵 ───────────────────────────────────────────────
        corr_matrix = {}
        if not corr_full.empty:
            corr_matrix = {
                str(r): {str(c): _safe_float(v) for c, v in row.items()}
                for r, row in corr_full.iterrows()
            }

        result = ResearchResult(
            config=config,
            factors=reports,
            factor_names=factor_cols,
            correlation_matrix=corr_matrix,
            n_stocks=int(n_stocks),
            n_days=int(n_days),
            panel_rows=int(len(panel)),
            generated_at=datetime.now().isoformat(timespec="seconds"),
        )
        logger.info(
            f"研究完成: {len(reports)} 因子, {n_stocks} 股, {n_days} 日, "
            f"{len(panel)} 行"
        )
        return result

    async def _resolve_universe(self, config: ResearchConfig) -> list[str]:
        if config.universe == "custom":
            if not config.codes:
                raise ValueError("universe=custom 但 codes 为空")
            return [str(c).strip() for c in config.codes if c]
        # "all" - 全市场快照
        from quantforge.screener.universe import fetch_universe

        df = await fetch_universe()
        if df.empty:
            raise ValueError("fetch_universe 返回空, 无法确定股票池")
        codes = df["code"].astype(str).str.strip().tolist()
        if not codes:
            raise ValueError("universe 中无有效 code")
        return codes

    @staticmethod
    def _factor_meta(name: str) -> dict:
        """从可研究因子清单里取因子元信息。"""
        try:
            factors = instantiate_factors([name])
            f = factors[0]
            return {
                "description": f.description,
                "category": f.category,
                "window": f.window,
            }
        except Exception:  # noqa: BLE001
            return {}


def _emit(on_progress: ProgressFn | None, phase: str, done: int, total: int) -> None:
    if on_progress is None:
        return
    try:
        on_progress(phase, done, total)
    except Exception:  # noqa: BLE001
        pass


def _winsorize_returns(
    panel: pd.DataFrame, horizons: list[int], limit: float = 0.3,
    date_col: str = "datetime",
) -> None:
    """清理异常前瞻收益 (就地修改)。

    1) 全局 ``|ret|>limit`` 置 NaN (数据错误如 -88% 停牌/除权/复权异常)。
    2) 按日截面缩尾 1%/99% (市场极值如涨跌停妖股, 会拉高/拉低档均值)。
       这是市面因子研究的标配去极值, 不做则多空年化被妖股严重放大。
    """
    for h in horizons:
        col = f"fwd_return_{h}d"
        if col not in panel.columns:
            continue
        # 1. 数据错误置 NaN
        panel.loc[panel[col].abs() > limit, col] = np.nan
        # 2. 截面缩尾: 每日把极端收益拉回 1%/99% 分位
        valid = panel[col].notna()
        if valid.sum() > 0:
            grp = panel.loc[valid, [date_col, col]].groupby(date_col)[col]
            lo = grp.transform("quantile", 0.01)
            hi = grp.transform("quantile", 0.99)
            panel.loc[valid, col] = panel.loc[valid, col].clip(lower=lo, upper=hi)


def _safe_float(v):
    """转 float, NaN/inf -> None (JSON 安全)。"""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if pd.isna(f):
        return None
    return f


def _clean_floats(obj):
    """递归把 dict/list 里的 numpy/NaN float 转成 JSON 安全的值。"""
    if isinstance(obj, dict):
        return {str(k): _clean_floats(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean_floats(v) for v in obj]
    return _safe_float(obj)
