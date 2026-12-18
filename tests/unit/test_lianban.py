"""连板聚焦模块的单元测试（纯计算分支，不联网、不落库）。

覆盖: 连板梯队分档与档内排序 / 断层判定(gaps+gap_below) / 晋级率计算
(含昨日无数据、base=0) / 板块梯队聚合(概念多归属、行业兜底、独苗去噪、排序)。
"""

from quantforge.api.routes import lianban as lb


def _s(code, lianban=1, fund=0, amount=0, industry="电子", concepts=None, name=None):
    return {"code": code, "name": name or code, "lianban": lianban, "fund": fund,
            "amount": amount, "industry": industry, "concepts": concepts or []}


# ── 连板梯队 ──────────────────────────────────────────────────────────────────

def test_compute_ladders_order_and_inner_sort():
    stocks = [
        _s("A", lianban=3, fund=100),
        _s("B", lianban=1, fund=500),
        _s("C", lianban=3, fund=900),
        _s("D", lianban=2, fund=10),
    ]
    ladders = lb._compute_ladders(stocks)
    assert [l["lianban"] for l in ladders] == [3, 2, 1]
    assert [l["count"] for l in ladders] == [2, 1, 1]
    # 档内封单大的在前(龙头置顶)
    assert [s["code"] for s in ladders[0]["stocks"]] == ["C", "A"]


def test_compute_ladders_bad_lianban_defaults_1():
    assert lb._lb_of({"lianban": None}) == 1
    assert lb._lb_of({"lianban": "x"}) == 1
    assert lb._lb_of({}) == 1


def test_compute_gaps_and_flags():
    stocks = [_s(f"{h}{i}", lianban=h) for h, n in [(7, 1), (5, 1), (2, 1), (1, 1)]
              for i in range(n)]
    ladders = lb._compute_ladders(stocks)
    gaps = lb._compute_gaps(ladders)
    assert gaps == [6, 4, 3]
    flags = {l["lianban"]: l["gap_below"] for l in ladders}
    # 7板与5板下方紧邻高度缺失 → 断层孤板; 2板下有1板、1板无下方
    assert flags == {7: True, 5: True, 2: False, 1: False}


def test_compute_gaps_no_gap():
    stocks = [_s("A", 3), _s("B", 2), _s("C", 1)]
    ladders = lb._compute_ladders(stocks)
    assert lb._compute_gaps(ladders) == []
    assert all(not l["gap_below"] for l in ladders)


# ── 晋级率 ────────────────────────────────────────────────────────────────────

def test_compute_promotion_basic():
    yday = {"A": 1, "B": 1, "C": 1, "D": 2}
    today = {"A": 2, "C": 2, "D": 3, "E": 1}
    promo = lb._compute_promotion(today, yday)
    # 高度从高到低
    assert [(p["from_h"], p["to_h"]) for p in promo] == [(2, 3), (1, 2)]
    p2 = promo[0]
    assert (p2["base"], p2["passed"], p2["rate"]) == (1, 1, 100.0)
    p1 = promo[1]
    assert (p1["base"], p1["passed"], p1["rate"]) == (3, 2, 66.7)
    assert p1["grade"] == "强"


def test_compute_promotion_empty_yday():
    assert lb._compute_promotion({"A": 2}, {}) == []


def test_compute_promotion_base_zero_and_grades():
    # 昨日 3 板但今日无人晋级 4 板 → rate=0 弱
    yday = {"X": 3}
    today = {"A": 1}
    promo = lb._compute_promotion(today, yday)
    assert promo[0]["rate"] == 0.0
    assert promo[0]["grade"] == "弱"


# ── 板块梯队 ──────────────────────────────────────────────────────────────────

def test_sector_ladder_concept_multi_membership_and_sort():
    stocks = [
        _s("A", lianban=5, fund=800, concepts=["机器人"]),
        _s("B", lianban=2, fund=100, concepts=["机器人", "减速器"]),
        _s("C", lianban=1, fund=50, concepts=["机器人"]),
        _s("D", lianban=1, fund=10, concepts=["减速器"]),
    ]
    sec, unmapped = lb._sector_ladder(stocks, "concept")
    assert unmapped == 0
    # 主线排序: 机器人(高5/家3) > 减速器(高2/家2)
    assert sec[0]["name"] == "机器人"
    assert sec[0]["top_height"] == 5 and sec[0]["zt_count"] == 3
    assert sec[0]["leader"]["code"] == "A"
    assert sec[0]["ladder_dist"] == {"5": 1, "2": 1, "1": 1}
    assert sec[1]["name"] == "减速器"
    assert sec[1]["zt_count"] == 2   # B、D; 一股多归属两边都算


