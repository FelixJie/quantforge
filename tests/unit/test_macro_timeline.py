"""首页投资日历解析纯函数的单元测试。

现行架构：时间线 = 财联社「下周资本市场大事提醒」帖解析（_parse_cls_next_week_dated），
月度提醒 = LLM 动态生成，macro_events.json 已弃用。此处覆盖纯函数
_classify_cls_item / _resolve_date / _parse_cls_next_week_dated；
联网取帖与 LLM 生成不在此覆盖。
"""

import datetime as dt

from quantforge.api.routes import home


def test_classify_cls_item():
    assert home._classify_cls_item("宁德时代大量限售股解禁") == "unlock"
    assert home._classify_cls_item("新股申购：某科技公司") == "ipo"
    assert home._classify_cls_item("美团发布三季度财报") == "earnings"
    assert home._classify_cls_item("美国10月CPI数据公布") == "economic"
    assert home._classify_cls_item("美联储FOMC议息会议") == "fomc"
    assert home._classify_cls_item("世界人工智能大会开幕") == "meeting"
    assert home._classify_cls_item("央行公布最新LPR报价") == "lpr"
    assert home._classify_cls_item("普通消息一条") == "other"
    assert home._classify_cls_item("") == "other"


def test_resolve_date_basic_and_cross_year():
    pub = dt.date(2026, 11, 23)
    # 同年未来日期保持不变
    assert home._resolve_date(2026, 12, 10, pub) == dt.date(2026, 12, 10)
    # 明显早于发布日（>3天）视为跨年帖内回顾日期，顺延次年
    assert home._resolve_date(2026, 11, 1, pub) == dt.date(2027, 11, 1)
    # 刚过去 1~2 天不算跨年，保留原日期（由调用方按「过去」丢弃）
    assert home._resolve_date(2026, 11, 22, pub) == dt.date(2026, 11, 22)
    # 非法日期 -> None
    assert home._resolve_date(2026, 2, 30, pub) is None


def test_parse_keeps_full_entry_with_future_date():
    pub = dt.date.today()
    d1, d2 = pub + dt.timedelta(days=10), pub + dt.timedelta(days=11)
    content = (f"1、宇树科技新股 {d1.month}月{d1.day}日申购 "
               f"{d2.month}月{d2.day}日缴款")
    out = home._parse_cls_next_week_dated(content, pub)
    assert len(out) == 1
    # 整条保留（旧逻辑会按内部日期切碎成"X月X日缴款"残句）
    assert "宇树科技" in out[0]["title"] and "缴款" in out[0]["title"]
    assert out[0]["date"] == d1.isoformat()


def test_parse_drops_undated_and_past_entries():
    pub = dt.date.today()
    past = pub - dt.timedelta(days=1)
    content = (f"1、无具体日期条目不进时间线；"
               f"2、纯回顾 {past.month}月{past.day}日已完成缴款；")
    assert home._parse_cls_next_week_dated("", pub) == []
    assert home._parse_cls_next_week_dated(content, pub) == []


def test_parse_overview_and_dedup():
    pub = dt.date.today()
    d = pub + dt.timedelta(days=7)
    content = (f"1、某科技 {d.month}月{d.day}日披露三季报；\n"
               f"2、某科技 {d.month}月{d.day}日披露三季报；\n"
               f"周一（{d.month}月{d.day}日）：美国10月CPI数据公布")
    out = home._parse_cls_next_week_dated(content, pub)
    dates = [e["date"] for e in out]
    assert dates == sorted(dates)
    # 同日同标题的编号条目 ①② 去重合一；文末概览段另行解析
    assert len([e for e in out if "三季报" in e["title"]]) == 1
    assert any(e["title"].startswith("一：") for e in out)
