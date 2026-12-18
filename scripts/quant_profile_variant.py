"""画像变体疗效测试:在回放机上对比新画像的止损封顶 / 大盘风控变体。

复用 quant_profile_replay 的数据构造与结算口径,只测「弹性成长画像」的变体:
  base : 新画像原样(参照)
  cap  : 止损收紧封顶 -- momentum 真实止损若比 buy 低超过 cap_pct,收紧到 cap_pct
  regime: 大盘风控 -- 沪深300 收盘 < MA{ma_n} 的日子跳过(不选股)
  cap+regime: 两者叠加

用法:python3.13 scripts/quant_profile_variant.py [start] [end]
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from quant_profile_replay import (  # noqa: E402
    DB, build_cross_section, load_bars, load_snapshot, settle_pick)

CAP_PCT = 0.08    # 止损距离封顶 8%
MA_N = 10         # 大盘均线风控窗口
BOARD_CAP = 8     # 单板块(按代码前缀分组)最多入选数(共20)


def board_group(code: str) -> str:
    """代码前缀 -> 板块组(科创板/创业板=20cm 高beta,其余 10cm)。"""
    c = str(code)
    if c.startswith(("688", "689")):
        return "科创板"
    if c.startswith(("300", "301")):
        return "创业板"
    if c.startswith(("600", "601", "603", "605")):
        return "沪主板"
    if c.startswith(("000", "001", "002", "003")):
        return "深主板"
    return "北交所"


def select_with_board_cap(ranked: list[dict], top_n: int = 20,
                          cap: int = BOARD_CAP) -> list[dict]:
    """按综合分顺序入选,单板块超 cap 的跳过,由后续其它板块候选补位。"""
    out, counts = [], {}
    for r in ranked:
        g = board_group(r["code"])
        if counts.get(g, 0) >= cap:
            continue
        counts[g] = counts.get(g, 0) + 1
        out.append(r)
        if len(out) >= top_n:
            break
    return out


async def run_variants(start: str, end: str) -> None:
    from quantforge.screener import engine as screener_engine
    from quantforge.screener.engine import ScreenerConfig, run_screener
    from quantforge.quant.signals import (
        collect_momentum, collect_trend, _SCREENER_PROFILE,
        _SCREENER_MIN_AMPLITUDE, _SCREENER_MIN_MCAP_YI, _SCREENER_MIN_PE)
    from quantforge.quant.fusion import fuse, DEFAULT_WEIGHTS
    from quantforge.data.storage import db_cache

    snap = load_snapshot()
    win_start = (_dt.date.fromisoformat(start) - _dt.timedelta(days=40)).isoformat()
    bars = load_bars(win_start, end)
    all_days = sorted({b["date"] for bl in bars.values() for b in bl if b["date"] <= end})
    days = [d for d in all_days if start <= d <= d and start <= d <= end]

    # 大盘均线状态(用截断到 D 的数据算,无前视)
    def bench_below_ma(day: str) -> bool | None:
        bl = bars.get("SH000300", [])
        hist = [b for b in bl if b["date"] <= day]
        if len(hist) < MA_N:
            return None
        closes = [b["close"] for b in hist[-(MA_N + 1):]]
        ma = sum(closes[:-1]) / MA_N
        return closes[-1] < ma

    orig_fetch = screener_engine.fetch_universe
    orig_kline_load = db_cache.kline_load
    cfg = ScreenerConfig(
        top_n=50, factor_weights=_SCREENER_PROFILE,
        min_amplitude_pct=_SCREENER_MIN_AMPLITUDE,
        min_market_cap=_SCREENER_MIN_MCAP_YI,
        min_pe=_SCREENER_MIN_PE, exclude_special=True)

    variants = {"base": [], "boardcap": [], "regime": [], "boardcap+regime": []}
    for day in days:
        cross = build_cross_section(day, bars, snap)
        if cross.empty:
            continue

        async def _fake_fetch():
            return cross
        screener_engine.fetch_universe = _fake_fetch
        try:
            res = await run_screener(cfg)
            cands = [dict(c) for c in (res.get("stocks") or [])]
        finally:
            screener_engine.fetch_universe = orig_fetch

        def _trunc_load(code, freq="day", n=250):
            bl = orig_kline_load(code, freq, n)
            return [b for b in bl if b["date"] <= day] if bl else bl
        db_cache.kline_load = _trunc_load
        try:
            bench = _trunc_load("SH000300", "day", 250)
            momo = await collect_momentum(cands, bench)
            trend = await collect_trend(cands, bench, day)
        finally:
            db_cache.kline_load = orig_kline_load

        ranked = fuse({"screener": cands, "momentum": momo, "trend": trend},
                      DEFAULT_WEIGHTS, top_n=20)

        below_ma = bench_below_ma(day)
        # 板块分布诊断
        boards: dict[str, int] = {}
        for r in ranked[:20]:
            boards[board_group(r["code"])] = boards.get(board_group(r["code"]), 0) + 1
        picks = []
        for r in ranked:
            lv = r.get("levels") or {}
            buy, stop, target = lv.get("buy"), lv.get("stop"), lv.get("target")
            if not (buy and stop and target):
                continue
            picks.append((r["code"], r["name"], float(buy), float(stop), float(target)))

        for vname in variants:
            if vname in ("regime", "boardcap+regime") and below_ma:
                continue  # 风控日不选股
            day_picks = picks
            if vname in ("boardcap", "boardcap+regime"):
                capped = select_with_board_cap(ranked)
                keep = {r["code"] for r in capped}
                day_picks = [p for p in picks if p[0] in keep]
            for code, name, buy, stop, target in day_picks:
                fwd = [b for b in bars.get(code, []) if b["date"] > day]
                outcome, ret, _ = settle_pick(buy, stop, target, fwd)
                ret_hold = ((fwd[-1]["close"] - buy) / buy * 100) if fwd else 0.0
                variants[vname].append(
                    {"day": day, "name": name, "outcome": outcome,
                     "ret": ret, "ret_hold": ret_hold, "n_fwd": len(fwd)})
        print(f"{day} 板块分布: {boards}" + (f"  [风控跳过]" if below_ma else ""))

    print(f"变体窗口 {days[0]}..{days[-1]}(cap={CAP_PCT:.0%}, MA{MA_N}风控;结算至 {end})\n")
    reg_days = [d for d in days if bench_below_ma(d)]
    print(f"风控触发日(沪深300<MA{MA_N}): {', '.join(reg_days) or '无'}\n")
    for vname, rows in variants.items():
        fwd_rows = [r for r in rows if r["n_fwd"] > 0]
        if not fwd_rows:
            print(f"{vname}: 无单"); continue
        tgt = [r for r in fwd_rows if r["outcome"] == "hit_target"]
        stp = [r for r in fwd_rows if r["outcome"] == "hit_stop"]
        opn = [r for r in fwd_rows if r["outcome"] == "open"]
        realized = tgt + stp
        avg_real = sum(r["ret"] for r in realized) / len(realized) if realized else 0.0
        avg_hold = sum(r["ret_hold"] for r in fwd_rows) / len(fwd_rows)
        # 组合口径:了结单按锁定收益,open 按末收盘
        avg_mix = (sum(r["ret"] for r in realized) + sum(r["ret_hold"] for r in opn)) / len(fwd_rows)
        wr = len(tgt) / (len(tgt) + len(stp)) * 100 if (len(tgt) + len(stp)) else float("nan")
        print(f"== {vname} ==")
        print(f"   单数 {len(fwd_rows)} | 止盈 {len(tgt)} / 止损 {len(stp)} / open {len(opn)} | "
              f"胜率 {wr:.0f}% | 已了结均收 {avg_real:+.2f}% | 硬扛末 {avg_hold:+.2f}% | "
              f"策略混合 {avg_mix:+.2f}%")
        by_day: dict[str, list[float]] = {}
        for r in fwd_rows:
            key = "ret" if r["outcome"] in ("hit_target", "hit_stop") else "ret_hold"
            by_day.setdefault(r["day"], []).append(r[key])
        print("   分日:", "  ".join(f"{d[5:]}:{sum(v)/len(v):+.1f}%" for d, v in sorted(by_day.items())))
        print()


if __name__ == "__main__":
    start = sys.argv[1] if len(sys.argv) > 1 else "2026-08-10"
    end = sys.argv[2] if len(sys.argv) > 2 else "2026-08-21"
    asyncio.run(run_variants(start, end))
