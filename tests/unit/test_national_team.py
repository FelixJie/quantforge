"""国家队调仓指标单测：纯函数部分（聚合 / 跨期判定 / 季度日期 / 指标汇总）。

不测网络层（_fetch_pages / fetch_etf_basket 依赖东财与天天基金外网）。
"""

from __future__ import annotations

import datetime as _dt

from quantforge.analysis import national_team as nt


# ── 季度末日期 ────────────────────────────────────────────────────────────────

class TestQuarterEndDates:

    def test_basic(self):
        # 2026-08-31：最近 3 期为 2026Q2/Q1、2025Q4
        ends = nt.quarter_end_dates(3, today=_dt.date(2026, 8, 31))
        assert ends == ["2025-12-31", "2026-03-31", "2026-06-30"]

    def test_future_quarter_excluded(self):
        # 当前正处 Q3，未来季度末 9-30 不得出现
        ends = nt.quarter_end_dates(2, today=_dt.date(2026, 9, 29))
        assert ends == ["2026-03-31", "2026-06-30"]

    def test_year_rollover(self):
        ends = nt.quarter_end_dates(5, today=_dt.date(2026, 2, 10))
        assert ends[0] == "2024-12-31"
        assert ends[-1] == "2025-12-31"
        assert len(ends) == 5

    def test_period_label(self):
        assert nt.period_label("2026-03-31") == "2026一季报"
        assert nt.period_label("2026-06-30") == "2026中报"
        assert nt.period_label("2025-09-30") == "2025三季报"
        assert nt.period_label("2025-12-31") == "2025年报"


# ── 组内聚合 ──────────────────────────────────────────────────────────────────

def _row(code, name, hold, mcap, ratio=1.0, rank=1, holder="全国社保基金一零一组合"):
    return {"SECURITY_CODE": code, "SECURITY_NAME_ABBR": name, "HOLD_NUM": hold,
            "HOLDER_MARKET_CAP": mcap, "FREE_HOLDNUM_RATIO": ratio,
            "HOLDER_RANK": rank, "HOLDER_NAME": holder}


class TestAggRows:

    def test_multi_holder_sums(self):
        # 社保多组合持同一股：组内求和（轮换判定依赖此口径）
        rows = [
            _row("600000", "浦发银行", 100, 1_000.0, 0.5, 2, "全国社保基金一零一组合"),
            _row("600000", "浦发银行", 60, 600.0, 0.3, 5, "全国社保基金二零二组合"),
            _row("000001", "平安银行", 50, 500.0, 0.2, 3),
        ]
        stocks = nt._agg_rows(rows)
        assert stocks["600000"]["hold_num"] == 160
        assert stocks["600000"]["mcap"] == 1600.0
        assert abs(stocks["600000"]["ratio"] - 0.8) < 1e-9
        assert len(stocks["600000"]["holders"]) == 2
        assert stocks["600000"]["rank_min"] == 2
        assert stocks["000001"]["hold_num"] == 50

    def test_empty(self):
        assert nt._agg_rows([]) == {}
        assert nt._agg_rows(None) == {}


# ── 跨期调仓判定 ──────────────────────────────────────────────────────────────

def _mk(code, name, hold, mcap):
    return {"code": code, "name": name, "hold_num": hold, "mcap": mcap,
            "ratio": 1.0, "rank_min": 1, "holders": [name + "组合"]}


