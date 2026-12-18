"""AI 推荐策略长期回测（历史截面重构 + 组合模拟）。

历史 JSON 缓存（data/cache/ai_picks）覆盖严重不足（momentum 本地 0 份、dip/ambush
各 1 份），不能当回测数据源；改为**历史截面重构**——在各股历史日 K 上重算每天的
选股，再用组合模拟跑出收益曲线：

重构口径（近似，结果 caveats 注明）：
  - momentum / addsig：检测函数一遍算出全历史信号（compute_momentum 的 signals[]
    带 per-bar score/atr 数组；compute_add_signals 返回 0/1 序列），收集区间内
    触发日——与线上规则同源、确定性；
  - probe / dip / ambush：``_scan_*`` 纯函数逐日截断重放（O(股×日)，全市场×1年
    约 1-4 分钟，后台 job 分块跑），每日再用 ``_build_*_picks`` 得到与线上完全
    一致的排序与价位；
  - 股票池：快照全集剔 ST/退/北交所（当前口径近似历史），价格过滤用当日收盘；
    市值/换手类过滤缺历史快照，省略；
  - ultra 是盘前竞价型（9:20-9:25 量价），日线数据无法还原，不支持。

模拟口径（与 predictions 结算 / quant 代理回测一致）：
  - 信号次日开盘等权买入（open > buy×1.03 放弃，不追高，同 run_quant_backtest）；
  - 持仓当日 low≤stop 止损 / high≥target 止盈（按 stop/target 价成交，T+1 由
    paper._apply_sell 挡）；持有≥max_hold 个交易日收盘卖出；期末强平；
  - 权益收盘 mark-to-market；基准=沪深300 同期归一化。

内存护栏：股票分块（_CHUNK/批）载 K 线、算完即释放（1G 小机器峰值 ~50MB，
照搬 add_signal._CHUNK 模式）；job 侧全局串行（routes/ai_replay.py 的 asyncio.Lock）。
"""

from __future__ import annotations

import datetime as _dt
from typing import Callable

import numpy as np
from loguru import logger

from quantforge.data.storage import db_cache as _db
from quantforge.quant import paper as _paper

ProgressFn = Callable[[int, int], None]
# (date, equity, bench_equity, frac) —— 模拟阶段逐日回吐曲线，前端动态生长
CurveFn = Callable[[str, float, float, float], None]

_BENCH = "SH000300"
_CHUNK = 400          # 每批处理的股票数（内存护栏）
_MIN_STOP_FLOOR = 0.94   # stop/target 缺失时的兜底（同 run_quant_backtest）
_MIN_TARGET_CAP = 1.12


# ──────────────────────────── 股票池 ────────────────────────────

def _snapshot_universe() -> list[dict]:
    """快照全集（含名字），剔 ST/退/北交所。返回 [{code, name}]。"""
    from quantforge.api.routes.ai_picks import _is_north_exchange  # lazy 防循环导入

    out: list[dict] = []
    page = 1
    while True:
        rows, total = _db.quote_query(page=page, page_size=500)
        if not rows:
            break
        for r in rows:
            code = (r.get("code") or "").strip().upper()
            name = (r.get("name") or "").strip()
            if not code or "ST" in name.upper() or "退" in name or _is_north_exchange(code):
                continue
            out.append({"code": code, "name": name})
        if len(out) >= total or len(rows) < 500:
            break
        page += 1
    return out


def _bench_index() -> dict[str, dict]:
    return {str(b["date"])[:10]: b for b in (_db.kline_load(_BENCH, "day") or [])}


def _index_chg_map(bench_idx: dict[str, dict]) -> dict[str, float]:
    """沪深300 {date: 当日涨跌%}（probe 扫描的「大盘跳水日」过滤用）。"""
    out: dict[str, float] = {}
    prev: float | None = None
    for d in sorted(bench_idx):
        c = float(bench_idx[d]["close"])
        if prev:
            out[d] = (c / prev - 1.0) * 100.0
        prev = c
    return out


