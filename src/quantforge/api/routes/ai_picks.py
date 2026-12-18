"""AI daily stock picks — every day the AI analyses momentum buy-point candidates.

The pick count is NOT fixed at 10: every stock the momentum scan flags as a buy
point is recommended, ranked best → worst. The dashboard home panel shows only the
top 10; the full /ai-picks page lists them all.

Flow:
  1. Momentum-scan a liquid pool from the realtime snapshot
  2. Keep every stock at / near a buy point (ranked best → worst, capped for tokens)
  3. Enrich each candidate with latest market data (price, change%, technical signals)
  4. Send to Doubao AI with a structured prompt
  5. Parse JSON response → cache for 24 h per calendar date
  6. Return picks + market summary

荐股一天更新两次：午盘收盘后(11:30-13:00 之间触发，时段 ``midday``)与下午收盘后
(15:00 之后触发，时段 ``close``)。两次分别落盘、互不覆盖；首页/``daily`` 显示当天
**最新一次**。时段由触发时间自动判定，无需外部参数。

Endpoints:
  GET  /api/ai-picks/daily      → today's *latest* slot picks, ranked (cached)
  POST /api/ai-picks/refresh    → force regenerate in background
  GET  /api/ai-picks/history    → list of cached slots + performance preview
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import datetime as _dt
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, HTTPException
from loguru import logger

router = APIRouter(prefix="/ai-picks", tags=["ai-picks"])

_CACHE_DIR = Path("data/cache/ai_picks")
_RUNNING: dict[str, bool] = {}   # per-strategy flag to avoid concurrent regeneration

# 选股策略：momentum(规则化动能买卖点，默认) / ultra(超短量价) / probe(试盘点) /
# dip(大跌抄底)。momentum 沿用旧缓存键(无策略后缀)以兼容历史文件。
_STRATEGIES = {
    "momentum": "动能买点",
    "ultra": "超短量价",
    "probe": "试盘点",
    "dip": "大跌抄底",
    "ambush": "低吸埋伏",
    "addsig": "补仓信号",
}
_DEFAULT_STRATEGY = "momentum"


def _norm_strategy(s: str | None) -> str:
    return s if s in _STRATEGIES else _DEFAULT_STRATEGY


# ── Cache helpers ──────────────────────────────────────────────────────────────

# 时段定义：荐股一天两次 —— 午盘收盘后(midday)、下午收盘后(close)。
# 触发时间落入哪个区间就归到哪个时段；同一时段内重复刷新覆盖同一份，跨时段新建。
_SLOT_CN = {
    "preopen": "盘前",
    "midday": "午盘",
    "intraday": "盘中",
    "close": "收盘后",
}
# 当天时段的展示先后顺序（用于挑「最新一次」）。越靠后越新。
_SLOT_ORDER = {"preopen": 0, "midday": 1, "intraday": 2, "close": 3}


def _current_slot(now: _dt.datetime | None = None) -> str:
    """按当前时间自动判定荐股时段。

    - <11:30            → 盘前 (preopen)
    - 11:30–13:00       → 午盘收盘后 (midday)   ← 第一次荐股
    - 13:00–15:00       → 盘中 (intraday)
    - ≥15:00            → 收盘后 (close)        ← 第二次荐股
    """
    now = now or _dt.datetime.now()
    hm = now.hour * 60 + now.minute
    if hm < 11 * 60 + 30:
        return "preopen"
    if hm < 13 * 60:
        return "midday"
    if hm < 15 * 60:
        return "intraday"
    return "close"


def _trade_date(now: _dt.datetime | None = None) -> _dt.date:
    """荐股归属的交易日：周末顺延到下周一；工作日即当天。"""
    now = now or _dt.datetime.now()
    day = now.date()
    while day.weekday() >= 5:   # 5=Sat, 6=Sun
        day += _dt.timedelta(days=1)
    return day


def _slot_key(now: _dt.datetime | None = None, strategy: str = _DEFAULT_STRATEGY) -> str:
    """当前应写入/读取的缓存键。

    - momentum: ``YYYY-MM-DD_slot``（不带策略后缀，兼容历史缓存文件）
    - 其它策略: ``YYYY-MM-DD_slot_<strategy>``
    """
    now = now or _dt.datetime.now()
    base = f"{_trade_date(now).isoformat()}_{_current_slot(now)}"
    strategy = _norm_strategy(strategy)
    return base if strategy == _DEFAULT_STRATEGY else f"{base}_{strategy}"


def _today_key() -> str:
    """兼容旧调用点：返回当前时段键。"""
    return _slot_key()


def _cache_path(key: str) -> Path:
    return _CACHE_DIR / f"{key}.json"


def _parse_key(stem: str) -> tuple[str, str, str]:
    """解析缓存文件名 → ``(date, slot, strategy)``。

    支持三种形态：
      ``2026-06-11``            → (date, close, momentum)  # 旧无时段文件
      ``2026-06-11_close``      → (date, close, momentum)
      ``2026-06-11_close_ultra``→ (date, close, ultra)
    """
    parts = stem.split("_")
    # 末段是策略名？
    strategy = _DEFAULT_STRATEGY
    if len(parts) >= 3 and parts[-1] in _STRATEGIES and parts[-1] != _DEFAULT_STRATEGY:
        strategy = parts[-1]
        parts = parts[:-1]
    if len(parts) >= 2 and parts[-1] in _SLOT_ORDER:
        return "_".join(parts[:-1]), parts[-1], strategy
    return stem, "close", strategy


def _load_latest_for_date(date_str: str, strategy: str = _DEFAULT_STRATEGY) -> dict | None:
    """返回指定日期当天最新一份缓存荐股(按 generated_at 取最新 slot)。

    今日/历史均可;供 quant 流水线等外部模块按日期取 AI 选股(只读缓存,不触发重算)。
    """
    if not _CACHE_DIR.exists():
        return None
    strategy = _norm_strategy(strategy)
    candidates = list(_CACHE_DIR.glob(f"{date_str}_*.json"))
    if strategy == _DEFAULT_STRATEGY:
        legacy = _CACHE_DIR / f"{date_str}.json"
        if legacy.exists():
            candidates.append(legacy)
    best: tuple = ()
    best_payload: dict | None = None
    for f in candidates:
        _, slot, strat = _parse_key(f.stem)
        if strat != strategy:
            continue
        if strategy == "ultra" and slot != "preopen":
            continue
        try:
            payload = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        key = (payload.get("generated_at") or "", _SLOT_ORDER.get(slot, -1), f.stat().st_mtime)
        if not best or key > best:
            best = key
            best_payload = payload
    return best_payload


def _latest_today(strategy: str = _DEFAULT_STRATEGY) -> dict | None:
    """加载今天**最新一份**的荐股（首页/daily 用），限定指定策略。

    「最新」= 生成时间(generated_at)最近的一份。早先按 slot 时段排序，但周末/节假日
    顺延会让上一交易日的「盘中」文件与本次「盘前」文件落到同一 trade_date 上、且 slot
    rank 更高，导致旧文件压过刚生成的新文件。改以 generated_at 为准、slot 时段为兜底，
    保证刷新后页面立刻拿到最新结果。
    """
    return _load_latest_for_date(_trade_date().isoformat(), strategy)


# 旧名保留为别名，调用点无需大改
def _load_today() -> dict | None:
    return _latest_today()


def _save(data: dict, key: str | None = None, strategy: str = _DEFAULT_STRATEGY):
    key = key or _slot_key(strategy=strategy)
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _cache_path(key).write_text(
            json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8"
        )
    except Exception as e:
        logger.warning(f"ai_picks cache save failed: {e}")


def _list_history(strategy: str | None = None) -> list[dict]:
    """返回缓存时段列表，按日期+时段倒序，附基础元数据。

    ``strategy`` 给定时只返回该策略的记录；为 None 时返回全部(含策略标记)。
    """
    if not _CACHE_DIR.exists():
        return []
    want = _norm_strategy(strategy) if strategy else None
    files = sorted(
        _CACHE_DIR.glob("*.json"),
        key=lambda f: (_parse_key(f.stem)[0], _SLOT_ORDER.get(_parse_key(f.stem)[1], 0)),
        reverse=True,
    )[:120]
    result = []
    for f in files:
        date, slot, strat = _parse_key(f.stem)
        if want and strat != want:
            continue
        # ultra 只认 preopen(9:25 留存)；close/intraday 等时段的 ultra 缓存是用盘中/收盘
        # 涨幅扫的错误结果，历史列表也不展示。
        if want == "ultra" and slot != "preopen":
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            result.append({
                "key": f.stem,
                "date": date,
                "slot": slot,
                "slot_label": _SLOT_CN.get(slot, slot),
                "strategy": strat,
                "strategy_label": _STRATEGIES.get(strat, strat),
                "generated_at": data.get("generated_at", ""),
                "pick_count": len(data.get("picks", [])),
                "no_buy_point": data.get("no_buy_point", False),
                "market_summary": data.get("market_summary", ""),
            })
        except Exception:
            continue
    return result


# ── Candidate collection — momentum buy/sell points (no strategy screener) ──────

# 全市场扫描：不再限制扫描池大小，对快照里**所有**已缓存 K 线的票算动能。
# K 线由后台 market_kline_warmer 预热灌库，扫描只读缓存（不现拉），所以并发可拉高。
# **不再对买点候选数设硬上限**：全部买点票都交给 AI，靠 map-reduce 分批并发跑 +
# 汇总，规避单次 prompt token / 超时限制（见 ``_call_ai``）。
_FALLBACK_TOP = 10      # if nothing is at a clean buy point, hand over this many best-scored
# **不再对 AI 产出（展示）只数设上限**：用户要求荐股不设 30 只限制，AI 选出多少全部展示。
_MAX_AI_CANDIDATES = 400  # 交给 AI 的候选安全上限——极端日买点暴多时防 token/成本爆，常态不触发
_MOMO_DAYS = 180        # K-line history for momentum scoring
_MOMO_CONCURRENCY = 24  # 只读 DB，可高并发；I/O 轻、无网络
_MIN_TURNOVER_YI = 0.3  # 最低成交额(亿)过滤——剔除几乎不成交的僵尸股，留流动性
_RECENT_ENTRY_DAYS = 2  # 「近3天首次买入」窗口：买入信号穿越发生在今天/昨天/前天(bars_ago≤2,共3个交易日)才算新买点

# ── Map-reduce 分批跑 AI ─────────────────────────────────────────────────────────
# 全量买点票（可能上百只）一次性塞进单条 prompt 会超 token / 超时，所以按 batch
# 切片，每片并发调一次 AI（map），各片独立产 picks，最后汇总合并（reduce）。
_AI_BATCH_SIZE = 10     # 每批喂给 AI 的候选数（25 太大：思考型模型关不掉思考，20+只的大 JSON 300s 跑不完；改小批+并发补吞吐）
_AI_BATCH_CONCURRENCY = 4  # 并发批次数；太高会触发 LLM 限流/过载(529)

# ── 超短量价策略 (ultra) ─────────────────────────────────────────────────────
# 盘前集合竞价 09:20–09:25 选股、每 30s 滚动更新；**纯规则化、不走 AI**（AI 既慢又贵，
# 不适合 30s 高频刷新）。选股条件（须全部满足）：
#   1. 创业板(300/301) 或 科创板(688/689)
#   2. 5 日均量「首次」上穿 60 日均量（昨日尚未上穿、最新一根上穿——量能突破）
#   3. 今日涨幅 ≥ 3%（集合竞价/实时）
#   4. 近 10 个交易日累计涨幅 ≤ 20%（未过热、留出空间）
# 量能上穿与近 10 日涨幅来自**已收盘的日 K 缓存**（窗口内固定不变）；每 30s 变化的是
# 集合竞价的今日涨幅（实时拉取），故扫描分两段：先用缓存做历史筛，再实时校验今日涨幅。
_ULTRA_TODAY_GAIN_MIN = 3.0      # 今日涨幅下限(%)
_ULTRA_RECENT10_MAX = 20.0       # 近 10 日累计涨幅上限(%)
_ULTRA_VOL_SHORT = 5             # 短均量窗口
_ULTRA_VOL_LONG = 60            # 长均量窗口
_ULTRA_BOARDS = ("300", "301", "688", "689")  # 创业板 / 科创板代码前缀
_ULTRA_STOP_PCT = 5.0            # 超短止损幅度
_ULTRA_TARGET_PCT = 10.0         # 超短目标涨幅
# 盘前竞价扫描窗口与节奏（后台 ultra_scalp_scanner 用）
_ULTRA_WIN_START = 9 * 60 + 20   # 09:20
_ULTRA_WIN_END = 9 * 60 + 25     # 09:25
_ULTRA_SCAN_INTERVAL = 30        # 窗口内每 30 秒重扫一次


def _in_ultra_window(now: _dt.datetime | None = None) -> bool:
    """是否处于交易日盘前竞价窗口(9:20–9:25)——只有窗口内才做实时扫描。"""
    now = now or _dt.datetime.now()
    hm = now.hour * 60 + now.minute
    return now.weekday() < 5 and _ULTRA_WIN_START <= hm <= _ULTRA_WIN_END

# ── 试盘线策略 (probe) ───────────────────────────────────────────────────────
# 「试盘」= 大资金拉升前的战前侦察：用一小部分资金突然放量拉抬，制造长上影、低位
# 突破前期高点的盘口，借机测试上方抛压与跟风盘。识别**近一个月内**形成试盘线的个股，
# 并判定当前价位相对试盘线的多空（线上看多、线下看空）。纯规则化、不走 AI。
# 试盘日须全部满足（doc 原文筛选条件）：
#   1. 非 ST、非北交所(4/8/920 开头)
#   2. 试盘日收盘价 < 80
#   3. 试盘日涨幅 0 < x ≤ 9.8%（当日未涨停）
#   4. 前一日未涨停
#   5. 试盘日成交量 ≥ 前一日 3 倍
#   6. 长上影线：上影 ≥ 实体 1 倍 且 ≥ 当日(高-低) 的 1/3
#   7. 低位突破前期高点：当日最高价创近 N 日新高，且此前未大涨（仍在低位）
_PROBE_LOOKBACK_DAYS = 22       # 「近一个月」：试盘日须落在最近 22 根 K 线内
_PROBE_PRIOR_HIGH_WIN = 20      # 「前期高点」回看窗口：突破近 20 日最高价（放宽：原 30）
_PROBE_VOL_MULT = 2.5           # 量能倍数：当日量 ≥ 前一日 2.5 倍（放宽：原 3.0，多招回）
_PROBE_PRICE_MAX = 80.0         # 股价上限
_PROBE_GAIN_MIN = 0.0           # 当日涨幅下限（须 > 0）
_PROBE_GAIN_MAX = 9.8           # 当日涨幅上限（未涨停）
_PROBE_UPPER_BODY_MULT = 0.7    # 上影线 ≥ 实体的倍数（放宽：原 1.0）
_PROBE_UPPER_RANGE_FRAC = 0.28  # 上影线 ≥ 当日(高-低) 的比例（放宽：原 0.33）
_PROBE_RUNUP_WIN = 20           # 「低位」判定：试盘日前累计涨幅回看窗口
_PROBE_RUNUP_MAX = 45.0         # 试盘日前近 20 日累计涨幅上限（放宽：原 35）
# 止损分级（doc 原文）：跌破试盘线下方 3 个点=黄牌警告，5 个点=红牌罚下(无条件离场)
_PROBE_WARN_PCT = 3.0           # 黄牌：试盘线下方 3% 警告
_PROBE_STOP_PCT = 5.0           # 红牌：试盘线下方 5% 止损
_PROBE_TARGET_PCT = 15.0        # 目标涨幅
_PROBE_BOARDS_20 = ("300", "301", "688", "689")  # 涨停 20% 的板块前缀
# 试盘后 3-7 日的健康确认（doc 原文）：缩量回踩——量能萎缩至试盘日 30%-50% 且不破试盘最低点
_PROBE_POST_WIN = 7             # 试盘日后观察窗口（个交易日）
_PROBE_PULLBACK_VOL_MAX = 0.5   # 回踩日量能 ≤ 试盘日 50%（缩量到位）
_PROBE_GIVEUP_VOL = 0.8         # 试盘失败判定：放量(≥试盘日 80%)下跌且破试盘最低点=主力放弃
# 大盘跳水日排除：试盘日若沪深300当日跌幅 ≤ 此阈值，长上影多为大盘拖累而非主力试盘，剔除
_PROBE_INDEX_CRASH = -1.2       # 沪深300 当日涨跌幅(%) ≤ -1.2 视为「大盘跳水日」
# 入场机会已过排除：试盘日收盘 → 今日现价已涨超此幅度，则追高风险大，不再推荐
_PROBE_MAX_RISE_SINCE = 18.0    # 试盘线至今涨幅上限(%)

# ── 大跌抄底策略 (dip) ───────────────────────────────────────────────────────
# 「大跌抄底」= 超跌企稳博反弹：近10个交易日从阶段高点回撤≥20%，且最近1-3日出现
# 缩量止跌企稳信号(抛压衰竭)。纯规则化、不走 AI。硬排除仍在放量下跌的「接飞刀」。
_DIP_MIN_BARS = 30             # 最少K线数（保证5日均量/10日低点计算稳定）
_DIP_LOOKBACK_DAYS = 10        # 超跌回看窗口：近10个交易日
_DIP_DRAWDOWN_MIN = 20.0       # 大跌定义：最新收盘距近10日最高价回撤 ≥ 20%
_DIP_DRAWDOWN_MAX = 45.0       # 回撤上限：跌超45%多为基本面恶化(暴雷/退市边缘)，弹性差，剔除
_DIP_STAB_WINDOW = 3           # 企稳信号观察窗口：最近3根K线内出现止跌形态
_DIP_SHRINK_VS_MA5 = 0.75      # 缩量：最新一日量 ≤ 5日均量×0.75（硬条件）
_DIP_SHRINK_VS_PREV = 1.0      # 缩量：最新一日量 ≤ 昨日量（未再放量），与上条须同时满足
_DIP_HAMMER_BODY_MULT = 1.5    # 长下影：下影 ≥ 实体×1.5
_DIP_HAMMER_RANGE_FRAC = 0.40  # 长下影：下影 ≥ 当日振幅(高-低)×0.40
_DIP_NARROW_DAYS = 2           # 跌幅收窄：连续2日跌幅绝对值逐日递减
_DIP_FLAT_PCT = -1.0           # 收平止跌：当日涨幅 ≥ -1% 视为收平
_DIP_FLOOD_VOL_MULT = 1.2      # 接飞刀：量 > 5日均量×1.2 且收阴创新低 → 放量下杀，剔除
_DIP_CRASH_DAY_PCT = -5.0      # 连续暴跌：单日涨幅 ≤ -5% 记为暴跌
_DIP_CRASH_STREAK = 2          # 接飞刀：最近2日连续暴跌 → 剔除
_DIP_NEWLOW_LOOKBACK = 10      # 创新低：收盘 ≤ 近10日(不含今日)最低收盘 → 仍未止跌
_DIP_PRICE_MIN = 3.0           # 股价下限（低价仙股/面值退市风险）
_DIP_MCAP_MIN_YI = 20.0        # 总市值下限(亿)：太小的票超跌无承接
_DIP_MAX_REBOUND = 8.0         # 现价距10日最低收盘已反弹超8% = 反弹已启动、追高风险，剔除
_DIP_TRIGGER_WIN = 3           # 入场触发价 = 近3日最高收盘（收盘站上=反弹启动确认）
_DIP_STOP_ANCHOR_WIN = 5       # 止损锚 = 近5日最低价
_DIP_STOP_PCT_MAX = 8.0        # 最大止损距离：止损价不低于 买入价×(1-8%)
_DIP_WARN_PCT = 4.0            # 黄牌：买入价下方 4% 警告
_DIP_TARGET_PCT = 10.0         # 目标涨幅：博超跌反弹 10%

# ── 低吸埋伏策略 (ambush) ────────────────────────────────────────────────────
# 思路：近期横盘蓄势（或已把之前的涨幅基本回吐）+ 近3个月有大阳基因（单日涨幅≥8%，
# 主力启动手法，洗盘后常有下一根），埋伏在启动前低吸，等再度放量上攻。**纯规则化、
# 不走 AI**（与 ultra/probe/dip 同口径：形态规则明确，AI 又慢又贵）。**不剔老登股**
# （横盘蓄势的低吸标的以传统行业为主，老登恰是主战场）。
_AMB_MIN_BARS = 125            # 最少K线数：半年过滤窗口120根 + 前收/均量计算余量
_AMB_SURGE_WIN = 60            # 大阳基因窗口：近3个月(约60个交易日)
_AMB_SURGE_PCT = 8.0           # 大阳基因阈值：单日涨幅≥8%即算（不要求涨停，20cm 板涨停门槛过高）
_AMB_SURGE_MIN = 3             # 大阳基因门槛：近3个月内出现 ≥3 次单日涨幅≥8%的大阳（主力惯用手法）
_AMB_FLAT_WIN = 10             # 横盘判定窗口：近10个交易日
_AMB_FLAT_RANGE_MAX = 10.0     # 横盘：10日内最高价与最低价的箱体振幅 ≤10%（最高最低差，含影线）
_AMB_FLAT_NET_MAX = 5.0        # 横盘：10日首尾净涨跌绝对值 ≤ 5%（原地踏步）
_AMB_RALLY_MIN = 15.0          # 回吐判定前提：30日内曾有高点较窗口起点涨≥15%（确实涨过）
_AMB_GIVEBACK_MIN = 0.80       # 回吐到位：自高点回落吃掉整段涨幅的 ≥80%
_AMB_GIVEBACK_TOL = 1.10       # 回吐到位：现价 ≤ 窗口起点收盘×1.10（基本跌回起点）
_AMB_PRICE_MIN = 3.0           # 股价下限（低价仙股/面值退市风险）
_AMB_MCAP_MIN_YI = 20.0        # 总市值下限(亿)：太小的票主力难有拉升意愿
_AMB_TODAY_GAIN_MAX = 6.0      # 今日涨幅上限：已启动(≥6%)/今日涨停的不再埋伏（追高）
_AMB_VOL_SHRINK_MAX = 1.0      # 缩量参考：最新量 ≤ 5日均量（洗盘蓄势安静，软条件加分）
_AMB_VOL_EXPAND_REJ = 1.8      # 放量异动剔除：最新量 > 5日均量×1.8（可能已在启动/出货）
_AMB_BOX_READY = 0.35          # 现价处10日箱体下沿35%以内 = 低吸点已到
_AMB_BOX_NEAR = 0.60           # 箱体位置 ≤60% = 临近买点，更高 = 等待回踩
_AMB_1Y_WIN = 200              # 「一年」位置窗口：K线预热最多灌200根(一年约243交易日)，取可得全部
_AMB_LOW52_MAX_RISE = 50.0     # 位置过滤：现价距一年内最低收盘的涨幅 ≤ 50%（仍在低位区）
_AMB_HALFY_WIN = 120           # 「半年」主升/高点窗口：约120个交易日
_AMB_MAINRISE_MAX = 100.0      # 主升过滤：近半年内自低点到高点最大涨幅 < 100%（没走过翻倍主升）
_AMB_HALFY_HIGH_MULT = 2.0     # 半年高点过滤：半年内最高价不得超过现价的2倍（距高点回撤≤50%，跌太深的不接）
_AMB_WARN_PCT = 3.0            # 黄牌：买入价下方 3% 警告
_AMB_STOP_PCT_MAX = 8.0        # 最大止损距离：止损价不低于 买入价×(1-8%)
_AMB_STOP_BOX_MARGIN = 0.98    # 止损锚 = 10日箱体下沿×0.98（收盘跌破箱体=洗盘失败）
_AMB_TARGET_PCT_MAIN = 10.0    # 目标涨幅：主板10cm 博一根涨停
_AMB_TARGET_PCT_20 = 15.0      # 目标涨幅：创业/科创20cm 弹性大目标放宽


def _mcap_to_yi(v) -> float | None:
    """Normalise snapshot market_cap (元) to 亿. Values already in 亿 pass through."""
    f = _safe_float(v)
    if f is None or f <= 0:
        return None
    return round(f / 1e8, 1) if f > 1e6 else round(f, 1)


def _load_bars_for_momentum(code: str) -> list[dict]:
    """Daily OHLCV via the shared loader chain (DB kline → parquet → efinance)."""
    try:
        from quantforge.api.routes.stock_analysis import _load_bars
        return _load_bars(code, _MOMO_DAYS)
    except Exception as e:
        logger.debug(f"ai_picks: bars load failed for {code}: {e}")
        return []


def _load_bars_cache_only(code: str) -> list[dict]:
    """全市场扫描专用：**只读本地 stock_kline 缓存，绝不触发网络拉取**。

    全市场 5000 只若逐只现拉会很慢且触发限流；K 线由后台 ``market_kline_warmer``
    预热灌库，这里命中多少扫多少。未预热的票返回空、被扫描跳过。
    """
    try:
        from quantforge.data.storage import db_cache as _db
        bars = _db.kline_load(str(code).strip().upper(), "day", _MOMO_DAYS)
        # 补 change_pct（表里可能为 0/缺），动能模型只用 OHLCV，这里直接返回即可
        return bars or []
    except Exception as e:
        logger.debug(f"ai_picks: cache-only bars load failed for {code}: {e}")
        return []


# 大盘基准代码：四维动能里「维度3·与大盘比较」的相对强弱参照（与 predictions 基准同源）
_BENCHMARK_CODE = "SH000300"


def _load_benchmark_bars() -> list[dict]:
    """加载沪深300 日 K（缓存优先，过期则补拉），作为四维动能维度3 的**大盘**基准。

    个股若能映射到所属行业板块，维度3 优先用「行业板块指数」(见 ``_build_sector_benchmarks``)；
    映射不到才退回这条大盘基准。一次加载、全市场复用；取不到返回空、维度3 优雅降级。
    """
    try:
        from quantforge.data.storage import db_cache as _db
        bars = _db.kline_load(_BENCHMARK_CODE, "day", _MOMO_DAYS)
        if not bars or bars[-1].get("date", "") < _dt.date.today().isoformat():
            try:
                from quantforge.api.routes.market import _kline_fetch
                fetched = _kline_fetch(_BENCHMARK_CODE, "day", max(_MOMO_DAYS, 320))
                if fetched:
                    _db.kline_upsert(_BENCHMARK_CODE, "day", fetched)
                    bars = _db.kline_load(_BENCHMARK_CODE, "day", _MOMO_DAYS)
            except Exception:
                pass
        return bars or []
    except Exception as e:
        logger.debug(f"ai_picks: benchmark bars load failed: {e}")
        return []


# ── 行业板块基准：把个股的「维度3·与大盘比较」升级为「与所属板块比较」 ────────────────
# 板块没有现成指数日 K（快照只有当日涨跌幅）。但 sector_constituents 表(行业 kind，由
# sector_summary_warmer 落库)给了每个行业的成分股名单；个股日 K 已被 market_kline_warmer
# 灌进缓存。于是用「成分股等权日收益」合成一条行业指数日 K（base 100），作为该行业全部
# 个股的相对强弱基准。整套映射按交易日缓存，一天两次荐股复用同一份。
_SECTOR_MIN_CONSTITUENTS = 8    # 成分股可评分数不足此值的行业不建指数（样本太小不稳）
_SECTOR_CAP_CONSTITUENTS = 120  # 每行业最多取多少成分股建指数（控成本；新浪行业平均~58只，多数全覆盖）
_SECTOR_BENCH_CACHE: dict[str, tuple] = {}   # {trade_date: (code_to_sector, sector_bars)}


def _equal_weight_index(closes_by_code: dict[str, dict[str, float]]) -> list[dict]:
    """把多只成分股的 {date: close} 合成等权指数日 K（base 100）。

    各成分股按自身首个有效收盘归一（消除价格量纲差异），再按日横向求均值（停牌/
    晚上市的成分股在其上市前不计入当日均值）。返回升序 ``[{date, close}]``。
    """
    import pandas as pd
    if len(closes_by_code) < _SECTOR_MIN_CONSTITUENTS:
        return []
    df = pd.DataFrame({c: pd.Series(s) for c, s in closes_by_code.items()}).sort_index()
    df = df.ffill()
    first = df.bfill().iloc[0]              # 每列首个有效值（已 ffill，bfill 取首个）
    norm = df.divide(first, axis=1)
    level = norm.mean(axis=1, skipna=True) * 100.0
    return [{"date": str(d), "close": round(float(v), 4)}
            for d, v in level.items() if pd.notna(v)]


def _industry_boards_with_kind() -> tuple[list[dict], str]:
    """行业板块快照 + 对应成分/落库 kind：同花顺行业(ths_industry)优先，
    空回退旧新浪行业(industry)。全站同花顺口径(2026-11-23)。"""
    from quantforge.data.storage import db_cache as _db
    boards = _db.get_sector_boards("ths_industry")
    if boards:
        return boards, "ths_industry"
    return (_db.get_sector_boards("industry") or []), "industry"


def _build_sector_benchmarks() -> tuple[dict[str, str], dict[str, list[dict]]]:
    """构建 ``(code→行业名, 行业名→行业指数日K)``，按交易日缓存、一天复用。

    数据来源：``sector_constituents`` 表(行业 kind=同花顺行业优先)给成分股名单，
    个股日 K 走只读缓存。任一环节缺失则该行业不建指数、其个股回退到大盘基准。
    """
    day = _trade_date().isoformat()
    cached = _SECTOR_BENCH_CACHE.get(day)
    if cached is not None:
        return cached

    from quantforge.data.storage import db_cache as _db
    boards, db_kind = _industry_boards_with_kind()
    code_to_sector: dict[str, str] = {}
    sector_bars: dict[str, list[dict]] = {}

    for b in boards:
        name = (b.get("name") or "").strip()
        if not name:
            continue
        cons = _db.get_sector_constituents(db_kind, name) or []
        # 表里按当日涨跌幅排序；建指数前改按代码排序去除「取头部=取今日领涨」的偏置，
        # 否则等权指数会被当天涨得多的成分股拉高、虚增板块强度。
        cons = sorted(cons, key=lambda s: (s.get("code") or ""))
        closes_by_code: dict[str, dict[str, float]] = {}
        for s in cons[:_SECTOR_CAP_CONSTITUENTS]:
            code = (s.get("code") or "").strip()
            if not code:
                continue
            code_to_sector.setdefault(code.zfill(6), name)   # 先登记归属（即便没缓存）
            bars = _load_bars_cache_only(code)
            if not bars or len(bars) < 30:
                continue
            cm = {str(x["date"]): _safe_float(x.get("close"))
                  for x in bars if x.get("date") and _safe_float(x.get("close"))}
            if cm:
                closes_by_code[code] = cm
        idx = _equal_weight_index(closes_by_code)
        if idx:
            sector_bars[name] = idx

    result = (code_to_sector, sector_bars)
    _SECTOR_BENCH_CACHE.clear()           # 只保留当日一份，防跨日累积
    _SECTOR_BENCH_CACHE[day] = result
    logger.info(
        f"ai_picks: 行业基准构建完成 —— {len(boards)} 个行业, "
        f"{len(sector_bars)} 个建成指数, 覆盖 {len(code_to_sector)} 只个股映射"
    )
    return result


# ── 行业 / 概念分类映射：供前端按行业或概念筛选已生成的推荐 ─────────────────────────
# 一只股票通常属一个行业、多个同花顺概念。映射来自 sector_constituents 表
# (industry kind 给行业、concept kind 给概念，均由后台 warmer 落库)。按交易日缓存、
# 一天复用；首次构建会遍历全部行业+概念板块的成分股，之后命中缓存即返回。
_CLASSIFY_CACHE: dict[str, dict[str, dict]] = {}


def _build_code_classification() -> dict[str, dict]:
    """``code(zfill6) → {"industry","sw_industry","concepts":[...]}``，按交易日缓存。

    ``industry`` = 同花顺行业(全站统一口径,旧新浪行业作回退)；
    ``sw_industry`` = 申万一级行业(动能买点页筛选用)；
    ``concepts`` = 同花顺概念成分。三者均由后台 warmer 落库，缺失则该字段留空。
    """
    day = _trade_date().isoformat()
    cached = _CLASSIFY_CACHE.get(day)
    if cached is not None:
        return cached

    from quantforge.data.storage import db_cache as _db
    out: dict[str, dict] = {}

    def _rec(code: str) -> dict:
        return out.setdefault(code, {"industry": None, "sw_industry": None, "concepts": []})

    try:
        ind_boards, ind_kind = _industry_boards_with_kind()
        for b in ind_boards:
            name = (b.get("name") or "").strip()
            if not name:
                continue
            for s in (_db.get_sector_constituents(ind_kind, name) or []):
                code = (s.get("code") or "").strip().zfill(6)
                if code:
                    _rec(code)["industry"] = name
        # 申万一级行业（只读 DB，sw_industry_warmer 落库；不触网）
        try:
            from quantforge.data.feed import sw_industry as _sw
            for code, sw_name in (_sw.get_sw_industry_map() or {}).items():
                if code and sw_name:
                    _rec(code)["sw_industry"] = sw_name
        except Exception as e:
            logger.debug(f"ai_picks: 申万分类合并失败: {e}")
        for b in (_db.get_sector_boards("concept") or []):
            name = (b.get("name") or "").strip()
            if not name:
                continue
            for s in (_db.get_sector_constituents("concept", name) or []):
                code = (s.get("code") or "").strip().zfill(6)
                if not code:
                    continue
                rec = _rec(code)
                if name not in rec["concepts"]:
                    rec["concepts"].append(name)
    except Exception as e:
        logger.warning(f"ai_picks: classification build failed: {e}")

    _CLASSIFY_CACHE.clear()
    _CLASSIFY_CACHE[day] = out
    logger.info(f"ai_picks: 行业/概念分类映射构建完成 —— 覆盖 {len(out)} 只个股")
    return out


def _concept_logic_fallback(name: str, industry: str, key_concepts: list,
                            titles: list | None = None) -> str:
    """无 AI 点评时的「概念逻辑」兜底：据(研报标题)+行业+最相关概念做 3 句稳健概括。

    用于两类拿不到 AI 概念逻辑的票：
      · 规则回补股(``_synth_pick``)——AI 整批未覆盖、按规则补入的买点，可带 ``titles``(研报标题)；
      · 读时兜底(``_apply_classification``)——AI 偶发漏给/历史缓存未生成的票，只有行业与概念。

    句①主营与赛道(行业+最相关概念)；句②驱动/催化(优先首篇研报标题，无则行业景气+概念题材)；
    句③地位/差异化(次篇研报标题或概念卡位)。素材缺失退化为「行业与概念稳健概括」(用户口径)，
    绝不虚构业务或数据；行业与概念均缺时返回空串(前端 ``v-if`` 不渲染)。
    """
    industry = (industry or "").strip()
    kcs = [c for c in (key_concepts or []) if c][:2]
    ts = [t.split("（")[0].strip() for t in (titles or []) if t]
    if not industry and not kcs:
        return ""
    # ① 主营与赛道
    if industry and kcs:
        s1 = f"①{name}属{industry}，涉及「{'、'.join(kcs)}」等概念。"
    elif industry:
        s1 = f"①{name}属{industry}。"
    else:
        s1 = f"①{name}涉及「{'、'.join(kcs)}」等概念。"
    # ② 驱动/催化
    if ts:
        s2 = f"②近期研报关注：{ts[0]}。"
    elif industry:
        s2 = f"②{industry}景气向上，叠加相关概念题材构成主要催化。"
    else:
        s2 = "②相关概念题材催化是主要驱动。"
    # ③ 地位/差异化
    if len(ts) >= 2:
        s3 = f"③另有研报指出：{ts[1]}。"
    elif kcs:
        s3 = f"③在「{kcs[0]}」概念中具备一定业务卡位。"
    elif industry:
        s3 = f"③在{industry}内具一定行业地位。"
    else:
        s3 = "③具一定题材卡位。"
    return s1 + "\n" + s2 + "\n" + s3


def _normalize_concept_logic(text: str) -> str:
    """把 concept_logic 规范化为恰好3行(换行分开),前端 ``white-space: pre-line`` 分行展示。

    AI 产出的概念逻辑常是连续一段(「①…②…③…」或「…。……。……。」),用户要求3句话
    用回车分开。优先按 ①②③ 中文序号拆,其次按句末标点拆,取前3段用 ``\\n`` 连接;
    已含换行且≥2行视为已规范、原样返回。空串返回空串。
    """
    if not text:
        return ""
    import re
    s = str(text).strip()
    if "\n" in s:
        lines = [l.strip() for l in s.splitlines() if l.strip()]
        if len(lines) >= 2:
            return "\n".join(lines[:3])
    parts = re.split(r"[①②③④⑤]", s)
    parts = [p.strip() for p in parts if p.strip()]
    if len(parts) >= 2:
        return "\n".join(parts[:3])
    parts = re.split(r"([。!？])", s)
    merged: list[str] = []
    for i in range(0, len(parts) - 1, 2):
        seg = (parts[i] + (parts[i + 1] if i + 1 < len(parts) else "")).strip()
        if seg:
            merged.append(seg)
    if len(merged) >= 2:
        return "\n".join(merged[:3])
    return s


def _apply_classification(payload: dict | None, cls: dict[str, dict]) -> dict | None:
    """给 payload.picks 逐只补 ``industry`` / ``concepts`` / ``key_concepts`` 字段。

    行业优先沿用已有 ``sector``（动能策略附的权威行业归属），缺失才用映射补；
    概念恒取自映射。``key_concepts`` 为 AI 选的「最相关 1-2 个概念」——须落在权威
    概念名单内方可保留(防 AI 自创概念名)，缺失/无效则回退取权威概念前两个。原地修改并返回。
    """
    if not payload or not isinstance(payload, dict):
        return payload
    for p in (payload.get("picks") or []):
        code = (p.get("code") or "").strip().zfill(6)
        info = cls.get(code) or {}
        if not p.get("sector") and info.get("industry"):
            p["sector"] = info["industry"]
        p["industry"] = p.get("sector") or info.get("industry") or ""
        p["sw_industry"] = info.get("sw_industry") or ""
        concepts = info.get("concepts") or []
        p["concepts"] = concepts
        # 题材分组标签（大消费/AI应用…）：按行业+概念关键词匹配，供前端「题材」筛选行
        p["themes"] = _match_themes(p["industry"], p["sw_industry"], concepts)
        # key_concepts：该股有权威概念名单时，仅保留落在名单内的 AI 选择(防 AI 自创概念名)，
        # 无有效则回退权威概念前两个；该股无名单(概念板块未预热/未覆盖)时**保留 AI 选择**(取前2)，
        # 而非清空——否则同花顺概念源被限频、概念库为空时会把 AI 选好的概念标签全擦掉，
        # 直接违背「标注概念、选最相关 1-2 个」。AI 在 prompt 里已被要求从候选所附概念里挑。
        ai_kc = p.get("key_concepts") if isinstance(p.get("key_concepts"), list) else []
        if concepts:
            valid_kc = [c for c in ai_kc if c in concepts][:2]
            p["key_concepts"] = valid_kc or concepts[:2]
        else:
            p["key_concepts"] = [c for c in ai_kc if c][:2]
        # concept_logic 兜底(仅动能/AI 策略)：AI 偶发漏给、或历史缓存未生成时，按行业+
        # 最相关概念做 3 句稳健概括(用户口径「无研报就行业与概念稳健概括」)，保证「所有
        # 股票」都有概念逻辑。读时无研报标题，故仅用行业+概念(规则回补股在生成时另带标题)。
        if payload.get("strategy") == "momentum" and not p.get("concept_logic"):
            p["concept_logic"] = _concept_logic_fallback(
                p.get("name", ""), p.get("industry", ""), p.get("key_concepts") or [])
        # 概念逻辑规范化为恰好3行(换行分开),前端 white-space:pre-line 分行展示
        if payload.get("strategy") == "momentum" and p.get("concept_logic"):
            p["concept_logic"] = _normalize_concept_logic(p["concept_logic"])
    return payload


# ── 题材分组（「大消费」「AI应用」等题材级筛选维度）─────────────────────────────
# 「大消费」「AI应用」是题材级分组，申万/新浪行业分类里没有同名板块，故用
# 行业名(sw_industry 优先，全市场覆盖)+概念名关键词映射打标：任一关键词子串命中即归入。
# 宽口径宁多勿漏（筛选是软需求）；概念库(同花顺)被反爬为空时仅靠行业名，仍可筛。
_THEME_DEFS: dict[str, tuple[str, ...]] = {
    "大消费": (
        # 食品饮料
        "食品", "饮料", "白酒", "啤酒", "葡萄酒", "乳业", "乳品", "调味", "预制菜", "零食", "粮油", "茶",
        # 农林牧渔
        "农林牧渔", "农业", "种植", "养殖", "渔业", "畜牧", "种业", "饲料", "动保", "农药", "化肥", "林业", "农产品",
        # 家电家居轻工
        "家电", "家居", "家具", "厨卫", "照明", "轻工", "造纸", "包装", "印刷", "文娱用品", "文具",
        # 纺服美妆
        "纺织", "服装", "服饰", "鞋", "珠宝", "美容", "化妆", "医美", "个护", "日化",
        # 商贸社会服务
        "商贸", "零售", "百货", "超市", "电商", "商业", "旅游", "酒店", "餐饮", "景区", "免税", "教育", "体育",
        # 医药(广义大消费)
        "医药", "医疗", "生物制药", "中药", "疫苗", "保健品", "血液制品",
        # 可选消费(汽车)
        "汽车", "摩托车", "电动车",
    ),
    "AI应用": (
        # 行业：计算机/软件/传媒/游戏/信息服务/互联网等应用层
        "计算机", "软件", "信息", "传媒", "游戏", "互联网", "数字", "数据", "文化",
        # 概念/关键词：AI 及其落地场景（算力硬件不归「应用」，不收电子/半导体/通信）
        "人工智能", "AI", "AIGC", "ChatGPT", "智能体", "Agent", "大模型", "云计算", "SaaS", "IT服务",
        "办公", "金融科技", "金融信息", "教育信息", "医疗信息", "车联网", "自动驾驶",
        "智能交通", "物联网", "机器视觉", "语音", "网络安全", "信创",
    ),
}


def _match_themes(industry: str, sw_industry: str, concepts: list | None) -> list[str]:
    """按题材关键词匹配个股所属题材。行业名(industry+sw_industry)与概念名任一命中即归入。"""
    text = f"{(industry or '').strip()} {(sw_industry or '').strip()}"
    cl = [c for c in (concepts or []) if c]
    out: list[str] = []
    for theme, kws in _THEME_DEFS.items():
        if any(k in text for k in kws) or any(any(k in c for k in kws) for c in cl):
            out.append(theme)
    return out


async def _enrich_classification(payload: dict | None) -> dict | None:
    """异步包装：在线程里构建/取分类映射，再原地补到 picks（不阻塞事件循环）。"""
    if not payload or not (payload.get("picks") or []):
        return payload
    cls = await asyncio.to_thread(_build_code_classification)
    return _apply_classification(payload, cls)


# ── 板块剔除：保险 / 银行 / 证券 ─────────────────────────────────────────────────
# 用户要求 AI 荐股剔除保险、银行、证券板块的个股。
#
# 数据现状：快照表无行业列；新浪行业分类把银行/证券/保险全并进一个「金融行业」板块
# （太粗，会误伤信托/期货/多元金融），新浪概念里只有「保险重仓/券商重仓」(被持仓口径
# 而非成分)。故采用「股名关键字 + 显式代码名单」双重剔除，纯本地判定、不依赖网络：
#   · 关键字：名称含「银行/证券/保险」的几乎涵盖全部银行、绝大多数券商及部分险企；
#   · 显式名单：补齐名称里不含关键字的金融龙头（中国平安、东方财富、国泰海通…）。
_EXCLUDE_NAME_KEYWORDS = ("银行", "证券", "保险")

# 名称不含上述关键字、但属保险/证券板块的个股（6位代码）。银行类名称均含「银行」无需补。
_EXCLUDE_CODES: frozenset[str] = frozenset({
    # 保险
    "601318",  # 中国平安
    "601628",  # 中国人寿
    "601601",  # 中国太保
    "601319",  # 中国人保
    "000627",  # 天茂集团（旗下国华人寿）
    # 证券 / 券商
    "601211",  # 国泰海通（原国泰君安）
    "300059",  # 东方财富（互联网券商）
    "601066",  # 中信建投
    "000712",  # 锦龙股份（参控东莞/中山证券）
    "600705",  # 中航产融
    "600864",  # 哈投股份（旗下江海证券）
    "000987",  # 越秀资本（旗下广州期货/证券）
    "600095",  # 湘财股份（湘财证券）
    "600155",  # 华创云信（华创证券）
})


def _excluded_codes() -> frozenset[str]:
    """需按代码剔除的个股集合（保险/证券板块中名称不含关键字者）。"""
    return _EXCLUDE_CODES


# ── 老登股剔除：传统周期 / 地产 / 交运 / 纺服等行业 ─────────────────────────────────
# 用户要求 AI 荐股在第一步过滤即剔除「老登股」——即建筑装饰/环保工程/房地产开发/园区开发/
# 家用轻工/纺织制造/服装家纺/钢铁/非汽车交运/交运设备服务/港口航运/公路铁路运输/公交/
# 机场航运/物流/包装印刷/综合 这些传统周期与公用行业。上列是申万口径行业名；
# 本地映射用同花顺行业板块(sector_constituents 的 ths_industry kind)成分代码并集命中。
# 2026-11-23 全站行业口径统一到同花顺行业,老登名单随之重映射(原新浪行业表作废)。
#
# 注意取舍：同花顺行业把交运拆成 港口航运/公路铁路运输/物流/机场航运 四板块(全剔)；
# 船舶制造无独立板块(归军工装备,而军工不剔),船舶龙头改走显式代码名单。
# 不剔「军工装备」(军工/航空装备非老登)、不剔「汽车整车/零部件」(用户口径为非汽车交运)。
# 纯本地判定、按板块成分代码命中，prod 同样可用。
_LAODENG_THS_BOARDS: tuple[str, ...] = (
    "房地产",       # 房地产开发
    "环保设备",     # 环保工程
    "环境治理",     # 环保工程(运营)
    "家居用品",     # 家用轻工
    "纺织制造",     # 纺织制造
    "服装家纺",     # 服装家纺
    "钢铁",        # 钢铁
    "港口航运",     # 交运(港口/航运)
    "公路铁路运输",  # 交运(公路/铁路)
    "物流",        # 交运(物流)
    "机场航运",     # 交运(机场)
    "包装印刷",     # 包装印刷
    "综合",        # 综合
    "建筑材料",     # 建筑建材(水泥/玻璃/耐火材)
    "建筑装饰",     # 建筑装饰(装修/基建)
)

# 同花顺行业分不进上述板块的船舶 / 中字头基建龙头（6位代码，已逐一核名）。
_LAODENG_EXTRA_CODES: frozenset[str] = frozenset({
    "601668",  # 中国建筑
    "601390",  # 中国中铁
    "601186",  # 中国铁建
    "601800",  # 中国交建
    "601669",  # 中国电建
    "601117",  # 中国化学
    "601868",  # 中国能建
    "600170",  # 上海建工
    "600820",  # 隧道股份
    "002271",  # 东方雨虹
    "000786",  # 北新建材
    "002791",  # 坚朗五金
    "002541",  # 鸿路钢构
    "002081",  # 金螳螂
    "002375",  # 亚厦股份
    "601886",  # 江河集团
    "002047",  # 宝鹰股份
    "600150",  # 中国船舶
    "601989",  # 中国重工
    "600685",  # 中船防务
    "600482",  # 中国动力
})

_LAODENG_CACHE: dict[str, frozenset[str]] = {}   # {trade_date: 代码集合}，一天复用


def _laodeng_codes() -> frozenset[str]:
    """老登股代码集合 = 指定同花顺行业板块成分 ∪ 显式补充名单。按交易日缓存、一天复用。

    ``QF_NO_LAODENG_FILTER=1`` 可整体关闭（返回空集，第一步过滤即不剔老登）。
    """
    if os.environ.get("QF_NO_LAODENG_FILTER") == "1":
        return frozenset()
    from quantforge.data.storage import db_cache as _db

    key = _dt.date.today().isoformat()
    cached = _LAODENG_CACHE.get(key)
    if cached is not None:
        return cached

    codes: set[str] = set(_LAODENG_EXTRA_CODES)
    for board in _LAODENG_THS_BOARDS:
        # 同花顺行业成分优先;板块名未灌上时回退旧新浪行业库(过渡期兜底)
        cons = (_db.get_sector_constituents("ths_industry", board)
                or _db.get_sector_constituents("industry", board) or [])
        for s in cons:
            c = str(s.get("code") or "").strip()
            if c:
                codes.add(c.zfill(6))
    result = frozenset(codes)
    _LAODENG_CACHE[key] = result
    logger.info(
        f"ai_picks: 老登股剔除名单构建 —— {len(result)} 只"
        f"（{len(_LAODENG_THS_BOARDS)} 个同花顺行业 ∪ 补充 {len(_LAODENG_EXTRA_CODES)} 只）"
    )
    return result


# ── 动能买点剔除行业：农林牧渔 / 食品 / 商贸零售 / 旅游酒店 ──────────────────────
# 用户要求「动能买点」板块剔除这些防御/大消费类行业。这些行业动量持续性差、与动能
# 买点（追强势突破、四维共振）的交易逻辑不契合，故在第一步过滤即排除。机制同老登股：
# 取同花顺行业(sector_constituents 的 ths_industry kind)成分股代码并集命中，纯本地判定、
# prod 同样可用。申万口径对照：农林牧渔 / 食品饮料 / 商贸零售 / 社会服务；同花顺行业对应名见下。
_MOMENTUM_EXCLUDE_BOARDS: tuple[str, ...] = (
    "养殖业",       # 农林牧渔-养殖（申万：农林牧渔）
    "种植业与林业",  # 农林牧渔-种植
    "农产品加工",   # 农林牧渔-饲料/加工
    "食品加工制造",  # 食品饮料（不含白酒--白酒单独成行业不剔）
    "零售",        # 商贸零售
    "旅游及酒店",   # 社会服务（酒店/旅游/餐饮）
)

_MOMENTUM_EXCLUDE_CACHE: dict[str, frozenset[str]] = {}   # {trade_date: 代码集合}，一天复用


def _momentum_exclude_codes() -> frozenset[str]:
    """动能买点剔除行业成分股代码集合（农林牧渔/食品/零售/旅游酒店）。按交易日缓存。

    ``QF_NO_SECTOR_EXCLUDE=1`` 可整体关闭（返回空集，第一步过滤即不剔这些行业）。
    """
    if os.environ.get("QF_NO_SECTOR_EXCLUDE") == "1":
        return frozenset()
    from quantforge.data.storage import db_cache as _db

    key = _dt.date.today().isoformat()
    cached = _MOMENTUM_EXCLUDE_CACHE.get(key)
    if cached is not None:
        return cached

    codes: set[str] = set()
    for board in _MOMENTUM_EXCLUDE_BOARDS:
        cons = (_db.get_sector_constituents("ths_industry", board)
                or _db.get_sector_constituents("industry", board) or [])
        for s in cons:
            c = str(s.get("code") or "").strip()
            if c:
                codes.add(c.zfill(6))
    result = frozenset(codes)
    _MOMENTUM_EXCLUDE_CACHE[key] = result
    logger.info(
        f"ai_picks: 动能买点剔除行业构建 -- {len(result)} 只"
        f"（{len(_MOMENTUM_EXCLUDE_BOARDS)} 个新浪行业：{'、'.join(_MOMENTUM_EXCLUDE_BOARDS)}）"
    )
    return result


def _build_pool(include_laodeng: bool = False) -> tuple[list[dict], int]:
    """全市场池：分页取全部快照行，按基础规则过滤（剔退市/低成交额/保险银行证券/老登行业；保留 ST、保留涨停）。

    ``include_laodeng=True`` 时**保留老登股**——低吸埋伏的横盘蓄势标的以传统行业为主，
    老登恰是其主战场，故该策略不剔（其余策略维持剔除）。

    返回 ``(过滤后的池, 全市场快照总数)``——后者用于漏斗第一级展示。
    """
    from quantforge.data.storage import db_cache as _db

    excluded = _excluded_codes()
    laodeng = _laodeng_codes()   # 老登股（传统周期/地产/交运/纺服等行业）代码集合

    pool: list[dict] = []
    page = 1
    market_total = 0
    while True:
        rows, total = _db.quote_query(page=page, page_size=500)
        market_total = total or market_total
        if not rows:
            break
        for r in rows:
            code = (r.get("code") or "").strip()
            name = (r.get("name") or "")
            # 不剔除 ST（用户要求 AI 荐股保留 ST）；仅剔退市股（基本无法交易）
            if not code or "退" in name:
                continue
            # 剔除保险/银行/证券板块：股名关键字 + 显式代码名单
            if any(k in name for k in _EXCLUDE_NAME_KEYWORDS) or code.zfill(6) in excluded:
                continue
            # 剔除老登股：传统周期/地产/交运/纺服等行业（新浪行业成分 + 中字头基建名单）；
            # 低吸埋伏(include_laodeng=True)保留，老登横盘蓄势正是其主战场
            if not include_laodeng and code.zfill(6) in laodeng:
                continue
            # 不剔除涨停（用户要求 AI 荐股保留涨停标的）
            to = _safe_float(r.get("turnover"))  # 成交额(元)
            if to is not None and to > 0 and to < _MIN_TURNOVER_YI * 1e8:
                continue                          # 成交额过低的僵尸股剔除
            pool.append(r)
        if (market_total and len(pool) >= market_total) or len(rows) < 500:
            break
        page += 1
    return pool, market_total or len(pool)


def _base_cand(r: dict) -> dict:
    """从快照行抽出与策略无关的公共字段。"""
    return {
        "code": (r.get("code") or "").strip(),
        "name": r.get("name", ""),
        "price": _safe_float(r.get("price")),
        "change_pct": _safe_float(r.get("change_pct")),
        "pe": _safe_float(r.get("pe")),
        "pb": _safe_float(r.get("pb")),
        "turnover_rate": _safe_float(r.get("turnover_rate")),
        "market_cap": _mcap_to_yi(r.get("market_cap")),
    }


def _scan_momentum(r: dict, bars: list[dict], cfg, benchmark_bars: list[dict] | None = None,
                   benchmark_label: str = "大盘") -> dict | None:
    from quantforge.analysis.momentum import compute_momentum
    try:
        mom = compute_momentum(bars, cfg, benchmark_bars=benchmark_bars,
                               benchmark_label=benchmark_label)
    except Exception as e:
        logger.debug(f"ai_picks: momentum failed for {r.get('code')}: {e}")
        return None
    cur = mom.get("current") or {}
    score = _safe_float(cur.get("score")) or 0.0
    state = cur.get("state")
    last_sig = (mom.get("signals") or [])[-1:] or [{}]
    sig = last_sig[0]
    # 认**近 _RECENT_ENTRY_DAYS 个交易日内的首次买入**：当前处于 buy，且最后一个信号是
    # buy（state 由非买入翻成 buy 的那次穿越——`_extract_signals` 只记录状态转换，故它天然
    # 是「首次提示买入」而非「持有 buy 多日」），且该穿越落在最近 _RECENT_ENTRY_DAYS 根 K
    # 线内（bars_ago<=窗口）。即推「近几天内冒头」的新买点，持有过久的旧买点不算。
    bars_ago = None
    if state == "buy" and sig.get("type") == "buy":
        sig_date = str(sig.get("date") or "")
        if sig_date:
            bar_dates = [str((b or {}).get("date") or "") for b in bars]
            try:
                # 从尾部找该买入信号所在 K 线，算距今多少根（0 = 最后一根/今天）
                bars_ago = bar_dates[::-1].index(sig_date)
            except ValueError:
                bars_ago = None
    entry = bars_ago is not None and bars_ago <= _RECENT_ENTRY_DAYS
    c = _base_cand(r)
    c["_entry"] = bool(entry)
    c["momentum"] = {
        "entry_bars_ago": bars_ago,   # 距今多少个交易日前首次提示买入（0=今日）
        "score": round(score, 1),
        "state": state,
        "direction": cur.get("direction"),
        "dimensions": cur.get("dimensions"),   # 四维动能（自身历史/与价格/与大盘/反向）
        "rsi": _safe_float(cur.get("rsi")),
        "buy_price": _safe_float(cur.get("buy_price")),
        "stop_price": _safe_float(cur.get("stop_price")),
        "target_price": _safe_float(cur.get("target_price")),
        "stop_pct": _safe_float(cur.get("stop_pct")),
        "target_pct": _safe_float(cur.get("target_pct")),
        "rr": _safe_float(cur.get("rr")),
        "support": _safe_float(cur.get("support")),
        "resistance": _safe_float(cur.get("resistance")),
        "last_signal": last_sig[0],
    }
    return c


async def _collect_candidates(strategy: str = _DEFAULT_STRATEGY) -> tuple[list[dict], bool, dict]:
    """全市场扫描，按 ``strategy`` 产出候选买点，并返回逐级漏斗计数。

    流程（即漏斗各级）：
    1. 从行情快照取**全市场**股票（market_total），剔退市/极低成交额/保险银行证券/老登行业/农林牧渔·食品·商业百货·酒店旅游（保留 ST、保留涨停）→ after_filter。
    2. 对每只**只读本地 K 线缓存**算所选策略指标（缓存由后台预热，未缓存跳过）→ scored。
    3. 保留处于该策略明确买点的标的（buy_points），按评分从好到坏排序。
    4. **全部买点**交给 AI（selected，map-reduce 分批跑）；无买点时回退到评分最好的若干只。
       AI 产出不再截断，选出多少全部展示（见 ``_generate``）。

    返回 ``(chosen, has_buy_point, funnel)``，funnel 为各级计数字典。
    """
    strategy = _norm_strategy(strategy)

    from quantforge.analysis.momentum import MomentumConfig
    cfg = MomentumConfig()
    scan_fn = _scan_momentum

    pool, market_total = _build_pool()
    # 动能买点专属剔除：农林牧渔/食品行业/商业百货/酒店旅游（防御/大消费类，动量持续性差、
    # 与动能突破买点逻辑不契合）。仅 momentum 策略剔--试盘线/超短量价共用 _build_pool 但
    # 不剔这些行业（_collect_candidates 只在 momentum 路径被调用，见 _generate 的早返回）。
    sector_excl = _momentum_exclude_codes()
    if sector_excl:
        pool = [r for r in pool
                if (r.get("code") or "").strip().zfill(6) not in sector_excl]
    funnel = {
        "market_total": market_total,   # 全市场快照总数
        "after_filter": len(pool),      # 剔退市/低成交额/金融/老登 + 动能专属剔4行业后（保留 ST/涨停）
        "scored": 0,                    # 有 K 线缓存、可算指标
        "buy_points": 0,                # 处于该策略明确买点
        "selected": 0,                  # 交给 AI 的候选数（全部买点）
        "cap": 0,                       # AI 产出无上限（0=不限）；recommended 为实际产出数
    }
    if not pool:
        logger.warning("ai_picks: snapshot empty, no scan pool available")
        return [], False, funnel

    # 四维动能维度3 的基准（momentum 策略才需要）：
    #   · 行业基准 = 个股所属行业的等权指数（优先，更贴近「板块相对强弱」）
    #   · 大盘基准 = 沪深300（个股映射不到行业时回退）
    # 两者各加载一次、全市场复用。
    benchmark_bars = None
    code_to_sector: dict[str, str] = {}
    sector_bars: dict[str, list[dict]] = {}
    if strategy == "momentum":
        benchmark_bars = await asyncio.to_thread(_load_benchmark_bars)
        code_to_sector, sector_bars = await asyncio.to_thread(_build_sector_benchmarks)
        if not benchmark_bars and not sector_bars:
            logger.warning("ai_picks: 大盘/行业基准均缺失，四维动能「维度3」本轮退出加权")

    # 只读缓存的全市场扫描（高并发，无网络）
    sem = asyncio.Semaphore(_MOMO_CONCURRENCY)

    async def _scan(r: dict) -> dict | None:
        async with sem:
            bars = await asyncio.to_thread(_load_bars_cache_only, (r.get("code") or "").strip())
        if not bars or len(bars) < 40:
            return None
        if scan_fn is _scan_momentum:
            code6 = (r.get("code") or "").strip().zfill(6)
            sector = code_to_sector.get(code6)
            sbars = sector_bars.get(sector) if sector else None
            # 行业指数够长就用行业、否则回退大盘
            if sbars and len(sbars) >= 40:
                res = _scan_momentum(r, bars, cfg, sbars, benchmark_label=sector)
            else:
                res = _scan_momentum(r, bars, cfg, benchmark_bars, benchmark_label="大盘")
            # 附权威行业归属（来自 sector_constituents 映射，比 AI 自填可靠），供前端分板块筛选
            if res is not None and sector:
                res["sector"] = sector
            return res
        return scan_fn(r, bars, cfg)

    scanned = await asyncio.gather(*[_scan(r) for r in pool])
    cands = [c for c in scanned if c]

    # rank best → worst by score
    cands.sort(key=lambda x: -(x["momentum"]["score"] or 0))
    entries = [c for c in cands if c["_entry"]]
    funnel["scored"] = len(cands)
    funnel["buy_points"] = len(entries)
    # 全部买点都交给 AI 选（map-reduce 分批跑，规避单 prompt token/超时），不在入口截断，
    # AI 产出也不再截断。仅保留极端日的安全上限防成本爆。无买点时回退评分最好的若干只。
    has_buy_point = bool(entries)
    base = entries   # 不再回退观察标的：无「近3日买点」则空，前端显示空状态
    chosen = base[:_MAX_AI_CANDIDATES]
    funnel["selected"] = len(chosen)
    logger.info(
        f"ai_picks[{strategy}]: 漏斗 全市场{market_total} → 过滤后{len(pool)} → "
        f"可评分{len(cands)} → 买点{len(entries)} → 交给AI{len(chosen)}(产出不限)"
        + ("" if len(cands) >= len(pool) * 0.5 else "（缓存命中偏低，K线预热可能尚未跑完）")
    )
    return chosen, has_buy_point, funnel


# ── 超短量价策略 (ultra) ─────────────────────────────────────────────────────

def _is_ultra_board(code: str) -> bool:
    """是否创业板/科创板（按 6 位代码前缀）。"""
    return (code or "").strip().zfill(6).startswith(_ULTRA_BOARDS)


def _build_ultra_pool() -> tuple[list[dict], int]:
    """创业板/科创板池：分页取快照行，仅剔退市股，按板块前缀过滤（不剔 ST）。

    **不在此处按涨幅/成交额过滤**——今日涨幅留到实时阶段校验（集合竞价时快照涨幅可能
    尚未更新），且创业板/科创板涨停为 20%，用主板的「近涨停」阈值会误杀。
    返回 ``(过滤后的池, 创业板+科创板总数)``。
    """
    from quantforge.data.storage import db_cache as _db

    pool: list[dict] = []
    page = 1
    board_total = 0
    while True:
        rows, total = _db.quote_query(page=page, page_size=500)
        if not rows:
            break
        for r in rows:
            code = (r.get("code") or "").strip()
            if not code or not _is_ultra_board(code):
                continue
            board_total += 1
            name = (r.get("name") or "")
            if "退" in name:   # 仅剔退市股，不剔 ST
                continue
            pool.append(r)
        if len(rows) < 500:
            break
        page += 1
    return pool, board_total


def _scan_ultra(r: dict, bars: list[dict]) -> dict | None:
    """超短量价规则扫描（缓存/历史部分）：5日均量首次上穿60日均量 + 近10日涨幅≤20%。

    今日涨幅 ≥3% 不在此判定（须实时数据），留到 ``_ultra_realtime_filter``。
    数据不足返回 ``None``；历史条件不满足也返回 ``None``。
    """
    import statistics as _st

    vols = [(_safe_float(b.get("volume")) or 0.0) for b in bars]
    closes = [_safe_float(b.get("close")) for b in bars]
    if len(vols) < _ULTRA_VOL_LONG + 1 or len(closes) < 11:
        return None
    if any(c is None or c <= 0 for c in closes[-11:]):
        return None

    vol5_now = _st.mean(vols[-_ULTRA_VOL_SHORT:])
    vol60_now = _st.mean(vols[-_ULTRA_VOL_LONG:])
    vol5_prev = _st.mean(vols[-_ULTRA_VOL_SHORT - 1:-1])
    vol60_prev = _st.mean(vols[-_ULTRA_VOL_LONG - 1:-1])
    if vol60_now <= 0 or vol60_prev <= 0:
        return None
    # 「首次」上穿：昨日 5 日均量 ≤ 60 日均量，最新一根 5 日均量 > 60 日均量
    if not (vol5_prev <= vol60_prev and vol5_now > vol60_now):
        return None

    recent10 = (closes[-1] / closes[-11] - 1.0) * 100.0
    if recent10 > _ULTRA_RECENT10_MAX:
        return None

    c = _base_cand(r)
    c["_entry"] = True   # 历史条件已满足；今日涨幅在实时阶段最终确认
    code6 = c["code"].zfill(6)
    c["_ultra"] = {
        "vol5": round(vol5_now, 0),
        "vol60": round(vol60_now, 0),
        "vol_ratio": round(vol5_now / vol60_now, 2),
        "recent10_chg": round(recent10, 1),
        "board": "科创板" if code6.startswith(("688", "689")) else "创业板",
    }
    return c


async def _collect_ultra() -> tuple[list[dict], dict]:
    """超短量价缓存扫描：返回通过「量能上穿+近10日涨幅」的候选 + 漏斗(未含今日涨幅)。"""
    pool, board_total = await asyncio.to_thread(_build_ultra_pool)
    funnel = {
        "market_total": board_total,    # 创业板+科创板全部
        "after_filter": len(pool),      # 剔 ST/退市
        "scored": 0,                    # 有 K 线缓存可计算
        "buy_points": 0,                # 量能首次上穿 + 近10日涨幅≤20%
        "selected": 0,                  # 再加今日涨幅≥3%（最终入选）
        "cap": 0,                       # 无产出上限
    }
    if not pool:
        return [], funnel

    sem = asyncio.Semaphore(_MOMO_CONCURRENCY)
    scored_n = 0

    async def _scan(r: dict):
        nonlocal scored_n
        async with sem:
            bars = await asyncio.to_thread(_load_bars_cache_only, (r.get("code") or "").strip())
        if not bars or len(bars) < _ULTRA_VOL_LONG + 1:
            return None
        scored_n += 1
        return _scan_ultra(r, bars)

    scanned = await asyncio.gather(*[_scan(r) for r in pool])
    cands = [c for c in scanned if c]
    cands.sort(key=lambda c: -(c["_ultra"]["vol_ratio"] or 0))
    funnel["scored"] = scored_n
    funnel["buy_points"] = len(cands)
    return cands, funnel


async def _ultra_realtime_filter(cands: list[dict]) -> list[dict]:
    """实时校验今日涨幅 ≥3%（集合竞价/盘中），并回填最新价/涨幅。"""
    if not cands:
        return []
    finals: list[dict] = []
    try:
        from quantforge.data.feed import datasource
        codes = [c["code"].zfill(6) for c in cands]
        q = await asyncio.to_thread(datasource.quotes, codes)
    except Exception as e:
        logger.warning(f"ai_picks ultra: realtime quotes failed: {e}")
        q = {}
    for c in cands:
        code = c["code"].zfill(6)
        v = (q or {}).get(code) or {}
        chg = _safe_float(v.get("change_pct"))
        price = _safe_float(v.get("price"))
        if chg is None:
            chg = c.get("change_pct")   # 兜底用快照涨幅
        if chg is None or chg < _ULTRA_TODAY_GAIN_MIN:
            continue
        c["change_pct"] = chg
        if price and price > 0:
            c["price"] = price
        c["_ultra"]["today_chg"] = round(chg, 2)
        finals.append(c)
    return finals


def _build_ultra_picks(cands: list[dict]) -> list[dict]:
    """把超短候选直接转成 picks（规则化，不走 AI）。按 今日涨幅+量比 排序。"""
    def _score(c: dict) -> float:
        u = c["_ultra"]
        return (u.get("today_chg") or 0) * 2 + (u.get("vol_ratio") or 1) * 10

    cands = sorted(cands, key=lambda c: -_score(c))
    picks: list[dict] = []
    for i, c in enumerate(cands, 1):
        u = c["_ultra"]
        price = c.get("price")
        gain = u.get("today_chg") or 0.0
        r10 = u.get("recent10_chg")
        vr = u.get("vol_ratio")
        board = u.get("board")
        buy = round(price, 2) if price else None
        stop = round(price * (1 - _ULTRA_STOP_PCT / 100), 2) if price else None
        target = round(price * (1 + _ULTRA_TARGET_PCT / 100), 2) if price else None
        conf = int(min(98.0, max(55.0, 55 + gain * 2 + ((vr or 1) - 1) * 15)))
        picks.append({
            "rank": i,
            "code": c["code"],
            "name": c["name"],
            "sector": board,
            "reason": (
                f"{board}个股，5日均量首次上穿60日均量（量比{vr}）量能突破；"
                f"今日竞价涨{gain:+.2f}%放量启动，近10日累计涨幅{r10:+.1f}%尚未过热，"
                "符合超短量价突破打法。"
            ),
            "signals": [
                "5日均量上穿60日均量", f"量比 {vr}",
                f"今日 {gain:+.2f}%", f"10日 {r10:+.1f}%",
            ],
            "buy_price": buy,
            "stop_price": stop,
            "target_price": target,
            "target_pct": _ULTRA_TARGET_PCT,
            "stop_pct": _ULTRA_STOP_PCT,
            "checklist": [
                "竞价涨幅维持 ≥3% 且非涨停一字（无法买入）",
                "开盘后量能持续放大、分时承接有力",
                "所属板块情绪配合、大盘无系统性风险",
            ],
            "confidence": conf,
            "risk_level": "高",
            "holding_period": "1-3日",
            "price": price,
            "change_pct": gain,
            "pe": c.get("pe"),
            "pb": c.get("pb"),
            "momentum": {
                "score": conf,
                "state": "buy",
                "vol_ratio": vr,
                "recent10_chg": r10,
                "today_chg": gain,
                "buy_price": buy,
                "stop_price": stop,
                "target_price": target,
                "stop_pct": _ULTRA_STOP_PCT,
                "target_pct": _ULTRA_TARGET_PCT,
            },
        })
    return picks


def _ultra_summary(picks: list[dict]) -> tuple[str, str]:
    if picks:
        summary = (
            f"超短量价·盘前竞价扫描：创业板/科创板中「5日均量首次上穿60日均量 + 今日涨幅≥3% + "
            f"近10日涨幅≤20%」的标的共 {len(picks)} 只，已按今日涨幅与量比排序。"
        )
        op = "超短打法：量能突破叠加竞价强势，开盘择机参与；严格止损、当日或次日了结、不恋战。"
    else:
        summary = (
            "超短量价：当前竞价时段暂无同时满足「量能首次上穿 + 今日涨幅≥3% + 近10日涨幅≤20%」"
            "的创业板/科创板标的，建议耐心等待或观望。"
        )
        op = "今日竞价暂无符合条件的超短标的，空仓等待。"
    return summary, op


# ── 试盘线策略 (probe) ───────────────────────────────────────────────────────

def _is_north_exchange(code: str) -> bool:
    """是否北交所个股（4/8/920 开头）。"""
    c = (code or "").strip().zfill(6)
    return c.startswith(("4", "8")) or c.startswith("920")


def _limit_pct(code: str) -> float:
    """该股涨停幅度(%)：创业/科创 20%，其余主板 10%（已剔 ST，不考虑 5%）。"""
    c = (code or "").strip().zfill(6)
    return 19.8 if c.startswith(_PROBE_BOARDS_20) else 9.8


def _probe_index_change_map() -> dict[str, float]:
    """沪深300 各交易日涨跌幅(%)，用于排除「大盘跳水日」的假试盘。

    取不到则返回空 dict（此时不做大盘过滤，优雅降级）。复用 predictions 基准同源的
    SH000300 日 K（缓存优先，过期则现拉补缓存）。
    """
    try:
        from quantforge.data.storage import db_cache as _db
        bars = _db.kline_load("SH000300", "day")
        if not bars or bars[-1].get("date", "") < _dt.date.today().isoformat():
            try:
                from quantforge.api.routes.market import _kline_fetch
                fetched = _kline_fetch("SH000300", "day", 320)
                if fetched:
                    _db.kline_upsert("SH000300", "day", fetched)
                    bars = _db.kline_load("SH000300", "day")
            except Exception:
                pass
        rows = sorted(
            [b for b in (bars or []) if b.get("date") and _safe_float(b.get("close"))],
            key=lambda b: b["date"],
        )
        out: dict[str, float] = {}
        for i in range(1, len(rows)):
            pc = _safe_float(rows[i - 1]["close"])
            cl = _safe_float(rows[i]["close"])
            if pc and pc > 0 and cl is not None:
                out[rows[i]["date"]] = round((cl / pc - 1.0) * 100.0, 2)
        return out
    except Exception as e:
        logger.debug(f"ai_picks probe: index change map unavailable: {e}")
        return {}


def _scan_probe(r: dict, bars: list[dict], index_chg: dict[str, float] | None = None) -> dict | None:
    """扫描近一个月内的试盘线：在最近 ``_PROBE_LOOKBACK_DAYS`` 根 K 线里，取**最近一根**
    同时满足全部试盘条件的 K 线作为试盘日。无则返回 ``None``。

    bars 为升序日 K（最后一根=最新）。返回带 ``_probe`` 元数据的候选。
    """
    code = (r.get("code") or "").strip()
    name = r.get("name") or ""
    # 非 ST、非退市、非北交所
    if "退" in name or "ST" in name.upper() or _is_north_exchange(code):
        return None

    n = len(bars)
    if n < _PROBE_PRIOR_HIGH_WIN + 3:
        return None
    limit = _limit_pct(code)

    # 从最新往回找最近一根试盘线（落在近一个月内）
    start = max(_PROBE_PRIOR_HIGH_WIN + 1, n - _PROBE_LOOKBACK_DAYS)
    hit = None
    for i in range(n - 1, start - 1, -1):
        b = bars[i]
        prev = bars[i - 1]
        o = _safe_float(b.get("open"))
        h = _safe_float(b.get("high"))
        lo = _safe_float(b.get("low"))
        cl = _safe_float(b.get("close"))
        pc = _safe_float(prev.get("close"))
        v = _safe_float(b.get("volume")) or 0.0
        pv = _safe_float(prev.get("volume")) or 0.0
        if None in (o, h, lo, cl, pc) or pc <= 0 or pv <= 0 or h <= lo:
            continue
        probe_date = str(b.get("date") or "")
        # 0. 排除「大盘跳水日」：沪深300当日大跌时，长上影多为大盘拖累而非主力试盘
        idx_chg = (index_chg or {}).get(probe_date)
        if idx_chg is not None and idx_chg <= _PROBE_INDEX_CRASH:
            continue
        # 2. 收盘价 < 80
        if cl > _PROBE_PRICE_MAX:
            continue
        # 3. 当日涨幅 0 < x ≤ 9.8%
        gain = (cl / pc - 1.0) * 100.0
        if not (_PROBE_GAIN_MIN < gain <= _PROBE_GAIN_MAX):
            continue
        # 4. 前一日未涨停
        ppc = _safe_float(bars[i - 2].get("close"))
        if ppc and ppc > 0 and (pc / ppc - 1.0) * 100.0 >= limit:
            continue
        # 5. 当日量 ≥ 前一日 3 倍
        if v < _PROBE_VOL_MULT * pv:
            continue
        # 6. 长上影线
        body = abs(cl - o)
        upper = h - max(o, cl)
        rng = h - lo
        if upper < body * _PROBE_UPPER_BODY_MULT or upper < rng * _PROBE_UPPER_RANGE_FRAC:
            continue
        # 7. 低位突破前期高点：当日最高 > 前 N 日最高
        prior_highs = [(_safe_float(x.get("high")) or 0.0) for x in bars[i - _PROBE_PRIOR_HIGH_WIN:i]]
        if not prior_highs or h <= max(prior_highs):
            continue
        # 「低位」：试盘日前累计涨幅不过高（排除已大涨的高位放量）
        base = _safe_float(bars[max(0, i - _PROBE_RUNUP_WIN)].get("close"))
        if base and base > 0 and (cl / base - 1.0) * 100.0 > _PROBE_RUNUP_MAX:
            continue
        hit = (i, o, h, lo, cl, v, pv, gain)
        break

    if not hit:
        return None

    i, o, h, lo, cl, v, pv, gain = hit
    days_since = (n - 1) - i   # 距今多少个交易日（0=今天就是试盘日）

    # 试盘日后 3-7 日窗口的表现（doc：缩量回踩确认 / 放量下跌=主力放弃）
    post = bars[i + 1:i + 1 + _PROBE_POST_WIN]
    pullback_ok = False   # 缩量回踩到位：量萎缩至试盘日 ≤50% 且不破试盘最低点
    giveup = False        # 主力放弃迹象：放量下跌并跌破试盘最低点
    if post and v > 0:
        vols_post = [(_safe_float(x.get("volume")) or 0.0) for x in post]
        lows_post = [(_safe_float(x.get("low")) or lo) for x in post]
        closes_post = [(_safe_float(x.get("close")) or cl) for x in post]
        if min(vols_post) <= v * _PROBE_PULLBACK_VOL_MAX and min(lows_post) >= lo * 0.985:
            pullback_ok = True
        for j in range(len(post)):
            # 放量(≥试盘日0.8倍)下跌、收盘走低且跌破试盘最低点 → 试盘失败/主力放弃
            if vols_post[j] >= v * _PROBE_GIVEUP_VOL and closes_post[j] < cl and lows_post[j] < lo:
                giveup = True
                break

    c = _base_cand(r)
    c["_entry"] = True
    probe_date = str(bars[i].get("date") or "")
    c["_probe"] = {
        "probe_date": probe_date,
        "days_since": days_since,
        "probe_high": round(h, 2),     # 有效突破参考（站上=线上看多）
        "probe_close": round(cl, 2),   # 试盘线（收盘）——多空分界
        "probe_low": round(lo, 2),     # 试盘最低点——支撑/止损位
        "probe_gain": round(gain, 2),
        "vol_ratio": round(v / pv, 2) if pv else None,
        "pullback_ok": pullback_ok,
        "giveup": giveup,              # 试盘后放量下跌破位=主力放弃
        "index_chg": (index_chg or {}).get(probe_date),  # 试盘日大盘涨跌幅
    }
    return c


def _scan_dip(r: dict, bars: list[dict], stats: dict | None = None) -> dict | None:
    """扫描「超跌企稳」候选：近 ``_DIP_LOOKBACK_DAYS`` 日自阶段高点回撤够深，且最近
    ``_DIP_STAB_WINDOW`` 日出现缩量止跌企稳信号(抛压衰竭)。硬排除仍在放量下跌的
    「接飞刀」。无则返回 ``None``。

    bars 为升序日 K（最后一根=最新）。返回带 ``_dip`` 元数据的候选。
    ``stats`` 可选：传入 dict 时回填漏斗中间计数（``drawdown_ok`` 超跌达标数、
    ``knife_rej`` 接飞刀剔除数）；本函数为纯同步函数，跨任务共享该 dict 无竞态。
    """
    code = (r.get("code") or "").strip()
    name = r.get("name") or ""
    # 非 ST、非退市、非北交所（pool 保留 ST，此处须剔，同 _scan_probe）
    if "退" in name or "ST" in name.upper() or _is_north_exchange(code):
        return None

    n = len(bars)
    if n < _DIP_MIN_BARS:
        return None

    last = bars[-1]
    o = _safe_float(last.get("open"))
    h = _safe_float(last.get("high"))
    lo = _safe_float(last.get("low"))
    cl = _safe_float(last.get("close"))
    v = _safe_float(last.get("volume")) or 0.0
    pv = _safe_float(bars[-2].get("volume")) or 0.0
    pc = _safe_float(bars[-2].get("close"))
    if None in (o, h, lo, cl, pc) or pc <= 0 or h <= lo:
        return None
    # 股价下限（仙股/面值退市风险）、市值下限（太小的票超跌无承接）
    if cl < _DIP_PRICE_MIN:
        return None
    mcap = _mcap_to_yi(r.get("market_cap"))
    if mcap is not None and mcap < _DIP_MCAP_MIN_YI:
        return None

    # ── 1. 超跌：最新收盘距近 N 日最高价回撤须落在 [MIN, MAX] 区间 ──
    win = bars[-_DIP_LOOKBACK_DAYS:]
    peak = max((_safe_float(b.get("high")) or 0.0) for b in win)
    if peak <= 0:
        return None
    drawdown = (cl / peak - 1.0) * 100.0     # ≤0，越负跌得越深
    if drawdown > -_DIP_DRAWDOWN_MIN or drawdown < -_DIP_DRAWDOWN_MAX:
        return None
    if stats is not None:
        stats["drawdown_ok"] = stats.get("drawdown_ok", 0) + 1

    # ── 2. 接飞刀硬排除（满足任一直接剔除，不进候选）──
    lows = [(_safe_float(b.get("low")) or 0.0) for b in win]
    closes_win = [(_safe_float(b.get("close")) or 0.0) for b in win]
    lows_wo_last, closes_wo_last = lows[:-1], closes_win[:-1]

    def _rej():
        """接飞刀剔除计数（仅漏斗统计用）。"""
        if stats is not None:
            stats["knife_rej"] = stats.get("knife_rej", 0) + 1
        return None

    # 收盘跌停（买不进、次日惯性低开）
    if pc > 0 and (cl / pc - 1.0) * 100.0 <= -_limit_pct(code):
        return _rej()
    # 连续暴跌：最近 N 日每日涨幅均 ≤ -5%
    chgs = [(closes_win[i] / closes_win[i - 1] - 1.0) * 100.0
            if closes_win[i - 1] > 0 else 0.0
            for i in range(1, len(closes_win))]
    if len(chgs) >= _DIP_CRASH_STREAK and all(
            c <= _DIP_CRASH_DAY_PCT for c in chgs[-_DIP_CRASH_STREAK:]):
        return _rej()
    # 放量下杀：收阴 + 收盘创近10日新低 + 放量
    new_low_last = bool(closes_wo_last) and cl <= min(closes_wo_last)
    if new_low_last and o is not None and cl < o and v > 0:
        v5_list = [(_safe_float(b.get("volume")) or 0.0) for b in bars[-6:-1]]
        v5 = sum(v5_list) / len(v5_list) if v5_list and sum(v5_list) > 0 else 0.0
        if v5 > 0 and v > v5 * _DIP_FLOOD_VOL_MULT:
            return _rej()

    # ── 3. 缩量判定：抛压是否衰竭（非硬条件——未缩量的超跌票放行进「等待企稳」档）──
    v5_list = [(_safe_float(b.get("volume")) or 0.0) for b in bars[-6:-1]]
    v5 = sum(v5_list) / len(v5_list) if v5_list and sum(v5_list) > 0 else 0.0
    vol_shrink = bool(
        v5 > 0 and v <= v5 * _DIP_SHRINK_VS_MA5
        and (pv <= 0 or v <= pv * _DIP_SHRINK_VS_PREV)
    )

    # ── 4. 止跌形态：最近 W 根内任一出现（收阳/长下影/收平/跌幅收窄）──
    # 缺形态不剔除（stab_ok=False），放行进「等待企稳」档：缩量说明抛压在衰竭，
    # 形态只是确认信号，值得观察但不算入场级候选。
    stab_type = None
    for k in range(max(1, n - _DIP_STAB_WINDOW), n):
        b = bars[k]
        bo = _safe_float(b.get("open"))
        bh = _safe_float(b.get("high"))
        bl = _safe_float(b.get("low"))
        bc = _safe_float(b.get("close"))
        bpc = _safe_float(bars[k - 1].get("close")) if k > 0 else None
        if None in (bo, bh, bl, bc):
            continue
        if bc >= bo:
            stab_type = "缩量收阳"
            break
        if bh > bl:
            body = abs(bc - bo)
            lower = min(bo, bc) - bl
            if body > 0 and lower >= body * _DIP_HAMMER_BODY_MULT \
                    and lower >= (bh - bl) * _DIP_HAMMER_RANGE_FRAC:
                stab_type = "长下影"
                break
        if bpc and bpc > 0 and (bc / bpc - 1.0) * 100.0 >= _DIP_FLAT_PCT:
            stab_type = "收平止跌"
            break
    if not stab_type and len(chgs) >= _DIP_NARROW_DAYS:
        tail = [abs(c) for c in chgs[-_DIP_NARROW_DAYS:]]
        if all(tail[i + 1] < tail[i] for i in range(len(tail) - 1)):
            stab_type = "跌幅收窄"

    low_close = min(closes_wo_last) if closes_wo_last else cl
    low_5 = min(lows[-_DIP_STOP_ANCHOR_WIN:]) if lows else lo
    trigger = max(closes_win[-_DIP_TRIGGER_WIN:])   # 入场触发价：近3日最高收盘

    c = _base_cand(r)
    c["_entry"] = True
    c["_dip"] = {
        "drawdown": round(drawdown, 1),   # 负值，如 -24.3
        "peak": round(peak, 2),           # 近10日阶段高点
        "low_close": round(low_close, 2),  # 近10日最低收盘（反弹基准）
        "low_5": round(low_5, 2),          # 近5日最低价（止损锚）
        "vol_ratio5": round(v / v5, 2) if v5 else None,   # 最新量 / 5日均量
        "vol_shrink": vol_shrink,
        "stab_type": stab_type,
        "stab_ok": bool(stab_type and vol_shrink),   # 企稳 = 缩量 + 止跌形态
        "new_low": new_low_last,
        "trigger_price": round(trigger, 2),
    }
    return c


async def _collect_probe() -> tuple[list[dict], dict]:
    """全市场扫描近一个月内的试盘线候选 + 漏斗计数（纯规则，只读 K 线缓存）。"""
    pool, market_total = await asyncio.to_thread(_build_pool)
    funnel = {
        "market_total": market_total,   # 全市场快照总数
        "after_filter": len(pool),      # 剔退市/低成交额/金融板块（含 ST/北交所，后续剔）
        "scored": 0,                    # 有 K 线缓存可计算
        "buy_points": 0,                # 形成试盘线
        "selected": 0,                  # 入选（=试盘线）
        "cap": 0,
    }
    if not pool:
        return [], funnel

    # 大盘日涨跌幅（用于排除大盘跳水日的假试盘）——一次加载，全程复用
    index_chg = await asyncio.to_thread(_probe_index_change_map)

    sem = asyncio.Semaphore(_MOMO_CONCURRENCY)
    scored_n = 0

    async def _scan(r: dict):
        nonlocal scored_n
        async with sem:
            bars = await asyncio.to_thread(_load_bars_cache_only, (r.get("code") or "").strip())
        if not bars or len(bars) < _PROBE_PRIOR_HIGH_WIN + 3:
            return None
        scored_n += 1
        return _scan_probe(r, bars, index_chg)

    scanned = await asyncio.gather(*[_scan(r) for r in pool])
    cands = [c for c in scanned if c]
    funnel["scored"] = scored_n
    funnel["buy_points"] = len(cands)
    funnel["selected"] = len(cands)
    return cands, funnel


async def _collect_dip() -> tuple[list[dict], dict]:
    """全市场扫描「超跌企稳」候选 + 漏斗计数（纯规则，只读 K 线缓存）。

    漏斗：market_total → after_filter → scored → buy_points(超跌≥20%)
    → stab(缩量止跌=已剔除接飞刀) → selected(剔反弹过多，generate 阶段) → recommended。
    """
    pool, market_total = await asyncio.to_thread(_build_pool)
    funnel = {
        "market_total": market_total,   # 全市场快照总数
        "after_filter": len(pool),      # 剔退市/低成交额/金融板块（含 ST/北交所，后续剔）
        "scored": 0,                    # 有 K 线缓存可计算
        "buy_points": 0,                # 超跌达标（10日回撤≥20%）
        "stab": 0,                      # 缩量止跌企稳（=剔除接飞刀后）
        "selected": 0,
        "cap": 0,
    }
    if not pool:
        return [], funnel

    sem = asyncio.Semaphore(_MOMO_CONCURRENCY)
    scored_n = 0
    stats: dict = {}   # _scan_dip 回填的漏斗中间计数（纯同步函数，无竞态）

    async def _scan(r: dict):
        nonlocal scored_n
        async with sem:
            bars = await asyncio.to_thread(_load_bars_cache_only, (r.get("code") or "").strip())
        if not bars or len(bars) < _DIP_MIN_BARS:
            return None
        scored_n += 1
        return _scan_dip(r, bars, stats)

    scanned = await asyncio.gather(*[_scan(r) for r in pool])
    cands = [c for c in scanned if c]
    funnel["scored"] = scored_n
    funnel["buy_points"] = stats.get("drawdown_ok", 0)   # 超跌达标（10日回撤≥20%）
    funnel["stab"] = sum(1 for c in cands if c["_dip"]["stab_ok"])   # 缩量止跌企稳
    funnel["knife_rej"] = stats.get("knife_rej", 0)      # 接飞刀剔除数
    funnel["selected"] = len(cands)
    return cands, funnel


# 入场状态优先级（排序用）：已到 > 临近 > 今日试盘 > 等待突破 > 破位放弃
_PROBE_ENTRY_RANK = {"ready": 0, "near": 1, "today": 2, "watch": 3, "failed": 4}


def _probe_entry(c: dict) -> dict:
    """判定试盘后「入场点是否已到」。

    试盘战法：找到试盘线后**从次日起**，有效站上试盘线高点 = 线上看多(入场)，
    跌破试盘线 = 线下看空(放弃)；最理想的入场是「缩量回踩不破最低点后再度突破」。
    返回 ``{ready, state, label, note, color_state}``：
      · ready  入场点已到（现价站上试盘线高点）
      · near   临近入场（已缩量回踩到位，等站上高点）
      · today  今日试盘（试盘当日，次日起才看突破）
      · watch  等待突破（在试盘线~高点间整理）
      · failed 破位放弃（跌破试盘线，线下看空）
    """
    pb = c["_probe"]
    price = c.get("price")
    days = pb.get("days_since", 0)
    high = pb.get("probe_high")
    close = pb.get("probe_close")
    low = pb.get("probe_low")
    pullback = pb.get("pullback_ok")
    giveup = pb.get("giveup")

    # 主力放弃：试盘后已出现放量下跌破试盘最低点（doc 失败情形之一），直接判失败
    if giveup:
        return {"ready": False, "state": "failed", "label": "试盘失败",
                "note": f"试盘后已现放量下跌、跌破试盘最低点 {low}，主力大概率放弃控盘，勿参与",
                "color_state": "sell"}
    if days == 0:
        return {"ready": False, "state": "today", "label": "今日试盘",
                "note": f"试盘当日，从次日起观察能否有效站上试盘线高点 {high}",
                "color_state": "hold"}
    if not price:
        return {"ready": False, "state": "watch", "label": "待确认",
                "note": "缺实时价，暂无法判定是否突破", "color_state": "hold"}
    if price < close:
        return {"ready": False, "state": "failed", "label": "暂不入场",
                "note": f"已跌破试盘线 {close}（线下看空），试盘暂告失败，勿入场抄底",
                "color_state": "sell"}
    if price > high:
        note = (f"已缩量回踩不破试盘最低点后再度站上高点 {high}，回踩确认、入场点已到"
                if pullback else f"现价已有效站上试盘线高点 {high}（线上看多），入场点已到")
        return {"ready": True, "state": "ready", "label": "入场点已到",
                "note": note, "color_state": "buy"}
    # close <= price <= high：回踩/整理区
    if pullback:
        return {"ready": False, "state": "near", "label": "临近入场",
                "note": f"已缩量回踩到位，价在试盘线 {close}~高点 {high} 间，站上 {high} 即入场",
                "color_state": "hold"}
    return {"ready": False, "state": "watch", "label": "等待突破",
            "note": f"价在试盘线 {close}~高点 {high} 间整理，等有效站上 {high} 再入场",
            "color_state": "hold"}


def _build_probe_picks(cands: list[dict]) -> list[dict]:
    """把试盘线候选转成 picks（规则化，不走 AI）。

    排序：入场点已到优先 → 临近 → 今日试盘 → 等待 → 破位放弃；同档内试盘日越近、
    量比越大越靠前。
    """
    for c in cands:
        c["_entry_info"] = _probe_entry(c)

    cands = sorted(cands, key=lambda c: (
        _PROBE_ENTRY_RANK.get(c["_entry_info"]["state"], 9),
        c["_probe"].get("days_since", 99),
        -(c["_probe"].get("vol_ratio") or 0),
    ))

    picks: list[dict] = []
    for idx, c in enumerate(cands, 1):
        pb = c["_probe"]
        e = c["_entry_info"]
        price = c.get("price")
        e_state = e["state"]
        days = pb.get("days_since", 0)
        when = "今日" if days == 0 else f"{days}个交易日前"
        vr = pb.get("vol_ratio")
        probe_high = pb.get("probe_high")
        probe_low = pb.get("probe_low")
        probe_close = pb.get("probe_close")
        # 买入参考：入场点已到则取现价跟进，否则挂在试盘线高点(突破触发价)
        if price and e_state == "ready":
            buy = round(price, 2)
        else:
            buy = probe_high
        # 止损分级（doc）：以试盘线(收盘价)为基准，下方 3 个点黄牌、5 个点红牌(无条件离场)。
        # 红牌价取「试盘线-5%」与「试盘最低点」中较高者——两者皆破，更应离场。
        warn = round(probe_close * (1 - _PROBE_WARN_PCT / 100), 2) if probe_close else None
        stop = round(probe_close * (1 - _PROBE_STOP_PCT / 100), 2) if probe_close else None
        if stop and probe_low and probe_low > stop:
            stop = probe_low
        target = round(buy * (1 + _PROBE_TARGET_PCT / 100), 2) if buy else None
        stop_pct = round((1 - stop / buy) * 100, 1) if (buy and stop) else _PROBE_STOP_PCT
        # 置信度：入场状态 + 试盘日远近 + 缩量回踩
        conf = 58
        conf += {"ready": 22, "near": 10, "today": 2, "watch": 0, "failed": -14}.get(e_state, 0)
        conf += max(0, 10 - days)
        if pb.get("pullback_ok"):
            conf += 6
        conf = int(min(95, max(42, conf)))
        risk = "高" if e_state == "failed" else "中"

        signals = [
            e["label"],                       # 入场判定置于首位，最醒目
            f"{when}试盘线", f"放量{vr}倍" if vr else "放量",
            "长上影试盘", "突破前期高点",
        ]
        if pb.get("pullback_ok"):
            signals.append("已缩量回踩")

        idx_chg = pb.get("index_chg")
        idx_clause = f"（试盘日大盘{idx_chg:+.1f}%，非跳水日）" if isinstance(idx_chg, (int, float)) else ""
        reason = (
            f"{when}（{pb.get('probe_date')}）放量{vr}倍拉出长上影试盘线、突破前期高点{idx_clause}，"
            f"试盘日涨{pb.get('probe_gain')}%、最高{probe_high}、收{probe_close}，疑似大资金拉升前测试上方抛压。"
            f"【入场判定】{e['note']}。"
        )
        if pb.get("giveup"):
            reason += "但其后已出现放量下跌、跌破试盘最低点，主力疑似放弃控盘，应回避。"
        elif pb.get("pullback_ok"):
            reason += "其后已出现缩量回踩、未破试盘最低点，洗盘特征较健康。"

        # 入场触发条件随状态而变：未到则强调「站上高点才进」，已到则直接跟进
        if e_state == "ready":
            entry_rule = f"入场点已到：现价站上试盘线高点 {probe_high}，可顺势跟进（轻仓试）"
        elif e_state == "failed":
            entry_rule = f"暂不入场：已跌破试盘线 {probe_close}（线下看空），等重新站上再议"
        else:
            entry_rule = f"等入场：次日起有效站上试盘线高点 {probe_high} 再进场（线上看多、线下看空）"

        picks.append({
            "rank": idx,
            "code": c["code"],
            "name": c["name"],
            "sector": "",
            "reason": reason,
            "signals": signals,
            "buy_price": buy,
            "stop_price": stop,
            "warn_price": warn,           # 黄牌：试盘线下方 3% 警告位
            "target_price": target,
            "target_pct": _PROBE_TARGET_PCT,
            "stop_pct": stop_pct,
            # ── 入场点标注（前端醒目展示）─────────────────────────
            "entry_ready": e["ready"],
            "entry_state": e_state,
            "entry_label": e["label"],
            "entry_note": e["note"],
            "checklist": [
                entry_rule,
                f"止损分级：跌破试盘线下方 3 点({warn}) 黄牌减仓，跌破 5 点({stop}) 红牌无条件清仓",
                "理想形态：试盘后 3-7 日缩量回踩(量萎缩至试盘日 30%-50%)、不破试盘最低点",
                "回避三类失败：高开即遇强抛压放量下杀 / 拉高现大量跟风散户 / 横盘不拉反放量下跌(主力放弃)",
            ],
            "confidence": conf,
            "risk_level": risk,
            "holding_period": "3-10日",
            "price": price,
            "change_pct": c.get("change_pct"),
            "pe": c.get("pe"),
            "pb": c.get("pb"),
            "no_buy_point": e_state == "failed",
            "momentum": {
                "score": conf,
                "state": e["color_state"],
                "probe_date": pb.get("probe_date"),
                "days_since": days,
                "vol_ratio": vr,
                "probe_high": probe_high,
                "probe_close": probe_close,
                "probe_low": probe_low,
                "index_chg": pb.get("index_chg"),
                "status_label": e["label"],
                "entry_ready": e["ready"],
                "entry_state": e_state,
                "pullback_ok": pb.get("pullback_ok"),
                "giveup": pb.get("giveup"),
                "buy_price": buy,
                "stop_price": stop,
                "warn_price": warn,
                "target_price": target,
                "stop_pct": stop_pct,
                "target_pct": _PROBE_TARGET_PCT,
            },
        })
    return picks


# 入场状态优先级（排序用）：已到 > 临近 > 等待企稳 > 暂不抄底
_DIP_ENTRY_RANK = {"ready": 0, "near": 1, "watch": 2, "failed": 3}


def _dip_entry(c: dict) -> dict:
    """判定「大跌抄底」的入场点是否已到。

    超跌企稳战法：大跌后缩量止跌(抛压衰竭)是前提；收盘站上近3日最高收盘
    (``trigger_price``) = 反弹启动确认(入场)；收盘仍创近10日新低 = 跌势未止(接飞刀)。
    返回 ``{ready, state, label, note, color_state}``：
      · ready  入场点已到（已企稳且现价站上触发价）
      · near   临近入场（缩量止跌信号已现，等站上触发价）
      · watch  等待企稳（超跌达标但抛压未衰竭/无止跌形态）
      · failed 暂不抄底（收盘仍在创10日新低，勿接飞刀）
    """
    pb = c["_dip"]
    price = c.get("price")
    drawdown = pb.get("drawdown")
    trigger = pb.get("trigger_price")
    low_close = pb.get("low_close")

    if pb.get("new_low") and not pb.get("stab_ok"):
        return {"ready": False, "state": "failed", "label": "暂不抄底",
                "note": f"收盘仍在创近10日新低 {low_close}，跌势未止、抛压未衰竭，勿接飞刀",
                "color_state": "sell"}
    if not price:
        return {"ready": False, "state": "watch", "label": "等待企稳",
                "note": "缺实时价，暂无法判定企稳进度", "color_state": "hold"}
    if pb.get("stab_ok") and price >= trigger:
        return {"ready": True, "state": "ready", "label": "入场点已到",
                "note": f"已缩量止跌企稳({pb.get('stab_type')})并站上近3日高点 {trigger}，"
                        f"反弹启动确认，入场点已到",
                "color_state": "buy"}
    if pb.get("stab_ok"):
        return {"ready": False, "state": "near", "label": "临近入场",
                "note": f"缩量止跌信号已现({pb.get('stab_type')})，价在低点 {low_close} 上方整理，"
                        f"站上近3日高点 {trigger} 即入场",
                "color_state": "hold"}
    if not pb.get("vol_shrink"):
        return {"ready": False, "state": "watch", "label": "等待企稳",
                "note": f"10日回撤已达 {drawdown}%，但量能未萎缩、抛压尚未衰竭，"
                        f"等缩量阳线或长下影再入场",
                "color_state": "hold"}
    return {"ready": False, "state": "watch", "label": "等待企稳",
            "note": f"10日回撤已达 {drawdown}%、量已缩但尚无止跌形态，"
                    f"等缩量阳线或长下影确认后再入场",
            "color_state": "hold"}
    """把试盘线候选转成 picks（规则化，不走 AI）。

    排序：入场点已到优先 → 临近 → 今日试盘 → 等待 → 破位放弃；同档内试盘日越近、
    量比越大越靠前。
    """
    for c in cands:
        c["_entry_info"] = _probe_entry(c)

    cands = sorted(cands, key=lambda c: (
        _PROBE_ENTRY_RANK.get(c["_entry_info"]["state"], 9),
        c["_probe"].get("days_since", 99),
        -(c["_probe"].get("vol_ratio") or 0),
    ))

    picks: list[dict] = []
    for idx, c in enumerate(cands, 1):
        pb = c["_probe"]
        e = c["_entry_info"]
        price = c.get("price")
        e_state = e["state"]
        days = pb.get("days_since", 0)
        when = "今日" if days == 0 else f"{days}个交易日前"
        vr = pb.get("vol_ratio")
        probe_high = pb.get("probe_high")
        probe_low = pb.get("probe_low")
        probe_close = pb.get("probe_close")
        # 买入参考：入场点已到则取现价跟进，否则挂在试盘线高点(突破触发价)
        if price and e_state == "ready":
            buy = round(price, 2)
        else:
            buy = probe_high
        # 止损分级（doc）：以试盘线(收盘价)为基准，下方 3 个点黄牌、5 个点红牌(无条件离场)。
        # 红牌价取「试盘线-5%」与「试盘最低点」中较高者——两者皆破，更应离场。
        warn = round(probe_close * (1 - _PROBE_WARN_PCT / 100), 2) if probe_close else None
        stop = round(probe_close * (1 - _PROBE_STOP_PCT / 100), 2) if probe_close else None
        if stop and probe_low and probe_low > stop:
            stop = probe_low
        target = round(buy * (1 + _PROBE_TARGET_PCT / 100), 2) if buy else None
        stop_pct = round((1 - stop / buy) * 100, 1) if (buy and stop) else _PROBE_STOP_PCT
        # 置信度：入场状态 + 试盘日远近 + 缩量回踩
        conf = 58
        conf += {"ready": 22, "near": 10, "today": 2, "watch": 0, "failed": -14}.get(e_state, 0)
        conf += max(0, 10 - days)
        if pb.get("pullback_ok"):
            conf += 6
        conf = int(min(95, max(42, conf)))
        risk = "高" if e_state == "failed" else "中"

        signals = [
            e["label"],                       # 入场判定置于首位，最醒目
            f"{when}试盘线", f"放量{vr}倍" if vr else "放量",
            "长上影试盘", "突破前期高点",
        ]
        if pb.get("pullback_ok"):
            signals.append("已缩量回踩")

        idx_chg = pb.get("index_chg")
        idx_clause = f"（试盘日大盘{idx_chg:+.1f}%，非跳水日）" if isinstance(idx_chg, (int, float)) else ""
        reason = (
            f"{when}（{pb.get('probe_date')}）放量{vr}倍拉出长上影试盘线、突破前期高点{idx_clause}，"
            f"试盘日涨{pb.get('probe_gain')}%、最高{probe_high}、收{probe_close}，疑似大资金拉升前测试上方抛压。"
            f"【入场判定】{e['note']}。"
        )
        if pb.get("giveup"):
            reason += "但其后已出现放量下跌、跌破试盘最低点，主力疑似放弃控盘，应回避。"
        elif pb.get("pullback_ok"):
            reason += "其后已出现缩量回踩、未破试盘最低点，洗盘特征较健康。"

        # 入场触发条件随状态而变：未到则强调「站上高点才进」，已到则直接跟进
        if e_state == "ready":
            entry_rule = f"入场点已到：现价站上试盘线高点 {probe_high}，可顺势跟进（轻仓试）"
        elif e_state == "failed":
            entry_rule = f"暂不入场：已跌破试盘线 {probe_close}（线下看空），等重新站上再议"
        else:
            entry_rule = f"等入场：次日起有效站上试盘线高点 {probe_high} 再进场（线上看多、线下看空）"

        picks.append({
            "rank": idx,
            "code": c["code"],
            "name": c["name"],
            "sector": "",
            "reason": reason,
            "signals": signals,
            "buy_price": buy,
            "stop_price": stop,
            "warn_price": warn,           # 黄牌：试盘线下方 3% 警告位
            "target_price": target,
            "target_pct": _PROBE_TARGET_PCT,
            "stop_pct": stop_pct,
            # ── 入场点标注（前端醒目展示）─────────────────────────
            "entry_ready": e["ready"],
            "entry_state": e_state,
            "entry_label": e["label"],
            "entry_note": e["note"],
            "checklist": [
                entry_rule,
                f"止损分级：跌破试盘线下方 3 点({warn}) 黄牌减仓，跌破 5 点({stop}) 红牌无条件清仓",
                "理想形态：试盘后 3-7 日缩量回踩(量萎缩至试盘日 30%-50%)、不破试盘最低点",
                "回避三类失败：高开即遇强抛压放量下杀 / 拉高现大量跟风散户 / 横盘不拉反放量下跌(主力放弃)",
            ],
            "confidence": conf,
            "risk_level": risk,
            "holding_period": "3-10日",
            "price": price,
            "change_pct": c.get("change_pct"),
            "pe": c.get("pe"),
            "pb": c.get("pb"),
            "no_buy_point": e_state == "failed",
            "momentum": {
                "score": conf,
                "state": e["color_state"],
                "probe_date": pb.get("probe_date"),
                "days_since": days,
                "vol_ratio": vr,
                "probe_high": probe_high,
                "probe_close": probe_close,
                "probe_low": probe_low,
                "index_chg": pb.get("index_chg"),
                "status_label": e["label"],
                "entry_ready": e["ready"],
                "entry_state": e_state,
                "pullback_ok": pb.get("pullback_ok"),
                "giveup": pb.get("giveup"),
                "buy_price": buy,
                "stop_price": stop,
                "warn_price": warn,
                "target_price": target,
                "stop_pct": stop_pct,
                "target_pct": _PROBE_TARGET_PCT,
            },
        })
    return picks


def _build_dip_picks(cands: list[dict]) -> list[dict]:
    """把「超跌企稳」候选转成 picks（规则化，不走 AI）。

    排序：入场点已到优先 → 临近 → 等待企稳 → 暂不抄底；同档内跌得深(弹性大)、
    缩量更彻底(抛压衰竭)的靠前。
    """
    for c in cands:
        c["_entry_info"] = _dip_entry(c)

    cands = sorted(cands, key=lambda c: (
        _DIP_ENTRY_RANK.get(c["_entry_info"]["state"], 9),
        c["_dip"].get("drawdown", 0.0),               # 越负越深 → 升序即深的在前
        c["_dip"].get("vol_ratio5") or 1.0,           # 缩量比越小越靠前
    ))

    picks: list[dict] = []
    for idx, c in enumerate(cands, 1):
        pb = c["_dip"]
        e = c["_entry_info"]
        price = c.get("price")
        e_state = e["state"]
        drawdown = pb.get("drawdown")
        peak = pb.get("peak")
        low_close = pb.get("low_close")
        low_5 = pb.get("low_5")
        trigger = pb.get("trigger_price")
        vr5 = pb.get("vol_ratio5")
        stab_type = pb.get("stab_type")

        # 买入参考：入场点已到则取现价跟进，否则挂触发价(站上=反弹确认)
        buy = round(price, 2) if (price and e_state == "ready") else trigger
        warn = round(buy * (1 - _DIP_WARN_PCT / 100), 2) if buy else None
        # 止损锚定近5日最低价，且最深不超过买价 -8%（锚太深时收紧）
        stop = round(max(low_5, buy * (1 - _DIP_STOP_PCT_MAX / 100)), 2) if buy else None
        target = round(buy * (1 + _DIP_TARGET_PCT / 100), 2) if buy else None
        stop_pct = round((1 - stop / buy) * 100, 1) if (buy and stop) else _DIP_STOP_PCT_MAX

        # 置信度：入场状态 + 跌得深(弹性) + 缩量彻底(抛压衰竭)
        conf = 55
        conf += {"ready": 22, "near": 10, "watch": 0, "failed": -15}.get(e_state, 0)
        if drawdown is not None and drawdown <= -30:
            conf += 4
        if pb.get("vol_shrink") and vr5 is not None and vr5 <= 0.6:
            conf += 4
        conf = int(min(90, max(40, conf)))
        risk = "高" if e_state in ("watch", "failed") else "中"

        signals = [
            e["label"],                       # 入场判定置于首位，最醒目
            f"10日回撤{abs(drawdown)}%" if drawdown is not None else "超跌",
        ]
        if pb.get("vol_shrink"):
            signals.append(f"缩量{vr5}x" if vr5 else "缩量")
        else:
            signals.append("抛压未衰竭")
        if stab_type:
            signals.append(stab_type)
        if pb.get("new_low"):
            signals.append("仍创10日新低")

        dd_clause = f"近10个交易日自阶段高点 {peak} 回撤 {drawdown}%" if drawdown is not None else "近10日大幅回撤"
        stab_clause = (f"最新一日量能缩至5日均量的 {vr5} 倍" if vr5 and pb.get("vol_shrink")
                       else "量能尚未明显萎缩")
        form_clause = f"且出现「{stab_type}」止跌形态" if stab_type else "暂未出现明确止跌形态"
        reason = (
            f"{dd_clause}，{stab_clause}、{form_clause}，抛压呈衰竭迹象，博超跌反弹。"
            f"【入场判定】{e['note']}。"
        )
        if pb.get("new_low"):
            reason += "注意：收盘仍处近10日低位，跌势未完全止住，务必等企稳信号、严格止损。"

        # 入场触发条件随状态而变
        if e_state == "ready":
            entry_rule = f"入场点已到：已缩量止跌并站上近3日高点 {trigger}，可轻仓跟进博反弹"
        elif e_state == "failed":
            entry_rule = f"暂不抄底：收盘仍创近10日新低 {low_close}，等缩量止跌信号出现再议"
        elif e_state == "near":
            entry_rule = f"等入场：收盘有效站上近3日高点 {trigger}（反弹启动确认）再进场"
        else:
            entry_rule = f"等待企稳：等出现缩量收阳/长下影/收平止跌形态后，再站上 {trigger} 进场"

        picks.append({
            "rank": idx,
            "code": c["code"],
            "name": c["name"],
            "sector": "",
            "reason": reason,
            "signals": signals,
            "buy_price": buy,
            "stop_price": stop,
            "warn_price": warn,           # 黄牌：买价下方 4% 警告位
            "target_price": target,
            "target_pct": _DIP_TARGET_PCT,
            "stop_pct": stop_pct,
            # ── 入场点标注（前端醒目展示，复用 probe 的 entry_* 结构）──────
            "entry_ready": e["ready"],
            "entry_state": e_state,
            "entry_label": e["label"],
            "entry_note": e["note"],
            "checklist": [
                entry_rule,
                f"止损纪律：跌破买价下方 4 点({warn}) 黄牌减仓；止损位 {stop}(锚定近5日最低价，最深 -{_DIP_STOP_PCT_MAX}%)",
                "理想形态：缩量长下影或阳包阴后继续缩量整理 1-3 日，再放量收复触发价",
                "回避情形：放量阴包阳 / 再度跌破止损锚(新低不断) / 大盘系统性急跌中逆势抄底",
            ],
            "confidence": conf,
            "risk_level": risk,
            "holding_period": "2-8日",
            "price": price,
            "change_pct": c.get("change_pct"),
            "pe": c.get("pe"),
            "pb": c.get("pb"),
            "no_buy_point": e_state in ("watch", "failed"),
            "momentum": {
                "score": conf,
                "state": e["color_state"],
                "drawdown": drawdown,
                "peak": peak,
                "low_close": low_close,
                "low_5": low_5,
                "vol_ratio5": vr5,
                "vol_shrink": pb.get("vol_shrink"),
                "stab_ok": pb.get("stab_ok"),
                "stab_type": stab_type,
                "new_low": pb.get("new_low"),
                "trigger_price": trigger,
                "status_label": e["label"],
                "entry_ready": e["ready"],
                "entry_state": e_state,
                "buy_price": buy,
                "stop_price": stop,
                "warn_price": warn,
                "target_price": target,
                "stop_pct": stop_pct,
                "target_pct": _DIP_TARGET_PCT,
            },
        })
    return picks


def _dip_summary(picks: list[dict]) -> tuple[str, str]:
    if picks:
        n_ready = sum(1 for p in picks if p.get("entry_ready"))
        n_near = sum(1 for p in picks if p.get("entry_state") == "near")
        n_watch = sum(1 for p in picks if p.get("entry_state") == "watch")
        summary = (
            f"超跌企稳扫描：全市场共发现 {len(picks)} 只近10个交易日自高点回撤≥20%的个股"
            f"（已剔除放量下杀的接飞刀），其中 {n_ready} 只【入场点已到】(缩量止跌并站上触发价)、"
            f"{n_near} 只临近入场、{n_watch} 只等待企稳。"
            "大跌抄底博的是超跌反弹，企稳信号是前提，务必带好止损、轻仓分批。"
        )
        op = ("大跌抄底：仅对【入场点已到】者轻仓跟进博反弹；买价下方 4 点黄牌减仓、"
              "止损位(近5日低点，最深 -8%)红牌无条件清仓；其余等缩量止跌+站上触发价再说。")
    else:
        summary = ("大跌抄底：全市场暂无「近10日回撤≥20% + 缩量止跌企稳」的个股"
                   "（或大跌标的多仍在放量下跌中），建议耐心等待跌势走完。")
        op = "当前无超跌企稳标的，不抄底、不接飞刀，空仓等待。"
    return summary, op
    if picks:
        n_ready = sum(1 for p in picks if p.get("entry_ready"))
        n_near = sum(1 for p in picks if p.get("entry_state") == "near")
        summary = (
            f"试盘线扫描：近一个月内全市场共发现 {len(picks)} 只形成试盘线(放量长上影+低位突破前期高点)"
            f"的个股，其中 {n_ready} 只【入场点已到】(现价站上试盘线高点)、{n_near} 只临近入场。"
            "试盘是大资金拉升前的战前侦察，线上看多、线下看空，务必带好止损。"
        )
        op = "试盘战法：仅对【入场点已到】者顺势轻仓跟进；跌破试盘线下方 3 点黄牌减仓、5 点红牌清仓；其余等有效突破再说。"
    else:
        summary = "试盘线：近一个月内全市场暂无符合「放量长上影 + 低位突破前期高点」的试盘线标的，建议耐心等待。"
        op = "当前无试盘线标的，空仓等待主力出手。"
    return summary, op


async def _generate_probe() -> dict:
    """试盘线产出：全市场缓存扫描近一个月试盘线 → 实时回填现价 → 规则化构建 picks（不走 AI）。

    调用方 ``_generate`` 已持有 ``_RUNNING['probe']`` 标志并负责清理。
    """
    cands, funnel = await _collect_probe()
    cands = await _enrich_candidates(cands)   # 回填实时现价/涨跌，用于判定线上/线下
    # 排除「到今天已涨很多」的：试盘线至今涨幅超阈值=入场机会已过、追高风险大
    kept: list[dict] = []
    overrun = 0
    for c in cands:
        price = c.get("price")
        pc = c["_probe"].get("probe_close")
        if price and pc and pc > 0 and (price / pc - 1.0) * 100.0 > _PROBE_MAX_RISE_SINCE:
            overrun += 1
            continue
        kept.append(c)
    funnel["overrun"] = overrun          # 因已涨过多被剔除的数量
    funnel["selected"] = len(kept)       # 涨幅可控、仍有入场价值
    picks = _build_probe_picks(kept)
    # 资金四维(暗盘/明盘 流入流出):复用 capital_flow._darkflow_cached 并发附加到每只 pick
    await _attach_capital_flow(picks)
    funnel["recommended"] = len(picks)
    has_buy_point = bool(picks)
    summary, op = _probe_summary(picks)

    now = _dt.datetime.now()
    payload = {
        "generated_at": now.isoformat(),
        "date": _trade_date(now).isoformat(),
        "slot": _current_slot(now),
        "slot_label": _SLOT_CN.get(_current_slot(now), ""),
        "strategy": "probe",
        "strategy_label": _STRATEGIES["probe"],
        "no_buy_point": not has_buy_point,
        "market_summary": summary,
        "operation_strategy": op,
        "picks": picks,
        "candidate_count": funnel.get("buy_points", 0),
        "funnel": funnel,
    }
    await asyncio.to_thread(_hist5_for_picks, "probe", payload["picks"])
    _save(payload, strategy="probe")
    logger.info(
        f"ai_picks[probe]: 漏斗 全市场{funnel['market_total']} → 过滤后{funnel['after_filter']} "
        f"→ 可评分{funnel['scored']} → 试盘线{funnel['buy_points']}(已排除大盘跳水日) "
        f"→ 剔除已涨多{funnel.get('overrun', 0)} → 涨幅可控{funnel['selected']} → 产出{len(picks)}"
    )

    # 记录预测用于次日验证（走 levels 结算，与 ultra 一致）
    try:
        from quantforge.prediction.tracker import PredictionTracker
        PredictionTracker.record_picks(payload["picks"], date=payload["date"],
                                       pick_strategy="probe")
    except Exception as e:
        logger.warning(f"ai_picks probe: prediction recording failed: {e}")

    return payload


async def _generate_dip() -> dict:
    """大跌抄底产出：全市场缓存扫描「超跌企稳」候选 → 实时回填现价 → 规则化构建 picks（不走 AI）。

    调用方 ``_generate`` 已持有 ``_RUNNING['dip']`` 标志并负责清理。
    """
    cands, funnel = await _collect_dip()
    cands = await _enrich_candidates(cands)   # 回填实时现价/涨跌，用于判定入场状态
    # 排除「已反弹过多」的：现价距近10日最低收盘反弹超阈值=反弹已启动、追高风险大
    kept: list[dict] = []
    overrun = 0
    for c in cands:
        price = c.get("price")
        low_close = c["_dip"].get("low_close")
        if price and low_close and low_close > 0 \
                and (price / low_close - 1.0) * 100.0 > _DIP_MAX_REBOUND:
            overrun += 1
            continue
        kept.append(c)
    funnel["overrun"] = overrun          # 因已反弹过多被剔除的数量
    funnel["selected"] = len(kept)       # 反弹可控、仍有入场价值
    picks = _build_dip_picks(kept)
    # 资金四维(暗盘/明盘 流入流出):复用 capital_flow._darkflow_cached 并发附加到每只 pick
    await _attach_capital_flow(picks)
    funnel["recommended"] = len(picks)
    has_buy_point = bool(picks)
    summary, op = _dip_summary(picks)

    now = _dt.datetime.now()
    payload = {
        "generated_at": now.isoformat(),
        "date": _trade_date(now).isoformat(),
        "slot": _current_slot(now),
        "slot_label": _SLOT_CN.get(_current_slot(now), ""),
        "strategy": "dip",
        "strategy_label": _STRATEGIES["dip"],
        "no_buy_point": not has_buy_point,
        "market_summary": summary,
        "operation_strategy": op,
        "picks": picks,
        "candidate_count": funnel.get("buy_points", 0),
        "funnel": funnel,
    }
    await asyncio.to_thread(_hist5_for_picks, "dip", payload["picks"])
    _save(payload, strategy="dip")
    logger.info(
        f"ai_picks[dip]: 漏斗 全市场{funnel['market_total']} → 过滤后{funnel['after_filter']} "
        f"→ 可评分{funnel['scored']} → 超跌达标{funnel['buy_points']} → 剔除接飞刀"
        f"{funnel.get('knife_rej', 0)} → 企稳{funnel['stab']} → 剔除已反弹{funnel.get('overrun', 0)} "
        f"→ 反弹可控{funnel['selected']} → 产出{len(picks)}"
    )

    # 记录预测用于次日验证（走 levels 结算，与 probe/ultra 一致）
    try:
        from quantforge.prediction.tracker import PredictionTracker
        PredictionTracker.record_picks(payload["picks"], date=payload["date"],
                                       pick_strategy="dip")
    except Exception as e:
        logger.warning(f"ai_picks dip: prediction recording failed: {e}")

    return payload


# ── 低吸埋伏策略 (ambush)：大阳基因(3个月内单日≥8%) + 横盘蓄势/涨幅回吐，埋伏等启动 ──

# 「名字好听」启发式词表：A 股语境下好听 ≈ 好记 + 口彩吉祥。纯启发式（审美本就主观），
# 只做加减分与标签说明，不虚构含义。评分 ≥ 65 视为好听。
_AMB_NAME_AUSPICIOUS = "鸿福鑫瑞祥龙凤盛昌兴隆发富贵金银宝财泰安康顺利达通恒久永吉喜旺"
_AMB_NAME_BAD_SUBSTR = ("ST", "退")


def _name_score(name: str) -> tuple[int, list[str]]:
    """「名字好听」启发式评分 0-100 与理由标签（≥65 视为好听）。

    规则：带英文字母/数字标记(U/W/C/N 后缀、ST/退)直接判不好听；两三字短名好记加分、
    五字以上减分；含吉祥字（鸿/瑞/鑫/泰…）逐字加分。返回 ``(score, reasons)``。
    """
    n = (name or "").strip()
    if not n:
        return 0, []
    if any(ch.isascii() and ch.isalpha() for ch in n) or any(ch.isdigit() for ch in n) \
            or any(b in n for b in _AMB_NAME_BAD_SUBSTR):
        return 30, ["带字母/数字/ST标记"]
    score, reasons = 50, []
    if len(n) <= 2:
        score += 18
        reasons.append("两字好记")
    elif len(n) == 3:
        score += 10
        reasons.append("三字顺口")
    elif len(n) >= 5:
        score -= 8
        reasons.append("名字偏长")
    hits = [ch for ch in n if ch in _AMB_NAME_AUSPICIOUS]
    if hits:
        score += min(24, 8 * len(hits))
        reasons.append("口彩：" + "、".join(hits[:2]))
    return max(0, min(100, score)), reasons


def _scan_ambush(r: dict, bars: list[dict], stats: dict | None = None) -> dict | None:
    """扫描「低吸埋伏」候选：近 ``_AMB_SURGE_WIN`` 日(3个月)有 ≥``_AMB_SURGE_MIN`` 次
    单日涨幅≥8%的大阳（大阳基因，主力惯用手法），且近期**横盘蓄势**（10日最高价与
    最低价差≤10%的窄幅箱体）或
    **已把之前的涨幅基本回吐且近10日止跌企稳**（不再单边阴跌）
    （跌回启动点）；再叠加**位置过滤**（距一年内最低收盘涨幅 ≤50%、半年内最高价不超过
    现价2倍）与**主升过滤**（近半年无翻倍主升），硬剔除已启动/异动（今日大涨、放量）的
    标的——埋伏要买在低位、启动前。无则返回 ``None``。

    bars 为升序日 K（最后一根=最新）。返回带 ``_ambush`` 元数据的候选。
    ``stats`` 可选：回填漏斗中间计数（``gene_ok`` 大阳基因、``shape_ok`` 形态达标、
    ``position_rej`` 位置过高剔除、``high_rej`` 半年高点过远剔除、``mainrise_rej``
    翻倍主升剔除、``launched_rej`` 已启动剔除）；本函数为纯同步函数，跨任务共享该 dict
    无竞态。
    """
    code = (r.get("code") or "").strip()
    name = r.get("name") or ""
    # 非 ST、非退市、非北交所（pool 保留 ST，此处须剔，同 _scan_dip）
    if "退" in name or "ST" in name.upper() or _is_north_exchange(code):
        return None

    n = len(bars)
    if n < _AMB_MIN_BARS:
        return None

    last = bars[-1]
    o = _safe_float(last.get("open"))
    h = _safe_float(last.get("high"))
    lo = _safe_float(last.get("low"))
    cl = _safe_float(last.get("close"))
    v = _safe_float(last.get("volume")) or 0.0
    pc = _safe_float(bars[-2].get("close"))
    if None in (o, h, lo, cl, pc) or pc <= 0 or h <= lo:
        return None
    if cl < _AMB_PRICE_MIN:
        return None
    mcap = _mcap_to_yi(r.get("market_cap"))
    if mcap is not None and mcap < _AMB_MCAP_MIN_YI:
        return None

    # ── 1. 大阳基因：近3个月(约60个交易日)内出现 ≥3 次单日涨幅≥8% 的长阳 ──
    # 不要求收盘涨停（20cm 板一年难有一次涨停，门槛过高）；统一 8% 口径、不分板块。
    # ≥3 次：偶发一根是脉冲，反复放量长阳才是主力惯用手法。
    win = bars[-_AMB_SURGE_WIN:]
    limit = _limit_pct(code)
    su_idx: list[int] = []
    for i in range(1, len(win)):
        pc_i = _safe_float(win[i - 1].get("close"))
        cl_i = _safe_float(win[i].get("close"))
        if pc_i and pc_i > 0 and cl_i is not None and (cl_i / pc_i - 1.0) * 100.0 >= _AMB_SURGE_PCT:
            su_idx.append(i)
    if len(su_idx) < _AMB_SURGE_MIN:
        return None
    if stats is not None:
        stats["gene_ok"] = stats.get("gene_ok", 0) + 1
    days_since_surge = len(win) - 1 - max(su_idx)   # 距最近一次大阳的交易日数(≥1，今日大涨已另剔)

    # ── 2. 形态：横盘蓄势 OR 涨幅回吐（满足其一即可）──
    closes = [c for c in ((_safe_float(b.get("close")) for b in win)) if c]
    flat = bars[-_AMB_FLAT_WIN:]
    fcloses = [c for c in ((_safe_float(b.get("close")) for b in flat)) if c]
    lows = [x for x in ((_safe_float(b.get("low")) for b in flat)) if x]
    highs = [x for x in ((_safe_float(b.get("high")) for b in flat)) if x]
    if len(closes) < _AMB_FLAT_WIN or len(fcloses) < _AMB_FLAT_WIN or not lows or not highs:
        return None
    box_low, box_high = min(lows), max(highs)
    if box_high <= box_low:
        return None

    # 横盘：10日内最高价与最低价的箱体振幅 ≤10%（最高最低差，与箱体上下沿同口径）
    # + 首尾净变动小（原地踏步）
    flat_range = (box_high - box_low) / box_low * 100.0 if box_low > 0 else 999.0
    flat_net = (fcloses[-1] / fcloses[0] - 1.0) * 100.0 if fcloses[0] > 0 else 999.0
    sideways = flat_range <= _AMB_FLAT_RANGE_MAX and abs(flat_net) <= _AMB_FLAT_NET_MAX

    # 回吐：60日内确有一段涨幅（高点较窗口起点涨≥15%），现价自高点回落吃掉 ≥80% 且
    # 基本跌回窗口起点（≤起点×1.10）——「把之前的涨幅跌回来了」；
    # 并要求近10日已止跌企稳（净变动≤±5%）：还在单边阴跌途中的不埋伏（接飞刀）。
    base, peak = closes[0], max(closes)
    rally = (peak / base - 1.0) * 100.0 if base > 0 else 0.0
    retr = (peak - cl) / (peak - base) if (peak > base > 0) else 0.0
    gave_back = (rally >= _AMB_RALLY_MIN and retr >= _AMB_GIVEBACK_MIN
                 and cl <= base * _AMB_GIVEBACK_TOL
                 and abs(flat_net) <= _AMB_FLAT_NET_MAX)

    if not (sideways or gave_back):
        return None
    if stats is not None:
        stats["shape_ok"] = stats.get("shape_ok", 0) + 1

    # ── 3. 位置过滤：现价距一年内最低收盘的涨幅 ≤50%——还在低位区，位置不高才埋伏 ──
    # 缓存不足一年(200根)时用可得全部近似：窗口短→最低点偏高→过滤更宽松，优雅降级。
    hist = bars[-_AMB_1Y_WIN:]
    low_1y = min((c for c in ((_safe_float(b.get("close")) for b in hist) if hist else [])
                  if c and c > 0), default=cl)
    if low_1y <= 0:
        low_1y = cl
    rise_vs_low = (cl / low_1y - 1.0) * 100.0 if low_1y > 0 else 0.0
    if rise_vs_low > _AMB_LOW52_MAX_RISE:
        if stats is not None:
            stats["position_rej"] = stats.get("position_rej", 0) + 1
        return None

    # ── 3b. 半年高点过滤：半年内最高价不得超过现价的2倍（距高点回撤≤50%）──
    # 高点比现价高出一倍以上 = 从高位跌得太深/阴跌不止，接刀风险大，不埋伏。
    hist_h = bars[-_AMB_HALFY_WIN:]
    high_halfy = max((hh for hh in (_safe_float(b.get("high")) for b in hist_h) if hh),
                     default=cl)
    drop_vs_high = (1.0 - cl / high_halfy) * 100.0 if high_halfy > 0 else 0.0
    if high_halfy > cl * _AMB_HALFY_HIGH_MULT:
        if stats is not None:
            stats["high_rej"] = stats.get("high_rej", 0) + 1
        return None

    # ── 4. 主升过滤：近半年内自低点到高点的最大涨幅 <100%——没走过翻倍主升 ──
    # 半年内已翻过倍的票主升浪大概率走完，埋伏等二波赔率差。
    run_min: float | None = None
    max_rise_halfy = 0.0
    for b in bars[-_AMB_HALFY_WIN:]:
        c2 = _safe_float(b.get("close"))
        if c2 and c2 > 0:
            run_min = c2 if run_min is None else min(run_min, c2)
            if run_min > 0:
                max_rise_halfy = max(max_rise_halfy, (c2 / run_min - 1.0) * 100.0)
    if max_rise_halfy >= _AMB_MAINRISE_MAX:
        if stats is not None:
            stats["mainrise_rej"] = stats.get("mainrise_rej", 0) + 1
        return None

    # ── 5. 已启动/异动剔除：今日涨幅过大、今日涨停或最新量异动放大——埋伏要买在启动前 ──
    today_gain = (cl / pc - 1.0) * 100.0
    v5_list = [(_safe_float(b.get("volume")) or 0.0) for b in bars[-6:-1]]
    v5 = sum(v5_list) / len(v5_list) if v5_list and sum(v5_list) > 0 else 0.0
    if today_gain >= _AMB_TODAY_GAIN_MAX or today_gain >= limit \
            or (v5 > 0 and v > v5 * _AMB_VOL_EXPAND_REJ):
        if stats is not None:
            stats["launched_rej"] = stats.get("launched_rej", 0) + 1
        return None

    vol_ratio5 = round(v / v5, 2) if v5 else None
    vol_shrink = bool(v5 > 0 and v <= v5 * _AMB_VOL_SHRINK_MAX)
    box_pos = max(0.0, min(1.0, (cl - box_low) / (box_high - box_low)))
    nscore, nreasons = _name_score(name)

    c = _base_cand(r)
    c["_entry"] = True
    c["_ambush"] = {
        "sideways": sideways, "giveback": gave_back,
        "flat_range": round(flat_range, 1),     # 10日箱体振幅(%)
        "flat_net": round(flat_net, 1),         # 10日首尾净变动(%)
        "rally": round(rally, 1),               # 30日内曾涨过多少(%)（回吐模式）
        "retracement": round(retr * 100.0),     # 自高点回吐比例(%)（回吐模式）
        "base": round(base, 2), "peak": round(peak, 2),
        "box_low": round(box_low, 2), "box_high": round(box_high, 2),
        "box_pos": round(box_pos, 2),           # 现价处10日箱体位置 0(下沿)~1(上沿)
        "surge_days": len(su_idx),              # 近3个月单日涨幅≥8%大阳次数（基因强度）
        "days_since_surge": days_since_surge,   # 距最近一次大阳的交易日数
        "high_halfy": round(high_halfy, 2),     # 半年内最高价
        "drop_vs_high_halfy": round(drop_vs_high, 1),  # 现价距半年最高价的回撤(%)
        "low_1y": round(low_1y, 2),             # 一年内最低收盘（缓存不足一年取可得全部）
        "rise_vs_low1y": round(rise_vs_low, 1),  # 现价距一年最低收盘的涨幅(%)
        "max_rise_halfy": round(max_rise_halfy, 1),  # 近半年自低点到高点最大涨幅(%)
        "vol_ratio5": vol_ratio5, "vol_shrink": vol_shrink,
        "name_score": nscore, "name_reasons": nreasons,
        "name_nice": nscore >= 65,
    }
    return c


async def _collect_ambush() -> tuple[list[dict], dict]:
    """全市场扫描「低吸埋伏」候选 + 漏斗计数（纯规则，只读 K 线缓存）。

    漏斗：market_total → after_filter(保留老登) → scored → gene(近3个月有大阳基因)
    → shape(横盘蓄势或涨幅回吐) → position(位置低：距一年最低≤50% 且 半年高点≤现价2倍
    且 半年无翻倍主升) → selected(剔已启动/放量异动) → recommended。
    """
    # 老登股（传统周期/纺服等）不剔：横盘蓄势的低吸标的以传统行业为主，老登是主战场
    pool, market_total = await asyncio.to_thread(_build_pool, True)
    funnel = {
        "market_total": market_total,   # 全市场快照总数
        "after_filter": len(pool),      # 剔退市/低成交额/金融板块（保留老登；含 ST/北交所，后续剔）
        "scored": 0,                    # 有 K 线缓存可计算
        "gene": 0,                      # 近3个月有大阳基因(单日涨幅≥8%)
        "shape": 0,                     # 横盘蓄势或涨幅回吐达标
        "position": 0,                  # 位置低（剔位置过高/半年高点过远/翻倍主升后）
        "selected": 0,
        "cap": 0,
    }
    if not pool:
        return [], funnel

    sem = asyncio.Semaphore(_MOMO_CONCURRENCY)
    scored_n = 0
    stats: dict = {}   # _scan_ambush 回填的漏斗中间计数（纯同步函数，无竞态）

    async def _scan(r: dict):
        nonlocal scored_n
        async with sem:
            bars = await asyncio.to_thread(_load_bars_cache_only, (r.get("code") or "").strip())
        if not bars or len(bars) < _AMB_MIN_BARS:
            return None
        scored_n += 1
        return _scan_ambush(r, bars, stats)

    scanned = await asyncio.gather(*[_scan(r) for r in pool])
    cands = [c for c in scanned if c]
    funnel["scored"] = scored_n
    funnel["gene"] = stats.get("gene_ok", 0)          # 大阳基因达标(近3个月单日涨幅≥8%)
    funnel["shape"] = stats.get("shape_ok", 0)        # 横盘/回吐达标
    funnel["position_rej"] = stats.get("position_rej", 0)   # 剔位置过高(距一年最低>50%)
    funnel["high_rej"] = stats.get("high_rej", 0)     # 剔半年高点过远(最高价>现价2倍)
    funnel["mainrise_rej"] = stats.get("mainrise_rej", 0)   # 剔半年翻倍主升
    funnel["position"] = max(0, funnel["shape"] - funnel["position_rej"]
                             - funnel["high_rej"] - funnel["mainrise_rej"])
    funnel["launched_rej"] = stats.get("launched_rej", 0)   # 剔已启动/放量异动
    funnel["selected"] = len(cands)
    return cands, funnel


# 入场状态优先级（排序用）：低吸点已到 > 临近买点 > 等待回踩
_AMB_ENTRY_RANK = {"ready": 0, "near": 1, "watch": 2}


def _ambush_entry(c: dict) -> dict:
    """判定「低吸买点是否已到」：现价在近10日箱体内的位置越低越接近埋伏位。

    返回 ``{ready, state, label, note, color_state}``：
      · ready  低吸点已到（现价贴近箱体下沿，可分批埋伏）
      · near   临近买点（接近下沿，再回踩一步到位）
      · watch  等待回踩（箱体中上部，等缩量回踩下沿）
    """
    pos = c["_ambush"].get("box_pos", 0.5)
    pct = f"{pos * 100:.0f}%"
    if pos <= _AMB_BOX_READY:
        return {"ready": True, "state": "ready", "label": "低吸点已到",
                "note": f"现价贴近10日箱体下沿(位置{pct})，可分批轻仓低吸埋伏",
                "color_state": "buy"}
    if pos <= _AMB_BOX_NEAR:
        return {"ready": False, "state": "near", "label": "临近买点",
                "note": f"箱体位置{pct}已接近下沿，再回踩一步到位，不追",
                "color_state": "hold"}
    return {"ready": False, "state": "watch", "label": "等待回踩",
            "note": f"箱体位置{pct}偏高，等缩量回踩下沿附近再埋伏",
            "color_state": "hold"}


def _build_ambush_picks(cands: list[dict]) -> list[dict]:
    """把「低吸埋伏」候选转成 picks（规则化，不走 AI）。

    排序：低吸点已到优先 → 大阳基因强(次数多) → 距最近大阳近(基因仍活跃) → 名字好听；
    同档内位置越低(越接近埋伏位)越靠前。
    """
    for c in cands:
        c["_entry_info"] = _ambush_entry(c)

    cands = sorted(cands, key=lambda c: (
        _AMB_ENTRY_RANK.get(c["_entry_info"]["state"], 9),
        -c["_ambush"].get("surge_days", 0),
        c["_ambush"].get("days_since_surge", 99),
        -(c["_ambush"].get("name_score") or 0),
        c["_ambush"].get("box_pos", 1.0),
    ))

    picks: list[dict] = []
    for idx, c in enumerate(cands, 1):
        ab = c["_ambush"]
        e = c["_entry_info"]
        price = c.get("price")
        e_state = e["state"]
        name_nice = ab.get("name_nice")
        n_reasons = ab.get("name_reasons") or []
        box_low, box_high = ab.get("box_low"), ab.get("box_high")
        pos = ab.get("box_pos")
        lups, days_lu = ab.get("surge_days", 0), ab.get("days_since_surge", 99)
        vr5 = ab.get("vol_ratio5")

        # 买入参考：已到/临近 = 现价低吸；等待回踩 = 挂箱体下沿上2%的埋伏单
        buy = round(price, 2) if (price and e_state in ("ready", "near")) \
            else round(box_low * 1.02, 2) if box_low else price
        warn = round(buy * (1 - _AMB_WARN_PCT / 100), 2) if buy else None
        # 止损锚 = 10日箱体下沿×0.98（收盘跌破箱体=洗盘失败），最深不超过买价 -8%；
        # 买点贴着箱体下沿时锚会浅到与黄牌位重叠，此时把止损压到黄牌下方 1 个点
        stop = round(max(box_low * _AMB_STOP_BOX_MARGIN,
                         buy * (1 - _AMB_STOP_PCT_MAX / 100)), 2) if (buy and box_low) else None
        if stop and warn and stop >= warn * 0.995:
            stop = round(buy * (1 - (_AMB_WARN_PCT + 1.0) / 100), 2)
        target_pct = _AMB_TARGET_PCT_20 if c["code"].startswith(_PROBE_BOARDS_20) \
            else _AMB_TARGET_PCT_MAIN
        target = round(buy * (1 + target_pct / 100), 2) if buy else None
        stop_pct = round((1 - stop / buy) * 100, 1) if (buy and stop) else _AMB_STOP_PCT_MAX

        # 置信度：入场状态 + 大阳基因强度 + 缩量蓄势 + 名字好听 + 横盘更紧凑 + 位置更低
        conf = 55
        conf += {"ready": 12, "near": 6, "watch": 0}.get(e_state, 0)
        conf += min(8, max(0, (lups - 1) * 4))
        if ab.get("vol_shrink"):
            conf += 4
        if name_nice:
            conf += 4
        if ab.get("sideways") and (ab.get("flat_range") or 99) <= 8.0:
            conf += 3
        if (ab.get("rise_vs_low1y") or 100.0) <= 20.0:   # 距一年低点≤20%：低位埋伏更安全
            conf += 3
        conf = int(min(88, max(40, conf)))
        risk = "高" if e_state == "watch" else "中"

        # 形态描述：横盘蓄势 / 涨幅回吐（两者兼得按横盘描述，另补一句回吐）
        if ab.get("sideways"):
            shape_clause = (f"近10个交易日横盘蓄势：箱体 {box_low}-{box_high}、"
                            f"振幅仅 {ab.get('flat_range')}%、净变动 {ab.get('flat_net')}%，浮筹清洗充分")
        else:
            shape_clause = (f"此前自 {ab.get('base')} 最高拉至 {ab.get('peak')}（涨 {ab.get('rally')}%），"
                            f"现已回吐 {ab.get('retracement')}%、基本跌回启动点，近10日已止跌企稳，抛压释放充分")
        gene_clause = (f"近3个月内出现 {lups} 次单日涨幅≥8%的大阳（最近一次在 {days_lu} 日前），大阳基因活跃"
                       if days_lu <= 20 else
                       f"近3个月内出现 {lups} 次单日涨幅≥8%的大阳（最近一次在 {days_lu} 日前），基因尚在但渐远")
        pos_clause = (f"现价距一年内最低点仅 +{ab.get('rise_vs_low1y')}%（低点 {ab.get('low_1y')}）、"
                      f"距半年最高价回撤 {ab.get('drop_vs_high_halfy')}%（高点 {ab.get('high_halfy')} 未超现价2倍），"
                      f"且近半年最大波段涨幅 {ab.get('max_rise_halfy')}%，未走过翻倍主升，位置低、筹码干净")
        name_clause = f"「{c.get('name')}」{'、'.join(n_reasons)}，辨识度高。" if name_nice and n_reasons else ""

        signals = [
            e["label"],
            f"大阳基因{lups}次" + (f"·{days_lu}日前" if days_lu < 20 else ""),
            (f"横盘{ab.get('flat_range')}%" if ab.get("sideways")
             else f"回吐{ab.get('retracement')}%"),
            f"距一年低点+{ab.get('rise_vs_low1y')}%",
        ]
        if vr5 is not None:
            signals.append(f"缩量{vr5}x" if ab.get("vol_shrink") else f"量比{vr5}x")
        if name_nice:
            signals.append("名字好听")
        if pos is not None:
            signals.append(f"箱体位置{pos * 100:.0f}%")

        reason = (f"{gene_clause}。{shape_clause}；{pos_clause}，适合低吸埋伏、等主力再度启动。"
                  f"【入场判定】{e['note']}。{name_clause}")

        if e_state == "ready":
            entry_rule = f"低吸点已到：现价贴近箱体下沿 {box_low}，可分批轻仓埋伏"
        elif e_state == "near":
            entry_rule = f"临近买点：在箱体下沿 {box_low} 附近挂单低吸，不追高"
        else:
            entry_rule = f"等待回踩：现价处箱体中上部，等缩量回落至 {box_low} 附近再埋伏"

        picks.append({
            "rank": idx,
            "code": c["code"],
            "name": c["name"],
            "sector": "",
            "reason": reason,
            "signals": signals,
            "buy_price": buy,
            "stop_price": stop,
            "warn_price": warn,           # 黄牌：买价下方 3% 警告位
            "target_price": target,
            "target_pct": target_pct,
            "stop_pct": stop_pct,
            # ── 入场点标注（前端醒目展示，复用 probe/dip 的 entry_* 结构）──────
            "entry_ready": e["ready"],
            "entry_state": e_state,
            "entry_label": e["label"],
            "entry_note": e["note"],
            "checklist": [
                entry_rule,
                f"止损纪律：收盘跌破箱体下沿 {box_low} = 洗盘失败，止损位 {stop}(最深 -{_AMB_STOP_PCT_MAX}%)；{warn} 黄牌减仓",
                "启动确认：再度放量(量比>2)收阳或拉板 = 埋伏兑现，可持股让大阳基因发酵",
                "回避情形：放量跌破箱体下沿 / 大盘系统性急跌 / 大阳基因已超过20日未再发酵",
            ],
            "confidence": conf,
            "risk_level": risk,
            "holding_period": "3-10日",
            "price": price,
            "change_pct": c.get("change_pct"),
            "pe": c.get("pe"),
            "pb": c.get("pb"),
            "no_buy_point": e_state == "watch",
            "momentum": {
                "score": conf,
                "state": e["color_state"],
                "status_label": e["label"],
                "entry_ready": e["ready"],
                "entry_state": e_state,
                "buy_price": buy,
                "stop_price": stop,
                "warn_price": warn,
                "target_price": target,
                "stop_pct": stop_pct,
                "target_pct": target_pct,
                # ── 埋伏专属元数据（前端卡片 chips）───────────────────────
                "sideways": ab.get("sideways"),
                "giveback": ab.get("giveback"),
                "flat_range": ab.get("flat_range"),
                "flat_net": ab.get("flat_net"),
                "rally": ab.get("rally"),
                "retracement": ab.get("retracement"),
                "box_low": box_low,
                "box_high": box_high,
                "box_pos": pos,
                "surge_days": lups,
                "days_since_surge": days_lu,
                "low_1y": ab.get("low_1y"),
                "rise_vs_low1y": ab.get("rise_vs_low1y"),
                "high_halfy": ab.get("high_halfy"),
                "drop_vs_high_halfy": ab.get("drop_vs_high_halfy"),
                "max_rise_halfy": ab.get("max_rise_halfy"),
                "vol_ratio5": vr5,
                "vol_shrink": ab.get("vol_shrink"),
                "name_score": ab.get("name_score"),
                "name_nice": name_nice,
                "name_reasons": n_reasons,
            },
        })
    return picks


def _ambush_summary(picks: list[dict]) -> tuple[str, str]:
    if picks:
        n_ready = sum(1 for p in picks if p.get("entry_ready"))
        n_near = sum(1 for p in picks if p.get("entry_state") == "near")
        n_watch = sum(1 for p in picks if p.get("entry_state") == "watch")
        n_name = sum(1 for p in picks if (p.get("momentum") or {}).get("name_nice"))
        summary = (
            f"低吸埋伏扫描：全市场共发现 {len(picks)} 只「近3个月有大阳基因(单日涨幅≥8%) + 近10日横盘蓄势"
            f"或涨幅已回吐」的个股，其中 {n_ready} 只【低吸点已到】(贴近箱体下沿)、"
            f"{n_near} 只临近买点、{n_watch} 只等待回踩"
            + (f"，{n_name} 只名字好听(口彩加分)" if n_name else "")
            + "。埋伏博的是下一根大阳/涨停，买在启动前，务必带好止损。"
        )
        op = ("低吸埋伏：仅对【低吸点已到】者分批轻仓埋伏；收盘跌破箱体下沿 = 洗盘失败，"
              "止损位无条件清仓；未启动(放量拉板)前不追高、不满仓，等发酵。")
    else:
        summary = ("低吸埋伏：全市场暂无「近3个月大阳基因(单日涨幅≥8%) + 近10日横盘蓄势/涨幅回吐」共振的"
                   "个股（或符合条件的多已启动），建议耐心等待。")
        op = "当前无埋伏标的，空仓等待主力洗盘到位。"
    return summary, op


async def _generate_ambush() -> dict:
    """低吸埋伏产出：全市场缓存扫描「大阳基因(3个月内单日涨幅≥8%)+横盘/回吐」候选 →
    实时回填现价 → 规则化构建 picks（不走 AI）。

    调用方 ``_generate`` 已持有 ``_RUNNING['ambush']`` 标志并负责清理。
    """
    cands, funnel = await _collect_ambush()
    cands = await _enrich_candidates(cands)   # 回填实时现价/涨跌，用于判定入场状态
    picks = _build_ambush_picks(cands)
    # 资金四维(暗盘/明盘 流入流出):复用 capital_flow._darkflow_cached 并发附加到每只 pick
    await _attach_capital_flow(picks)
    funnel["recommended"] = len(picks)
    has_buy_point = bool(picks)
    summary, op = _ambush_summary(picks)

    now = _dt.datetime.now()
    payload = {
        "generated_at": now.isoformat(),
        "date": _trade_date(now).isoformat(),
        "slot": _current_slot(now),
        "slot_label": _SLOT_CN.get(_current_slot(now), ""),
        "strategy": "ambush",
        "strategy_label": _STRATEGIES["ambush"],
        "no_buy_point": not has_buy_point,
        "market_summary": summary,
        "operation_strategy": op,
        "picks": picks,
        "candidate_count": funnel.get("gene", 0),
        "funnel": funnel,
    }
    await asyncio.to_thread(_hist5_for_picks, "ambush", payload["picks"])
    _save(payload, strategy="ambush")
    logger.info(
        f"ai_picks[ambush]: 漏斗 全市场{funnel['market_total']} → 过滤后(含老登){funnel['after_filter']} "
        f"→ 可评分{funnel['scored']} → 大阳基因{funnel['gene']} → 横盘/回吐{funnel['shape']} "
        f"→ 剔位置过高{funnel.get('position_rej', 0)}/半年高点过远{funnel.get('high_rej', 0)}"
        f"/翻倍主升{funnel.get('mainrise_rej', 0)} "
        f"→ 低位可埋伏{funnel['position']} → 剔已启动{funnel.get('launched_rej', 0)} "
        f"→ 可埋伏{funnel['selected']} → 产出{len(picks)}"
    )

    # 记录预测用于次日验证（走 levels 结算，与 probe/dip 一致）
    try:
        from quantforge.prediction.tracker import PredictionTracker
        PredictionTracker.record_picks(payload["picks"], date=payload["date"],
                                       pick_strategy="ambush")
    except Exception as e:
        logger.warning(f"ai_picks ambush: prediction recording failed: {e}")

    return payload


# ── Market data enrichment ─────────────────────────────────────────────────────

def _safe_float(v) -> float | None:
    try:
        f = float(v)
        return None if math.isnan(f) or math.isinf(f) else round(f, 4)
    except Exception:
        return None


async def _enrich_candidates(candidates: list[dict]) -> list[dict]:
    """Add latest price, change%, valuation to each candidate.

    Uses the project data-source facade (Tencent/iFinD) rather than efinance
    (EastMoney), which is intermittently blocked in this environment. The facade
    matches quotes by code, so there is no risk of column/row misalignment.
    """
    if not candidates:
        return candidates

    try:
        from quantforge.data.feed import datasource
        codes = [c["code"].zfill(6) for c in candidates if c.get("code")]

        q = await asyncio.to_thread(datasource.quotes, codes)

        for c in candidates:
            code = (c.get("code") or "").zfill(6)
            v = (q or {}).get(code)
            if not v:
                continue
            c["price"]      = _safe_float(v.get("price"))
            c["change_pct"] = _safe_float(v.get("change_pct"))
            c["high"]       = _safe_float(v.get("high"))
            c["low"]        = _safe_float(v.get("low"))
            c["pre_close"]  = _safe_float(v.get("last_close"))
            c["turnover"]   = _safe_float(v.get("turnover_pct"))
            c["amplitude"]  = _safe_float(v.get("amplitude_pct"))
            # Valuation — only fill when missing (screener data may be richer)
            if not c.get("pe"):
                c["pe"] = _safe_float(v.get("pe_ttm"))
            if not c.get("pb"):
                c["pb"] = _safe_float(v.get("pb"))
            if not c.get("market_cap"):
                c["market_cap"] = _safe_float(v.get("mcap_yi"))
    except Exception as e:
        logger.warning(f"ai_picks: realtime enrich failed: {e}")

    return candidates


# ── 概念逻辑素材：研报标题 + 行业 + 概念，喂给 AI 写「概念逻辑」三句话 ──────────────────
# 用户要求每只推荐都附 3 句话概念逻辑(可参考研报/调研纪要/韭研公社)+ 标注行业及最相关的
# 1-2 个概念。研报标题(stock_reports 表，全市场近一年已入库，见 [[project_report_library]])
# 是最可靠的「事实锚」——标题通常一句话点出投资逻辑(如「AI算力放量，光模块龙头量利齐升」)，
# 据此让 AI 提炼概念逻辑，规避凭训练记忆臆造。纯本地 DB 读，逐只取最近若干篇标题。
_RESEARCH_TITLE_LIMIT = 6   # 每只取最近多少篇研报标题作锚


def _attach_research_context(candidates: list[dict], cls: dict[str, dict]) -> None:
    """给每只候选挂 ``_research`` = {titles, industry, concepts}，作 AI 写概念逻辑的素材。

    研报标题取自 stock_reports(全市场入库)，行业/概念取自分类映射 ``cls``。原地修改 candidates。
    """
    from quantforge.data.storage import db_cache as _db
    for c in candidates:
        code6 = (c.get("code") or "").strip().zfill(6)
        info = cls.get(code6) or {}
        titles: list[str] = []
        seen: set[str] = set()
        try:
            for r in (_db.reports_get(code6, limit=30) or []):
                t = (r.get("title") or "").strip()
                if not t or t in seen:
                    continue
                seen.add(t)
                org = (r.get("org") or "").strip()
                titles.append(f"{t}（{org}）" if org else t)
                if len(titles) >= _RESEARCH_TITLE_LIMIT:
                    break
        except Exception:
            pass
        c["_research"] = {
            "titles": titles,
            "industry": info.get("sw_industry") or info.get("industry") or c.get("sector"),
            "concepts": info.get("concepts") or [],
        }


# ── Price-level reconciliation ──────────────────────────────────────────────────

# If the AI's buy price drifts more than this fraction from the live price, we
# treat its absolute levels as unreliable and rebuild them from the percentages.
_DRIFT_THRESHOLD = 0.30


def _authoritative_prices(codes: list[str]) -> dict[str, float]:
    """Fetch real-time prices via the project data-source facade (Tencent/iFinD).

    More reliable here than efinance (EastMoney), which is intermittently
    blocked in this environment. Returns {code(zfill6): price}.
    """
    if not codes:
        return {}
    try:
        from quantforge.data.feed import datasource
        q = datasource.quotes([c.zfill(6) for c in codes])
    except Exception as e:
        logger.warning(f"ai_picks: authoritative price fetch failed: {e}")
        return {}
    out: dict[str, float] = {}
    for code, v in (q or {}).items():
        p = _safe_float(v.get("price"))
        if p and p > 0:
            out[code.zfill(6)] = p
    return out


def _reconcile_price_levels(picks: list[dict]) -> None:
    """Rebuild buy/target/stop in-place when they drift too far from live price.

    Keeps the model's *intent* (target_pct / stop_pct) but re-anchors the
    absolute prices to the authoritative current price. If the percentages are
    missing, falls back to sensible defaults (+10% target, -7% stop) and a buy
    band straddling the current price.
    """
    if not picks:
        return
    codes = [p.get("code", "") for p in picks if p.get("code")]
    live = _authoritative_prices(codes)
    if not live:
        return

    for pick in picks:
        code = (pick.get("code") or "").zfill(6)
        cur = live.get(code)
        if not cur:
            continue
        # Always trust the authoritative live price for display/space calc.
        pick["price"] = cur

        buy = _safe_float(pick.get("buy_price"))
        if not buy or buy <= 0:
            continue
        drift = abs(buy - cur) / cur
        if drift <= _DRIFT_THRESHOLD:
            continue   # AI levels are in the right ballpark, leave them

        # Levels are off by too much — rebuild from percentages around live price.
        tgt_pct = _safe_float(pick.get("target_pct"))
        stp_pct = _safe_float(pick.get("stop_pct"))
        if tgt_pct is None or tgt_pct <= 0:
            tgt_pct = 10.0
        if stp_pct is None or stp_pct <= 0:
            stp_pct = 7.0

        pick["buy_price"] = round(cur, 2)
        pick["target_price"] = round(cur * (1 + tgt_pct / 100), 2)
        pick["stop_price"] = round(cur * (1 - stp_pct / 100), 2)
        pick["target_pct"] = round(tgt_pct, 1)
        pick["stop_pct"] = round(stp_pct, 1)
        pick["levels_adjusted"] = True
        logger.info(
            f"ai_picks: re-anchored {code} levels (buy {buy}→{pick['buy_price']}, "
            f"live {cur}, drift {drift:.0%})"
        )


# ── Capital flow enrichment (资金四维:暗盘/明盘 流入流出) ──────────────────────
# 为每只 pick 附加当日资金四维(复用 capital_flow._darkflow_cached,含 :v2 缓存与降级)。
# 仅 momentum/probe 调用;ultra 盘前竞价实时性优先不加。candidates 阶段拉逐笔不可行,
# 故不回喂 AI prompt -- 纯展示层增强,AI 选股逻辑不变。见 [[capital-flow-4way-module]]。
async def _attach_capital_flow(picks: list[dict], concurrency: int = 8) -> None:
    """给每只 pick 附加 ``capital_flow`` = {flow4, detected, level, score, msg, top_windows, truncated}。

    复用 ``capital_flow._darkflow_cached``(盘中120s/盘后86400s :v2 缓存 + 逐笔失败降级)。
    单只失败/超时跳过,不阻塞主流程(该 pick 不带 capital_flow,前端自动不渲染该块)。
    """
    if not picks:
        return
    from quantforge.api.routes.capital_flow import _darkflow_cached

    sem = asyncio.Semaphore(concurrency)

    async def _one(pick: dict) -> None:
        code = (pick.get("code") or "").strip()
        if not code:
            return
        async with sem:
            try:
                res = await asyncio.to_thread(_darkflow_cached, code)
            except Exception as e:
                logger.warning(f"ai_picks: capital_flow {code} failed: {e}")
                return
            df = res.get("darkflow") or {}
            meta = res.get("meta") or {}
            pick["capital_flow"] = {
                "flow4": df.get("flow4"),
                "detected": df.get("detected"),
                "level": df.get("level"),
                "score": df.get("score"),
                "msg": df.get("msg"),
                "top_windows": df.get("top_windows") or [],
                "truncated": meta.get("truncated"),
            }

    await asyncio.gather(*[_one(p) for p in picks])
    got = sum(1 for p in picks if p.get("capital_flow"))
    logger.info(f"ai_picks: capital_flow attached {got}/{len(picks)} picks")


# ── AI analysis ────────────────────────────────────────────────────────────────

_SYSTEM_PROMPT = """你是一位专业的A股技术派交易员，以"动能买卖点"为核心切入点选股，不依赖多因子策略命中。
你将收到一批已通过规则化动能模型扫描的候选股票，每只都附带：动能分(0-100)、动能状态(buy/hold/reduce/sell)、
动能方向(accelerating/rising/flat/falling)、RSI、以及由ATR锚定的买入价/止损价/目标价、盈亏比(rr)、支撑位/压力位、
最近一次动能买/卖信号，以及实时行情与估值(PE/PB)。

