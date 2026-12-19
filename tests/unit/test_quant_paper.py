"""虚拟盘账本单元测试(paper.py)。

用 dict 内存 store monkeypatch db_cache,隔离真实 DB。
覆盖:费用/sizing/买卖执行/加权均价/盈亏/重置。
"""

from __future__ import annotations

import datetime as _dt
import threading

import pytest

from quantforge.quant import live as L
from quantforge.quant import paper as P


# ──────────────────────────── fake db_cache ────────────────────────────

class _Store:
    def __init__(self):
        self.d: dict[str, object] = {}
        self.idempotency: dict[str, tuple[str, object]] = {}
        self.events: list[dict] = []
        self.lock = threading.RLock()
    def get(self, key, ttl_seconds=None):
        return self.d.get(key)
    def set(self, key, data, ttl_seconds=None, category=None):
        self.d[key] = data
        return True
    def set_many(self, entries):
        before = dict(self.d)
        try:
            for key, data, _ttl, _category in entries:
                self.d[key] = data
            return True
        except Exception:
            self.d = before
            return False
    def atomic_update_json(self, keys, updater, *, idempotency_key,
                           request_hash, ttl_seconds, category,
                           event_type="transaction", event_payload=None):
        with self.lock:
            previous = self.idempotency.get(idempotency_key)
            if previous:
                if previous[0] != request_hash:
                    return {"status": "conflict", "result": None, "records": {}}
                return {"status": "duplicate", "result": previous[1], "records": {}}
            current = {key: self.d.get(key) for key in keys}
            updates, result = updater(current)
            if result is None:
                return {"status": "rejected", "result": None, "records": {}}
            self.d.update(updates)
            self.idempotency[idempotency_key] = (request_hash, result)
            self.events.append({
                "idempotency_key": idempotency_key,
                "event_type": event_type,
                "event_payload": event_payload or {},
                "result_payload": result,
            })
            return {"status": "applied", "result": result, "records": updates}

@pytest.fixture(autouse=True)
def _patch_db(monkeypatch):
    store = _Store()
    monkeypatch.setattr("quantforge.data.storage.db_cache", store)
    # paper 内部是 `from quantforge.data.storage import db_cache` 的 lazy import,
    # monkeypatch 模块属性即可覆盖每次重新 import 拿到的对象。
    monkeypatch.setattr("quantforge.quant.paper.db_cache", store, raising=False)
    return store


def _unfreeze(state: dict, code: str) -> None:
    """把某仓位所有 lot 的 date 改成远古日期,模拟 T+1 解冻(可卖)。"""
    pos = state["positions"][code]
    P._migrate_position(pos)
    for lot in pos["lots"]:
        lot["date"] = "2000-01-01"
    P.save_portfolio(state)


# ──────────────────────────── 费用 ────────────────────────────

def test_commission_min_floor():
    # 1 手 × 5 元 = 500 元成交额 × 0.01% = 0.05 -> 最低 5 元
    assert P._commission(500) == 5.0

def test_commission_normal():
    # 1万成交额 × 0.01% = 1 元 -> 1 < 5 -> 5
    assert P._commission(10_000) == 5.0
    # 10万成交额 × 0.01% = 10 元
    assert P._commission(100_000) == pytest.approx(10.0)

def test_stamp_duty():
    assert P._stamp_duty(100_000) == pytest.approx(50.0)


# ──────────────────────────── sizing ────────────────────────────

def test_volume_basic():
    # 权益 100万,买 10 止 9.4 -> 风险 1万/股差 0.6 = 16666 股;但 max_pos 10% cap=10000
    v = P.compute_volume(1_000_000, 10.0, 9.4, 1_000_000)
    assert v == 10000  # 被 max_pos_pct(10%) 截断
    assert v % P.LOT == 0

def test_volume_risk_based_when_pos_pct_loose():
    # 放宽 max_pos 到 20% -> 风险主导 16600
    v = P.compute_volume(1_000_000, 10.0, 9.4, 1_000_000, max_pos_pct=0.20)
    assert v == 16600

def test_volume_invalid_stop_above_buy():
    assert P.compute_volume(1_000_000, 10.0, 10.5, 1_000_000) == 0

def test_volume_stop_equals_buy():
    assert P.compute_volume(1_000_000, 10.0, 10.0, 1_000_000) == 0

def test_volume_cash_cap_limits():
    # 现金只够 5000 元,买 10 元 -> 5000/10=500 股,但留 5% 缓冲 -> 0(不够 1 手上限内)
    # 实际 max_by_cash = floor(5000*0.95/10) = 475 -> 400 股 -> min(16600, 400, 100000)=400
    v = P.compute_volume(1_000_000, 10.0, 9.4, 5000)
    assert v == 400

def test_volume_pos_pct_cap():
    # max_pos 0.10 -> 权益 100万 × 0.10 / 10 = 10000 股;风险给 16600 -> cap 到 10000
    v = P.compute_volume(1_000_000, 10.0, 9.4, 1_000_000,
                         max_pos_pct=0.10)
    assert v == 10000

