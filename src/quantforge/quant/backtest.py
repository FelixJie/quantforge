"""历史回测引擎(动能/趋势代理)。

因 quant 策略的 screener/darkflow 信号为实时(不可对历史日期重算),回测用
**momentum 代理子集** + 同样的买卖/sizing/T+1/费用规则:

  每交易日 d:
    1. 候选 = 按 momentum score(截至 d-1)排序取 TopN;levels 从昨收推导
    2. 卖出 = 持仓 low[d]≤stop / high[d]≥target(T+1 由 _apply_sell 挡)
    3. 买入 = 候选 high[d]≥buy_level 且 open≤buy_level×1.03(不追>3%)
    4. 记日权益(收盘 mark-to-market)

复用 ``compute_momentum``(历史可算)+ ``paper._apply_buy/_apply_sell``(T+1+费用+sizing,内存 state 不落库)。
"""

from __future__ import annotations

import datetime as _dt
import math
from typing import Any, Callable

from loguru import logger

from quantforge.data.storage import db_cache
from quantforge.quant import paper as _paper


ProgressFn = Callable[[int, int], None]

_BENCHMARK_CODE = "SH000300"
_WARMUP_DAYS = 400   # momentum 需 ~250 天,留缓冲


# ──────────────────────────── 数据加载 ────────────────────────────

def _load_bars(code: str) -> list[dict]:
    """载某 code 全量日K(chronological)。无则 []。"""
    bars = db_cache.kline_load(code, "day")
    if not bars:
        # 兼容无前缀(纯 6 位)
        if code.isdigit():
            bars = db_cache.kline_load(("SH" if code.startswith("6") else "SZ") + code, "day")
    return bars or []


def _bars_indexed(bars: list[dict]) -> dict[str, dict]:
    return {b["date"]: b for b in bars}


# ──────────────────────────── 主流程 ────────────────────────────