def test_sector_ladder_unmapped_fallback_industry():
    stocks = [
        _s("A", lianban=3, industry="电子", concepts=[]),
        _s("B", lianban=1, industry="电子", concepts=[]),
        _s("C", lianban=1, industry="医药", concepts=[]),
    ]
    sec, unmapped = lb._sector_ladder(stocks, "concept")
    assert unmapped == 3
    names = [s["name"] for s in sec]
    # 无概念不进伪概念组, 归行业兜底组; 医药独苗且非连板被去噪丢弃
    assert names == ["行业兜底·电子"]
    assert sec[0]["zt_count"] == 2 and sec[0]["top_height"] == 3


def test_sector_ladder_industry_kind_no_unmapped():
    stocks = [_s("A", 2, industry="电力"), _s("B", 1, industry="电力")]
    sec, unmapped = lb._sector_ladder(stocks, "industry")
    assert unmapped == 0
    assert sec[0]["name"] == "电力"
    assert sec[0]["ladder_dist"] == {"2": 1, "1": 1}


def test_sector_ladder_solo_noise_dropped():
    stocks = [_s("A", 1, concepts=["充电桩"])]
    sec, unmapped = lb._sector_ladder(stocks, "concept")
    assert sec == []   # 独苗且非连板 → 噪声丢弃


def test_grade_thresholds():
    assert lb._grade(None) == ""
    assert lb._grade(40.0) == "强"
    assert lb._grade(25.0) == "中"
    assert lb._grade(10.0) == "弱"


# ── 大主题归并(theme 口径)─────────────────────────────────────────────────────

def test_themes_of_major_buckets():
    # 用户点名的大主线: PCB/CPO/液冷/机器人/商业航天/消费/农业
    assert "PCB" in lb._themes_of(_s("A", concepts=["PCB", "5G"]))
    assert "CPO/光模块" in lb._themes_of(_s("B", concepts=["CPO"]))
    assert "液冷/算力" in lb._themes_of(_s("C", concepts=["液冷服务器"]))
    assert "机器人" in lb._themes_of(_s("D", concepts=["人形机器人", "减速器"]))
    assert "商业航天" in lb._themes_of(_s("E", concepts=["卫星互联网"]))
    assert "大消费" in lb._themes_of(_s("F", concepts=[], industry="白酒"))
    assert "农业" in lb._themes_of(_s("G", concepts=["种植业"], industry="农牧饲渔"))
    # 属性类概念不诱发误判; 无命中返回空列表(不设「其他」组)
    assert lb._themes_of(_s("H", concepts=["融资融券", "昨日涨停"])) == []
    # 负例: 消费电子≠大消费; 铜缆高速连接≠有色
    themes = lb._themes_of(_s("I", concepts=["消费电子", "苹果概念"]))
    assert "消费电子" in themes and "大消费" not in themes
    themes = lb._themes_of(_s("J", concepts=["铜缆高速连接", "液冷"]))
    assert "液冷/算力" in themes and "有色/黄金" not in themes
    # 一股可属多主题
    themes = lb._themes_of(_s("K", concepts=["CPO", "液冷", "云计算"]))
    assert {"CPO/光模块", "液冷/算力"} <= set(themes)


