"""主力行为识别的单元测试(纯计算,不联网/不读库)。

覆盖:
- detect_discharge 放量滞涨出货:触发/不触发、无资金流降级、主力净流出升档、
  主力净流入保持中、数据不足、阈值可调。
- detect_support 承接信号:触发放量承接、单边上涨不触发、无资金流降级、
  趋势破位降档、主力净流入升档。
"""

import pytest

from quantforge.analysis.mainforce import (
    detect_discharge, detect_support, MainForceConfig, SupportConfig,
    detect_accumulation, detect_control, AccumulationConfig, ControlConfig,
    compose_intent,
)


def _bar(date, o, h, l, c, v=1000):
    return {"date": date, "open": o, "high": h, "low": l, "close": c, "volume": v}


def _make_bars(n=30, base=10.0, vol=1000):
    """造 n 根温和上行 bars(oldest->newest),量价平稳,作为背景。"""
    bars = []
    px = base
    for i in range(n):
        px *= 1.001
        bars.append(_bar(f"2026-06-{i+1:02d}",
                         round(px * 0.999, 2), round(px * 1.001, 2),
                         round(px * 0.998, 2), round(px, 2), vol))
    return bars


def _discharge_bar(bars, mul=2.5, chg=0.001):
    """把最后一根改成放量滞涨形态:量大 + 微涨 + 长上影。返回新最后一根的 close 基准。"""
    px = bars[-1]["close"]
    bars[-1] = _bar(bars[-1]["date"], round(px * 1.02, 2), round(px * 1.05, 2),
                    round(px * 0.99, 2), round(px * (1 + chg), 2),
                    v=int(bars[-2]["volume"] * mul))
    return px


def _support_bars(n=31, base=10.0):
    """造 n 根交替涨跌 bars:上涨日量大,回调日缩量+长下影,末尾为上涨日。

    用于 detect_support 承接场景:有回调段、缩量下跌、下方有托(长下影)。
    """
    bars = []
    px = base
    for i in range(n):
        if i % 3 != 1:  # 上涨日:量大
            px *= 1.006
            bars.append(_bar(f"2026-07-{i+1:02d}",
                             round(px * 0.998, 2), round(px * 1.012, 2),
                             round(px * 0.996, 2), round(px, 2), v=2000))
        else:  # 回调日:缩量 + 长下影
            px *= 0.985
            bars.append(_bar(f"2026-07-{i+1:02d}",
                             round(px * 1.003, 2), round(px * 1.004, 2),
                             round(px * 0.965, 2), round(px, 2), v=700))
    return bars


# ── detect_discharge 出货信号 ─────────────────────────────────────────────────

def test_discharge_triggered_with_outflow():
    """放量滞涨 + 上影长 + 主力净流出 -> 触发,等级高。"""
    bars = _make_bars()
    _discharge_bar(bars)
    cf = [{"date": bars[-1]["date"], "main_net": -8e7},
          {"date": bars[-2]["date"], "main_net": -6e7},
          {"date": bars[-3]["date"], "main_net": -5e7}]
    r = detect_discharge(bars, capital_flow=cf)
    assert r["detected"] is True
    assert r["level"] == "高"
    assert r["score"] >= 70
    assert any(x["type"] == "main_outflow" for x in r["reasons"])


def test_discharge_not_triggered_normal_up():
    """正常放量上涨 -> 不触发。"""
    bars = _make_bars()
    px = bars[-1]["close"]
    bars[-1] = _bar(bars[-1]["date"], round(px, 2), round(px * 1.04, 2),
                    round(px * 0.99, 2), round(px * 1.035, 2),
                    v=int(bars[-2]["volume"] * 2.0))  # 量比2.0 但涨3.5%
    r = detect_discharge(bars)
    assert r["detected"] is False
    assert r["level"] == "低"


def test_discharge_no_capital_flow_degrades():
    """无资金流:纯量价仍判定,main_net_recent 为 None,等级中(缺佐证)。"""
    bars = _make_bars()
    _discharge_bar(bars)
    r = detect_discharge(bars, capital_flow=None)
    assert r["detected"] is True
    assert r["metrics"]["main_net_recent"] is None
    assert r["level"] == "中"


def test_main_outflow_upgrades_level():
    """同样放量滞涨量价,有主力净流出比无资金流等级更高、分数更高。"""
    bars = _make_bars()
    _discharge_bar(bars)
    r_no_cf = detect_discharge(bars, capital_flow=None)
    cf = [{"date": bars[-1]["date"], "main_net": -8e7},
          {"date": bars[-2]["date"], "main_net": -6e7},
          {"date": bars[-3]["date"], "main_net": -5e7}]
    r_outflow = detect_discharge(bars, capital_flow=cf)
    assert r_no_cf["level"] == "中"
    assert r_outflow["level"] == "高"
    assert r_outflow["score"] > r_no_cf["score"]