def run_quant_backtest(
    codes: list[str],
    start: str,
    end: str,
    initial_capital: float = 1_000_000.0,
    top_n: int = 10,
    risk_pct: float = 0.01,
    max_pos_pct: float = 0.10,
    max_positions: int = 10,
    max_total_pos_pct: float = 0.60,
    slippage_bps: float = 5.0,
    on_progress: ProgressFn | None = None,
) -> dict:
    """跑历史回测,返回 {equity_curve, trades, stats, summary}。

    Args:
        codes: 标的代码列表(不限数量,去空去重)。
        start/end: YYYY-MM-DD。
        initial_capital: 初始本金。
        top_n: 每日候选数。
        risk_pct / max_pos_pct: sizing 参数(同 live)。
        on_progress: 进度回调(done, total)。
    """
    try:
        start_date = _dt.date.fromisoformat(start)
        end_date = _dt.date.fromisoformat(end)
        valid = (start_date <= end_date and math.isfinite(float(initial_capital)) and initial_capital > 0
            and isinstance(top_n, int) and not isinstance(top_n, bool) and 1 <= top_n <= 500
            and math.isfinite(float(risk_pct)) and 0 < risk_pct <= 0.05
            and math.isfinite(float(max_pos_pct)) and 0 < max_pos_pct <= 1
            and isinstance(max_positions, int) and not isinstance(max_positions, bool) and 1 <= max_positions <= 100
            and math.isfinite(float(max_total_pos_pct)) and 0.10 <= max_total_pos_pct <= 1
            and math.isfinite(float(slippage_bps)) and 0 <= slippage_bps <= 200)
    except (TypeError, ValueError, OverflowError):
        valid = False
    if not valid:
        return {"error": "invalid backtest parameters", "equity_curve": [], "trades": [], "stats": {}}

    # 去空去重保序
    seen = set()
    codes = [c for c in codes if c and not (c in seen or seen.add(c))]
    if not codes:
        return {"error": "no codes", "equity_curve": [], "trades": [], "stats": {}}

    # 1. 载数据 + 预算 momentum
    bench = _load_bars(_BENCHMARK_CODE)
    name_map = _load_names(codes)

    # code -> {date: bar}, code -> {date: score}
    bars_by: dict[str, dict[str, dict]] = {}
    score_by: dict[str, dict[str, float]] = {}
    for i, code in enumerate(codes):
        bars = _load_bars(code)
        if len(bars) < 30:
            logger.debug(f"backtest {code}: <30 bars, skip")
            if on_progress:
                on_progress(i + 1, len(codes))
            continue
        bars_by[code] = _bars_indexed(bars)
        score_by[code] = _momentum_score_map(bars, bench)
        if on_progress:
            on_progress(i + 1, len(codes))

    if not bars_by:
        return {"error": "no code has enough bars", "equity_curve": [], "trades": [], "stats": {}}

    # 2. 交易日索引 = [start,end] 内各 code 日期并集
    all_dates: set[str] = set()
    for code, idx in bars_by.items():
        for d in idx:
            if start <= d <= end:
                all_dates.add(d)
    trading_dates = sorted(all_dates)
    if not trading_dates:
        return {"error": f"no bars in [{start},{end}]", "equity_curve": [], "trades": [], "stats": {}}

    # 3. 内存 paper state(不落库)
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
    last_close: dict[str, float] = {}  # carry forward 收盘价

    prev_date: str | None = None
    for d in trading_dates:
        # 首个回测日没有前一交易日信号，不开仓；绝不回退到当日评分。
        candidates = _rank_candidates(score_by, prev_date, top_n)

        # 4a. 卖出(持仓)
        for code in list(state["positions"].keys()):
            pos = state["positions"][code]
            bar = bars_by.get(code, {}).get(d) or _nearest_bar(bars_by.get(code, {}), d)
            if not bar:
                continue
            low, high = float(bar["low"]), float(bar["high"])
            stop = pos.get("stop_price")
            target = pos.get("target_price")
            reason, sell_price = None, None
            if stop and low <= stop:
                reason, sell_price = "stop_loss", float(stop)
            elif target and high >= target:
                reason, sell_price = "take_profit", float(target)
            if reason:
                execution_price = sell_price * (1 - slippage_bps / 10_000)
                tr = _paper._apply_sell(state, code, execution_price, reason=reason, date_str=d)
                if tr:
                    tr["trigger_price"] = round(sell_price, 4)
                    tr["slippage_bps"] = slippage_bps
                    trades.append(tr)

        # 4b. 买入(候选突破)
        for code, _score in candidates:
            if code in state["positions"]:
                continue
            bar = bars_by.get(code, {}).get(d)
            if not bar:
                continue
            high, op, close = float(bar["high"]), float(bar["open"]), float(bar["close"])
            prev_bar = bars_by.get(code, {}).get(prev_date) if prev_date else None
            ref_close = float(prev_bar["close"]) if prev_bar else close
            buy_level = round(ref_close, 3)
            if buy_level <= 0:
                continue
            # 突破:high≥buy_level;不追>3%(open≤buy_level×1.03)
            if high < buy_level or op > buy_level * 1.03:
                continue
            raw_buy_price = buy_level if op <= buy_level else op
            buy_price = raw_buy_price * (1 + slippage_bps / 10_000)
            levels = {"buy": buy_level, "stop": round(buy_level * 0.94, 3),
                      "target": round(buy_level * 1.12, 3)}
            if len(state["positions"]) >= max_positions:
                continue
            mark_prices = {}
            for held_code, held_pos in state["positions"].items():
                held_bar = bars_by.get(held_code, {}).get(d) or _nearest_bar(bars_by.get(held_code, {}), d)
                held_px = float(held_bar["close"]) if held_bar else last_close.get(held_code, held_pos["avg_price"])
                mark_prices[held_code] = held_px
            current_equity = state["cash"] + sum(p["volume"] * mark_prices[c] for c, p in state["positions"].items())
            proposed_volume = _paper.compute_volume(current_equity, buy_price, levels["stop"], state["cash"], risk_pct, max_pos_pct)
            current_exposure = sum(p["volume"] * mark_prices[c] for c, p in state["positions"].items())
            if proposed_volume < _paper.LOT or current_exposure + proposed_volume * buy_price > current_equity * max_total_pos_pct:
                continue
            tr = _paper._apply_buy(state, code, name_map.get(code, ""), buy_price, levels,
                sources=["momentum"], reason="breakout", volume=proposed_volume,
                risk_pct=risk_pct, max_pos_pct=max_pos_pct, date_str=d)
            if tr:
                tr["signal_price"] = round(raw_buy_price, 4)
                tr["slippage_bps"] = slippage_bps
                trades.append(tr)

        # 4c. 日权益(收盘 mark-to-market)
        eq = state["cash"]
        for code, pos in state["positions"].items():
            bar = bars_by.get(code, {}).get(d) or _nearest_bar(bars_by.get(code, {}), d)
            px = float(bar["close"]) if bar else last_close.get(code, pos["avg_price"])
            last_close[code] = px
            eq += pos["volume"] * px
        equity_curve.append({"date": d, "equity": round(eq, 2)})
        prev_date = d

    # 5. 统计
    stats = _compute_stats(equity_curve, trades, initial_capital, state)

    # 6. 复盘用 K 线:只含有交易的标的,截断到 [start,end](前端 markPoint 标买卖点)
    traded_codes = sorted({t.get("code", "") for t in trades if t.get("code")})
    bars_by_code: dict[str, list[dict]] = {}
    for code in traded_codes:
        idx = bars_by.get(code)
        if not idx:
            continue
        bars_by_code[code] = [
            {
                "date": d, "open": float(b["open"]), "high": float(b["high"]),
                "low": float(b["low"]), "close": float(b["close"]),
                "volume": float(b.get("volume") or 0),
            }
            for d, b in sorted(idx.items()) if start <= d <= end
        ]
    return {
        "equity_curve": equity_curve,
        "trades": trades[-2000:],  # 最多返 2000 条明细
        "stats": stats,
        "backtest_config": {"top_n": top_n, "risk_pct": risk_pct, "max_pos_pct": max_pos_pct,
            "max_positions": max_positions, "max_total_pos_pct": max_total_pos_pct,
            "slippage_bps": slippage_bps, "lookahead_bias_guard": True},
        "n_days": len(trading_dates),
        "n_codes_used": len(bars_by),
        "bars_by_code": bars_by_code,  # 复盘用 K 线(有交易的标的)
        "summary": (
            f"{start} ~ {end} | {len(trading_dates)} 交易日 | "
            f"本金 {initial_capital:.0f} -> {stats.get('final_equity', 0):.0f} "
            f"({stats.get('total_return_pct', 0):+.2f}%) | "
            f"回撤 {stats.get('max_drawdown_pct', 0):.2f}% | "
            f"夏普 {stats.get('sharpe', 0):.2f} | "
            f"胜率 {stats.get('win_rate_pct', 0):.0f}% | "
            f"{stats.get('n_trades', 0)} 笔"
        ),
    }