def test_volume_no_pos_cap_risk_based():
    # max_pos 1.0(取消单票上限)-> 风险等额主导 16600(仅受现金约束)
    v = P.compute_volume(1_000_000, 10.0, 9.4, 1_000_000, max_pos_pct=1.0)
    assert v == 16600

def test_volume_too_small_returns_zero():
    # 风险预算极小算不出 1 手
    v = P.compute_volume(100, 10.0, 9.4, 100)
    assert v == 0


# ──────────────────────────── init ────────────────────────────

def test_init_portfolio_resets():
    s = P.init_portfolio(500_000)
    assert s["status"] == "running"
    assert s["cash"] == 500_000
    assert s["positions"] == {}
    assert s["realized_pnl"] == 0.0
    # 再 init 应清空(模拟已有持仓后重置)
    s["positions"]["600519"] = {"volume": 100}
    P.save_portfolio(s)
    s2 = P.init_portfolio(500_000)
    assert s2["positions"] == {}
    assert P.load_trades() == []


# ──────────────────────────── buy ────────────────────────────

def test_execute_buy_creates_position():
    s = P.init_portfolio(1_000_000)
    levels = {"buy": 10.0, "stop": 9.4, "target": 11.2}
    tr = P.execute_buy(s, "600519", "贵州茅台", 10.0, levels,
                       sources=["screener", "momentum"], reason="breakout")
    assert tr is not None
    assert tr["side"] == "buy"
    assert tr["volume"] == 10000  # max_pos 10% cap
    pos = s["positions"]["600519"]
    assert pos["volume"] == 10000
    assert pos["avg_price"] == 10.0
    assert pos["stop_price"] == 9.4
    assert pos["target_price"] == 11.2
    # 现金扣 = 10000×10 + 佣金 max(100000*0.0001, 5) = 100000 + 10
    assert s["cash"] == pytest.approx(1_000_000 - 100000 - 10, rel=1e-4)

def test_execute_buy_avg_price_on_add():
    s = P.init_portfolio(1_000_000)
    levels = {"buy": 10.0, "stop": 9.4, "target": 11.2}
    P.execute_buy(s, "600519", "贵州茅台", 10.0, levels, volume=100)
    # 显式 volume 加仓,加权均价 (10*100 + 11*200)/300
    P.execute_buy(s, "600519", "贵州茅台", 11.0, levels, volume=200)
    pos = s["positions"]["600519"]
    assert pos["volume"] == 300
    assert pos["avg_price"] == pytest.approx((10 * 100 + 11 * 200) / 300, rel=1e-4)

def test_execute_buy_insufficient_cash_returns_none():
    s = P.init_portfolio(1000)  # 本金只 1000
    levels = {"buy": 100.0, "stop": 94.0, "target": 112.0}
    # 100 元股 × sizing 风险 1万/6=1666->1600 股,需要 16万 >> 1000 现金
    tr = P.execute_buy(s, "600519", "贵州茅台", 100.0, levels)
    assert tr is None
    assert "600519" not in s["positions"]

def test_execute_buy_zero_price_returns_none():
    s = P.init_portfolio(1_000_000)
    assert P.execute_buy(s, "600519", "X", 0, {"buy": 0, "stop": 0, "target": 0}) is None


# ──────────────────────────── sell ────────────────────────────

def test_execute_sell_realizes_pnl_and_closes():
    s = P.init_portfolio(1_000_000)
    levels = {"buy": 10.0, "stop": 9.4, "target": 11.2}
    P.execute_buy(s, "600519", "贵州茅台", 10.0, levels, volume=100)
    _unfreeze(s, "600519")  # 模拟昨日买入(T+1 解冻)
    # 卖在 11.0 -> realized = (11-10)*100 = 100
    cash_before = s["cash"]
    tr = P.execute_sell(s, "600519", 11.0, reason="take_profit")
    assert tr is not None
    assert tr["side"] == "sell"
    assert tr["realized_pnl"] == pytest.approx(100.0, rel=1e-3)
    assert s["realized_pnl"] == pytest.approx(100.0, rel=1e-3)
    # 持仓清空
    assert "600519" not in s["positions"]
    # 现金增加 = 11*100 - 佣金(5) - 印花税(0.55) = 1100-5-0.55=1094.45
    assert s["cash"] == pytest.approx(cash_before + 1094.45, rel=1e-4)

def test_execute_sell_partial_keeps_position():
    s = P.init_portfolio(1_000_000)
    P.execute_buy(s, "600519", "贵州茅台", 10.0,
                  {"buy": 10, "stop": 9.4, "target": 11.2}, volume=300)
    _unfreeze(s, "600519")  # T+1 解冻
    tr = P.execute_sell(s, "600519", 10.5, reason="signal", volume=100)
    assert tr is not None
    assert tr["volume"] == 100
    pos = s["positions"]["600519"]
    assert pos["volume"] == 200
    assert pos["avg_price"] == 10.0  # 均价不变

