"""大盘仪表盘: 把现有各模块串成一个「大盘现在什么情况」的全景页。

聚合来源(全部复用各模块路由函数, 不发 HTTP、沿用各自缓存):
  指数/宽度/分布/成交额/南向   market.py
  量价风险/两融/投资日历       home.py
  涨停连板/情绪周期           lianban.py
  大盘/板块趋势预测           trend.py
  国家队宽基ETF净流入         national_team.py
  三主体舆情                  sentiment_monitor.py
  隔夜美股板块                us_map.py
  量化流水线候选              quant_pipeline.py

产出:
  - 六维可解释评分(宽度/情绪/量能/资金/趋势/舆情, 各带读法与模块跳转)
  - 综合温度 0-100 + 状态标签(冰点/偏冷/中性震荡/偏暖/偏热)
  - 规则版「今日要看什么」提示(无 AI, 每次刷新更新)
  - AI 综合解读(/ai-brief, 按需触发, 30min 缓存)
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import json
import logging
import math
from zoneinfo import ZoneInfo

from fastapi import APIRouter

from quantforge.data.storage import db_cache

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/market-overview", tags=["market-overview"])

_KV_TTL_INTRADAY = 90      # 盘中 90s
_KV_TTL_CLOSED = 900       # 盘后/周末 15min
_SHANGHAI = ZoneInfo("Asia/Shanghai")
_CACHE_KEY = "market_overview:v4:{date}"
_AI_KEY = "market_overview:ai_brief:v2:{date}"
_AI_TTL = 30 * 60

_PHASE_BASE = {"冰点": 22, "退潮": 30, "分化": 50, "回暖": 46, "发酵": 64, "高潮": 78}

_LABEL_BANDS = [(25, "冰点区"), (40, "偏冷"), (60, "中性震荡"), (75, "偏暖"), (101, "偏热(注意过热)")]

# 情绪周期阶段 → 操作能力指引(短线打板语境): 每个阶段该用哪种能力、仓位档、
# 该做什么、最忌什么、重点盯什么。静态表+质量修正, 可解释、不依赖 AI。
_PHASE_ABILITY = {
    "冰点": {
        "core": ["空仓耐心", "低吸修复"],
        "position": "轻仓或空仓(试错单≤1成)",
        "action": "只做两类: 率先反核的首板/超跌人气股低吸; 或等右侧信号(晋级率回升)再动",
        "avoid": "忌追高位板、满仓抄底、接飞刀断板",
        "watch": "昨日连板股溢价(核按钮止住了没)、跌停家数是否收敛、首板晋级率拐头",
        "tabs": [
            {"path": "/lianban", "label": "连板聚焦", "why": "盯率先反核的首板与人气股隔日溢价(修复先锋)"},
            {"path": "/national-team", "label": "国家队动向", "why": "冰点常见护盘, 宽基ETF流入拐点是底部旁证"},
            {"path": "/sentiment-monitor", "label": "舆情监测", "why": "散户净情感见底=冰点确认"},
        ],
    },
    "回暖": {
        "core": ["试错卡位", "首板识别"],
        "position": "1-3成试错, 有利润再加",
        "action": "打首板/低吸卡位人气分支, 试错为主, 对了加错了撤",
        "avoid": "忌上重仓赌大肉、追3板以上高位股",
        "watch": "晋级率(>35%确认回暖)、昨日断板股表现、新题材龙头是否走出",
        "tabs": [
            {"path": "/lianban", "label": "连板聚焦", "why": "首板晋级率是回暖核心确认指标, 盯几进几"},
            {"path": "/ai-picks", "label": "AI推荐", "why": "试错候选从动能买点/补仓信号里挑"},
            {"path": "/sector-leaders", "label": "板块龙头", "why": "找新主线初起的双维共振龙头"},
        ],
    },
    "发酵": {
        "core": ["接力打板", "主线识别"],
        "position": "3-6成, 顺主线做",
        "action": "主线内接力(2-3板)、半路强势股; 龙头敢拿拿得住",
        "avoid": "忌分散打杂毛、离开主线乱追轮动",
        "watch": "主线涨停家数、几进几晋级率、龙头首次分歧的承接力度",
        "tabs": [
            {"path": "/lianban", "label": "连板聚焦", "why": "梯队断层+主题几进几, 接力的主战场"},
            {"path": "/sector-leaders", "label": "板块龙头", "why": "主线确认后找基本面×量价共振龙头"},
            {"path": "/quant", "label": "量化决策", "why": "当日融合候选顺主线消费"},
        ],
    },
    "高潮": {
        "core": ["兑现纪律", "卖在分歧"],
        "position": "只减不加, 兑现浮盈",
        "action": "高位板冲高兑现, 卖在一致转分歧; 剩余仓位跟龙头移动止盈",
        "avoid": "忌高潮追高打板、幻想龙头穿越周期",
        "watch": "空间板是否断板、封板率拐头(<70%预警)、大面/天地板数量",
        "tabs": [
            {"path": "/lianban", "label": "连板聚焦", "why": "空间板断板/封板率拐头=兑现发令枪"},
            {"path": "/sector-crowding", "label": "板块拥挤度", "why": "拥挤度峰值预警踩踏, 先于人潮撤退"},
            {"path": "/sentiment-monitor", "label": "舆情监测", "why": "自媒体亢奋度是高潮的同步计温计"},
        ],
    },
    "退潮": {
        "core": ["空仓防守", "超跌反抽"],
        "position": "≤1成或空仓",
        "action": "管住手; 只做识别度最高人气股的超跌反抽(快进快出), 其余等冰点",
        "avoid": "忌抄底断板股、补仓摊平、逆势接力",
        "watch": "跌停/大面家数、核按钮是否扩散、何时缩量企稳(冰点信号)",
        "tabs": [
            {"path": "/lianban", "label": "连板聚焦", "why": "大面/核按钮扩散度, 空仓纪律的提醒器"},
            {"path": "/market-hub", "label": "市场总览", "why": "宽度塌陷与量能萎缩确认普跌环境"},
            {"path": "/us-map", "label": "美股映射", "why": "退潮期对外围利空更敏感, 防共振下杀"},
        ],
    },
    "分化": {
        "core": ["去弱留强", "辨伪主线"],
        "position": "2-4成集中最强分支",
        "action": "减杂毛换龙头, 只碰量能承接最好的分支; 用隔日溢价辨别真伪主线",
        "avoid": "忌平均主义撒网、对弱势股抱幻想",
        "watch": "分支间强弱切换、龙头vs跟风溢价差、量能能否跟上",
        "tabs": [
            {"path": "/sector-leaders", "label": "板块龙头", "why": "去弱留强换龙头的主工具"},
            {"path": "/sector-crowding", "label": "板块拥挤度", "why": "强弱分支切换看拥挤度差对照"},
            {"path": "/lianban", "label": "连板聚焦", "why": "龙头vs跟风的隔日溢价差辨真伪主线"},
        ],
    },
}
_PHASE_ORDER = ["冰点", "回暖", "发酵", "高潮", "退潮", "分化"]


def _phase_ability(phase: str | None, cards: dict, promo12) -> dict | None:
    """阶段能力指引 + 质量修正(封板率低按降一档执行等)。"""
    if not phase or phase not in _PHASE_ABILITY:
        return None
    base = _PHASE_ABILITY[phase]
    effective, notes = phase, []
    seal, top = cards.get("seal_rate"), cards.get("top_height") or 0
    if seal is not None and seal < 62 and phase in ("高潮", "发酵", "回暖"):
        idx = _PHASE_ORDER.index(phase)
        effective = _PHASE_ORDER[min(idx + 1, len(_PHASE_ORDER) - 1)] if phase != "高潮" else "分化"
        notes.append(f"封板率仅 {seal}%, 情绪成色不足, 按「{effective}」档纪律执行")
    if promo12 is not None and promo12 > 40 and phase in ("回暖", "冰点"):
        notes.append(f"首板晋级率 {promo12}%, 回暖确认度提升")
    if top >= 5 and phase == "高潮":
        notes.append(f"空间板 {top} 板, 兑现优先级最高")
    return {
        "phase": phase, "effective": effective,
        "core": base["core"], "position": base["position"],
        "action": base["action"], "avoid": base["avoid"], "watch": base["watch"],
        "tabs": [{"path": t["path"], "label": t["label"], "why": t["why"]} for t in base["tabs"]],
        "notes": notes,
    }


# ── 工具 ─────────────────────────────────────────────────────────────────────

def _today() -> str:
    return _dt.datetime.now(_SHANGHAI).date().isoformat()


def _intraday() -> bool:
    now = _dt.datetime.now(_SHANGHAI)
    if now.weekday() >= 5:
        return False
    hm = now.hour * 100 + now.minute
    return 915 <= hm <= 1510


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _r1(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return round(f, 1) if f == f else None


async def _safe(name: str, coro, timeout: float) -> dict:
    """扇出包装: 单源失败/超时不影响整体, 标 ok:false。"""
    try:
        data = await asyncio.wait_for(coro, timeout=timeout)
        return {"ok": True, "data": data}
    except asyncio.TimeoutError:
        logger.warning(f"[overview] 源 {name} 超时(>{timeout}s)")
        return {"ok": False, "data": None, "error": f"timeout>{timeout}s"}
    except Exception as e:
        logger.warning(f"[overview] 源 {name} 失败: {e}")
        return {"ok": False, "data": None, "error": str(e)[:120]}


def _map_ratio(r: float) -> float:
    """涨跌比 → 0-100 分段线性: 0.5→25, 1→50, 2→72, ≥4→88。"""
    pts = [(0.0, 5), (0.3, 15), (0.5, 25), (0.7, 35), (1.0, 50),
           (1.5, 65), (2.5, 78), (4.0, 88), (8.0, 92)]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if r <= x1:
            if x1 == x0:
                return y1
            return y0 + (y1 - y0) * (r - x0) / (x1 - x0)
    return pts[-1][1]


# ── 六维评分 ─────────────────────────────────────────────────────────────────

def _score_breadth(b: dict) -> dict:
    ratio = b.get("advance_decline_ratio") or 0.0
    s = _map_ratio(ratio)
    total = b.get("total") or 1
    zt, dt = b.get("limit_up") or 0, b.get("limit_down") or 0
    diff = (zt - dt) / max(total, 1) * 400          # 涨跌停差微调 ±
    s = _clamp(s + diff, 0, 100)
    if ratio < 0.7:
        verdict = f"跌多涨少(涨跌比 {ratio:.2f}), 普跌环境注意仓位"
    elif ratio < 1.2:
        verdict = f"涨跌接近(涨跌比 {ratio:.2f}), 存量分化"
    elif ratio < 2.5:
        verdict = f"涨多跌少(涨跌比 {ratio:.2f}), 赚钱效应尚可"
    else:
        verdict = f"普涨(涨跌比 {ratio:.2f}), 警惕情绪透支"
    return {
        "key": "breadth", "label": "市场宽度", "score": round(s),
        "weight": 0.20, "verdict": verdict,
        "read": "全市场上涨/下跌家数比。>1 涨多跌少, >2 普涨; <0.7 为普跌。"
                "配合涨跌停家数看极端情绪: 跌停多于涨停是强风险信号。",
        "link": "/market-hub", "detail": b,
    }


def _score_emotion(cards: dict, phase: str | None, promo12) -> dict:
    s = _PHASE_BASE.get(phase or "分化", 50)
    seal = cards.get("seal_rate")
    zt = cards.get("zt_count")
    top = cards.get("top_height") or 0
    notes = []
    if phase:
        notes.append(f"情绪阶段「{phase}」")
    if seal is not None:
        if seal < 60:
            s -= 8
            notes.append(f"封板率 {seal}% 偏低, 接力谨慎")
        elif seal >= 75:
            s += 4
            notes.append(f"封板率 {seal}% 健康")
    if top >= 5:
        s += 5
        notes.append(f"空间板 {top} 板")
    elif cards.get("top_height") is not None and top <= 2 and zt is not None:
        s -= 4
        notes.append(f"最高仅 {top} 板, 高度受压")
    if promo12 is not None:
        if promo12 < 25:
            s -= 4
            notes.append(f"首板晋级率 {promo12}% 偏弱")
        elif promo12 > 40:
            s += 3
            notes.append(f"首板晋级率 {promo12}% 活跃")
    s = _clamp(s, 0, 100)
    available = bool(phase or seal is not None or cards.get("top_height") is not None or promo12 is not None)
    verdict = "、".join(notes) or ("短线指标无显著偏离" if available else "连板数据不足")
    return {
        "key": "emotion", "label": "短线情绪", "score": round(s) if available else None,
        "weight": 0.25, "verdict": verdict,
        "read": "由连板梯队判情绪周期: 冰点(高度≤2+涨停缩)→回暖→发酵→高潮→退潮。"
                "封板率=涨停/(涨停+炸板), >75% 强、<60% 弱; 首板晋级率是回暖领先指标。",
        "link": "/lianban",
        "detail": {"phase": phase, "zt": zt, "zb": cards.get("zb_count"),
                   "dt": cards.get("dt_count"), "seal": seal,
                   "top": top, "lb": cards.get("lb_count"), "promo12": promo12},
    }


def _score_volume(vr: dict | None) -> dict:
    if not vr:
        return {"key": "volume", "label": "量能", "score": None, "weight": 0.15,
                "verdict": "量能数据预热中", "read": "预估全天成交量 ÷ 近5日均量(量比)。"
                "1.0-1.3 温和放量最健康; <0.8 缩量观望; >1.5 巨量, 涨为确认跌为出货。",
                "link": "/market-hub", "detail": {}}
    ratio = vr.get("ratio")
    ch = vr.get("index_change_pct")
    amt = vr.get("today_amount_yi") or vr.get("expected_yi")
    if ratio is None:
        s, verdict = 50, "量比预热中"
    elif ratio < 0.75:
        s, verdict = 32, f"明显缩量(量比 {ratio}), 观望情绪重"
    elif ratio < 0.9:
        s, verdict = 45, f"缩量(量比 {ratio}), 方向待选择"
    elif ratio <= 1.25:
        s, verdict = 58, f"量能正常(量比 {ratio})"
    elif ratio <= 1.6:
        if (ch or 0) >= 0:
            s, verdict = 74, f"温和放量(量比 {ratio})且指数上行, 量价配合"
        else:
            s, verdict = 52, f"放量下跌(量比 {ratio}), 警惕抛压"
    else:
        s, verdict = 55, f"巨量(量比 {ratio}), 分歧加大注意波动"
    return {
        "key": "volume", "label": "量能", "score": round(_clamp(s, 0, 100)) if ratio is not None else None,
        "weight": 0.15, "verdict": verdict,
        "read": "预估全天成交量 ÷ 近5日均量(量比)。1.0-1.3 温和放量最健康; "
                "<0.8 缩量观望; >1.5 巨量, 涨为确认跌为出货。",
        "link": "/market-hub",
        "detail": {"ratio": ratio, "amount_yi": amt, "label": vr.get("label"),
                   "desc": vr.get("desc"), "level": vr.get("level"),
                   "vs_prev_pct": vr.get("vs_prev_pct")},
    }


def _score_money(etf_total: dict | None, margin: dict | None) -> dict:
    s, notes = 50.0, []
    etf5 = scale = None
    if etf_total:
        etf5 = etf_total.get("net_in_5d_yi")
        scale = etf_total.get("scale_yi")
        if etf5 is not None:
            s += _clamp(etf5 / 8.0, -18, 18)      # ±144亿 5日 → ±18 分
            notes.append(f"宽基ETF近5日净流入 {etf5:+.0f} 亿")
            streak = etf_total.get("streak_days")
            if streak and streak >= 3:
                notes.append(f"连续 {streak} 日同向")
    if margin:
        series = margin.get("series") or []
        if len(series) >= 6:
            last, prev5 = series[-1].get("rz"), series[-6].get("rz")
            if last and prev5:
                chg = (last / prev5 - 1) * 100
                s += _clamp(chg * 30, -10, 10)
                notes.append(f"两融余额5日 {chg:+.2f}%")
    s = _clamp(s, 0, 100)
    verdict = "；".join(notes) or "资金数据不足"
    return {
        "key": "money", "label": "资金面", "score": round(s) if notes else None,
        "weight": 0.15, "verdict": verdict,
        "read": "国家队看宽基ETF份额净变动(日频, 份额×收盘价), 连续净流入=护盘; "
                "两融余额增速代表杠杆资金进取度。北向已停披露, 用南向做旁证。",
        "link": "/national-team",
        "detail": {"etf5": etf5, "etf_scale": scale,
                   "streak": etf_total.get("streak_days") if etf_total else None},
    }


def _score_trend(fcs: list[dict]) -> dict:
    sh = next((f for f in fcs if f.get("code") in ("sh000001", "000001")), None)
    use = sh or (fcs[0] if fcs else None)
    if not use or use.get("final_score") is None:
        return {"key": "trend", "label": "趋势", "score": None, "weight": 0.15,
                "verdict": "趋势预测尚未生成", "read": "三维度(技术/情绪/信息)加权合成"
                "的多空判断, 16:30 结算跟踪胜率。看方向更要看 confidence 与维度一致性。",
                "link": "/trend", "detail": {}}
    s = _clamp(float(use["final_score"]), 0, 100)
    direction = use.get("final_direction") or "震荡"
    conf = use.get("final_confidence")
    chg = _r1(use.get("change_pct"))
    verdict = f"{use.get('name', '上证')}预测「{direction}」"
    if conf is not None:
        verdict += f", 置信 {round(conf * 100) if conf <= 1 else round(conf)}%"
    if chg is not None:
        verdict += f", 今日 {chg:+.1f}%"
    return {
        "key": "trend", "label": "趋势", "score": round(s),
        "weight": 0.15, "verdict": verdict,
        "read": "三维度(技术/情绪/信息)加权合成的多空判断, 16:30 结算跟踪胜率。"
                "看方向更要看 confidence 与维度一致性(agreement)。",
        "link": "/trend",
        "detail": {"name": use.get("name"), "direction": direction,
                   "confidence": use.get("final_confidence"),
                   "agreement": use.get("agreement"), "change_pct": chg},
    }


def _score_narrative(ov: dict) -> dict:
    cur = (ov.get("current") or {})
    nets = {k: (cur.get(k) or {}).get("net") for k in ("retail", "institution", "media")}
    vals = [v for v in nets.values() if v is not None]
    if not vals:
        return {"key": "narrative", "label": "舆情", "score": None, "weight": 0.10,
                "verdict": "舆情快照未就绪(16:40 采集)",
                "read": "散户(股吧)/机构(研报+星球)/自媒体三主体净情感, 0=中性。"
                        "机构与散户背离时留意: 机构升散户降常见于磨底。",
                "link": "/sentiment-monitor", "detail": {}}
    mean = sum(vals) / len(vals)
    s = _clamp(50 + mean * 2.2, 0, 100)
    delta = ov.get("delta") or {}
    d_notes = [f"{lbl}{'+' if (delta.get(k) or 0) >= 0 else ''}{delta.get(k)}%"
               for k, lbl in (("retail", "散户"), ("institution", "机构"), ("media", "自媒体"))
               if delta.get(k) is not None]
    verdict = f"净情感 散户{nets['retail']}% 机构{nets['institution']}% 自媒体{nets['media']}%"
    if d_notes:
        verdict += "；环比 " + " ".join(d_notes)
    return {
        "key": "narrative", "label": "舆情", "score": round(s),
        "weight": 0.10, "verdict": verdict,
        "read": "散户(股吧)/机构(研报+星球)/自媒体三主体净情感, 0=中性。"
                "机构与散户背离时留意: 机构升散户降常见于磨底。",
        "link": "/sentiment-monitor",
        "detail": {"nets": nets, "delta": delta},
    }


# ── 规则版「今日要看什么」 ────────────────────────────────────────────────────

def _build_watch(breadth, emotion, volume, money, trend, sub: dict) -> list[dict]:
    out: list[dict] = []

    def add(level: str, text: str, link: str):
        out.append({"level": level, "text": text, "link": link})

    d = emotion.get("detail") or {}
    seal, top, zt = d.get("seal"), d.get("top"), d.get("zt")
    if seal is not None and seal < 62:
        add("warn", f"封板率 {seal}% 偏低, 炸板多, 短线接力需谨慎(重点盯晋级率)", "/lianban")
    if top and top >= 5:
        add("warn", f"空间板已达 {top} 板, 情绪高位, 盯龙头分歧与断板情况", "/lianban")
    if zt is not None and d.get("dt") is not None and d["dt"] >= max(5, (zt or 0) // 3):
        add("risk", f"跌停 {d['dt']} 家偏多, 亏钱效应扩散", "/lianban")
    promo = d.get("promo12")
    if promo is not None and promo < 25:
        add("warn", f"首板晋级率仅 {promo}%, 接力意愿弱, 情绪回暖待确认", "/lianban")

    b = breadth.get("detail") or {}
    ratio = b.get("advance_decline_ratio")
    if ratio is not None and ratio < 0.7:
        add("risk", f"涨跌比 {ratio}, 普跌环境, 降低仓位/少动手", "/market-hub")
    elif ratio is not None and ratio > 2.5:
        add("info", f"涨跌比 {ratio}, 普涨环境注意分歧后的兑现", "/market-hub")

    vr = volume.get("detail") or {}
    vratio = vr.get("ratio")
    if vratio is not None and vratio < 0.8:
        add("info", f"量比 {vratio} 明显缩量, 关注何时放量选方向", "/market-hub")
    elif vratio is not None and vratio > 1.6:
        add("warn", f"量比 {vratio} 巨量, 涨则看延续, 跌则防出货", "/market-hub")

    etf5 = (money.get("detail") or {}).get("etf5")
    if etf5 is not None and etf5 <= -50:
        add("warn", f"宽基ETF近5日净流出 {abs(etf5):.0f} 亿, 护盘力度减弱", "/national-team")
    elif etf5 is not None and etf5 >= 50:
        add("info", f"宽基ETF近5日净流入 {etf5:.0f} 亿, 国家队护盘迹象", "/national-team")

    td = trend.get("detail") or {}
    if td.get("direction") == "看空":
        add("risk", f"趋势引擎对大盘「看空」(置信 {td.get('confidence') or '?'}), 注意防守", "/trend")
    elif td.get("direction") == "看多":
        add("info", "趋势引擎对大盘「看多」, 回调关注支撑", "/trend")

    nd = (sub.get("narrative") or {}).get("detail") or {}
    delta = nd.get("delta") or {}
    if delta and (delta.get("institution") or 0) <= -5:
        add("warn", "机构端舆情明显转弱, 中期逻辑留意变化", "/sentiment-monitor")

    if not out and any(s.get("score") is None for s in sub.values()):
        add("info", "部分指标缺失，暂不能判断整体市场风险", "/market-hub")
    if not out:
        add("info", "各项指标无极端值: 常规跟踪量能(量比)与宽度(涨跌比)即可", "/market-hub")
    order = {"risk": 0, "warn": 1, "info": 2}
    out.sort(key=lambda x: order.get(x["level"], 3))
    return out[:6]


def _label_of(score: float) -> str:
    for hi, label in _LABEL_BANDS:
        if score < hi:
            return label
    return _LABEL_BANDS[-1][1]


def _composite(subs: dict) -> tuple[int | None, int]:
    """Only observed dimensions contribute. Suppress the gauge below half coverage."""
    observed = [s for s in subs.values() if s["score"] is not None]
    weight = sum(s["weight"] for s in observed)
    coverage = round(weight * 100)
    if coverage < 50:
        return None, coverage
    return round(sum(s["score"] * s["weight"] for s in observed) / weight), coverage


def _headline(subs: dict) -> str:
    """取偏离 50 最远的两个子分作一句话概括。"""
    ranked = sorted((s for s in subs.values() if s["score"] is not None),
                    key=lambda x: abs(x["score"] - 50), reverse=True)
    parts = [f"{s['label']}：{s['verdict']}" for s in ranked[:2] if s.get("verdict")]
    return "；".join(parts) or "暂无可用指标，请稍后刷新"


# ── 路由 ─────────────────────────────────────────────────────────────────────

@router.get("")
async def get_overview(refresh: bool = False):
    """大盘全景: 聚合各模块 + 六维评分 + 综合标签 + 今日看点。

    盘中 KV 缓存 90s / 盘后 15min; refresh=True 强制重算(各源自身缓存仍在)。
    """
    from quantforge.api.routes import (home as home_mod, lianban as lianban_mod,
                                       market as market_mod,
                                       national_team as nt_mod,
                                       quant_pipeline as quant_mod,
                                       sentiment_monitor as sent_mod,
                                       trend as trend_mod, us_map as usmap_mod)
    date = _today()
    ck = _CACHE_KEY.format(date=date)
    if not refresh:
        cached = await asyncio.to_thread(db_cache.get, ck, _KV_TTL_INTRADAY if _intraday() else _KV_TTL_CLOSED)
        if cached:
            return cached

    async def _sentiment_phase():
        return await lianban_mod.sentiment(days=15)

    (idx_r, brd_r, vol_r, hsgt_r, lb_r, lbm_r, trd_r, etf_r,
     sent_r, us_r, mrg_r, mac_r, qst_r, qc_r) = await asyncio.gather(
        _safe("indices", market_mod.get_market_indices(), 8),
        _safe("breadth", market_mod.get_market_breadth(), 8),
        _safe("volume_risk", home_mod.get_market_volume_risk(), 10),
        _safe("hsgt", market_mod.get_hsgt(), 8),
        _safe("lianban", lianban_mod.overview(None), 10),
        _safe("lianban_sent", _sentiment_phase(), 6),
        _safe("trend", trend_mod.get_forecast(refresh=False), 14),
        _safe("etf_flow", nt_mod.get_etf_flow(days=12), 8),
        _safe("sentiment", sent_mod.get_overview(object="market", days=7), 8),
        _safe("us_sectors", usmap_mod.get_us_sectors(), 8),
        _safe("margin", home_mod.get_margin(), 14),
        _safe("macro", home_mod.macro_timeline(), 8),
        _safe("quant_status", quant_mod.get_status(), 4),
        _safe("quant_cands", quant_mod.get_candidates(), 4),
    )

    # ── 评分 ──
    cards: dict = {}
    phase = promo12 = None
    if lb_r["ok"] and (lb_r["data"] or {}).get("status") == "ok":
        cards = lb_r["data"].get("cards") or {}
    if lbm_r["ok"]:
        fc = (lbm_r["data"] or {}).get("forecast") or {}
        phase = fc.get("phase_now")
        hist = lbm_r["data"] or {}
        promo12 = (hist.get("promo12") or [None])[-1] if hist.get("promo12") else None

    brd = brd_r["data"] or {}
    breadth = _score_breadth(brd) if brd.get("advance_decline_ratio") is not None else {
        "key": "breadth", "label": "市场宽度", "score": None, "weight": 0.20,
        "verdict": "快照未就绪", "read": "", "link": "/market-hub", "detail": {}}
    emotion = _score_emotion(cards, phase, promo12)
    volume = _score_volume(vol_r["data"] if vol_r["ok"] else None)
    etf_total = None
    if etf_r["ok"] and (etf_r["data"] or {}).get("ready"):
        etf_total = etf_r["data"].get("total")
    margin = mrg_r["data"] if mrg_r["ok"] else None
    money = _score_money(etf_total, margin)
    idx_fcs = (trd_r["data"] or {}).get("index") or [] if trd_r["ok"] else []
    trend = _score_trend(idx_fcs)
    narr = _score_narrative(sent_r["data"]) if (sent_r["ok"] and (sent_r["data"] or {}).get("ok")) else {
        "key": "narrative", "label": "舆情", "score": None, "weight": 0.10,
        "verdict": "舆情快照未就绪(16:40 采集)", "read": "", "link": "/sentiment-monitor", "detail": {}}

    subs = {s["key"]: s for s in (breadth, emotion, volume, money, trend, narr)}
    phase_ability = _phase_ability(phase, cards, promo12)
    total, coverage = _composite(subs)
    label = _label_of(total) if total is not None else "数据不足"

    # ── 前端展示用的切片数据 ──
    indices = (idx_r["data"] or {}).get("indices") if idx_r["ok"] else None
    us_sectors_list = None
    if us_r["ok"]:
        secs = (us_r["data"] or {}).get("sectors") or []
        try:
            secs = sorted(secs, key=lambda x: x.get("change_pct") or 0, reverse=True)
        except Exception:
            pass
        us_sectors_list = {"top": secs[:3], "bottom": secs[-3:],
                           "as_of": (us_r["data"] or {}).get("as_of")}
    south = None
    if hsgt_r["ok"]:
        chs = [c for c in (hsgt_r["data"] or {}).get("channels", []) if c.get("available")]
        south = round(sum(c.get("net_buy") or 0 for c in chs), 1) if chs else None
    sec_fcs = (trd_r["data"] or {}).get("sectors") or [] if trd_r["ok"] else []

    def _dir_rank(f):
        return {"看多": 0, "震荡": 1, "看空": 2}.get(f.get("final_direction"), 1)

    sec_sorted = sorted(sec_fcs, key=_dir_rank)
    sector_calls = {
        "bull": [{"name": f.get("name"), "direction": f.get("final_direction"),
                  "score": f.get("final_score"), "conf": f.get("final_confidence")}
                 for f in sec_sorted if f.get("final_direction") == "看多"][:5],
        "bear": [{"name": f.get("name"), "direction": f.get("final_direction"),
                  "score": f.get("final_score"), "conf": f.get("final_confidence")}
                 for f in reversed(sec_sorted) if f.get("final_direction") == "看空"][:5],
    }
    fc_payload = lbm_r["data"] if lbm_r["ok"] else None
    sentiment_fc = (fc_payload or {}).get("forecast")
    macro_tl = (mac_r["data"] or {}) if mac_r["ok"] else {}
    timeline = []
    for day_item in (macro_tl.get("timeline") or [])[:4]:
        for it in (day_item.get("items") or [])[:3]:
            timeline.append({"date": day_item.get("date"), "title": it.get("title")})
    quant_cands = (qc_r["data"] or {}).get("candidates") if qc_r["ok"] else None

    payload = {
        "date": date,
        "generated_at": _dt.datetime.now(_SHANGHAI).isoformat(timespec="seconds"),
        "score": total, "coverage_pct": coverage, "label": label, "headline": _headline(subs),
        "subs": {k: {kk: vv for kk, vv in s.items() if kk != "detail"}
                 for k, s in subs.items()},
        "subs_detail": subs,
        "watch": _build_watch(breadth, emotion, volume, money, trend, subs),
        "phase_ability": phase_ability,
        "sections": {
            "indices": indices,
            "breadth": brd_r["data"] if brd_r["ok"] else None,
            "volume_risk": vol_r["data"] if vol_r["ok"] else None,
            "lianban_cards": cards or None,
            "lianban_phase": phase,
            "sentiment_forecast": sentiment_fc,
            "etf_total": etf_total,
            "etf_groups": [{"key": g.get("key"), "label": g.get("label"),
                            "net_in_yi": g.get("net_in_yi"),
                            "net_in_5d_yi": g.get("net_in_5d_yi"),
                            "streak_days": g.get("streak_days")}
                           for g in ((etf_r["data"] or {}).get("groups") or [])[:6]
                           ] if etf_r["ok"] else None,
            "south_net": south,
            "margin_series_tail": (margin.get("series") or [])[-10:] if margin else None,
            "trend_index": [{"name": f.get("name"), "code": f.get("code"),
                             "direction": f.get("final_direction"),
                             "score": f.get("final_score"),
                             "conf": f.get("final_confidence"),
                             "change_pct": _r1(f.get("change_pct"))}
                            for f in idx_fcs],
            "trend_sectors": sector_calls,
            "us_sectors": us_sectors_list,
            "narrative": (sent_r["data"] or {}).get("current") if sent_r["ok"] else None,
            "narrative_delta": (sent_r["data"] or {}).get("delta") if sent_r["ok"] else None,
            "macro_timeline": timeline[:6],
            "quant": {"status": (qst_r["data"] or {}).get("stage") if qst_r["ok"] else None,
                      "n_candidates": len(quant_cands) if quant_cands is not None and not qc_r["data"].get("pending") else None},
        },
        "sources_ok": {k: v["ok"] for k, v in
                       (("indices", idx_r), ("breadth", brd_r), ("volume", vol_r),
                        ("hsgt", hsgt_r), ("lianban", lb_r), ("trend", trd_r),
                        ("etf", etf_r), ("sentiment", sent_r), ("us", us_r),
                        ("margin", mrg_r), ("macro", mac_r))},
    }
    await asyncio.to_thread(db_cache.set, ck, payload,
                            _KV_TTL_INTRADAY if _intraday() else _KV_TTL_CLOSED, "market")
    return payload


@router.get("/ai-brief")
async def ai_brief(refresh: bool = False):
    """AI 综合解读: 基于当日聚合数据的一次性总结 + 今日最该盯的指标。30min 缓存。"""
    from quantforge.api.ai_client import chat
    date = _today()
    ck = _AI_KEY.format(date=date)
    if not refresh:
        cached = await asyncio.to_thread(db_cache.get, ck, _AI_TTL)
        if cached and cached.get("status") == "ok":
            return cached

    ov = await get_overview(refresh=False)
    if not ov or ov.get("score") is None:
        return {"status": "error", "detail": "聚合数据未就绪"}

    lines = [f"日期 {ov['date']}(周末/节假日则最近交易日数据)",
             f"综合温度 {ov['score']}/100({ov['label']})"]
    for s in ov.get("subs", {}).values():
        if s["score"] is None:
            lines.append(f"- {s['label']}缺失，不作推断")
            continue
        lines.append(f"- {s['label']} {s['score']}分: {s['verdict']}")
    sec = ov.get("sections") or {}
    idx = sec.get("indices") or []
    if idx:
        lines.append("指数: " + " ".join(
            f"{i.get('name')}{_r1(i.get('change_pct')):+.2f}%" if i.get("change_pct") is not None
            else i.get("name", "") for i in idx[:5]))
    brd = sec.get("breadth") or {}
    if brd:
        lines.append(f"宽度: 涨{brd.get('up_count')} 跌{brd.get('down_count')} "
                     f"涨停{brd.get('limit_up')} 跌停{brd.get('limit_down')}")
    lc = sec.get("lianban_cards") or {}
    if lc:
        lines.append(f"连板: 涨停{lc.get('zt_count')} 炸板{lc.get('zb_count')} "
                     f"封板率{lc.get('seal_rate')}% 最高{lc.get('top_height')}板")
    etf = sec.get("etf_total") or {}
    if etf:
        lines.append(f"国家队宽基ETF: 5日净流入 {etf.get('net_in_5d_yi')} 亿, "
                     f"连续{etf.get('streak_days')}日")
    usl = sec.get("us_sectors") or {}
    if usl and usl.get("top"):
        lines.append("隔夜美股板块领涨: " + " ".join(
            f"{s.get('name')}{s.get('change_pct'):+.1f}%" for s in usl["top"][:3]))
    watch = ov.get("watch") or []
    if watch:
        lines.append("规则提示: " + "；".join(w["text"] for w in watch[:4]))
    pa = ov.get("phase_ability")
    if pa:
        lines.append(f"当前情绪阶段「{pa['phase']}」"
                     f"(核心能力: {'/'.join(pa['core'])}; 仓位: {pa['position']}; 忌: {pa['avoid']})"
                     + ("；修正: " + "；".join(pa["notes"]) if pa.get("notes") else ""))
    lines.append("faithful: 只依据上面数字, 不编造; 模糊处说明不确定。")

    system = ("你是 A 股大盘分析助手。输入是系统聚合的多模块指标(宽度/情绪/量能/资金/趋势/舆情)。"
              "输出 JSON(UTF-8, 无围栏): "
              '{"overall": "≤180字的大盘现状综合判断: 现在处于什么环境、多空力量对比、接下来1-2个交易日最可能的剧本", '
              '"watch": [{"indicator": "指标名", "why": "为什么今天要重点看它(结合今天的异常值)", "hint": "出现什么情况该怎么做"}]  '
              "其中 watch 挑 2-4 个今天最值得盯的指标, 优先挑数据里异常/临界的那个。")
    try:
        raw = await chat(system=system, user="\n".join(lines), max_tokens=1200,
                         caller="overview_brief", disable_reasoning=True, timeout=90)
    except Exception as e:
        logger.warning(f"[overview] AI 解读失败: {e}")
        return {"status": "error", "detail": "AI 调用失败, 请稍后重试"}
    overall, watch_out = None, []
    try:
        obj = json.loads(raw)
        overall = obj.get("overall")
        watch_out = obj.get("watch") or []
    except Exception:
        overall = raw.strip()[:500]
    if not overall:
        return {"status": "error", "detail": "AI 返回为空"}
    out = {"status": "ok", "date": date, "overall": str(overall).strip(),
           "watch": [{"indicator": w.get("indicator"), "why": w.get("why"),
                      "hint": w.get("hint")} for w in watch_out if isinstance(w, dict)][:4],
           "generated_at": _dt.datetime.now(_SHANGHAI).isoformat(timespec="seconds")}
    await asyncio.to_thread(db_cache.set, ck, out, _AI_TTL, "market")
    return out