def test_main_inflow_keeps_level_mid():
    """放量滞涨但主力净流入 -> 触发但等级中(可能是洗盘),不升为高。"""
    bars = _make_bars()
    _discharge_bar(bars)
    cf = [{"date": bars[-1]["date"], "main_net": 8e7},
          {"date": bars[-2]["date"], "main_net": 6e7},
          {"date": bars[-3]["date"], "main_net": 5e7}]
    r = detect_discharge(bars, capital_flow=cf)
    assert r["detected"] is True
    assert r["level"] == "中"


def test_insufficient_data():
    """数据不足(< vol_window+1)-> 不触发,msg='数据不足'。"""
    bars = _make_bars(n=5)
    r = detect_discharge(bars)
    assert r["detected"] is False
    assert r["msg"] == "数据不足"


def test_config_thresholds_adjustable():
    """阈值可调:提高量比阈值后,原 2.5 倍放量不再触发。"""
    bars = _make_bars()
    _discharge_bar(bars, mul=2.5)
    cfg = MainForceConfig(vol_spike_ratio=3.0)  # 要求量比>=3
    r = detect_discharge(bars, cfg=cfg)
    assert r["detected"] is False  # 量比2.5 < 3,不满足放量条件


# ── detect_support 承接信号 ───────────────────────────────────────────────────

def test_support_triggered():
    """回调缩量+下影+主力净流入 -> 承接触发,等级高。"""
    bars = _support_bars()
    cf = [{"date": bars[-1]["date"], "main_net": 6e7},
          {"date": bars[-2]["date"], "main_net": 6e7},
          {"date": bars[-3]["date"], "main_net": 6e7}]
    r = detect_support(bars, capital_flow=cf)
    assert r["detected"] is True
    assert r["level"] == "高"
    assert any(x["type"] == "main_inflow" for x in r["reasons"])
    assert any(x["type"] == "shrink" for x in r["reasons"])
    assert any(x["type"] == "lower_shadow" for x in r["reasons"])


def test_support_not_triggered_uptrend():
    """单边上涨无回调 -> 不触发承接。"""
    bars = _make_bars(n=31)  # 温和上行,无回调日
    r = detect_support(bars)
    assert r["detected"] is False
    assert r["level"] == "低"


def test_support_no_capital_flow_degrades():
    """无资金流:量价仍判定承接(detected),但 level 中(缺资金佐证)。"""
    bars = _support_bars()
    r = detect_support(bars, capital_flow=None)
    assert r["detected"] is True
    assert r["metrics"]["main_net_recent"] is None
    assert r["level"] == "中"  # 无资金流入,不升为高


def test_support_trend_broken_demotes():
    """有承接迹象但趋势破位(收盘<MA5)-> 降档为中(可能是下跌中继)。"""
    bars = _support_bars()
    # 把最后5根改成持续下跌破位:close 逐根递减,带长下影 + 缩量
    last = bars[-6]["close"]
    for i in range(5):
        last *= 0.985
        idx = -(5 - i)  # -5,-4,-3,-2,-1
        bars[idx] = _bar(bars[idx]["date"], round(last * 1.003, 2), round(last * 1.004, 2),
                         round(last * 0.965, 2), round(last, 2), v=700)
    cf = [{"date": bars[-1]["date"], "main_net": 6e7},
          {"date": bars[-2]["date"], "main_net": 6e7},
          {"date": bars[-3]["date"], "main_net": 6e7}]
    r = detect_support(bars, capital_flow=cf)
    assert r["metrics"]["above_ma"] is False
    assert r["level"] == "中"  # 即便资金流入,破位也降为中


def test_support_main_inflow_upgrades():
    """同样承接量价,有主力净流入比无资金流等级更高(中->高)。"""
    bars = _support_bars()
    r_no_cf = detect_support(bars, capital_flow=None)
    cf = [{"date": bars[-1]["date"], "main_net": 6e7},
          {"date": bars[-2]["date"], "main_net": 6e7},
          {"date": bars[-3]["date"], "main_net": 6e7}]
    r_inflow = detect_support(bars, capital_flow=cf)
    assert r_no_cf["level"] == "中"
    assert r_inflow["level"] == "高"
    assert r_inflow["score"] > r_no_cf["score"]

# ── detect_accumulation 建仓 / detect_control 控盘 ────────────────────────────