def test_execute_sell_no_position_returns_none():
    s = P.init_portfolio(1_000_000)
    assert P.execute_sell(s, "600519", 10.0) is None


# ──────────────────────────── 盈亏汇总 ────────────────────────────

def test_equity_and_unrealized():
    s = P.init_portfolio(1_000_000)
    P.execute_buy(s, "600519", "贵州茅台", 10.0,
                  {"buy": 10, "stop": 9.4, "target": 11.2}, volume=100)
    prices = {"600519": 11.0}
    # equity = cash + 100*11
    expected_cash = 1_000_000 - 1000 - 5  # 100*10=1000 turnover, commission 5
    assert P.equity(s, prices) == pytest.approx(expected_cash + 1100, rel=1e-4)
    # unrealized = (11-10)*100 = 100
    assert P.unrealized_pnl(s, prices) == pytest.approx(100.0, rel=1e-4)

def test_total_pnl_pct():
    s = P.init_portfolio(1_000_000)
    P.execute_buy(s, "600519", "贵州茅台", 10.0,
                  {"buy": 10, "stop": 9.4, "target": 11.2}, volume=100)
    prices = {"600519": 11.0}
    # 浮盈 100,本金 100万 -> +0.01%
    pct = P.total_pnl_pct(s, prices)
    assert pct == pytest.approx(100 / 1_000_000 * 100, rel=1e-3)

def test_summary_structure():
    s = P.init_portfolio(1_000_000)
    P.execute_buy(s, "600519", "贵州茅台", 10.0,
                  {"buy": 10, "stop": 9.4, "target": 11.2}, volume=100)
    summ = P.summary(s, {"600519": 10.5})
    assert summ["status"] == "running"
    assert summ["initial_capital"] == 1_000_000
    assert summ["n_positions"] == 1
    pos = summ["positions"][0]
    assert pos["code"] == "600519"
    assert pos["current_price"] == 10.5
    assert pos["unrealized_pnl"] == pytest.approx(50.0, rel=1e-3)
    assert summ["n_trades"] == 1
    # 当日买入 -> available=0(T+1 冻结)
    assert pos["available_volume"] == 0


# ──────────────────────────── T+1 约束 ────────────────────────────

def test_t1_buy_today_blocks_sell():
    """当日买入不可当日卖(T+1)。"""
    s = P.init_portfolio(1_000_000)
    levels = {"buy": 10.0, "stop": 9.4, "target": 11.2}
    P.execute_buy(s, "600519", "贵州茅台", 10.0, levels, volume=100)
    # 同日卖出 -> 被 T+1 冻结
    tr = P.execute_sell(s, "600519", 11.0, reason="take_profit")
    assert tr is None
    pos = s["positions"]["600519"]
    assert pos["volume"] == 100  # 持仓未减

def test_t1_sell_after_rollover():
    """次日(lot date<today)可卖。"""
    s = P.init_portfolio(1_000_000)
    P.execute_buy(s, "600519", "贵州茅台", 10.0,
                  {"buy": 10, "stop": 9.4, "target": 11.2}, volume=100)
    _unfreeze(s, "600519")  # 模拟次日
    tr = P.execute_sell(s, "600519", 11.0, reason="take_profit")
    assert tr is not None
    assert tr["volume"] == 100
    assert "600519" not in s["positions"]

def test_t1_partial_available_mixed_lots():
    """混合 lot:昨日 100 + 今日 100 -> 只能卖 100,t1_partial=True。"""
    s = P.init_portfolio(1_000_000)
    levels = {"buy": 10.0, "stop": 9.4, "target": 11.2}
    P.execute_buy(s, "600519", "贵州茅台", 10.0, levels, volume=100)  # lot1 today
    P.execute_buy(s, "600519", "贵州茅台", 10.0, levels, volume=100)  # lot2 today
    # lot1 解冻 -> available=100,total=200
    s["positions"]["600519"]["lots"][0]["date"] = "2000-01-01"
    P.save_portfolio(s)
    today = _dt.date.today().isoformat()
    assert P._available_volume(s["positions"]["600519"], today) == 100
    # 想卖 200,只能卖 100
    tr = P.execute_sell(s, "600519", 11.0, volume=200)
    assert tr is not None
    assert tr["volume"] == 100
    assert tr["t1_partial"] is True
    # 剩余 100(今日冻结)
    assert s["positions"]["600519"]["volume"] == 100

def test_t1_available_volume_no_lots_migrated():
    """旧仓位无 lots -> _available_volume 视为全部可卖。"""
    pos = {"volume": 500, "avg_price": 10.0}  # 无 lots
    today = _dt.date.today().isoformat()
    assert P._available_volume(pos, today) == 500