def test_themes_of_name_rules_xuanxue_region():
    # 玄学题材: 生肖字辈按个股名称匹配, 不论概念/行业
    # 羊字辈口径=三个 yang 同音(羊/阳/洋) + 牧(牧羊, 九牧王也算)
    assert "羊字辈" in lb._themes_of(_s("A", concepts=["物流"], name="三羊马"))
    assert "羊字辈" in lb._themes_of(_s("A2", concepts=[], name="红太阳"))
    assert "羊字辈" in lb._themes_of(_s("A3", concepts=[], name="洋河股份"))
    assert "羊字辈" in lb._themes_of(_s("A4", concepts=["纺织服装"], name="九牧王"))
    assert "马字辈" in lb._themes_of(_s("B", concepts=["医药"], name="马应龙"))
    # 名称不含生肖字, 概念含"羊"字样也不算字辈(防"羊乳"类概念误伤)
    assert "羊字辈" not in lb._themes_of(_s("C", concepts=["羊乳制品"]))
    # 地名炒地图: 名称命中区域关键词; 一股可同时属字辈+地名
    assert "区域·海南" in lb._themes_of(_s("D", concepts=[], name="海南机场"))
    themes = lb._themes_of(_s("E", concepts=[], name="四川长虹"))
    assert "区域·成渝" in themes
    themes = lb._themes_of(_s("F", concepts=[], name="三羊马"))
    assert {"羊字辈", "马字辈"} <= set(themes)
    # 名称未命中任何主题 → 空(不落「其他」)
    assert lb._themes_of(_s("G", concepts=[], name="无解股")) == []


def test_sector_ladder_theme_kind():
    stocks = [
        _s("A", lianban=3, fund=900, concepts=["PCB"]),
        _s("B", lianban=2, fund=100, concepts=["PCB", "消费电子"]),
        _s("C", lianban=2, fund=50, concepts=["CPO"]),
        _s("D", lianban=1, fund=10, concepts=["融资融券"]),   # 未映射独苗非连板 → 丢
    ]
    sec, unmapped = lb._sector_ladder(stocks, kind="theme")
    assert unmapped == 0
    names = [b["name"] for b in sec]
    assert "PCB" in names and "CPO/光模块" in names and "消费电子" in names
    pcb = next(b for b in sec if b["name"] == "PCB")
    assert pcb["zt_count"] == 2 and pcb["top_height"] == 3
    assert pcb["leader"]["code"] == "A"
    # 无主题的股不进组, 不产生「其他」组
    assert "其他" not in names
    assert all(m["code"] != "D" for b in sec for m in b["members"])


# ── 昨日涨停→今日晋级视图 ─────────────────────────────────────────────────────

def test_promotion_view_outcomes_and_order():
    yday = [
        _s("A", lianban=3, fund=500, name="龙一"),
        _s("B", lianban=3, fund=100, name="炸的"),
        _s("C", lianban=3, fund=50, name="断的"),
        _s("D", lianban=1, fund=200, name="首A"),
        _s("E", lianban=1, fund=10, name="首B"),
    ]
    today = [
        _s("A", lianban=4, fund=600, name="龙一"),
        _s("D", lianban=2, fund=300, name="首A"),
        _s("C", lianban=3, fund=1, name="断的"),   # 板数没+1 → shift, 如实展示
    ]
    zhaban = [{"code": "B", "name": "炸的", "change_pct": 3.2}]
    pv = lb._promotion_view(yday, today, zhaban)
    assert pv["summary"] == {"base": 5, "passed": 2, "rate": 40.0}
    g3, g1 = pv["groups"]
    assert (g3["from_h"], g3["to_h"], g3["base"], g3["passed"]) == (3, 4, 3, 1)
    assert g3["grade"] == "中" and g3["rate"] == 33.3
    # 组内: 晋级在前, 断板/口径异常殿后
    assert [m["outcome"] for m in g3["stocks"]] == ["advance", "zhaban", "shift"]
    assert g3["stocks"][1]["today"]["change_pct"] == 3.2
    assert g1["stocks"][1]["outcome"] == "break" and g1["stocks"][1]["today"] is None
    assert pv["groups"][1]["rate"] == 50.0


def test_promotion_view_empty_yday():
    assert lb._promotion_view([], [_s("A")], []) is None


def test_attach_break_pcts():
    yday = [_s("A", lianban=2, name="进的"), _s("B", lianban=2, name="断的")]
    today = [_s("A", lianban=3, name="进的")]
    pv = lb._promotion_view(yday, today, [])
    g = pv["groups"][0]
    assert g["stocks"][1]["outcome"] == "break" and g["stocks"][1]["today"] is None
    # 断板股注入今日涨幅后 today 只含 change_pct, 前端 ocPct 通用
    lb._attach_break_pcts(pv, {"B": -8.3})
    assert g["stocks"][1]["today"] == {"change_pct": -8.3}
    # 晋级股不被覆盖; 拿不到涨幅的断板股保持 None
    lb._attach_break_pcts(pv, {"A": 10.0})
    assert g["stocks"][0]["outcome"] == "advance"
    assert g["stocks"][0]["today"]["lianban"] == 3


