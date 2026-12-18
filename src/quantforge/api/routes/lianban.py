"""连板聚焦 — A股涨停连板生态盯盘/复盘。

三个视角:
- 连板梯队: 以昨日涨停名单为主视角——按昨日连板高度分组, 逐股标注今日结果
  (晋级 N+1 板 / 炸板 / 断板), 每组标晋级率; 今日新首板单列; 保留断层提示。
- 板块梯队: 涨停股按大主题聚合(概念+行业关键词归并到 PCB/CPO光模块/液冷算力/
  机器人/商业航天/大消费/农业等 ~20 类, 一股可属多主题), 或东财行业口径;
  另加玄学题材(羊字辈/马字辈)与地名炒地图主题, 按个股名称匹配; 覆盖不到的
  不设「其他」组(题材股几乎都有概念, 仍覆盖不到的多为纯权重蓝筹)。
  每板块带 promo=昨日该板块涨停→今日晋级(几进几/晋级率), 判板块接力强度。
- AI 解读: /lianban/ai-brief 单次 LLM 调用产出「梯队思考(几进几结构/断层/
  情绪判断) + 每主题一句话分析」, 当日 30min / 历史 1 天 KV 缓存。
- 晋级主视角里断板股带今日涨幅(腾讯批量行情补齐, 失败如实显示 —)。
- 情绪周期: 涨停/炸板/封板率/最高板历史曲线 + 未来三日推演——历史相似日 kNN
  (特征向量取相似 k 日, 取其后 1/2/3 日指标中位数) + 规则阶段判定
  (冰点/回暖/发酵/高潮/退潮/分化)。历史不足时如实标注不可用。

数据源: 东财涨停池(akshare stock_zt_pool_em)——连板数/封板资金/涨停判定(ST/20cm/
北交所)由东财口径保证, 本模块不自算涨停价。盘中实时拉取+短缓存; 收盘后 15:10
归档 lianban_stocks / lianban_zhaban / lianban_sentiment 三张表; 历史日期纯读表。
启动时若历史不足 20 天自动回填近 60 自然日(逐日+sleep 限速)。
QF_NO_LIANBAN=1 关闭归档调度(端点不受影响)。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import statistics
from collections import defaultdict
from datetime import date as _date, datetime, timedelta

from fastapi import APIRouter, Query

from quantforge.data.storage import db_cache

router = APIRouter(prefix="/lianban", tags=["lianban"])

logger = logging.getLogger("quantforge.api.lianban")

# 收盘 15:00 后归档(与 15:30 quant pipeline / 15:35 trend forecast 错峰)
_ARCHIVE_HM = (15, 10)

# 回填门控: 已落库交易日 >= 该值则不再回填
_BACKFILL_MIN_DAYS = 20

# 重算 sentiment 时 dt_count 哨兵: 不覆盖旧值(跌停池仅近 30 日可得, 历史重算取不回)
_UNSET = object()

# 非题材的属性类板块(成分广, 会顶掉真主线), 概念映射时剔除。
# 含同花顺属性板词条(2026-11-23 全站同花顺口径)+ 旧新浪词条(无害保留)。
_CONCEPT_BLOCKLIST = {
    "融资融券", "转债标的", "含可转债", "转融券标的", "新股与次股", "新股与次新股",
    "注册制次新股", "科创次新股", "ST板块", "ST股", "次新股", "深股通", "沪股通",
    "标普道琼斯A股", "富时罗素", "富时罗素概念股", "MSCI中国", "创业板综",
    "预盈预增", "预亏预减", "昨日涨停", "昨日涨停_含一字", "昨日连板",
    "昨日连板_含一字", "昨日触板", "百元股", "高送转", "低价股", "微盘股",
    "含B股", "含GDR", "含H股", "AH股", "B股", "GDR", "同花顺漂亮100",
    "证金持股", "举牌", "摘帽", "壳资源", "独角兽概念", "破净股",
}

# 概念映射 KV TTL: 一天一建(板块成分日内基本不变)
_CONCEPT_MAP_TTL = 12 * 3600

# ── 大主题归并(板块梯队用)──────────────────────────────────────────────────
# 概念/行业名单名含关键词即归入该主题(一股可属多主题); 用户要求只看大主线,
# 不做细分。覆盖不到的落「其他」。_THEME_NEGATE 防子串误伤。
_THEME_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("PCB", ("PCB", "印制电路", "覆铜板", "CCL")),
    ("CPO/光模块", ("CPO", "光模块", "光通信", "光器件", "硅光", "光芯片", "光引擎")),
    ("液冷/算力", ("液冷", "算力", "数据中心", "IDC", "服务器", "东数西算", "云计算")),
    ("半导体", ("半导体", "芯片", "集成电路", "存储", "光刻", "封测", "晶圆",
                "先进封装", "EDA", "大基金")),
    ("AI应用", ("人工智能", "AIGC", "大模型", "ChatGPT", "Sora", "智能体",
                "AI应用", "数据要素", "字节概念")),
    ("消费电子", ("消费电子", "苹果", "果链", "折叠屏", "AI手机", "AIPC", "MR",
                 "VR", "AR", "智能穿戴", "OLED", "MINILED", "面板", "显示")),
    ("机器人", ("机器人", "减速器", "伺服", "执行器", "灵巧手", "人形")),
    ("商业航天", ("商业航天", "卫星", "火箭", "北斗", "太空", "航天")),
    ("低空经济", ("低空", "eVTOL", "无人机", "通用航空", "通航")),
    ("军工", ("军工", "国防", "大飞机", "航空发动机", "船舶", "兵器", "航母")),
    ("大消费", ("白酒", "酿酒", "食品", "饮料", "乳业", "乳制品", "零售", "电商",
                "免税", "旅游", "酒店", "餐饮", "商贸", "预制菜", "零食", "社区团购")),
    ("农业", ("农业", "种业", "种植", "养殖", "猪肉", "生猪", "水产", "饲料",
              "化肥", "粮食", "转基因", "农牧")),
    ("医药", ("医药", "医疗", "创新药", "中药", "疫苗", "CXO", "生物制品",
              "医美", "减肥药")),
    ("新能源", ("锂电", "电池", "光伏", "风电", "储能", "新能源", "充电桩",
                "氢能", "固态电池", "钠电池")),
    ("汽车", ("汽车", "整车", "智能驾驶", "无人驾驶", "车联网", "华为汽车",
              "小米汽车")),
    ("有色/黄金", ("有色", "黄金", "贵金属", "稀土", "小金属", "工业金属",
                  "铜", "铝", "锂矿", "钴", "镍")),
    ("化工", ("化工", "化学", "氟化工", "磷化工", "民爆", "橡胶", "塑料", "有机硅")),
    ("金融", ("券商", "证券", "银行", "保险", "多元金融", "金融科技", "互联金融",
              "数字货币", "跨境支付")),
    ("地产基建", ("房地产", "地产", "基建", "建筑", "水泥", "装修", "水利",
                  "城市更新")),
    ("传媒", ("传媒", "游戏", "影视", "短剧", "出版", "广告", "IP经济", "谷子")),
    ("电力", ("电力", "电网", "火电", "水电", "核电", "虚拟电厂", "燃气", "特高压")),
    ("通信", ("通信", "5G", "6G", "运营商")),
]
_THEME_NEGATE: dict[str, tuple[str, ...]] = {
    "大消费": ("消费电子",),     # 消费电子≠大消费
    "有色/黄金": ("铜缆",),       # 铜缆高速连接是算力题材
}

# ── 玄学/地名主题(按个股名称匹配)────────────────────────────────────────────
# 字辈=生肖炒作(2026 马年/2027 羊年将至, 名含生肖字即算, 不论主业——市场就这么炒);
# 地名=炒地图本地股。只在名称里找, 不碰概念/行业(防"羊乳""马拉松"类概念误伤)。
# 易扩展: 往列表里加一行即可。
_NAME_THEME_RULES: list[tuple[str, tuple[str, ...]]] = [
    # 羊字辈口径(用户定义): 三个 yang 同音——羊/阳/洋, 加牧(牧羊, 九牧王也算)
    ("羊字辈", ("羊", "阳", "洋", "牧")),
    ("马字辈", ("马",)),
    ("区域·上海", ("上海", "浦东")),
    ("区域·海南", ("海南",)),
    ("区域·深圳", ("深圳",)),
    ("区域·粤港澳", ("广东", "广州", "珠海", "佛山", "东莞", "大湾区")),
    ("区域·成渝", ("四川", "成都", "重庆")),
    ("区域·新疆", ("新疆", "天山")),
    ("区域·西藏", ("西藏",)),
    ("区域·福建", ("福建", "福州", "厦门", "泉州")),
    ("区域·京津冀", ("北京", "天津", "雄安")),
    ("区域·江浙", ("江苏", "浙江", "苏州", "南京", "杭州", "宁波", "无锡")),
    ("区域·山东", ("山东", "青岛", "济南")),
    ("区域·湖北", ("湖北", "武汉")),
    ("区域·江西", ("江西",)),
    ("区域·陕西", ("陕西", "西安")),
]


def _themes_of(s: dict) -> list[str]:
    """个股 → 大主题列表(可空): 概念/行业名命中 _THEME_RULES + 名称命中
    玄学/地名 _NAME_THEME_RULES(全部命中, 可多主题)。空列表=不属任何主题,
    不再落「其他」——板块梯队按需求不展示属性不清的杂毛。"""
    names = [n for n in (s.get("concepts") or []) if n]
    ind = (s.get("industry") or "").strip()
    if ind:
        names.append(ind)
    hit: list[str] = []
    for theme, kws in _THEME_RULES:
        neg = _THEME_NEGATE.get(theme, ())
        if any(any(k in n for k in kws) and not any(g in n for g in neg)
               for n in names):
            hit.append(theme)
    name = (s.get("name") or "").strip()
    if name:
        for theme, kws in _NAME_THEME_RULES:
            if any(k in name for k in kws):
                hit.append(theme)
    return hit


# ── 纯计算函数(不触网, 单测覆盖)────────────────────────────────────────────

def _lb_of(s: dict) -> int:
    """个股连板数兜底读取(缺/坏数据按 1 板)。"""
    try:
        return int(s.get("lianban") or 1)
    except (TypeError, ValueError):
        return 1


def _compute_ladders(stocks: list[dict]) -> list[dict]:
    """按连板数分梯队(高→低), 档内封单大→成交额大的在前(龙头置顶)。"""
    by_lb: dict[int, list] = defaultdict(list)
    for s in stocks:
        by_lb[_lb_of(s)].append(s)
    ladders = []
    for lb in sorted(by_lb.keys(), reverse=True):
        members = sorted(
            by_lb[lb],
            key=lambda x: (x.get("fund") or 0, x.get("amount") or 0),
            reverse=True,
        )
        ladders.append({"lianban": lb, "count": len(members), "stocks": members})
    return ladders


def _compute_gaps(ladders: list[dict]) -> list[int]:
    """断层高度列表: 梯队 [7,5,2,1] → [6,4,3](中间缺失的高度)。

    顺带给每档标 gap_below(该档下方紧邻高度缺失 → 该档是"断层上的孤板")。
    """
    present = {l["lianban"] for l in ladders}
    for l in ladders:
        l["gap_below"] = bool(l["lianban"] > 1 and (l["lianban"] - 1) not in present)
    top = max(present) if present else 0
    return [h for h in range(top, 0, -1) if h not in present]


def _grade(rate: float | None) -> str:
    """晋级率档位: >=40 强 / >=25 中 / 其余弱; 无数据空串。"""
    if rate is None:
        return ""
    if rate >= 40:
        return "强"
    if rate >= 25:
        return "中"
    return "弱"


def _compute_promotion(today_codes: dict[str, int],
                       yday_codes: dict[str, int]) -> list[dict]:
    """各档晋级率: 昨日 h 板为分母, 其中今日 h+1 板为分子。

    东财连板数口径保证: 昨日 h 板且今日涨停 ⇒ 今日 h+1 板, 故直接比连板数即可。
    只遍历昨日已有的高度(base=0 的档无意义); 昨日无数据返回 []。
    """
    out = []
    for h in sorted(set(yday_codes.values()), reverse=True):
        base = [c for c, lb in yday_codes.items() if lb == h]
        passed = [c for c in base if today_codes.get(c) == h + 1]
        rate = round(len(passed) / len(base) * 100, 1) if base else None
        out.append({
            "from_h": h, "to_h": h + 1,
            "base": len(base), "passed": len(passed),
            "rate": rate, "grade": _grade(rate),
        })
    return out


# 晋级视图组内排序: 晋级 → 炸板 → 断板 → 口径异常
_OUTCOME_ORDER = {"advance": 0, "zhaban": 1, "break": 2, "shift": 3}
_OUTCOME_LABEL = {"advance": "晋级", "zhaban": "炸板", "break": "断板", "shift": "涨停"}


def _promotion_view(yday_rows: list[dict], today_rows: list[dict],
                    zhaban_rows: list[dict]) -> dict | None:
    """昨日涨停 → 今日晋级主视角: 按昨日高度分组, 逐股标注今日结果。

    outcome: advance(晋级 to_h 板) / zhaban(今日炸板) / break(断板, 含停牌) /
    shift(今日涨停但连板数与昨日+1 对不上, 数据毛刺, 如实展示)。
    组内排序: 晋级(封单大优先) → 炸板 → 断板; 晋级率即 _compute_promotion 口径。
    返回 None 表示昨日无已归档名单(前端提示历史积累中)。
    """
    if not yday_rows:
        return None
    today_by_code = {s["code"]: s for s in today_rows}
    zb_by_code = {s["code"]: s for s in zhaban_rows}
    groups: dict[int, list] = defaultdict(list)
    for y in yday_rows:
        h = _lb_of(y)
        t = today_by_code.get(y["code"])
        if t is not None and _lb_of(t) == h + 1:
            outcome, detail = "advance", t
        elif y["code"] in zb_by_code:
            outcome, detail = "zhaban", zb_by_code[y["code"]]
        elif t is not None:
            outcome, detail = "shift", t
        else:
            outcome, detail = "break", None
        item = dict(y)
        item["outcome"] = outcome
        item["today"] = None if detail is None else {
            k: detail.get(k)
            for k in ("change_pct", "fund", "amount", "seal_first",
                      "zhaban_times", "lianban")
        }
        groups[h].append(item)
    out = []
    for h in sorted(groups.keys(), reverse=True):
        def _fund_key(x: dict) -> float:
            f = (x.get("today") or {}).get("fund")
            if f is None:
                f = x.get("fund")
            return -(f or 0)
        members = sorted(
            groups[h],
            key=lambda x: (_OUTCOME_ORDER.get(x["outcome"], 9), _fund_key(x)),
        )
        passed = sum(1 for m in members if m["outcome"] == "advance")
        rate = round(passed / len(members) * 100, 1)
        out.append({
            "from_h": h, "to_h": h + 1,
            "base": len(members), "passed": passed,
            "rate": rate, "grade": _grade(rate), "stocks": members,
        })
    total = sum(g["base"] for g in out)
    passed_total = sum(g["passed"] for g in out)
    return {
        "groups": out,
        "summary": {
            "base": total, "passed": passed_total,
            "rate": round(passed_total / total * 100, 1) if total else None,
        },
    }


def _attach_break_pcts(pv: dict, pcts: dict[str, float]) -> None:
    """给断板股补今日涨幅(原地改): 断板股不在任何池里, overview 用腾讯批量
    行情取到 {code: 涨跌幅} 后注入, today 只含 change_pct(前端 ocPct 通用)。"""
    for g in pv.get("groups", []):
        for it in g.get("stocks", []):
            if it.get("outcome") == "break" and it.get("code") in pcts:
                it["today"] = {"change_pct": pcts[it["code"]]}


def _theme_promo(yday_rows: list[dict], today_rows: list[dict],
                 kind: str = "theme") -> dict[str, dict]:
    """昨日各板块涨停 → 今日晋级(几进几)统计, 判板块强不强/有没有后续。

    返回 {板块名: {"base": 昨日涨停数, "passed": 今日晋级数(昨日h板今日h+1板),
    "rate": 晋级率%, "dist": {"昨日高度": {"base": b, "passed": p}}}}。
    分组口径与 _sector_ladder 一致(theme=概念/行业+名称玄学地名, concept=概念
    展开, industry=东财行业); 断板/炸板/停牌都不计入晋级。昨日无数据 → {}。
    """
    today_codes = {s["code"]: _lb_of(s) for s in today_rows}

    def _groups_of(s: dict) -> list[str]:
        if kind == "industry":
            return [s.get("industry") or "其他"]
        if kind == "theme":
            return _themes_of(s)
        boards = s.get("concepts")
        if isinstance(boards, str):
            try:
                boards = json.loads(boards)
            except Exception:
                boards = []
        return [b for b in (boards or []) if b]

    acc: dict[str, dict[int, list]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for y in yday_rows:
        h = _lb_of(y)
        passed = today_codes.get(y["code"]) == h + 1
        for name in _groups_of(y):
            cell = acc[name][h]
            cell[0] += 1
            if passed:
                cell[1] += 1
    out: dict[str, dict] = {}
    for name, by_h in acc.items():
        base = sum(c[0] for c in by_h.values())
        passed = sum(c[1] for c in by_h.values())
        out[name] = {
            "base": base, "passed": passed,
            "rate": round(passed / base * 100, 1) if base else None,
            "dist": {str(h): {"base": c[0], "passed": c[1]}
                     for h, c in sorted(by_h.items(), reverse=True)},
        }
    return out


def _break_pcts_sync(codes: list[str]) -> dict[str, float]:
    """腾讯批量行情取断板股今日涨幅(60 码/批)。失败返回已解析部分/空 dict,
    上层如实显示 —, 不抛错不阻塞 overview。"""
    from quantforge.api.routes import market as _market

    def _pref(c: str) -> str | None:
        if not (c.isdigit() and len(c) == 6):
            return None
        if c[0] == "6":
            return "sh" + c
        if c[0] in ("0", "3"):
            return "sz" + c
        if c[0] in ("4", "8"):   # 北交所
            return "bj" + c
        return None

    out: dict[str, float] = {}
    prefs = [(c, _pref(c)) for c in dict.fromkeys(codes)]
    for i in range(0, len(prefs), 60):
        batch = [(c, p) for c, p in prefs[i:i + 60] if p]
        if not batch:
            continue
        try:
            data = _market._http_get("qt.gtimg.cn/q=" + ",".join(p for _, p in batch),
                                     referer="https://gu.qq.com/")
        except Exception as e:
            logger.warning(f"断板行情批量获取失败: {e}")
            continue
        for line in data.strip().split(";"):
            if "=" not in line or '"' not in line:
                continue
            key = line.split("=")[0].split("_")[-1]   # sh600000
            vals = line.split('"')[1].split("~")
            if len(vals) < 33 or not vals[32]:
                continue
            try:
                out[key[2:]] = float(vals[32])
            except ValueError:
                continue
    return out


def _sector_ladder(stocks: list[dict], kind: str = "theme") -> tuple[list[dict], int]:
    """涨停股按板块聚合出梯队排行。返回 (板块列表, 概念未映射数)。

    - kind=theme: 概念/行业关键词归并到大主题(_THEME_RULES, ~20 类主线) +
      名称命中的玄学/地名主题(_NAME_THEME_RULES, 羊马字辈/炒地图);
      覆盖不到的股不进组(不设「其他」)——主视角, 避免原始概念的碎片化。
    - kind=concept: 按个股 concepts 展开归属(一股可属多板块); 查无概念的股
      不塞伪概念组, 归入「行业兜底·行业名」组并计入 unmapped——落库时 concepts
      存真实结果('[]'), 兜底只在聚合时做, 概念补抓到后历史可重算。
    - kind=industry: 按东财行业字段聚合(池自带, 覆盖 100%)。
    排序: 主线题材 = 最高板(空间) → 涨停家数(广度) → 封单合计(资金认可)。
    独苗且非连板的组丢弃(去噪)。
    """
    groups: dict[str, list] = defaultdict(list)
    unmapped = 0
    for s in stocks:
        if kind == "industry":
            groups[s.get("industry") or "其他"].append(s)
            continue
        if kind == "theme":
            for b in _themes_of(s):
                groups[b].append(s)
            continue
        boards = s.get("concepts")
        if isinstance(boards, str):
            try:
                boards = json.loads(boards)
            except Exception:
                boards = []
        boards = [b for b in (boards or []) if b]
        if boards:
            for b in boards:
                groups[b].append(s)
        else:
            unmapped += 1
            groups[f"行业兜底·{s.get('industry') or '其他'}"].append(s)
    out = []
    for name, members in groups.items():
        top_h = max(_lb_of(m) for m in members)
        if len(members) < 2 and top_h < 2:
            continue
        members = sorted(members, key=lambda x: (-_lb_of(x), -(x.get("fund") or 0)))
        dist: dict[str, int] = defaultdict(int)
        for m in members:
            dist[str(_lb_of(m))] += 1
        out.append({
            "name": name,
            "zt_count": len(members),
            "lb_count": sum(1 for m in members if _lb_of(m) >= 2),
            "top_height": top_h,
            "leader": members[0],
            "ladder_dist": dict(sorted(dist.items(), key=lambda kv: -int(kv[0]))),
            "members": members,
            "total_fund": sum(m.get("fund") or 0 for m in members),
        })
    out.sort(key=lambda b: (-b["top_height"], -b["zt_count"], -b["total_fund"]))
    return out, unmapped


# ── 日期/缓存小工具 ────────────────────────────────────────────────────────

def _norm_date(s: str | None) -> str | None:
    """'20260101'/'2026-01-01' → 'YYYY-MM-DD'; 非法返回 None。"""
    if not s:
        return None
    t = str(s).strip().replace("-", "")
    if len(t) != 8 or not t.isdigit():
        return None
    try:
        return datetime.strptime(t, "%Y%m%d").date().isoformat()
    except ValueError:
        return None


def _today_str() -> str:
    return _date.today().isoformat()


def _overview_ttl() -> int:
    """盘中 60s; 收盘后/周末/清晨 300s(盘后数据不再变化)。"""
    now = datetime.now()
    if now.weekday() >= 5 or (now.hour, now.minute) >= _ARCHIVE_HM or now.hour < 9:
        return 300
    return 60


def _prev_trading_date(d: str) -> str | None:
    """d 之前最近一个已落库交易日(非自然昨日——节假日/缺档自动前溯)。"""
    return next((x for x in db_cache.lianban_dates(999) if x < d), None)


async def _live_pool(d: str) -> dict:
    """full 模式涨停池(overview/sectors/archive 共用, 60s KV)。

    附带给每股补概念板块(板块视图用); 空池不缓存(休市反复打源有限, 可接受)。
    """
    ck = f"lianban:pool:{d}"
    cached = await asyncio.to_thread(db_cache.get, ck, 60)
    if cached:
        return cached
    from quantforge.api.routes import market as _market
    data = await asyncio.to_thread(_market._fetch_limit_pool, d, True)
    if data.get("zt_count"):
        await _attach_concepts(data.get("rows") or [])
        await asyncio.to_thread(db_cache.set, ck, data, 60, "lianban")
    return data


# ── 概念映射(同花顺概念成分库反查, 2026-11-23 起全站同花顺口径)────────────────

def _build_concept_map() -> dict:
    """同花顺概念成分(sector_constituents kind=concept) → {code: [概念...]}。

    纯本地 SQL 反查,不触网、秒级——成分由 sector_summary_warmer 分批补抓落库,
    尚未灌满时覆盖不全属预期,预热推进后次日映射即全量。请求路径一律走
    _concept_map_cached 只读。"""
    from quantforge.data.storage import db_cache as _db

    boards = {b.get("name") for b in (_db.get_sector_boards("concept") or [])
              if b.get("name")}
    if not boards:
        return {}
    mapping: dict[str, list] = defaultdict(list)
    try:
        rows = _db._conn().execute(
            "SELECT board, code FROM sector_constituents WHERE kind='concept'"
        ).fetchall()
    except Exception as e:
        logger.warning(f"概念成分反查失败: {e}")
        return {}
    for r in rows:
        nm = (r["board"] or "").strip()
        code = str(r["code"] or "").strip().zfill(6)
        if nm in boards and nm not in _CONCEPT_BLOCKLIST and code:
            mapping[code].append(nm)
    return dict(mapping)


def _concept_map_cached() -> dict:
    """只读获取当日概念映射(请求路径用, 绝不触发构建)。"""
    try:
        wrap = db_cache.get(f"lianban:concept_map:{_today_str()}", _CONCEPT_MAP_TTL)
        return (wrap or {}).get("codes") or {}
    except Exception:
        return {}


def _concept_map_ready() -> dict:
    """后台路径用: 无则构建并落 KV。KV 值带包装(空映射在 db_cache.get 里是
    falsy, 直存会被当 miss 反复重建); 失败态 10 分钟后重试。"""
    ck = f"lianban:concept_map:{_today_str()}"
    wrap = db_cache.get(ck, _CONCEPT_MAP_TTL)
    if wrap:
        codes = wrap.get("codes") or {}
        if codes:
            return codes
        try:   # 失败缓存: 10 分钟内不重试
            age = (datetime.now()
                   - datetime.fromisoformat(wrap.get("built_at"))).total_seconds()
            if age < 600:
                return {}
        except Exception:
            return {}
    cmap = _build_concept_map()
    db_cache.set(ck, {"codes": cmap, "failed": not cmap,
                      "built_at": datetime.now().isoformat(timespec="seconds")},
                 _CONCEPT_MAP_TTL, "lianban")
    if cmap:
        logger.info(f"概念映射构建完成(同花顺成分库): 覆盖 {len(cmap)} 只个股")
    return cmap


async def _attach_concepts(rows: list[dict], *, allow_build: bool = False) -> None:
    """给涨停股补 concepts: 同花顺库(boards_of_code)优先, 同花顺成分库反查兜底。

    回填历史时映射用当日快照近似(概念归属的最佳可得口径), 注释留档。
    """
    if not rows:
        return
    cmap = _concept_map_ready() if allow_build else _concept_map_cached()
    need = [r for r in rows if not r.get("concepts")]
    if not need:
        return
    for r in need:
        bs = await asyncio.to_thread(db_cache.boards_of_code, r["code"])
        if bs:
            r["concepts"] = bs
        elif cmap:
            r["concepts"] = cmap.get(r["code"]) or []


# ── 归档(scheduler 与 POST /archive 共用, 幂等)────────────────────────────

def _upsert_sentiment_for(d: str, *, dt_count=_UNSET) -> dict:
    """从 lianban_stocks/zhaban 表重建 d 的情绪汇总(含晋级率)并落库。不触网。"""
    rows = db_cache.lianban_stocks_load(d)
    if not rows:
        return {}
    zb_rows = db_cache.lianban_zhaban_load(d)
    if dt_count is _UNSET:   # 保留旧值: 跌停池仅近 30 日可得, 重算取不回
        dt_count = (db_cache.lianban_sentiment_load(d) or {}).get("dt_count")
    prev = _prev_trading_date(d)
    today_codes = {r["code"]: _lb_of(r) for r in rows}
    yday_codes = db_cache.lianban_stocks_codes(prev) if prev else {}
    zt = len(today_codes)
    zb = len(zb_rows)
    dist: dict[str, int] = defaultdict(int)
    for v in today_codes.values():
        dist[str(v)] += 1
    sent = {
        "date": d, "zt_count": zt, "dt_count": dt_count, "zb_count": zb,
        "seal_rate": round(zt / (zt + zb) * 100, 1) if (zt + zb) else None,
        "top_height": max(today_codes.values()) if today_codes else 0,
        "lb_count": sum(1 for v in today_codes.values() if v >= 2),
        "ladder_counts": dict(sorted(dist.items(), key=lambda kv: -int(kv[0]))),
        "promotion": _compute_promotion(today_codes, yday_codes) if prev else [],
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    db_cache.lianban_sentiment_upsert(sent)
    return sent


async def archive_date(date_str: str | None = None) -> dict:
    """拉某日涨停池全量落 3 张表。幂等(重跑覆盖), 返回 {status, ...}。

    空池(休市/盘前/超历史)返回 {"status": "empty"} 且不写表——空池写表会污染
    晋级率分母。
    """
    d = _norm_date(date_str) or _today_str()
    if d == _today_str():
        data = await _live_pool(d)
    else:
        from quantforge.api.routes import market as _market
        data = await asyncio.to_thread(_market._fetch_limit_pool, d, True)
    if not data.get("zt_count"):
        return {"status": "empty", "date": d}
    rows = data.get("rows") or []
    await _attach_concepts(rows, allow_build=True)   # _live_pool 已带的跳过
    db_cache.lianban_stocks_upsert(d, rows)
    db_cache.lianban_zhaban_upsert(d, data.get("zhaban_rows") or [])
    sent = _upsert_sentiment_for(d, dt_count=data.get("dt_count"))
    try:
        db_cache.delete(f"lianban:overview:v3:{d}")   # 让 overview 缓存重建
    except Exception:
        pass
    return {
        "status": "ok", "date": d,
        "zt_count": sent.get("zt_count"), "zb_count": sent.get("zb_count"),
        "dt_count": sent.get("dt_count"), "top_height": sent.get("top_height"),
        "prev_date": _prev_trading_date(d),
    }


# ── 端点 ──────────────────────────────────────────────────────────────────

def _build_cards(stocks: list[dict], *, dt_count=None, zb_count=None,
                 seal_rate=None) -> dict:
    codes = {s["code"]: _lb_of(s) for s in stocks}
    return {
        "zt_count": len(stocks),
        "dt_count": dt_count,
        "zb_count": zb_count,
        "seal_rate": seal_rate,
        "top_height": max(codes.values()) if codes else 0,
        "lb_count": sum(1 for v in codes.values() if v >= 2),
    }


@router.get("/overview")
async def overview(date: str | None = Query(None, description="YYYY-MM-DD, 缺省今天")):
    """当日/历史总览: 情绪指标卡 + 全量连板梯队 + 断层 + 晋级率。

    今天: 实时拉池(盘中 60s / 盘后 300s KV), 失败 get_stale 兜底;
    历史日期: 纯读表(毫秒级), 表无该日返回 {"status": "empty"}。
    """
    d = _norm_date(date) or _today_str()
    is_today = d == _today_str()
    ck = f"lianban:overview:v3:{d}"   # v3: 断板股 today.change_pct(涨跌幅注入)
    if is_today:
        cached = await asyncio.to_thread(db_cache.get, ck, _overview_ttl())
        if cached:
            return cached

    out: dict
    stocks: list[dict] = []
    source = "archive"
    if is_today:
        try:
            data = await _live_pool(d)
        except Exception as e:
            logger.warning(f"连板池实时获取失败: {e}")
            data = None
        if data and data.get("zt_count"):
            stocks = data.get("rows") or []
            source = "live"
        else:
            stocks = await asyncio.to_thread(db_cache.lianban_stocks_load, d)
    else:
        stocks = await asyncio.to_thread(db_cache.lianban_stocks_load, d)

    if not stocks:
        out = {"date": d, "status": "empty", "ladders": [], "gaps": [],
               "promotion": [], "promotion_ready": False, "cards": {},
               "promotion_view": None, "zhaban": []}
    else:
        stocks = [dict(s) for s in stocks]
        ladders = _compute_ladders(stocks)
        gaps = _compute_gaps(ladders)
        prev = _prev_trading_date(d)
        today_codes = {s["code"]: _lb_of(s) for s in stocks}
        yday_rows = db_cache.lianban_stocks_load(prev) if prev else []
        yday_codes = {r["code"]: _lb_of(r) for r in yday_rows}
        if source == "live":
            cards = _build_cards(
                stocks,
                dt_count=data.get("dt_count"),
                zb_count=data.get("zb_count"),
                seal_rate=data.get("seal_rate"),
            )
            zhaban = db_cache.lianban_zhaban_load(d) or data.get("zhaban_rows") or []
        else:
            sent = db_cache.lianban_sentiment_load(d) or {}
            cards = _build_cards(
                stocks,
                dt_count=sent.get("dt_count"),
                zb_count=sent.get("zb_count", len(db_cache.lianban_zhaban_load(d))),
                seal_rate=sent.get("seal_rate"),
            )
            if not cards["seal_rate"] and cards["zt_count"] is not None:
                zt, zb = cards["zt_count"], cards["zb_count"] or 0
                cards["seal_rate"] = round(zt / (zt + zb) * 100, 1) if (zt + zb) else None
            zhaban = db_cache.lianban_zhaban_load(d)
        out = {
            "date": d,
            "source": source,
            "status": "ok",
            "cards": cards,
            "ladders": ladders,
            "gaps": gaps,
            "promotion": _compute_promotion(today_codes, yday_codes) if prev else [],
            "promotion_ready": bool(prev and yday_codes),
            "promotion_view": _promotion_view(yday_rows, stocks, zhaban or []),
            "prev_date": prev,
            "zhaban": zhaban[:30],
        }

    # 断板股补今日涨幅(腾讯批量行情; 拿不到如实显示 —, 不阻塞)
    if out.get("promotion_view"):
        brk = [it for g in out["promotion_view"]["groups"] for it in g["stocks"]
               if it.get("outcome") == "break"]
        if brk:
            pcts = await asyncio.to_thread(_break_pcts_sync, [x["code"] for x in brk])
            if pcts:
                _attach_break_pcts(out["promotion_view"], pcts)

    if out.get("status") == "ok":
        await asyncio.to_thread(db_cache.set, ck, out, _overview_ttl(), "lianban")
        return out
    if is_today:
        stale = await asyncio.to_thread(db_cache.get_stale, ck)
        if stale:
            return stale
    return out


@router.get("/sectors")
async def sectors(date: str | None = Query(None, description="YYYY-MM-DD, 缺省今天"),
                  kind: str = Query("theme", pattern="^(theme|concept|industry)$")):
    """板块梯队排行: 大主题(概念/行业归并主线, 默认)/概念(细分, 兼容)/行业口径。

    每板块附 promo(昨日该板块涨停→今日晋级, 几进几+晋级率, 判板块有没有后续);
    前一交易日未归档时 promo 缺省。"""
    d = _norm_date(date) or _today_str()
    ck = f"lianban:sectors:v4:{d}:{kind}"   # v4: 羊字辈口径扩成 羊/阳/洋/牧
    ttl = _overview_ttl() if d == _today_str() else 3600
    cached = await asyncio.to_thread(db_cache.get, ck, ttl)
    if cached:
        return cached

    stocks = await asyncio.to_thread(db_cache.lianban_stocks_load, d)
    source = "archive"
    if not stocks and d == _today_str():
        try:
            data = await _live_pool(d)
        except Exception as e:
            logger.warning(f"连板池实时获取失败: {e}")
            data = None
        if data and data.get("zt_count"):
            stocks = data.get("rows") or []
            source = "live"
    if not stocks:
        out = {"date": d, "kind": kind, "status": "empty", "sectors": [],
               "unmapped": 0, "prev_date": None}
    else:
        sec, unmapped = _sector_ladder([dict(s) for s in stocks], kind)
        # 昨日板块几进几: 昨日该板块涨停 N 家 → 今日晋级 M 家(判板块接力强度)
        prev = _prev_trading_date(d)
        yday_rows = (await asyncio.to_thread(db_cache.lianban_stocks_load, prev)
                     if prev else [])
        promo = _theme_promo(yday_rows, stocks, kind) if yday_rows else {}
        for b in sec:
            b["promo"] = promo.get(b["name"])
        out = {"date": d, "kind": kind, "status": "ok", "source": source,
               "unmapped": unmapped, "prev_date": prev, "sectors": sec[:60]}
    await asyncio.to_thread(db_cache.set, ck, out, ttl, "lianban")
    return out


# ── AI 解读(梯队思考 + 各主题一句话分析)───────────────────────────────────

_AI_SYSTEM = (
    "你是A股短线连板复盘助手。基于给定的事实数据(涨停/炸板/封板率/几进几晋级率/"
    "断层/各主题成员)做客观解读：语言克制、有据可依、点名具体数字，"
    "不夸大、不荐股、不预测点位。只输出一个 JSON 对象，不要 markdown 围栏。"
)


def _ai_brief_ttl(d: str) -> int:
    """当日盘中数据会变 → 30min; 历史日期已定格 → 1 天。"""
    return 1800 if d == _today_str() else 86400


def _extract_json(raw: str) -> dict | None:
    """从 LLM 回复里抠 JSON(容忍 ```围栏/前后废话)。"""
    t = raw.strip()
    for seg in t.split("```"):
        seg = seg.strip()
        if seg.startswith("json"):
            seg = seg[4:].strip()
        if seg.startswith("{"):
            t = seg
            break
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        obj = json.loads(t[i:j + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


@router.get("/ai-brief")
async def ai_brief(date: str | None = Query(None, description="YYYY-MM-DD, 缺省今天"),
                   kind: str = Query("theme", pattern="^(theme|concept|industry)$")):
    """AI 解读: {ladder: 梯队思考(几进几/断层/情绪), themes: {主题名: 一句话分析}}。

    单次 LLM 调用产出全部内容; 当日 30min / 历史 1 天 KV 缓存(不改数据不重抽)。
    生成失败返回 {"status": "error"} 供前端重试, 失败结果不缓存。
    """
    d = _norm_date(date) or _today_str()
    ck = f"lianban:ai_brief:v3:{d}:{kind}"   # v3: 羊字辈口径扩成 羊/阳/洋/牧
    cached = await asyncio.to_thread(db_cache.get, ck, _ai_brief_ttl(d))
    if cached and cached.get("status") == "ok":
        return cached

    ov = await overview(d)
    if ov.get("status") != "ok":
        return {"status": "empty", "date": d}
    cards = ov.get("cards") or {}
    lines = [f"日期 {d}: 涨停 {cards.get('zt_count')} 家, 炸板 {cards.get('zb_count')} 家, "
             f"封板率 {cards.get('seal_rate')}%, 跌停 {cards.get('dt_count')} 家, "
             f"最高 {cards.get('top_height')} 板, 连板 {cards.get('lb_count')} 家"]
    gaps = ov.get("gaps") or []
    if gaps:
        lines.append("梯队断层: 缺 " + "/".join(str(g) for g in gaps) + " 板")
    pv = ov.get("promotion_view")
    if pv:
        parts = [f"{g['from_h']}进{g['to_h']} {g['passed']}/{g['base']}"
                 f"({g['rate']}%·{g['grade'] or '无'})" for g in pv["groups"]]
        lines.append("今日几进几(昨日N板→今日N+1板): " + " · ".join(parts))
        lines.append(f"总晋级率 {pv['summary']['rate']}%")
    sec = await sectors(d, kind)
    theme_names: list[str] = []
    if sec.get("status") == "ok":
        for b in sec.get("sectors", [])[:15]:
            theme_names.append(b["name"])
            p = b.get("promo")
            ptxt = (f" 昨日{p['base']}家涨停今日晋级{p['passed']}家({p['rate']}%)"
                    if p else "")
            ms = "、".join(f"{m['name']}{m['lianban']}板"
                           for m in b.get("members", [])[:10])
            lines.append(f"主题[{b['name']}] 涨停{b['zt_count']}家 连板{b['lb_count']}家 "
                         f"最高{b['top_height']}板{ptxt} 龙头{b['leader']['name']}: {ms}")
    spec: dict = {"ladder": "≤130字梯队思考: 用几进几数字评价晋级质量, "
                            "结合断层/炸板给情绪位置判断与一句方向感"}
    if theme_names:
        spec["themes"] = {n: "≤60字: 主线逻辑、昨日涨停今日晋级率反映的接力强度"
                            "(板块强不强/有没有后续)、资金认可度、龙头与分歧风险"
                          for n in theme_names}
    user = "\n".join(lines) + "\n\n只输出 JSON(UTF-8, 无围栏): " + json.dumps(
        spec, ensure_ascii=False)
    try:
        from quantforge.api.ai_client import chat
        raw = await chat(system=_AI_SYSTEM, user=user, max_tokens=2600,
                         caller="lianban_brief", disable_reasoning=True,
                         timeout=120)
    except Exception as e:
        logger.warning(f"连板 AI 解读失败: {e}")
        return {"status": "error", "date": d, "detail": "AI 调用失败, 请稍后重试"}
    obj = _extract_json(raw) or {}
    ladder, themes = obj.get("ladder"), obj.get("themes")
    if not (isinstance(ladder, str) and ladder.strip()):
        ladder = raw.strip()[:400]   # JSON 解析失败 → 退化用原文, 不浪费这次调用
    out = {
        "status": "ok", "date": d, "kind": kind, "ladder": ladder.strip(),
        "themes": {k: str(v) for k, v in themes.items() if v}
        if isinstance(themes, dict) else {},
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    await asyncio.to_thread(db_cache.set, ck, out, _ai_brief_ttl(d), "lianban")
    return out


def _phase_of(zt, top, seal, zt_ma, top_ma, prev_zt, prev_top) -> str:
    """情绪阶段(规则判定, 可解释): 冰点/回暖/发酵/高潮/退潮/分化。

    - 冰点: 高度≤2 且涨停家数远低于均值; 退潮: 高度+家数齐缩(封板弱/高度低时)。
    - 高潮: 高度≥4 且不弱于近 10 日均值, 家数不低于均值且封板率健康。
    - 发酵/回暖: 向上, 差别在广度; 分化: 涨停家数升但高度没跟(高位分歧常见)。
    """
    if not zt or top is None:
        return "分化"
    if prev_zt is None or prev_top is None:
        rising = falling = False
    else:
        rising = top > prev_top or zt > prev_zt
        falling = top < prev_top and zt <= prev_zt
    seal = seal if seal is not None else 72.0
    broad = zt >= zt_ma
    if top <= 2 and zt < 0.6 * zt_ma:
        return "冰点"
    if falling and (seal < 68 or top <= 3):
        return "退潮"
    if top >= 4 and top >= top_ma - 1 and broad and seal >= 70:
        return "高潮"
    if rising and broad:
        return "发酵"
    if rising:
        return "回暖"
    if falling:
        return "退潮"
    return "分化"


# 推演特征: 量(涨停/炸板/封板率/高度/连板) + 动量(一日差分); 权重偏高度
_FC_WEIGHTS = {"zt": 1.0, "zb": 0.8, "seal": 1.2, "top": 1.5, "lb": 1.0,
               "d_zt": 0.7, "d_top": 0.7}


def _fc_vector(rows: list[dict], i: int) -> dict | None:
    """第 i 日特征向量(含与前一日差分); 关键字段缺失返回 None。"""
    if i < 1:
        return None
    r, p = rows[i], rows[i - 1]
    zt, top = r.get("zt_count"), r.get("top_height")
    pzt, ptop = p.get("zt_count"), p.get("top_height")
    if zt is None or top is None or pzt is None or ptop is None:
        return None
    return {
        "zt": zt, "top": top, "zb": r.get("zb_count") or 0,
        "seal": r.get("seal_rate") if r.get("seal_rate") is not None else 72.0,
        "lb": r.get("lb_count") or 0,
        "d_zt": zt - pzt, "d_top": top - ptop,
    }


def _forecast_sentiment(rows: list[dict]) -> dict | None:
    """未来三日推演: 历史相似日 kNN + 规则阶段链。

    以今日特征向量在历史(需 ≥8 日)里找最相似 k 日, 取其后 1/2/3 日指标
    中位数为预测值; 阶段沿"今日实际→D+1→D+2→D+3"预测链按 _phase_of 推演。
    可比对日 < 6 返回 None(前端显示历史积累中)。
    """
    n = len(rows)
    if n < 8:
        return None
    today = rows[-1]
    tv = _fc_vector(rows, n - 1)
    if tv is None:
        return None
    cand = [i for i in range(1, n - 3) if _fc_vector(rows, i) is not None]
    if len(cand) < 6:
        return None
    pool = [_fc_vector(rows, i) for i in cand] + [tv]
    mean, std = {}, {}
    for k in _FC_WEIGHTS:
        xs = [float(v.get(k) or 0.0) for v in pool]
        m = sum(xs) / len(xs)
        sd = (sum((x - m) ** 2 for x in xs) / len(xs)) ** 0.5
        mean[k], std[k] = m, sd or 1.0

    def _dist(v: dict) -> float:
        return sum(_FC_WEIGHTS[k] * (((v.get(k) or 0.0) - mean[k]) / std[k]) ** 2
                   for k in _FC_WEIGHTS) ** 0.5

    cand.sort(key=lambda i: _dist(_fc_vector(rows, i)))
    picks = cand[:min(8, len(cand))]

    def _med(h: int, key: str, to_int: bool = False):
        xs = [rows[i + h].get(key) for i in picks]
        xs = [x for x in xs if x is not None]
        if not xs:
            return None
        m = statistics.median(xs)
        return int(round(m)) if to_int else round(float(m), 1)

    pred = {h: {"zt": _med(h, "zt_count", True), "top": _med(h, "top_height", True),
                "lb": _med(h, "lb_count", True), "seal": _med(h, "seal_rate")}
            for h in (1, 2, 3)}
    win = rows[-10:]
    zt_ma = sum(r.get("zt_count") or 0 for r in win) / len(win)
    top_ma = sum(r.get("top_height") or 0 for r in win) / len(win)
    phase_now = _phase_of(today.get("zt_count"), today.get("top_height"),
                          today.get("seal_rate"), zt_ma, top_ma,
                          rows[-2].get("zt_count"), rows[-2].get("top_height"))
    pz, pt = today.get("zt_count"), today.get("top_height")
    phases = []
    for h in (1, 2, 3):
        p = pred[h]
        phases.append(_phase_of(p["zt"], p["top"], p["seal"], zt_ma, top_ma, pz, pt))
        pz, pt = p["zt"], p["top"]
    fdates, day = [], _date.fromisoformat(today["date"])
    while len(fdates) < 3:   # 跳周末的日历日; 节假日未知, 如实近似
        day += timedelta(days=1)
        if day.weekday() < 5:
            fdates.append(day.strftime("%m-%d"))
    return {
        "base_date": today["date"], "phase_now": phase_now,
        "dates": fdates, "phases": phases,
        "zt": [pred[h]["zt"] for h in (1, 2, 3)],
        "top": [pred[h]["top"] for h in (1, 2, 3)],
        "lb": [pred[h]["lb"] for h in (1, 2, 3)],
        "seal": [pred[h]["seal"] for h in (1, 2, 3)],
        "analog_dates": [rows[i]["date"] for i in picks], "n_hist": n,
        "note": (f"按量价特征在近 {n} 个交易日中取 {len(picks)} 个最相似日, "
                 "预测值为其后 1/2/3 日中位数; 阶段为规则推演, 仅供复盘参考"),
    }


@router.get("/sentiment")
async def sentiment(days: int = Query(30, ge=2, le=120)):
    """近 N 日情绪序列(oldest→newest) + forecast 未来三日推演(不足为 null)。"""
    hist = await asyncio.to_thread(db_cache.lianban_sentiment_range, 120)
    rows = hist[-days:] if len(hist) > days else hist
    return {
        "count": len(rows),
        "dates": [r["date"] for r in rows],
        "zt": [r.get("zt_count") for r in rows],
        "dt": [r.get("dt_count") for r in rows],   # None → echarts 断点(30天限制)
        "zb": [r.get("zb_count") for r in rows],
        "seal": [r.get("seal_rate") for r in rows],
        "top": [r.get("top_height") for r in rows],
        "lb": [r.get("lb_count") for r in rows],
        # 首板晋级率(1板→2板)序列: 情绪回暖的领先指标
        "promo12": [
            next((p.get("rate") for p in (r.get("promotion") or [])
                  if p.get("from_h") == 1), None)
            for r in rows
        ],
        "forecast": _forecast_sentiment(hist),
    }


@router.get("/dates")
async def dates(limit: int = Query(90, ge=1, le=365)):
    """已归档交易日列表(newest→oldest), 前端日期选择器用。"""
    return {"dates": await asyncio.to_thread(db_cache.lianban_dates, limit)}


@router.post("/archive")
async def archive(date: str | None = Query(None, description="YYYY-MM-DD, 缺省今天")):
    """手动归档/补数(运维/调度脚本用)。同步等待, 幂等可重跑。"""
    result = await archive_date(date)
    if result.get("status") == "empty":
        return result
    logger.info(f"连板归档完成: {result}")
    return result


# ── 调度器(仅 leader 启动, app.py _spawn_background_tasks 挂载)──────────────

async def _startup_backfill() -> None:
    """库空/近空时回填近 60 自然日(升序逐日, promotion 链天然正确)。

    限速 2s/日(东财 push2ex 无签名, 保守); 周末粗跳, 节假日由空池自然跳过。
    尾部对近 20 个已落库日重算 sentiment——修正早期先补日期的晋级率
    (其"昨日名单"当时还没补进来)。
    """
    dates = set(db_cache.lianban_dates(999))
    if len(dates) >= _BACKFILL_MIN_DAYS:
        return
    logger.info(f"连板历史回填启动: 已落库 {len(dates)} 天 < {_BACKFILL_MIN_DAYS}")
    try:   # 概念映射先建一次, 整个回填复用(约 1 分钟, 失败走行业兜底)
        await asyncio.to_thread(_concept_map_ready)
    except Exception as e:
        logger.warning(f"概念映射构建失败(概念视图将走行业兜底): {e}")
    today = _date.today()
    filled = 0
    for i in range(60, 0, -1):
        day = today - timedelta(days=i)
        if day.weekday() >= 5 or day.isoformat() in dates:
            continue
        try:
            r = await archive_date(day.isoformat())
        except Exception as e:
            logger.warning(f"连板回填 {day} 失败: {e}")
            await asyncio.sleep(1.0)
            continue
        if r.get("status") == "ok":
            filled += 1
            await asyncio.sleep(2.0)
        else:
            await asyncio.sleep(0.3)   # 空池(节假日), 不睡满
    if filled:
        for d in list(reversed(db_cache.lianban_dates(20))):
            _upsert_sentiment_for(d)
    logger.info(f"连板历史回填完成: 补 {filled} 天")


def _next_archive_delay() -> float:
    """距下一次归档时刻(下一工作日 15:10)的秒数。"""
    now = datetime.now()
    target = now.replace(hour=_ARCHIVE_HM[0], minute=_ARCHIVE_HM[1],
                         second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    while target.weekday() >= 5:
        target += timedelta(days=1)
    return (target - now).total_seconds()


async def lianban_archive_scheduler() -> None:
    """工作日 15:10 归档当日涨停池; 启动补当日缺失 + 冷启动回填历史。"""
    if os.getenv("QF_NO_LIANBAN") == "1":
        return
    await asyncio.sleep(90)   # 启动静默, 让预热类任务先跑
    try:
        await _startup_backfill()
    except Exception as e:
        logger.warning(f"连板历史回填异常: {e}")
    # 启动补跑: 已过归档点且当日未落库(如盘中重启/晚间启动)
    now = datetime.now()
    if now.weekday() < 5 and (now.hour, now.minute) >= _ARCHIVE_HM:
        d = now.date().isoformat()
        if not db_cache.lianban_sentiment_load(d):
            try:
                await archive_date(d)
            except Exception as e:
                logger.warning(f"连板当日补归档失败: {e}")
    while True:
        wait = _next_archive_delay()
        logger.info(f"连板归档调度: 下次 {wait / 3600:.1f}h 后")
        await asyncio.sleep(wait)
        try:
            await archive_date()
        except Exception as e:
            logger.warning(f"连板归档失败: {e}")
        await asyncio.sleep(90)   # 跨整分, 防同日重复触发