def test_migrate_old_position_makes_sellable():
    """load_portfolio 迁移旧仓位后可卖。"""
    s = P.init_portfolio(1_000_000)
    # 手造旧格式仓位(无 lots)
    s["positions"]["600519"] = {
        "code": "600519", "name": "贵州茅台", "volume": 100,
        "avg_price": 10.0, "entry_date": "2026-08-01",
        "stop_price": 9.4, "target_price": 11.2,
    }
    P.save_portfolio(s)
    s2 = P.load_portfolio()  # 触发迁移
    pos = s2["positions"]["600519"]
    assert "lots" in pos
    assert pos["lots"][0]["date"] == "2026-08-01"
    # entry_date < today -> 可卖
    tr = P.execute_sell(s2, "600519", 11.0, reason="signal")
    assert tr is not None
    assert tr["volume"] == 100


# ──────────────────────────── 每日快照 ────────────────────────────

def test_snapshot_structure():
    s = P.init_portfolio(1_000_000)
    P.execute_buy(s, "600519", "贵州茅台", 10.0,
                  {"buy": 10, "stop": 9.4, "target": 11.2}, volume=100)
    snap = P.take_snapshot(s, {"600519": 11.0})
    assert snap["date"] == _dt.date.today().isoformat()
    assert snap["equity"] > 1_000_000  # 浮盈使权益 > 本金
    assert snap["n_positions"] == 1
    assert snap["total_pnl_pct"] > 0
    assert snap["positions"][0]["code"] == "600519"

def test_snapshot_dedup_per_day():
    """同日多次 maybe_daily_snapshot 只存一条。"""
    s = P.init_portfolio(1_000_000)
    first = P.maybe_daily_snapshot(s, {})
    assert first is not None
    n1 = len(P.load_snapshots())
    second = P.maybe_daily_snapshot(s, {})  # 同日
    assert second is None
    assert len(P.load_snapshots()) == n1

def test_snapshot_cap_prunes_old():
    """超过 _MAX_SNAPSHOTS 时 maybe_daily_snapshot 截断保留最新。"""
    # 预填 MAX 条(末条非今日)
    snaps = [{"date": f"2025-12-{i:02d}", "equity": 1_000_000, "cash": 0,
              "n_positions": 0, "realized_pnl": 0, "unrealized_pnl": 0,
              "total_pnl": 0, "total_pnl_pct": 0, "positions": []}
             for i in range(1, P._MAX_SNAPSHOTS + 1)]
    P._save_snapshots(snaps)
    assert len(P.load_snapshots()) == P._MAX_SNAPSHOTS
    # 追加一条今日 -> 超 MAX -> 截断到 MAX,末条为今日
    s = P.init_portfolio(1_000_000)
    snap = P.maybe_daily_snapshot(s, {})
    assert snap is not None
    out = P.load_snapshots()
    assert len(out) == P._MAX_SNAPSHOTS
    assert out[-1]["date"] == _dt.date.today().isoformat()




# ────────────────────────────────────────────────────────────────────
# live risk configuration guardrails
# ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,expected", [
    ("1", 1),
    ("100", 100),
    ("0", 10),
    ("101", 10),
    ("not-an-int", 10),
])
def test_live_safe_int_bounds(monkeypatch, raw, expected):
    monkeypatch.setenv("QF_TEST_INT", raw)
    assert L._safe_int("QF_TEST_INT", 10, 1, 100) == expected


@pytest.mark.parametrize("raw,expected", [
    ("0.01", 0.01),
    ("1.0", 1.0),
    ("0", 0.10),
    ("1.1", 0.10),
    ("nan", 0.10),
    ("inf", 0.10),
    ("bad", 0.10),
])
def test_live_safe_float_bounds(monkeypatch, raw, expected):
    monkeypatch.setenv("QF_TEST_FLOAT", raw)
    assert L._safe_float("QF_TEST_FLOAT", 0.10, 0.01, 1.0) == expected


def test_live_risk_defaults_are_bounded():
    assert 1 <= L.MAX_POSITIONS <= 100
    assert 0.0001 <= L.RISK_PCT <= 0.05
    assert 0.01 <= L.MAX_POS_PCT <= 1.0



# ────────────────────────────────────────────────────────────────────
# live quote freshness and portfolio risk guardrails
# ────────────────────────────────────────────────────────────────────

def test_live_quote_accepts_fresh_positive_price():
    now = _dt.datetime(2026, 12, 19, 10, 0, 0)
    quotes = {"600519": {"price": 100.5, "updated_at": now.isoformat()}}
    assert L._fresh_quote_prices(quotes, now) == {"600519": 100.5}


@pytest.mark.parametrize("price,updated_at", [
    (0, "2026-12-19T10:00:00"),
    (-1, "2026-12-19T10:00:00"),
    (float("nan"), "2026-12-19T10:00:00"),
    (100, None),
    (100, "not-a-timestamp"),
    (100, "2026-12-19T09:50:00"),
    (100, "2026-12-19T10:01:00"),
])
def test_live_quote_rejects_invalid_stale_or_future(price, updated_at):
    now = _dt.datetime(2026, 12, 19, 10, 0, 0)
    quotes = {"600519": {"price": price, "updated_at": updated_at}}
    assert L._fresh_quote_prices(quotes, now) == {}


