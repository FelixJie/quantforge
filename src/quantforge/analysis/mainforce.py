"""Main-force behavior detection - 放量滞涨出货识别(rule-based, explainable).

纯计算模块:无 IO、无网络。输入 OHLCV 日K(+ 可选日级资金流),输出对最新一根
K 线的「放量滞涨出货」嫌疑判定。

主力行为识别的第一期:聚焦"放量滞涨出货"--成交量大但价格不涨(甚至收阴),
配合上影线/小实体/主力资金净流出,识别高位换手出货。承接/建仓信号留作后续。

复用现有因子库:VolumeRatioFactor / BodyRatioFactor(见 factor.library.technical)。

Self-test:
    python -m quantforge.analysis.mainforce
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from quantforge.factor.library.technical import VolumeRatioFactor, BodyRatioFactor


# ── Config ───────────────────────────────────────────────────────────────────

@dataclass
class MainForceConfig:
    """放量滞涨出货判定的可调阈值。

    判定逻辑(三重确认 + 资金流强化)::

        条件1 放量   : 量比 ≥ vol_spike_ratio
        条件2 滞涨   : 当日涨幅 ≤ flat_chg_max(收阴更甚)
        条件3 形态弱 : 上影线占比 ≥ upper_wick_high
                       或 实体占比 ≤ body_ratio_low
                       或 换手率 ≥ turnover_rate_min(bars 带此字段才判)
        命中 量+涨+形态任一 -> detected;
        主力近 main_outflow_days 日净额合计为负 -> 等级升档(高)。
    """
    vol_window: int = 20           # 量比均线窗口
    vol_spike_ratio: float = 2.0   # 放量阈值
    flat_chg_max: float = 1.0      # 滞涨:涨幅上限(%)
    upper_wick_high: float = 0.5   # 上影线占比阈值(冲高回落)
    body_ratio_low: float = 0.3    # 实体占比下限(十字星/小实体)
    turnover_rate_min: float = 5.0  # 换手率下限(%),可选(bars 带此字段才判)
    main_outflow_days: int = 3     # 主力连续净流出判定天数
    main_outflow_min: float = 0.0  # 主力近 N 日净额合计 < 此值视为净流出(元)


@dataclass
class SupportConfig:
    """承接信号判定的可调阈值。

    判定逻辑(回调 + 承接迹象 + 资金流强化)::

        条件1 回调   : 近 lookback 日存在涨幅 ≤ pullback_chg 的回调日
                       或从窗口高点回落 ≥ pullback_from_high(下方留出承接空间)
        条件2 缩量   : 下跌日均量 / 上涨日均量 ≤ shrink_ratio(下跌无量=有托单)
        条件3 下影   : 近 lookback 日下影线占比均值 ≥ lower_shadow_min(下方有买盘托)
        条件4 资金流入: 主力近 main_inflow_days 日净额合计 > 0(在接货)
        条件5 趋势完好: 最新收盘站上 MA(ma_period)(非破位崩盘)
        命中 回调 + (缩量 或 下影) -> detected;
        资金净流入 -> 升档(高);趋势破位 -> 降档。
    """
    lookback: int = 10              # 承接观察窗口(近 N 日)
    pullback_chg: float = -1.0      # 回调日涨幅上限(%),≤此值视为回调日
    pullback_from_high: float = 3.0  # 从窗口高点回落 ≥ 此值(%)亦视为回调
    shrink_ratio: float = 0.8       # 下跌日均量 / 上涨日均量 ≤ 此值 = 缩量
    lower_shadow_min: float = 0.3   # 下影线占比均值下限
    main_inflow_days: int = 3       # 主力净流入判定天数
    ma_period: int = 5              # 趋势完好判定均线


@dataclass
class AccumulationConfig:
    """建仓信号判定阈值(低位横盘吸筹)。

    判定逻辑(低位 + 横盘/缩量 + 资金流强化)::

        条件1 低位   : 距近 high_window 日高点回落 >= pullback_from_high
        条件2 横盘   : 近 lookback 日振幅 / 均价 <= narrow_max
        条件3 缩量   : 近期量 / 基准量 <= vol_shrink_ratio
        条件4 下影   : 近 lookback 日下影占比均值 >= lower_shadow_min
        条件5 资金流入: 主力近 main_inflow_days 日净额合计 > 0(温和吸筹)
        命中 低位 + (横盘 或 缩量) -> detected;资金流入升档(高)。
    """
    lookback: int = 20                # 横盘观察窗口
    high_window: int = 60             # 高点参照窗口(判定位置高低)
    pullback_from_high: float = 15.0  # 距高点回落 >= 此值(%)视为低位
    narrow_max: float = 0.15          # 振幅 / 均价 <= 此值 = 横盘
    vol_window: int = 20              # 量能基准窗口
    vol_shrink_ratio: float = 0.8     # 近期量 / 基准量 <= 此值 = 缩量
    lower_shadow_min: float = 0.3     # 下影占比均值下限
    main_inflow_days: int = 3         # 主力净流入判定天数


@dataclass
class ControlConfig:
    """控盘信号判定阈值(锁筹拉升)。

    判定逻辑(缩量上涨 + 筹码锁定 + 趋势向上)::

        条件1 缩量上涨: 近 lookback 日涨幅 >= up_min 且量 <= 基准 vol_shrink_max 倍(量价背离)
        条件2 低换手  : 换手率均值 <= turnover_max(筹码锁定,bars 带此字段才判)
        条件3 波动小  : 近 lookback 日单日跌幅 <= drop_max(无大阴线)
        条件4 趋势向上: 收盘站上 MA(ma_period)
        命中 缩量上涨 + (低换手 或 波动小) -> detected;趋势向上升档(高)。
    """
    lookback: int = 10                # 控盘观察窗口
    vol_window: int = 20              # 量能基准窗口
    up_min: float = 2.0               # 近 lookback 日涨幅 >= 此值(%)视为上涨
    vol_shrink_max: float = 0.9       # 上涨但量 <= 基准此倍 = 量价背离
    turnover_max: float = 3.0         # 换手率均值 <= 此值 = 筹码锁定(%)
    drop_max: float = 3.0             # 单日跌幅 <= 此值(%) = 波动小
    ma_period: int = 5                # 趋势判定均线


# ── Helpers ──────────────────────────────────────────────────────────────────

def _safe(v) -> float | None:
    """Return a JSON-safe float (None for NaN/inf)."""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def _round(v, n: int = 2):
    f = _safe(v)
    return None if f is None else round(f, n)


def _to_frame(bars: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(bars)
    for col in ("open", "high", "low", "close", "volume"):
        if col not in df.columns:
            df[col] = np.nan
        df[col] = pd.to_numeric(df[col], errors="coerce")
    if "change_pct" in df.columns:
        df["change_pct"] = pd.to_numeric(df["change_pct"], errors="coerce")
    if "turnover_rate" in df.columns:
        df["turnover_rate"] = pd.to_numeric(df["turnover_rate"], errors="coerce")
    return df


def _change_pct_series(df: pd.DataFrame) -> pd.Series:
    """涨幅序列(%):优先用 bars 自带 change_pct,缺失则由 close 推算。"""
    if "change_pct" in df.columns and df["change_pct"].notna().any():
        return df["change_pct"]
    prev = df["close"].shift(1)
    return (df["close"] / prev - 1.0) * 100.0


def _upper_wick_ratio(df: pd.DataFrame) -> pd.Series:
    """上影线占比 = (high - max(open, close)) / (high - low)。"""
    body_top = df[["open", "close"]].max(axis=1)
    rng = (df["high"] - df["low"]).replace(0, np.nan)
    return ((df["high"] - body_top) / rng).clip(0, 1).fillna(0.0)


def _lower_shadow_ratio(df: pd.DataFrame) -> pd.Series:
    """下影线占比 = (min(open, close) - low) / (high - low)。"""
    body_bot = df[["open", "close"]].min(axis=1)
    rng = (df["high"] - df["low"]).replace(0, np.nan)
    return ((body_bot - df["low"]) / rng).clip(0, 1).fillna(0.0)


# ── Core ─────────────────────────────────────────────────────────────────────

def detect_discharge(bars: list[dict], cfg: MainForceConfig | None = None,
                     capital_flow: list[dict] | None = None) -> dict:
    """对最新一根 K 线判定「放量滞涨出货」嫌疑。

    Args:
        bars: 升序 OHLCV dicts(keys ``date/open/high/low/close/volume``,
              可选 ``change_pct/turnover_rate``)。需 ≥ ``vol_window+1`` 根。
        cfg: 可选 MainForceConfig,缺省用默认阈值。
        capital_flow: 可选日级资金流(keys ``date/main_net/...``),用于强化等级。
            为空时退化为纯量价判定(仍可用,只是不区分资金方向)。

    Returns:
        dict: ``detected`` / ``level``(高|中|低) / ``score``(0-100) /
        ``reasons``(触发明细,可解释) / ``msg`` / ``metrics``。
    """
    cfg = cfg or MainForceConfig()
    if not bars or len(bars) < cfg.vol_window + 1:
        return {"detected": False, "level": "低", "score": 0,
                "reasons": [], "msg": "数据不足", "metrics": {}}

    df = _to_frame(bars)
    last = df.iloc[-1]

    vol_ratio = _safe(VolumeRatioFactor(cfg.vol_window).compute(df).iloc[-1])
    chg = _safe(_change_pct_series(df).iloc[-1])
    upper_wick = _safe(_upper_wick_ratio(df).iloc[-1])
    body_ratio = _safe(BodyRatioFactor().compute(df).iloc[-1])
    turnover = _safe(last["turnover_rate"]) if "turnover_rate" in df.columns else None

    # 条件1:放量
    c_vol = vol_ratio is not None and vol_ratio >= cfg.vol_spike_ratio
    # 条件2:滞涨
    c_flat = chg is not None and chg <= cfg.flat_chg_max
    # 条件3:形态弱(上影长 / 小实体 / 高换手)
    c_wick = upper_wick is not None and upper_wick >= cfg.upper_wick_high
    c_body = body_ratio is not None and body_ratio <= cfg.body_ratio_low
    c_turn = turnover is not None and turnover >= cfg.turnover_rate_min
    c_shape = c_wick or c_body or c_turn

    reasons: list[dict] = []
    if c_vol:
        reasons.append({"type": "volume", "value": _round(vol_ratio, 1),
                        "msg": f"量比 {vol_ratio:.1f} 倍,显著放量"})
    if c_flat:
        reasons.append({"type": "flat", "value": _round(chg, 2),
                        "msg": f"涨幅仅 {chg:.2f}%,放量未涨"})
    if c_wick:
        reasons.append({"type": "upper_wick", "value": _round(upper_wick, 2),
                        "msg": f"上影线占比 {upper_wick*100:.0f}%,冲高回落"})
    if c_body:
        reasons.append({"type": "small_body", "value": _round(body_ratio, 2),
                        "msg": f"实体占比仅 {body_ratio*100:.0f}%,犹豫形态"})
    if c_turn:
        reasons.append({"type": "turnover", "value": _round(turnover, 1),
                        "msg": f"换手率 {turnover:.1f}%,筹码大幅松动"})

    # 资金流强化:近 N 日主力净额合计
    main_net_recent: float | None = None
    main_outflow = False
    if capital_flow:
        recent = capital_flow[-cfg.main_outflow_days:]
        nets = [_safe(r.get("main_net")) for r in recent]
        nets = [n for n in nets if n is not None]
        if nets:
            main_net_recent = sum(nets)
            main_outflow = main_net_recent < cfg.main_outflow_min
            if main_outflow:
                reasons.append({
                    "type": "main_outflow", "value": _round(main_net_recent, 0),
                    "msg": (f"近{cfg.main_outflow_days}日主力净流出 "
                            f"{abs(main_net_recent)/1e8:.2f} 亿"),
                })

    # 判定:放量 + 滞涨 必备,再加形态 -> detected
    detected = c_vol and c_flat and c_shape

    # score & level
    score = 0
    if c_vol:
        score += 30
    if c_flat:
        score += 30
    if c_shape:
        score += 25
    if main_outflow:
        score = min(100, score + 15)
    elif main_net_recent is not None and main_net_recent > 0:
        # 主力净流入,削弱出货嫌疑
        score = max(0, score - 10)

    if not detected:
        level = "中" if score >= 60 else "低"
        msg = ("放量滞涨迹象,但证据不足,观察" if score >= 40
               else "无明显出货信号")
    else:
        if main_outflow:
            level = "高"
            msg = "⚠️ 放量滞涨+主力净流出,疑似高位换手出货,警惕"
        elif main_net_recent is not None and main_net_recent > 0:
            level = "中"
            msg = "放量滞涨但主力资金未流出,可能是洗盘而非出货,结合位置判断"
        else:
            level = "中"
            msg = "⚠️ 放量滞涨,疑似高位换手,注意风险(缺资金流数据佐证)"

    metrics = {
        "vol_ratio": _round(vol_ratio, 2),
        "change_pct": _round(chg, 2),
        "upper_wick": _round(upper_wick, 2),
        "body_ratio": _round(body_ratio, 2),
        "turnover_rate": _round(turnover, 2),
        "main_net_recent": (_round(main_net_recent, 0)
                            if main_net_recent is not None else None),
    }

    return {
        "detected": detected,
        "level": level,
        "score": _round(score, 0),
        "reasons": reasons,
        "msg": msg,
        "metrics": metrics,
    }


def detect_support(bars: list[dict], cfg: SupportConfig | None = None,
                   capital_flow: list[dict] | None = None) -> dict:
    """对近期走势判定「主力承接」嫌疑。

    识别"一直有承接"的票:回调时下方有买盘托(缩量下跌/下影频繁),
    配合主力资金净流入,判断主力在低位接货而非出货。与 ``detect_discharge``
    互为补充--出货看高位放量滞涨,承接看回调缩量有托。

    Args:
        bars: 升序 OHLCV dicts。需 ≥ ``max(lookback, ma_period)+1`` 根。
        cfg: 可选 SupportConfig。
        capital_flow: 可选日级资金流,用于强化等级。

    Returns:
        dict: 与 ``detect_discharge`` 同构。
    """
    cfg = cfg or SupportConfig()
    min_len = max(cfg.lookback, cfg.ma_period) + 1
    if not bars or len(bars) < min_len:
        return {"detected": False, "level": "低", "score": 0,
                "reasons": [], "msg": "数据不足", "metrics": {}}

    df = _to_frame(bars)
    chg = _change_pct_series(df)
    last = df.iloc[-1]
    win = df.iloc[-cfg.lookback:]
    win_chg = chg.iloc[-cfg.lookback:]

    # 条件1:回调段(近 lookback 日有回调日,或从窗口高点回落)
    has_neg = bool((win_chg < cfg.pullback_chg).any())
    win_high = _safe(win["high"].max())
    last_close = _safe(last["close"])
    pullback_pct: float | None = None
    if win_high and last_close and win_high > 0:
        pullback_pct = _safe((win_high - last["close"]) / win_high * 100.0)
    c_pullback = has_neg or (pullback_pct is not None
                             and pullback_pct >= cfg.pullback_from_high)

    # 条件2:回调段缩量(下跌日均量 vs 上涨日均量,下跌无量=有托单)
    neg_mask = win_chg < cfg.pullback_chg
    pos_mask = win_chg > 0
    neg_vol = win.loc[neg_mask, "volume"]
    pos_vol = win.loc[pos_mask, "volume"]
    shrink_ratio: float | None = None
    c_shrink = False
    if len(neg_vol) > 0 and len(pos_vol) > 0:
        pv = _safe(pos_vol.mean())
        if pv and pv > 0:
            shrink_ratio = _safe(neg_vol.mean() / pv)
            c_shrink = shrink_ratio is not None and shrink_ratio <= cfg.shrink_ratio

    # 条件3:近 lookback 日下影线占比均值
    lower_shadow = _safe(_lower_shadow_ratio(win).mean())
    c_shadow = lower_shadow is not None and lower_shadow >= cfg.lower_shadow_min

    # 条件4:主力近 N 日净流入
    main_net_recent: float | None = None
    main_inflow = False
    if capital_flow:
        recent = capital_flow[-cfg.main_inflow_days:]
        nets = [_safe(r.get("main_net")) for r in recent]
        nets = [n for n in nets if n is not None]
        if nets:
            main_net_recent = sum(nets)
            main_inflow = main_net_recent > 0

    # 条件5:趋势完好(收盘站上 MA)
    ma_last = _safe(df["close"].rolling(cfg.ma_period).mean().iloc[-1])
    c_trend = (ma_last is not None and last_close is not None
               and last_close >= ma_last)

    reasons: list[dict] = []
    if c_pullback:
        val = pullback_pct if pullback_pct is not None else _safe(win_chg.min())
        reasons.append({"type": "pullback", "value": _round(val, 2),
                        "msg": (f"近期从高点回落 {val:.2f}%,下方留出承接空间"
                                if val is not None else "近期有回调段")})
    if c_shrink and shrink_ratio is not None:
        reasons.append({"type": "shrink", "value": _round(shrink_ratio, 2),
                        "msg": f"下跌段量能仅上涨段 {shrink_ratio*100:.0f}%,缩量有托单"})
    if c_shadow:
        reasons.append({"type": "lower_shadow", "value": _round(lower_shadow, 2),
                        "msg": f"近{cfg.lookback}日下影占比均值 {lower_shadow*100:.0f}%,下方有买盘承接"})
    if main_inflow:
        reasons.append({"type": "main_inflow", "value": _round(main_net_recent, 0),
                        "msg": f"近{cfg.main_inflow_days}日主力净流入 {main_net_recent/1e8:.2f} 亿,在接货"})

    # 判定:有回调 + (缩量 或 下影) -> 承接迹象
    detected = c_pullback and (c_shrink or c_shadow)

    score = 0
    if c_pullback:
        score += 25
    if c_shrink:
        score += 25
    if c_shadow:
        score += 25
    if main_inflow:
        score = min(100, score + 15)
    if not c_trend:
        score = max(0, score - 15)  # 破位削弱承接判定

    if not detected:
        level = "中" if score >= 60 else "低"
        msg = ("回调有承接迹象,但证据不足,观察" if score >= 40
               else "无明显承接信号")
    else:
        if not c_trend:
            level = "中"
            msg = "⚠️ 有承接迹象但趋势破位,可能是下跌中继而非主力承接,谨慎"
        elif main_inflow:
            level = "高"
            msg = "✅ 回调缩量有托+主力净流入,疑似主力低位承接,关注企稳买点"
        else:
            level = "中"
            msg = "回调缩量有托,但缺主力资金流入佐证,可能为自然承接"

    metrics = {
        "pullback_pct": _round(pullback_pct, 2),
        "shrink_ratio": _round(shrink_ratio, 2),
        "lower_shadow": _round(lower_shadow, 2),
        "main_net_recent": (_round(main_net_recent, 0)
                            if main_net_recent is not None else None),
        "above_ma": c_trend,
    }

    return {
        "detected": detected,
        "level": level,
        "score": _round(score, 0),
        "reasons": reasons,
        "msg": msg,
        "metrics": metrics,
    }


def detect_accumulation(bars: list[dict], cfg: "AccumulationConfig | None" = None,
                        capital_flow: list[dict] | None = None) -> dict:
    """对近期走势判定「主力建仓」嫌疑。

    识别低位横盘吸筹:股价处于相对低位、缩量横盘、下方有托、主力资金
    缓慢净流入。与 ``detect_support`` 的区别--承接看回调段的承接,建仓
    看低位横盘区的吸筹(位置更低、时间更长、更温和)。

    Args:
        bars: 升序 OHLCV dicts。需 >= ``max(lookback, high_window)+1`` 根。
        cfg: 可选 AccumulationConfig。
        capital_flow: 可选日级资金流。

    Returns:
        dict: 与 ``detect_discharge`` 同构。
    """
    cfg = cfg or AccumulationConfig()
    min_len = max(cfg.lookback, cfg.high_window) + 1
    if not bars or len(bars) < min_len:
        return {"detected": False, "level": "低", "score": 0,
                "reasons": [], "msg": "数据不足", "metrics": {}}

    df = _to_frame(bars)
    last = df.iloc[-1]
    last_close = _safe(last["close"])
    win = df.iloc[-cfg.lookback:]

    # 条件1:位置低(距近 high_window 日高点回落)
    high_win = df.iloc[-cfg.high_window:]
    win_high = _safe(high_win["high"].max())
    pullback_pct: float | None = None
    if win_high and last_close and win_high > 0:
        pullback_pct = _safe((win_high - last["close"]) / win_high * 100.0)
    c_low = pullback_pct is not None and pullback_pct >= cfg.pullback_from_high

    # 条件2:横盘(近 lookback 日振幅 / 均价)
    win_hi = _safe(win["high"].max())
    win_lo = _safe(win["low"].min())
    win_mean = _safe(win["close"].mean())
    amplitude: float | None = None
    c_narrow = False
    if win_hi and win_lo and win_mean and win_mean > 0:
        amplitude = (win_hi - win_lo) / win_mean
        c_narrow = amplitude <= cfg.narrow_max

    # 条件3:缩量(近期量 vs 基准量)
    recent_vol = _safe(win["volume"].mean())
    base_slice = df["volume"].iloc[-cfg.lookback - cfg.vol_window:-cfg.lookback]         if len(df) >= cfg.lookback + cfg.vol_window else df["volume"].iloc[:-cfg.lookback]
    base_vol = _safe(base_slice.mean())
    vol_ratio: float | None = None
    c_low_volume = False
    if recent_vol and base_vol and base_vol > 0:
        vol_ratio = recent_vol / base_vol
        c_low_volume = vol_ratio <= cfg.vol_shrink_ratio

    # 条件4:主力近 N 日净流入(温和吸筹)
    main_net_recent: float | None = None
    main_inflow = False
    if capital_flow:
        recent = capital_flow[-cfg.main_inflow_days:]
        nets = [_safe(r.get("main_net")) for r in recent]
        nets = [n for n in nets if n is not None]
        if nets:
            main_net_recent = sum(nets)
            main_inflow = main_net_recent > 0

    # 条件5:下影多(下方有托)
    lower_shadow = _safe(_lower_shadow_ratio(win).mean())
    c_shadow = lower_shadow is not None and lower_shadow >= cfg.lower_shadow_min

    reasons: list[dict] = []
    if c_low and pullback_pct is not None:
        reasons.append({"type": "low_pos", "value": _round(pullback_pct, 2),
                        "msg": f"距高点回落 {pullback_pct:.1f}%,处于相对低位"})
    if c_narrow and amplitude is not None:
        reasons.append({"type": "narrow", "value": _round(amplitude, 2),
                        "msg": f"近{cfg.lookback}日振幅 {amplitude*100:.0f}%,横盘整理"})
    if c_low_volume and vol_ratio is not None:
        reasons.append({"type": "low_volume", "value": _round(vol_ratio, 2),
                        "msg": f"量能仅基准 {vol_ratio*100:.0f}%,缩量运行"})
    if c_shadow:
        reasons.append({"type": "lower_shadow", "value": _round(lower_shadow, 2),
                        "msg": f"下影占比均值 {lower_shadow*100:.0f}%,下方有托"})
    if main_inflow:
        reasons.append({"type": "main_inflow", "value": _round(main_net_recent, 0),
                        "msg": f"近{cfg.main_inflow_days}日主力净流入 {main_net_recent/1e8:.2f} 亿,温和吸筹"})

    detected = c_low and (c_narrow or c_low_volume)

    score = 0
    if c_low:
        score += 30
    if c_narrow:
        score += 25
    if c_low_volume:
        score += 20
    if c_shadow:
        score += 10
    if main_inflow:
        score = min(100, score + 15)

    if not detected:
        level = "中" if score >= 60 else "低"
        msg = ("低位横盘迹象,但证据不足,观察" if score >= 40
               else "无明显建仓信号")
    else:
        if main_inflow:
            level = "高"
            msg = "✅ 低位缩量横盘+主力净流入,疑似建仓吸筹,关注启动信号"
        else:
            level = "中"
            msg = "低位缩量横盘,但缺主力资金流入佐证,可能为自然筑底"

    metrics = {
        "pullback_pct": _round(pullback_pct, 2),
        "amplitude": _round(amplitude, 2),
        "vol_ratio": _round(vol_ratio, 2),
        "lower_shadow": _round(lower_shadow, 2),
        "main_net_recent": (_round(main_net_recent, 0)
                            if main_net_recent is not None else None),
    }

    return {
        "detected": detected,
        "level": level,
        "score": _round(score, 0),
        "reasons": reasons,
        "msg": msg,
        "metrics": metrics,
    }


def detect_control(bars: list[dict], cfg: "ControlConfig | None" = None,
                   capital_flow: list[dict] | None = None) -> dict:
    """对近期走势判定「主力控盘」嫌疑。

    识别锁筹拉升:缩量上涨(量价背离,无量拉升)、换手率低(筹码锁定)、
    波动小(无大阴线)、趋势向上。高度控盘的票少量资金即可推动股价。

    Args:
        bars: 升序 OHLCV dicts。需 >= ``max(lookback, vol_window, ma_period)+1`` 根。
        cfg: 可选 ControlConfig。
        capital_flow: 可选日级资金流(控盘判定不强制依赖,有则佐证)。

    Returns:
        dict: 与 ``detect_discharge`` 同构。
    """
    cfg = cfg or ControlConfig()
    min_len = max(cfg.lookback, cfg.vol_window, cfg.ma_period) + 1
    if not bars or len(bars) < min_len:
        return {"detected": False, "level": "低", "score": 0,
                "reasons": [], "msg": "数据不足", "metrics": {}}

    df = _to_frame(bars)
    chg = _change_pct_series(df)
    last = df.iloc[-1]
    last_close = _safe(last["close"])
    win = df.iloc[-cfg.lookback:]
    win_chg = chg.iloc[-cfg.lookback:]

    # 条件1:缩量上涨(近 lookback 日涨幅 >= up_min 且量 <= 基准)
    win_gain = _safe(win_chg.sum())
    recent_vol = _safe(win["volume"].mean())
    base_slice = df["volume"].iloc[-cfg.vol_window - cfg.lookback:-cfg.lookback]         if len(df) >= cfg.vol_window + cfg.lookback else df["volume"].iloc[:-cfg.lookback]
    base_vol = _safe(base_slice.mean())
    vol_ratio: float | None = None
    c_shrink_up = False
    if (win_gain is not None and win_gain >= cfg.up_min
            and recent_vol and base_vol and base_vol > 0):
        vol_ratio = recent_vol / base_vol
        c_shrink_up = vol_ratio <= cfg.vol_shrink_max

    # 条件2:换手率低(筹码锁定,bars 带此字段才判)
    c_low_turnover = False
    turnover: float | None = None
    if "turnover_rate" in df.columns:
        turnover = _safe(win["turnover_rate"].mean())
        c_low_turnover = turnover is not None and turnover <= cfg.turnover_max

    # 条件3:波动小(近 lookback 日无单日跌幅 > drop_max)
    max_drop = _safe(win_chg.min())
    c_steady = max_drop is not None and max_drop >= -cfg.drop_max

    # 条件4:趋势向上(站上 MA)
    ma_last = _safe(df["close"].rolling(cfg.ma_period).mean().iloc[-1])
    c_trend_up = (ma_last is not None and last_close is not None
                  and last_close >= ma_last)

    # 资金流佐证(控盘票主力流入未必大,但记录供参考)
    main_net_recent: float | None = None
    if capital_flow:
        recent = capital_flow[-3:]
        nets = [_safe(r.get("main_net")) for r in recent]
        nets = [n for n in nets if n is not None]
        if nets:
            main_net_recent = sum(nets)

    reasons: list[dict] = []
    if c_shrink_up and win_gain is not None and vol_ratio is not None:
        reasons.append({"type": "shrink_up", "value": _round(win_gain, 2),
                        "msg": f"近{cfg.lookback}日涨 {win_gain:.1f}% 但量仅基准 {vol_ratio*100:.0f}%,量价背离"})
    if c_low_turnover and turnover is not None:
        reasons.append({"type": "low_turnover", "value": _round(turnover, 2),
                        "msg": f"换手率均值 {turnover:.1f}%,筹码锁定"})
    if c_steady and max_drop is not None:
        reasons.append({"type": "steady", "value": _round(max_drop, 2),
                        "msg": f"近{cfg.lookback}日最大跌幅 {abs(max_drop):.1f}%,无大阴线"})
    if c_trend_up:
        reasons.append({"type": "trend_up", "value": None,
                        "msg": f"收盘站上 MA{cfg.ma_period},趋势向上"})

    detected = c_shrink_up and (c_low_turnover or c_steady)

    score = 0
    if c_shrink_up:
        score += 30
    if c_low_turnover:
        score += 25
    if c_steady:
        score += 15
    if c_trend_up:
        score = min(100, score + 15)

    if not detected:
        level = "中" if score >= 60 else "低"
        msg = ("部分控盘特征,但证据不足,观察" if score >= 40
               else "无明显控盘信号")
    else:
        if c_trend_up:
            level = "高"
            msg = "✅ 缩量上涨+筹码锁定+趋势向上,疑似高度控盘,波动可控"
        else:
            level = "中"
            msg = "缩量上涨+筹码锁定,但趋势未确认,观察"

    metrics = {
        "win_gain": _round(win_gain, 2),
        "vol_ratio": _round(vol_ratio, 2),
        "turnover": _round(turnover, 2),
        "max_drop": _round(max_drop, 2),
        "above_ma": c_trend_up,
        "main_net_recent": (_round(main_net_recent, 0)
                            if main_net_recent is not None else None),
    }

    return {
        "detected": detected,
        "level": level,
        "score": _round(score, 0),
        "reasons": reasons,
        "msg": msg,
        "metrics": metrics,
    }


def compose_intent(mainforce: dict) -> dict:
    """综合四信号(出货/承接/建仓/控盘)输出主力意图评分与标签。

    将四信号 level 映射为正/负贡献(出货负向,承接/建仓/控盘正向),
    加权求和得到 -100~+100 的意图分。出货高优先(危险信号覆盖)。

    Args:
        mainforce: ``{"discharge": {...}, "support": {...},
                    "accumulation": {...}, "control": {...}}``,各含
                    ``detected/level/score``。

    Returns:
        dict: ``{"score": -100~100, "label": ..., "msg": ...,
               "breakdown": {signal: contribution}}``。
    """
    weights = {
        "discharge":    {"高": -40, "中": -20, "低": 0},
        "support":      {"高": 30,  "中": 15,  "低": 0},
        "accumulation": {"高": 35,  "中": 18,  "低": 0},
        "control":      {"高": 30,  "中": 15,  "低": 0},
    }
    breakdown: dict[str, int] = {}
    score = 0
    for sig, w in weights.items():
        v = mainforce.get(sig) or {}
        lvl = v.get("level", "低")
        contribution = w.get(lvl, 0)
        # 未触发的"中"级只是迹象,半权处理
        if not v.get("detected") and lvl == "中":
            contribution = contribution // 2
        breakdown[sig] = contribution
        score += contribution
    score = max(-100, min(100, score))

    discharge = mainforce.get("discharge") or {}
    if discharge.get("detected") and discharge.get("level") == "高":
        label = "⚠️ 主力出货"
        msg = "放量滞涨+资金流出,疑似高位派发,警惕风险"
    elif discharge.get("detected") and discharge.get("level") == "中":
        label = "📉 主力偏空"
        msg = "放量滞涨有出货迹象,主力行为偏谨慎"
    elif score >= 60:
        label = "🚀 强主力介入"
        msg = "建仓/控盘/承接多信号共振,主力积极介入"
    elif score >= 30:
        label = "📈 主力偏多"
        msg = "主力行为偏积极,有承接或建仓迹象"
    elif score <= -60:
        label = "⚠️ 主力派发"
        msg = "出货信号强烈,主力可能在派发筹码"
    elif score <= -30:
        label = "📉 主力偏空"
        msg = "有出货迹象,主力行为偏谨慎"
    else:
        label = "➖ 主力观望"
        msg = "无明显主力行为,信号中性"

    return {
        "score": score,
        "label": label,
        "msg": msg,
        "breakdown": breakdown,
    }


# ── Self-test ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import json
    import random

    random.seed(11)
    base = 10.0
    bars: list[dict] = []
    for i in range(30):
        base *= 1 + random.uniform(-0.01, 0.01)
        bars.append({
            "date": f"2026-06-{i+1:02d}",
            "open": round(base * 0.99, 2), "high": round(base * 1.01, 2),
            "low": round(base * 0.98, 2), "close": round(base, 2),
            "volume": int(1e6 * (1 + random.uniform(-0.2, 0.2))),
        })

    # 场景1:放量滞涨 + 上影长 + 主力净流出 -> 应触发、等级高
    px = bars[-1]["close"]
    bars[-1].update({
        "open": round(px * 1.02, 2), "high": round(px * 1.05, 2),
        "low": round(px * 0.99, 2), "close": round(px * 1.001, 2),  # 涨0.1% 滞涨
        "volume": int(bars[-1]["volume"] * 2.5),                    # 量比≈2.5
    })
    cf = [{"date": b["date"], "main_net": -5e7 - i * 1e7} for i, b in enumerate(bars[-3:])]
    res = detect_discharge(bars, capital_flow=cf)
    print("场景1 放量滞涨+资金流出:", json.dumps(res, ensure_ascii=False, indent=2))
    assert res["detected"], "应触发出货"
    assert res["level"] == "高", "资金流出应升为高"

    # 场景2:正常放量上涨 -> 不应触发
    px2 = bars[-1]["close"]
    bars[-1].update({
        "open": round(px2, 2), "high": round(px2 * 1.04, 2),
        "low": round(px2 * 0.99, 2), "close": round(px2 * 1.035, 2),  # 涨3.5%
        "volume": int(bars[-1]["volume"] * 2.0),
    })
    res2 = detect_discharge(bars)
    print("场景2 正常放量上涨:", json.dumps(res2, ensure_ascii=False, indent=2))
    assert not res2["detected"], "正常上涨不应触发"

    # 场景3:无资金流(降级,main_net_recent 为 None)
    res3 = detect_discharge(bars, capital_flow=None)
    assert res3["metrics"]["main_net_recent"] is None
    print("场景3 无资金流降级 OK")

    # 场景4:放量滞涨但主力净流入 -> 触发但等级中(洗盘可能)
    bars[-1].update({
        "open": round(px2, 2), "high": round(px2 * 1.05, 2),
        "low": round(px2 * 0.99, 2), "close": round(px2 * 1.001, 2),
        "volume": int(bars[-1]["volume"] * 1.3),
    })
    cf_in = [{"date": b["date"], "main_net": 5e7 + i * 1e7} for i, b in enumerate(bars[-3:])]
    res4 = detect_discharge(bars, capital_flow=cf_in)
    print("场景4 放量滞涨+主力净流入:", json.dumps(res4, ensure_ascii=False, indent=2))
    assert res4["detected"], "量价形态应触发"
    assert res4["level"] == "中", "资金流入不应升为高"

    # 场景5:回调缩量+下影+主力净流入 -> 承接触发、等级高
    random.seed(22)
    base2 = 10.0
    sbars: list[dict] = []
    for i in range(31):
        if i % 3 != 1:  # 上涨日:量大
            base2 *= 1.006
            sbars.append({"date": f"2026-07-{i+1:02d}",
                          "open": round(base2 * 0.998, 2),
                          "high": round(base2 * 1.012, 2),
                          "low": round(base2 * 0.996, 2),
                          "close": round(base2, 2),
                          "volume": int(2e6)})
        else:  # 回调日:缩量+长下影
            base2 *= 0.985  # 跌1.5%
            sbars.append({"date": f"2026-07-{i+1:02d}",
                          "open": round(base2 * 1.003, 2),
                          "high": round(base2 * 1.004, 2),
                          "low": round(base2 * 0.965, 2),  # 长下影
                          "close": round(base2, 2),
                          "volume": int(7e5)})  # 缩量
    cf_sup = [{"date": b["date"], "main_net": 6e7} for b in sbars[-3:]]
    res5 = detect_support(sbars, capital_flow=cf_sup)
    print("场景5 回调缩量承接:", json.dumps(res5, ensure_ascii=False, indent=2))
    assert res5["detected"], "应触发承接"
    assert res5["level"] == "高", "资金流入应升为高"

    # 场景6:单边上涨无回调 -> 不应触发承接
    random.seed(33)
    base3 = 10.0
    ubars: list[dict] = []
    for i in range(31):
        base3 *= 1.01
        ubars.append({"date": f"2026-08-{i+1:02d}",
                      "open": round(base3 * 0.999, 2),
                      "high": round(base3 * 1.005, 2),
                      "low": round(base3 * 0.998, 2),
                      "close": round(base3, 2),
                      "volume": int(1e6)})
    res6 = detect_support(ubars)
    print("场景6 单边上涨:", json.dumps(res6, ensure_ascii=False, indent=2))
    assert not res6["detected"], "单边上涨不应触发承接"

    # 场景7:低位横盘缩量+主力净流入 -> 建仓触发、等级高
    random.seed(44)
    base4 = 10.0
    abars: list[dict] = []
    # 前 45 日拉升到高点(放量)
    for i in range(45):
        base4 *= 1.008
        abars.append({"date": f"2026-09-{i+1:02d}",
                      "open": round(base4 * 0.999, 2), "high": round(base4 * 1.005, 2),
                      "low": round(base4 * 0.998, 2), "close": round(base4, 2),
                      "volume": int(3e6)})
    peak = base4
    # 后 20 日回落 20% + 横盘 + 缩量
    base4 = peak * 0.80
    for i in range(20):
        delta = [0.002, -0.001, 0.001, -0.002][i % 4]  # 小幅横盘
        base4 *= (1 + delta)
        abars.append({"date": f"2026-10-{i+1:02d}",
                      "open": round(base4 * 1.001, 2), "high": round(base4 * 1.004, 2),
                      "low": round(base4 * 0.996, 2), "close": round(base4, 2),
                      "volume": int(8e5)})  # 缩量
    cf_acc = [{"date": b["date"], "main_net": 4e7} for b in abars[-3:]]
    res7 = detect_accumulation(abars, capital_flow=cf_acc)
    print("场景7 低位建仓:", json.dumps(res7, ensure_ascii=False, indent=2))
    assert res7["detected"], "应触发建仓"
    assert res7["level"] == "高", "资金流入应升为高"

    # 场景8:缩量上涨+低换手+趋势向上 -> 控盘触发、等级高
    random.seed(55)
    base5 = 10.0
    cbars: list[dict] = []
    # 前 20 日放量建底
    for i in range(20):
        base5 *= 1.001
        cbars.append({"date": f"2026-11-{i+1:02d}",
                      "open": round(base5 * 0.999, 2), "high": round(base5 * 1.003, 2),
                      "low": round(base5 * 0.998, 2), "close": round(base5, 2),
                      "volume": int(2e6), "turnover_rate": 2.0})
    # 后 10 日缩量上涨(量价背离)+ 低换手
    for i in range(10):
        base5 *= 1.005  # 涨约0.5%/日
        cbars.append({"date": f"2026-12-{i+1:02d}",
                      "open": round(base5 * 0.999, 2), "high": round(base5 * 1.006, 2),
                      "low": round(base5 * 0.998, 2), "close": round(base5, 2),
                      "volume": int(8e5), "turnover_rate": 1.5})  # 缩量+低换手
    res8 = detect_control(cbars)
    print("场景8 缩量上涨控盘:", json.dumps(res8, ensure_ascii=False, indent=2))
    assert res8["detected"], "应触发控盘"
    assert res8["level"] == "高", "趋势向上应升为高"

    print("OK")
