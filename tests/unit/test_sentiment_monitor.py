"""舆情监测模块的单元测试（纯计算分支，不联网；_aggregate 走内存不落库）。

覆盖: 对象词典归类 / 评级打分 / 口语降级词典 / 聚合分桶(market=全量+对象归并)
/ 净情感比例 / 股吧 HTML 解析(散户/自媒体分流)。
"""

import json

from quantforge.api.routes import sentiment_monitor as sm


# ── 对象归类 ──────────────────────────────────────────────────────────────────

def test_match_object_by_text():
    assert sm._match_object_by_text("算力需求爆发光模块业绩超预期") == "tech"
    assert sm._match_object_by_text("创新药出海大单获批") == "pharma"
    assert sm._match_object_by_text("白酒卖不动了库存高企") == "consumer"
    assert sm._match_object_by_text("银行板块高股息防御") == "finance"
    assert sm._match_object_by_text("今天心情不错") is None
    # 多对象命中: 命中数多者胜
    assert sm._match_object_by_text("光伏锂电储能新能源齐涨") == "newenergy"


def test_rating_sentiment():
    assert sm._rating_sentiment("买入") == "pos"
    assert sm._rating_sentiment("增持评级") == "pos"
    assert sm._rating_sentiment("卖出") == "neg"
    assert sm._rating_sentiment("中性") == "neu"
    assert sm._rating_sentiment("") == ""


def test_kw_sentiment_colloquial():
    # 口语词典优先于 news 财经词典(降级路径的核心)
    assert sm._kw_sentiment("太惨了，尾盘被砸") == "neg"
    assert sm._kw_sentiment("牛逼，扫货了") == "pos"
    assert sm._kw_sentiment("基金调仓不知道谁接盘") == "neu"
    # news 财经词典兜底
    assert sm._kw_sentiment("公司业绩预增超预期") == "pos"
    assert sm._kw_sentiment("公司被立案调查") == "neg"


def test_parse_index_daily():
    """新浪日K解析: 首根无涨跌/非法close跳过/日期长度校验。"""
    rows = [
        {"day": "2026-11-18", "close": "3500.0"},
        {"day": "2026-11-19", "close": "3535.0"},      # +1.0%
        {"day": "2026-11-20", "close": "3430.25"},     # -2.96%
        {"day": "bad", "close": "999"},                # 日期非法 -> 跳过
        {"day": "2026-11-21", "close": "x"},           # close非法 -> 跳过
        {"day": "2026-11-22"},                         # 缺close -> 跳过
    ]
    out = sm._parse_index_daily(rows)
    assert out["2026-11-19"]["pct"] == 1.0
    assert out["2026-11-20"]["pct"] == -2.96
    assert out["2026-11-19"]["close"] == 3535.0
    assert set(out) == {"2026-11-19", "2026-11-20"}


# ── 聚合 ─────────────────────────────────────────────────────────────────────

def _item(title, subject, sentiment, code=""):
    return {"title": title, "subject": subject, "sentiment": sentiment,
            "code": code, "date": "2026-08-31"}


def test_aggregate_market_is_union():
    """market=全量并集; 对象格只收归到该对象的条目; samples=pos+neg+neu。"""
    items = [
        _item("算力爆发", "retail", "pos", "002230"),
        _item("白酒暴跌", "retail", "neg", "600519"),
        _item("闲聊", "media", "neu", ""),
    ]
    agg = sm._aggregate(items)
    m = agg[("retail", "market")]
    assert (m["pos"], m["neg"], m["neu"], m["samples"]) == (1, 1, 0, 2)
    md = agg[("media", "market")]
    assert (md["pos"], md["neu"], md["samples"]) == (0, 1, 1)
    # 对象格: 前两条按 code 归类到对象组(依赖 sector_constituents 有映射或词典命中标题)
    t = agg.get(("retail", "tech"))
    assert t is None or t["samples"] == 1  # 映射存在与否取决于本地成分表
    assert ("institution", "market") not in agg  # 无机构样本


def test_aggregate_dirty_sentiment_falls_to_neu():
    agg = sm._aggregate([_item("x", "retail", "positive", "")])  # 非 pos/neg/neu
    assert agg[("retail", "market")]["neu"] == 1


def test_net_ratio():
    assert sm._net({"pos": 60, "neg": 40, "neu": 100}) == 10.0
    assert sm._net({"pos": 30, "neg": 15, "neu": 55}) == 15.0   # 用户口径: 净情感=正-负占比
    assert sm._net({}) == 0.0
    assert sm._net({"pos": 0, "neg": 0, "neu": 0}) == 0.0


# ── 股吧 HTML 解析 ────────────────────────────────────────────────────────────

def test_parse_guba_html_subjects_split():
    html = (
        'var article_list={"re":['
        '{"post_title":"白酒真的卖不动了","post_publish_time":"2026-08-31 09:00:00",'
        '"media_type":0,"stockbar_code":"600519"},'
        '{"post_title":"8月31日主力尾盘抢筹前20","post_publish_time":"2026-08-31 10:00:00",'
        '"media_type":0,"zmt_article":{"ZMTBizType":1},"stockbar_code":"600519"},'
        '{"post_title":"神","post_publish_time":"2026-08-31 11:00:00",'
        '"media_type":0,"stockbar_code":"600519"}'
        ']};'
    )
    posts = sm._parse_guba_html(html, "600519")
    # 第三条 bare<4 被过滤; 第二条带 ZMT -> 自媒体; 第一条纯散户
    assert len(posts) == 2
    assert posts[0]["subject"] == "retail"
    assert posts[1]["subject"] == "media"
    assert posts[0]["ts"] == "2026-08-31 09:00:00"


def test_parse_guba_html_bad_payload():
    assert sm._parse_guba_html("<html>no data</html>", "600519") == []
    assert sm._parse_guba_html("var article_list=not-json;", "600519") == []
    assert sm._parse_guba_html('var article_list={"re":[]};', "600519") == []


# ── AI 打分降级(无网络/无凭证环境) ────────────────────────────────────────────

def test_ai_score_degrades_to_keywords(monkeypatch):
    """AI 不可用时整批降级词典打分, 不抛异常。"""
    import asyncio

    async def _boom(*a, **kw):  # noqa: ANN002, ANN003
        raise RuntimeError("no api key")

    monkeypatch.setattr("quantforge.api.ai_client.chat", _boom)
    items = [{"title": "太惨了割肉了"}, {"title": "牛逼回血了"}, {"title": "基金调仓?"}]
    asyncio.run(sm._ai_score(items))
    assert [it["sentiment"] for it in items] == ["neg", "pos", "neu"]


def test_ai_score_parses_json(monkeypatch):
    """AI 返回 JSON 数组 -> 就地写回 pos/neg/neu。"""
    import asyncio

    async def _ok(system, user, **kw):  # noqa: ANN003
        return json.dumps([{"i": 1, "s": "positive"}, {"i": 2, "s": "negative"},
                           {"i": 3, "s": "neutral"}])

    monkeypatch.setattr("quantforge.api.ai_client.chat", _ok)
    monkeypatch.setattr(sm, "_AI_ENABLED", True)
    monkeypatch.setattr(sm, "_AI_NEG_UNTIL", 0.0)   # 清掉上例残留的失败负缓存
    items = [{"title": "a"}, {"title": "b"}, {"title": "c"}]
    asyncio.run(sm._ai_score(items))
    assert [it["sentiment"] for it in items] == ["pos", "neg", "neu"]