def test_live_risk_halt_blocks_daily_loss(monkeypatch):
    now = _dt.datetime(2026, 12, 19, 10, 0, 0)
    monkeypatch.setattr(L, "_now", lambda: now)
    monkeypatch.setattr(P, "load_snapshots", lambda: [
        {"date": "2026-12-18", "equity": 1_000_000}
    ])
    state = {"initial_capital": 1_000_000, "cash": 960_000, "positions": {}}
    assert L._risk_halt_reason(state, {}) == "daily_loss_limit:4.00%"


def test_live_risk_halt_blocks_max_drawdown(monkeypatch):
    now = _dt.datetime(2026, 12, 19, 10, 0, 0)
    monkeypatch.setattr(L, "_now", lambda: now)
    monkeypatch.setattr(P, "load_snapshots", lambda: [
        {"date": "2026-12-17", "equity": 1_200_000},
        {"date": "2026-12-18", "equity": 1_000_000},
    ])
    state = {"initial_capital": 1_000_000, "cash": 1_000_000, "positions": {}}
    assert L._risk_halt_reason(state, {}) == "max_drawdown_limit:16.67%"


def test_live_risk_halt_requires_fresh_held_quotes():
    state = {"initial_capital": 1_000_000, "cash": 0,
             "positions": {"600519": {"volume": 100}}}
    assert L._risk_halt_reason(state, {}) == "missing_or_stale_held_quotes"



def test_live_kill_switch_is_dynamic(monkeypatch):
    monkeypatch.setenv("QF_QUANT_KILL_SWITCH", "1")
    assert L._kill_switch_enabled() is True
    monkeypatch.setenv("QF_QUANT_KILL_SWITCH", "0")
    assert L._kill_switch_enabled() is False


def test_live_daily_loss_without_history_is_not_assumed_for_old_portfolio(monkeypatch):
    now = _dt.datetime(2026, 12, 19, 10, 0, 0)
    monkeypatch.setattr(L, "_now", lambda: now)
    monkeypatch.setattr(P, "load_snapshots", list)
    state = {"initial_capital": 1_000_000, "cash": 900_000,
             "started_at": "2026-01-01T09:00:00", "positions": {}}
    assert L._risk_halt_reason(state, {}) is None



def test_live_total_exposure_limit_blocks_over_allocation():
    state = {
        "initial_capital": 1_000_000,
        "cash": 450_000,
        "positions": {"000001": {"volume": 55_000}},
    }
    prices = {"000001": 10.0}
    levels = {"buy": 10.0, "stop": 9.4, "target": 11.2}
    assert L._within_total_exposure_limit(state, prices, 10.0, levels) is False


def test_live_total_exposure_limit_blocks_missing_holding_quote():
    state = {
        "initial_capital": 1_000_000,
        "cash": 450_000,
        "positions": {"000001": {"volume": 55_000}},
    }
    assert L._within_total_exposure_limit(
        state, {}, 10.0, {"stop": 9.4}
    ) is False



def test_live_daily_snapshot_skips_when_any_holding_quote_is_missing(monkeypatch):
    state = {"status": "running", "positions": {"600519": {"volume": 100}}}
    called = []
    monkeypatch.setattr(L, "_now", lambda: _dt.datetime(2026, 12, 18, 16, 0))
    monkeypatch.setattr(P, "load_portfolio", lambda: state)
    monkeypatch.setattr(L, "_hold_prices", lambda _state: {})
    monkeypatch.setattr(P, "maybe_daily_snapshot", lambda *_args: called.append(True))
    L._snapshot_if_due()
    assert called == []


# ──────────────────────────── execution input validation ────────────────────────────

@pytest.mark.parametrize("bad_volume", [-100, 0, 100.5, True])
def test_execute_sell_rejects_invalid_volume_without_mutating_position(bad_volume):
    state = P.init_portfolio(100_000)
    P.execute_buy(
        state, "600519", "贵州茅台", 10.0,
        {"buy": 10.0, "stop": 9.4, "target": 11.2}, volume=300,
    )
    _unfreeze(state, "600519")
    before = {
        "volume": state["positions"]["600519"]["volume"],
        "cash": state["cash"],
        "lots": [dict(lot) for lot in state["positions"]["600519"]["lots"]],
        "trades": len(P.load_trades()),
    }

    assert P.execute_sell(state, "600519", 11.0, volume=bad_volume) is None
    assert state["positions"]["600519"]["volume"] == before["volume"]
    assert state["cash"] == before["cash"]
    assert state["positions"]["600519"]["lots"] == before["lots"]
    assert len(P.load_trades()) == before["trades"]


