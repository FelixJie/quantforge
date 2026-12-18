"""ai_materials 纯函数单测（不打网络，照 test_etf_flow.py 模式）。

覆盖：DXI 首页 HTML 解析（值/涨跌/来源日期/结构变体）、n 日动量、
FinMind 月营收归一（MoM 相邻月/YoY 跨年/缺口月跳过）、链内动量聚合、
落库/读取（内存库）、常量完整性。
"""

from __future__ import annotations

import datetime as _dt
import json
import sqlite3

import pytest

from quantforge.analysis import ai_materials as am


# ── parse_dxi_html ─────────────────────────────────────────────────────────────

class TestParseDxiHtml:
    def test_real_markup(self):
        # 2026-11-23 实测首页结构（值/涨跌位于注释块内）
        html = (
            '<span id="ctl00_ContentPlaceHolder1_DxiD1_lbl_idxs_date" class="date">'
            'Nov.20, 18:00 (GMT+8)</span>'
            '<!-- <a rel="nofollow" href="/Market/DXI">1146663.00'
            '<img border="0" height="7" src="/Common/Images/dxi_down.gif" width="13">'
            '-274.32 (-0.02 %)</a> -->'
        )
        d = am.parse_dxi_html(html)
        assert d is not None
        assert d["value"] == pytest.approx(1146663.00)
        assert d["change"] == pytest.approx(-274.32)
        assert d["pct"] == pytest.approx(-0.02)
        assert d["src_date"] == "Nov.20, 18:00 (GMT+8)"

    def test_positive_change(self):
        html = ('<span class="date">Nov.23, 18:00 (GMT+8)</span>'
                '<a rel="nofollow" href="/Market/DXI">1,150,000.50'
                '<img src="/Common/Images/dxi_up.gif">336.21 (+0.03 %)</a>')
        d = am.parse_dxi_html(html)
        assert d["value"] == pytest.approx(1150000.50)
        assert d["change"] == pytest.approx(336.21)
        assert d["pct"] == pytest.approx(0.03)

    def test_garbage_returns_none(self):
        assert am.parse_dxi_html("") is None
        assert am.parse_dxi_html("<html>no dxi here</html>") is None
        assert am.parse_dxi_html('href="/Market/DXI">not-a-number') is None


# ── mom_pct / stock_momentum ───────────────────────────────────────────────────

class TestMomentum:
    def test_mom20(self):
        closes = [100.0] * 20 + [110.0]
        assert am.mom_pct(closes, 20) == pytest.approx(10.0)

    def test_insufficient_bars(self):
        assert am.mom_pct([100.0] * 10, 20) is None
        assert am.mom_pct([], 20) is None
        assert am.mom_pct([100.0] * 30, 0) is None

    def test_stock_momentum_fields(self):
        bars = [{"date": f"2026-{m:02d}-01", "close": 100.0 + i}
                for i, m in enumerate(range(1, 13))]
        m = am.stock_momentum(bars)
        assert m["date"] == "2026-12-01"
        assert m["close"] == 111.0
        assert m["chg1"] == pytest.approx(0.91)   # (111/110-1)*100，模块按 2 位小数落库
        assert m["mom20"] is None          # 12 根不够 21 根
        assert m["mom60"] is None

    def test_mean_skips_none(self):
        assert am._mean([1.0, None, 3.0]) == pytest.approx(2.0)
        assert am._mean([None, None]) is None


# ── rev_records_from_rows ──────────────────────────────────────────────────────

