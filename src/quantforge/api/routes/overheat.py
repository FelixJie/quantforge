"""超涨下跌 -- 超跌反弹的镜像:板块×个股 双层涨幅榜。

回答两个问题:
  1. 哪些板块本轮涨得最多?(板块本轮涨幅 / 超涨股占比)
  2. 涨多的票里,哪些已经出现回落迹象?(距波高回调值 / 当日·5日转跌)

波段口径(超跌反弹的镜像,「回调记档制」,用户定义):
  - 个股(阈值 5%):上涨中自高点回落即进入「回调期」——本轮上涨波随即封存
    记档(波低日期→波高日期 + 涨幅,不再随行情变化),另算回调值
    (现价/波高 - 1);回调期间出现一次自回调低点反弹超过 5% 的上涨,
    才视为回调结束,新一波上涨从回调低点重新起算。回调失败创新高 =
    回原波低的上涨中(波低不变);跌破波低 = 整波结束,从新低起算(涨幅归零)。
  - 板块(阈值 3%):市值加权合成序列(与超跌模块同一构造)跑镜像状态机,
    自回调低点反弹超过 3% 才算回调结束。
  - g_leg     本轮涨幅:上涨中 = 波低→现价;回调中 = 波低→波高(封存,不变)。
  - days_leg  距波低交易日数(上涨中算到现价,回调中算到波高=本轮上涨时长)。
  - off_high  回调值:现价/本轮波高 - 1(上涨中恒 ≈0)。
  - gain_left 回调后距波低:现价/本轮波低 - 1(上涨中=g_leg;回调中=还剩多少涨幅,
              用户 11-24 加:回调后还+多少,超跌 dd_left 的镜像)。
  - g120      现价/120日窗口最低收盘 - 1(对照列;与 g_leg 差距大 =
              本轮不是从窗口最低处涨起来的)。
  - ret5/ret20 近5/20日涨跌幅
  - state     创新高(上涨中) / 回调中(回落<15%) / 已回落(回落≥15%)
  - K线断档 >10 天重置波段状态(缺数据窗口的波段关系不可知)。

Endpoints:
  GET /api/overheat?kind=sw|industry|concept&threshold=25  -> 板块超涨榜 + 全市场榜 + 涨幅分布

板块源与超跌模块一致:sw=申万一级行业 / industry=同花顺行业 / concept=同花顺概念
(sector_warmer 预热);合成序列构造复用 oversold._composite_series。
"""

from __future__ import annotations

import asyncio
import datetime as _dt

import numpy as np
import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from loguru import logger

from quantforge.data.storage import db_cache
from quantforge.api.routes.sector import _safe_float
from quantforge.api.routes.sector_leaders import _unit_multiplier
from quantforge.api.routes.oversold import (
    _load_kline_df,
    _quotes_sync,
    _composite_series,
    _GAP_RESET_DAYS,
)

router = APIRouter(prefix="/overheat", tags=["overheat"])

_TTL_RESULT = 20 * 60          # 整榜缓存 20 分钟
_KLINE_LOOKBACK_DAYS = 250    # 自然日,覆盖 120 交易日窗口
_MIN_STOCKS = 5
_TOP_STOCKS_PER_BOARD = 20
_MARKET_TOP = 100
_STOCK_PULLBACK_END_PCT = 5.0  # 个股:回调期间自回调低点反弹超过此数 = 回调结束(用户定)
_BOARD_PULLBACK_END_PCT = 3.0  # 板块合成序列:同上,阈值 3%(用户定)

# kind(对外) -> sector_constituents.kind(DB)。与超跌模块一致(同花顺行业/概念)。
_KIND_MAP = {
    "sw":       "sw_industry",
    "industry": "ths_industry",
    "concept":  "concept",
}
_KIND_LABEL = {"sw": "申万一级", "industry": "同花顺行业", "concept": "同花顺概念"}

# 涨幅分布直方图分桶(%),超涨侧分桶细、负值区粗(超跌模块 _DD_BINS 的镜像)
_G_BINS = [-100, 0, 5, 10, 15, 20, 25, 30, 35, 40, 50, 1000]
_G_BIN_LABELS = ["≤0", "0~5", "5~10", "10~15", "15~20", "20~25",
                 "25~30", "30~35", "35~40", "40~50", "≥50"]

_STATE_LABEL = {
    "new_high": "创新高",
    "pulling":  "回调中",
    "pulled":   "已回落",
}


