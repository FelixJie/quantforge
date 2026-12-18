"""每日复盘「异动板块」筛选逻辑的单元测试（纯计算，monkeypatch 掉行情/kline 取数）。

覆盖 _abnormal_filter 的阈值筛选（振幅/换手/涨跌停）与 _abnormal_sectors 的板块聚合。
"""

import pandas as pd

from quantforge.api.routes import review_framework as rf


def _rows():
    return [
        # 触发振幅(16% ≥ 15)
        {"代码": "000001", "名称": "甲", "最新价": 10.0, "涨跌幅": 3.0, "振幅": 16.0, "换手率": 5.0},
        # 触发换手(25% ≥ 20)
        {"代码": "000002", "名称": "乙", "最新价": 5.0, "涨跌幅": 2.0, "振幅": 3.0, "换手率": 25.0},
        # 触发涨跌停(|10%| ≥ 9.5)
        {"代码": "000003", "名称": "丙", "最新价": 20.0, "涨跌幅": 10.0, "振幅": 11.0, "换手率": 4.0},
        # 不触发任何阈值
        {"代码": "000004", "名称": "丁", "最新价": 8.0, "涨跌幅": 2.0, "振幅": 5.0, "换手率": 6.0},
    ]


def test_abnormal_filter_thresholds(monkeypatch):
    monkeypatch.setattr(rf, "_abnormal_spot_df", lambda: pd.DataFrame(_rows()))
    monkeypatch.setattr(rf, "_three_day_return", lambda code: None)  # 避免 kline/读库
    ind = {"000001": "半导体", "000002": "新能源", "000003": "半导体"}
    alerts, total = rf._abnormal_filter(ind)

    codes = {a["code"] for a in alerts}
    assert "000001" in codes and "000002" in codes and "000003" in codes
    assert "000004" not in codes
    assert total == 3

    a1 = next(a for a in alerts if a["code"] == "000001")
    assert any(r.startswith("振幅") for r in a1["reason"])
    assert a1["sector"] == "半导体"

    a2 = next(a for a in alerts if a["code"] == "000002")
    assert any(r.startswith("换手") for r in a2["reason"])

    a3 = next(a for a in alerts if a["code"] == "000003")
    assert any(r.startswith("涨跌") for r in a3["reason"])


def test_abnormal_filter_three_day_reason(monkeypatch):
    monkeypatch.setattr(rf, "_abnormal_spot_df", lambda: pd.DataFrame(_rows()))
    # 000001 3 日累计 +25% → 追加 3日 原因
    monkeypatch.setattr(rf, "_three_day_return", lambda code: 25.0 if code == "000001" else None)
    alerts, _ = rf._abnormal_filter({"000001": "半导体"})
    a1 = next(a for a in alerts if a["code"] == "000001")
    assert any(r.startswith("3日") for r in a1["reason"])


def test_abnormal_filter_empty(monkeypatch):
    monkeypatch.setattr(rf, "_abnormal_spot_df", lambda: None)
    alerts, total = rf._abnormal_filter({})
    assert alerts == [] and total == 0


def test_abnormal_sectors_aggregation():
    alerts = [
        {"code": "000001", "change_pct": 9.8, "sector": "半导体"},
        {"code": "000002", "change_pct": -9.9, "sector": "半导体"},
        {"code": "000003", "change_pct": 5.0, "sector": "新能源"},
        {"code": "000004", "change_pct": 7.0, "sector": ""},   # 空 → 未分类
    ]
    secs = rf._abnormal_sectors(alerts)
    names = [s["name"] for s in secs]
    assert "半导体" in names and "未分类" in names
    semi = next(s for s in secs if s["name"] == "半导体")
    assert semi["count"] == 2
    assert semi["avg_change"] == round((9.8 + -9.9) / 2, 2)
    # 按 count 降序
    counts = [s["count"] for s in secs]
    assert counts == sorted(counts, reverse=True)
    # 至多 10 条
    assert len(secs) <= 10


def test_abnormal_filter_caps_at_60(monkeypatch):
    # 构造 80 条全部触发振幅的个股，验证只返回前 60 条
    rows = [{"代码": f"{i:06d}", "名称": f"n{i}", "最新价": 10.0,
             "涨跌幅": 3.0, "振幅": 20.0, "换手率": 5.0} for i in range(80)]
    monkeypatch.setattr(rf, "_abnormal_spot_df", lambda: pd.DataFrame(rows))
    monkeypatch.setattr(rf, "_three_day_return", lambda code: None)
    alerts, total = rf._abnormal_filter({})
    assert len(alerts) == 60
    assert total == 80