def _rank_candidates(score_by: dict[str, dict[str, float]], asof_date: str | None, top_n: int) -> list[tuple[str, float]]:
    """仅按已完成交易日的信号排序；无 as-of 日时返回空列表。"""
    if not asof_date:
        return []
    ranked = []
    for code, scores in score_by.items():
        try:
            score = float(scores.get(asof_date))
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(score):
            ranked.append((code, score))
    ranked.sort(key=lambda item: (-item[1], item[0]))
    return ranked[:top_n]


# ──────────────────────────── momentum 评分映射 ────────────────────────────

def _momentum_score_map(bars: list[dict], bench: list[dict]) -> dict[str, float]:
    """compute_momentum 一次算完,返回 {date: score}。"""
    try:
        from quantforge.analysis.momentum import compute_momentum
        res = compute_momentum(bars, benchmark_bars=bench or None)
        scores = res.get("score") or []
        if not scores:
            return {}
        return {bars[i]["date"]: scores[i] for i in range(len(scores))}
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"backtest momentum failed: {exc}")
        return {}


def _nearest_bar(idx: dict[str, dict], date: str) -> dict | None:
    """idx 中找 ≤date 的最近 bar(carry forward)。"""
    if not idx:
        return None
    if date in idx:
        return idx[date]
    earlier = [d for d in idx if d <= date]
    if not earlier:
        return None
    return idx[max(earlier)]


