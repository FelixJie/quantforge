"""虚拟盘账本:组合状态 + 买卖执行 + 盈亏 + 交易流水。

自建轻量账本(不复用 PortfolioManager/PaperGateway),理由见模块 ``live.py`` 顶部。
状态与流水存 ``cache_entries``(category="quant_paper");市价成交、含 A 股费用
(佣金 0.01% 最低 5 元 + 卖方印花税 0.05%)。仓位用风险等额 sizing。

**T+1 约束**:A 股当日买入不可当日卖出。每个仓位按 lot 批次记录买入日期,
``_available_volume`` 只统计 date < today 的 lot;卖出 FIFO 从可卖 lot 扣减。
旧仓位(无 ``lots`` 字段)由 ``_migrate_position`` 自动迁移为单 lot,默认可卖。

**历史记录**:每日收盘快照(权益曲线,存 ``quant:paper:snapshots``)+ 交易流水
长期存档(``_MAX_TRADES``=5000)。快照幂等(每日一条),最多留 730 条(2 年)。

状态结构::

    {
      "started_at","status"("running"|"stopped"),"updated_at",
      "initial_capital": 1_000_000,
      "cash": float,
      "positions": {code: {code,name,volume,avg_price,entry_date,
                            stop_price,target_price,entry_reason,sources,
                            lots:[{date,volume,price}]}},
      "realized_pnl": float,
    }
"""

from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import json
import math
import uuid
from typing import Any
from zoneinfo import ZoneInfo

from loguru import logger

# A 股交易费用(虚拟盘模拟真实成本)
COMMISSION_RATE = 0.0001   # 佣金 0.01%
COMMISSION_MIN = 5.0      # 佣金最低 5 元
STAMP_DUTY = 0.0005       # 印花税 0.05%(仅卖出)
LOT = 100                 # A 股最小一手

_TTL = 365 * 86400
_CATEGORY = "quant_paper"
_PORTFOLIO_KEY = "quant:paper:portfolio"
_TRADES_KEY = "quant:paper:trades"
_MAX_TRADES = 5000          # 交易流水长期存档(原 500)

# 每日快照(权益曲线 + 历史记录)
_SNAPSHOTS_KEY = "quant:paper:snapshots"
_SNAP_TTL = 3650 * 86400     # 10 年
_MAX_SNAPSHOTS = 730         # 最多 2 年

DEFAULT_CAPITAL = 1_000_000.0
DEFAULT_RISK_PCT = 0.01      # 单笔风险 = 权益 × 1%
DEFAULT_MAX_POS_PCT = 0.10   # 单票上限
_SHANGHAI = ZoneInfo("Asia/Shanghai")


def _now_cn() -> _dt.datetime:
    """账本时间统一使用 A 股交易所时区。"""
    return _dt.datetime.now(_SHANGHAI)


def _today_cn() -> str:
    return _now_cn().date().isoformat()


def _finite_positive(value: Any) -> bool:
    try:
        return math.isfinite(float(value)) and float(value) > 0
    except (TypeError, ValueError, OverflowError):
        return False


# ──────────────────────────── 费用 ────────────────────────────

def _commission(turnover: float) -> float:
    """佣金:成交额×0.01%,最低 5 元。"""
    return max(turnover * COMMISSION_RATE, COMMISSION_MIN)

def _stamp_duty(turnover: float) -> float:
    """卖方印花税:成交额×0.05%。"""
    return turnover * STAMP_DUTY


# ──────────────────────────── 持久化 ────────────────────────────

def load_portfolio() -> dict | None:
    from quantforge.data.storage import db_cache
    state = db_cache.get(_PORTFOLIO_KEY, _TTL)
    if state:
        # 迁移旧仓位(无 lots 字段)-> 单 lot,默认可卖
        for pos in state.get("positions", {}).values():
            _migrate_position(pos)
    return state

def save_portfolio(state: dict) -> None:
    from quantforge.data.storage import db_cache
    state["updated_at"] = _now_cn().isoformat(timespec="seconds")
    db_cache.set(_PORTFOLIO_KEY, state, _TTL, _CATEGORY)