class TestRevRecords:
    ROWS_2330 = [
        {"date": "2025-11-01", "revenue": 300e9, "revenue_month": 11, "revenue_year": 2025},
        {"date": "2025-10-01", "revenue": 330e9, "revenue_month": 10, "revenue_year": 2025},
        {"date": "2026-09-01", "revenue": 480e9, "revenue_month": 9, "revenue_year": 2026},
        {"date": "2026-10-01", "revenue": 511.8e9, "revenue_month": 10, "revenue_year": 2026},
        {"date": "2026-11-01", "revenue": 586.8e9, "revenue_month": 11, "revenue_year": 2026},
    ]

    def test_sorted_and_scales(self):
        recs = am.rev_records_from_rows("2330", self.ROWS_2330)
        assert [r["ym"] for r in recs] == ["2026-11", "2026-10", "2026-09", "2025-11", "2025-10"]
        assert recs[0]["revenue_mn"] == pytest.approx(586800.0)

    def test_mom_consecutive_months(self):
        recs = {r["ym"]: r for r in am.rev_records_from_rows("2330", self.ROWS_2330)}
        # 2026-11 vs 2026-10 连续月（模块 MoM 按 1 位小数落库）
        assert recs["2026-11"]["mom_pct"] == pytest.approx(
            (586.8 / 511.8 - 1) * 100, abs=0.06)
        # 2025-11 上家是 2025-10（数据里连续）
        assert recs["2025-11"]["mom_pct"] is not None

    def test_yoy_same_month_last_year(self):
        recs = {r["ym"]: r for r in am.rev_records_from_rows("2330", self.ROWS_2330)}
        # 2025-11 有、2026-11 有 → YoY 可算
        assert recs["2026-11"]["yoy_pct"] == pytest.approx(
            (586.8 / 300.0 - 1) * 100, rel=1e-3)
        # 2026-10 的上年同月 2025-10 有 → YoY 可算
        assert recs["2026-10"]["yoy_pct"] == pytest.approx(
            (511.8 / 330.0 - 1) * 100, rel=1e-3)

    def test_gap_month_skips_mom(self):
        # 2026-09 的上家是 2025-11（缺口 10 个月）→ MoM 不算
        recs = {r["ym"]: r for r in am.rev_records_from_rows("2330", self.ROWS_2330)}
        assert recs["2026-09"]["mom_pct"] is None

    def test_empty_and_bad_rows(self):
        assert am.rev_records_from_rows("2330", []) == []
        recs = am.rev_records_from_rows("2330", [{"revenue": "x", "revenue_month": 1}])
        assert recs == []


# ── chain_snapshot 聚合（monkeypatch _tx_kline，不打网络） ──────────────────────

def _geo_bars(base: float, n: int = 25, r: float = 0.001) -> list[dict]:
    """几何增长 K 线：任意 base 下 mom20 恒等 (1.001^20-1)≈2.01%。"""
    return [{"date": f"d{i}", "close": base * (1.0 + r) ** i} for i in range(n)]


class TestChainSnapshot:
    def test_group_mean_and_excess(self, monkeypatch):
        def fake_kline(code, count=90, sym=None):
            if sym == "sh000001":
                return [{"date": f"d{i}", "close": 100.0} for i in range(25)]
            return _geo_bars(100.0 if code.startswith("3") else 200.0)

        monkeypatch.setattr(am, "_tx_kline", fake_kline)
        snap = am.chain_snapshot()
        expected = pytest.approx((1.001 ** 20 - 1) * 100, abs=0.01)
        assert snap["groups"]["gpu"]["mom20"] == expected
        assert snap["groups"]["storage"]["stocks"][0]["mom20"] == expected
        assert snap["all_mom20"] == expected
        assert snap["sh_mom20"] == pytest.approx(0.0)   # 平路指数
        assert snap["excess20"] == pytest.approx((1.001 ** 20 - 1) * 100, abs=0.01)
        assert snap["stale"] == []

    def test_stale_detected(self, monkeypatch):
        monkeypatch.setattr(am, "_tx_kline", lambda *a, **k: [])
        snap = am.chain_snapshot()
        total = sum(len(c["stocks"]) for c in am.CHAIN_GROUPS.values())
        assert len(snap["stale"]) == total
        assert snap["all_mom20"] is None
        assert snap["excess20"] is None


# ── signals ────────────────────────────────────────────────────────────────────

class TestBuildSignals:
    def test_dxi_and_group_ranking(self, monkeypatch):
        monkeypatch.setattr(am, "CHAIN_GROUPS", {
            "storage": {"label": "存储/HBM", "stocks": []},
            "pcb": {"label": "PCB/CCL", "stocks": []},
        })
        sig = am._build_signals(
            dxi_pct=-1.8, pct5=[-1.8, 0.3, 0.2, -0.1, 0.0],
            group_latest={"storage": {"mom20": 12.0}, "pcb": {"mom20": -3.0}},
            tag_agg=[], latest_ym="2026-10")
        joined = "\n".join(sig)
        assert "DXI" in joined and "-1.80%" in joined
        assert "存储/HBM" in joined and "PCB/CCL" in joined

    def test_empty_inputs(self):
        assert am._build_signals(None, [], {}, [], None) == []


# ── 常量完整性 ──────────────────────────────────────────────────────────────────

class TestConstants:
    def test_chain_groups_shape(self):
        seen = set()
        for g, cfg in am.CHAIN_GROUPS.items():
            assert cfg["label"]
            assert cfg["stocks"], g
            for code, name in cfg["stocks"]:
                assert len(code) == 6 and code.isdigit()
                assert code not in seen, f"重复成分 {code}"
                seen.add(code)
        assert len(seen) == 34

    def test_tw_stocks_shape(self):
        assert len(am.TW_STOCKS) == 10
        for no, name, tag in am.TW_STOCKS:
            assert no.isdigit() and len(no) == 4
            assert tag in am._TAG_LABELS