【四维动能（核心判据）】动能分由四个相互独立的维度交叉印证而来，每只候选都附「四维」明细，务必据此甄别：
  · 维度1 自身历史：当前动能相对它自己过去水位的高低（强势扩张/温和走强/走弱）。过热（自身极值）要警惕追高。
  · 维度2 与价格：动能与价格谁领先。「动能领先」=价格未充分反映、蓄势/底背离（偏多）；「顶背离」=价创新高动能没跟上（偏空，慎推）。
  · 维度3 与板块/大盘：相对**所属行业板块**(映射不到则相对沪深300大盘)的区间强弱，标签会注明基准名(如「vs电力行业」)。「跑赢」才是真强（板块里的领头羊），「跑输」多为随大流甚至板块拖后腿，优先级下调。
  · 维度4 反向动能：衰竭/反转压力（超买·动能掉头·放量长上影·MACD收敛）。压力「高」者即便动能分不低也要剔除或降级。

选股原则（务必遵守）：
1. 只选处在动能买点或买点临近的标的：动能状态为buy，或方向为rising/accelerating且动能分较高；
   动能转弱(reduce/sell/falling)的一律不推荐。**不要人为限制推荐数量(不是只选10只)——
   候选里所有仍处于有效买点的标的都要列入 picks，按动能强弱从好到坏排序、rank连续编号。**