def _load_names(codes: list[str]) -> dict[str, str]:
    """批量取股票名(失败降级空)。"""
    try:
        names = db_cache.get_all_names() or {}
        return {c: names.get(c) or names.get(c.lstrip("SHshSZsz")) or "" for c in codes}
    except Exception:
        return {c: "" for c in codes}


# ──────────────────────────── 统计 ────────────────────────────

def _compute_stats(equity_curve: list[dict], trades: list[dict],
                   initial: float, state: dict) -> dict:
    eqs = [e["equity"] for e in equity_curve] if equity_curve else [initial]
    final = eqs[-1]
    total_return = (final - initial) / initial if initial else 0.0

    # 最大回撤
    peak = eqs[0]
    max_dd = 0.0
    for e in eqs:
        peak = max(peak, e)
        if peak > 0:
            max_dd = min(max_dd, (e - peak) / peak)
    max_dd = abs(max_dd)

    # 日收益风险指标：Sharpe、Sortino、年化波动率、CAGR、Calmar。
    import statistics
    rets = [(eqs[i] - eqs[i - 1]) / eqs[i - 1]
            for i in range(1, len(eqs)) if eqs[i - 1] > 0]
    mu = statistics.mean(rets) if rets else 0.0
    sd = statistics.pstdev(rets) if len(rets) > 1 else 0.0
    sharpe = (mu / sd) * (252 ** 0.5) if sd > 0 else 0.0
    annualized_vol = sd * (252 ** 0.5)
    downside = [min(r, 0.0) ** 2 for r in rets]
    downside_dev = (sum(downside) / len(downside)) ** 0.5 if downside else 0.0
    sortino = (mu / downside_dev) * (252 ** 0.5) if downside_dev > 0 else 0.0
    cagr = ((final / initial) ** (252 / len(rets)) - 1) if rets and initial > 0 and final > 0 else 0.0
    calmar = cagr / max_dd if max_dd > 0 else 0.0

    # 胜率(卖单)
    sells = [t for t in trades if t.get("side") == "sell"]
    wins = [t for t in sells if t.get("realized_pnl", 0) > 0]
    losses = [t for t in sells if t.get("realized_pnl", 0) <= 0]
    n_sells = len(sells)
    win_rate = len(wins) / n_sells if n_sells else 0.0
    sum_win = sum(t["realized_pnl"] for t in wins)
    sum_loss = abs(sum(t["realized_pnl"] for t in losses))
    profit_factor = sum_win / sum_loss if sum_loss > 0 else (float("inf") if sum_win > 0 else 0.0)
    avg_win = sum_win / len(wins) if wins else 0.0
    avg_loss = -sum_loss / len(losses) if losses else 0.0

    return {
        "initial_capital": round(initial, 2),
        "final_equity": round(final, 2),
        "total_return_pct": round(total_return * 100, 2),
        "max_drawdown_pct": round(max_dd * 100, 2),
        "sharpe": round(sharpe, 3),
        "sortino": round(sortino, 3),
        "cagr_pct": round(cagr * 100, 2),
        "annualized_volatility_pct": round(annualized_vol * 100, 2),
        "calmar": round(calmar, 3),
        "win_rate_pct": round(win_rate * 100, 1),
        "n_trades": len(trades),
        "n_buys": len([t for t in trades if t.get("side") == "buy"]),
        "n_sells": n_sells,
        "avg_win": round(avg_win, 2),
        "avg_loss": round(avg_loss, 2),
        "expectancy_per_sell": round(sum(t.get("realized_pnl", 0) for t in sells) / n_sells, 2) if n_sells else 0.0,
        "gross_profit": round(sum_win, 2),
        "gross_loss": round(sum_loss, 2),
        "profit_factor": round(profit_factor, 2) if profit_factor != float("inf") else None,
        "n_open_positions": len(state.get("positions", {})),
        "realized_pnl": round(state.get("realized_pnl", 0.0), 2),
    }
