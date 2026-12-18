"""signal_push 当日信号推送的单元测试（纯函数，不联网/不读库/不发消息）。

覆盖：三类「当日信号」过滤口径（重点是动能——防 K 线库滞后的票把几天前的
穿越冒充成当日买点）、行格式化、分节拼装（含截断）、卡片正文、触发时刻计算。
推送/标记/循环逻辑涉及 db 与飞书，不在单测范围。
"""

from datetime import datetime

from quantforge.api.routes import signal_push as sp


# ── 动能买点当日信号过滤 ──────────────────────────────────────────────────────

def _momo_pick(code, state, sig_type, sig_date, score=60.0, bars_ago=0):
    return {
        "code": code, "name": f"股{code}", "price": 10.0, "change_pct": 2.0,
        "buy_price": 10.0, "stop_price": 9.0, "target_price": 12.0,
        "momentum": {
            "state": state, "score": score, "entry_bars_ago": bars_ago,
            "last_signal": {"type": sig_type, "date": sig_date},
        },
    }


def test_momo_today_keeps_only_today_buy_cross():
    payload = {"picks": [
        _momo_pick("002601", "buy", "buy", "2026-11-09", score=80),   # 今日穿越 ✓
        _momo_pick("000591", "buy", "buy", "2026-11-02", score=90, bars_ago=0),  # 旧K线冒充 ✗
        _momo_pick("001316", "buy", "buy", "2026-11-06"),             # 几日前穿越 ✗
        _momo_pick("300666", "buy", "sell", "2026-11-09"),            # 今日翻卖出 ✗
        _momo_pick("600000", "hold", "buy", "2026-11-09"),            # 非买态 ✗
        {"code": "600001", "name": "无momentum"},                     # 字段缺失 ✗
    ]}
    rows = sp._filter_momo_today(payload, "2026-11-09")
    assert [r["code"] for r in rows] == ["002601"]


def test_momo_today_sorted_by_score():
    payload = {"picks": [
        _momo_pick("A", "buy", "buy", "2026-11-09", score=60),
        _momo_pick("B", "buy", "buy", "2026-11-09", score=90),
        _momo_pick("C", "buy", "buy", "2026-11-09", score=75),
    ]}
    rows = sp._filter_momo_today(payload, "2026-11-09")
    assert [r["code"] for r in rows] == ["B", "C", "A"]


def test_momo_today_empty_and_none_payload():
    assert sp._filter_momo_today({"picks": []}, "2026-11-09") == []
    assert sp._filter_momo_today(None, "2026-11-09") == []


# ── 补仓信号当日过滤 ──────────────────────────────────────────────────────────

def _addsig_item(code, signal, signal_time, change_pct=0.0):
    return {"code": code, "name": f"股{code}", "signal": signal,
            "signal_time": signal_time, "change_pct": change_pct,
            "price": 5.0, "buy_price": 5.0, "stop_price": 4.5, "target_price": 6.0}


def test_addsig_today_keeps_signal1_of_today():
    payload = {"items": [
        _addsig_item("A", 1, "2026-11-09", change_pct=1.0),
        _addsig_item("B", 1, "2026-11-06", change_pct=9.0),   # 近7日但非今日 ✗
        _addsig_item("C", 0, "2026-11-09", change_pct=5.0),   # 仅近7日触发 ✗
        _addsig_item("D", 1, "2026-11-09", change_pct=3.0),
    ]}
    rows = sp._filter_addsig_today(payload, "2026-11-09")
    assert [r["code"] for r in rows] == ["D", "A"]   # 按涨幅倒序


def test_addsig_today_signal_time_with_time_part():
    # signal_time 可能带时间部分（KV 里是日期串，防御性 [:10] 截断）
    payload = {"items": [_addsig_item("A", 1, "2026-11-09T15:00:00")]}
    assert [r["code"] for r in sp._filter_addsig_today(payload, "2026-11-09")] == ["A"]


# ── 格式化与分节 ──────────────────────────────────────────────────────────────

def test_fmt_handles_missing_values():
    assert sp._fmt_price(None) == "-"
    assert sp._fmt_price("abc") == "-"
    assert sp._fmt_price(10.25) == "10.25"
    assert sp._fmt_pct(None) == "-"
    assert sp._fmt_pct(-3.2) == "-3.20%"


def test_section_cap_truncates():
    rows = [{"code": str(i), "name": f"N{i}", "price": 1, "change_pct": 0,
             "buy_price": 1, "stop_price": 1, "target_price": 1} for i in range(60)]
    text = sp._section("测试", rows, cap=50)
    assert "测试（60只）" in text
    assert "另有 10 只未列出" in text


def test_section_empty():
    assert sp._section("测试", []) == "**测试**：今日无"


def test_build_close_md_contains_both_sections():
    momo = [_momo_pick("002601", "buy", "buy", "2026-11-09", score=86)]
    addsig = [_addsig_item("300001", 1, "2026-11-09", change_pct=2.1)]
    md = sp._build_close_md(momo, addsig, "2026-11-09", ["📊 注记"], "15:31")
    assert "动能买点·今日触发（1只）" in md
    assert "补仓信号·今日触发（1只）" in md
    assert "股002601(002601)" in md and "动能分86" in md
    assert "📊 注记" in md and "09:26" in md


def test_build_ultra_md_empty_and_nonempty():
    empty = sp._build_ultra_md({"picks": [], "generated_at": "2026-11-09T09:25:00"})
    assert "竞价量价突破（0只）" not in empty  # 空节显示「今日无」
    assert "今日无" in empty
    p = _momo_pick("300001", "buy", "buy", "2026-11-09")
    p["momentum"]["vol_ratio"] = 2.5
    md = sp._build_ultra_md({"picks": [p], "generated_at": "2026-11-09T09:25:00"})
    assert "量比2.5" in md and "(300001)" in md


# ── 概念标签 ──────────────────────────────────────────────────────────────────

CLS = {
    "002601": {"industry": "小金属", "sw_industry": None,
               "concepts": ["融资融券", "钛白粉概念", "小金属概念", "石墨电极"]},
    "600838": {"industry": "零售", "sw_industry": None, "concepts": []},
}


def test_concept_str_prefers_ai_key_concepts():
    p = {"code": "002601", "key_concepts": ["钛白粉概念", "钒电池"]}
    assert sp._concept_str("002601", CLS, p) == "钛白粉概念/钒电池"


def test_concept_str_falls_back_to_map_and_filters_mechanical():
    assert sp._concept_str("002601", CLS, None) == "钛白粉概念/小金属概念"


def test_concept_str_empty_when_no_coverage():
    assert sp._concept_str("600838", CLS, None) == ""
    assert sp._concept_str("999999", CLS, None) == ""
    assert sp._concept_str("002601", None, None) == ""


def test_concept_str_strips_and_dedupes():
    cls = {"000001": {"industry": None, "sw_industry": None,
                      "concepts": ["机器人", " 机器人 ", "人形机器人", "减速器"]}}
    assert sp._concept_str("1", cls, None) == "机器人/人形机器人"


def test_close_md_with_concepts():
    momo = [_momo_pick("002601", "buy", "buy", "2026-11-09", score=86)]
    md = sp._build_close_md(momo, [], "2026-11-09", [], "15:31", cls=CLS)
    assert "股002601(002601)·钛白粉概念/小金属概念" in md


# ── 触发时刻 ──────────────────────────────────────────────────────────────────

def test_fire_time():
    now = datetime(2026, 11, 9, 10, 0, 30)
    fire = sp._fire_time(now, "09:26")
    assert (fire.hour, fire.minute, fire.second) == (9, 26, 0)
