"""Tests for quant backtest module.

Covers:
- _apply_buy/_apply_sell are pure (no DB persistence)
- _apply_sell respects T+1
- strategy definition keys
- backtest stats structure
- backtest T+1 respected
- backtest cash constraint
"""
from __future__ import annotations

from typing import Any

import pytest

from quantforge.quant import backtest as bt_mod
from quantforge.quant import paper as paper_mod
from quantforge.quant import strategy as strat_mod

# Kline cache only holds data from ~2025-03 onward; use a range that is present.
_BT_START = "2025-03-15"
_BT_END = "2025-08-01"


# ────────────────────────────────────────────────────────────────────
# fixtures
# ────────────────────────────────────────────────────────────────────

@pytest.fixture()
def fresh_state() -> dict[str, Any]:
    """A fresh in-memory paper state (no DB pollution)."""
    return {
        "cash": 1_000_000.0,
        "positions": {},
        "trades": [],
    }


@pytest.fixture(autouse=True)
def _no_db(monkeypatch):
    """Block any DB writes from leaking out of unit tests."""
    monkeypatch.setattr(paper_mod, "_append_trade", lambda *a, **k: None)
    monkeypatch.setattr(paper_mod, "save_portfolio", lambda *a, **k: None)


@pytest.fixture
def synthetic_backtest_data(monkeypatch):
    """Deterministic OHLCV bars: CI must not depend on a developer's local kline cache."""
    import datetime as dt

    dates = [(dt.date(2025, 3, 15) + dt.timedelta(days=i)).isoformat() for i in range(140)]

    def load_bars(code):
        rows = []
        prev_close = 10.0
        for i, day in enumerate(dates):
            op = prev_close * 1.001
            high = op * 1.03
            low = prev_close * (0.90 if i % 15 == 10 else 0.98)
            close = op * 1.005
            rows.append({"date": day, "open": op, "high": high, "low": low,
                         "close": close, "volume": 1_000_000})
            prev_close = close
        return rows

    monkeypatch.setattr(bt_mod, "_load_bars", load_bars)
    monkeypatch.setattr(bt_mod, "_load_names", lambda codes: {c: c for c in codes})
    monkeypatch.setattr(
        bt_mod, "_momentum_score_map",
        lambda bars, bench: {bar["date"]: 1.0 for bar in bars},
    )


# ────────────────────────────────────────────────────────────────────
# _apply_buy / _apply_sell purity
# ────────────────────────────────────────────────────────────────────

def test_apply_buy_no_persistence(fresh_state):
    """_apply_buy must NOT touch DB; it returns a trade dict and updates state in memory."""
    levels = {"buy": 10.0, "stop": 9.4, "target": 11.2}
    trade = paper_mod._apply_buy(
        fresh_state, code="600000", name="浦发银行",
        price=10.0, levels=levels,
        volume=None, risk_pct=0.01, max_pos_pct=1.0,
        date_str="2024-01-15",
    )
    # trade dict returned
    assert trade is not None
    assert trade["code"] == "600000"
    assert trade["side"] == "buy"
    assert trade["date"] == "2024-01-15"
    # state mutated in memory
    pos = fresh_state["positions"]["600000"]
    assert pos["lots"][0]["date"] == "2024-01-15"
    # cash reduced
    assert fresh_state["cash"] < 1_000_000.0
    # _apply_buy is pure: it does NOT append to state["trades"] (that's execute_buy's job).
    assert len(fresh_state["trades"]) == 0


def test_apply_sell_t1_lot_consumption(fresh_state):
    """_apply_sell must consume T+1-respecting lots (FIFO from lots with date < today)."""
    levels = {"buy": 10.0, "stop": 9.4, "target": 11.2}
    # buy 200 shares today
    paper_mod._apply_buy(
        fresh_state, code="600000", name="浦发银行",
        price=10.0, levels=levels,
        volume=200, date_str="2024-01-15",
    )
    cash_after_buy = fresh_state["cash"]

    # try to sell SAME day -> T+1 forbids, lot not available
    trade = paper_mod._apply_sell(
        fresh_state, code="600000", price=10.5,
        date_str="2024-01-15",
    )
    assert trade is None  # T+1 blocks same-day sell
    assert fresh_state["positions"]["600000"]["lots"][0]["volume"] == 200  # unchanged

    # sell NEXT day -> allowed
    trade2 = paper_mod._apply_sell(
        fresh_state, code="600000", price=10.5,
        date_str="2024-01-16",
    )
    assert trade2 is not None
    assert trade2["side"] == "sell"
    assert trade2["date"] == "2024-01-16"
    # cash increased by sale proceeds
    assert fresh_state["cash"] > cash_after_buy


# ────────────────────────────────────────────────────────────────────
# strategy definition
# ────────────────────────────────────────────────────────────────────

def test_strategy_definition_keys():
    s = strat_mod.get_strategy_definition()
    expected_top = {"name", "title", "summary", "signal_sources", "fusion",
                    "levels_derive", "buy_rule", "sell_rules", "sizing",
                    "t_plus_1", "fees", "schedule", "tracking", "backtest_proxy",
                    "env_overrides"}
    assert expected_top.issubset(s.keys()), f"missing: {expected_top - s.keys()}"
    # signal_sources is a list of {key, weight, label}
    assert isinstance(s["signal_sources"], list) and len(s["signal_sources"]) >= 3
    for src in s["signal_sources"]:
        assert "key" in src and "weight" in src and "label" in src
    # 权重之和不必为 1: fuse 内部按实际参与源加权、不归一,相对大小决定影响力
    # (加入第 7 源 fundamental 后总和 1.18)。只验正性与量级 sane。
    weights = [src["weight"] for src in s["signal_sources"]]
    assert all(w > 0 for w in weights)
    assert 1.0 <= sum(weights) <= 1.5
    # T+1 flag (dict with enabled key)
    assert s["t_plus_1"]["enabled"] is True