2. **用四维动能交叉过滤**：优先「自身历史强势 + 动能领先价格 + 跑赢大盘 + 反向压力低」四维共振者；
   出现明显顶背离(维度2为负)或反向压力高(维度4)的，要么剔除、要么明确降级并在理由里点名风险。
3. 优先动能分高、盈亏比(rr)≥2、且未严重超买(RSI不过热)的标的。
4. 价位以候选数据里给出的动能买入价/止损价/目标价为基准，可微调但不要凭空虚构远离现价的价位。
5. 止损幅度不超过8%；给出明确的操作前置条件清单（满足全部条件才进场）。
6. 推荐理由必须围绕动能买卖点与四维动能展开（哪几维共振/是否跑赢大盘/有无背离与衰竭），辅以估值佐证。
7. **每只都必须给出 concept_logic（概念逻辑，恰好3句话）并标注 industry(所属行业) 与 key_concepts(最相关的1-2个概念)**：
   概念逻辑须基于候选数据附带的「行业/概念/近期研报标题」等事实展开（可参考研报、调研纪要、韭研公社口径），
   第①句点明公司主营与所处赛道的核心看点，第②句讲驱动逻辑/催化(结合所附研报标题或行业景气)，第③句讲其在该
   概念/行业中的地位或差异化。**只依据所附事实，无相关研报时就行业与概念稳健概括，严禁虚构数据或不存在的业务。**
   key_concepts 必须从候选所附「概念」列表里挑最相关的1-2个，不要自创概念名。