def update_portfolio_fields(**fields: Any) -> dict | None:
    """在数据库事务内合并运行状态字段，避免旧快照覆盖刚成交的持仓。"""
    allowed = {"status", "risk_halt"}
    if not fields or not set(fields).issubset(allowed):
        return None
    if "status" in fields and fields["status"] not in {"running", "stopped"}:
        return None
    if "risk_halt" in fields and fields["risk_halt"] is not None:
        if not isinstance(fields["risk_halt"], str) or not fields["risk_halt"]:
            return None

    from quantforge.data.storage import db_cache
    key = f"portfolio-fields:{uuid.uuid4().hex}"
    fingerprint = hashlib.sha256(
        json.dumps(fields, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    def mutate(current: dict) -> tuple[dict, dict | None]:
        latest = current.get(_PORTFOLIO_KEY)
        if not isinstance(latest, dict):
            return {}, None
        updated = copy.deepcopy(latest)
        updated.update(fields)
        updated["updated_at"] = _now_cn().isoformat(timespec="seconds")
        return {_PORTFOLIO_KEY: updated}, {"updated_fields": sorted(fields)}

    try:
        outcome = db_cache.atomic_update_json(
            [_PORTFOLIO_KEY], mutate,
            idempotency_key=key, request_hash=fingerprint,
            ttl_seconds=_TTL, category=_CATEGORY,
            event_type="portfolio_status",
            event_payload={"fields": fields},
        )
    except Exception as exc:
        logger.exception(f"paper.update_portfolio_fields failed: {exc}")
        return None
    if outcome.get("status") == "applied":
        return outcome.get("records", {}).get(_PORTFOLIO_KEY)
    if outcome.get("status") == "duplicate":
        return db_cache.get(_PORTFOLIO_KEY, _TTL)
    return None



def recover_order_ledger() -> dict:
    """启动恢复检查：验证订单事件日志、幂等账本及当前组合账本的一致性。

    SQLite 将持仓、交易流水、幂等结果和订单事件写在同一事务中；
    因此崩溃恢复采取校验/告警，不根据不完整事件猜测或重放成交。
    """
    from quantforge.data.storage import db_cache

    event_audit = db_cache.audit_quant_order_events()
    state = load_portfolio()
    portfolio_issues = audit_portfolio(state) if isinstance(state, dict) else []
    report = {
        "ok": bool(event_audit.get("ok")) and not portfolio_issues,
        "event_ledger": event_audit,
        "portfolio_issues": portfolio_issues,
        "portfolio_present": isinstance(state, dict),
        "recovery_mode": "verify_only",
    }
    if not report["ok"]:
        logger.error(f"paper.recovery: ledger integrity check failed: {report}")
    else:
        logger.info(
            "paper.recovery: event ledger verified "
            f"({event_audit.get('event_count', 0)} events, "
            f"{event_audit.get('legacy_unclassified', 0)} legacy entries)"
        )
    return report



def load_trades() -> list[dict]:
    from quantforge.data.storage import db_cache
    return db_cache.get(_TRADES_KEY, _TTL) or []

def _append_trade(trade: dict) -> None:
    from quantforge.data.storage import db_cache
    trades = load_trades()
    trades.append(trade)
    if len(trades) > _MAX_TRADES:
        trades = trades[-_MAX_TRADES:]
    db_cache.set(_TRADES_KEY, trades, _TTL, _CATEGORY)


# ──────────────────────────── 快照存储 ────────────────────────────

def load_snapshots() -> list[dict]:
    from quantforge.data.storage import db_cache
    return db_cache.get(_SNAPSHOTS_KEY, _SNAP_TTL) or []

def _save_snapshots(snaps: list[dict]) -> None:
    from quantforge.data.storage import db_cache
    db_cache.set(_SNAPSHOTS_KEY, snaps, _SNAP_TTL, _CATEGORY)


# ──────────────────────────── T+1 lot 管理 ────────────────────────────

def _migrate_position(pos: dict) -> None:
    """旧仓位(无 lots)迁移为单 lot。date 取 entry_date 或远古日期(默认可卖)。"""
    if pos.get("lots"):
        return
    pos["lots"] = [{
        "date": pos.get("entry_date") or "2000-01-01",
        "volume": int(pos.get("volume", 0) or 0),
        "price": float(pos.get("avg_price", 0) or 0),
    }]

def _available_volume(pos: dict, today_str: str | None = None) -> int:
    """T+1 可卖股数 = sum(date < today 的 lot volume)。无 lot 视为全部可卖。"""
    today_str = today_str or _today_cn()
    lots = pos.get("lots") or []
    if not lots:
        return int(pos.get("volume", 0) or 0)
    return sum(int(l.get("volume", 0) or 0) for l in lots if l.get("date", "") < today_str)


# ──────────────────────────── 初始化/重置 ────────────────────────────

def init_portfolio(capital: float = DEFAULT_CAPITAL, status: str = "running") -> dict:
    """初始化/重置组合:清空持仓与流水,现金=本金。"""
    state = {
        "started_at": _now_cn().isoformat(timespec="seconds"),
        "portfolio_id": uuid.uuid4().hex,
        "status": status,
        "initial_capital": float(capital),
        "cash": float(capital),
        "positions": {},
        "realized_pnl": 0.0,
        "updated_at": _now_cn().isoformat(timespec="seconds"),
    }
    # 组合与空流水必须同事务重置，避免重置中断后出现旧交易历史。
    from quantforge.data.storage import db_cache
    set_many = getattr(db_cache, "set_many", None)
    if not callable(set_many) or not set_many([
        (_PORTFOLIO_KEY, state, _TTL, _CATEGORY),
        (_TRADES_KEY, [], _TTL, _CATEGORY),
    ]):
        raise RuntimeError("paper portfolio reset failed: atomic storage unavailable")
    return state


# ──────────────────────────── 权益/盈亏 ────────────────────────────

def position_value(pos: dict, price: float) -> float:
    return pos["volume"] * price

def equity(state: dict, prices: dict[str, float]) -> float:
    """总权益 = 现金 + 持仓市值。prices: {code: current_price}。"""
    mv = 0.0
    for code, pos in state.get("positions", {}).items():
        p = prices.get(code)
        if p:
            mv += position_value(pos, p)
    return state["cash"] + mv

def unrealized_pnl(state: dict, prices: dict[str, float]) -> float:
    """未实现盈亏 = sum((现价-均价)×持仓)。"""
    pnl = 0.0
    for code, pos in state.get("positions", {}).items():
        p = prices.get(code)
        if p and pos["volume"]:
            pnl += (p - pos["avg_price"]) * pos["volume"]
    return round(pnl, 2)

def total_pnl_pct(state: dict, prices: dict[str, float]) -> float:
    init = state.get("initial_capital") or DEFAULT_CAPITAL
    if init <= 0:
        return 0.0
    return round((equity(state, prices) - init) / init * 100, 2)


# ──────────────────────────── 仓位 sizing ────────────────────────────

def compute_volume(
    equity_val: float,
    buy_price: float,
    stop_price: float,
    cash: float,
    risk_pct: float = DEFAULT_RISK_PCT,
    max_pos_pct: float = DEFAULT_MAX_POS_PCT,
) -> int:
    """风险等额 sizing:volume = floor(风险预算/(买-止)/LOT)*LOT。

    约束:cost ≤ 现金×0.95(留 5% 缓冲);仓位市值 ≤ 权益×max_pos_pct;round 到手。
    无效(止损≥买价/算出<1手)返回 0。
    """
    values = (equity_val, buy_price, stop_price, cash, risk_pct, max_pos_pct)
    try:
        if not all(math.isfinite(float(v)) for v in values):
            return 0
    except (TypeError, ValueError, OverflowError):
        return 0
    if equity_val <= 0 or cash <= 0 or buy_price <= 0 or stop_price <= 0:
        return 0
    if stop_price >= buy_price or not 0 < risk_pct <= 0.05 or not 0 < max_pos_pct <= 1:
        return 0
    risk_budget = equity_val * risk_pct
    risk_per_share = buy_price - stop_price
    raw = risk_budget / risk_per_share
    volume = int(math.floor(raw / LOT) * LOT)
    if volume < LOT:
        return 0
    # 现金约束(留 5% 缓冲 + 佣金)
    max_by_cash = int(math.floor(cash * 0.95 / (buy_price * (1 + COMMISSION_RATE))) / LOT) * LOT
    # 单票上限
    max_by_pos = int(math.floor(equity_val * max_pos_pct / buy_price) / LOT) * LOT
    volume = min(volume, max_by_cash, max_by_pos)
    return volume if volume >= LOT else 0


# ──────────────────────────── 买卖执行 ────────────────────────────

def _apply_buy(
    state: dict,
    code: str,
    name: str,
    price: float,
    levels: dict,
    sources: list[str] | None = None,
    reason: str = "breakout",
    volume: int | None = None,
    risk_pct: float = DEFAULT_RISK_PCT,
    max_pos_pct: float = DEFAULT_MAX_POS_PCT,
    date_str: str | None = None,
) -> dict | None:
    """买入核心(无持久化):改 state + 追加 lot + 返 trade,不写库。

    ``date_str`` 指定 lot 日期(回测用);默认今日(live 用)。
    """
    if not isinstance(code, str) or not code.strip() or not _finite_positive(price):
        return None
    if not isinstance(levels, dict):
        return None
    stop = levels.get("stop")
    if not _finite_positive(stop) or float(stop) >= float(price):
        return None
    eq = equity(state, {code: price})
    if volume is None:
        volume = compute_volume(eq, price, levels.get("stop", price),
                                state["cash"], risk_pct, max_pos_pct)
    if isinstance(volume, bool) or not isinstance(volume, int) or volume < LOT or volume % LOT:
        return None

    turnover = price * volume
    if not math.isfinite(turnover):
        return None
    cost = turnover + _commission(turnover)
    if not math.isfinite(float(state.get("cash", 0))) or cost > state["cash"]:
        return None

    state["cash"] = round(state["cash"] - cost, 2)
    today = date_str or _today_cn()
    new_lot = {"date": today, "volume": volume, "price": round(price, 3)}
    # 更新持仓(加权均价 + lot 追加)
    pos = state["positions"].get(code)
    if pos and pos["volume"] > 0:
        new_vol = pos["volume"] + volume
        pos["avg_price"] = round((pos["avg_price"] * pos["volume"] + price * volume) / new_vol, 3)
        pos["volume"] = new_vol
        # levels 以最新为准
        pos["stop_price"] = levels.get("stop", pos.get("stop_price"))
        pos["target_price"] = levels.get("target", pos.get("target_price"))
        _migrate_position(pos)  # 旧仓位补 lots
        pos["lots"].append(new_lot)
    else:
        state["positions"][code] = {
            "code": code, "name": name or "",
            "volume": volume, "avg_price": round(price, 3),
            "entry_date": today,
            "stop_price": levels.get("stop"),
            "target_price": levels.get("target"),
            "entry_reason": reason,
            "sources": sources or [],
            "lots": [new_lot],
        }
    return {
        "ts": _now_cn().isoformat(timespec="seconds"),
        "date": today,
        "code": code, "name": name or "",
        "side": "buy", "price": round(price, 3), "volume": volume,
        "reason": reason, "realized_pnl": 0.0,
        "cash_after": state["cash"],
    }


def _execute_order_atomic(
    state: dict,
    *,
    side: str,
    request: dict,
    idempotency_key: str | None,
    apply_order: Any,
) -> dict | None:
    """在 SQLite 写锁内读取最新账本、执行订单、写入组合/流水及幂等记录。"""
    from quantforge.data.storage import db_cache

    atomic_update = getattr(db_cache, "atomic_update_json", None)
    if not callable(atomic_update):
        logger.error("paper: storage backend lacks atomic_update_json; refusing execution")
        return None

    key = idempotency_key or uuid.uuid4().hex
    fingerprint = hashlib.sha256(
        json.dumps(request, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                   default=str).encode("utf-8")
    ).hexdigest()

    def mutate(current: dict) -> tuple[dict, dict | None]:
        latest = current.get(_PORTFOLIO_KEY)
        if not isinstance(latest, dict):
            return {}, None
        working = copy.deepcopy(latest)
        for position in working.get("positions", {}).values():
            if isinstance(position, dict):
                _migrate_position(position)
        if side == "buy" and working.get("risk_halt"):
            logger.warning("paper: risk halt is active; refusing new entries")
            return {}, None
        if audit_portfolio(working):
            logger.error("paper: ledger audit failed before order; refusing mutation")
            return {}, None
        trade = apply_order(working)
        if trade is None:
            return {}, None
        trades = current.get(_TRADES_KEY) or []
        if not isinstance(trades, list):
            logger.error("paper: trade history malformed; refusing order")
            return {}, None
        updated_trades = [*trades, trade]
        if len(updated_trades) > _MAX_TRADES:
            updated_trades = updated_trades[-_MAX_TRADES:]
        working["updated_at"] = _now_cn().isoformat(timespec="seconds")
        return {
            _PORTFOLIO_KEY: working,
            _TRADES_KEY: updated_trades,
        }, trade

    try:
        outcome = atomic_update(
            [_PORTFOLIO_KEY, _TRADES_KEY],
            mutate,
            idempotency_key=key,
            request_hash=fingerprint,
            ttl_seconds=_TTL,
            category=_CATEGORY,
            event_type="order",
            event_payload={"side": side, **request},
        )
    except Exception as exc:
        logger.exception(f"paper.{side}: atomic execution failed: {exc}")
        return None

    status = outcome.get("status")
    if status == "applied":
        committed = outcome.get("records", {}).get(_PORTFOLIO_KEY)
        if isinstance(committed, dict):
            state.clear()
            state.update(copy.deepcopy(committed))
        return outcome.get("result")
    if status == "duplicate":
        # A retry after a lost response returns the original fill without replaying it.
        latest = db_cache.get(_PORTFOLIO_KEY, _TTL)
        if isinstance(latest, dict):
            state.clear()
            state.update(latest)
        result = outcome.get("result")
        if isinstance(result, dict):
            return {**result, "_idempotent_replay": True}
        return None
    if status == "conflict":
        logger.error(f"paper.{side}: idempotency key reused with different order payload")
    elif status == "rejected":
        logger.debug(f"paper.{side}: order rejected by validation or risk controls")
    return None


def execute_buy(
    state: dict,
    code: str,
    name: str,
    price: float,
    levels: dict,
    sources: list[str] | None = None,
    reason: str = "breakout",
    volume: int | None = None,
    risk_pct: float = DEFAULT_RISK_PCT,
    max_pos_pct: float = DEFAULT_MAX_POS_PCT,
    idempotency_key: str | None = None,
    max_total_pos_pct: float | None = None,
    portfolio_prices: dict[str, float] | None = None,
    max_positions: int | None = None,
) -> dict | None:
    """市价买入；提供稳定 idempotency_key，可在事务内复核组合约束。"""
    request = {
        "side": "buy", "code": code, "name": name, "price": price,
        "levels": levels, "sources": sources or [], "reason": reason,
        "volume": volume, "risk_pct": risk_pct, "max_pos_pct": max_pos_pct,
        "max_total_pos_pct": max_total_pos_pct, "max_positions": max_positions,
    }

    def apply_buy(working: dict) -> dict | None:
        positions = working.get("positions", {})
        if max_positions is not None and max_positions > 0:
            if code not in positions and len(positions) >= max_positions:
                return None
        if max_total_pos_pct is not None:
            if not _finite_positive(max_total_pos_pct) or max_total_pos_pct > 1:
                return None
            prices = dict(portfolio_prices or {})
            prices[code] = price
            if any(held not in prices or not _finite_positive(prices[held]) for held in positions):
                return None
            current_equity = equity(working, prices)
            if not _finite_positive(current_equity):
                return None
            current_exposure = sum(
                float(pos.get("volume", 0)) * float(prices[held])
                for held, pos in positions.items()
            )
            proposed_volume = volume
            if proposed_volume is None:
                proposed_volume = compute_volume(
                    current_equity, price, levels.get("stop", price),
                    working.get("cash", 0), risk_pct, max_pos_pct,
                )
            if (
                isinstance(proposed_volume, bool)
                or not isinstance(proposed_volume, int)
                or proposed_volume < LOT
                or current_exposure + proposed_volume * price
                > current_equity * max_total_pos_pct
            ):
                return None
        return _apply_buy(
            working, code, name, price, levels, sources, reason,
            volume, risk_pct, max_pos_pct,
        )

    trade = _execute_order_atomic(
        state, side="buy", request=request, idempotency_key=idempotency_key,
        apply_order=apply_buy,
    )
    if trade:
        logger.info(
            f"paper.buy {code} {trade['volume']}@{price} reason={reason} "
            f"cash={state['cash']:.0f}"
        )
    return trade


def _apply_sell(
    state: dict,
    code: str,
    price: float,
    reason: str = "signal",
    volume: int | None = None,
    date_str: str | None = None,
) -> dict | None:
    """卖出核心(无持久化):T+1 lot FIFO 扣减 + 返 trade,不写库。

    ``date_str`` 指定当日(回测用,决定哪些 lot 解冻);默认今日。
    """
    pos = state.get("positions", {}).get(code)
    if not pos or not _finite_positive(pos.get("volume")) or not _finite_positive(price):
        return None
    _migrate_position(pos)
    audit_issues = audit_portfolio(state)
    if audit_issues:
        logger.error(f"paper.sell {code}: ledger audit failed: {audit_issues}")
        return None
    today = date_str or _today_cn()
    avail = _available_volume(pos, today)
    if avail <= 0:
        return None  # T+1 全冻结
    lot_total = sum(int(l.get("volume", 0) or 0) for l in pos["lots"])
    if lot_total != int(pos["volume"]):
        logger.error(f"paper.sell {code}: lot/position volume mismatch; refusing mutation")
        return None
    if volume is None:
        want = avail
    elif isinstance(volume, bool) or not isinstance(volume, int) or volume <= 0:
        return None
    else:
        want = volume
    sell_vol = min(want, avail)
    if sell_vol <= 0 or (sell_vol % LOT and sell_vol != avail):
        return None
    t1_partial = sell_vol < want  # 因 T+1 截断为部分仓
    # FIFO 成本按真实 lot 计算；先完整验证可卖 lot，再开始修改状态。
    eligible = [lot for lot in pos["lots"] if lot.get("date", "") < today]
    if sum(int(lot.get("volume", 0) or 0) for lot in eligible) < sell_vol:
        return None
    if any(not _finite_positive(lot.get("price")) for lot in eligible):
        logger.error(f"paper.sell {code}: invalid lot price; refusing mutation")
        return None
    remaining = sell_vol
    cost_basis = 0.0
    for lot in pos["lots"]:
        if remaining <= 0:
            break
        if lot.get("date", "") >= today:
            continue
        lot_volume = int(lot["volume"])
        take = min(lot_volume, remaining)
        cost_basis += float(lot["price"]) * take
        lot["volume"] = lot_volume - take
        remaining -= take
    if remaining:
        return None
    pos["lots"] = [lot for lot in pos["lots"] if int(lot.get("volume", 0)) > 0]
    turnover = price * sell_vol
    proceeds = turnover - _commission(turnover) - _stamp_duty(turnover)
    realized = turnover - cost_basis
    state["cash"] = round(state["cash"] + proceeds, 2)
    state["realized_pnl"] = round(state.get("realized_pnl", 0.0) + realized, 2)
    pos["volume"] -= sell_vol
    if pos["volume"] <= 0:
        del state["positions"][code]
    else:
        remaining_volume = sum(int(lot["volume"]) for lot in pos["lots"])
        if remaining_volume != pos["volume"]:
            logger.error(f"paper.sell {code}: post-sell lot reconciliation failed")
            return None
        remaining_cost = sum(float(lot["price"]) * int(lot["volume"]) for lot in pos["lots"])
        pos["avg_price"] = round(remaining_cost / remaining_volume, 3)
        pos["entry_date"] = min(lot["date"] for lot in pos["lots"])
    return {
        "ts": _now_cn().isoformat(timespec="seconds"),
        "date": today,
        "code": code, "name": pos.get("name", ""),
        "side": "sell", "price": round(price, 3), "volume": sell_vol,
        "reason": reason, "realized_pnl": round(realized, 2),
        "cash_after": state["cash"],
        "t1_partial": t1_partial,
    }


def execute_sell(
    state: dict,
    code: str,
    price: float,
    reason: str = "signal",
    volume: int | None = None,
    idempotency_key: str | None = None,
) -> dict | None:
    """市价卖出；提供稳定 idempotency_key 可安全重试。"""
    request = {
        "side": "sell", "code": code, "price": price,
        "reason": reason, "volume": volume,
    }
    trade = _execute_order_atomic(
        state, side="sell", request=request, idempotency_key=idempotency_key,
        apply_order=lambda working: _apply_sell(working, code, price, reason, volume),
    )
    if trade:
        logger.info(
            f"paper.sell {code} {trade['volume']}@{price} reason={reason} "
            f"pnl={trade['realized_pnl']:.0f}"
            f"{' [T+1 partial]' if trade.get('t1_partial') else ''}"
        )
    return trade



def audit_portfolio(state: dict, *, tolerance: float = 0.01) -> list[str]:
    """只读检查账本关键不变量；返回问题列表，不自动篡改持仓或流水。"""
    issues: list[str] = []
    try:
        cash = float(state.get("cash"))
        if not math.isfinite(cash) or cash < 0:
            issues.append("invalid_cash")
    except (TypeError, ValueError, OverflowError):
        issues.append("invalid_cash")

    positions = state.get("positions")
    if not isinstance(positions, dict):
        return issues + ["invalid_positions_container"]

    for code, pos in positions.items():
        if not isinstance(pos, dict):
            issues.append(f"{code}:invalid_position")
            continue
        try:
            volume = int(pos.get("volume", 0))
            avg_price = float(pos.get("avg_price"))
            lots = pos.get("lots")
            if volume <= 0 or volume % LOT:
                issues.append(f"{code}:invalid_position_volume")
            if not math.isfinite(avg_price) or avg_price <= 0:
                issues.append(f"{code}:invalid_average_price")
            if not isinstance(lots, list) or not lots:
                issues.append(f"{code}:missing_lots")
                continue
            lot_volume = 0
            lot_cost = 0.0
            for lot in lots:
                lv = int(lot.get("volume", 0))
                lp = float(lot.get("price"))
                if lv <= 0 or lv % LOT or not _finite_positive(lp):
                    issues.append(f"{code}:invalid_lot")
                    continue
                if not lot.get("date"):
                    issues.append(f"{code}:missing_lot_date")
                lot_volume += lv
                lot_cost += lv * lp
            if lot_volume != volume:
                issues.append(f"{code}:lot_volume_mismatch")
            if lot_volume and abs(lot_cost / lot_volume - avg_price) > tolerance:
                issues.append(f"{code}:average_cost_mismatch")
        except (TypeError, ValueError, OverflowError, AttributeError):
            issues.append(f"{code}:malformed_position")
    return issues


# ──────────────────────────── 汇总 ────────────────────────────

def summary(state: dict, prices: dict[str, float]) -> dict:
    """组合汇总(前端直接用)。"""
    positions = []
    today = _today_cn()
    for code, pos in state.get("positions", {}).items():
        p = prices.get(code)
        upnl = (p - pos["avg_price"]) * pos["volume"] if p and pos["volume"] else 0.0
        _migrate_position(pos)
        avail = _available_volume(pos, today)
        positions.append({
            "code": code, "name": pos.get("name", ""),
            "volume": pos["volume"], "avg_price": pos["avg_price"],
            "available_volume": avail,
            "current_price": p, "stop_price": pos.get("stop_price"),
            "target_price": pos.get("target_price"),
            "entry_date": pos.get("entry_date"),
            "market_value": round(pos["volume"] * p, 2) if p else None,
            "unrealized_pnl": round(upnl, 2) if p else None,
            "unrealized_pnl_pct": round(upnl / (pos["avg_price"] * pos["volume"]) * 100, 2)
                if p and pos["volume"] and pos["avg_price"] else None,
            "sources": pos.get("sources", []),
        })
    eq = equity(state, prices)
    init = state.get("initial_capital") or DEFAULT_CAPITAL
    return {
        "status": state.get("status", "stopped"),
        "started_at": state.get("started_at"),
        "updated_at": state.get("updated_at"),
        "initial_capital": init,
        "cash": round(state.get("cash", 0.0), 2),
        "equity": round(eq, 2),
        "realized_pnl": round(state.get("realized_pnl", 0.0), 2),
        "unrealized_pnl": unrealized_pnl(state, prices),
        "total_pnl": round(eq - init, 2),
        "total_pnl_pct": round((eq - init) / init * 100, 2) if init else 0.0,
        "n_positions": len(positions),
        "positions": positions,
        "n_trades": len(load_trades()),
    }


# ──────────────────────────── 每日快照(权益曲线) ────────────────────────────

def take_snapshot(state: dict, prices: dict[str, float]) -> dict:
    """构建当日组合快照(权益曲线一个点)。"""
    today = _today_cn()
    eq = equity(state, prices)
    init = state.get("initial_capital") or DEFAULT_CAPITAL
    upnl = unrealized_pnl(state, prices)
    positions = []
    for code, pos in state.get("positions", {}).items():
        p = prices.get(code)
        _migrate_position(pos)
        positions.append({
            "code": code, "name": pos.get("name", ""),
            "volume": pos["volume"], "avg_price": pos["avg_price"],
            "available_volume": _available_volume(pos, today),
            "current_price": p,
            "market_value": round(pos["volume"] * p, 2) if p else None,
        })
    return {
        "date": today,
        "ts": _now_cn().isoformat(timespec="seconds"),
        "equity": round(eq, 2),
        "cash": round(state.get("cash", 0.0), 2),
        "n_positions": len(positions),
        "realized_pnl": round(state.get("realized_pnl", 0.0), 2),
        "unrealized_pnl": round(upnl, 2),
        "total_pnl": round(eq - init, 2),
        "total_pnl_pct": round((eq - init) / init * 100, 2) if init else 0.0,
        "positions": positions,
    }

def maybe_daily_snapshot(state: dict, prices: dict[str, float]) -> dict | None:
    """并发安全的每日收盘快照；同一组合/交易日只允许一个进程写入。"""
    from quantforge.data.storage import db_cache

    today = _today_cn()
    portfolio_id = state.get("portfolio_id") or state.get("started_at") or "legacy"
    idempotency_key = f"snapshot:{portfolio_id}:{today}"
    request_hash = hashlib.sha256(
        json.dumps({"portfolio_id": portfolio_id, "date": today},
                   sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    def mutate(current: dict) -> tuple[dict, dict | None]:
        latest = current.get(_PORTFOLIO_KEY)
        snapshots = current.get(_SNAPSHOTS_KEY) or []
        if not isinstance(latest, dict) or not isinstance(snapshots, list):
            return {}, None
        positions = latest.get("positions")
        if not isinstance(positions, dict):
            return {}, None
        for position in positions.values():
            if isinstance(position, dict):
                _migrate_position(position)
        if audit_portfolio(latest):
            logger.error("paper.snapshot: portfolio audit failed; refusing snapshot")
            return {}, None
        latest_id = latest.get("portfolio_id") or latest.get("started_at") or "legacy"
        if latest_id != portfolio_id:
            return {}, None
        if any(item.get("date") == today for item in snapshots if isinstance(item, dict)):
            return {
                _SNAPSHOTS_KEY: snapshots,
            }, {"skipped": True}
        held_codes = set(latest.get("positions", {}))
        if any(code not in prices or not _finite_positive(prices[code]) for code in held_codes):
            logger.warning("paper.snapshot: missing/stale holding quote; refusing incomplete snapshot")
            return {}, None
        snap = take_snapshot(latest, prices)
        updated = [*snapshots, snap]
        if len(updated) > _MAX_SNAPSHOTS:
            updated = updated[-_MAX_SNAPSHOTS:]
        return {
            _SNAPSHOTS_KEY: updated,
        }, snap

    try:
        outcome = db_cache.atomic_update_json(
            [_PORTFOLIO_KEY, _SNAPSHOTS_KEY], mutate,
            idempotency_key=idempotency_key, request_hash=request_hash,
            ttl_seconds=_SNAP_TTL, category=_CATEGORY,
            event_type="daily_snapshot",
            event_payload={"portfolio_id": portfolio_id, "date": today},
        )
    except Exception as exc:
        logger.exception(f"paper.snapshot: atomic write failed: {exc}")
        return None
    if outcome.get("status") != "applied":
        return None
    snap = outcome.get("result")
    if not isinstance(snap, dict) or snap.get("skipped"):
        return None
    logger.info(
        f"paper.snapshot: {today} equity={snap['equity']:.0f} "
        f"pnl%={snap['total_pnl_pct']} n_pos={snap['n_positions']}"
    )
    return snap