def test_theme_promo_promotion_by_height():
    yday = [
        _s("A", lianban=1, fund=10, concepts=["PCB"]),
        _s("B", lianban=1, fund=20, concepts=["PCB"]),
        _s("C", lianban=2, fund=30, concepts=["PCB"]),
        _s("D", lianban=1, fund=40, concepts=["CPO"]),
        _s("E", lianban=1, fund=50, concepts=[], name="海南发展"),
    ]
    today = [
        _s("A", lianban=2, concepts=["PCB"]),   # 1进2 晋级
        _s("C", lianban=3, concepts=["PCB"]),   # 2进3 晋级
        _s("D", lianban=2, concepts=["CPO"]),   # 1进2 晋级
        # B/E 断板不在今日池 → 不计入晋级
    ]
    promo = lb._theme_promo(yday, today, "theme")
    pcb = promo["PCB"]
    assert (pcb["base"], pcb["passed"], pcb["rate"]) == (3, 2, 66.7)
    assert pcb["dist"] == {"2": {"base": 1, "passed": 1}, "1": {"base": 2, "passed": 1}}
    assert promo["CPO/光模块"]["passed"] == 1 and promo["CPO/光模块"]["rate"] == 100.0
    assert promo["区域·海南"]["passed"] == 0 and promo["区域·海南"]["rate"] == 0.0
    # industry 口径: _s 默认 industry=电子, A/C/D 晋级
    promo_i = lb._theme_promo(yday, today, "industry")
    assert (promo_i["电子"]["base"], promo_i["电子"]["passed"]) == (5, 3)
    # 昨日无数据 → 空
    assert lb._theme_promo([], today, "theme") == {}


# ── 情绪阶段 + 未来三日推演 ───────────────────────────────────────────────────

def test_phase_of_rules():
    assert lb._phase_of(10, 2, 50, 40, 3, 12, 2) == "冰点"
    assert lb._phase_of(80, 5, 75, 60, 4.5, 60, 4) == "高潮"
    assert lb._phase_of(70, 5, 65, 60, 4, 60, 4) == "发酵"   # 向上但封板弱
    assert lb._phase_of(50, 3, 55, 70, 5, 70, 5) == "退潮"
    assert lb._phase_of(None, None, None, 60, 4, 60, 4) == "分化"


def _synth_hist(n=40, seed=7):
    import random
    random.seed(seed)
    rows, zt = [], 45
    for i in range(n):
        zt = max(12, min(95, zt + random.randint(-8, 9)))
        top = max(1, min(8, 3 + (zt - 45) // 15))
        zb = max(3, int(zt * 0.25))
        rows.append({
            "date": f"2026-10-{i + 1:02d}" if i < 28 else f"2026-11-{i - 27:02d}",
            "zt_count": zt, "zb_count": zb, "dt_count": 5,
            "seal_rate": round(zt / (zt + zb) * 100, 1),
            "top_height": top, "lb_count": max(3, zt // 4),
            "ladder_counts": {}, "promotion": [],
        })
    return rows


def test_forecast_sentiment_knn_shape():
    rows = _synth_hist()
    fc = lb._forecast_sentiment(rows)
    assert fc is not None
    assert len(fc["dates"]) == len(fc["phases"]) == 3
    assert len(fc["analog_dates"]) == 8 and fc["n_hist"] == 40
    assert all(v is not None for v in fc["zt"] + fc["top"] + fc["lb"] + fc["seal"])
    assert fc["phase_now"] in {"冰点", "回暖", "发酵", "高潮", "退潮", "分化"}
    # 预测日跳周末: 末笔为周四→ D+1 应为周五(MM-DD 标签)
    assert all("." not in d and len(d) == 5 for d in fc["dates"])


def test_forecast_sentiment_insufficient_history():
    assert lb._forecast_sentiment(_synth_hist(5)) is None
    assert lb._forecast_sentiment([]) is None