输出格式要求：严格返回JSON，不要任何markdown或其他文字，格式如下：
{
  "market_summary": "一句话描述今日A股市场整体环境和操作思路",
  "operation_strategy": "今日整体操作策略：进攻/均衡/防守，及理由",
  "picks": [
    {
      "rank": 1,
      "code": "股票代码（6位）",
      "name": "股票名称",
      "sector": "所属行业",
      "industry": "所属行业（取自候选所附行业）",
      "key_concepts": ["最相关概念1", "最相关概念2"],
      "concept_logic": "概念逻辑，恰好3句话：①主营与赛道核心看点 ②驱动逻辑/催化(参考所附研报标题/行业景气) ③在该概念或行业中的地位/差异化。仅依据所附行业·概念·研报事实，不得编造。",
      "reason": "推荐理由，2-3句话，以动能买卖点为切入：动能状态/方向+买点位置+量价/估值佐证",
      "signals": ["动能信号1", "动能信号2", "动能信号3"],
      "buy_price": 精确买入价如12.50,
      "stop_price": 精确止损价如11.80,
      "target_price": 精确目标价如14.20,
      "target_pct": 目标涨幅百分比数字如12.5,
      "stop_pct": 止损幅度百分比数字如5.0,
      "checklist": [
        "条件1: 价格回踩MA20且站稳",
        "条件2: 成交量相对前日缩量",
        "条件3: 大盘无系统性风险"
      ],
      "confidence": 置信度0-100整数,
      "risk_level": "低|中|高",
      "holding_period": "持有周期如1-2周"
    }
  ]
}
"""


_STATE_CN = {"buy": "买入", "hold": "持有", "reduce": "减仓", "sell": "卖出"}
_DIR_CN = {"accelerating": "加速向上", "rising": "上行", "flat": "走平", "falling": "下行"}


def _system_prompt(strategy: str) -> str:
    return _SYSTEM_PROMPT


def _fmt_dimensions(dims: dict) -> str:
    """把四维动能快照压成一段紧凑文字喂给 AI（含档位标签 + 数值）。

    例：四维[自身史:强势扩张(+62)·与价:动能领先(+28)·大盘:跑赢(+41)·反向压力:低(12)]
    """
    sh = dims.get("self_history") or {}
    mp = dims.get("mom_vs_price") or {}
    vm = dims.get("vs_market") or {}
    rv = dims.get("reverse") or {}

    def _seg(prefix: str, d: dict) -> str | None:
        lab = d.get("label")
        sc = d.get("score")
        if lab is None and sc is None:
            return None
        if sc is None:
            return f"{prefix}:{lab}"
        return f"{prefix}:{lab}({sc:+.0f})" if prefix != "反向压力" else f"{prefix}:{lab}({sc:.0f})"

    # 维度3 用实际基准名（行业名/大盘），让 AI 知道是「跑赢所属板块」还是「跑赢大盘」
    bench_name = vm.get("benchmark") or "大盘"
    segs = [
        _seg("自身史", sh),
        _seg("与价", mp),
        _seg(f"vs{bench_name}", vm),
        _seg("反向压力", rv),
    ]
    segs = [s for s in segs if s]
    return "四维[" + "·".join(segs) + "]" if segs else ""


def _synth_pick(c: dict, strategy: str = _DEFAULT_STRATEGY) -> dict:
    """把一只**规则扫描出的买点候选**直接转成 pick（AI 本轮未覆盖时回补）。

    规则扫描出的买点是「该不该推荐」的唯一真相，AI 只负责点评与排序。任何买点若被
    AI 主观剔除、长列表里遗漏、或所在批次整批生成失败被丢弃，都会在这里按规则化数据
    自动补入，保证「所有买点全展示、不被自动删减」。补入项打 ``ai_filled`` 标记，
    展示时排在 AI 已点评的之后、并在理由里说明是规则补入。
    """
    m = c.get("momentum") or {}
    score = m.get("score")
    state = m.get("state")
    direction = m.get("direction")
    head = "动能买点"
    dims = m.get("dimensions") or {}
    dim_txt = _fmt_dimensions(dims) if dims else ""
    ba = m.get("entry_bars_ago")
    when = ("今日首次买点" if ba == 0 else f"{ba}日前首次买点") if ba is not None else "近期买点"
    parts = [f"动能分{score}" if score is not None else None,
             f"状态{_STATE_CN.get(state, state or '')}" if state else None]
    if direction:
        parts.append(f"方向{_DIR_CN.get(direction, direction)}")
    detail = "、".join([p for p in parts if p])
    reason = (
        f"规则化{head}（{when}）：{detail}"
        + (f"；{dim_txt}" if dim_txt else "")
        + "。本轮 AI 精选未单独点评此股（候选过多分批评选时被遗漏，或该批次生成异常被跳过），"
        "已按规则化扫描结果自动补入以防买点被删减，请结合指标与个股风险自行确认后再决策。"
    )
    conf = int(round(min(95.0, max(50.0, _safe_float(score) or 60.0))))
    signals = [s for s in [
        f"动能分 {score}" if score is not None else None,
        f"方向{_DIR_CN.get(direction, direction)}" if direction else None,
        when,
    ] if s]
    return {
        "code": c.get("code", ""),
        "name": c.get("name", ""),
        "sector": c.get("sector") or "",
        # 概念逻辑(3 句)：AI 本轮未点评此股，据其 _research(研报标题+行业+概念)稳健概括，
        # 保证规则回补股也带概念逻辑(用户要求「所有股票」)。读时若仍空再由 _apply_classification 兜底。
        "concept_logic": _concept_logic_fallback(
            c.get("name", ""),
            (c.get("_research") or {}).get("industry", ""),
            (c.get("_research") or {}).get("concepts") or [],
            (c.get("_research") or {}).get("titles") or [],
        ),
        "reason": reason,
        "signals": signals,
        "buy_price": m.get("buy_price"),
        "stop_price": m.get("stop_price"),
        "target_price": m.get("target_price"),
        "target_pct": m.get("target_pct"),
        "stop_pct": m.get("stop_pct"),
        "checklist": [
            "回踩买入价附近、不破止损位再进场",
            "成交量配合、分时不破位",
            "大盘无系统性风险",
        ],
        "confidence": conf,
        "risk_level": "中",
        "holding_period": "1-2周",
        "price": c.get("price"),
        "change_pct": c.get("change_pct"),
        "pe": c.get("pe"),
        "pb": c.get("pb"),
        "momentum": m,
        "ai_filled": True,   # 标记：AI 本轮未覆盖、按规则扫描结果补入
    }


def _build_user_prompt(candidates: list[dict], has_buy_point: bool = True,
                       strategy: str = _DEFAULT_STRATEGY) -> str:
    today = _dt.date.today().strftime("%Y年%m月%d日")
    scan_desc = "已按动能买卖点扫描，按动能强弱排序"
    lines = [
        f"今日日期：{today}", "",
        f"候选股票数据（{scan_desc}）：", "",
    ]

    for i, c in enumerate(candidates, 1):
        code = c.get("code", "")
        name = c.get("name", "")
        price = c.get("price")
        change = c.get("change_pct")
        pe = c.get("pe")
        pb = c.get("pb")
        mktcap = c.get("market_cap")
        m = c.get("momentum", {})

        parts = [f"{i}. {code} {name}"]
        if price:
            parts.append(f"现价{price}")
        if change is not None:
            parts.append(f"涨跌{change:+.2f}%")
        if m.get("score") is not None:
            parts.append(f"动能分{m['score']}")
        if m.get("state"):
            parts.append(f"状态{_STATE_CN.get(m['state'], m['state'])}")
        if m.get("direction"):
            parts.append(f"方向{_DIR_CN.get(m['direction'], m['direction'])}")
        if m.get("rsi") is not None:
            parts.append(f"RSI{m['rsi']:.0f}")
        dims = m.get("dimensions") or {}
        if dims:
            parts.append(_fmt_dimensions(dims))
        ba = m.get("entry_bars_ago")
        if ba is not None:
            parts.append("今日首次买点" if ba == 0 else f"{ba}日前首次买点")
        if m.get("buy_price"):
            parts.append(f"建议买入{m['buy_price']}")
        if m.get("stop_price"):
            parts.append(f"止损{m['stop_price']}")
        if m.get("target_price"):
            parts.append(f"目标{m['target_price']}")
        if m.get("rr"):
            parts.append(f"盈亏比{m['rr']}")
        if m.get("support") and m.get("resistance"):
            parts.append(f"支撑{m['support']}/压力{m['resistance']}")
        if pe:
            parts.append(f"PE={pe}")
        if pb:
            parts.append(f"PB={pb}")
        if mktcap:
            parts.append(f"市值{mktcap:.0f}亿" if mktcap > 100 else f"市值{mktcap:.1f}亿")
        lines.append(" | ".join(parts))

        # 概念逻辑素材：行业 / 概念 / 近期研报标题（让 AI 据实写 concept_logic、挑 key_concepts）
        rc = c.get("_research") or {}
        ctx_bits = []
        if rc.get("industry"):
            ctx_bits.append(f"行业：{rc['industry']}")
        concepts = rc.get("concepts") or []
        if concepts:
            ctx_bits.append("概念：" + "、".join(concepts[:8]))
        if ctx_bits:
            lines.append("   " + " | ".join(ctx_bits))
        rtitles = rc.get("titles") or []
        if rtitles:
            lines.append("   近期研报：" + "；".join(rtitles))

    lines.append("")
    if has_buy_point:
        lines.append(
            f"以上共 {len(candidates)} 只候选，均已通过规则化动能扫描、动能状态为明确买点(buy)，"
            "且都是【近3个交易日内首次提示买入】的新买点(非持有多日的旧买点)，"
            "每只附「今日/N日前首次买点」标注与「四维[…]」动能明细。请结合四维动能(自身历史/与价格/与大盘/反向压力)"
            "为切入，将其中【所有】仍处于有效买点的标的【全部】纳入推荐，不要只取前10只、不要遗漏；"
            "按推荐优先级从好到坏排序，rank 从1开始连续编号。**排序优先级：四维共振(自身强势+动能领先价格+"
            "跑赢大盘+反向压力低)者靠前；出现顶背离(与价为负)或反向压力高者降级或剔除。** "
            "仅当某标的动能确已转弱(reduce/sell/falling)时才可剔除。价位以候选给出的动能买入价/止损价/目标价为基准。"
        )
    else:
        lines.append(
            f"【重要】今日全市场扫描后，没有任何标的处于明确动能买点。以上 {len(candidates)} 只"
            "仅是当前动能相对较强的【观察标的】，并非可立即进场的买点。"
            "请如实说明：在 market_summary 与 operation_strategy 中点明【今日无明确买点、建议以观察"
            "为主/轻仓试探】，并在每只的 reason 里说明它只是动能较强但尚未形成买点、需等待回踩或"
            "突破确认；checklist 第一条统一写明『等待动能转入明确买点后再考虑进场』。"
            "仍按动能强弱排序、rank 从1连续编号，但不要把它们包装成明确买点。"
        )
    lines.append(
        "另外：每只都必须输出 concept_logic(概念逻辑·恰好3句话) + industry(所属行业) + "
        "key_concepts(最相关的1-2个概念)。概念逻辑只依据上面每只所附的「行业/概念/近期研报」"
        "事实展开(可参考研报、调研纪要、韭研公社口径)，无相关研报的就行业与概念稳健概括，"
        "切勿编造数据或不存在的业务；key_concepts 必须从该只所附「概念」里挑，不要自创。"
    )
    return "\n".join(lines)


async def _call_ai_batch(candidates: list[dict], has_buy_point: bool = True,
                         strategy: str = _DEFAULT_STRATEGY) -> dict:
    """对**一批**候选调一次 AI，返回 ``{market_summary, operation_strategy, picks}``。

    map-reduce 中的「map」单元：每批独立成 prompt、独立解析，失败抛出由上层捕获
    （单批失败不连累其它批）。
    """
    from quantforge.api.ai_client import chat

    user_prompt = _build_user_prompt(candidates, has_buy_point=has_buy_point, strategy=strategy)

    raw = await chat(
        system=_system_prompt(strategy),
        user=user_prompt,
        max_tokens=16384,   # picks are no longer capped at 10 → allow a long list
        caller="ai_picks",
        timeout=600,        # 思考型模型(glm/kimi)关不掉思考：大 JSON 长列表 300s 不够，600s 留足余量
        disable_reasoning=True,  # glm5.2 推理默认开思考会占满 max_tokens 致 content 空(empty reply)
    )

    # 复用 research 里成熟的容错解析器：剥 markdown 围栏 + 修复中段缺陷 +
    # 回退到首个完整对象（专治思考型模型如 MiniMax 在 JSON 后又跟解释/二段 JSON
    # 导致裸 json.loads 报 "Extra data" 整段失败）。
    from quantforge.api.routes.research import _loads_lenient
    try:
        return _loads_lenient(raw)
    except Exception as e:
        logger.warning(f"ai_picks: 单批 JSON 解析失败({e})；原文前200: {raw.strip()[:200]!r}")
        raise


def _chunk(seq: list, n: int) -> list[list]:
    """把 ``seq`` 切成每块至多 ``n`` 个的若干块。"""
    return [seq[i:i + n] for i in range(0, len(seq), n)]


async def _call_ai(candidates: list[dict], has_buy_point: bool = True,
                   strategy: str = _DEFAULT_STRATEGY) -> dict:
    """Map-reduce 全量跑 AI：候选分批并发调用，汇总合并为单份结果。

    - **map**：把全部候选切成 ``_AI_BATCH_SIZE`` 一批，最多 ``_AI_BATCH_CONCURRENCY``
      批并发，各批独立产 picks；单批失败只丢这一批，不影响其它批。
    - **reduce**：合并所有批的 picks（按 code 去重），按 confidence→动能分排序，
      重新连续编号 rank。market_summary / operation_strategy 取首个成功批的，
      作为大盘环境与操作基调的代表。
    """
    batches = _chunk(candidates, _AI_BATCH_SIZE)
    logger.info(
        f"ai_picks: map-reduce 全量跑 AI —— {len(candidates)} 只候选切成 "
        f"{len(batches)} 批(每批≤{_AI_BATCH_SIZE})，并发 {_AI_BATCH_CONCURRENCY}"
    )

    sem = asyncio.Semaphore(_AI_BATCH_CONCURRENCY)

    async def _run_batch(idx: int, chunk: list[dict]) -> dict | None:
        async with sem:
            try:
                res = await _call_ai_batch(chunk, has_buy_point=has_buy_point, strategy=strategy)
                logger.info(
                    f"ai_picks: 批 {idx + 1}/{len(batches)} 完成 "
                    f"({len(chunk)} 候选 → {len(res.get('picks', []))} picks)"
                )
                return res
            except Exception as e:
                logger.warning(f"ai_picks: 批 {idx + 1}/{len(batches)} 失败，跳过：{e}")
                return None

    results = await asyncio.gather(
        *[_run_batch(i, c) for i, c in enumerate(batches)]
    )
    ok = [r for r in results if r]
    if not ok:
        raise RuntimeError("ai_picks: 所有批次均失败，无可用结果")

    # ── reduce：合并 picks（按 code 去重，保留先到的）+ 重排 + 重编号 ──
    merged: dict[str, dict] = {}
    for res in ok:
        for p in res.get("picks", []):
            code = str(p.get("code", "")).strip()
            if code and code not in merged:
                merged[code] = p

    picks = list(merged.values())

    def _rank_key(p: dict):
        conf = _safe_float(p.get("confidence")) or 0.0
        mscore = _safe_float((p.get("momentum") or {}).get("score")) or 0.0
        return (-conf, -mscore)

    picks.sort(key=_rank_key)
    for i, p in enumerate(picks, 1):
        p["rank"] = i

    head = ok[0]
    logger.info(
        f"ai_picks: reduce 合并 {len(ok)} 批 → {len(picks)} 只去重后 picks"
    )
    return {
        "market_summary": head.get("market_summary", ""),
        "operation_strategy": head.get("operation_strategy", ""),
        "picks": picks,
    }


# ── Generation pipeline ────────────────────────────────────────────────────────

def _empty_momentum_payload(strategy: str, funnel: dict) -> dict:
    """动能买点空状态：无「近3日买点」时返回，前端走 no_buy_point 文案。"""
    now = _dt.datetime.now()
    slot = _current_slot(now)
    f = dict(funnel or {})
    f["recommended"] = 0
    return {
        "generated_at": now.isoformat(),
        "date": _trade_date(now).isoformat(),
        "slot": slot,
        "slot_label": _SLOT_CN.get(slot, ""),
        "strategy": strategy,
        "strategy_label": _STRATEGIES.get(strategy, strategy),
        "no_buy_point": True,
        "market_summary": "今日无近3日首次买点，市场缺乏强动能标的，建议观望等待。",
        "operation_strategy": "",
        "picks": [],
        "candidate_count": 0,
        "funnel": f,
    }


# ── 补仓信号（addsig）：读 add_signal 后台循环的 KV 快照，映射成统一 payload ──

# ── 历史信号逐日涨幅（hist5）：历史出现信号后 D1..D5 每日涨幅，全部策略共用 ──

def _hist5_for_picks(strategy: str, picks: list[dict]) -> None:
    """给 picks 原地挂 hist5：该股历史上被本策略荐股过之后，第 1..5 个交易日
    每日涨幅（收盘对收盘）的平均值与上涨占比。无有效样本不挂该字段。

    「历史出现信号」口径 = predictions 表里该策略荐股过该股的历史日期（与验证页
    同源；今日刚记的因前瞻窗口未走满被自动剔除）。纯本地读（predictions +
    stock_kline），量级几十只 × 一次 K 线读；由各生成器在 _save 前调用，统计随
    payload 一起进缓存，读取路径零开销。聚合算法见 analysis.add_signal.daily_gain_stats。
    """
    if not picks:
        return
    from quantforge.data.storage import db_cache as _db
    from quantforge.analysis.add_signal import daily_gain_stats

    try:
        sig_map = _db.predictions_signal_dates(strategy)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"ai_picks[{strategy}]: hist5 历史信号日期查询失败: {exc}")
        return
    if not sig_map:
        return
    today = _dt.date.today().isoformat()
    for p in picks:
        code = str(p.get("code") or "").strip()
        sig_dates = sig_map.get(code) or []
        if not sig_dates:
            continue
        try:
            bars = _db.kline_load(code, "day", 300)
            bars = [b for b in bars if b.get("close") is not None]
            if len(bars) < 10:
                continue
            bars.sort(key=lambda b: str(b.get("datetime") or b.get("date") or ""))
            bdates = [str(b["datetime"])[:10] for b in bars]
            closes = [float(b["close"]) for b in bars]
            if bdates[-1] == today:  # 当日进行中 K 线不作结算价
                bdates, closes = bdates[:-1], closes[:-1]
            stat = daily_gain_stats(bdates, closes, sig_dates)
            if stat:
                p["hist5"] = stat
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"ai_picks[{strategy}] hist5 {code} 计算失败: {exc}")


def _addsig_pick_reason(it: dict) -> str:
    """补仓信号一句话理由：口径 + 近30日触发次数 + 信号日。"""
    n = len(it.get("history") or [])
    st = (it.get("signal_time") or "")[:10]
    text = "DX 动量补仓信号：创7日新低后动量修复、上穿均线"
    if n > 1:
        text += f"，近30个交易日第 {n} 次触发"
    if st:
        text += f"（信号日 {st}）"
    return text


def _addsig_payload_from_cache() -> dict:
    """补仓信号 -> 统一 AI 推荐 payload（read-through，不写 ai_picks JSON 缓存）。

    数据源是 add_signal 后台循环（盘中 2min/盘后 1h）写好的 KV 快照，这里只做
    毫秒级映射，绝不现算；缓存空 -> 过期旧值兜底 -> warming 占位（与
    add_signal.get_add_signals 的三级兜底一致）。价位口径见 add_signal._signal_for：
    买入=最新价，止损=近10个已完成交易日最低，目标=近60个已完成交易日最高
    （窗口不含信号当日，避免结算时入场即止损）。
    """
    from quantforge.data.storage import db_cache as _db
    from quantforge.api.routes.add_signal import _CACHE_KEY

    now_s = _dt.datetime.now().isoformat(timespec="seconds")
    disabled = os.environ.get("QF_NO_ADD_SIGNAL") == "1"
    p = None if disabled else (_db.get(_CACHE_KEY) or _db.get_stale(_CACHE_KEY))

    if not p or p.get("warming"):
        return {
            "generated_at": now_s, "date": _trade_date().isoformat(),
            "slot": "", "slot_label": "",
            "strategy": "addsig", "strategy_label": "补仓信号",
            "no_buy_point": True, "warming": True,
            "market_summary": "全市场补仓信号后台计算中（K 线库冷启动时首轮约 15-25 分钟）。",
            "operation_strategy": "对「今日触发」者按现价分批补仓；跌破近10日低点止损，反弹至近60日高点止盈。",
            "picks": [], "candidate_count": 0,
            "funnel": {"market_total": 0, "scored": 0, "recommended": 0},
            "updated_at": now_s, "total_universe": 0, "scanned": 0,
            "failed_count": 0, "today_count": 0, "recent_count": 0,
        }

    picks = []
    for i, it in enumerate(p.get("items") or []):
        sig = int(it.get("signal") or 0)
        st = (it.get("signal_time") or "")[:10]
        picks.append({
            "rank": i + 1,
            "code": it.get("code") or "",
            "name": it.get("name") or "",
            "reason": _addsig_pick_reason(it),
            "signals": it.get("signals") or (["补仓信号"] if sig == 1 else ["近7日触发"]),
            "buy_price": it.get("buy_price"),
            "stop_price": it.get("stop_price"),
            "target_price": it.get("target_price"),
            "price": it.get("price"),
            "change_pct": it.get("change_pct"),
            "pe": it.get("pe"),
            "pb": it.get("pb"),
            "signal": sig,
            "signal_time": it.get("signal_time") or "",
            "signal_history": it.get("history") or [],
            "hist5": it.get("hist5"),
            "risk_level": "中",
            "no_buy_point": sig != 1,
            "momentum": {
                "state": "buy" if sig == 1 else "hold",
                "status_label": "今日触发" if sig == 1 else (f"{st} 触发" if st else "近期触发"),
            },
        })

    today_count = int(p.get("today_count") or 0)
    return {
        "generated_at": p.get("updated_at") or now_s,
        "date": (p.get("updated_at") or now_s)[:10],
        "slot": "", "slot_label": "",
        "strategy": "addsig", "strategy_label": "补仓信号",
        "no_buy_point": today_count == 0,
        "warming": False,
        "market_summary": (
            f"全市场扫描 {p.get('scanned', 0)}/{p.get('total_universe', 0)} 只，"
            f"今日触发 {today_count} 只，近7日触发过 {p.get('recent_count', 0)} 只。"
        ),
        "operation_strategy": "对「今日触发」者按现价分批补仓；跌破近10日低点止损，反弹至近60日高点止盈；分批、不一次打满。",
        "picks": picks,
        "candidate_count": p.get("scanned", 0),
        "funnel": {
            "market_total": p.get("total_universe", 0),
            "scored": p.get("scanned", 0),
            "recommended": len(picks),
        },
        # addsig 专属统计（口径横幅用）
        "updated_at": p.get("updated_at") or now_s,
        "total_universe": p.get("total_universe", 0),
        "scanned": p.get("scanned", 0),
        "failed_count": p.get("failed_count", 0),
        "today_count": today_count,
        "recent_count": p.get("recent_count", 0),
    }


async def _generate(strategy: str = _DEFAULT_STRATEGY) -> dict:
    strategy = _norm_strategy(strategy)
    if _RUNNING.get(strategy):
        raise HTTPException(status_code=409, detail="AI分析正在进行中，请稍后刷新")
    _RUNNING[strategy] = True
    try:
        # ── 补仓信号：数据由 add_signal 后台循环维护，这里重算一轮供管理员手动刷新 ──
        if strategy == "addsig":
            from quantforge.api.routes import add_signal as _addsig_mod
            await _addsig_mod._compute_and_store()
            return await _enrich_classification(_addsig_payload_from_cache())

        # ── 超短量价：纯规则化、不走 AI（盘前竞价高频刷新，AI 不适用）──
        if strategy == "ultra":
            return await _generate_ultra()

        # ── 试盘线：纯规则化、不走 AI（近一个月内放量长上影+突破前期高点）──
        if strategy == "probe":
            return await _generate_probe()

        # ── 大跌抄底：纯规则化、不走 AI（近10日超跌+缩量止跌企稳，博超跌反弹）──
        if strategy == "dip":
            return await _generate_dip()

        # ── 低吸埋伏：纯规则化、不走 AI（大阳基因+横盘蓄势/涨幅回吐，埋伏等启动）──
        if strategy == "ambush":
            return await _generate_ambush()

        candidates, has_buy_point, funnel = await _collect_candidates(strategy)
        if not candidates:
            # 无「近3日买点」标的：返回空 picks + no_buy_point，前端显示空状态（不回退观察标的）
            empty = _empty_momentum_payload(strategy, funnel)
            _save(empty, strategy=strategy)
            return empty

        candidates = await _enrich_candidates(candidates)

        # 概念逻辑素材：研报标题 + 行业 + 概念（让 AI 据实写 3 句概念逻辑、标注行业及最相关概念）
        try:
            cls = await asyncio.to_thread(_build_code_classification)
            await asyncio.to_thread(_attach_research_context, candidates, cls)
        except Exception as e:
            logger.warning(f"ai_picks: 概念逻辑素材构建失败: {e}")

        ai_result = await _call_ai(candidates, has_buy_point=has_buy_point, strategy=strategy)

        # ── 防 AI 删减：规则扫描出的买点是「成员」唯一真相，AI 只负责点评+排序 ──
        # AI 可能主观剔除（顶背离/反向压力高）、长列表里遗漏、或某批整批失败被丢弃 →
        # 凡是买点候选未出现在 AI 产出里的，一律按规则化数据自动补入，保证「所有买点全展示」。
        # 仅在确有买点(has_buy_point)时回补；无买点兜底场景沿用原观察标的逻辑。
        if has_buy_point:
            picked = {str(p.get("code", "")).strip().lstrip("0")
                      for p in ai_result.get("picks", []) if p.get("code")}
            dropped = [c for c in candidates
                       if c.get("_entry")
                       and str(c.get("code", "")).strip().lstrip("0") not in picked]
            if dropped:
                ai_result.setdefault("picks", []).extend(
                    _synth_pick(c, strategy) for c in dropped)
                logger.info(
                    f"ai_picks[{strategy}]: AI 漏选回补 {len(dropped)} 只买点"
                    f"（{len(candidates)} 买点 → AI 点评 {len(picked)} → 补入 {len(dropped)}），保证买点不被删减"
                )

        # Merge actual price data back into picks
        # Build code map with multiple key variants (with/without leading zeros)
        code_map: dict[str, dict] = {}
        for c in candidates:
            code = c.get("code", "")
            if code:
                code_map[code] = c
                code_map[code.lstrip("0")] = c
                code_map[code.zfill(6)] = c
        for pick in ai_result.get("picks", []):
            pcode = pick.get("code", "")
            row = code_map.get(pcode) or code_map.get(pcode.lstrip("0")) or code_map.get(pcode.zfill(6))
            if row:
                # 用权威行业归属覆盖 AI 自填的 sector（AI 可能臆造行业名），供前端分板块筛选；
                # 映射不到行业的票仍保留 AI 文本作兜底。
                if row.get("sector"):
                    pick["sector"] = row["sector"]
                pick.setdefault("price", row.get("price"))
                pick.setdefault("change_pct", row.get("change_pct"))
                pick.setdefault("pe", row.get("pe"))
                pick.setdefault("pb", row.get("pb"))
                # carry the computed momentum snapshot (切入点依据)
                mom = row.get("momentum", {})
                pick["momentum"] = mom
                # seed executable levels from momentum when the model omits them
                if mom:
                    if not pick.get("buy_price") and mom.get("buy_price"):
                        pick["buy_price"] = mom["buy_price"]
                    if not pick.get("stop_price") and mom.get("stop_price"):
                        pick["stop_price"] = mom["stop_price"]
                    if not pick.get("target_price") and mom.get("target_price"):
                        pick["target_price"] = mom["target_price"]
                    if not pick.get("stop_pct") and mom.get("stop_pct"):
                        pick["stop_pct"] = mom["stop_pct"]
                    if not pick.get("target_pct") and mom.get("target_pct"):
                        pick["target_pct"] = mom["target_pct"]

        # Reconcile AI-generated price levels against the real-time price.
        # The model sometimes ignores the live price in the prompt and emits
        # buy/target/stop anchored to a remembered (stale) price level — off by
        # multiples. Pull authoritative quotes and rebuild levels when they
        # drift too far from the current price.
        _reconcile_price_levels(ai_result.get("picks", []))

        # 统一重排+重编号：AI 已点评的排在前（按置信度/评分），规则回补的(ai_filled)排在后，
        # 保证 rank 连续、不出现重复或断号（回补项无 rank）。
        picks = ai_result.get("picks", [])

        def _final_rank_key(p: dict):
            filled = 1 if p.get("ai_filled") else 0
            conf = _safe_float(p.get("confidence")) or 0.0
            mscore = _safe_float((p.get("momentum") or {}).get("score")) or 0.0
            return (filled, -conf, -mscore)

        picks.sort(key=_final_rank_key)
        for i, p in enumerate(picks, 1):
            p["rank"] = i
        ai_result["picks"] = picks

        # 资金四维(暗盘/明盘 流入流出):复用 capital_flow._darkflow_cached 并发附加到每只 pick
        await _attach_capital_flow(picks)

        # 无明确买点兜底标记：当天扫描不到真买点时，picks 是「动能较强观察标的」，
        # 而非可立即进场的买点 —— 在 payload 与每个 pick 上打标，前端据此提示。
        if not has_buy_point:
            for p in picks:
                p["no_buy_point"] = True

        # 不再截断产出：AI 选出多少全部保留（已按 confidence→动能分排序、rank 连续）。
        funnel["recommended"] = len(picks)   # AI 最终产出（漏斗末级）

        now = _dt.datetime.now()
        payload = {
            "generated_at": now.isoformat(),
            "date": _trade_date(now).isoformat(),
            "slot": _current_slot(now),
            "slot_label": _SLOT_CN.get(_current_slot(now), ""),
            "strategy": strategy,
            "strategy_label": _STRATEGIES.get(strategy, strategy),
            "no_buy_point": not has_buy_point,
            "market_summary": ai_result.get("market_summary", ""),
            "operation_strategy": ai_result.get("operation_strategy", ""),
            "picks": picks,
            "candidate_count": len(candidates),
            "funnel": funnel,   # 选股漏斗：全市场→过滤→可评分→买点→入选→产出
        }
        await asyncio.to_thread(_hist5_for_picks, strategy, payload["picks"])
        _save(payload, strategy=strategy)
        logger.info(f"ai_picks[{strategy}]: generated {len(payload['picks'])} picks")

        # Auto-record predictions for same-day verification
        try:
            from quantforge.prediction.tracker import PredictionTracker
            PredictionTracker.record_picks(payload["picks"], date=payload["date"],
                                           pick_strategy=strategy)
        except Exception as e:
            logger.warning(f"ai_picks: prediction recording failed: {e}")

        # Push notifications if ai_picks event is enabled
        try:
            from quantforge.notification.manager import NotificationManager, load_settings
            cfg = load_settings()
            if cfg.get("enabled") and cfg.get("events", {}).get("ai_picks", True):
                mgr = NotificationManager.from_settings()
                title, body = NotificationManager.format_ai_picks(payload)
                asyncio.create_task(mgr.notify(title, body))
        except Exception as e:
            logger.warning(f"ai_picks: notification failed: {e}")

        return payload
    finally:
        _RUNNING[strategy] = False


async def _generate_ultra() -> dict:
    """超短量价产出：缓存历史筛 → 实时今日涨幅校验 → 直接构建 picks（不走 AI）。

    调用方 ``_generate`` 已持有 ``_RUNNING['ultra']`` 标志并负责清理，这里不再管理。

    超短量价是「盘前竞价选股」：只在 9:20–9:25 窗口内实时扫描，结果冻结到最后一次
    (9:25)留存的那份。窗口外（盘中/收盘后/盘前更早）若再用 ``datasource.quotes`` 实时
    筛今日涨幅≥3%，会把盘中临时拉升的票误纳入（与竞价语义不符、数量虚高），故窗口外直接
    返回当日最后一份缓存；当日尚无缓存则给空结果，绝不用盘中价现场扫描。
    """
    now = _dt.datetime.now()
    if not _in_ultra_window(now):
        # 窗口外只读不写：ultra 仅 9:20–9:25 窗口内实时扫描落盘，窗口外绝不现扫（否则会用
        # 盘中/收盘涨幅扫出虚高数量的错误缓存）。直接返回 9:25 留存的 preopen 缓存
        # （_latest_today 已限定 ultra 只认 preopen）；当日尚无缓存则给空结果。
        cached = _latest_today("ultra")
        if cached:
            cached["from_cache"] = True
            return cached
        summary, op = _ultra_summary([])
        return {
            "generated_at": now.isoformat(),
            "date": _trade_date(now).isoformat(),
            "slot": _current_slot(now),
            "slot_label": _SLOT_CN.get(_current_slot(now), ""),
            "strategy": "ultra",
            "strategy_label": _STRATEGIES["ultra"],
            "no_buy_point": True,
            "market_summary": summary,
            "operation_strategy": op,
            "picks": [],
            "candidate_count": 0,
            "funnel": {},
        }

    cands, funnel = await _collect_ultra()
    cands = await _ultra_realtime_filter(cands)
    funnel["selected"] = len(cands)
    picks = _build_ultra_picks(cands)
    funnel["recommended"] = len(picks)
    has_buy_point = bool(picks)
    summary, op = _ultra_summary(picks)

    now = _dt.datetime.now()
    payload = {
        "generated_at": now.isoformat(),
        "date": _trade_date(now).isoformat(),
        "slot": _current_slot(now),
        "slot_label": _SLOT_CN.get(_current_slot(now), ""),
        "strategy": "ultra",
        "strategy_label": _STRATEGIES["ultra"],
        "no_buy_point": not has_buy_point,
        "market_summary": summary,
        "operation_strategy": op,
        "picks": picks,
        "candidate_count": funnel.get("buy_points", 0),
        "funnel": funnel,
    }
    await asyncio.to_thread(_hist5_for_picks, "ultra", payload["picks"])
    _save(payload, strategy="ultra")
    logger.info(
        f"ai_picks[ultra]: 漏斗 创业/科创{funnel['market_total']} → 剔ST{funnel['after_filter']} "
        f"→ 可评分{funnel['scored']} → 量能上穿+10日达标{funnel['buy_points']} "
        f"→ 今日涨幅≥3%{funnel['selected']} → 产出{len(picks)}"
    )

    # 记录预测用于次日验证（与其它策略一致）
    try:
        from quantforge.prediction.tracker import PredictionTracker
        PredictionTracker.record_picks(payload["picks"], date=payload["date"],
                                       pick_strategy="ultra")
    except Exception as e:
        logger.warning(f"ai_picks ultra: prediction recording failed: {e}")

    return payload


async def ultra_scalp_scanner():
    """盘前集合竞价超短量价滚动扫描：交易日 09:20–09:25 每 30s 重扫并覆盖当日缓存。

    纯规则、不走 AI，开销小；窗口外长睡。默认开，``QF_NO_ULTRA=1`` 关闭。
    """
    logger.info("ultra scalp scanner started (trading days 09:20-09:25, every 30s)")
    while True:
        try:
            now = _dt.datetime.now()
            hm = now.hour * 60 + now.minute
            in_window = now.weekday() < 5 and _ULTRA_WIN_START <= hm <= _ULTRA_WIN_END
            if in_window and not _RUNNING.get("ultra"):
                try:
                    await _generate("ultra")
                except Exception as e:
                    logger.warning(f"ai_picks ultra scan failed: {e}")
                await asyncio.sleep(_ULTRA_SCAN_INTERVAL)
            else:
                await asyncio.sleep(60)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.warning(f"ai_picks ultra scanner loop error: {e}")
            await asyncio.sleep(60)


# ── API endpoints ──────────────────────────────────────────────────────────────

def _load_current_slot(strategy: str = _DEFAULT_STRATEGY) -> dict | None:
    """精确加载「当前时段」该策略的缓存（用于判断本时段是否已生成）。"""
    f = _cache_path(_slot_key(strategy=strategy))
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return None


@router.get("/strategies")
async def list_strategies():
    """返回可用的荐股策略列表（前端 Tab 用）。"""
    return {"strategies": [{"key": k, "label": v} for k, v in _STRATEGIES.items()],
            "default": _DEFAULT_STRATEGY}


@router.get("/daily")
async def get_daily_picks(strategy: str = _DEFAULT_STRATEGY):
    """返回今天**最新一个时段**的荐股（缓存优先，一天两次：午盘/收盘后）。"""
    strategy = _norm_strategy(strategy)
    if strategy == "addsig":
        # 补仓信号走 read-through：数据由 add_signal 后台循环维护（盘中 2min），
        # 不写 ai_picks JSON 缓存，因此也没有历史时段列表（前端隐藏历史按钮）。
        return await _enrich_classification(_addsig_payload_from_cache())

    cached = _latest_today(strategy)
    if cached:
        cached["from_cache"] = True
        return await _enrich_classification(cached)

    # 今天还没有任何时段的荐股 —— 现场生成（同步，用户等待）
    return await _enrich_classification(await _generate(strategy))


@router.post("/refresh")
async def refresh_picks(background_tasks: BackgroundTasks, force: bool = False,
                        strategy: str = _DEFAULT_STRATEGY):
    """Force-regenerate today's picks in the background."""
    strategy = _norm_strategy(strategy)
    if _RUNNING.get(strategy):
        return {"status": "already_running", "message": "AI分析正在进行中"}

    if not force:
        # 只看「当前时段」是否已生成；跨到新时段(午盘→收盘后)应允许再生成一份
        cached = _load_current_slot(strategy)
        if cached:
            slot_cn = _SLOT_CN.get(_current_slot(), "本时段")
            return {"status": "fresh", "message": f"{slot_cn}推荐已是最新", "generated_at": cached.get("generated_at")}

    # ultra 是盘前竞价选股，只在 9:20–9:25 窗口内有效；窗口外重跑会用盘中/收盘涨幅扫出
    # 虚高数量的错误缓存。窗口外强制刷新直接短路返回 9:25 留存结果，不触发 _generate。
    if strategy == "ultra" and not _in_ultra_window():
        cached = _latest_today("ultra")
        return {
            "status": "fresh" if cached else "empty",
            "message": ("超短量价仅在盘前9:20-9:25扫描，当前展示9:25竞价定格结果"
                        if cached else "今日尚未到竞价窗口(9:20-9:25)，暂无超短量价结果"),
            "generated_at": cached.get("generated_at") if cached else None,
        }

    background_tasks.add_task(_generate, strategy)
    return {"status": "started", "message": "AI分析已在后台启动，约1分钟后刷新页面查看结果"}