def _bar_dates(bars: list[dict]) -> list[str]:
    return [str(b.get("date") or b.get("datetime") or "")[:10] for b in bars]


# ──────────────────────────── 选股重构 ────────────────────────────

def _reconstruct_momentum(universe: list[dict], start: str, end: str,
                          top_n: int, on_progress: ProgressFn | None) -> dict[str, list]:
    """动能买点：compute_momentum 一遍算全历史，signals 里的 buy 转换日即触发日。

    价位复刻 analysis.momentum._levels 的 ATR 口径（support/resistance 精修缺
    逐日序列，省略——caveats 注明）。
    """
    from quantforge.analysis.momentum import compute_momentum, MomentumConfig

    cfg = MomentumConfig()
    bench_bars = [_bench_index()[d] for d in sorted(_bench_index())]
    daily: dict[str, list] = {}
    total = len(universe)
    for i0 in range(0, total, _CHUNK):
        chunk = universe[i0:i0 + _CHUNK]
        for meta in chunk:
            bars = _db.kline_load(meta["code"], "day")
            if not bars or len(bars) < 60:
                continue
            bars = [b for b in bars if b.get("close") is not None]
            dates = _bar_dates(bars)
            try:
                res = compute_momentum(bars, cfg, benchmark_bars=bench_bars or None)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"ai_replay momentum {meta['code']}: {exc}")
                continue
            atr = res.get("atr") or []
            for s in res.get("signals") or []:
                if s.get("type") != "buy":
                    continue
                d = str(s.get("date") or "")[:10]
                if not (start <= d <= end):
                    continue
                try:
                    k = dates.index(d)
                except ValueError:
                    continue
                if k <= 0 or k >= len(atr):
                    continue
                buy = float(s.get("price") or bars[k].get("close") or 0)
                a = float(atr[k] or 0)
                if buy <= 0 or a <= 0:
                    continue
                stop = max(buy - cfg.k_stop * a, buy * (1 - cfg.max_stop_pct / 100.0))
                target = buy + cfg.k_target * a
                daily.setdefault(d, []).append({
                    "code": meta["code"], "name": meta["name"],
                    "buy": round(buy, 2), "stop": round(stop, 2),
                    "target": round(target, 2),
                    "score": float(s.get("score") or 0),
                })
        if on_progress:
            on_progress(min(i0 + _CHUNK, total), total)
    for d in daily:
        daily[d].sort(key=lambda x: x["score"], reverse=True)
        daily[d] = daily[d][:top_n]
    return daily


def _reconstruct_addsig(universe: list[dict], start: str, end: str,
                        top_n: int, on_progress: ProgressFn | None) -> dict[str, list]:
    """补仓信号：compute_add_signals 一遍算全历史，0/1 序列即逐日触发。

    价位与线上完全同口径：止损=信号日**之前**10个已完成交易日最低，
    目标=之前60个交易日最高（窗口不含信号日）。
    """
    from quantforge.analysis.add_signal import compute_add_signals

    daily: dict[str, list] = {}
    total = len(universe)
    for i0 in range(0, total, _CHUNK):
        chunk = universe[i0:i0 + _CHUNK]
        for meta in chunk:
            bars = _db.kline_load(meta["code"], "day")
            if len(bars) < 30:
                continue
            bars = [b for b in bars if b.get("close") is not None]
            dates = _bar_dates(bars)
            closes = [float(b["close"]) for b in bars]
            lows = [float(b["low"]) if b.get("low") is not None else None for b in bars]
            highs = [float(b["high"]) if b.get("high") is not None else None for b in bars]
            try:
                add = compute_add_signals(np.asarray(closes, dtype=float))
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"ai_replay addsig {meta['code']}: {exc}")
                continue
            for k, v in enumerate(add):
                if v != 1:
                    continue
                d = dates[k]
                if not (start <= d <= end):
                    continue
                lo = [x for x in lows[max(0, k - 10):k] if x is not None]
                hi = [x for x in highs[max(0, k - 60):k] if x is not None]
                if len(lo) < 10 or len(hi) < 20:
                    continue
                buy = closes[k]
                stop, target = round(min(lo), 2), round(max(hi), 2)
                if not (target > buy > stop):
                    continue
                daily.setdefault(d, []).append({
                    "code": meta["code"], "name": meta["name"],
                    "buy": round(buy, 2), "stop": stop, "target": target,
                    "score": 0.0,
                })
        if on_progress:
            on_progress(min(i0 + _CHUNK, total), total)
    for d in daily:
        daily[d].sort(key=lambda x: x["code"])
        daily[d] = daily[d][:top_n]
    return daily