# ── 上涨波段状态机(超跌反弹 _scan_wave 的镜像) ─────────────────────────────────

def _scan_wave_up(dates: list[str], closes: np.ndarray, thr_pct: float) -> dict:
    """上涨波段状态机:追踪「本轮涨幅」的波低/波高与回调期。

    rising(上涨中):创新低下移波低(跌段重锚) / 创新高推进运行高点 /
      自波高回落 → 回调期。
    pullback(回调期):本轮上涨波封存(low/high 冻结);回调新低下移 plow;
      跌破波低 → 整波结束,从新低重新起算(涨幅归零);创新高(超过封存波高)
      → 回调失败,回原波低的上涨中;自回调低点反弹超 thr_pct% → 回调结束,
      新一波上涨从回调低点起算。
    断档 > _GAP_RESET_DAYS(数据缺窗)→ 状态重置,从该根重新起算。

    返回 {status, low_i, low_v, high_i, high_v, plow_i, plow_v}。"""
    n = len(closes)
    st = {"status": "rising", "low_i": 0, "low_v": float(closes[0]),
          "high_i": 0, "high_v": float(closes[0]), "plow_i": 0, "plow_v": float(closes[0])}
    thr = 1.0 + thr_pct / 100.0
    for i in range(1, n):
        p = float(closes[i])
        try:
            gap = (_dt.date.fromisoformat(dates[i]) - _dt.date.fromisoformat(dates[i - 1])).days
        except (ValueError, TypeError):
            gap = 0
        if gap > _GAP_RESET_DAYS:                 # 数据缺窗:波段关系不可知,重置
            st.update(status="rising", low_i=i, low_v=p, high_i=i, high_v=p, plow_i=i, plow_v=p)
            continue
        if st["status"] == "rising":
            if p < st["low_v"]:                   # 创新低:波低下移,运行高点重锚(跌段)
                st.update(low_i=i, low_v=p, high_i=i, high_v=p)
            elif p > st["high_v"]:                # 创新高:运行高点推进(涨段延续)
                st.update(high_i=i, high_v=p)
            elif p < st["high_v"]:                # 自波高回落:回调期开始,上涨波封存
                st.update(status="pullback", plow_i=i, plow_v=p)
        else:                                     # pullback:low/high 冻结
            if p < st["plow_v"]:                  # 回调新低
                st.update(plow_i=i, plow_v=p)
                if p < st["low_v"]:               # 跌破波低:整波结束,从新低重新起算
                    st.update(status="rising", low_i=i, low_v=p, high_i=i, high_v=p)
            elif p > st["high_v"]:                # 回调失败创新高:回原波低的上涨中
                st.update(status="rising", high_i=i, high_v=p)
            elif p > st["plow_v"] * thr:          # 回调期间反弹超阈值:回调结束
                st.update(status="rising", low_i=st["plow_i"], low_v=st["plow_v"],
                          high_i=i, high_v=p)
    return st


# ── 个股涨幅指标 ────────────────────────────────────────────────────────────────

