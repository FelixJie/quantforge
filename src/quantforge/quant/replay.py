"""策略复盘引擎:历史每个交易日重现流水线选股,用其后真实K线结算。

与 ``backtest.py`` 的代理回测(用户挑标的+momentum/trend子集+买卖规则模拟)不同,
复盘回答的是「**这条流水线**在过去每个交易日会选什么、后来怎么样」:

  对每个回放日 D(无前视):
    1. 截面重构  -- stock_quote 快照(最新)的基本面按 close_D/close_now 线性缩放
       还原历史 PE/PB/市值(EPS/BPS/股本短期静态),行情取 stock_kline 当日真值,
       换手率用 成交额/总市值 单调代理(z-score 等价)。
    2. 选股骨干  -- run_screener(画像, universe=历史截面)。
    3. 精算      -- collect_momentum/collect_trend(as_of=D,K线截断防未来)。
    4. 融合+风控 -- fuse + pipeline._regime_topn(与生产同一套)。
    5. 前向结算  -- 复刻 tracker 口径:逐根先止损(low<=stop 按 stop 定格)再止盈
       (high>=target 按 target 定格),未触发按窗口末收盘(open)。

另结算「线上实盘」序列:直接取当日 ``quant:{date}:candidates`` 缓存(生产 7 源
真实产出,含 darkflow/AI 等不可回放源)做同样前向结算,作最真实参照。

设计约束:全程**不做模块级 monkeypatch**(生产 API 并发下会污染其它请求),
通过 ``run_screener(universe=...)`` 与 ``as_of=`` 参数注入历史视图;模块级
``asyncio.Lock`` 串行化复盘(重计算,避免叠加)。
"""

from __future__ import annotations

import asyncio
import datetime as _dt
from typing import Any, Callable

import pandas as pd
from loguru import logger

_BENCH_CODE = "SH000300"
# 复盘窗口上限(自然日):单日回放 ~1-3s,防止误传超大区间把 worker 跑挂
_MAX_DAYS = 60
# 截面前置余量(自然日):保证每个回放日都能取到前一交易日收盘
_LOOKBACK_PAD = 14


# ──────────────────────────── 历史截面构造 ────────────────────────────