@pytest.mark.parametrize("bad_volume", [-100, 0, 100.5, True])
def test_execute_buy_rejects_invalid_volume_without_mutating_portfolio(bad_volume):
    state = P.init_portfolio(100_000)
    before_cash = state["cash"]

    trade = P.execute_buy(
        state, "600519", "贵州茅台", 10.0,
        {"buy": 10.0, "stop": 9.4, "target": 11.2}, volume=bad_volume,
    )

    assert trade is None
    assert state["cash"] == before_cash
    assert state["positions"] == {}
    assert P.load_trades() == []


def test_paper_trade_date_uses_shanghai_timezone(monkeypatch):
    shanghai_midnight = _dt.datetime(
        2026, 12, 19, 0, 30, tzinfo=P._SHANGHAI
    )
    monkeypatch.setattr(P, "_now_cn", lambda: shanghai_midnight)
    assert P._today_cn() == "2026-12-19"


def test_t1_sellability_uses_shanghai_trade_date(monkeypatch):
    state = P.init_portfolio(100_000)
    shanghai_now = _dt.datetime(2026, 12, 19, 0, 30, tzinfo=P._SHANGHAI)
    monkeypatch.setattr(P, "_now_cn", lambda: shanghai_now)
    P.execute_buy(
        state, "600519", "贵州茅台", 10.0,
        {"buy": 10.0, "stop": 9.4, "target": 11.2}, volume=100,
    )
    assert state["positions"]["600519"]["lots"][0]["date"] == "2026-12-19"
    assert P.execute_sell(state, "600519", 11.0) is None

    monkeypatch.setattr(
        P, "_now_cn",
        lambda: _dt.datetime(2026, 12, 20, 0, 30, tzinfo=P._SHANGHAI),
    )
    trade = P.execute_sell(state, "600519", 11.0)
    assert trade is not None
    assert trade["date"] == "2026-12-20"


def test_sell_fails_closed_on_corrupt_lot_without_mutation():
    state = P.init_portfolio(100_000)
    P.execute_buy(
        state, "600519", "贵州茅台", 10.0,
        {"buy": 10.0, "stop": 9.0, "target": 12.0}, volume=100,
    )
    pos = state["positions"]["600519"]
    pos["lots"][0]["price"] = float("nan")
    pos["lots"][0]["date"] = "2000-01-01"
    P.save_portfolio(state)
    before_cash = state["cash"]
    before_volume = pos["volume"]
    before_lots = [dict(lot) for lot in pos["lots"]]

    assert P.execute_sell(state, "600519", 11.0) is None
    assert state["cash"] == before_cash
    assert state["positions"]["600519"]["volume"] == before_volume
    assert state["positions"]["600519"]["lots"] == before_lots


def test_portfolio_audit_reports_lot_volume_and_average_cost_drift():
    state = P.init_portfolio(100_000)
    P.execute_buy(
        state, "600519", "贵州茅台", 10.0,
        {"buy": 10.0, "stop": 9.0, "target": 12.0}, volume=200,
    )
    pos = state["positions"]["600519"]
    pos["lots"][0]["volume"] = 100
    pos["lots"][0]["price"] = 9.0
    pos["avg_price"] = 11.0

    issues = P.audit_portfolio(state)

    assert "600519:lot_volume_mismatch" in issues
    assert "600519:average_cost_mismatch" in issues


def test_live_opening_is_halted_when_portfolio_ledger_is_corrupt(monkeypatch):
    state = {
        "status": "running",
        "cash": 100_000,
        "positions": {"600519": {"volume": 100, "avg_price": 10.0, "lots": []}},
    }
    monkeypatch.setattr(L._paper, "load_portfolio", lambda: state)
    monkeypatch.setattr(L, "_load_candidates", lambda: [{"code": "000001"}])
    monkeypatch.setattr(L, "is_market_open", lambda: True)
    monkeypatch.setattr(L.db_cache, "quote_get_many", lambda _codes: {})
    monkeypatch.setattr(L._paper, "audit_portfolio", lambda _state: ["600519:missing_lots"])
    saved = []

    def _save_fields(**fields):
        state.update(fields)
        saved.append(True)
        return state

    monkeypatch.setattr(L._paper, "update_portfolio_fields", _save_fields)

    result = L.step_once(open_allowed=True)

    assert result["risk_halt"] == "ledger_integrity:600519:missing_lots"
    assert state["risk_halt"] == result["risk_halt"]
    assert saved == [True]


def test_execution_atomic_persistence_failure_rolls_back_memory(monkeypatch):
    state = P.init_portfolio(100_000)
    before = repr(state)
    monkeypatch.setattr(P.db_cache, "atomic_update_json", lambda *args, **kwargs: {"status": "rejected", "result": None, "records": {}})
    trade = P.execute_buy(
        state, "600519", "贵州茅台", 10.0,
        {"buy": 10.0, "stop": 9.0, "target": 12.0}, volume=100,
    )
    assert trade is None
    assert repr(state) == before
    assert P.load_trades() == []