def _g_metrics_sync(codes: list[str], quotes: dict[str, dict], df: pd.DataFrame) -> dict[str, dict]:
    """近 120 交易日的涨幅指标:g_leg/days_leg/g120/off_high/gain_left/ret5/ret20/amt5 + 波段记档。

    现价优先实时 quote(个股盘中随价更新,断档 >10 天的陈旧股不并入)。"""
    if not codes or df.empty:
        return {}
    df = df[df["code"].isin(codes)]
    if df.empty:
        return {}

    # 每股自最新往前数的序号:0=最新K线
    df["rev_idx"] = df.groupby("code").cumcount(ascending=False)
    n_full = df.groupby("code")["close"].size()
    last_close = df.groupby("code")["close"].last()
    last_date = df.groupby("code")["date"].max()

    # volume 单位归一(手/股混灌,复用 sector_leaders 的双锚判定)
    vol_med5 = df[df["rev_idx"] <= 4].groupby("code")["volume"].median()
    mult = {str(c): _unit_multiplier(quotes.get(str(c)),
                                     float(vol_med5.get(c))
                                     if vol_med5.get(c) is not None else None)
            for c in last_close.index}
    df["amount"] = df["close"] * df["volume"] * df["code"].map(lambda c: mult.get(str(c), 100.0))
    amt5 = df[df["rev_idx"] <= 4].groupby("code")["amount"].mean().where(n_full >= 5)

    # 120 日窗口:最高/最低收盘(对照口径)
    w = df[df["rev_idx"] < 120]
    g = w.groupby("code")["close"]
    n120 = g.size()
    high120 = g.max()
    low120 = g.min()

    # 近 5/20 日涨跌幅
    c5 = df[df["rev_idx"] == 5].set_index("code")["close"]
    c20 = df[df["rev_idx"] == 20].set_index("code")["close"]
    ret5 = ((last_close / c5 - 1.0) * 100).where(n_full >= 6)
    ret20 = ((last_close / c20 - 1.0) * 100).where(n_full >= 21)

    # 波段扫描:逐股跑上涨状态机。实时价并入为最后一根(仅当距最新K线 ≤10 天)。
    today_iso = _dt.date.today().isoformat()
    leg_res: dict[str, tuple[dict, list[str], int]] = {}
    for code_g, gdf in w.groupby("code", sort=True):
        code_s = str(code_g)
        dates = [str(d) for d in gdf["date"].tolist()]
        arr = gdf["close"].to_numpy(dtype=float)
        qg = quotes.get(code_s) or {}
        p_live = _safe_float(qg.get("price"))
        if p_live and arr[-1]:
            try:
                fresh = (_dt.date.fromisoformat(today_iso)
                         - _dt.date.fromisoformat(dates[-1])).days <= _GAP_RESET_DAYS
            except ValueError:
                fresh = False
            if fresh and abs(p_live - arr[-1]) / arr[-1] > 0.002:
                arr = np.append(arr, p_live)
                dates = dates + [today_iso]
        leg_res[code_s] = (_scan_wave_up(dates, arr, _STOCK_PULLBACK_END_PCT), dates, len(arr))

    out: dict[str, dict] = {}
    # 陈旧判定锚:相对全市场最新K线日期(不用本地时钟)
    market_latest = str(df["date"].max())
    try:
        _ml = _dt.date.fromisoformat(market_latest)
    except ValueError:
        _ml = None
    for code in last_close.index:
        code = str(code)
        q = quotes.get(code) or {}
        price = _safe_float(q.get("price")) or float(last_close[code])
        if code not in n120.index or int(n120[code]) < 60:
            continue
        low120v = float(low120[code])
        # K线陈旧时现价并入窗口低点:g120 恒 ≥0(「距窗口最低」语义正确,保守下界)
        if price < low120v:
            low120v = price
        g120 = (price / low120v - 1.0) * 100.0
        # 波段记档(全部显式 float,防 np.float64 毒化缓存)
        st, dates, n_arr = leg_res[code]
        if st["status"] == "pullback":
            g_leg = (st["high_v"] / st["low_v"] - 1.0) * 100.0      # 封存:波低→波高
            days_leg = st["high_i"] - st["low_i"]
            pullback_days = n_arr - 1 - st["high_i"]
        else:
            g_leg = (price / st["low_v"] - 1.0) * 100.0             # 上涨中:波低→现价
            days_leg = n_arr - 1 - st["low_i"]
            pullback_days = 0
        off_high = (price / st["high_v"] - 1.0) * 100.0             # 回调值(上涨中恒≈0)
        gain_left = (price / st["low_v"] - 1.0) * 100.0             # 回调后距波低(上涨中=g_leg)
        chg = _safe_float(q.get("change_pct"))
        r5 = round(float(ret5[code]), 2) if code in ret5.index and pd.notna(ret5[code]) else None
        r20 = round(float(ret20[code]), 2) if code in ret20.index and pd.notna(ret20[code]) else None
        amt = round(float(amt5[code]), 2) if code in amt5.index and pd.notna(amt5[code]) else None
        stale = False
        try:
            lag_days = (_ml - _dt.date.fromisoformat(str(last_date[code]))).days if _ml else 0
            stale = lag_days > 7
        except (ValueError, TypeError):
            pass
        if stale:
            r5 = r20 = amt = None
        # 状态:上涨中=创新高;回调期按回落幅度分 回调中/已回落
        if st["status"] == "rising":
            state = "new_high"
        elif off_high <= -15.0:
            state = "pulled"
        else:
            state = "pulling"
        out[code] = {
            "price": round(price, 3),
            "g_leg": round(g_leg, 2),
            "days_leg": int(days_leg),
            "g120": round(g120, 2),
            "off_high": round(off_high, 2),
            "gain_left": round(gain_left, 2),
            "pullback_days": int(pullback_days),
            "wave_low_date": dates[st["low_i"]],
            "wave_high_date": dates[st["high_i"]],
            "ret5": r5,
            "ret20": r20,
            "amt5": amt,
            "state": state,
            "stale": stale,
        }
    return out


