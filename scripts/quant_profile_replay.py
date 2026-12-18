"""选股画像历史回放验证:把 screener 画像在过去每个交易日重现,用其后真实K线结算。

目的:改画像(如 2026-08-23 骨干从默认价值画像切到弹性成长画像)后,回答
「如果上周就用新画像,选出来的票现在表现如何」。无需等待新交易日累积样本。

原理:
- stock_quote 快照只有最新截面(8/21 收盘),历史 PE/PB/市值按 close_D/close_now
  线性缩放还原(EPS/BPS/股本短期内静态);换手率用 成交额/总市值 单调代理(z-score 不敏感)。
- 截面日行情(open/high/low/close/volume)直接取 stock_kline 当日真值。
- monkeypatch ``screener.engine.fetch_universe``(engine 模块级绑定)喂历史截面;
  monkeypatch ``db_cache.kline_load`` 把日期截断到 <= D,防止 momentum/trend
  精算看到未来K线(无前视偏差)。
- 结算口径复刻 prediction.tracker._settle_levels_core:逐根先判止损(low<=stop
  按 stop 定格)再判止盈(high>=target 按 target 定格),未触发按窗口末收盘。

用法:python3.13 scripts/quant_profile_replay.py [start] [end]   # 默认近10个交易日
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import pandas as pd

DB = Path(__file__).resolve().parent.parent / "data" / "cache.db"


# ──────────────────────────── 历史截面构造 ────────────────────────────

def load_snapshot() -> pd.DataFrame:
    """8/21 收盘快照(名称/PE/PB/市值/现价),作基本面静态基准。"""
    con = sqlite3.connect(DB)
    df = pd.read_sql(
        "SELECT code, name, pe, pb, market_cap, price FROM stock_quote", con)
    con.close()
    df = df[df["price"].notna() & (df["price"] > 0)]
    return df.set_index("code")


def load_bars(start: str, end: str) -> dict[str, list[dict]]:
    """全市场日K按 code 聚合(date 升序),只留窗口内。"""
    con = sqlite3.connect(DB)
    rows = con.execute(
        "SELECT code, date, open, high, low, close, volume "
        "FROM stock_kline WHERE period='day' AND date>=? AND date<=? ORDER BY code, date",
        (start, end)).fetchall()
    con.close()
    out: dict[str, list[dict]] = {}
    for code, date, o, h, l, c, v in rows:
        if c is None or h is None or l is None:
            continue
        out.setdefault(code, []).append(
            {"date": date, "open": o, "high": h, "low": l, "close": c, "volume": v or 0.0})
    return out


def build_cross_section(day: str, bars: dict, snap: pd.DataFrame) -> pd.DataFrame:
    """构造 D 日收盘截面:行情用当日真值,基本面按 close_D/close_now 缩放。"""
    prev_day = None  # 由调用方维护 bars 内前一交易日
    rows = []
    for code, bl in bars.items():
        d_idx = next((i for i, b in enumerate(bl) if b["date"] == day), None)
        if d_idx is None or d_idx == 0:
            continue
        b = bl[d_idx]
        prev_close = bl[d_idx - 1]["close"]
        if not prev_close:
            continue
        if code not in snap.index:
            continue
        s = snap.loc[code]
        close_now = s["price"]
        if not close_now or close_now <= 0:
            continue
        scale = b["close"] / close_now          # 基本面缩放因子
        chg = (b["close"] - prev_close) / prev_close * 100
        mcap = (s["market_cap"] or 0) * scale
        pe = (s["pe"] if pd.notna(s["pe"]) else None)
        pe = pe * scale if pe is not None else None
        pb = (s["pb"] if pd.notna(s["pb"]) else None)
        pb = pb * scale if pb is not None else None
        # 换手率代理:成交额/总市值(%),与真实换手率同向单调,z-score 等价
        turnover_rate = (b["volume"] * b["close"] / mcap * 100) if mcap > 0 else None
        rows.append({
            "code": code, "name": s["name"], "price": b["close"],
            "change_pct": chg, "high": b["high"], "low": b["low"], "open": b["open"],
            "volume": b["volume"], "pe": pe, "pb": pb,
            "turnover_rate": turnover_rate, "market_cap": mcap,
        })
    return pd.DataFrame(rows)


# ──────────────────────────── 结算(复刻 tracker 口径) ────────────────────────────

def settle_pick(buy: float, stop: float, target: float, fwd: list[dict]):
    """逐根先止损后止盈,级别价定格;未触发按末根收盘(open)。"""
    for b in fwd:
        if b["low"] is not None and b["low"] <= stop:
            return "hit_stop", (stop - buy) / buy * 100, b["date"]
        if b["high"] is not None and b["high"] >= target:
            return "hit_target", (target - buy) / buy * 100, b["date"]
    if not fwd:
        return "no_forward", 0.0, None
    last = fwd[-1]
    return "open", (last["close"] - buy) / buy * 100, None


# ──────────────────────────── 主流程 ────────────────────────────

async def main(start: str, end: str) -> None:
    from quantforge.screener import engine as screener_engine
    from quantforge.screener.engine import ScreenerConfig, run_screener
    from quantforge.quant.signals import (
        collect_momentum, collect_trend, _SCREENER_PROFILE,
        _SCREENER_MIN_AMPLITUDE, _SCREENER_MIN_MCAP_YI, _SCREENER_MIN_PE)
    from quantforge.quant.fusion import fuse, DEFAULT_WEIGHTS
    from quantforge.data.storage import db_cache

    snap = load_snapshot()
    # K线窗口:起点前推 ~14 个自然日拿 prev_close,终点=回放末日
    win_start = (_dt.date.fromisoformat(start) - _dt.timedelta(days=14)).isoformat()
    bars = load_bars(win_start, end)
    all_days = sorted({b["date"] for bl in bars.values() for b in bl if b["date"] <= end})
    days = [d for d in all_days if start <= d <= end]
    if not days:
        print("no replay days in window"); return

    orig_fetch = screener_engine.fetch_universe
    orig_kline_load = db_cache.kline_load

    def cfg_old():
        return ScreenerConfig(top_n=50)

    def cfg_new():
        return ScreenerConfig(
            top_n=50, factor_weights=_SCREENER_PROFILE,
            min_amplitude_pct=_SCREENER_MIN_AMPLITUDE,
            min_market_cap=_SCREENER_MIN_MCAP_YI,
            min_pe=_SCREENER_MIN_PE, exclude_special=True)

    profiles = {"old(默认价值画像)": cfg_old, "new(弹性成长画像)": cfg_new}
    results: dict[str, list[dict]] = {k: [] for k in profiles}
    day_lists: dict[str, dict[str, list[str]]] = {k: {} for k in profiles}

    for day in days:
        cross = build_cross_section(day, bars, snap)
        if cross.empty:
            print(f"{day}: empty cross-section, skip"); continue
        for pname, mk in profiles.items():
            # 1) screener(喂历史截面)
            async def _fake_fetch():
                return cross
            screener_engine.fetch_universe = _fake_fetch
            try:
                res = await run_screener(mk())
                cands = res.get("stocks") or []
            finally:
                screener_engine.fetch_universe = orig_fetch
            cand_dicts = [dict(c) for c in cands]

            # 2) momentum/trend 精算(K线截断到 <= day)
            def _trunc_load(code, freq="day", n=250):
                bl = orig_kline_load(code, freq, n)
                return [b for b in bl if b["date"] <= day] if bl else bl
            db_cache.kline_load = _trunc_load
            try:
                bench = _trunc_load("SH000300", "day", 250)
                momo = await collect_momentum(cand_dicts, bench)
                trend = await collect_trend(cand_dicts, bench, day)
            finally:
                db_cache.kline_load = orig_kline_load

            # 3) 融合(captial/market_sig/fundamental/ai_picks 为网络/当日源,回放不可重现,两画像同口径省略)
            ranked = fuse({"screener": cand_dicts, "momentum": momo, "trend": trend},
                          DEFAULT_WEIGHTS, top_n=20)
            day_lists[pname][day] = [f"{r['code']} {r['name']}" for r in ranked[:10]]

            # 4) 注册口径(levels 齐全)+ 前向结算
            for r in ranked:
                lv = r.get("levels") or {}
                buy, stop, target = lv.get("buy"), lv.get("stop"), lv.get("target")
                if not (buy and stop and target):
                    continue
                fwd = [b for b in bars.get(r["code"], []) if b["date"] > day]
                outcome, ret, trig = settle_pick(float(buy), float(stop), float(target), fwd)
                buyf = float(buy)
                ret_hold = ((fwd[-1]["close"] - buyf) / buyf * 100) if fwd else 0.0
                mfe = ((max(b["high"] for b in fwd) - buyf) / buyf * 100) if fwd else 0.0
                results[pname].append({
                    "day": day, "code": r["code"], "name": r["name"],
                    "outcome": outcome, "ret": ret, "trigger": trig,
                    "votes": r["votes"], "n_fwd": len(fwd),
                    "ret_hold": ret_hold, "mfe": mfe,
                })

    # ── 汇总 ──
    # 基准同期(沪深300)
    bench_line = ""
    try:
        con = sqlite3.connect(DB)
        brows = con.execute(
            "SELECT date, close FROM stock_kline WHERE period='day' AND code='SH000300' "
            "AND date>=? AND date<=? ORDER BY date", (days[0], end)).fetchall()
        con.close()
        if brows:
            base = brows[0][1]
            bench_line = "  ".join(f"{d[5:]}:{(c / base - 1) * 100:+.1f}%" for d, c in brows)
    except Exception:  # noqa: BLE001
        pass
    print(f"\n回放窗口 {days[0]}..{days[-1]}(结算截至 {end} 收盘,口径=tracker 止损优先/级别定格)")
    print(f"基准沪深300(自窗口首日起累计): {bench_line}\n")

    for pname, rows in results.items():
        if not rows:
            print(f"{pname}: 无候选"); continue
        settled_fwd = [r for r in rows if r["n_fwd"] > 0]  # 至少1根前向K线
        tgt = [r for r in settled_fwd if r["outcome"] == "hit_target"]
        stp = [r for r in settled_fwd if r["outcome"] == "hit_stop"]
        opn = [r for r in settled_fwd if r["outcome"] == "open"]
        # 1) 已了结(触发止盈/止损)的锁定收益
        realized = tgt + stp
        avg_realized = sum(r["ret"] for r in realized) / len(realized) if realized else 0.0
        # 2) 硬扛到窗口末(生产 window_return 口径,所有单按末根收盘)
        avg_hold = sum(r["ret_hold"] for r in settled_fwd) / len(settled_fwd) if settled_fwd else 0.0
        # 3) 平均最大有利偏移(曾到过的最高点,衡量"弹性")
        avg_mfe = sum(r["mfe"] for r in settled_fwd) / len(settled_fwd) if settled_fwd else 0.0
        win_rate = len(tgt) / (len(tgt) + len(stp)) * 100 if (tgt and stp) or tgt else float("nan")
        print(f"== {pname} ==")
        print(f"   注册 {len(rows)} 单(有前向数据 {len(settled_fwd)}) | "
              f"止盈 {len(tgt)} / 止损 {len(stp)} / 持有中 {len(opn)}")
        print(f"   触发胜率 {win_rate:.0f}% | 已了结锁定均收 {avg_realized:+.2f}% | "
              f"硬扛到窗口末 {avg_hold:+.2f}% | 平均最高冲到 {avg_mfe:+.2f}%")
        # 分日组合收益(等权,硬扛口径)
        by_day: dict[str, list[float]] = {}
        for r in settled_fwd:
            by_day.setdefault(r["day"], []).append(r["ret_hold"])
        daily = "  ".join(f"{d[5:]}:{sum(v) / len(v):+.1f}%" for d, v in sorted(by_day.items()))
        print(f"   分日硬扛收益: {daily}")
        srt = sorted(settled_fwd, key=lambda r: r["ret_hold"])
        if srt:
            print("   最差3:", ", ".join(f"{r['name']}{r['ret_hold']:+.1f}%" for r in srt[:3]))
            print("   最好3:", ", ".join(f"{r['name']}{r['ret_hold']:+.1f}%" for r in srt[-3:]))
        print()

    # 抽样看某两天的新画像前10
    for pname in profiles:
        print(f"-- {pname} 每日前10抽样 --")
        for d in list(days)[:: max(1, len(days) // 3)][:3]:
            picks = day_lists[pname].get(d, [])
            print(f"   {d}: {', '.join(picks)}")
        print()

    # 生产实际(旧画像全源)同期参照
    try:
        con = sqlite3.connect(DB)
        prod = con.execute(
            "SELECT date, name, outcome, window_return FROM predictions "
            "WHERE pick_strategy='quant' AND date>=? AND date<=?",
            (days[0], days[-1])).fetchall()
        con.close()
        if prod:
            n_t = sum(1 for r in prod if r[2] == "hit_target")
            n_s = sum(1 for r in prod if r[2] == "hit_stop")
            avg = sum(r[3] or 0 for r in prod) / len(prod)
            print(f"参照: 生产旧画像(7源全量)同期 {len(prod)} 单 | 止盈 {n_t} 止损 {n_s} | "
                  f"平均窗口收益 {avg:+.2f}%")
    except Exception as exc:  # noqa: BLE001
        print(f"参照读取失败: {exc}")


if __name__ == "__main__":
    start = sys.argv[1] if len(sys.argv) > 1 else (_dt.date.today() - _dt.timedelta(days=12)).isoformat()
    end = sys.argv[2] if len(sys.argv) > 2 else _dt.date.today().isoformat()
    asyncio.run(main(start, end))