def load_snapshot() -> pd.DataFrame:
    """最新快照(名称/PE/PB/市值/现价),作基本面静态基准。"""
    from quantforge.data.storage import db_cache
    rows: list[dict] = []
    page = 1
    while True:
        chunk, total = db_cache.quote_query(page=page, page_size=500)
        if not chunk:
            break
        rows.extend(chunk)
        if len(rows) >= total:
            break
        page += 1
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    for col in ("pe", "pb", "market_cap", "price"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df[df["price"].notna() & (df["price"] > 0)]
    return df.set_index("code")


def load_bars(start: str, end: str) -> dict[str, list[dict]]:
    """全市场日K按 code 聚合(date 升序)。直接走 SQL,K线表本就全市场覆盖。"""
    import sqlite3

    from quantforge.data.storage import db_cache as _dbc
    con = sqlite3.connect(_dbc._DB_PATH)
    try:
        rows = con.execute(
            "SELECT code, date, open, high, low, close, volume "
            "FROM stock_kline WHERE period='day' AND date>=? AND date<=? ORDER BY code, date",
            (start, end)).fetchall()
    finally:
        con.close()
    out: dict[str, list[dict]] = {}
    for code, date, o, h, l, c, v in rows:
        if c is None or h is None or l is None:
            continue
        out.setdefault(code, []).append(
            {"date": date, "open": o, "high": h, "low": l, "close": c, "volume": v or 0.0})
    return out


def build_cross_section(day: str, bars: dict[str, list[dict]],
                        snap: pd.DataFrame) -> pd.DataFrame:
    """D 日收盘截面:行情当日真值,基本面按 close_D/close_now 线性缩放。"""
    rows = []
    for code, bl in bars.items():
        d_idx = next((i for i, b in enumerate(bl) if b["date"] == day), None)
        if d_idx is None or d_idx == 0:
            continue
        if code not in snap.index:
            continue
        b, prev_close = bl[d_idx], bl[d_idx - 1]["close"]
        s = snap.loc[code]
        close_now = float(s["price"] or 0)
        if not prev_close or close_now <= 0:
            continue
        scale = b["close"] / close_now
        chg = (b["close"] - prev_close) / prev_close * 100
        mcap = float(s["market_cap"] or 0) * scale
        pe = float(s["pe"]) if pd.notna(s["pe"]) else None
        pe = pe * scale if pe is not None else None
        pb = float(s["pb"]) if pd.notna(s["pb"]) else None
        pb = pb * scale if pb is not None else None
        rows.append({
            "code": code, "name": s.get("name", ""), "price": b["close"],
            "change_pct": chg, "high": b["high"], "low": b["low"], "open": b["open"],
            "volume": b["volume"], "pe": pe, "pb": pb,
            # 换手率代理:成交额/总市值(%),与真实换手率同向单调,z-score 等价
            "turnover_rate": (b["volume"] * b["close"] / mcap * 100) if mcap > 0 else None,
            "market_cap": mcap,
        })
    return pd.DataFrame(rows)


# ──────────────────────────── 前向结算(复刻 tracker 口径) ────────────────────────────

def settle_pick(buy: float, stop: float, target: float, fwd: list[dict]) -> tuple[str, float, str | None]:
    """逐根先止损(low<=stop,按 stop 价定格)再止盈(high>=target,按 target 价定格)。

    未触发按末根收盘(open)。返回 (outcome, 收益%, 触发日)。
    """
    for b in fwd:
        if b["low"] is not None and b["low"] <= stop:
            return "hit_stop", (stop - buy) / buy * 100, b["date"]
        if b["high"] is not None and b["high"] >= target:
            return "hit_target", (target - buy) / buy * 100, b["date"]
    if not fwd:
        return "no_forward", 0.0, None
    last = fwd[-1]
    return "open", (last["close"] - buy) / buy * 100, None


# ──────────────────────────── 单日回放 ────────────────────────────

async def _replay_one_profile(day: str, cross: pd.DataFrame, bars: dict[str, list[dict]],
                              bench_hist: list[dict] | None, make_cfg, top_n: int) -> list[dict]:
    """一个画像在 D 日的完整链路:骨干 -> 精算 -> 融合 -> 风控。返回 ranked。"""
    from quantforge.screener.engine import run_screener
    from quantforge.quant.signals import collect_momentum, collect_trend
    from quantforge.quant.fusion import fuse, DEFAULT_WEIGHTS
    from quantforge.quant.pipeline import _regime_topn

    res = await run_screener(make_cfg(), universe=cross)
    cands = [dict(c) for c in (res.get("stocks") or [])]

    momo = await collect_momentum(cands, bench_hist, as_of=day)
    trend = await collect_trend(cands, bench_hist, day, as_of=day)
    ranked = fuse({"screener": cands, "momentum": momo, "trend": trend},
                  DEFAULT_WEIGHTS, top_n=top_n)
    ranked, _ = _regime_topn(ranked)
    return ranked


def _settle_ranked(ranked: list[dict], day: str, bars: dict[str, list[dict]]) -> list[dict]:
    """对 ranked(带 levels)逐单前向结算。"""
    out = []
    for r in ranked:
        lv = r.get("levels") or {}
        buy, stop, target = lv.get("buy"), lv.get("stop"), lv.get("target")
        if not (buy and stop and target):
            continue
        buyf, stopf, targetf = float(buy), float(stop), float(target)
        fwd = [b for b in bars.get(r["code"], []) if b["date"] > day]
        outcome, ret, trig = settle_pick(buyf, stopf, targetf, fwd)
        out.append({
            "day": day, "code": r["code"], "name": r.get("name") or "",
            "buy": round(buyf, 2), "stop": round(stopf, 2), "target": round(targetf, 2),
            "outcome": outcome, "ret": round(ret, 2), "trigger": trig,
            "ret_hold": round((fwd[-1]["close"] - buyf) / buyf * 100, 2) if fwd else 0.0,
            "mfe": round((max(b["high"] for b in fwd) - buyf) / buyf * 100, 2) if fwd else 0.0,
            "n_fwd": len(fwd),
            "votes": r.get("votes"), "sources": r.get("sources"),
        })
    return out


# ──────────────────────────── 主入口 ────────────────────────────

_replay_lock = asyncio.Lock()


def _profile_summary(picks: list[dict]) -> dict:
    """汇总一个画像的全部结算单。"""
    fwd = [p for p in picks if p["n_fwd"] > 0]
    tgt = [p for p in fwd if p["outcome"] == "hit_target"]
    stp = [p for p in fwd if p["outcome"] == "hit_stop"]
    opn = [p for p in fwd if p["outcome"] == "open"]
    realized = tgt + stp
    n_settle = len(tgt) + len(stp)
    return {
        "n_picks": len(picks),
        "n_forward": len(fwd),
        "n_target": len(tgt), "n_stop": len(stp), "n_open": len(opn),
        "win_rate": round(len(tgt) / n_settle * 100, 1) if n_settle else None,
        "avg_realized": round(sum(p["ret"] for p in realized) / len(realized), 2) if realized else None,
        "avg_hold": round(sum(p["ret_hold"] for p in fwd) / len(fwd), 2) if fwd else None,
        # 策略混合口径:了结单按锁定收益、open 按末收盘(与生产 window_return 可比)
        "avg_mix": round((sum(p["ret"] for p in realized)
                          + sum(p["ret_hold"] for p in opn)) / len(fwd), 2) if fwd else None,
        "avg_mfe": round(sum(p["mfe"] for p in fwd) / len(fwd), 2) if fwd else None,
    }


def _daily_cohorts(picks: list[dict]) -> list[dict]:
    """按选股日分组的 cohort 收益(等权)。"""
    by_day: dict[str, list[dict]] = {}
    for p in picks:
        if p["n_fwd"] > 0:
            by_day.setdefault(p["day"], []).append(p)
    out = []
    for day, ps in sorted(by_day.items()):
        # 每单按各自口径:了结取锁定,open 取末收盘
        mix = sum(p["ret"] if p["outcome"] in ("hit_target", "hit_stop") else p["ret_hold"]
                  for p in ps) / len(ps)
        out.append({
            "day": day, "n": len(ps),
            "avg_mix": round(mix, 2),
            "avg_hold": round(sum(p["ret_hold"] for p in ps) / len(ps), 2),
            "n_target": sum(1 for p in ps if p["outcome"] == "hit_target"),
            "n_stop": sum(1 for p in ps if p["outcome"] == "hit_stop"),
        })
    return out


async def run_replay(start: str, end: str, top_n: int = 20,
                     compare: bool = True,
                     on_progress: Callable[[int, int], None] | None = None) -> dict[str, Any]:
    """复盘区间:每个交易日重现选股并前向结算。

    Args:
        start/end: YYYY-MM-DD(含)。区间内无K线的日子自动跳过。
        top_n: 每日候选数(与生产 QF_QUANT_TOPN 对齐)。
        compare: 是否额外回放旧画像(默认价值画像)作对照。
        on_progress: (done_days, total_days) 进度回调。

    Returns: ``{start, end, days, benchmark, profiles: {名: {summary, daily, picks}}}``
    """
    from quantforge.screener.engine import ScreenerConfig
    from quantforge.quant.signals import (
        _SCREENER_PROFILE, _SCREENER_MIN_AMPLITUDE, _SCREENER_MIN_MCAP_YI,
        _SCREENER_MIN_PE)
    from quantforge.quant.pipeline import _candidates_key
    from quantforge.data.storage import db_cache

    async with _replay_lock:
        # K线窗口:前推余量拿 prev_close + 截面日
        win_start = (_dt.date.fromisoformat(start) - _dt.timedelta(days=_LOOKBACK_PAD)).isoformat()
        bars = load_bars(win_start, end)
        if not bars:
            return {"start": start, "end": end, "days": [], "profiles": {},
                    "error": "K线库无该区间数据(需先积累本地 stock_kline)"}
        days = sorted({b["date"] for bl in bars.values() for b in bl if start <= b["date"] <= end})
        if not days:
            return {"start": start, "end": end, "days": [], "profiles": {},
                    "error": "区间内无交易日"}

        snap = load_snapshot()
        bench_all = bars.get(_BENCH_CODE, [])

        profiles_cfg: dict[str, Any] = {
            "当前画像": lambda: ScreenerConfig(
                top_n=50, factor_weights=_SCREENER_PROFILE,
                min_amplitude_pct=_SCREENER_MIN_AMPLITUDE,
                min_market_cap=_SCREENER_MIN_MCAP_YI,
                min_pe=_SCREENER_MIN_PE, exclude_special=True),
        }
        if compare:
            profiles_cfg["旧画像(价值)"] = lambda: ScreenerConfig(top_n=50)

        results: dict[str, list[dict]] = {k: [] for k in profiles_cfg}
        results["线上实盘"] = []  # 当日生产缓存(7源真实产出)

        for i, day in enumerate(days):
            cross = build_cross_section(day, bars, snap)
            if cross.empty:
                logger.warning(f"replay: {day} empty cross-section, skip")
                continue
            bench_hist = [b for b in bench_all if b["date"] <= day] or None
            for pname, mk in profiles_cfg.items():
                try:
                    ranked = await _replay_one_profile(day, cross, bars, bench_hist, mk, top_n)
                    results[pname].extend(_settle_ranked(ranked, day, bars))
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"replay: {pname} {day} failed: {exc}")
            # 线上实盘:当日缓存候选直接结算
            try:
                cached = db_cache.get(_candidates_key(day), 30 * 86400)
                if cached:
                    results["线上实盘"].extend(_settle_ranked(cached, day, bars))
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"replay: live {day} cache miss: {exc}")
            if on_progress:
                on_progress(i + 1, len(days))

        # 基准累计(自区间首日起)
        base = next((b["close"] for b in bench_all if b["date"] >= days[0]), None)
        benchmark = {
            "dates": [b["date"] for b in bench_all if b["date"] >= days[0]],
            "cum_pct": [round((b["close"] / base - 1) * 100, 2) for b in bench_all
                        if b["date"] >= days[0]] if base else [],
        }

        out: dict[str, Any] = {
            "start": start, "end": end, "days": days, "benchmark": benchmark,
            "profiles": {},
        }
        for pname, picks in results.items():
            if not picks:
                continue
            out["profiles"][pname] = {
                "summary": _profile_summary(picks),
                "daily": _daily_cohorts(picks),
                "picks": picks,
            }
        return out