@router.get("/status")
async def get_status(strategy: str = _DEFAULT_STRATEGY):
    """Return whether a generation is in progress and cache state."""
    strategy = _norm_strategy(strategy)
    if strategy == "addsig":
        # 补仓信号无 JSON 缓存，从 add_signal KV 快照读统计（管理后台展示用）
        from quantforge.data.storage import db_cache as _db
        from quantforge.api.routes.add_signal import _CACHE_KEY as _AS_KEY
        p = _db.get(_AS_KEY) or _db.get_stale(_AS_KEY) or {}
        return {
            "running": bool(_RUNNING.get(strategy)),
            "strategy": strategy,
            "has_today": bool(p),
            "slot": _current_slot(),
            "slot_label": _SLOT_CN.get(_current_slot(), ""),
            "has_current_slot": bool(p),
            "generated_at": p.get("updated_at"),
            "pick_count": len(p.get("items") or []),
            "today_count": p.get("today_count", 0),
            "kline_cached_codes": await asyncio.to_thread(_db.kline_code_count, "day", 40),
            "market_codes": await asyncio.to_thread(_db.quote_count),
        }
    cached = _latest_today(strategy)              # 当天最新一份（首页展示用）
    slot_cached = _load_current_slot(strategy)    # 当前时段是否已生成（决定能否再刷）
    # 全市场扫描覆盖度：已缓存 K 线的票数 / 快照全市场票数
    try:
        from quantforge.data.storage import db_cache as _db
        kline_codes = await asyncio.to_thread(_db.kline_code_count, "day", 40)
        market_codes = await asyncio.to_thread(_db.quote_count)
    except Exception:
        kline_codes = market_codes = 0
    return {
        "running": bool(_RUNNING.get(strategy)),
        "strategy": strategy,
        "has_today": cached is not None,
        "slot": _current_slot(),
        "slot_label": _SLOT_CN.get(_current_slot(), ""),
        "has_current_slot": slot_cached is not None,
        "generated_at": cached.get("generated_at") if cached else None,
        "pick_count": len(cached.get("picks", [])) if cached else 0,
        "kline_cached_codes": kline_codes,    # 全市场扫描可覆盖的票数
        "market_codes": market_codes,         # 快照全市场票数
    }


