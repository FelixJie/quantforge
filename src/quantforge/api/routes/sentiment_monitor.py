"""舆情监测 -- 分主体(散户/机构/自媒体)×对象(大盘/板块)×时间的净情感温度计。

指标口径(对齐主流舆情产品):
  净情感 = 正面占比 − 负面占比 (百分比, 如散户 +11.5%)
  三主体: 散户(retail) / 机构(institution) / 自媒体(media)
  对象:   大盘(market) + 8 个板块组(科技/医药/消费白酒/新能源/军工/金融/地产/周期资源)

数据源(全部走项目已验证通路):
  散户   东财股吧成分股热帖(guba SSR JSON, 每对象人气股 top2 各1页) --
         media_type=0 且无 ZMT 自媒体标记的纯散户帖, 按 stockbar_code 归对象
  机构   stock_reports(东财研报, 评级即信号: 买入/增持=正 卖出/减持=负)
         + 知识星球 blog_posts(机构荐股/调研纪要)
  自媒体 股吧自媒体帖(media_type=1/ZMT博主帖, 同一批抓取顺带分流, 零额外请求)
         + 纷传公众号圈帖子

打分: 散户/自媒体口语重(「太惨了」「牛逼」「完了」), 词典打不准 -> GLM 批量打分
为主(每批≤80条, disable_reasoning 小预算), 失败整批降级关键词词典。研报评级是
机构自己给的明确信号, 不走 AI。

快照: 每日 16:40 采集(覆盖 前日16:40~当日16:40 滚动窗口, 无重叠无遗漏), 错开
trend 16:30; 首次上线后台回填(研报按 publish_date 近35天全本地零请求 + 股吧翻页
近21天限速尽力而为)。窗口聚合 = 日期范围 SUM。

Endpoints:
  GET  /api/sentiment-monitor/objects            可用对象
  GET  /api/sentiment-monitor/overview           三主体当前窗口 vs 上一窗口
  GET  /api/sentiment-monitor/history            三主体日度净情感序列
  GET  /api/sentiment-monitor/ai-relation       情绪走势×大盘走势 AI 关系分析(指数可选)
  GET  /api/sentiment-monitor/status             采集状态
  POST /api/sentiment-monitor/run                手动触发采集(需登录)

Env: QF_NO_SENTIMENT_MONITOR=1 关闭调度; QF_SENTIMENT_AI_SCORE=0 关 AI 打分(只用词典)。
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import json
import os
import re
import time
from pathlib import Path

import requests
from fastapi import APIRouter, Depends, HTTPException, Query
from loguru import logger

from quantforge.api.deps import get_current_user
from quantforge.data.storage import db_cache

router = APIRouter(prefix="/sentiment-monitor", tags=["sentiment-monitor"])

_SAMPLES_DIR = Path("data/cache/sentiment_monitor")
_COLLECT_HOUR, _COLLECT_MIN = 16, 40          # 每日采集时刻(收盘后, 错开 trend 16:30)
_BACKFILL_REPORT_DAYS = 35                    # 研报历史回填天数(本地数据, 零请求)
_BACKFILL_GUBA_PAGES = 8                      # 股吧历史回填翻页上限(限速尽力而为)
_GUBA_GAP = 0.4                               # 股吧请求间隔(秒), 温和限速
_AI_BATCH = 80                                # AI 打分每批条数
_AI_NEG_TTL = 900.0                           # AI 打分失败负缓存(秒), 期间直接词典打分
_TTL_OVERVIEW = 10 * 60                       # overview 缓存(内存), 避免高频重算聚合

_AI_ENABLED = os.getenv("QF_SENTIMENT_AI_SCORE", "1") != "0"
_STATE: dict = {
    "last_run": "", "last_status": "init", "last_error": "",
    "last_counts": {}, "backfill": "none",   # none|running|done|failed
    "running": False,
}
_OVERVIEW_CACHE: dict = {"key": "", "at": 0.0, "data": None}
_GUBA_NEG: dict[str, float] = {}             # 股吧负缓存: code -> 过期时间戳
_AI_NEG_UNTIL = 0.0                          # AI 打分整组失败负缓存
_AI_VIEW_NEG_UNTIL = 0.0                     # AI 解读失败负缓存(10min)

# ── 情绪×大盘 AI 关系分析 ────────────────────────────────────────────────────
# 近 N 个采集日的三主体净情感序列 × 同窗口指数单日涨跌, 喂 GLM 分析共振/背离/
# 领先滞后。指数日K走新浪 getKLineData(中证官网不载上证指数, 东财 push2his 与
# 腾讯 ifzq 2026-10-12 起在生产 IP 被 WAF 掐), 结果 KV 缓存 30min(仿 lianban
# ai-brief), 失败 10min 负缓存; refresh=1 可绕过两类缓存强制重跑。
_AI_REL_TTL = 30 * 60                        # 分析结果 KV 缓存(秒)
_AI_REL_NEG_TTL = 600.0                      # 失败负缓存(秒)
_AI_REL_NEG_UNTIL = 0.0                      # 失败负缓存截止时间戳
_AI_REL_INDEXES: dict[str, dict] = {
    "sse":     {"label": "上证指数", "sina": "sh000001"},
    "csi300":  {"label": "沪深300",  "sina": "sh000300"},
    "chinext": {"label": "创业板指", "sina": "sz399006"},
}                     # AI 解读失败负缓存(10min)

# ── 对象体系: 大盘 + 8 板块组 ───────────────────────────────────────────────────
# industries: 申万一级行业名(sector_constituents kind=sw_industry 的 board),
#             用于股吧人气股选择与研报/股吧帖按个股反查归属;
# keywords  : 文本归类词典(研报标题/公众号帖无个股代码时兜底)。
_OBJECTS: dict[str, dict] = {
    "market":     {"label": "大盘", "industries": [], "keywords": []},
    "tech":       {"label": "科技", "industries": ["电子", "计算机", "通信", "传媒"],
                   "keywords": ["科技", "芯片", "半导体", "AI", "人工智能", "算力",
                                "光模块", "软件", "华为", "消费电子", "机器人", "英伟达",
                                "大数据", "云计算", "数据中心", "鸿蒙", "智能驾驶",
                                "游戏", "影视", "短剧", "CPO", "固态硬盘"]},
    "pharma":     {"label": "医药", "industries": ["医药生物", "美容护理"],
                   "keywords": ["医药", "创新药", "医保", "疫苗", "CXO", "中药",
                                "医疗器械", "医院", "集采", "生物医药", "减肥药",
                                "眼科", "医美"]},
    "consumer":   {"label": "消费白酒", "industries": ["食品饮料", "商贸零售", "社会服务",
                                    "农林牧渔", "纺织服饰", "轻工制造", "家用电器"],
                   "keywords": ["白酒", "茅台", "食品", "消费", "零售", "餐饮", "乳制品",
                                "啤酒", "免税", "猪肉", "家电", "农业", "养殖"]},
    "newenergy":  {"label": "新能源", "industries": ["电力设备", "汽车"],
                   "keywords": ["新能源", "光伏", "锂电", "储能", "电池", "充电桩",
                                "风电", "核电", "碳中和", "电动车", "整车", "新势力",
                                "固态电池", "稀土永磁"]},
    "military":   {"label": "军工", "industries": ["国防军工"],
                   "keywords": ["军工", "国防", "导弹", "航空航天", "兵器", "舰船",
                                "军贸", "大飞机", "卫星"]},
    "finance":    {"label": "金融", "industries": ["银行", "非银金融"],
                   "keywords": ["银行", "券商", "保险", "证券", "非银", "银行股",
                                "券商股", "保险股", "牛市旗手"]},
    "realestate": {"label": "地产", "industries": ["房地产", "建筑装饰", "建筑材料"],
                   "keywords": ["地产", "房价", "楼市", "房贷", "保障房", "物业",
                                "建材", "基建"]},
    "cycle":      {"label": "周期资源", "industries": ["有色金属", "煤炭", "钢铁",
                                    "石油石化", "基础化工"],
                   "keywords": ["有色", "铜价", "铝价", "煤炭", "钢铁", "铁矿", "原油",
                                "石油", "化工", "黄金", "稀土", "涨价", "周期股",
                                "磷化工", "锂矿"]},
}
_SUBJECT_LABEL = {"retail": "散户", "institution": "机构", "media": "自媒体"}

# 机构研报评级 -> 情感。券商研报绝大多数为买入/增持, 机构净情感天然高(80~95%),
# 这与真实市场一致(机构公开观点几乎只发看多)。
_RATING_POS = ("买入", "增持", "推荐", "强推", "优于大市", "强于大市", "推荐评级")
_RATING_NEG = ("卖出", "减持", "回避", "看空", "中性偏空")

# 股吧口语情感词典(降级兜底, 见 _kw_sentiment 注释)。
_COLLOQ_POS = ("牛逼", "牛啊", "大肉", "吃肉", "回血", "爆赚", "赚了", "抄底", "满仓干",
               "封板", "新高", "发财", "翻倍", "抢筹", "扫货", "牛市", "大涨", "起飞",
               "冲啊", "涨停", "连板", "加仓", "上车", "起爆", "喜提", "躺赢",
               "涨了", "拉升", "反弹", "突破", "走强", "雄起")
_COLLOQ_NEG = ("太惨", "惨了", "完了", "跑路", "割肉", "割了", "套牢", "被套", "亏麻",
               "血亏", "装死", "泪目", "垃圾", "砸盘", "大跌", "暴跌", "崩了", "窝囊",
               "阴跌", "出货", "清仓", "恐慌", "吓人", "绝望", "吐了", "凉凉", "跌停",
               "暴雷", "爆雷", "退钱", "完蛋", "翻车", "废了", "泄气",
               "可怜", "沦落", "又跌", "一跌", "跌了", "危险", "害怕", "看空", "不看好")


# ── 对象归类 ──────────────────────────────────────────────────────────────────

def _match_object_by_text(text: str) -> str | None:
    """文本关键词归类: 命中数最多的对象胜出(平局取先遍历者), 无命中返回 None。"""
    t = text or ""
    best, best_hits = None, 0
    for key, obj in _OBJECTS.items():
        if key == "market":
            continue
        hits = sum(1 for kw in obj["keywords"] if kw in t)
        if hits > best_hits:
            best, best_hits = key, hits
    return best


_CODE_OBJ_MAP: dict = {"map": {}, "at": 0.0}


def _code_object_map() -> dict[str, set[str]]:
    """code -> {obj_key}: 申万成分行业映射到对象组, 6h 内存缓存(成分低频变化)。"""
    now = time.time()
    if _CODE_OBJ_MAP["map"] and now - _CODE_OBJ_MAP["at"] < 6 * 3600:
        return _CODE_OBJ_MAP["map"]
    mapping: dict[str, set[str]] = {}
    try:
        conn = db_cache._conn()
        for obj_key, obj in _OBJECTS.items():
            for ind in obj["industries"]:
                rows = conn.execute(
                    "SELECT code FROM sector_constituents WHERE kind='sw_industry' "
                    "AND board=?", (ind,)).fetchall()
                for r in rows:
                    code = str(r["code"] or "")
                    if code:
                        mapping.setdefault(code, set()).add(obj_key)
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"sentiment_monitor: code_object_map failed: {exc}")
    _CODE_OBJ_MAP["map"] = mapping
    _CODE_OBJ_MAP["at"] = now
    return mapping


def _objects_for_item(text: str, code: str = "") -> set[str]:
    """一条样本归属的对象集合: 词典优先, 个股行业映射兜底, 空集=仅大盘。"""
    hit = _match_object_by_text(text)
    out = {hit} if hit else set()
    if code:
        out |= _code_object_map().get(code, set())
    return out


def _hot_stocks_for_object(obj_key: str, top: int = 2) -> list[str]:
    """对象的人气氛股: 聚合其申万行业成分, 按快照成交额取 top。6h 内存缓存。"""
    cache = _HOT_STOCKS.get(obj_key)
    now = time.time()
    if cache and now - cache["at"] < 6 * 3600:
        return cache["codes"]
    inds = _OBJECTS[obj_key]["industries"]
    codes: list[str] = []
    for ind in inds:
        rows = db_cache.get_sector_constituents("sw_industry", ind) or []
        codes += [str(r.get("code") or "") for r in rows if r.get("code")]
    codes = list(dict.fromkeys(codes))
    ranked: list[str] = []
    if codes:
        quotes = db_cache.quote_get_many(codes[:600])   # 防御性截断
        ranked = sorted(
            (q for q in quotes.values() if (q.get("amount") or 0) > 0),
            key=lambda q: -(q.get("amount") or 0))
        ranked = [q.get("code") or "" for q in ranked]
    out = [c for c in ranked if c][:top] or codes[:top]
    _HOT_STOCKS[obj_key] = {"at": now, "codes": out}
    return out


_HOT_STOCKS: dict[str, dict] = {}


# ── 股吧抓取(散户+自媒体共用) ─────────────────────────────────────────────────

_GUBA_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://guba.eastmoney.com/",
}
_GUBA_URL = "https://guba.eastmoney.com/list,{code},p{page}.html"


def _parse_guba_html(html: str, code: str) -> list[dict]:
    """从股吧 SSR 页面解析 var article_list JSON -> 帖子列表(标题/时间/主体分流)。"""
    m = re.search(r"var article_list=(\{.*?\});", html, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
    except Exception:
        return []
    out: list[dict] = []
    for it in (data.get("re") or []):
        title = (it.get("post_title") or "").strip()
        ts = (it.get("post_publish_time") or "").strip()
        if not title or not ts:
            continue
        # 分流: media_type=1 或带 ZMT 自媒体结构 -> 自媒体博主帖; 其余纯散户帖。
        zmt = it.get("zmt_article")
        is_media = bool(it.get("media_type")) or bool(zmt and zmt.get("ZMTBizType"))
        # 去掉 $..$ 盘口引用后仍要有实质内容, 剔除「$贵州茅台(SH600519)$」这类空帖。
        bare = re.sub(r"\$\{0,1}[^$]*?\$", "", title).strip()
        if len(bare) < 4:
            continue
        out.append({
            "title": title[:80],
            "ts": ts,
            "subject": "media" if is_media else "retail",
            "code": str(it.get("stockbar_code") or code or ""),
        })
    return out


async def _fetch_guba(code: str, page: int = 1) -> list[dict]:
    """抓一页股吧帖子(80条)。走 run_external 独立池+硬超时, 挂死/被劫持时降级为空;
    失败进 60s 负缓存, 不反复撞死源(线上东财劫持的老坑)。"""
    now = time.time()
    if _GUBA_NEG.get(code, 0) > now:
        return []
    from quantforge.data.feed.executor import run_external

    def _get() -> str:
        r = requests.get(_GUBA_URL.format(code=code, page=page),
                         headers=_GUBA_HEADERS, timeout=10)
        r.raise_for_status()
        return r.text

    try:
        html = await run_external(_get, timeout=12.0)
        return _parse_guba_html(html, code)
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"sentiment_monitor: guba {code} p{page} failed: {exc}")
        _GUBA_NEG[code] = now + 60.0
        return []


# ── 情感打分 ──────────────────────────────────────────────────────────────────

def _rating_sentiment(rating: str) -> str:
    r = (rating or "").strip()
    if not r:
        return ""
    if any(k in r for k in _RATING_NEG):
        return "neg"
    if any(k in r for k in _RATING_POS):
        return "pos"
    return "neu"


def _kw_sentiment(text: str) -> str:
    """词典打分(降级/离线路径): 股吧口语词典优先, 再落回 news 财经关键词词典。

    口语词典是给 AI 打分失败时兜底的--news 词典对「太惨了」「牛逼」这类散户口语
    几乎全判中性, 不补这层降级路径就全是 0%。粗粒度, 只求降级时不失真到全平。"""
    t = text or ""
    pos = sum(1 for kw in _COLLOQ_POS if kw in t)
    neg = sum(1 for kw in _COLLOQ_NEG if kw in t)
    if pos != neg:
        return "pos" if pos > neg else "neg"
    from quantforge.api.routes.news import _score_sentiment
    s = _score_sentiment(t)
    return {"positive": "pos", "negative": "neg"}.get(s, "neu")


async def _ai_score(items: list[dict]) -> None:
    """GLM 批量打分: items 须含 title 字段, 结果就地写回 sentiment 字段。
    每批 ≤_AI_BATCH 条, 整组失败进负缓存并全部降级词典打分。"""
    global _AI_NEG_UNTIL
    if not _AI_ENABLED or not items or time.time() < _AI_NEG_UNTIL:
        for it in items:
            it["sentiment"] = it.get("sentiment") or _kw_sentiment(it.get("title", ""))
        return
    from quantforge.api.ai_client import chat

    for start in range(0, len(items), _AI_BATCH):
        batch = items[start:start + _AI_BATCH]
        lines = "\n".join(f"{i+1}. {it['title']}" for i, it in enumerate(batch))
        system = ("你是A股舆情情感标注员。逐条判断言论对相应板块/个股的态度倾向: "
                  "看多/利好/兴奋=positive; 看空/利空/抱怨亏损/恐慌=negative; "
                  "无明确倾向、纯疑问或闲聊=neutral。注意口语化与反讽"
                  "(如「太惨了」「牛逼」「完了」「冲」)。")
        user = ("逐条标注情感, 只输出严格 JSON 数组, 形如 "
                '[{"i":1,"s":"positive"},...] (i=序号, s∈positive|negative|neutral), '
                "不要输出任何其他内容:\n\n" + lines)
        try:
            raw = await chat(system, user, max_tokens=2048,
                             caller="sentiment_monitor", timeout=45,
                             disable_reasoning=True)
            arr = json.loads(re.search(r"\[.*\]", (raw or ""), re.S).group(0))
            got = {int(x.get("i", 0)): str(x.get("s", "")) for x in arr
                   if isinstance(x, dict)}
            for i, it in enumerate(batch):
                s = got.get(i + 1, "")
                it["sentiment"] = {"positive": "pos", "negative": "neg"}.get(s, "neu")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"sentiment_monitor: ai score batch failed: {exc}")
            for it in batch:
                it["sentiment"] = _kw_sentiment(it.get("title", ""))
            _AI_NEG_UNTIL = time.time() + _AI_NEG_TTL
            return


# ── 采集: 三主体样本池 ────────────────────────────────────────────────────────

def _collect_reports(begin: str, end: str) -> list[dict]:
    """机构研报(本地库, 零网络): 日期区间内全量, 评级即信号, 标题词典兜底归类。"""
    try:
        conn = db_cache._conn()
        rows = conn.execute(
            "SELECT title, code, rating, publish_date FROM stock_reports "
            "WHERE publish_date>=? AND publish_date<=? AND title IS NOT NULL "
            "ORDER BY publish_date", (begin, end)).fetchall()
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"sentiment_monitor: collect reports failed: {exc}")
        return []
    out: list[dict] = []
    for r in rows:
        title = (r["title"] or "").strip()
        if not title:
            continue
        s = _rating_sentiment(r["rating"]) or _kw_sentiment(title)
        out.append({"title": title[:80], "subject": "institution",
                    "sentiment": s, "code": str(r["code"] or ""),
                    "date": str(r["publish_date"] or "")[:10]})
    return out


def _collect_blog(begin_dt: _dt.datetime) -> list[dict]:
    """知识星球机构帖(本地库): 标题+摘要词典打分与归类。"""
    begin = begin_dt.strftime("%Y-%m-%d")
    out: list[dict] = []
    try:
        rows, _ = db_cache.blog_query(page=1, page_size=300)
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"sentiment_monitor: collect blog failed: {exc}")
        return out
    for r in rows:
        created = str(r.get("created_at") or "")[:10]
        if created and created < begin:
            continue
        title = (r.get("ai_title") or r.get("title") or "").strip()
        text = f"{title} {(r.get('preview') or '')[:120]}".strip()
        if not text.strip():
            continue
        out.append({"title": (title or text[:60])[:80], "subject": "institution",
                    "sentiment": _kw_sentiment(text), "code": "", "date": created})
    return out


def _collect_fenchuan(begin_dt: _dt.datetime) -> list[dict]:
    """纷传公众号圈帖子(本地缓存, 零网络): 自媒体源之一, 词典打分。"""
    out: list[dict] = []
    try:
        from quantforge.api.routes import fenchuan
        posts = fenchuan._load_cache().get("posts") or []
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"sentiment_monitor: collect fenchuan failed: {exc}")
        return out
    today = _dt.date.today()
    for p in posts:
        if p.get("is_top"):
            continue
        ts = str(p.get("time") or "").strip()
        d = ts[:10]
        if not re.match(r"\d{4}-\d{2}-\d{2}", d):      # 只有 HH:MM 视为今日
            d = today.isoformat()
        try:
            if _dt.date.fromisoformat(d) < begin_dt.date():
                continue
        except ValueError:
            continue
        title = (p.get("title") or "").strip()
        text = f"{title} {(p.get('text') or '')[:120]}".strip()
        if not text:
            continue
        out.append({"title": (title or text[:60])[:80], "subject": "media",
                    "sentiment": _kw_sentiment(text), "code": "", "date": d})
    return out


async def _collect_guba_samples(date_str: str) -> list[dict]:
    """股吧抓取: 每对象人气股 top2 各1页, 过滤滚动窗口(前日采集时刻~当日采集时刻)。
    同一批帖子顺带分流散户/自媒体。"""
    cut = _dt.datetime.strptime(date_str, "%Y-%m-%d").replace(
        hour=_COLLECT_HOUR, minute=_COLLECT_MIN)
    begin_ts = (cut - _dt.timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
    items: list[dict] = []
    for obj_key in _OBJECTS:
        if obj_key == "market":
            continue
        for code in _hot_stocks_for_object(obj_key):
            posts = await _fetch_guba(code, 1)
            for p in posts:
                if p["ts"] < begin_ts or p["ts"] > cut.strftime("%Y-%m-%d %H:%M"):
                    continue
                p["date"] = date_str
                items.append(p)
            await asyncio.sleep(_GUBA_GAP)
    return items


# ── 聚合入库 ──────────────────────────────────────────────────────────────────

def _aggregate(items: list[dict]) -> dict[tuple[str, str], dict]:
    """items -> {(subject, object): {pos,neg,neu,samples}}。market=全量, 其余按对象。"""
    agg: dict[tuple[str, str], dict] = {}
    for it in items:
        s = it.get("sentiment") if it.get("sentiment") in ("pos", "neg", "neu") else "neu"
        objs = _objects_for_item(it.get("title", ""), it.get("code", ""))
        objs = (set(objs) if objs else set()) | {"market"}
        for obj_key in objs:
            cell = agg.setdefault((it["subject"], obj_key),
                                  {"pos": 0, "neg": 0, "neu": 0, "samples": 0})
            cell[s] += 1
            cell["samples"] += 1
    return agg


def _write_snapshot(date_str: str, agg: dict[tuple[str, str], dict]) -> int:
    """聚合结果 upsert 进 sentiment_snapshots(同日重采覆盖)。"""
    if not agg:
        return 0
    now = _dt.datetime.now().isoformat(timespec="seconds")
    conn = db_cache._conn()
    with db_cache._write_lock:
        conn.executemany(
            "INSERT INTO sentiment_snapshots (date, subject, object, pos, neg, neu, "
            "samples, updated_at) VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(date, subject, object) DO UPDATE SET "
            "pos=excluded.pos, neg=excluded.neg, neu=excluded.neu, "
            "samples=excluded.samples, updated_at=excluded.updated_at",
            [(date_str, k[0], k[1], v["pos"], v["neg"], v["neu"], v["samples"], now)
             for k, v in agg.items()])
        conn.commit()
    return len(agg)


def _save_samples(date_str: str, items: list[dict]) -> None:
    """当日代表性样本(每对象×主体 正/负各top3标题), 供前端明细。"""
    out: dict = {}
    for it in items:
        objs = _objects_for_item(it.get("title", ""), it.get("code", "")) or set()
        objs = set(objs) | {"market"}
        for obj_key in objs:
            cell = out.setdefault(obj_key, {}).setdefault(it["subject"], {})
            bucket = cell.setdefault(it.get("sentiment") or "neu", [])
            bucket.append(it.get("title", ""))
    slim = {o: {s: {k: v[:3] for k, v in c.items() if k in ("pos", "neg")}
                for s, c in subs.items()} for o, subs in out.items()}
    try:
        _SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
        (_SAMPLES_DIR / f"samples_{date_str}.json").write_text(
            json.dumps(slim, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"sentiment_monitor: save samples failed: {exc}")


# ── 每日采集 ──────────────────────────────────────────────────────────────────

async def collect_daily(date_str: str) -> dict:
    """采集当日(滚动窗口)三主体舆情 -> 打分 -> 分对象聚合 -> 落库。"""
    cut = _dt.datetime.strptime(date_str, "%Y-%m-%d")
    begin = cut - _dt.timedelta(days=1)

    # 研报按天入库且东财常滞后到晚上 -> 16:40 采集时当日研报大多还没灌,
    # 机构窗口多回看一天([D-2, D]), 比例不受影响(见模块头注释)。
    reports = _collect_reports((begin - _dt.timedelta(days=1)).strftime("%Y-%m-%d"),
                               date_str)
    blogs = _collect_blog(begin)
    fenchuan_posts = _collect_fenchuan(begin)
    guba = await _collect_guba_samples(date_str)

    ai_items = [it for it in guba if it["subject"] in ("retail", "media")]
    await _ai_score(ai_items)          # 就地写回 sentiment

    items = reports + blogs + fenchuan_posts + guba
    agg = _aggregate(items)
    wrote = _write_snapshot(date_str, agg)
    _save_samples(date_str, items)
    _OVERVIEW_CACHE["key"] = ""        # 聚合已更新, 失效 overview 缓存
    counts = {s: sum(1 for it in items if it["subject"] == s)
              for s in ("retail", "institution", "media")}
    logger.info(f"sentiment_monitor[{date_str}]: 采集 {len(items)} 条 "
                f"(散户{counts['retail']}/机构{counts['institution']}/"
                f"自媒体{counts['media']}), 落库 {wrote} 格")
    return {"date": date_str, "items": len(items), "cells": wrote, "counts": counts}


async def _backfill() -> None:
    """首次上线回填: 研报近35天(全本地零请求) + 股吧翻页近21天(限速尽力而为)。
    股吧帖子按自然日分桶(>16:40 归次日快照), 回填多少算多少, 失败即止。"""
    if _STATE["backfill"] == "running":
        return
    _STATE["backfill"] = "running"
    try:
        today = _dt.date.today()
        begin = (today - _dt.timedelta(days=_BACKFILL_REPORT_DAYS)).isoformat()
        reports = _collect_reports(begin, today.isoformat())
        for date_str in sorted({it["date"] for it in reports if it["date"]}):
            day_items = [it for it in reports if it["date"] == date_str]
            _write_snapshot(date_str, _aggregate(day_items))
        logger.info(f"sentiment_monitor: 研报回填 {len(reports)} 条完成")

        # 股吧翻页回填: 每对象人气股1只, 翻页直到早于回填起点。
        gbegin = (today - _dt.timedelta(days=21)).isoformat()
        all_posts: list[dict] = []
        for obj_key in _OBJECTS:
            if obj_key == "market":
                continue
            codes = _hot_stocks_for_object(obj_key, top=1)
            for code in codes:
                for page in range(1, _BACKFILL_GUBA_PAGES + 1):
                    posts = await _fetch_guba(code, page)
                    if not posts:
                        break
                    older = [p for p in posts if p["ts"][:10] < gbegin]
                    all_posts += [p for p in posts if p["ts"][:10] >= gbegin]
                    if older:
                        break
                    await asyncio.sleep(_GUBA_GAP)
        await _ai_score(all_posts)
        for it in all_posts:               # >16:40 的帖子归次日快照(对齐滚动窗口)
            d = _dt.datetime.strptime(it["ts"][:10], "%Y-%m-%d")
            if it["ts"][11:16] > f"{_COLLECT_HOUR:02d}:{_COLLECT_MIN:02d}":
                d += _dt.timedelta(days=1)
            it["date"] = d.strftime("%Y-%m-%d") if d.date() <= today else today.isoformat()
            it["subject"] = it.get("subject") or "retail"
        for date_str in sorted({it["date"] for it in all_posts}):
            _write_snapshot(date_str, _aggregate([x for x in all_posts
                                                  if x["date"] == date_str]))
        logger.info(f"sentiment_monitor: 股吧回填 {len(all_posts)} 条完成")
        _STATE["backfill"] = "done"
    except Exception as exc:  # noqa: BLE001
        _STATE["backfill"] = "failed"
        logger.warning(f"sentiment_monitor: backfill failed: {exc}")


# ── 查询: 窗口聚合 ────────────────────────────────────────────────────────────

def _latest_snapshot_date() -> str:
    try:
        row = db_cache._conn().execute(
            "SELECT MAX(date) AS d FROM sentiment_snapshots").fetchone()
        return row["d"] if row and row["d"] else ""
    except Exception:
        return ""


def _sum_window(anchor: str, days: int, offset: int = 0) -> dict[tuple[str, str], dict]:
    """以 anchor 为终点(不含 offset 天平移)的 days 日窗口聚合。"""
    end = _dt.date.fromisoformat(anchor) - _dt.timedelta(days=offset)
    begin = end - _dt.timedelta(days=days - 1)
    try:
        rows = db_cache._conn().execute(
            "SELECT subject, object, SUM(pos) AS pos, SUM(neg) AS neg, "
            "SUM(neu) AS neu, SUM(samples) AS samples FROM sentiment_snapshots "
            "WHERE date>=? AND date<=? GROUP BY subject, object",
            (begin.isoformat(), end.isoformat())).fetchall()
    except Exception:
        return {}
    return {(r["subject"], r["object"]): {"pos": r["pos"] or 0, "neg": r["neg"] or 0,
                                          "neu": r["neu"] or 0,
                                          "samples": r["samples"] or 0}
            for r in rows}


def _net(cell: dict) -> float:
    total = (cell.get("pos") or 0) + (cell.get("neg") or 0) + (cell.get("neu") or 0)
    return round(((cell.get("pos") or 0) - (cell.get("neg") or 0)) / total * 100, 1) \
        if total else 0.0


def _subjects_view(win: dict[tuple[str, str], dict], obj_key: str) -> dict:
    out = {}
    for subject in ("retail", "institution", "media"):
        cell = win.get((subject, obj_key)) or {}
        out[subject] = {
            "label": _SUBJECT_LABEL[subject],
            "net": _net(cell),
            "pos": cell.get("pos") or 0, "neg": cell.get("neg") or 0,
            "neu": cell.get("neu") or 0, "samples": cell.get("samples") or 0,
        }
    return out


async def _ai_overview_view(payload: dict, obj_key: str) -> str | None:
    """三主体净情感数字 -> 一句话解读。best-effort, 10min 内存缓存由调用方管理;
    AI 全挂时 10min 负缓存, 避免每次请求都把 5 个 provider 撞一遍(超时/配额场景)。"""
    global _AI_VIEW_NEG_UNTIL
    if time.time() < _AI_VIEW_NEG_UNTIL:
        return None
    from quantforge.api.ai_client import chat
    label = _OBJECTS[obj_key]["label"]
    cur, prev = payload["current"], payload["prev"]
    lines = []
    for s in ("retail", "institution", "media"):
        c, p = cur[s], prev[s]
        lines.append(f"{_SUBJECT_LABEL[s]}: 当前净情感{c['net']:+.1f}%"
                     f"(样本{c['samples']}), 上一周期{p['net']:+.1f}%")
    system = "你是资深A股舆情分析师, 擅长从不同市场参与者的情绪背离中提炼观点。"
    user = (f"这是「{label}」方向的舆情净情感(正面占比-负面占比):\n"
            + "\n".join(lines) +
            "\n\n请用两三句话(90字内)解读: 谁在转暖谁在转冷、有无情绪背离"
            "(如散户冷机构热的含义), 对短线节奏的提示。直接给结论, 不要分点、"
            "不要 markdown 符号。")
    try:
        text = await chat(system, user, max_tokens=260, caller="sentiment_monitor",
                          timeout=25, disable_reasoning=True)
        return (text or "").replace("*", "").replace("#", "").strip() or None
    except Exception as exc:  # noqa: BLE001
        _AI_VIEW_NEG_UNTIL = time.time() + 600.0
        logger.debug(f"sentiment_monitor: ai overview view failed: {exc}")
        return None


# ── 调度 ──────────────────────────────────────────────────────────────────────

async def run_forever() -> None:
    """每日 16:40 采集; 启动补当日缺失; 空表触发一次历史回填。"""
    if os.getenv("QF_NO_SENTIMENT_MONITOR", "") == "1":
        return
    await asyncio.sleep(60)              # 让启动期重活先跑
    try:
        n = db_cache._conn().execute(
            "SELECT COUNT(*) AS c FROM sentiment_snapshots").fetchone()["c"]
        if not n:
            await _backfill()
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"sentiment_monitor: backfill gate failed: {exc}")

    async def _collect_today() -> None:
        if _STATE["running"]:
            return
        _STATE["running"] = True
        date_str = _dt.date.today().isoformat()
        try:
            # 采集日校正: 本地时钟慢时以股吧最新帖日期为准(本地慢12h的老坑)。
            for obj_key in list(_OBJECTS)[1:2]:
                for code in _hot_stocks_for_object(obj_key, 1):
                    posts = await _fetch_guba(code, 1)
                    if posts:
                        newest = max(p["ts"][:10] for p in posts)
                        if newest > date_str:
                            date_str = newest
                        break
            done = db_cache._conn().execute(
                "SELECT COUNT(*) AS c FROM sentiment_snapshots WHERE date=? "
                "AND subject='retail'", (date_str,)).fetchone()["c"]
            if not done:
                res = await collect_daily(date_str)
                _STATE.update(last_run=date_str, last_status="ok", last_error="",
                              last_counts=res.get("counts") or {})
        except Exception as exc:  # noqa: BLE001
            _STATE["last_status"] = "error"
            _STATE["last_error"] = f"{type(exc).__name__}: {exc}"
            logger.warning(f"sentiment_monitor: collect failed: {exc}")
        finally:
            _STATE["running"] = False

    await _collect_today()
    while True:
        now = _dt.datetime.now()
        nxt = now.replace(hour=_COLLECT_HOUR, minute=_COLLECT_MIN,
                          second=0, microsecond=0)
        if nxt <= now:
            nxt += _dt.timedelta(days=1)
        await asyncio.sleep(max(60, (nxt - now).total_seconds()))
        await _collect_today()


# ══════════════════════════════════════════════════════════════════════════════
# Endpoints
# ══════════════════════════════════════════════════════════════════════════════

@router.get("/objects")
async def list_objects() -> dict:
    """可用对象列表(大盘+板块组)。"""
    return {"objects": [{"key": k, "label": v["label"],
                         "industries": v["industries"]} for k, v in _OBJECTS.items()]}


@router.get("/overview")
async def get_overview(object: str = Query("market"),     # noqa: A002
                       days: int = Query(7, ge=2, le=35)) -> dict:
    """三主体当前窗口 vs 上一窗口净情感对比(如 15% -> 11.5%)。"""
    if object not in _OBJECTS:
        raise HTTPException(400, f"未知对象 {object}")
    anchor = _latest_snapshot_date()
    if not anchor:
        return {"ok": False, "reason": "暂无快照数据, 采集后可用", "objects":
                [{"key": k, "label": v["label"]} for k, v in _OBJECTS.items()]}
    key = f"{object}:{days}:{anchor}"
    now = time.time()
    if _OVERVIEW_CACHE["key"] == key and now - _OVERVIEW_CACHE["at"] < _TTL_OVERVIEW:
        return _OVERVIEW_CACHE["data"]

    cur_win = _sum_window(anchor, days, offset=0)
    prev_win = _sum_window(anchor, days, offset=days)
    cur, prev = _subjects_view(cur_win, object), _subjects_view(prev_win, object)
    delta = {s: round(cur[s]["net"] - prev[s]["net"], 1)
             for s in ("retail", "institution", "media")}
    try:
        samples = json.loads(
            (_SAMPLES_DIR / f"samples_{anchor}.json").read_text(encoding="utf-8"))
        sample_titles = samples.get(object) or {}
    except Exception:
        sample_titles = {}
    data = {
        "ok": True, "object": object, "label": _OBJECTS[object]["label"],
        "days": days, "anchor": anchor,
        "current": cur, "prev": prev, "delta": delta,
        "samples": sample_titles,
    }
    ai = await _ai_overview_view(data, object)
    if ai:
        data["ai_view"] = ai
    _OVERVIEW_CACHE.update(key=key, at=now, data=data)
    return data


@router.get("/history")
async def get_history(object: str = Query("market"),    # noqa: A002
                      days: int = Query(35, ge=7, le=180)) -> dict:
    """三主体日度净情感时间序列(0=中性基准)。"""
    if object not in _OBJECTS:
        raise HTTPException(400, f"未知对象 {object}")
    anchor = _latest_snapshot_date()
    if not anchor:
        return {"ok": False, "reason": "暂无快照数据", "series": []}
    begin = (_dt.date.fromisoformat(anchor) - _dt.timedelta(days=days)).isoformat()
    try:
        rows = db_cache._conn().execute(
            "SELECT date, subject, pos, neg, neu FROM sentiment_snapshots "
            "WHERE object=? AND date>=? AND samples>0 ORDER BY date",
            (object, begin)).fetchall()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"查询失败: {exc}") from exc
    by_date: dict[str, dict] = {}
    for r in rows:
        d = by_date.setdefault(r["date"], {"date": r["date"]})
        d[r["subject"]] = _net({"pos": r["pos"], "neg": r["neg"], "neu": r["neu"]})
    return {"ok": True, "object": object, "label": _OBJECTS[object]["label"],
            "series": list(by_date.values())}


def _parse_index_daily(rows: list | None) -> dict[str, dict]:
    """新浪日K行列表 -> {date: {'pct': 单日涨跌幅%, 'close': 收盘}}。纯函数, 仅交易日有值。"""
    out: dict[str, dict] = {}
    prev: float | None = None
    for row in rows or []:
        d = str(row.get("day") or "")
        try:
            c = float(row["close"])
        except (KeyError, TypeError, ValueError):
            continue
        if len(d) == 10 and prev:
            out[d] = {"pct": round((c / prev - 1) * 100, 2), "close": c}
        prev = c
    return out


def _fetch_index_daily(symbol: str, datalen: int) -> dict[str, dict]:
    """新浪指数日K -> {date: {...}}。网络请求 + _parse_index_daily 解析。"""
    r = requests.get(
        "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData",
        params={"symbol": symbol, "scale": "240", "ma": "no", "datalen": str(datalen)},
        timeout=12, headers={"Referer": "https://finance.sina.com.cn"})
    return _parse_index_daily(r.json())


@router.get("/ai-relation")
async def ai_relation(index: str = Query("sse"),                     # noqa: A002
                      days: int = Query(25, ge=10, le=60),
                      refresh: int = Query(0)) -> dict:
    """三主体情绪走势 × 大盘走势 关系的 AI 分析(共振/背离/领先滞后/当前含义)。

    返回 ok=False 时带 reason, 前端静默降级, 不抛 500(分析是增强项, 不是主数据)。
    series 为情绪与指数逐日配对结果, 供前端画双轴对照图。
    """
    global _AI_REL_NEG_UNTIL
    meta = _AI_REL_INDEXES.get(index)
    if not meta:
        raise HTTPException(400, f"未知指数 {index}, 可选: {', '.join(_AI_REL_INDEXES)}")
    force = bool(refresh)
    key = f"sentiment_ai_rel_{index}_{days}"
    if not force:
        cached = db_cache.get(key, ttl_seconds=_AI_REL_TTL)
        if cached:
            cached["cached"] = True
            return cached

    # 情绪序列: 最近 days 个有样本的采集日(object=market)
    rows = db_cache._conn().execute(
        "SELECT DISTINCT date FROM sentiment_snapshots WHERE object='market' "
        "AND samples>0 ORDER BY date DESC LIMIT ?", (days,)).fetchall()
    dates = [r["date"] for r in rows][::-1]
    if len(dates) < 8:
        return {"ok": False, "reason": f"情绪快照不足(仅 {len(dates)} 天), 需积累后再试"}
    ph = ",".join(["?"] * len(dates))
    rows = db_cache._conn().execute(
        f"SELECT date, subject, pos, neg, neu FROM sentiment_snapshots "
        f"WHERE object='market' AND samples>0 AND date IN ({ph})",
        dates).fetchall()
    sent: dict[str, dict] = {}
    for r in rows:
        cell = sent.setdefault(r["date"], {})
        cell[r["subject"]] = _net({"pos": r["pos"], "neg": r["neg"], "neu": r["neu"]})

    idx = await asyncio.to_thread(_fetch_index_daily, meta["sina"], days * 2 + 10)
    paired = []
    for d in dates:
        ix = idx.get(d)
        if not ix:
            continue                      # 周末等非交易日/缺K线, 跳过
        s = sent.get(d) or {}
        paired.append({"date": d,
                       "retail": s.get("retail"),
                       "institution": s.get("institution"),
                       "media": s.get("media"),
                       "index_pct": ix["pct"], "index_close": ix["close"]})
    if len(paired) < 6:
        return {"ok": False, "reason": "情绪快照与指数交易日重叠不足, 稍后再试"}

    if not force and time.time() < _AI_REL_NEG_UNTIL:
        return {"ok": False, "reason": "AI 分析暂时不可用(失败冷却中), 稍后再试"}
    from quantforge.api.ai_client import chat
    lines = []
    for p in paired:
        parts = [f"{_SUBJECT_LABEL[s]} {p[s]:+.1f}%" if p.get(s) is not None
                 else f"{_SUBJECT_LABEL[s]} 无样本" for s in ("retail", "institution", "media")]
        lines.append(f"{p['date'][5:]} " + "  ".join(parts)
                     + f"  |  {meta['label']} {p['index_pct']:+.2f}%")
    system = ("你是资深A股分析师, 擅长把分主体舆情情绪与大盘指数走势对照研判。"
              "直接给结论, 不用 markdown 符号。")
    user = (f"下面是近{len(paired)}个交易日的三主体净情感(正面占比-负面占比, 正=偏多)"
            f"与{meta['label']}单日涨跌幅对照(按日期):\n" + "\n".join(lines) +
            "\n\n请输出三段短文(共260字内), 每段以「一、」「二、」「三、」开头:\n"
            "一、共振与背离: 情绪与指数哪些时段同向、哪些背离(点出具体日期);\n"
            "二、领先滞后: 三主体谁对指数有1-3日领先性, 用序列变化说话;\n"
            "三、当前含义: 最新情绪位置(极值/拐点)叠加指数位置给研判, 末尾一句风险提示。")
    try:
        text = await chat(system, user, max_tokens=620, caller="sentiment_monitor",
                          timeout=45, disable_reasoning=True)
        text = (text or "").replace("*", "").replace("#", "").strip()
        if not text:
            raise ValueError("empty reply")
        out = {"ok": True, "text": text, "index": index, "index_label": meta["label"],
               "days": len(paired), "series": paired,
               "generated_at": _dt.datetime.now().isoformat(timespec="minutes"),
               "cached": False}
        db_cache.set(key, out, _AI_REL_TTL, category="sentiment")
        return out
    except Exception as exc:  # noqa: BLE001
        _AI_REL_NEG_UNTIL = time.time() + _AI_REL_NEG_TTL
        logger.debug(f"sentiment_monitor: ai-relation failed: {exc}")
        return {"ok": False, "reason": "AI 分析暂时不可用, 稍后再试"}


@router.get("/status")
async def get_status() -> dict:
    """采集状态: 最近一次采集、回填进度、快照覆盖范围。"""
    anchor = _latest_snapshot_date()
    try:
        row = db_cache._conn().execute(
            "SELECT MIN(date) AS d FROM sentiment_snapshots WHERE samples>0").fetchone()
        first = row["d"] if row and row["d"] else ""
        n_days = db_cache._conn().execute(
            "SELECT COUNT(DISTINCT date) AS c FROM sentiment_snapshots").fetchone()["c"]
    except Exception:
        first, n_days = "", 0
    return {"ok": True, "state": _STATE, "first_date": first, "latest_date": anchor,
            "snapshot_days": n_days, "collect_at": f"{_COLLECT_HOUR:02d}:{_COLLECT_MIN:02d}",
            "ai_enabled": _AI_ENABLED}


@router.post("/run")
async def trigger_run(_: dict = Depends(get_current_user)) -> dict:
    """手动触发当日采集(需登录)。后台跑, 轮询 /status 看结果。"""
    if _STATE["running"]:
        return {"ok": True, "note": "采集进行中"}
    asyncio.create_task(_manual_run())
    return {"ok": True, "note": "已触发, 轮询 /api/sentiment-monitor/status"}


async def _manual_run() -> None:
    _STATE["running"] = True
    date_str = _dt.date.today().isoformat()
    try:
        res = await collect_daily(date_str)
        _STATE.update(last_run=date_str, last_status="ok", last_error="",
                      last_counts=res.get("counts") or {})
    except Exception as exc:  # noqa: BLE001
        _STATE["last_status"] = "error"
        _STATE["last_error"] = f"{type(exc).__name__}: {exc}"
    finally:
        _STATE["running"] = False