def _accumulation_bars():
    """造 65 根 bars:前 45 日放量拉升到高点,后 20 日回落 20% 横盘缩量。"""
    bars = []
    px = 10.0
    for i in range(45):
        px *= 1.008
        bars.append(_bar(f"2026-09-{i+1:02d}", round(px*0.999,2), round(px*1.005,2),
                         round(px*0.998,2), round(px,2), v=3000))
    peak = px
    px = peak * 0.80
    for i in range(20):
        delta = [0.002, -0.001, 0.001, -0.002][i % 4]
        px *= (1 + delta)
        bars.append(_bar(f"2026-10-{i+1:02d}", round(px*1.001,2), round(px*1.004,2),
                         round(px*0.996,2), round(px,2), v=800))
    return bars


def _control_bars():
    """造 30 根 bars:前 20 日放量建底,后 10 日缩量上涨+低换手(量价背离)。"""
    bars = []
    px = 10.0
    for i in range(20):
        px *= 1.001
        bars.append(_bar(f"2026-11-{i+1:02d}", round(px*0.999,2), round(px*1.003,2),
                         round(px*0.998,2), round(px,2), v=2000))
        bars[-1]["turnover_rate"] = 2.0
    for i in range(10):
        px *= 1.005
        bars.append(_bar(f"2026-12-{i+1:02d}", round(px*0.999,2), round(px*1.006,2),
                         round(px*0.998,2), round(px,2), v=800))
        bars[-1]["turnover_rate"] = 1.5
    return bars


def test_accumulation_triggered():
    """低位横盘缩量+主力净流入 -> 建仓触发,等级高。"""
    bars = _accumulation_bars()
    cf = [{"date": bars[-1]["date"], "main_net": 4e7},
          {"date": bars[-2]["date"], "main_net": 4e7},
          {"date": bars[-3]["date"], "main_net": 4e7}]
    r = detect_accumulation(bars, capital_flow=cf)
    assert r["detected"] is True
    assert r["level"] == "高"
    assert any(x["type"] == "low_pos" for x in r["reasons"])
    assert any(x["type"] == "narrow" for x in r["reasons"])


def test_accumulation_not_triggered_high_pos():
    """处于高位(未从高点回落)-> 不触发建仓。"""
    bars = _make_bars(n=65)  # 温和上行,末尾接近高点
    r = detect_accumulation(bars)
    assert r["detected"] is False


def test_control_triggered():
    """缩量上涨+低换手+趋势向上 -> 控盘触发,等级高。"""
    bars = _control_bars()
    r = detect_control(bars)
    assert r["detected"] is True
    assert r["level"] == "高"
    assert any(x["type"] == "shrink_up" for x in r["reasons"])
    assert any(x["type"] == "low_turnover" for x in r["reasons"])


def test_control_not_triggered_heavy_volume():
    """放量上涨(量价同步,非背离)-> 不触发控盘。"""
    bars = _control_bars()
    for i in range(10):
        idx = -(10 - i)
        bars[idx]["volume"] = 3000  # 放量(>= 基准)
    r = detect_control(bars)
    assert r["detected"] is False

# ── compose_intent 综合意图 ───────────────────────────────────────────────────

def _sig(level="低", detected=False):
    return {"detected": detected, "level": level, "score": 0,
            "reasons": [], "msg": "", "metrics": {}}


def test_intent_strong_positive():
    """建仓高+控盘高+承接中(均 detected)-> score>=60, 强主力介入。"""
    mf = {
        "discharge": _sig("低", False),
        "support": _sig("中", True),
        "accumulation": _sig("高", True),
        "control": _sig("高", True),
    }
    r = compose_intent(mf)
    assert r["score"] == 80  # 0+15+35+30
    assert "强主力介入" in r["label"]


def test_intent_discharge_high_warning():
    """出货高(detected)-> label 主力出货(优先覆盖其他信号)。"""
    mf = {
        "discharge": _sig("高", True),
        "support": _sig("高", True),
        "accumulation": _sig("高", True),
        "control": _sig("高", True),
    }
    r = compose_intent(mf)
    assert "主力出货" in r["label"]


def test_intent_discharge_mid_negative():
    """出货中(detected)-> label 偏空(警示)。"""
    mf = {
        "discharge": _sig("中", True),
        "support": _sig("低", False),
        "accumulation": _sig("低", False),
        "control": _sig("低", False),
    }
    r = compose_intent(mf)
    assert "偏空" in r["label"]
    assert r["score"] < 0


def test_intent_neutral():
    """全低 -> score 0, label 观望。"""
    mf = {
        "discharge": _sig("低", False),
        "support": _sig("低", False),
        "accumulation": _sig("低", False),
        "control": _sig("低", False),
    }
    r = compose_intent(mf)
    assert r["score"] == 0
    assert "观望" in r["label"]