@router.post("/prewarm")
async def prewarm_market(background_tasks: BackgroundTasks, limit: int | None = None):
    """手动触发全市场 K 线预热（首轮灌库用，后台跑、立即返回）。

    可选 ``limit`` 限制只灌前 N 只（按快照顺序），用于快速验证。
    """
    from quantforge.api.routes.market import prewarm_market_klines

    async def _run():
        try:
            attempted, ok = await prewarm_market_klines(limit=limit)
            logger.info(f"ai_picks prewarm: warmed {ok}/{attempted} codes")
        except Exception as e:
            logger.warning(f"ai_picks prewarm failed: {e}")

    background_tasks.add_task(_run)
    return {"status": "started", "message": "全市场K线预热已在后台启动，进度见 /status 的 kline_cached_codes"}


@router.get("/history")
async def get_history(strategy: str | None = None):
    """List previously cached daily pick sets (可按 strategy 过滤)。"""
    return {"history": _list_history(strategy)}


@router.get("/history-date/{date_key}")
async def get_history_date(date_key: str):
    """返回指定时段或日期的缓存荐股。

    ``date_key`` 可为完整时段键(``2026-06-11_close``)或纯日期(``2026-06-11``，
    此时返回当天最新一个时段)。
    """
    from fastapi import HTTPException

    path = _cache_path(date_key)
    # 纯日期 → 取当天最新时段文件
    if not path.exists() and "_" not in date_key:
        candidates = sorted(
            _CACHE_DIR.glob(f"{date_key}_*.json"),
            key=lambda f: _SLOT_ORDER.get(_parse_key(f.stem)[1], 0),
        )
        if candidates:
            path = candidates[-1]
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"No picks found for {date_key}")
    try:
        return await _enrich_classification(json.loads(path.read_text(encoding="utf-8")))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/range")