def test_sell_atomic_persistence_failure_rolls_back_position(monkeypatch):
    state = P.init_portfolio(100_000)
    P.execute_buy(
        state, "600519", "贵州茅台", 10.0,
        {"buy": 10.0, "stop": 9.0, "target": 12.0}, volume=100,
    )
    _unfreeze(state, "600519")
    before = repr(state)
    monkeypatch.setattr(P.db_cache, "atomic_update_json", lambda *args, **kwargs: {"status": "rejected", "result": None, "records": {}})
    assert P.execute_sell(state, "600519", 11.0) is None
    assert repr(state) == before


def test_fifo_partial_sell_uses_lot_cost_and_updates_remaining_average():
    state = P.init_portfolio(100_000)
    levels = {"buy": 10.0, "stop": 9.0, "target": 12.0}
    P.execute_buy(state, "600519", "贵州茅台", 10.0, levels, volume=100)
    P.execute_buy(state, "600519", "贵州茅台", 12.0, levels, volume=100)
    pos = state["positions"]["600519"]
    pos["lots"][0]["date"] = "2000-01-01"
    pos["lots"][1]["date"] = "2000-01-02"
    P.save_portfolio(state)
    trade = P.execute_sell(state, "600519", 13.0, volume=100)
    assert trade is not None
    assert trade["realized_pnl"] == pytest.approx(300.0)
    assert state["positions"]["600519"]["avg_price"] == pytest.approx(12.0)
    assert P.audit_portfolio(state) == []


def test_buy_with_same_idempotency_key_returns_original_fill_without_double_debit():
    state = P.init_portfolio(100_000)
    args = (
        state, "600519", "贵州茅台", 10.0,
        {"buy": 10.0, "stop": 9.0, "target": 12.0},
    )
    first = P.execute_buy(*args, volume=100, idempotency_key="order-buy-001")
    cash_after_first = state["cash"]
    second = P.execute_buy(*args, volume=100, idempotency_key="order-buy-001")

    assert first is not None
    assert second is not None and second["_idempotent_replay"] is True
    assert state["positions"]["600519"]["volume"] == 100
    assert state["cash"] == cash_after_first
    assert len(P.load_trades()) == 1


def test_reusing_idempotency_key_with_different_payload_is_rejected():
    state = P.init_portfolio(100_000)
    levels = {"buy": 10.0, "stop": 9.0, "target": 12.0}
    first = P.execute_buy(
        state, "600519", "贵州茅台", 10.0, levels,
        volume=100, idempotency_key="order-conflict-001",
    )
    cash_after_first = state["cash"]
    second = P.execute_buy(
        state, "600519", "贵州茅台", 10.5, levels,
        volume=100, idempotency_key="order-conflict-001",
    )

    assert first is not None
    assert second is None
    assert state["positions"]["600519"]["volume"] == 100
    assert state["cash"] == cash_after_first
    assert len(P.load_trades()) == 1


def test_sell_retry_with_same_idempotency_key_does_not_sell_twice():
    state = P.init_portfolio(100_000)
    P.execute_buy(
        state, "600519", "贵州茅台", 10.0,
        {"buy": 10.0, "stop": 9.0, "target": 12.0}, volume=200,
    )
    _unfreeze(state, "600519")
    first = P.execute_sell(
        state, "600519", 11.0, volume=100, idempotency_key="order-sell-001",
    )
    cash_after_first = state["cash"]
    second = P.execute_sell(
        state, "600519", 11.0, volume=100, idempotency_key="order-sell-001",
    )

    assert first is not None
    assert second is not None and second["_idempotent_replay"] is True
    assert state["positions"]["600519"]["volume"] == 100
    assert state["cash"] == cash_after_first
    assert len(P.load_trades()) == 2


def test_atomic_buy_rechecks_total_exposure_inside_transaction():
    state = P.init_portfolio(100_000)
    trade = P.execute_buy(
        state, "600519", "贵州茅台", 10.0,
        {"buy": 10.0, "stop": 9.0, "target": 12.0},
        volume=100, max_total_pos_pct=0.005,
        portfolio_prices={}, max_positions=10,
        idempotency_key="exposure-cap-reject",
    )
    assert trade is None
    assert state["positions"] == {}
    assert P.load_trades() == []


def test_atomic_buy_rechecks_max_positions_inside_transaction():
    state = P.init_portfolio(100_000)
    P.execute_buy(
        state, "600519", "贵州茅台", 10.0,
        {"buy": 10.0, "stop": 9.0, "target": 12.0}, volume=100,
    )
    trade = P.execute_buy(
        state, "000001", "平安银行", 10.0,
        {"buy": 10.0, "stop": 9.0, "target": 12.0},
        volume=100, max_positions=1, idempotency_key="position-cap-reject",
    )
    assert trade is None
    assert set(state["positions"]) == {"600519"}
    assert len(P.load_trades()) == 1