def _board_wave_up(df: pd.DataFrame, codes: list[str], quotes: dict[str, dict]) -> dict | None:
    """板块合成序列(市值加权)+ 上涨波段状态机(3% 切回调)。"""
    ser = _composite_series(df, codes, quotes)
    if not ser:
        return None
    dates, levels, base = ser
    st = _scan_wave_up(dates, np.asarray(levels, dtype=float), _BOARD_PULLBACK_END_PCT)
    last = float(levels[-1])
    if st["status"] == "pullback":
        gain = (st["high_v"] / st["low_v"] - 1.0) * 100.0        # 封存:波低→波高
        pullback_pct = (last / st["high_v"] - 1.0) * 100.0
    else:
        gain = (last / st["low_v"] - 1.0) * 100.0                # 上涨中:波低→现价
        pullback_pct = (last / st["high_v"] - 1.0) * 100.0       # ≈0
    gain_left = (last / st["low_v"] - 1.0) * 100.0               # 回调后距波低(上涨中=gain)
    return {
        "status": st["status"],
        "gain": round(float(gain), 2),
        "pullback_pct": round(float(pullback_pct), 2),
        "gain_left": round(float(gain_left), 2),
        "low_date": dates[st["low_i"]],
        "high_date": dates[st["high_i"]],
        "base_date": base,
    }


# ── 主计算 ─────────────────────────────────────────────────────────────────────