def _reconstruct_scan(universe: list[dict], start: str, end: str,
                      top_n: int, strategy: str,
                      on_progress: ProgressFn | None) -> dict[str, list]:
    """试盘/抄底/埋伏：_scan_* 纯函数逐日截断重放 + _build_*_picks 线上同款排序价位。"""
    from quantforge.api.routes import ai_picks as _ap  # lazy 防循环导入

    scan = {"probe": _ap._scan_probe, "dip": _ap._scan_dip, "ambush": _ap._scan_ambush}[strategy]
    build = {"probe": _ap._build_probe_picks, "dip": _ap._build_dip_picks,
             "ambush": _ap._build_ambush_picks}[strategy]
    index_chg = _index_chg_map(_bench_index())

    hits: dict[str, list] = {}
    total = len(universe)
    for i0 in range(0, total, _CHUNK):
        chunk = universe[i0:i0 + _CHUNK]
        for meta in chunk:
            bars = _db.kline_load(meta["code"], "day")
            if len(bars) < 80:
                continue
            bars = [b for b in bars if b.get("close") is not None]
            dates = _bar_dates(bars)
            r = {"code": meta["code"], "name": meta["name"]}
            for k, d in enumerate(dates):
                if d < start or d > end:
                    continue
                prefix = bars[:k + 1]  # 当日截面（scans 只回看窗口，末根=当日）
                try:
                    c = (scan(r, prefix, index_chg=index_chg) if strategy == "probe"
                         else scan(r, prefix))
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"ai_replay {strategy} {meta['code']}@{d}: {exc}")
                    continue
                if not c:
                    continue
                c["price"] = float(prefix[-1].get("close") or 0)  # 历史截面无快照，价=当日收盘
                hits.setdefault(d, []).append(c)
        if on_progress:
            on_progress(min(i0 + _CHUNK, total), total)

    out: dict[str, list] = {}
    for d, cands in hits.items():
        try:
            picks = build(cands) or []
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"ai_replay {strategy} build@{d}: {exc}")
            continue
        rows = []
        for pk in picks:
            buy = pk.get("buy_price")
            if not buy:
                continue
            rows.append({
                "code": pk.get("code") or "",
                "name": pk.get("name") or "",
                "buy": float(buy),
                "stop": pk.get("stop_price"),
                "target": pk.get("target_price"),
                "score": float((pk.get("momentum") or {}).get("score") or 0),
            })
        if rows:
            out[d] = rows[:top_n]
    return out


def reconstruct_daily_picks(strategy: str, start: str, end: str, top_n: int,
                            on_progress: ProgressFn | None = None) -> dict[str, list]:
    """历史截面重构：{date: [{code, name, buy, stop, target, score}]}。

    分块跑全市场，K 线算完即释放（内存护栏）；on_progress(done, total) 汇报股票数。
    """
    universe = _snapshot_universe()
    if not universe:
        logger.warning("ai_replay: 快照为空，无股票池")
        return {}
    logger.info(f"ai_replay: {strategy} 重构 [{start},{end}]，股票池 {len(universe)} 只")
    if strategy == "momentum":
        daily = _reconstruct_momentum(universe, start, end, top_n, on_progress)
    elif strategy == "addsig":
        daily = _reconstruct_addsig(universe, start, end, top_n, on_progress)
    else:
        daily = _reconstruct_scan(universe, start, end, top_n, strategy, on_progress)
    logger.info(f"ai_replay: {strategy} 重构完成，{sum(len(v) for v in daily.values())} 条/{len(daily)} 日")
    return daily


