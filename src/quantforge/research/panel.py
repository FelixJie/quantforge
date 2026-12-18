"""Build the cross-sectional panel for factor research.

取数 (kline_load DB 优先, _load_bars 回退远端) -> DataFrame ->
FactorEngine.compute_multi 算因子 -> 每只 add_forward_returns 加前瞻收益 ->
标准面板 [datetime, symbol, <factor_cols>, <fwd_return_*_d>]。

这是 factor/analysis.py 的 IC 函数和 research/layered.py 的分层回测共同吃的格式。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Callable

import pandas as pd
from loguru import logger

from quantforge.data.storage import db_cache
from quantforge.factor.analysis import add_forward_returns
from quantforge.factor.base import Factor
from quantforge.factor.engine import FactorEngine
from quantforge.factor.library.technical import ALL_FACTORS, get_default_factors

ProgressFn = Callable[[int, int], None]  # (done, total)


@dataclass
class PanelConfig:
    """面板构建配置。"""

    codes: list[str]
    factor_names: list[str]
    lookback_days: int = 250
    start_date: str | None = None
    end_date: str | None = None
    return_horizons: list[int] = field(default_factory=lambda: [1, 5, 10, 20])
    fetch_concurrency: int = 8


def list_available_factors() -> list[dict]:
    """列所有可研究的技术因子。

    以 get_default_factors() 的预配置实例为主(窗口更贴实战), 再补 ALL_FACTORS
    里未被 default 覆盖的类(用各自默认参数实例化)。
    """
    defaults = get_default_factors()
    seen: set[str] = set()
    result: list[dict] = []
    for f in defaults:
        if f.name in seen:
            continue
        result.append(
            {
                "name": f.name,
                "description": f.description,
                "category": f.category,
                "window": f.window,
            }
        )
        seen.add(f.name)
    for cls in ALL_FACTORS:
        try:
            inst = cls()
        except TypeError:
            continue
        if inst.name in seen:
            continue
        result.append(
            {
                "name": inst.name,
                "description": inst.description,
                "category": inst.category,
                "window": inst.window,
            }
        )
        seen.add(inst.name)
    return result


def instantiate_factors(names: list[str]) -> list[Factor]:
    """按名实例化因子: default 实例映射 + ALL_FACTORS 默认实例化回退。"""
    by_name: dict[str, Factor] = {}
    for f in get_default_factors():
        by_name[f.name] = f
    for cls in ALL_FACTORS:
        try:
            inst = cls()
        except TypeError:
            continue
        by_name.setdefault(inst.name, inst)

    missing = [n for n in names if n not in by_name]
    if missing:
        raise ValueError(
            f"未知因子: {missing}; 可用: {sorted(by_name.keys())}"
        )
    return [by_name[n] for n in names]


def _bars_to_df(bars: list[dict]) -> pd.DataFrame:
    """list[dict] K 线 -> DataFrame, 确保 datetime 列 + 数值列类型。"""
    if not bars:
        return pd.DataFrame()
    df = pd.DataFrame(bars)
    if "datetime" not in df.columns and "date" in df.columns:
        df["datetime"] = df["date"]
    for col in ("open", "high", "low", "close", "volume", "turnover"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def _to_float(v) -> float | None:
    """安全转 float, None/NaN/非数返回 None。"""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None  # NaN check


def _fetch_one(code: str, days: int) -> pd.DataFrame | None:
    """取一只股票的日 K: DB 缓存优先(秒级), 不足回退 _load_bars(远端拉取+回写)。"""
    code = str(code).strip()
    bars = db_cache.kline_load(code, "day", limit=days)
    if bars:
        # DB 有数据就直接用 (不足 days 的也用, 后续按 required_lookback 过滤),
        # 避免全市场扫描时大量走远端拉取。
        return _bars_to_df(bars)
    # DB 完全没有 -> 走标准助手 _load_bars (远端 efinance + 回写 DB)
    try:
        from quantforge.api.routes.stock_analysis import _load_bars

        bars = _load_bars(code, days)
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"_load_bars({code}) 失败: {exc}")
        bars = None
    if not bars:
        return None
    return _bars_to_df(bars)


async def build_factor_panel(
    cfg: PanelConfig,
    on_progress: ProgressFn | None = None,
) -> pd.DataFrame:
    """构建研究面板。

    流程: 并发取数 -> 每只 add_forward_returns -> compute_multi 合并算因子。
    前瞻收益在**合并前**对每只单独算(因 add_forward_returns 是单股时序操作),
    否则跨股票会错位。

    Args:
        cfg: 面板配置。
        on_progress: 进度回调 (done, total)。

    Returns:
        面板 DataFrame, 含 [datetime, symbol, <factor_cols>, <fwd_return_*_d>]。
    """
    factors = instantiate_factors(cfg.factor_names)
    engine = FactorEngine().add_factors(factors)
    required = engine.required_lookback()
    # 多取 horizon+10 缓冲, 保证 end 附近有足够前瞻收益
    lookback = max(cfg.lookback_days, required) + max(cfg.return_horizons) + 10

    sem = asyncio.Semaphore(cfg.fetch_concurrency)
    symbol_dfs: dict[str, pd.DataFrame] = {}
    done = 0
    total = len(cfg.codes)

    async def _fetch(code: str) -> None:
        nonlocal done
        async with sem:
            df = await asyncio.to_thread(_fetch_one, code, lookback)
        if df is not None and len(df) >= required:
            symbol_dfs[code] = df
        done += 1
        if on_progress:
            try:
                on_progress(done, total)
            except Exception:  # noqa: BLE001
                pass

    await asyncio.gather(*[_fetch(c) for c in cfg.codes])

    if not symbol_dfs:
        raise ValueError(f"无股票有足够 K 线 (需 >= {required} 根)")

    # 取实时快照 (market_cap) 注入流通股本代理, 供低换手因子使用。
    # kline 表无换手率/成交额, 用 market_cap/close 估流通股本 (假设短期股本不变)。
    quotes: dict[str, dict] = {}
    try:
        quotes = db_cache.quote_get_many(cfg.codes)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"quote_get_many 失败, 低换手因子将无数据: {exc}")

    # 每只先加前瞻收益(单股时序), 再注入 float_share, 再交 compute_multi 算因子并合并
    for code, df in symbol_dfs.items():
        df = add_forward_returns(df, cfg.return_horizons)
        q = quotes.get(code) or {}
        mc = _to_float(q.get("market_cap"))
        px = _to_float(q.get("price")) or _to_float(q.get("close"))
        if mc and mc > 0 and px and px > 0:
            df["float_share"] = mc / px  # 流通股本代理 (股)
        symbol_dfs[code] = df

    panel = engine.compute_multi(symbol_dfs)

    # 可选日期截断(只过滤展示范围, 前瞻收益已基于全量算好)
    if cfg.start_date:
        panel = panel[panel["datetime"] >= cfg.start_date]
    if cfg.end_date:
        panel = panel[panel["datetime"] <= cfg.end_date]
    panel = panel.reset_index(drop=True)

    logger.info(
        f"面板构建: {len(symbol_dfs)}/{total} 股, {len(panel)} 行, "
        f"因子 {engine.get_feature_names()}"
    )
    return panel
