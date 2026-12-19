"""实时决策循环:盘中轮询行情 → 应用买卖信号 → 虚拟盘成交。

不复用既有 paper stack(``PortfolioManager``/``PaperGateway``/``RealtimeDataStream``):
  - ``PaperGateway.update_quote`` 不调 ``strategy.on_bar``(实时决策链断裂)
  - ``RealtimeDataStream`` 走 AKShare 未验证;而 ``stock_quote`` 快照表由 snapshot.py
    每 30s 刷新且已被全站验证 → 直接读快照
  - 无 API 启动 session

决策规则(候选来自 quant pipeline 的 ``quant:{date}:candidates`` 缓存,当日优先、
缺失则回退最近交易日——pipeline 15:30 收盘后才写当日 key,盘中只有上一日的):
  买入: 已在候选名单 + ``buy_level <= price <= buy_level*1.03``(突破确认,不追>3%)
  卖出: ``price <= stop_price``→止损 / ``price >= target_price``→止盈
盘中时段 9:25-11:30/13:00-15:00 每 60s 一轮;非盘中只平不平开(止损止盈仍查)。
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import math
import os
from zoneinfo import ZoneInfo

from loguru import logger

from quantforge.data.storage import db_cache
from quantforge.quant import calendar as _calendar
from quantforge.quant import paper as _paper


# ──────────────────────────── 配置 ────────────────────────────

def _safe_int(key: str, default: int, minimum: int, maximum: int) -> int:
    """读取有界整数配置；非法值回退到安全默认值。"""
    raw = os.environ.get(key)
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        logger.warning(f"quant.live: invalid {key}={raw!r}; using safe default {default}")
        return default
    if not minimum <= value <= maximum:
        logger.warning(
            f"quant.live: {key}={value} outside [{minimum}, {maximum}]; "
            f"using safe default {default}"
        )
        return default
    return value


def _safe_float(key: str, default: float, minimum: float, maximum: float) -> float:
    """读取有限且有界的浮点配置；NaN/Inf/越界值均回退到安全默认值。"""
    raw = os.environ.get(key)
    if raw is None:
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        logger.warning(f"quant.live: invalid {key}={raw!r}; using safe default {default}")
        return default
    if not math.isfinite(value) or not minimum <= value <= maximum:
        logger.warning(
            f"quant.live: {key}={raw!r} outside [{minimum}, {maximum}]; "
            f"using safe default {default}"
        )
        return default
    return value


POLL_SEC = _safe_int("QF_QUANT_POLL_SEC", 60, 5, 3600)
DEFAULT_CAPITAL = _safe_float("QF_QUANT_PAPER_CAPITAL", 1_000_000.0, 1_000.0, 1e12)
RISK_PCT = _safe_float("QF_QUANT_RISK_PCT", 0.01, 0.0001, 0.05)
# 安全默认最多 10 只；显式配置范围 1-100，不再允许 0 表示无限持仓。
MAX_POSITIONS = _safe_int("QF_QUANT_MAX_POSITIONS", 10, 1, 100)
# 单票市值上限默认 10%；显式配置可在 1%-100% 之间调整。
MAX_POS_PCT = _safe_float("QF_QUANT_MAX_POS_PCT", 0.10, 0.01, 1.0)
# 组合级保护：总持仓市值不超过权益 60%，单日亏损 3%/历史峰值回撤 15% 触发开仓熔断。
MAX_TOTAL_POS_PCT = _safe_float("QF_QUANT_MAX_TOTAL_POS_PCT", 0.60, 0.10, 1.0)
MAX_DAILY_LOSS_PCT = _safe_float("QF_QUANT_MAX_DAILY_LOSS_PCT", 0.03, 0.005, 0.20)
MAX_DRAWDOWN_PCT = _safe_float("QF_QUANT_MAX_DRAWDOWN_PCT", 0.15, 0.02, 0.50)
MAX_QUOTE_AGE_SEC = _safe_int("QF_QUANT_MAX_QUOTE_AGE_SEC", 180, 30, 1800)
QUOTE_FUTURE_TOLERANCE_SEC = 30
_SHANGHAI = ZoneInfo("Asia/Shanghai")


def _kill_switch_enabled() -> bool:
    """动态读取紧急禁开仓开关；无需重启即可生效。"""
    return os.getenv("QF_QUANT_KILL_SWITCH", "0").strip().lower() in {"1", "true", "yes", "on"}


# ──────────────────────────── 时段 ────────────────────────────

def _now() -> _dt.datetime:
    """统一使用 A 股交易所时区，避免 UTC/美西服务器本地时区影响交易时段。"""
    return _dt.datetime.now(_SHANGHAI)

def is_market_open(now: _dt.datetime | None = None) -> bool:
    """盘中:工作日 9:25-11:30 或 13:00-15:00。"""
    now = now or _now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=_SHANGHAI)
    else:
        now = now.astimezone(_SHANGHAI)
    if not _calendar.is_a_share_trading_day(now.date()):
        return False
    t = now.time()
    return (_dt.time(9, 25) <= t <= _dt.time(11, 30)) or \
           (_dt.time(13, 0) <= t <= _dt.time(15, 0))

def _fresh_quote_prices(quotes: dict, now: _dt.datetime | None = None) -> dict[str, float]:
    """只接受时间戳新鲜、价格有限且为正数的行情快照。"""
    now = now or _now()
    now = now.replace(tzinfo=_SHANGHAI) if now.tzinfo is None else now.astimezone(_SHANGHAI)
    prices: dict[str, float] = {}
    for code, quote in (quotes or {}).items():
        if not isinstance(quote, dict):
            continue
        try:
            price = float(quote.get("price"))
            updated = _dt.datetime.fromisoformat(str(quote.get("updated_at") or ""))
            updated = (
                updated.replace(tzinfo=_SHANGHAI)
                if updated.tzinfo is None else updated.astimezone(_SHANGHAI)
            )
            age = (now - updated).total_seconds()
        except (TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(price) or price <= 0:
            continue
        if age < -QUOTE_FUTURE_TOLERANCE_SEC or age > MAX_QUOTE_AGE_SEC:
            continue
        prices[str(code)] = price
    return prices


def _hold_prices(state: dict) -> dict[str, float]:
    """读取持仓实时价；过期/无时间戳行情不参与估值。"""
    codes = set(state.get("positions", {}).keys())
    codes.discard(None)
    if not codes:
        return {}
    quotes = db_cache.quote_get_many(list(codes)) or {}
    return _fresh_quote_prices(quotes)


# ──────────────────────────── 候选加载 ────────────────────────────

def _load_candidates(lookback_days: int = 15) -> list[dict]:
    """读最近可用的候选缓存(当日优先,缺失则回退最近交易日)。

    pipeline 收盘后(15:30)才写当日 key,盘中当日 key 必不存在——若只读当日,
    候选恒为空、开仓分支整天不跑,虚拟盘永远不买(2026-08-20/21/24 连续 3 个
    交易日 0 买入的根因;08-19 能买是因为上午 10:40 手动触发过 pipeline)。
    回放/预测结算口径是「D 日候选(按 D 收盘价定 levels)在 D+1 突破确认买入」,
    故盘中应消费上一交易日的候选;盘中手动跑过 pipeline 则当日 key 更新,优先用。
    回看上限 15 天(覆盖长假),缓存 TTL 7 天兜底防陈旧。
    """
    d = _now().date()
    for i in range(lookback_days):
        key = f"quant:{(d - _dt.timedelta(days=i)).isoformat()}:candidates"
        data = db_cache.get(key, 7 * 86400)
        if not data:
            continue
        # cache 存的是 ranked list
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and "picks" in data:
            return data["picks"]
        return []
    return []


# ──────────────────────────── 信号决策 ────────────────────────────

def _check_sell(pos: dict, price: float) -> str | None:
    """持仓卖出信号:返回 reason 或 None。"""
    if price <= 0:
        return None
    stop = pos.get("stop_price")
    target = pos.get("target_price")
    if stop and price <= stop:
        return "stop_loss"
    if target and price >= target:
        return "take_profit"
    return None

def _check_buy(candidate: dict, price: float) -> bool:
    """候选买入信号:突破确认(buy_level ≤ price ≤ buy_level×1.03)。"""
    if price <= 0:
        return False
    levels = candidate.get("levels") or {}
    buy = levels.get("buy")
    if not buy or buy <= 0:
        return False
    return buy <= price <= buy * 1.03


# ──────────────────────────── 单轮决策 ────────────────────────────

def step_once(open_allowed: bool | None = None) -> dict:
    """单轮决策:查价→平仓信号→开仓信号。返回本轮动作汇总。

    open_allowed: 是否允许开新仓(None=按 is_market_open 判定;盘中外只平不开)。
    """
    state = _paper.load_portfolio()
    if not state or state.get("status") != "running":
        return {"status": "stopped", "actions": []}

    if open_allowed is None:
        open_allowed = is_market_open()

    candidates = _load_candidates() if open_allowed else []
    held_codes = set(state.get("positions", {}).keys())
    watch_codes = held_codes | {c.get("code") for c in candidates if c.get("code")}
    if not watch_codes:
        return {"status": "running", "actions": [], "reason": "no_codes"}

    quotes = db_cache.quote_get_many(list(watch_codes)) or {}
    prices = _fresh_quote_prices(quotes)

    actions = []

    # 1) 平仓信号(随时检查,不只盘中)
    for code in list(held_codes):
        if code not in prices:
            continue
        pos = state["positions"][code]
        reason = _check_sell(pos, prices[code])
        if reason:
            trade_date = _now().date().isoformat()
            tr = _paper.execute_sell(
                state, code, prices[code], reason=reason,
                idempotency_key=f"live:{state.get('portfolio_id') or state.get('started_at', 'legacy')}:{trade_date}:sell:{code}:{reason}",
            )
            if tr and not tr.get("_idempotent_replay"):
                actions.append({"side": "sell", **tr})
            state = _paper.load_portfolio() or state  # reload after mutate

    # 2) 开仓信号(仅盘中)。任何风险熔断只禁止新开仓，不阻断已有仓位的止损/止盈。
    if open_allowed and candidates:
        state = _paper.load_portfolio() or state
        held_codes = set(state.get("positions", {}).keys())
        n_pos = len(held_codes)
        missing_held_quotes = held_codes - prices.keys()
        halt_reason = state.get("risk_halt")
        ledger_issues = _paper.audit_portfolio(state)
        if not halt_reason and ledger_issues:
            halt_reason = "ledger_integrity:" + ",".join(ledger_issues)
            state["risk_halt"] = halt_reason
            state = _paper.update_portfolio_fields(risk_halt=halt_reason) or state
            logger.error(f"quant.live: ledger integrity halt activated: {ledger_issues}")
        if not halt_reason and _kill_switch_enabled():
            halt_reason = "operator_kill_switch"
        if not halt_reason and missing_held_quotes:
            halt_reason = "missing_or_stale_held_quotes"
        if not halt_reason:
            halt_reason = _risk_halt_reason(state, prices)
            if halt_reason:
                state["risk_halt"] = halt_reason
                state = _paper.update_portfolio_fields(risk_halt=halt_reason) or state
                logger.error(f"quant.live: risk halt activated: {halt_reason}")
        if halt_reason:
            logger.warning(f"quant.live: opening blocked: {halt_reason}")
            return {"status": "running", "actions": actions, "n_actions": len(actions),
                    "prices": len(prices), "candidates": len(candidates),
                    "risk_halt": halt_reason}
        for cand in sorted(candidates, key=lambda c: c.get("score", 0), reverse=True):
            if MAX_POSITIONS > 0 and n_pos >= MAX_POSITIONS:
                break
            code = cand.get("code")
            if not code or code in held_codes:
                continue
            price = prices.get(code)
            if not price:
                continue
            if not _check_buy(cand, price):
                continue
            levels = cand.get("levels") or {}
            if not _within_total_exposure_limit(state, prices, price, levels):
                logger.info(f"quant.live: {code} skipped (portfolio exposure cap)")
                continue
            tr = _paper.execute_buy(
                state, code, cand.get("name", ""), price,
                levels=levels, sources=cand.get("sources") or [],
                reason="breakout", risk_pct=RISK_PCT, max_pos_pct=MAX_POS_PCT,
                idempotency_key=f"live:{state.get('portfolio_id') or state.get('started_at', 'legacy')}:{_now().date().isoformat()}:buy:{code}:breakout",
                max_total_pos_pct=MAX_TOTAL_POS_PCT, portfolio_prices=prices,
                max_positions=MAX_POSITIONS,
            )
            if tr and not tr.get("_idempotent_replay"):
                actions.append({"side": "buy", **tr})
                held_codes.add(code)
                n_pos += 1
                state = _paper.load_portfolio() or state

    return {"status": "running", "actions": actions, "n_actions": len(actions),
            "prices": len(prices), "candidates": len(candidates)}


def _within_total_exposure_limit(
    state: dict, prices: dict[str, float], price: float, levels: dict
) -> bool:
    """判断拟买入后总持仓市值是否仍在权益上限内。"""
    if not math.isfinite(price) or price <= 0:
        return False
    current_equity = _paper.equity(state, prices)
    if not math.isfinite(current_equity) or current_equity <= 0:
        return False
    positions = state.get("positions", {})
    if any(code not in prices for code in positions):
        return False
    current_exposure = sum(
        positions[code].get("volume", 0) * prices[code] for code in positions
    )
    try:
        stop_price = float(levels.get("stop") or 0)
    except (TypeError, ValueError):
        return False
    estimated_volume = _paper.compute_volume(
        current_equity, price, stop_price, state.get("cash", 0), RISK_PCT, MAX_POS_PCT,
    )
    if estimated_volume < _paper.LOT:
        return False
    return current_exposure + estimated_volume * price <= current_equity * MAX_TOTAL_POS_PCT


def _risk_halt_reason(state: dict, prices: dict[str, float]) -> str | None:
    """根据已实现快照评估单日亏损和历史峰值回撤；返回熔断原因。"""
    positions = state.get("positions", {})
    if any(code not in prices for code in positions):
        return "missing_or_stale_held_quotes"
    current_equity = _paper.equity(state, prices)
    if not math.isfinite(current_equity) or current_equity <= 0:
        return "invalid_portfolio_equity"

    today = _now().date().isoformat()
    snapshots = _paper.load_snapshots() or []
    prior = [s for s in snapshots if s.get("date", "") < today and s.get("equity")]
    initial = float(state.get("initial_capital") or DEFAULT_CAPITAL)
    started_today = str(state.get("started_at") or "")[:10] == today
    day_start = (float(max(prior, key=lambda s: s["date"])["equity"])
                 if prior else (initial if started_today else None))
    peak = max([initial] + [float(s.get("equity") or 0) for s in snapshots])
    if day_start and day_start > 0 and current_equity <= day_start * (1 - MAX_DAILY_LOSS_PCT):
        loss_pct = (day_start - current_equity) / day_start
        return f"daily_loss_limit:{loss_pct:.2%}"
    if peak > 0 and current_equity <= peak * (1 - MAX_DRAWDOWN_PCT):
        drawdown = (peak - current_equity) / peak
        return f"max_drawdown_limit:{drawdown:.2%}"
    return None


# ──────────────────────────── 主循环 ────────────────────────────

def ensure_portfolio() -> dict:
    """启动时确保组合存在(不存在则初始化)。"""
    state = _paper.load_portfolio()
    if not state:
        logger.info("quant.live: portfolio 不存在,初始化")
        state = _paper.init_portfolio(DEFAULT_CAPITAL, status="running")
    return state


def _snapshot_if_due() -> None:
    """工作日 15:00 后每日一条收盘快照(权益曲线 + 历史记录)。幂等。"""
    now = _now()
    if not _calendar.is_a_share_trading_day(now.date()) or now.hour < 15:
        return
    state = _paper.load_portfolio()
    if not state or state.get("status") != "running":
        return
    prices = _hold_prices(state)
    missing = set(state.get("positions", {})) - prices.keys()
    if missing:
        logger.warning(
            f"quant.live: skip daily snapshot; missing/stale quotes for {len(missing)} holdings"
        )
        return
    _paper.maybe_daily_snapshot(state, prices)


async def run_forever() -> None:
    """盘中每 POLL_SEC 秒一轮;盘外每 5 分钟醒一次查平仓 + 收盘快照。"""
    logger.info(f"quant.live loop 启动 poll={POLL_SEC}s capital={DEFAULT_CAPITAL:.0f}")
    ensure_portfolio()
    while True:
        try:
            open_now = is_market_open()
            res = step_once(open_allowed=open_now)
            if res.get("n_actions"):
                logger.info(f"quant.live step: {res['n_actions']} actions")
            # 收盘后每日快照(权益曲线)
            if not open_now:
                _snapshot_if_due()
        except Exception:  # noqa: BLE001
            logger.exception("quant.live step error")
        sleep = POLL_SEC if open_now else 300
        await asyncio.sleep(sleep)