def test_atomic_execution_migrates_legacy_lots_before_audit():
    state = P.init_portfolio(100_000)
    state["positions"]["600519"] = {
        "code": "600519", "name": "贵州茅台", "volume": 100,
        "avg_price": 10.0, "entry_date": "2000-01-01",
        "stop_price": 9.0, "target_price": 12.0,
    }
    P.save_portfolio(state)
    trade = P.execute_sell(
        state, "600519", 11.0, idempotency_key="legacy-position-sell",
    )
    assert trade is not None
    assert "600519" not in state["positions"]
    assert P.audit_portfolio(state) == []


def test_risk_halt_blocks_new_buys_but_does_not_block_exit_orders():
    state = P.init_portfolio(100_000)
    P.execute_buy(
        state, "600519", "贵州茅台", 10.0,
        {"buy": 10.0, "stop": 9.0, "target": 12.0}, volume=100,
    )
    _unfreeze(state, "600519")
    state["risk_halt"] = "daily_loss_limit"
    P.save_portfolio(state)

    blocked_buy = P.execute_buy(
        state, "000001", "平安银行", 10.0,
        {"buy": 10.0, "stop": 9.0, "target": 12.0}, volume=100,
        idempotency_key="risk-halt-new-entry",
    )
    allowed_sell = P.execute_sell(
        state, "600519", 9.5, idempotency_key="risk-halt-exit",
    )

    assert blocked_buy is None
    assert allowed_sell is not None
    assert "600519" not in state["positions"]
    assert "000001" not in state["positions"]


def test_portfolio_reset_issues_new_idempotency_namespace():
    first = P.init_portfolio(100_000)
    second = P.init_portfolio(100_000)
    assert first["portfolio_id"]
    assert second["portfolio_id"]
    assert first["portfolio_id"] != second["portfolio_id"]


def test_update_portfolio_fields_merges_latest_state_without_losing_positions():
    state = P.init_portfolio(100_000)
    P.execute_buy(
        state, "600519", "贵州茅台", 10.0,
        {"buy": 10.0, "stop": 9.0, "target": 12.0}, volume=100,
    )
    updated = P.update_portfolio_fields(status="stopped")

    assert updated is not None
    assert updated["status"] == "stopped"
    assert updated["positions"]["600519"]["volume"] == 100
    assert updated["cash"] == state["cash"]


def test_daily_snapshot_is_idempotent_under_repeated_calls():
    state = P.init_portfolio(100_000)
    P.execute_buy(
        state, "600519", "贵州茅台", 10.0,
        {"buy": 10.0, "stop": 9.0, "target": 12.0}, volume=100,
    )
    first = P.maybe_daily_snapshot(state, {"600519": 11.0})
    second = P.maybe_daily_snapshot(state, {"600519": 11.0})

    assert first is not None
    assert second is None
    assert len(P.load_snapshots()) == 1


def test_daily_snapshot_refuses_missing_holding_quote():
    state = P.init_portfolio(100_000)
    P.execute_buy(
        state, "600519", "贵州茅台", 10.0,
        {"buy": 10.0, "stop": 9.0, "target": 12.0}, volume=100,
    )

    assert P.maybe_daily_snapshot(state, {}) is None
    assert P.load_snapshots() == []


def test_order_recovery_fails_closed_when_event_ledger_is_inconsistent():
    P.init_portfolio(100_000)
    store = P.db_cache
    store.audit_quant_order_events = lambda: {
        "ok": False, "event_count": 1, "missing_events": 1,
        "orphan_events": 0, "mismatches": 0,
        "legacy_unclassified": 0,
    }

    report = P.recover_order_ledger()
    assert report["ok"] is False
    assert report["recovery_mode"] == "verify_only"


def test_order_execution_appends_durable_order_event():
    state = P.init_portfolio(100_000)
    trade = P.execute_buy(
        state, "600519", "贵州茅台", 10.0,
        {"buy": 10.0, "stop": 9.0, "target": 12.0},
        volume=100, idempotency_key="journal-order-001",
    )
    store = P.db_cache

    assert trade is not None
    assert len(store.events) == 1
    assert store.events[0]["event_type"] == "order"
    assert store.events[0]["event_payload"]["side"] == "buy"
    assert store.events[0]["event_payload"]["code"] == "600519"


def test_order_recovery_reports_event_and_portfolio_consistency():
    state = P.init_portfolio(100_000)
    P.execute_buy(
        state, "600519", "贵州茅台", 10.0,
        {"buy": 10.0, "stop": 9.0, "target": 12.0},
        volume=100, idempotency_key="recovery-order-001",
    )
    store = P.db_cache
    store.audit_quant_order_events = lambda: {
        "ok": True, "event_count": len(store.events),
        "legacy_unclassified": 0,
    }

    report = P.recover_order_ledger()
    assert report["ok"] is True
    assert report["recovery_mode"] == "verify_only"
    assert report["portfolio_issues"] == []
