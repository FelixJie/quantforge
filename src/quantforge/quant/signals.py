"""信号采集器:每个采集器产出某源的本日候选列表(ScoredCandidate)。

设计原则:
- **每源独立、失败降级**:任一采集器抛错返回 ``[]``,不阻塞流水线。
- **骨干由 screener 收窄** ~5400 -> top 50;momentum/trend/capital 只对这 50 只
  逐只精算(全市场逐只跑 darkflow 会很慢,见 capital_flow._darkflow_cached 注释)。
- **市场信号/基本面**是"提及"信号(二值),给该代码投一票,不参与打分绝对值。

所有采集器为 ``async``(内部重 IO 的走 ``asyncio.to_thread``)。输出统一形态见
``fusion.py`` 模块 docstring。
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

from loguru import logger

# 骨干选股器取多少候选(再由 momentum/trend/capital 精算)
_SCREENER_TOPN = 50
# 骨干画像:弹性成长。默认画像 45% 权重押低 PE/低 PB(价值股),会把银行/公用事业
# 灌满骨干池——它们波动太小,±12%/6% 的短窗口级别根本打不到,实测银行候选平均窗口
# 收益仅 +1.5%(非银行 +17%),纯占仓。量化流水线要的是"能动"的票,改为:
# 小市值 + 高换手 + 日内收位强势为主,轻配当日动量与估值兜底。
# (settle 实证:2026-08 历史 quant 预测,银行 n=4 avg +1.54%,非银行 n=36 avg +17.13%)
_SCREENER_PROFILE: dict = {
    "size": 0.20,          # 小市值(A股小盘效应,历史超额显著)
    "liquidity": 0.15,     # 换手率(活跃度,资金在场的必要条件;轻配防情绪股霸榜)
    "intraday_pos": 0.20,  # 日内收位强势(买方掌控,区间归一不追单日暴涨)
    "momentum": 0.10,      # 当日涨跌(轻配,防 N 字新股/单日暴涨诱惑)
    "value": 0.10,         # 估值(轻量兜底,防纯垃圾)
    "pb": 0.05,            # 净资产折价(一点账面安全垫)
    "graham": 0.00,
    "value_composite": 0.00,
    "large_cap": 0.00,
    "quality": 0.00,
    "float_ratio": 0.00,
}
# 弹性下限:日内振幅 <2.5% 的(银行/高速/公用典型 1-2%)直接出局
_SCREENER_MIN_AMPLITUDE = 2.5
# 市值下限(亿):剔壳股防操纵(实测盈利候选均 36亿+,壳股 20亿- 流动性差)
_SCREENER_MIN_MCAP_YI = 30.0
# 盈利下限:PE>=1 剔亏损股(PE 为负的情绪妖股占比过高,系统性地押注亏损
# 妖股是尾部风险,不是量化;亏损成长股仍可经 ai_picks 独立源入场)
_SCREENER_MIN_PE = 1.0
# momentum/trend/capital 精算上限(控时;darkflow 单股 3-15s,故更小)
_ENRICH_TOPN = 40
_CAPITAL_TOPN = 25
# AI 选股注入融合的取数上限(AI picks 已按 confidence 降序,取前 N 作源信号;
# 与 screener 50 对齐,避免数百只稀释共识)
_AI_PICKS_TOPN = 50
# 趋势入选门槛
_TREND_MIN_CONF = 55
# 动能近期买点窗口(天)
_MOMO_DAYS = 250
_BENCHMARK_CODE = "SH000300"

_CODE_RE = re.compile(r"(?:SH|SZ|sh|sz)?(\d{6})")


def _num(v: Any) -> float:
    """安全转 float;失败/None 返回 0.0。"""
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _extract_codes(obj: Any) -> list[str]:
    """递归从任意结构里捞出 6 位股票代码(去 8/4 开头的非 A 股)。"""
    found: list[str] = []
    seen: set[str] = set()

    def _walk(x: Any) -> None:
        if isinstance(x, str):
            for m in _CODE_RE.finditer(x):
                code = m.group(1)
                if code[0] in ("6", "0", "3"):  # 沪深 A 股
                    if code not in seen:
                        seen.add(code)
                        found.append(code)
        elif isinstance(x, dict):
            for v in x.values():
                _walk(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                _walk(v)

    _walk(obj)
    return found


# ──────────────────────────── 1. 选股打分骨干 ────────────────────────────

async def collect_screener(date_str: str) -> list[dict]:
    """全市场多因子打分(screener.run_screener),取 top 50 作为骨干候选集。

    用弹性成长画像(见 ``_SCREENER_PROFILE``):短窗口策略要的是能打到
    ±12%/6% 级别的票,低波动价值股(银行等)占名额只吃死收益。
    """
    from quantforge.screener.engine import run_screener, ScreenerConfig
    cfg = ScreenerConfig(
        top_n=_SCREENER_TOPN,
        factor_weights=_SCREENER_PROFILE,
        min_amplitude_pct=_SCREENER_MIN_AMPLITUDE,
        min_market_cap=_SCREENER_MIN_MCAP_YI,
        min_pe=_SCREENER_MIN_PE,
        exclude_special=True,
    )
    try:
        result = await run_screener(cfg)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"quant.signals: screener failed: {exc}")
        return []
    stocks = result.get("stocks") or []
    out = []
    for s in stocks:
        code = s.get("code")
        if not code:
            continue
        out.append({
            "code": code,
            "name": s.get("name", ""),
            "score": float(s.get("score") or s.get("score_pct") or 0.0),
            "sources": ["screener"],
            "price": s.get("price"),
            "industry": s.get("industry"),
            "market_cap": s.get("market_cap"),
            "change_pct": s.get("change_pct"),
            "levels": None,
            "meta": {"rank": s.get("rank"), "pe": s.get("pe"), "pb": s.get("pb")},
        })
    return out


# ──────────────────────────── 2. 动能买点 ────────────────────────────

def _load_benchmark_bars() -> list[dict]:
    """加载沪深300日K(缓存优先),作为四维动能维度3的大盘基准。取不到返回空。"""
    from quantforge.data.storage import db_cache as _db
    try:
        bars = _db.kline_load(_BENCHMARK_CODE, "day", _MOMO_DAYS)
        if bars:
            return bars
        # 缓存空则补拉(复用 market 路由的拉取)
        try:
            from quantforge.api.routes.market import _kline_fetch
            fetched = _kline_fetch(_BENCHMARK_CODE, "day", _MOMO_DAYS)
            if fetched:
                _db.kline_upsert(_BENCHMARK_CODE, "day", fetched)
                bars = _db.kline_load(_BENCHMARK_CODE, "day", _MOMO_DAYS)
        except Exception:
            pass
        return bars or []
    except Exception as exc:
        logger.debug(f"quant.signals: benchmark bars failed: {exc}")
        return []


async def collect_momentum(candidates: list[dict], benchmark_bars: list[dict] | None,
                           as_of: str | None = None) -> list[dict]:
    """对骨干候选逐只算四维动能,只保留有买点(buy_price/stop/target 齐全)的。

    复用 ``ai_picks._scan_momentum`` 同款 ``compute_momentum`` + current 快照读取。
    ``as_of``(YYYY-MM-DD)用于复盘:K线截断到该日,防止看到未来数据。
    """
    from quantforge.analysis.momentum import compute_momentum
    from quantforge.data.storage import db_cache

    bench = benchmark_bars if benchmark_bars is not None else await asyncio.to_thread(_load_benchmark_bars)
    out: list[dict] = []
    for c in candidates[:_ENRICH_TOPN]:
        code = c["code"]
        try:
            bars = await asyncio.to_thread(db_cache.kline_load, code, "day", _MOMO_DAYS)
            if as_of and bars:
                bars = [b for b in bars if b.get("date") <= as_of]
            if not bars or len(bars) < 30:
                continue
            mom = await asyncio.to_thread(compute_momentum, bars, None, bench, "大盘")
            cur = (mom or {}).get("current") or {}
            buy = cur.get("buy_price")
            stop = cur.get("stop_price")
            target = cur.get("target_price")
            if not (buy and stop and target):
                continue  # 无完整级别,不构成买点
            score = float(cur.get("score") or 0.0)
            sigs = (mom or {}).get("signals") or []
            out.append({
                "code": code,
                "name": c.get("name", ""),
                "score": score,
                "sources": ["momentum"],
                "price": float(buy),
                "industry": c.get("industry"),
                "market_cap": c.get("market_cap"),
                "change_pct": c.get("change_pct"),
                "levels": {
                    "buy": float(buy),
                    "stop": float(stop),
                    "target": float(target),
                },
                "meta": {
                    "state": cur.get("state"),
                    "direction": cur.get("direction"),
                    "rr": cur.get("rr"),
                    "rsi": cur.get("rsi"),
                    "last_signal": (sigs[-1] if sigs else None),
                },
            })
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"quant.signals: momentum {code} failed: {exc}")
    return out


# ──────────────────────────── 3. 趋势方向 ────────────────────────────

async def collect_trend(candidates: list[dict], benchmark_bars: list[dict] | None,
                        date_str: str, as_of: str | None = None) -> list[dict]:
    """对骨干候选逐只做前瞻趋势预测,保留 direction=up 且 confidence 达标的。

    ``as_of``(YYYY-MM-DD)用于复盘:K线截断到该日,防止看到未来数据。
    """
    from quantforge.analysis.trend_engine import predict_trend
    from quantforge.data.storage import db_cache

    bench = benchmark_bars if benchmark_bars is not None else await asyncio.to_thread(_load_benchmark_bars)
    out: list[dict] = []
    for c in candidates[:_ENRICH_TOPN]:
        code = c["code"]
        name = c.get("name", "")
        try:
            bars = await asyncio.to_thread(db_cache.kline_load, code, "day", _MOMO_DAYS)
            if as_of and bars:
                bars = [b for b in bars if b.get("date") <= as_of]
            if not bars or len(bars) < 30:
                continue
            fc = await asyncio.to_thread(predict_trend, code, name, "stock", bars, bench, date_str, None)
            if not fc:
                continue
            direction = fc.get("direction")
            conf = float(fc.get("confidence") or 0.0)
            if direction != "up" or conf < _TREND_MIN_CONF:
                continue
            levels = fc.get("levels") or {}
            out.append({
                "code": code,
                "name": name,
                "score": conf,
                "sources": ["trend"],
                "price": c.get("price"),
                "industry": c.get("industry"),
                "market_cap": c.get("market_cap"),
                "change_pct": c.get("change_pct"),
                "levels": {
                    "buy": levels.get("entry") or c.get("price"),
                    "stop": levels.get("stop"),
                    "target": levels.get("target"),
                } if (levels.get("stop") and levels.get("target")) else None,
                "meta": {
                    "direction": direction,
                    "confidence": conf,
                    "strength": fc.get("strength"),
                    "horizon_days": fc.get("horizon_days"),
                },
            })
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"quant.signals: trend {code} failed: {exc}")
    return out


# ──────────────────────────── 4. 资金暗盘 ────────────────────────────

async def collect_capital(candidates: list[dict]) -> list[dict]:
    """对骨干候选(取前25)查暗盘拆单,保留 detected 且 level>=中 的。

    darkflow 单股 3-15s 且不能全市场扫,故只对 screener top25 精算。
    """
    from quantforge.api.routes.capital_flow import _darkflow_cached

    out: list[dict] = []
    for c in candidates[:_CAPITAL_TOPN]:
        code = c["code"]
        try:
            res = await asyncio.to_thread(_darkflow_cached, code, False)
            df = (res or {}).get("darkflow") or {}
            if not df.get("detected"):
                continue
            level = df.get("level") or "低"
            if level not in ("中", "高"):
                continue
            score = float(df.get("score") or 0.0)
            out.append({
                "code": code,
                "name": c.get("name", ""),
                "score": score if score > 0 else 1.0,
                "sources": ["capital"],
                "price": c.get("price"),
                "industry": c.get("industry"),
                "market_cap": c.get("market_cap"),
                "change_pct": c.get("change_pct"),
                "levels": None,
                "meta": {
                    "level": level,
                    "direction": df.get("direction"),
                    "reasons": (df.get("reasons") or [])[:2],
                },
            })
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"quant.signals: capital {code} failed: {exc}")
    return out


# ──────────────────────────── 5. 市场信号(提及) ────────────────────────────

async def collect_market_sig() -> list[dict]:
    """同花顺当日强势股 + 北向净买标的,二值"提及"信号(统一分 1.0)。

    强势股走 ``signal_hub._ths_hot_stocks``(零鉴权 ~73ms);北向走东财数据中
    心龙虎榜/北向十大成交股。任一失败跳过,不影响其它。
    """
    from quantforge.api.routes import signal_hub

    codes: set[str] = set()
    # (a) 同花顺强势股
    try:
        hot = await asyncio.to_thread(signal_hub._ths_hot_stocks)
        for code in _extract_codes(hot):
            codes.add(code)
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"quant.signals: hot_stocks failed: {exc}")

    # (b) 东财龙虎榜(RPT_DAILYBILLBOARD_DETAILS 当日)
    try:
        rows = await asyncio.to_thread(
            signal_hub._eastmoney_datacenter,
            "RPT_DAILYBILLBOARD_DETAILS", "ALL", "", 50,
            "SECURITY_CODE", "-1",
        )
        for code in _extract_codes(rows):
            codes.add(code)
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"quant.signals: lhb failed: {exc}")

    return [{
        "code": code, "name": "", "score": 1.0, "sources": ["market_sig"],
        "price": None, "industry": None, "market_cap": None,
        "change_pct": None, "levels": None, "meta": {},
    } for code in codes]


# ──────────────────────────── 6. 基本面线索(提及) ────────────────────────────

async def collect_fundamental(date_str: str) -> list[dict]:
    """季报预增(quarterly) + 涨价归档(price_surge)当日标的,二值提及信号。

    两者都是已有的当日 AI 生成结果(文件/DB 缓存),这里只读不触发重活。
    """
    codes: set[str] = set()

    # (a) 季报预增:读 quarterly 文件缓存
    try:
        from quantforge.api.routes import quarterly as _q
        for strat in ("preincrease",):
            try:
                cache = _q._load_cache(strat)
            except Exception:
                cache = None
            for code in _extract_codes(cache):
                codes.add(code)
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"quant.signals: quarterly failed: {exc}")

    # (b) 涨价归档:读 price_surge 当日分析缓存
    try:
        from quantforge.api.routes import price_surge as _ps
        # price_surge 分析落 cache_entries, key 形如 price_surge:analysis:{date}
        from quantforge.data.storage import db_cache as _db
        for key in (f"price_surge:analysis:{date_str}", "price_surge:analysis"):
            try:
                row = _db.get(key, 86400)
            except Exception:
                row = None
            for code in _extract_codes(row):
                codes.add(code)
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"quant.signals: price_surge failed: {exc}")

    return [{
        "code": code, "name": "", "score": 1.0, "sources": ["fundamental"],
        "price": None, "industry": None, "market_cap": None,
        "change_pct": None, "levels": None, "meta": {},
    } for code in codes]


# ──────────────────────────── 汇总 ────────────────────────────

async def collect_ai_picks(date_str: str) -> list[dict]:
    """读 date_str 当天 AI 选股(momentum 策略)缓存,作为独立源注入融合。

    AI 选股是「全市场 -> 动能买点 -> AI 排序」的成品结果,这里只读缓存不重算
    (与 collect_fundamental 同为只读源)。用 confidence(兜底 momentum.score /
    rank 逆序)作该源分数;buy/stop/target 齐全时带真实 levels,使 AI 选股能被
    注册为可跟踪预测。任一异常返回 []。
    """
    try:
        from quantforge.api.routes import ai_picks as _ap
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"quant.signals: ai_picks import failed: {exc}")
        return []
    try:
        payload = await asyncio.to_thread(_ap._load_latest_for_date, date_str, "momentum")
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"quant.signals: ai_picks load failed: {exc}")
        return []
    if not payload:
        return []
    picks = (payload.get("picks") or [])[:_AI_PICKS_TOPN]
    out: list[dict] = []
    for p in picks:
        code = str(p.get("code", "")).strip()
        if not code:
            continue
        conf = _num(p.get("confidence"))
        mscore = _num((p.get("momentum") or {}).get("score"))
        rank = p.get("rank")
        score = conf or mscore or -(rank or 0)
        buy = _num(p.get("buy_price"))
        stop = _num(p.get("stop_price"))
        target = _num(p.get("target_price"))
        levels = ({"buy": buy, "stop": stop, "target": target}
                  if (buy and stop and target) else None)
        out.append({
            "code": code,
            "name": p.get("name", ""),
            "score": float(score),
            "sources": ["ai_picks"],
            "price": _num(p.get("price")) or None,
            "industry": p.get("industry"),
            "market_cap": p.get("market_cap"),
            "change_pct": p.get("change_pct"),
            "levels": levels,
            "meta": {"rank": rank, "confidence": conf or None},
        })
    return out


# AI物料链候选注入上限(链上行时取链内动量前 N 作提及)
_AI_MATERIALS_TOPN = 10


async def collect_ai_materials(date_str: str) -> list[dict]:
    """算力物料链成员(analysis/ai_materials),二值"提及"信号(只读库,毫秒级)。

    门控在 analysis 层(top_chain_members):仅当全链 20 日等权动量 > 0
    (上游涨价周期上行)才注入,取链内动量前 10;链下行返回 []。date_str
    未用(信号取最新一日快照,链动量本身已是日频)。
    """
    try:
        from quantforge.analysis import ai_materials as _am
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"quant.signals: ai_materials import failed: {exc}")
        return []
    try:
        members = await asyncio.to_thread(_am.top_chain_members, _AI_MATERIALS_TOPN)
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"quant.signals: ai_materials load failed: {exc}")
        return []
    return [{
        "code": str(m["code"]),
        "name": m.get("name", ""),
        "score": 1.0,
        "sources": ["ai_materials"],
        "price": m.get("close"),
        "industry": m.get("group"),
        "market_cap": None,
        "change_pct": m.get("chg1"),
        "levels": None,
        "meta": {"mom20": m.get("mom20"), "mom60": m.get("mom60"),
                 "group": m.get("group")},
    } for m in members]


async def collect_all(date_str: str) -> dict[str, list[dict]]:
    """并发跑全部采集器,返回 ``{源名: [ScoredCandidate]}``。

    顺序:先 screener(骨干),再用其候选精算 momentum/trend/capital;
    market_sig/fundamental/ai_picks/ai_materials 独立并发。任一源失败返回空列表。
    """
    screener = await collect_screener(date_str)
    benchmark = await asyncio.to_thread(_load_benchmark_bars)

    momentum_c, trend_c, capital_c, market_c, fund_c, ai_c, aim_c = await asyncio.gather(
        collect_momentum(screener, benchmark),
        collect_trend(screener, benchmark, date_str),
        collect_capital(screener),
        collect_market_sig(),
        collect_fundamental(date_str),
        collect_ai_picks(date_str),
        collect_ai_materials(date_str),
        return_exceptions=True,
    )
    # gather(return_exceptions=True) 保单源失败不全局挂
    by_source: dict[str, list[dict]] = {"screener": screener}
    for name, val in (("momentum", momentum_c), ("trend", trend_c),
                      ("capital", capital_c), ("market_sig", market_c),
                      ("fundamental", fund_c), ("ai_picks", ai_c),
                      ("ai_materials", aim_c)):
        by_source[name] = val if isinstance(val, list) else []
        if isinstance(val, Exception):
            logger.warning(f"quant.signals: {name} collector raised: {val}")
    return by_source