async def get_range_picks(start: str, end: str, top_n: int = 10,
                          strategy: str | None = None) -> dict:
    """返回 ``[start,end]`` 区间内**每天 AI 选股的 TopN 并集**。

    遍历区间每个自然日,glob 当天缓存文件,取最新 slot 的 picks(已按 score 降序)
    前 ``top_n`` 个 code,全区间并集(保序去重)。该日无缓存则跳过。

    用于回测「区间内每天取前N只合并加入标的池」。
    """
    from fastapi import HTTPException

    if top_n < 1:
        top_n = 1
    want = _norm_strategy(strategy) if strategy else None
    try:
        d0 = _dt.date.fromisoformat(start)
        d1 = _dt.date.fromisoformat(end)
    except ValueError:
        raise HTTPException(status_code=400, detail="start/end 须为 YYYY-MM-DD")
    if d0 > d1:
        d0, d1 = d1, d0

    per_day: list[dict] = []
    union: list[str] = []
    seen: set[str] = set()
    cur = d0
    while cur <= d1:
        ds = cur.isoformat()
        # 当天所有缓存文件(含旧无时段纯日期文件),按 slot 升序
        files = sorted(
            _CACHE_DIR.glob(f"{ds}_*.json"),
            key=lambda f: _SLOT_ORDER.get(_parse_key(f.stem)[1], 0),
        )
        legacy = _cache_path(ds)
        if legacy.exists() and legacy not in files:
            files.append(legacy)
        # 最新 slot 优先,取首个有效 picks 的前 top_n
        picked: list[str] = []
        for f in reversed(files):
            _d, _slot, strat = _parse_key(f.stem)
            if want and strat != want:
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            picks = data.get("picks") or []
            picked = [(p.get("code") or "").strip().zfill(6)
                      for p in picks[:top_n] if (p.get("code") or "").strip()]
            if picked:
                break
        if picked:
            per_day.append({"date": ds, "codes": picked})
            for c in picked:
                if c not in seen:
                    seen.add(c)
                    union.append(c)
        cur += _dt.timedelta(days=1)

    if not union:
        raise HTTPException(status_code=404, detail=f"No picks found in [{start},{end}]")
    return {"codes": union, "per_day": per_day, "count": len(union),
            "strategy": want or "all"}
