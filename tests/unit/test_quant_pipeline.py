"""每日量化决策流水线 - 纯逻辑单元测试（不联网/不读库）。

覆盖:
- ``fusion.fuse``: 多源归一/加权/去重/共识加成/levels 推导/权重过滤。
- ``signals._extract_codes``: 6 位 A 股代码从任意结构捞取。
- ``pipeline._next_run_time / _is_weekday``: 调度时序。
"""

import datetime as _dt

import pytest

from quantforge.quant.fusion import fuse, DEFAULT_WEIGHTS, _minmax, _derive_levels
from quantforge.quant import signals as qs
from quantforge.quant import pipeline as qp


# ──────────────────────────── _minmax ────────────────────────────

def test_minmax_empty():
    assert _minmax([]) == []


def test_minmax_single():
    assert _minmax([7.3]) == [0.5]


def test_minmax_range():
    assert _minmax([1.0, 3.0, 5.0]) == [0.0, 0.5, 1.0]


def test_minmax_flat():
    # 全相同 -> 全 0.5
    assert _minmax([2.0, 2.0, 2.0]) == [0.5, 0.5, 0.5]


# ──────────────────────────── fuse ────────────────────────────

def _cand(code, score, src, price=None, levels=None, name=""):
    return {"code": code, "name": name, "score": score, "sources": [src],
            "price": price, "industry": None, "market_cap": None,
            "change_pct": None, "levels": levels, "meta": {}}


def test_fuse_empty():
    assert fuse({}) == []


def test_fuse_single_source_ranks():
    by = {"screener": [_cand("600519", 9.0, "screener", price=1680.0),
                       _cand("000001", 3.0, "screener", price=12.0)]}
    out = fuse(by, top_n=10)
    assert len(out) == 2
    assert out[0]["code"] == "600519"  # 高分在前
    assert out[0]["score_pct"] == 100.0
    assert out[1]["score_pct"] < 100.0


def test_fuse_dedup_and_merge_sources():
    # 同一只票被两个源命中 -> 合并、sources 去重、votes=2
    by = {
        "screener": [_cand("600519", 9.0, "screener", price=1680.0)],
        "momentum": [_cand("600519", 5.0, "momentum", price=1680.0,
                           levels={"buy": 1680, "stop": 1600, "target": 1850})],
    }
    out = fuse(by, top_n=10)
    assert len(out) == 1
    r = out[0]
    assert set(r["sources"]) == {"screener", "momentum"}
    assert r["votes"] == 2
    # levels 来自 momentum(有级别优先)
    assert r["levels"]["buy"] == 1680
    assert r["levels"]["stop"] == 1600


def test_fuse_levels_derived_when_none():
    # 无任何级别 -> 从价格推导(6% 止损 / 12% 目标)
    by = {"screener": [_cand("600519", 9.0, "screener", price=100.0)]}
    out = fuse(by, top_n=10)
    lv = out[0]["levels"]
    assert lv is not None
    assert lv["buy"] == 100.0
    assert lv["stop"] == 94.0
    assert lv["target"] == 112.0


def test_fuse_zero_weight_ignored():
    by = {
        "screener": [_cand("600519", 9.0, "screener", price=100.0)],
        "fundamental": [_cand("600519", 1.0, "fundamental")],
    }
    weights = {**DEFAULT_WEIGHTS, "fundamental": 0.0}
    out = fuse(by, weights=weights, top_n=10)
    assert out[0]["sources"] == ["screener"]  # fundamental 被 0 权重忽略


def test_fuse_topn_cap():
    by = {"screener": [_cand(f"{i:06d}", float(i), "screener", price=10.0)
                       for i in range(50)]}
    out = fuse(by, top_n=5)
    assert len(out) == 5


def test_fuse_consensus_bonus_helps_multi_source():
    # A 只被 screener 命中(高分);B 被 3 源命中(中分)。
    # 共识加成应让 B 不被 A 远甩(相对单源场景)。
    by = {
        "screener": [_cand("000001", 10.0, "screener", price=10.0),
                     _cand("000002", 5.0, "screener", price=10.0)],
        "momentum": [_cand("000002", 5.0, "momentum", price=10.0,
                           levels={"buy": 10, "stop": 9, "target": 11})],
        "trend":    [_cand("000002", 5.0, "trend", price=10.0)],
    }
    out = fuse(by, top_n=10)
    by_code = {r["code"]: r for r in out}
    # 000002 三源共振,综合分应高于单源的 000001
    assert by_code["000002"]["composite_score"] > by_code["000001"]["composite_score"]


# ──────────────────────────── _derive_levels ────────────────────────────

def test_derive_levels_none_price():
    assert _derive_levels(None) is None
    assert _derive_levels(0) is None


def test_derive_levels_ratio():
    lv = _derive_levels(100.0)
    assert lv["buy"] == 100.0
    assert lv["stop"] == 94.0
    assert lv["target"] == 112.0


# ──────────────────────────── _extract_codes ────────────────────────────

def test_extract_codes_from_nested():
    obj = {"info": {"data": [{"code": "600519", "name": "茅台"},
                             {"stock": "SZ000001"}],
                    "extra": "SH601318, pingan"}},
    codes = qs._extract_codes(obj)
    assert "600519" in codes
    assert "000001" in codes
    assert "601318" in codes


def test_extract_codes_filters_non_ashare():
    # 8/4 开头(北交所)不取
    obj = [{"code": "830899"}, {"code": "600519"}]
    codes = qs._extract_codes(obj)
    assert "830899" not in codes
    assert "600519" in codes


def test_extract_codes_empty():
    assert qs._extract_codes(None) == []
    assert qs._extract_codes("no codes here") == []


# ──────────────────────────── 调度时序 ────────────────────────────

def test_is_weekday():
    # 2026-08-10 is Monday
    mon = _dt.datetime(2026, 8, 10, 10, 0)
    sat = _dt.datetime(2026, 8, 15, 10, 0)
    assert qp._is_weekday(mon) is True
    assert qp._is_weekday(sat) is False


def test_next_run_time_same_day_before_target():
    # 周一 10:00,目标 15:30 当天
    now = _dt.datetime(2026, 8, 10, 10, 0)
    target = qp._next_run_time(now)
    assert target.hour == 15 and target.minute == 30
    assert target.date() == now.date()


def test_next_run_time_same_day_after_target():
    # 周一 16:00 -> 次日(周二)
    now = _dt.datetime(2026, 8, 10, 16, 0)
    target = qp._next_run_time(now)
    assert target.date() == _dt.date(2026, 8, 11)


def test_next_run_time_friday_evening_to_monday():
    # 周五 17:00 -> 下周一
    now = _dt.datetime(2026, 8, 14, 17, 0)
    target = qp._next_run_time(now)
    assert target.weekday() == 0  # Monday
    assert target.date() == _dt.date(2026, 8, 17)


def test_next_run_time_weekend_to_monday():
    # 周六 -> 下周一
    now = _dt.datetime(2026, 8, 15, 10, 0)
    target = qp._next_run_time(now)
    assert target.date() == _dt.date(2026, 8, 17)