# ──────────────────────────── 组合模拟 ────────────────────────────

def simulate_portfolio(daily_picks: dict[str, list], start: str, end: str,
                       initial_capital: float = 1_000_000.0,
                       top_n: int = 10, max_hold: int = 20,
                       strategy: str = "ai_pick",
                       on_progress: ProgressFn | None = None,
                       on_curve: CurveFn | None = None) -> dict:
    """组合模拟：信号次日开盘等权买入 + stop/target/到期离场，日权益对基准。"""
    from quantforge.quant.backtest import _compute_stats, _nearest_bar  # 复用统计/回看

    bench_idx = _bench_index()
    trading_dates = sorted(d for d in bench_idx if start <= d <= end)
    if not trading_dates:
        return {"error": f"基准指数在 [{start},{end}] 无 K 线", "equity_curve": [],
                "benchmark_curve": [], "trades": [], "stats": {}}
    date_pos = {d: i for i, d in enumerate(trading_dates)}
    bench_first = float(bench_idx[trading_dates[0]]["close"]) or 1.0

    state = {
        "started_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "status": "running",
        "initial_capital": float(initial_capital),
        "cash": float(initial_capital),
        "positions": {},
        "realized_pnl": 0.0,
        "updated_at": _dt.datetime.now().isoformat(timespec="seconds"),
    }
    trades: list[dict] = []
    equity_curve: list[dict] = []
    bench_curve: list[dict] = []
    hold_days_list: list[int] = []
    entry_date: dict[str, str] = {}
    bars_cache: dict[str, dict[str, dict]] = {}
    last_close: dict[str, float] = {}

    def _bars(code: str) -> dict[str, dict]:
        idx = bars_cache.get(code)
        if idx is None:
            idx = {str(b["date"])[:10]: b for b in (_db.kline_load(code, "day") or [])
                   if b.get("close") is not None}
            bars_cache[code] = idx
        return idx

    prev_picks: list[dict] = []
    n_days = len(trading_dates)
    for i, d in enumerate(trading_dates):
        # 1) 离场：止损/止盈（当日 low/high 触及，按 stop/target 价成交）+ 到期（收盘卖）
        for code in list(state["positions"].keys()):
            pos = state["positions"][code]
            idx = _bars(code)
            bar = idx.get(d) or _nearest_bar(idx, d)
            if not bar:
                continue
            low, high = float(bar["low"] or 0), float(bar["high"] or 0)
            close = float(bar["close"] or 0)
            stop, target = pos.get("stop_price"), pos.get("target_price")
            reason, sell_price = None, None
            if stop and low > 0 and low <= float(stop):
                reason, sell_price = "stop_loss", float(stop)
            elif target and high >= float(target):
                reason, sell_price = "take_profit", float(target)
            elif code in entry_date:
                held = date_pos.get(d, 0) - date_pos.get(entry_date[code], 0)
                if held >= max_hold:
                    reason, sell_price = "max_hold", close
            if reason:
                tr = _paper._apply_sell(state, code, sell_price, reason=reason, date_str=d)
                if tr:
                    trades.append(tr)
                    hold_days_list.append(date_pos.get(d, 0) - date_pos.get(entry_date.get(code, d), 0))
                entry_date.pop(code, None)

        # 2) 买入：昨日选股、次日开盘等权，不追高（open > buy×1.03 放弃）
        for pk in prev_picks[:top_n]:
            code = pk.get("code") or ""
            if not code or code in state["positions"]:
                continue
            bar = _bars(code).get(d)
            if not bar:
                continue
            op = float(bar.get("open") or 0)
            level = float(pk.get("buy") or 0)
            if op <= 0 or level <= 0 or op > level * 1.03:
                continue
            stop = pk.get("stop") or round(level * _MIN_STOP_FLOOR, 2)
            target = pk.get("target") or round(level * _MIN_TARGET_CAP, 2)
            tr = _paper._apply_buy(state, code, pk.get("name") or "", op,
                                   {"stop": stop, "target": target},
                                   sources=[strategy], reason="ai_pick", date_str=d)
            if tr:
                trades.append(tr)
                entry_date[code] = d

        # 3) 日权益（收盘 mark-to-market）+ 基准
        eq = state["cash"]
        for code, pos in state["positions"].items():
            idx = _bars(code)
            bar = idx.get(d) or _nearest_bar(idx, d)
            px = float(bar["close"] or 0) if bar else 0.0
            if px <= 0:
                px = last_close.get(code, pos["avg_price"])
            last_close[code] = px
            eq += pos["volume"] * px
        equity_curve.append({"date": d, "equity": round(eq, 2)})
        bench_curve.append({"date": d, "equity": round(initial_capital * float(bench_idx[d]["close"]) / bench_first, 2)})
        if on_curve:
            on_curve(d, equity_curve[-1]["equity"], bench_curve[-1]["equity"], (i + 1) / n_days)
        if on_progress:
            on_progress(i + 1, n_days)
        prev_picks = daily_picks.get(d) or []

    # 期末强平（最后收盘价；当日刚买入 T+1 冻结的按收盘 mark-to-market 保留）
    last_d = trading_dates[-1]
    for code in list(state["positions"].keys()):
        idx = _bars(code)
        bar = idx.get(last_d)
        px = float(bar["close"]) if bar else last_close.get(code, 0)
        if px > 0:
            tr = _paper._apply_sell(state, code, px, reason="period_end", date_str=last_d)
            if tr:
                trades.append(tr)
                hold_days_list.append(date_pos.get(last_d, 0) - date_pos.get(entry_date.get(code, last_d), 0))
            entry_date.pop(code, None)
    final_eq = state["cash"]
    for code, pos in state["positions"].items():
        bar = _bars(code).get(last_d)
        px = float(bar["close"] or 0) if bar else 0.0
        final_eq += pos["volume"] * (px if px > 0 else last_close.get(code, pos["avg_price"]))
    if equity_curve:
        equity_curve[-1] = {"date": last_d, "equity": round(final_eq, 2)}
        if on_curve:
            on_curve(last_d, round(final_eq, 2), bench_curve[-1]["equity"], 1.0)

    stats = _compute_stats(equity_curve, trades, initial_capital, state)
    total_pct = stats.get("total_return_pct", 0.0)
    bench_pct = round((bench_curve[-1]["equity"] / initial_capital - 1) * 100, 2) if bench_curve else 0.0
    n = len(equity_curve)
    final = stats.get("final_equity", initial_capital)
    annual_pct = round(((final / initial_capital) ** (252 / n) - 1) * 100, 2) if n and final > 0 else 0.0
    stats.update({
        "annual_return_pct": annual_pct,
        "bench_return_pct": bench_pct,
        "excess_return_pct": round(total_pct - bench_pct, 2),
        "avg_hold_days": round(sum(hold_days_list) / len(hold_days_list), 1) if hold_days_list else 0.0,
        "max_hold_days": max(hold_days_list) if hold_days_list else 0,
    })
    return {
        "equity_curve": equity_curve,
        "benchmark_curve": bench_curve,
        "trades": trades[-2000:],
        "stats": stats,
        "n_days": n,
        "summary": (
            f"{start} ~ {end} | {n} 交易日 | 本金 {initial_capital:.0f} -> {final:.0f} "
            f"({total_pct:+.2f}%, 超额 {stats['excess_return_pct']:+.2f}%) | "
            f"回撤 {stats.get('max_drawdown_pct', 0):.2f}% | 夏普 {stats.get('sharpe', 0):.2f} | "
            f"胜率 {stats.get('win_rate_pct', 0):.0f}% | {stats.get('n_trades', 0)} 笔"
        ),
    }