class TestClassifyMoves:

    def test_all_kinds(self):
        prev = {
            "A": _mk("A", "甲", 100, 1000.0),    # 增持 -> 150
            "B": _mk("B", "乙", 100, 1000.0),    # 减持 -> 80
            "C": _mk("C", "丙", 100, 1000.0),    # 不变
            "D": _mk("D", "丁", 100, 1000.0),    # 退出十大
        }
        cur = {
            "A": _mk("A", "甲", 150, 1500.0),
            "B": _mk("B", "乙", 80, 800.0),
            "C": _mk("C", "丙", 100, 1000.0),
            "E": _mk("E", "戊", 50, 500.0),     # 新进
        }
        moves = nt.classify_moves(prev, cur)
        assert moves["A"]["change"] == "add" and moves["A"]["chg_shares"] == 50
        # 增持金额 = 50 股 × 当期价(10) = 500
        assert abs(moves["A"]["chg_mcap"] - 500.0) < 1e-9
        assert moves["B"]["change"] == "reduce" and moves["B"]["chg_shares"] == -20
        assert moves["C"]["change"] == "hold" and moves["C"]["chg_shares"] == 0
        assert moves["D"]["change"] == "exit" and moves["D"]["chg_shares"] == -100
        assert moves["D"]["chg_mcap"] == -1000.0
        assert moves["E"]["change"] == "new" and moves["E"]["chg_mcap"] == 500.0

    def test_holder_rotation_not_fake_exit(self):
        # 社保组合轮换：上期 101 组合 / 本期 102 组合，组内总数不变 -> hold 而非 new+exit
        prev = {"X": _mk("X", "某股", 100, 1000.0)}
        cur = {"X": _mk("X", "某股", 100, 1000.0)}
        assert nt.classify_moves(prev, cur)["X"]["change"] == "hold"

    def test_empty_prev(self):
        cur = {"X": _mk("X", "某股", 10, 100.0)}
        assert nt.classify_moves({}, cur)["X"]["change"] == "new"

    def test_empty_cur(self):
        prev = {"X": _mk("X", "某股", 10, 100.0)}
        assert nt.classify_moves(prev, {})["X"]["change"] == "exit"


# ── 汇总指标 ──────────────────────────────────────────────────────────────────

class TestSummarize:

    def _moves(self):
        return {
            "A": {"change": "new", "mcap": 100.0, "chg_mcap": 100.0},
            "B": {"change": "add", "mcap": 300.0, "chg_mcap": 50.0},
            "C": {"change": "reduce", "mcap": 200.0, "chg_mcap": -30.0},
            "D": {"change": "exit", "mcap": 0.0, "chg_mcap": -60.0},
            "E": {"change": "hold", "mcap": 400.0, "chg_mcap": 0.0},
        }

    def test_counts_and_stocks(self):
        s = nt._summarize(self._moves())
        assert s["counts"] == {"new": 1, "add": 1, "reduce": 1, "exit": 1, "hold": 1}
        assert s["stocks"] == 4          # exit 不计入当期现身
        assert s["mcap"] == 1000.0       # exit 的 mcap 不计

    def test_net_inflow(self):
        s = nt._summarize(self._moves())
        # 新进 100 + 增持 50 - 减持 30 - 退出 60 = 60
        assert abs(s["net_inflow"] - 60.0) < 1e-9

    def test_top_moves(self):
        top = nt._top_moves(self._moves(), ("new", "add"), limit=1)
        assert [t["change"] for t in top] == ["new"]   # 100 > 50

    def test_top_moves_exits_ranked(self):
        top = nt._top_moves(self._moves(), ("exit",))
        assert len(top) == 1 and top[0]["change"] == "exit"


# ── 信号解读 ──────────────────────────────────────────────────────────────────

class TestSignals:

    def test_basic(self):
        trend = [{"period": "2026-06-30", "label": "2026中报", "baseline": False,
                  "stocks": 100, "mcap_yi": 5000.0, "new": 30, "add": 20,
                  "reduce": 10, "exit": 5, "net_inflow_yi": 123.4}]
        groups = {
            "huijin_asset": {"label": "汇金资管", "stocks": 17, "mcap_yi": 771.4,
                             "net_inflow_yi": -902.0},
            "csf": {"label": "证金公司", "stocks": 23, "mcap_yi": 1897.9,
                    "net_inflow_yi": -1667.8},
            "sssf": {"label": "社保基金", "stocks": 625, "mcap_yi": 2228.4,
                     "net_inflow_yi": 55.9},
        }
        moves = {"new": [{"code": "300672", "name": "国科微", "mcap_yi": 14.6}],
                 "add": [{"code": "601898", "name": "中煤能源", "chg_mcap_yi": 22.0}]}
        sig = nt._build_signals(trend, groups, moves)
        assert any("净增持" in s for s in sig)
        assert any("社保基金" in s for s in sig)
        assert any("国科微" in s for s in sig)
        # 汇金个股持仓收缩 -> 应提示看 ETF
        assert any("ETF" in s for s in sig)