def _compute_sync(kind: str, threshold: float) -> dict:
    """主计算:板块归属 + 实时快照 + 日K涨幅 -> 板块超涨榜 + 全市场榜。纯同步(线程池跑)。"""
    db_kind = _KIND_MAP[kind]

    # 1) 板块归属:一次 SQL 拿全部成分
    try:
        rows = db_cache._conn().execute(
            "SELECT board, code, name FROM sector_constituents WHERE kind=?",
            (db_kind,),
        ).fetchall()
    except Exception as e:
        logger.warning(f"overheat constituents load failed: {e}")
        rows = []
    if not rows:
        return {"kind": kind, "kind_label": _KIND_LABEL.get(kind, kind),
                "threshold": threshold, "count": 0, "boards": [],
                "reason": "板块成分股数据未就绪(预热器尚未灌库)"}

    board_of: dict[str, str] = {}
    name_of: dict[str, str] = {}
    groups: dict[str, list[str]] = {}
    for r in rows:
        board = (r["board"] or "").strip()
        code = str(r["code"] or "").strip().zfill(6)
        if not board or not code:
            continue
        groups.setdefault(board, []).append(code)
        if code not in board_of:
            board_of[code] = board
            name_of[code] = (r["name"] or "").strip()

    all_codes = list(board_of.keys())
    quotes = _quotes_sync(all_codes)
    df = _load_kline_df(all_codes)
    metrics = _g_metrics_sync(all_codes, quotes, df)

    # 2) 逐板块聚合
    out_boards: list[dict] = []
    all_stocks: list[dict] = []
    for board, codes in groups.items():
        stocks: list[dict] = []
        for code in codes:
            m = metrics.get(code)
            if not m:
                continue
            q = quotes.get(code) or {}
            name = (q.get("name") or name_of.get(code) or "").strip()
            if not name or "ST" in name.upper() or "退" in name:
                continue
            if code[0] in "489":          # 北交所/B股/老三板
                continue
            stocks.append({
                "code": code,
                "name": name,
                "board": board,
                "price": m["price"],
                "change_pct": _safe_float(q.get("change_pct")),
                **m,
            })
        if len(stocks) < _MIN_STOCKS:
            continue

        gains = [s["g_leg"] for s in stocks]
        chgs = [s["change_pct"] for s in stocks if s["change_pct"] is not None]
        r5s = [s["ret5"] for s in stocks if s["ret5"] is not None]
        overup = [s for s in stocks if s["g_leg"] >= threshold]
        deep = [s for s in overup if s["g_leg"] >= threshold + 10]

        # 板块展开列表:本轮涨幅最猛15 ∪ 全部超涨股,按涨幅降序(涨最猛在前),封顶
        pick_map: dict[str, dict] = {s["code"]: s for s in sorted(stocks, key=lambda x: -x["g_leg"])[:15]}
        for s in overup:
            pick_map[s["code"]] = s
        picks = sorted(pick_map.values(), key=lambda x: -x["g_leg"])[:_TOP_STOCKS_PER_BOARD]
        for s in picks:
            s["is_overup"] = s["g_leg"] >= threshold

        out_boards.append({
            "name": board,
            "stock_count": len(stocks),
            "wave": _board_wave_up(df, [s["code"] for s in stocks], quotes),
            "g_med": round(float(np.median(gains)), 2),
            "g_avg": round(float(np.mean(gains)), 2),
            "overup_count": len(overup),
            "overup_ratio": round(len(overup) / len(stocks), 3) if stocks else 0.0,
            "deep_count": len(deep),
            "change_pct": round(sum(chgs) / len(chgs), 2) if chgs else None,
            "ret5": round(sum(r5s) / len(r5s), 2) if r5s else None,
            "pullback_ratio": round(sum(1 for c in chgs if c < 0) / len(chgs), 3) if chgs else None,
            "amount": round(sum(s["amt5"] or 0 for s in stocks), 2),
            "top_stocks": [{"code": s["code"], "name": s["name"], "g_leg": s["g_leg"],
                            "state": s["state"]}
                           for s in picks[:5]],
            "stocks": picks,
        })
        all_stocks.extend(stocks)

    # 板块排序:本轮涨幅(合成序列)最猛在前,无 wave 的退回中位涨幅
    def _wave_key(b: dict) -> float:
        wv = b.get("wave")
        return -float(wv["gain"]) if wv else -float(b["g_med"])

    out_boards.sort(key=_wave_key)                      # 涨幅最猛在前
    out_boards.sort(key=lambda b: b["overup_count"] == 0)    # 无超涨股的板块垫底

    # 3) 全市场超涨榜 + 涨幅分布直方图(一股多板只在全市场口径计一次)
    market_sorted = sorted(all_stocks, key=lambda x: -x["g_leg"])
    seen: set[str] = set()
    market_stocks: list[dict] = []
    gains_unique: list[float] = []
    for s in market_sorted:
        if s["code"] in seen:
            continue
        seen.add(s["code"])
        gains_unique.append(s["g_leg"])
        if len(market_stocks) < _MARKET_TOP:
            market_stocks.append({**s, "is_overup": s["g_leg"] >= threshold})
    hist, _ = np.histogram(gains_unique, bins=_G_BINS)
    histogram = [{"label": l, "count": int(c)} for l, c in zip(_G_BIN_LABELS, hist)]

    overup_total = sum(1 for x in gains_unique if x >= threshold)
    return {
        "kind": kind,
        "kind_label": _KIND_LABEL.get(kind, kind),
        "threshold": threshold,
        "count": len(out_boards),
        "stock_count": len(gains_unique),
        "overup_count": overup_total,
        "overup_ratio": round(overup_total / len(gains_unique), 3) if gains_unique else 0.0,
        "market_g_med": round(float(np.median(gains_unique)), 2) if gains_unique else None,
        "histogram": histogram,
        "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "boards": out_boards,
        "market_stocks": market_stocks,
    }


# ── 端点 ───────────────────────────────────────────────────────────────────────

@router.get("")
async def get_overheat(
    kind: str = Query("sw", enum=list(_KIND_MAP),
                      description="sw=申万一级 / industry=同花顺行业 / concept=同花顺概念"),
    threshold: float = Query(25, ge=15, le=50, description="超涨判定阈值(本轮涨幅%)+"),
    refresh: bool = Query(False, description="强制重算(忽略缓存)"),
):
    """板块超涨榜 + 全市场超涨股榜:本轮涨幅排板块/个股,附回落记档。

    结果缓存 20 分钟;板块展开列表随主榜一并返回(超涨股 ∪ 涨幅前15,前端零请求展开)。"""
    ck = f"overheat:v2:{kind}:{threshold:g}"
    if not refresh:
        cached = db_cache.get(ck, _TTL_RESULT)
        if cached:
            return cached
    try:
        result = await asyncio.to_thread(_compute_sync, kind, threshold)
    except Exception as e:
        logger.warning(f"overheat compute failed ({kind}): {e}")
        raise HTTPException(status_code=503, detail=f"超涨榜计算失败: {e}")
    if result.get("stock_count"):
        db_cache.set(ck, result, _TTL_RESULT, category="sector")
    return result