# ── 落库/读取（内存库，走 db_cache._ensure_schema 建表） ────────────────────────

def _use_mem(monkeypatch) -> sqlite3.Connection:
    """把 db_cache._conn 指向共享内存库（仅限主线程直调路径的测试；
    db_cache import 期迁移会提前绑主线程连接，monkeypatch _DB_PATH 无效）。"""
    import quantforge.data.storage.db_cache as dc
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    dc._ensure_schema(conn)
    monkeypatch.setattr(dc, "_conn", lambda: conn)
    return conn


class TestStoreRoundtrip:
    def test_upsert_and_load(self, monkeypatch):
        _use_mem(monkeypatch)
        am._upsert_price("2026-11-23", "DXI", 1146663.0, json.dumps({"pct": -0.02}))
        am._upsert_price("2026-11-23", "DXI_PCT", -0.02)
        am._upsert_price("2026-11-23", "DXI", 1146663.0)     # 同日重跑覆盖(幂等)
        rows = am._load_series(120)
        assert len(rows["DXI"]) == 1
        assert rows["DXI"][0]["value"] == pytest.approx(1146663.0)
        assert rows["DXI_PCT"][0]["value"] == pytest.approx(-0.02)

    def test_missing_today_gate(self, monkeypatch):
        _use_mem(monkeypatch)
        today = _dt.date.today().isoformat()
        assert am._missing_today("DXI") is True
        am._upsert_price(today, "DXI", 1.0)
        assert am._missing_today("DXI") is False

    def test_tw_revenue_roundtrip_and_events(self, monkeypatch):
        _use_mem(monkeypatch)
        from quantforge.data.storage import db_cache as dc
        dc._conn().execute(
            """INSERT INTO tw_monthly_revenue
               (stock_no, ym, name, tag, revenue_mn, mom_pct, yoy_pct)
               VALUES ('2330', '2026-10', '台积电', 'foundry', 511857.4, 4.8, 31.2)""")
        rev = am._load_tw_revenue()
        assert rev[0]["stock_no"] == "2330"
        # 营收事件只认本轮新落库行（防老数据每天重复推）：不传 → 无营收事件
        assert not any("台积电" in e for e in am.detect_events())
        # YoY 31.2 >= 30，传入新行 → 触发事件
        events = am.detect_events(new_rev_rows=rev)
        assert any("台积电" in e for e in events)


class TestTopChainMembers:
    """signal_hub 提及信号的链门控（CHAIN:all > 0 才注入）。"""

    def test_no_data(self, monkeypatch):
        _use_mem(monkeypatch)
        assert am.top_chain_members(10) == []

    def test_gate_closed_when_chain_down(self, monkeypatch):
        _use_mem(monkeypatch)
        am._upsert_price("2026-11-21", "CHAIN:all", -21.62)
        assert am.top_chain_members(10) == []

    def test_gate_open_returns_sorted_members(self, monkeypatch):
        _use_mem(monkeypatch)
        am._upsert_price("2026-11-21", "CHAIN:all", 5.2)
        am._upsert_price("2026-11-21", "CHAIN:storage", 8.1, json.dumps(
            [{"code": "300475", "name": "香农芯创", "mom20": 8.1, "mom60": 12.0,
              "chg1": 1.2, "close": 100.0},
             {"code": "301308", "name": "江波龙", "mom20": 6.5, "mom60": 9.0,
              "chg1": 0.8, "close": 88.0}]))
        am._upsert_price("2026-11-21", "CHAIN:gpu", 3.0, json.dumps(
            [{"code": "688041", "name": "海光信息", "mom20": 3.0, "mom60": 5.0,
              "chg1": 0.5, "close": 200.0}]))
        members = am.top_chain_members(2)
        assert [m["code"] for m in members] == ["300475", "301308"]   # mom20 降序
        assert members[0]["group"] == "storage"

    def test_topn_limit(self, monkeypatch):
        _use_mem(monkeypatch)
        am._upsert_price("2026-11-21", "CHAIN:all", 5.2)
        am._upsert_price("2026-11-21", "CHAIN:storage", 8.1, json.dumps(
            [{"code": f"30047{i}", "name": f"股{i}", "mom20": i, "mom60": i,
              "chg1": 1.0, "close": 10.0} for i in range(5)]))
        assert len(am.top_chain_members(3)) == 3