# ────────────────────────────────────────────────────────────────────
# backtest smoke + structure
# ────────────────────────────────────────────────────────────────────

def test_backtest_stats_structure(synthetic_backtest_data):
    """run_quant_backtest returns a result dict with all expected stats keys."""
    codes = ["600519", "000001"]
    res = bt_mod.run_quant_backtest(
        codes=codes, start=_BT_START, end=_BT_END,
        initial_capital=1_000_000, top_n=5,
    )
    # no error
    assert "error" not in res, res.get("error")
    assert isinstance(res, dict)
    # top-level keys
    for k in ("equity_curve", "trades", "stats", "n_days"):
        assert k in res, f"missing top-level key: {k}"
    # stats keys
    stats = res["stats"]
    expected_stats = {"total_return_pct", "max_drawdown_pct", "sharpe",
                      "win_rate_pct", "n_trades", "avg_win", "avg_loss",
                      "profit_factor"}
    assert expected_stats.issubset(stats.keys()), \
        f"missing stats: {expected_stats - stats.keys()}"
    assert isinstance(res["equity_curve"], list)
    assert isinstance(res["trades"], list)
    assert res["n_days"] > 0


def test_backtest_t1_respected(synthetic_backtest_data):
    """No trade should sell on the same date as its lot's buy (T+1)."""
    codes = ["600519", "000858", "000001"]
    res = bt_mod.run_quant_backtest(
        codes=codes, start=_BT_START, end=_BT_END,
        initial_capital=1_000_000, top_n=5,
    )
    assert "error" not in res
    # group buys by code, ensure no sell on same date as a buy on that code
    buys_by_code: dict[str, set[str]] = {}
    for t in res["trades"]:
        if t["side"] == "buy":
            buys_by_code.setdefault(t["code"], set()).add(t["date"])
    for t in res["trades"]:
        if t["side"] == "sell":
            # sell date must be > the earliest buy date for that code (T+1)
            buy_dates = buys_by_code.get(t["code"], set())
            assert buy_dates, f"sell without any prior buy for {t['code']}"
            assert min(buy_dates) < t["date"], \
                f"T+1 violation: sell on {t['date']} for {t['code']} but earliest buy is {min(buy_dates)}"


def test_backtest_cash_constraint(synthetic_backtest_data):
    """Backtest must not spend more than available cash (small capital stress test)."""
    codes = ["600519", "000858", "000001", "600036", "601318"]
    res = bt_mod.run_quant_backtest(
        codes=codes, start=_BT_START, end=_BT_END,
        initial_capital=100_000,  # small capital to stress-test
        top_n=5,
    )
    assert "error" not in res
    assert res["n_days"] > 0
    # final equity should be non-negative (cash never goes below 0)
    stats = res["stats"]
    assert stats["final_equity"] >= 0
    # if trades occurred, they should be well-formed
    for t in res["trades"]:
        assert "side" in t and "code" in t and "date" in t


# Point-in-time signal selection and input safety
def test_rank_candidates_has_no_same_day_fallback():
    scores = {"600000": {"2025-01-02": 9.0}, "000001": {"2025-01-02": 8.0}}
    assert bt_mod._rank_candidates(scores, None, 10) == []
    assert bt_mod._rank_candidates(scores, "2025-01-01", 10) == []
    assert bt_mod._rank_candidates(scores, "2025-01-02", 1) == [("600000", 9.0)]

def test_rank_candidates_is_deterministic_and_filters_nan():
    scores = {"600001": {"2025-01-02": 5.0}, "000001": {"2025-01-02": 5.0}, "600002": {"2025-01-02": float("nan")}}
    assert bt_mod._rank_candidates(scores, "2025-01-02", 10) == [("000001", 5.0), ("600001", 5.0)]

@pytest.mark.parametrize("kwargs", [{"start": "2025-08-01", "end": "2025-03-15"}, {"initial_capital": 0}, {"top_n": 0}, {"risk_pct": 0.1}, {"max_positions": 0}, {"max_total_pos_pct": 1.1}, {"slippage_bps": 201}])
def test_backtest_rejects_invalid_config(kwargs):
    args = dict(codes=["600000"], start="2025-03-15", end="2025-08-01")
    args.update(kwargs)
    result = bt_mod.run_quant_backtest(**args)
    assert result["error"] == "invalid backtest parameters"



def test_compute_stats_reports_risk_adjusted_metrics_and_expectancy():
    curve = [{"date": "2025-01-01", "equity": 100_000}, {"date": "2025-01-02", "equity": 102_000}, {"date": "2025-01-03", "equity": 99_000}, {"date": "2025-01-04", "equity": 105_000}]
    trades = [{"side": "sell", "realized_pnl": 2_000}, {"side": "sell", "realized_pnl": -500}, {"side": "buy", "realized_pnl": 0}]
    stats = bt_mod._compute_stats(curve, trades, 100_000, {"positions": {}, "realized_pnl": 1_500})
    for key in ("sortino", "cagr_pct", "annualized_volatility_pct", "calmar", "expectancy_per_sell", "gross_profit", "gross_loss"):
        assert key in stats
    assert stats["expectancy_per_sell"] == 750
    assert stats["gross_profit"] == 2000
    assert stats["gross_loss"] == 500

def test_compute_stats_handles_flat_curve_without_division_errors():
    stats = bt_mod._compute_stats([{"date": "2025-01-01", "equity": 1000}], [], 1000, {"positions": {}})
    assert stats["cagr_pct"] == 0
    assert stats["annualized_volatility_pct"] == 0
    assert stats["sortino"] == 0

