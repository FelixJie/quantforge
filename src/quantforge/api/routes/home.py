"""首页看板聚合接口.

为首页新增的板块提供数据：
  - 涨幅排名         GET /home/gainers          —— 本地行情快照(stock_quote)
  - 1分钟涨速个股     GET /home/speed/stocks      —— 快照 + 滚动采样算 1 分钟涨速
  - 板块涨幅榜        GET /home/board-gainers     —— 概念(同花顺)/行业(新浪) 可切换
  - 板块1分钟涨速     GET /home/board-speed       —— 概念(同花顺)/行业(新浪) + 滚动采样
  - 每日两融数据      GET /home/margin            —— akshare 沪深市场两融汇总
  - 每日复盘(AI)      GET /home/review            —— 指数行情 + LLM

行情类一律走**本地已有数据源**(stock_quote 快照、同花顺概念指数、新浪行业)，不依赖
东财 push2(本地被代理劫持)，因此本地与线上 BCC 表现一致。涨速 = 当前价相对约 1 分钟前
一份采样的涨幅；采样落在 db_cache，冷启动头 1 分钟 / 收盘无波动时回退按涨幅排序，不空白。
自选股 / 增量信息(快讯) 复用既有 /watchlist /news 接口。
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import os
import re
import time as _time

from fastapi import APIRouter, Depends, Query
from loguru import logger

from quantforge.data.storage import db_cache as _db
from quantforge.data.feed.akshare_compat import resolve_ak_fn
from quantforge.api.routes.auth import get_current_user

router = APIRouter(prefix="/home", tags=["home"])


async def _cached(key: str, ttl: int, builder) -> dict:
    """先查缓存 → 拉取 → 失败回退旧值；统一外壳。"""
    hit = _db.get(key, ttl_seconds=ttl)
    if hit:
        return hit
    try:
        result = await asyncio.to_thread(builder)
        if result.get("items") or result.get("text"):
            _db.set(key, result, ttl_seconds=ttl, category="home")
            return result
    except Exception as exc:
        logger.debug(f"home {key} fetch failed: {exc}")
    stale = _db.get_stale(key)
    if stale:
        stale["stale"] = True
        return stale
    return {"items": [], "updated_at": None}


def _now() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


def _snapshot_rows(*, sort_by="change_pct", order="desc",
                   filter_type=None, limit=500, pages=1) -> list[dict]:
    """从本地 stock_quote 快照取行（可翻页拼接）。"""
    out: list[dict] = []
    for p in range(1, pages + 1):
        rows, _ = _db.quote_query(sort_by=sort_by, order=order,
                                  filter_type=filter_type, page=p, page_size=limit)
        if not rows:
            break
        out.extend(rows)
    return out


# 「1分钟涨速」滚动采样参数：
#   每 ~60s 把 cur 降为 prev 再写新 cur，故 prev 的年龄约 60–120s ≈ 1 分钟。
#   基准窗口取 [50, 600]s：50s 是 1 分钟采样刚成形的下限，>600s(10 分钟)视为陈旧
#   (午休/停盘后重连)直接弃用 → 回退按涨幅，避免拿一小时前的价当「1分钟前」。
_SPEED_ROTATE = 60
_SPEED_MIN_AGE = 50
_SPEED_MAX_AGE = 600


def _board_list(kind: str) -> list[dict]:
    """概念 / 行业板块列表（统一入口，供涨幅榜 & 涨速复用）。

    概念**只用同花顺概念指数**(ths_concept)：词条覆盖远比新浪概念全、且自带指数
    涨跌幅与领涨股。已落库则直接读库(秒回)，陈旧才现抓；不再回退新浪概念
    （概念页/预热器保鲜的 sector_boards 是唯一真源，避免首页与板块页概念词条不一致）。
    行业 = 同花顺行业(thshy 指数快照,与板块页/超跌页同一口径)，无快照回退新浪行业。
    返回元素统一含 node/name/change_pct/leader 字段。
    """
    from quantforge.api.routes import sector
    if kind == "concept":
        # 只读后台预热器保鲜的落库快照，不在用户请求里抓取(避免触发同花顺限频)；
        # 同花顺取不到时宁可空(落库快照兜底)，不掺新浪概念。
        boards = sector.cached_concept_boards()
        # 统一 node 键：同花顺板块用 code 作 node 供采样去重
        for b in boards:
            b.setdefault("node", b.get("code") or b.get("name"))
        return boards
    boards = sector._industry_boards_snapshot()
    if boards:
        # 同花顺行业快照无领涨股(指数快照口径):库内成分补算 leader/估值列
        boards = sector._enrich_ths_industry_valuation(boards)
        for b in boards:
            b.setdefault("node", b.get("code") or b.get("name"))
        return boards
    return sector._sina_industry_list() or []


def _rolling_speed(key: str, cur_vals: dict[str, float], kind: str) -> dict[str, float]:
    """滚动采样算「1分钟涨速」。维护两槽(prev/cur)，prev 约 1 分钟前。

    - kind="ratio": 速度 = (now-prev)/prev*100，用于个股价格。
    - kind="delta": 速度 = now-prev，用于板块涨跌幅(百分点变化)。
    返回 {code: speed}；无可用基准(冷启动头 1 分钟 / 午休停盘后基准过旧)时返回空，
    调用方回退按涨幅排序(前端标「暂按涨幅」)。

    停盘个股：其快照价不再变动，prev/cur 取到的是停盘前最后一笔，故速度≈0 被下方
    阈值剔除而不进涨速榜——等同「保留停盘前一分钟」基准、不污染榜单。
    """
    now = _time.time()
    st = _db.get_stale(key) or {}
    prev = st.get("prev")
    cur = st.get("cur")

    speeds: dict[str, float] = {}
    base = prev or cur            # 优先用更早的一份做 ~1 分钟基准
    if base and base.get("vals"):
        age = now - float(base.get("ts", 0))
        if _SPEED_MIN_AGE <= age <= _SPEED_MAX_AGE:
            bvals = base["vals"]
            for code, v in cur_vals.items():
                pv = bvals.get(code)
                if pv in (None, 0):
                    continue
                speeds[code] = (v - pv) / pv * 100.0 if kind == "ratio" else (v - pv)

    # 轮换：cur 缺失或已满 ~1 分钟 → cur 降为 prev，写入新 cur
    if not cur or (now - float(cur.get("ts", 0))) >= _SPEED_ROTATE:
        st["prev"] = cur or {"ts": now, "vals": cur_vals}
        st["cur"] = {"ts": now, "vals": cur_vals}
        _db.set(key, st, ttl_seconds=3600, category="home")

    # 丢弃近零速度：收盘/无波动/停盘时两次采样价格一致 → speed≈0，若原样返回会让
    # 调用方误判为「有实时涨速」并展示一片 +0.00%。剔除后空 dict 触发回退按涨幅。
    return {c: s for c, s in speeds.items() if abs(s) >= 0.005}


# ── 涨幅排名 ──────────────────────────────────────────────────────────────────
@router.get("/gainers")
async def get_gainers(top: int = Query(15, le=50)):
    def build():
        rows = _snapshot_rows(filter_type="gainers", limit=top)
        items = [{
            "code": r.get("code"), "name": r.get("name"),
            "price": r.get("price"), "change_pct": r.get("change_pct"),
            "speed": None,
        } for r in rows[:top]]
        return {"items": items, "updated_at": _db.quote_max_updated() or _now()}
    return await _cached(f"home_gainers_{top}", 30, build)


# ── 5分钟涨速·个股 ────────────────────────────────────────────────────────────
@router.get("/speed/stocks")
async def get_speed_stocks(top: int = Query(15, le=50)):
    def build():
        # 取流动性最好的 ~1000 只作为采样池（涨速领涨股基本都在活跃股内）。
        rows = _snapshot_rows(sort_by="turnover", order="desc", limit=500, pages=2)
        by_code = {r["code"]: r for r in rows if r.get("code")}
        cur = {c: r["price"] for c, r in by_code.items() if r.get("price")}
        speeds = _rolling_speed("home_speed_sample_stk", cur, "ratio")

        if speeds:
            ranked = sorted(speeds.items(), key=lambda kv: kv[1], reverse=True)[:top]
            items = [{
                "code": c, "name": by_code[c].get("name"),
                "price": by_code[c].get("price"),
                "change_pct": by_code[c].get("change_pct"),
                "speed": round(sp, 2),
            } for c, sp in ranked]
        else:
            # 冷启动 / 收盘无波动：回退按涨幅排序，至少不空白。
            rows.sort(key=lambda r: (r.get("change_pct") if r.get("change_pct") is not None else -1e9),
                      reverse=True)
            items = [{
                "code": r.get("code"), "name": r.get("name"),
                "price": r.get("price"), "change_pct": r.get("change_pct"),
                "speed": None,
            } for r in rows[:top]]
        return {"items": items, "updated_at": _db.quote_max_updated() or _now()}
    return await _cached(f"home_speed_stocks_{top}", 30, build)


# -- volume-price risk (turnover_rate + change_pct patterns) -----------------
# Based on local stock_quote snapshot: turnover_rate (volume) + change_pct
# (price) identify abnormal volume-price patterns and flag risk stocks. Pure
# local aggregation (no network / no kline), polled with the homepage, 30s cache.
# "放量" = turnover_rate at the market top (DESC head ~1000 active stocks) ->
# fair across large/small caps, no absolute threshold (avoids false positives
# from small-cap stocks' chronically high turnover). Within the active head,
# each stock gets its strongest label among 4 patterns:
#   dumping    放量下跌  ch<=-3  & tr>=3    资金恐慌出逃
#   top_heavy  天量大涨  ch>=6   & tr>=8    高位巨量, 追高/见顶
#   weak_limit 烂板风险  7<=ch<=9.8 & tr>=5 近涨停未封, 盘中开板
#   stagnant   放量滞涨  -2<=ch<=1.5 & tr>=5 量大价不涨, 主力派发/分歧
# Danger order: dumping > top_heavy > weak_limit > stagnant; within a type,
# sort by turnover_rate desc.
_VOL_RISK_ORDER = {"dumping": 0, "top_heavy": 1, "weak_limit": 2, "stagnant": 3}
_VOL_RISK_LABEL = {
    "dumping": "放量下跌", "top_heavy": "天量大涨",
    "weak_limit": "烂板风险", "stagnant": "放量滞涨",
}


def _classify_volume_risk(ch: float, tr: float) -> str | None:
    """Classify a volume-price risk pattern from change_pct ch(%) and
    turnover_rate tr(%). Returns None when no pattern hits.

    Order matters: judge the sharper dangers (dumping/top_heavy/weak_limit)
    before stagnant so a stock matching several conditions is not grabbed by
    the weaker label.
    """
    if ch <= -3 and tr >= 3:
        return "dumping"
    if ch >= 6 and tr >= 8:
        return "top_heavy"
    if 7 <= ch <= 9.8 and tr >= 5:
        return "weak_limit"
    if -2 <= ch <= 1.5 and tr >= 5:
        return "stagnant"
    return None


@router.get("/volume-risk")
async def get_volume_risk(top: int = Query(8, ge=1, le=20)):
    """量价风险提示: 本地快照换手率头部 + 涨跌幅形态识别, 4类风险各取 Top N, 30s 缓存."""

    def build():
        # turnover_rate head (放量 = relative market top); 2 pages ~1000 stocks
        rows = _snapshot_rows(sort_by="turnover_rate", order="desc",
                              limit=500, pages=2)
        by_type: dict[str, list[dict]] = {}
        for r in rows:
            name = (r.get("name") or "")
            if "ST" in name.upper() or "退" in name:
                continue
            ch = r.get("change_pct")
            tr = r.get("turnover_rate")
            if ch is None or tr is None:
                continue
            try:
                ch_f, tr_f = float(ch), float(tr)
            except (TypeError, ValueError):
                continue
            rtype = _classify_volume_risk(ch_f, tr_f)
            if not rtype:
                continue
            by_type.setdefault(rtype, []).append({
                "code": r.get("code"), "name": name,
                "price": r.get("price"), "change_pct": ch_f,
                "turnover_rate": round(tr_f, 2),
                "turnover": r.get("turnover"),
                "risk_type": rtype, "risk_label": _VOL_RISK_LABEL[rtype],
            })
        # per type: turnover_rate desc, take top N; then flatten by danger order
        items: list[dict] = []
        for rtype in sorted(by_type, key=lambda k: _VOL_RISK_ORDER[k]):
            batch = sorted(by_type[rtype], key=lambda x: x["turnover_rate"],
                           reverse=True)[:top]
            items.extend(batch)
        return {"items": items, "updated_at": _db.quote_max_updated() or _now()}

    return await _cached(f"home_volume_risk_{top}", 30, build)


# ── 1分钟涨速·板块（概念/行业 可切换）────────────────────────────────────────
@router.get("/board-speed")
async def get_board_speed(
    kind: str = Query("concept", enum=["concept", "industry"]),
    top: int = Query(12, le=30),
):
    """概念 / 行业板块 1 分钟涨速（按涨跌幅 1 分钟变化 = 百分点/分钟 降序）。

    概念用同花顺概念指数、行业用新浪，与涨幅榜同源；冷启动头 1 分钟回退按涨幅。
    """
    def build():
        boards = _board_list(kind)
        by_node = {b["node"]: b for b in boards if b.get("node")}
        cur = {n: b["change_pct"] for n, b in by_node.items()
               if b.get("change_pct") is not None}
        speeds = _rolling_speed(f"home_speed_sample_board_{kind}", cur, "delta")

        def _item(node, sp):
            b = by_node[node]
            return {
                "code": node, "name": b.get("name"),
                "change_pct": b.get("change_pct"),
                "speed": round(sp, 2) if sp is not None else None,
                "leader": b.get("leader") or None,
            }

        if speeds:
            ranked = sorted(speeds.items(), key=lambda kv: kv[1], reverse=True)[:top]
            items = [_item(n, sp) for n, sp in ranked]
        else:
            boards.sort(key=lambda b: (b.get("change_pct") if b.get("change_pct") is not None else -1e9),
                        reverse=True)
            items = [_item(b["node"], None) for b in boards[:top] if b.get("node")]
        return {"items": items, "updated_at": _now()}
    return await _cached(f"home_board_speed_{kind}_{top}", 30, build)


# ── 板块/概念涨幅榜（可切换）────────────────────────────────────────────────
@router.get("/board-gainers")
async def get_board_gainers(
    kind: str = Query("concept", enum=["concept", "industry"]),
    top: int = Query(12, le=30),
):
    """概念 / 行业板块涨幅榜（按涨跌幅降序）。

    概念用同花顺概念指数(词条全、自带涨幅与领涨)，行业走新浪；统一经 ``_board_list``。
    上游失败回退旧值，不空白。
    """
    def build():
        boards = [b for b in _board_list(kind) if b.get("change_pct") is not None]
        boards.sort(key=lambda b: b["change_pct"], reverse=True)
        items = [{
            "code": b.get("node"),
            "name": b.get("name"),
            "change_pct": b.get("change_pct"),
            "leader": b.get("leader") or None,
        } for b in boards[:top]]
        return {"items": items, "updated_at": _now()}
    return await _cached(f"home_board_gainers_{kind}_{top}", 60, build)


# ── 每日两融数据 ──────────────────────────────────────────────────────────────
@router.get("/margin")
async def get_margin():
    def build():
        import akshare as ak

        def _num(v) -> float:
            try:
                f = float(v)
                return 0.0 if f != f else f       # NaN → 0
            except (TypeError, ValueError):
                return 0.0

        out: list[dict] = []
        total_rz = total_rq = total_all = 0.0
        have = False

        # 近 N 个交易日两市合计余额，按日期聚合 → 前端画曲线。一次取满一年
        # (~250 交易日)，前端按 1月/3月/半年/1年 客户端切片，避免重复请求。
        SERIES_DAYS = 250
        by_date: dict[str, dict] = {}

        # 沪/深市场两融汇总：列 日期/融资余额/融券余额/融资融券余额，行按日期升序，
        # tail(1) 即最新交易日；整段尾部用于历史曲线。
        # 1.20.48 更名 stock_margin_sse_js/szse_js(列一致; 集思录源数据滞后约2周)。
        for market, fn in (("上交所", resolve_ak_fn("macro_china_market_margin_sh")),
                           ("深交所", resolve_ak_fn("macro_china_market_margin_sz"))):
            if fn is None:
                continue
            try:
                df = fn()
            except Exception as exc:
                logger.debug(f"margin {market} failed: {exc}")
                continue
            if df is None or df.empty:
                continue
            # 历史区段：逐日累加沪+深的余额到 by_date（只取尾部 N 日省内存）
            for rec in df.tail(SERIES_DAYS).to_dict("records"):
                day = str(rec.get("日期", "")).strip()
                if not day:
                    continue
                rzv = _num(rec.get("融资余额"))
                rqv = _num(rec.get("融券余额"))
                allvv = _num(rec.get("融资融券余额")) or (rzv + rqv)
                agg = by_date.setdefault(day, {"rz": 0.0, "rq": 0.0, "total": 0.0})
                agg["rz"] += rzv; agg["rq"] += rqv; agg["total"] += allvv

            # 最新交易日：当前卡片明细
            row = df.tail(1).iloc[0].to_dict()
            rz = _num(row.get("融资余额"))
            rq = _num(row.get("融券余额"))
            allv = _num(row.get("融资融券余额")) or (rz + rq)
            out.append({"market": market, "date": str(row.get("日期", "")),
                        "rz": rz, "rq": rq, "total": allv})
            total_rz += rz; total_rq += rq; total_all += allv; have = True

        if not have:
            return {"items": [], "updated_at": None}

        out.append({"market": "两市合计", "date": out[0].get("date", ""),
                    "rz": total_rz, "rq": total_rq, "total": total_all})

        # 两市合计曲线，按日期升序。沪深交易日历一致，逐日对齐即可。
        series = [
            {"date": d, "rz": v["rz"], "rq": v["rq"], "total": v["total"]}
            for d, v in sorted(by_date.items())
        ]
        return {"items": out, "series": series, "updated_at": _now()}

    # 两融为日度数据；缓存键按日切分，避免跨日命中旧值。盘中 30 分钟刷新一次，
    # 确保数据中心更新当日(T+1)余额后能尽快反映。
    key = f"home_margin_{_dt.date.today().isoformat()}"
    return await _cached(key, 30 * 60, build)


# ── 每日复盘（AI 生成，按日缓存）──────────────────────────────────────────────
@router.get("/review")
async def get_review():
    today = _dt.date.today().isoformat()
    key = f"home_review_{today}"
    hit = _db.get(key, ttl_seconds=12 * 3600)
    if hit:
        return hit

    from quantforge.api.routes.market import _fetch_index_quotes, _INDEX_LIST
    from quantforge.api import ai_client

    try:
        quotes = await asyncio.to_thread(_fetch_index_quotes)
        idx_lines = []
        for name, _code, _src, raw in _INDEX_LIST[:6]:
            q = quotes.get(raw) or {}
            pct = q.get("change_pct")
            if pct is not None:
                idx_lines.append(f"{name} {pct:+.2f}%")
        idx_text = "；".join(idx_lines) or "(指数数据暂缺)"

        system = ("你是一名A股资深复盘分析师。基于给定的主要指数当日涨跌，"
                  "用简洁专业的中文写一段每日复盘，120字以内，包含：今日市场情绪、"
                  "结构性特征(谁强谁弱)、对明日的简短提示。不要列表，不要免责声明。")
        user = f"今日主要指数表现：{idx_text}。请给出复盘。"
        text = await ai_client.chat(system, user, max_tokens=400, caller="home_review")

        result = {"text": (text or "").strip(), "indices": idx_lines,
                  "date": today, "updated_at": _now()}
        if result["text"]:
            _db.set(key, result, ttl_seconds=12 * 3600, category="home")
        return result
    except Exception as exc:
        logger.debug(f"home review failed: {exc}")
        stale = _db.get_stale(key)
        if stale:
            return stale
        return {"text": "", "indices": [], "date": today, "updated_at": None}


# ── 今日首次买入信号 ──────────────────────────────────────────────────────────
# 「首次买入」= 动能状态今天才由非买入翻转为 buy（signals 最后一根穿越落在最新交易日）。
# 与「当前处于 buy 持有中」区分：只挑**今天刚触发**的，避免把几天前买点的票混进来。
# 全市场扫描很重(对每只算 180 日动能)：只读 K 线缓存、无网络，asyncio 高并发跑 +
# 5 分钟缓存。空结果也写缓存(避免「今日确实无信号」时反复重扫)。
_FRESH_BUY_KEY = "home_fresh_buy"
_FRESH_BUY_TTL = 300
_fresh_buy_lock = asyncio.Lock()


async def _scan_fresh_buy() -> dict:
    from quantforge.api.routes.ai_picks import (
        _load_bars_cache_only, _safe_float as _sf, _mcap_to_yi,
        _MIN_TURNOVER_YI, _MOMO_CONCURRENCY,
    )
    from quantforge.analysis.momentum import compute_momentum, MomentumConfig

    cfg = MomentumConfig()

    # 1) 全市场池(快照分页) + 基础过滤(剔 ST/退/近涨停/僵尸股)
    pool: list[dict] = []
    page = 1
    while True:
        rows, total = _db.quote_query(page=page, page_size=500)
        if not rows:
            break
        for r in rows:
            code = (r.get("code") or "").strip()
            name = (r.get("name") or "")
            if not code or "ST" in name.upper() or "退" in name:
                continue
            ch = _sf(r.get("change_pct"))
            if ch is not None and ch >= 9.5:
                continue
            to = _sf(r.get("turnover"))
            if to is not None and to > 0 and to < _MIN_TURNOVER_YI * 1e8:
                continue
            pool.append(r)
        if len(pool) >= total or len(rows) < 500:
            break
        page += 1

    # 2) 只读缓存的全市场动能扫描(高并发、无网络)，筛出「今日首次买入」
    sem = asyncio.Semaphore(_MOMO_CONCURRENCY)

    async def _scan(r: dict) -> dict | None:
        code = (r.get("code") or "").strip()
        async with sem:
            bars = await asyncio.to_thread(_load_bars_cache_only, code)
        if not bars or len(bars) < 40:
            return None
        try:
            mom = compute_momentum(bars, cfg)
        except Exception:
            return None
        sigs = mom.get("signals") or []
        if not sigs:
            return None
        last = sigs[-1]
        last_bar_date = str(bars[-1].get("date") or "")
        # 今日首次买入：最后一个信号是 buy，且穿越日 == 该股最后一根 K 线日期
        if last.get("type") != "buy" or not last_bar_date:
            return None
        if str(last.get("date") or "") != last_bar_date:
            return None
        cur = mom.get("current") or {}
        return {
            "code": code,
            "name": r.get("name", ""),
            "price": _sf(r.get("price")),
            "change_pct": _sf(r.get("change_pct")),
            "signal_date": last_bar_date,
            "score": _sf(cur.get("score")),
            "buy_price": _sf(cur.get("buy_price")),
            "stop_price": _sf(cur.get("stop_price")),
            "target_price": _sf(cur.get("target_price")),
            "stop_pct": _sf(cur.get("stop_pct")),
            "target_pct": _sf(cur.get("target_pct")),
            "rr": _sf(cur.get("rr")),
            "market_cap": _mcap_to_yi(r.get("market_cap")),
        }

    scanned = await asyncio.gather(*[_scan(r) for r in pool])
    items = [x for x in scanned if x]
    items.sort(key=lambda x: -(x.get("score") or 0))   # 动能分高→低，强者优先
    logger.info(f"home/fresh-buy: 池 {len(pool)} 只 → 今日首次买入 {len(items)} 只")
    return {"items": items, "updated_at": _now()}


@router.get("/fresh-buy")
async def fresh_buy(top: int = Query(30, ge=1, le=100)):
    """今日首次触发买入信号的个股榜（全市场扫描，缓存 5 分钟）。"""
    hit = _db.get(_FRESH_BUY_KEY, ttl_seconds=_FRESH_BUY_TTL)
    if hit is None:
        # 锁内串行，避免并发请求同时触发多次全市场重扫
        async with _fresh_buy_lock:
            hit = _db.get(_FRESH_BUY_KEY, ttl_seconds=_FRESH_BUY_TTL)
            if hit is None:
                try:
                    hit = await _scan_fresh_buy()
                    _db.set(_FRESH_BUY_KEY, hit, ttl_seconds=_FRESH_BUY_TTL, category="home")
                except Exception as exc:
                    logger.warning(f"home/fresh-buy scan failed: {exc}")
                    hit = _db.get_stale(_FRESH_BUY_KEY) or {"items": [], "updated_at": None}
    items = (hit.get("items") or [])[:top]
    return {"items": items, "updated_at": hit.get("updated_at"),
            "count": len(hit.get("items") or [])}


# ── 大盘量价风险(全市场成交量量比 + 上证涨跌幅)──────────────────────────────────
# 根据大盘量价关系提示整体市场风险: 量=全市场成交量相对近5日均量(量比), 价=上证涨跌幅。
# 量比/较昨日: 历史量能取上证+深成+北证50 近7日成交量, 今日按交易时段已过占比预估全天,
# 避免盘中量比系统性偏低。akshare 两版接口列含义不同(1.20.44 更名 index_zh_daily_tx:
# volume=成交量股/amount=成交额元; 旧版 stock_zh_index_daily_tx: amount=成交量手), 统一归一到"手"。
# 历史拉取较重(三指数日K ~20s), 6h 缓存 + 锁内单飞; 实时成交量/成交额走腾讯 vals[36]/vals[37]。
# 纯本地计算 + 腾讯源, 不触东财(避线上被劫持坑)。
# 成交额口径: 上证指数=全沪市, 深证成指=全深市(与深证综指一致), 北证50≈北交所, 合计≈全市场。
_MK_VOL_HIST_KEY = "home:mkvol:hist:v3"
_MK_VOL_HIST_TTL = 6 * 3600
_mk_vol_lock = asyncio.Lock()


def _elapsed_ratio() -> float:
    """当前 A 股交易时段已过占比 [0,1]; 非交易时段返回 1(视今日为全天)。"""
    now = _dt.datetime.now()
    if now.weekday() >= 5:          # 周末
        return 1.0
    t = now.hour * 60 + now.minute
    morn_s, morn_e = 9 * 60 + 30, 11 * 60 + 30
    aft_s, aft_e = 13 * 60, 15 * 60
    if t < morn_s or t > aft_e:     # 盘前 / 收盘后
        return 1.0
    if t <= morn_e:
        elapsed = t - morn_s
    elif t < aft_s:
        elapsed = 120               # 午休: 上午全程
    else:
        elapsed = 120 + (t - aft_s)
    ratio = elapsed / 240.0
    return ratio if ratio > 0.05 else 1.0   # 开盘前几分钟避免除零放大


def _fetch_mkvol_hist() -> dict | None:
    """近7日全市场(沪+深+北证50)成交量(手)。akshare 新旧接口列含义不同, 统一归一到"手":
    新版 index_zh_daily_tx(1.20.44+): volume=成交量(股) -> /100; amount=成交额(元)勿用;
    旧版 stock_zh_index_daily_tx:     amount=成交量(手)。
    返回 {avg5: 近5个已完成交易日平均, prev: 上一交易日全天, today_date}; 失败 None。"""
    import akshare as ak
    series: dict[str, float] = {}   # date -> 全市场合计(手)
    for sym in ("sh000001", "sz399001", "bj899050"):
        df = None
        for fn_name in ("index_zh_daily_tx", "stock_zh_index_daily_tx"):  # 新名优先, 旧名兜底
            try:
                df = getattr(ak, fn_name)(symbol=sym)
                break
            except Exception as exc:
                logger.debug(f"mkvol hist {sym} via {fn_name} failed: {exc}")
        if df is None or df.empty:
            return None
        if "volume" in df.columns:       # 新版: volume=股
            vol_col, scale = "volume", 0.01
        elif "amount" in df.columns:     # 旧版: amount=手
            vol_col, scale = "amount", 1.0
        else:
            return None
        for _, r in df.tail(9).iterrows():
            d = str(r.get("date", ""))[:10]
            try:
                vol = float(r.get(vol_col) or 0) * scale
            except (TypeError, ValueError):
                continue
            if d:
                series[d] = series.get(d, 0.0) + vol
    if len(series) < 3:
        return None
    dates = sorted(series.keys())
    today_iso = _dt.date.today().isoformat()
    if dates[-1] == today_iso:      # 盘中/收盘后: 末行为今日
        window, prev_vol = dates[:-1][-5:], series[dates[-2]]
    else:                           # 盘前/周末(缓存末行非今日): 末行即最新完成日
        window, prev_vol = dates[-5:], series[dates[-1]]
    avg5 = sum(series[d] for d in window) / len(window) if window else 0.0
    return {"avg5": avg5, "prev": prev_vol, "today_date": dates[-1]}


async def _ensure_mkvol_hist() -> dict | None:
    """6h 缓存的历史量能; 缺失则锁内拉取(约20s), 并发不重复拉。"""
    hit = _db.get(_MK_VOL_HIST_KEY, ttl_seconds=_MK_VOL_HIST_TTL)
    if hit:
        return hit
    async with _mk_vol_lock:
        hit = _db.get(_MK_VOL_HIST_KEY, ttl_seconds=_MK_VOL_HIST_TTL)
        if hit:
            return hit
        try:
            hist = await asyncio.to_thread(_fetch_mkvol_hist)
            if hist:
                _db.set(_MK_VOL_HIST_KEY, hist, ttl_seconds=_MK_VOL_HIST_TTL, category="home")
                return hist
        except Exception as exc:
            logger.warning(f"mkvol hist fetch failed: {exc}")
    return _db.get_stale(_MK_VOL_HIST_KEY)


def _fetch_market_volume() -> dict | None:
    """全市场(沪+深+北证50)实时成交量(手)与成交额(元), 腾讯 vals[36]/vals[37]; 失败 None。"""
    from quantforge.api.routes.market import _http_get
    data = _http_get("qt.gtimg.cn/q=sh000001,sz399001,bj899050", referer="https://gu.qq.com/")
    vol = amt = 0.0
    for line in data.strip().split(";"):
        if '"' not in line or "=" not in line:
            continue
        vals = line.split('"')[1].split("~")
        if len(vals) < 38:
            continue
        try:
            vol += float(vals[36])          # 成交量(手)
            amt += float(vals[37]) * 1e4    # 成交额(万元) -> 元
        except (ValueError, IndexError):
            continue
    return {"vol": vol, "amt": amt} if vol else None


def _classify_market_vol_risk(ratio: float, ch: float) -> dict:
    """量比 ratio + 大盘涨跌幅 ch(%) -> {level, label, desc}。
    level: high(红)/mid(橙)/low(绿)/watch(灰)。"""
    if ratio >= 1.8 and ch >= 0.8:
        return {"level": "high", "label": "天量大涨·见顶风险",
                "desc": "成交量急剧放大伴随大涨, 高位天量常见顶, 警惕追高派发。"}
    if ratio >= 1.2 and ch <= -0.5:
        return {"level": "high", "label": "放量下跌·风险加剧",
                "desc": "量增价跌, 资金恐慌出逃, 短期注意规避。"}
    if ratio >= 1.2 and -0.3 <= ch <= 0.5:
        return {"level": "mid", "label": "放量滞涨·冲高乏力",
                "desc": "成交放大但指数不涨, 量价背离, 警惕冲高回落。"}
    if ratio >= 1.0 and ch <= -0.3:
        return {"level": "mid", "label": "量价齐跌·放量杀跌",
                "desc": "放量下跌, 抛压释放中, 等待企稳。"}
    if ratio <= 0.8 and ch >= 0.5:
        return {"level": "mid", "label": "缩量上涨·上涨乏力",
                "desc": "价升量缩, 上涨缺量能支撑, 警惕虚涨回落。"}
    if ratio <= 0.8 and ch <= -0.3:
        return {"level": "low", "label": "缩量调整·健康洗盘",
                "desc": "缩量下跌, 抛压不重, 多为洗盘, 关注企稳机会。"}
    if ratio >= 1.0 and ch >= 0.5:
        return {"level": "low", "label": "量价齐升·健康偏多",
                "desc": "放量上涨, 量价配合良好, 趋势健康。"}
    return {"level": "watch", "label": "平量盘整·观望",
            "desc": "量价平稳, 方向不明, 维持观望。"}


@router.get("/market-volume-risk")
async def get_market_volume_risk():
    """大盘量价风险: 全市场成交量比 + 上证涨跌幅 -> 风险等级与提示。5分钟缓存。
    附带: 全市场成交额(亿) / 今日预期全天成交额(亿) / 较上一交易日 ±%。"""
    ck = "home:mkvol:risk:v3"
    hit = _db.get(ck, ttl_seconds=300)
    if hit:
        return hit
    try:
        from quantforge.api.routes.market import _fetch_index_quotes
        # 1) 历史量能(6h缓存, 首次约20s, 缺失返回 None -> 量比空, 前端显示预热中)
        hist = await _ensure_mkvol_hist()
        # 2) 今日实时全市场成交量(手)+成交额(元, 腾讯 vals[36]/vals[37])
        raw = await asyncio.to_thread(_fetch_market_volume)
        today_vol_raw = raw["vol"] if raw else None
        today_amt_yuan = raw["amt"] if raw else None
        today_volume = round(today_vol_raw / 1e8, 2) if today_vol_raw is not None else None
        today_amount_yi = round(today_amt_yuan / 1e8) if today_amt_yuan else None
        # 3) 大盘涨跌幅(上证)
        quotes = await asyncio.to_thread(_fetch_index_quotes)
        ch = (quotes.get("sh000001") or {}).get("change_pct")

        er = _elapsed_ratio()
        ratio = vs_prev_pct = expected_yi = None
        est_full = None
        if hist and hist.get("avg5") and today_vol_raw:
            est_full = today_vol_raw / er if 0 < er < 1 else today_vol_raw
            ratio = round(est_full / hist["avg5"], 2)
        # 较昨日: 预估全天量 vs 上一交易日全天量(量口径, 同源同单位)
        if hist and hist.get("prev") and est_full:
            vs_prev_pct = round((est_full / hist["prev"] - 1) * 100, 1)
        # 今日预期全天成交额: 累计成交额按已过交易时段占比外推; 收盘后=实际全天
        if today_amt_yuan:
            expected_yi = round(today_amt_yuan / er / 1e8) if 0 < er < 1 else today_amount_yi

        if ratio is not None and ch is not None:
            verdict = _classify_market_vol_risk(ratio, ch)
        else:
            verdict = {"level": "watch", "label": "量能数据加载中",
                       "desc": "历史量能预热中, 稍后刷新查看。"}

        result = {
            "level": verdict["level"], "label": verdict["label"], "desc": verdict["desc"],
            "ratio": ratio,
            "today_volume": today_volume,        # 亿手(兼容旧前端)
            "today_amount_yi": today_amount_yi,  # 全市场成交额(亿)
            "expected_yi": expected_yi,          # 今日预期全天成交额(亿)
            "vs_prev_pct": vs_prev_pct,          # 预估全天 vs 上一交易日 ±%
            "index_change_pct": ch,
            "updated_at": _now(),
        }
        _db.set(ck, result, ttl_seconds=300, category="home")
        return result
    except Exception as exc:
        logger.debug(f"market-volume-risk failed: {exc}")
        stale = _db.get_stale(ck)
        if stale:
            return stale
        return {"level": "watch", "label": "暂不可用", "desc": "",
                "ratio": None, "today_volume": None,
                "today_amount_yi": None, "expected_yi": None, "vs_prev_pct": None,
                "index_change_pct": None, "updated_at": None}


# ── 全市场量能预聚合(仪表盘量能曲线)──────────────────────────────────────────
# 数据源与 _fetch_mkvol_hist 同源(沪+深+北证50 日K), 但保留完整序列: 新版接口
# volume=股/amount=成交额元, 旧版 amount=成交量手(无成交额)。统一归一到"手"。
# 架构(2026-11-24): 后台调度器「提前聚合」落库 market_vol_daily / market_vol_intraday,
# 看板读库秒回; 不再懒拉取。
#   盘中每半小时(9:30-11:30/13:00-15:00) + 手动刷新 → 记今日盘中点(intraday 表, 只留当天);
#   16:00 盘后 → 每日趋势的正式快照(写 daily 表今日行);
#   09:00 盘前 / 22:00 盘后 / 周末每天一次 → 只刷新不新增(历史 upsert 幂等自愈)。
# 盘中部分量绝不写 daily 表(now<15:30 时今日行不落), 防止半日量毒化趋势。
_MKVOL_AGG_META_KEY = "home:mkvol:agg:meta:v1"
_mkvol_state = {"running": False, "fired_date": None, "fired": set(), "manual_task": None}


def _fetch_mkvol_daily_hist(days: int = 130) -> list[dict] | None:
    """全市场日频量能序列(升序): [{date, vol_hand, amt_yuan, sh_close}]; 失败 None。"""
    import akshare as ak
    vol_by_date: dict[str, float] = {}
    amt_by_date: dict[str, float] = {}
    sh_close: dict[str, float] = {}
    for sym in ("sh000001", "sz399001", "bj899050"):
        df = None
        for fn_name in ("index_zh_daily_tx", "stock_zh_index_daily_tx"):  # 新名优先, 旧名兜底
            try:
                df = getattr(ak, fn_name)(symbol=sym)
                break
            except Exception as exc:
                logger.debug(f"mkvol daily {sym} via {fn_name} failed: {exc}")
        if df is None or df.empty:
            return None
        if "volume" in df.columns:       # 新版: volume=股, amount=成交额(元)
            vol_col, scale = "volume", 0.01
            amt_col = "amount" if "amount" in df.columns else None
        elif "amount" in df.columns:     # 旧版: amount=手, 无成交额
            vol_col, scale = "amount", 1.0
            amt_col = None
        else:
            return None
        for _, r in df.tail(days).iterrows():
            d = str(r.get("date", ""))[:10]
            if not d:
                continue
            try:
                vol_by_date[d] = vol_by_date.get(d, 0.0) + float(r.get(vol_col) or 0) * scale
            except (TypeError, ValueError):
                pass
            if amt_col:
                try:
                    amt_by_date[d] = amt_by_date.get(d, 0.0) + float(r.get(amt_col) or 0)
                except (TypeError, ValueError):
                    pass
            if sym == "sh000001":
                try:
                    sh_close[d] = float(r.get("close") or 0)
                except (TypeError, ValueError):
                    pass
    dates = sorted(set(vol_by_date) & set(sh_close))
    return [{"date": d, "vol_hand": vol_by_date[d],
             "amt_yuan": amt_by_date.get(d), "sh_close": sh_close[d]} for d in dates]


def _mkvol_derived(rows: list[dict]) -> list[dict]:
    """原始日K序列 -> 派生指标(升序): 成交额(亿)/成交量(亿手)/量比(当日量÷前5日均量)/
    较昨日±%/上证涨跌幅。今日(若有)为部分口径, 由调用方决定去留。"""
    out: list[dict] = []
    for i, r in enumerate(rows):
        window = [x["vol_hand"] for x in rows[max(0, i - 5):i]]
        ratio = (round(r["vol_hand"] / (sum(window) / len(window)), 3)
                 if len(window) == 5 and sum(window) > 0 else None)
        vs_prev = (round((r["vol_hand"] / rows[i - 1]["vol_hand"] - 1) * 100, 1)
                   if i and rows[i - 1]["vol_hand"] else None)
        out.append({
            "date": r["date"],
            "amount_yi": round(r["amt_yuan"] / 1e8) if r.get("amt_yuan") else None,
            "volume_yi": round(r["vol_hand"] / 1e8, 1),
            "ratio": ratio,
            "vs_prev_pct": vs_prev,
            "sh_chg": (round((r["sh_close"] / rows[i - 1]["sh_close"] - 1) * 100, 2)
                       if i and rows[i - 1]["sh_close"] else None),
        })
    return out


def _in_trading_window(now: "_dt.datetime") -> bool:
    t = now.hour * 60 + now.minute
    return (9 * 60 + 30 <= t <= 11 * 60 + 30) or (13 * 60 <= t <= 15 * 60)


async def _mkvol_aggregate(reason: str, save_intraday: bool) -> dict:
    """跑一次量能聚合: 拉三指数日K -> 派生 -> 落库。
    daily 表总是 upsert 已完成交易日; 今日行仅在收盘后(now>=15:30)且数据里有今日时写入。
    save_intraday 且数据里有今日 → 记一条盘中点(盘中量比按已过时段占比外推为全天口径,
    与顶部状态条的量比同语义), 并清理昨日及更早的盘中点(不保存)。"""
    rows = await asyncio.to_thread(_fetch_mkvol_daily_hist, 140)
    if not rows or len(rows) < 30:
        raise RuntimeError(f"量能聚合: 数据不足({len(rows or [])}行)")
    today_iso = _dt.date.today().isoformat()
    now = _dt.datetime.now()
    after_close = now.time() >= _dt.time(15, 30)
    derived = _mkvol_derived(rows)
    daily_rows = [x for x in derived
                  if x["date"] < today_iso or (after_close and x["date"] == today_iso)]
    n = await asyncio.to_thread(_db.mkvol_daily_upsert_many, daily_rows)
    intraday_saved = False
    latest = derived[-1]
    if save_intraday and latest["date"] == today_iso:
        row = dict(latest)
        if not after_close:
            er = _elapsed_ratio()          # 盘中: 量比外推为全天口径
            if 0 < er < 1:
                prev5 = [x["vol_hand"] for x in rows[-6:-1]]
                if len(prev5) == 5 and sum(prev5) > 0:
                    row["ratio"] = round(latest["vol_hand"] / er / (sum(prev5) / 5), 3)
        row["ts"] = now.isoformat(timespec="seconds")
        row["trade_date"] = today_iso
        await asyncio.to_thread(_db.mkvol_intraday_add, row)
        await asyncio.to_thread(_db.mkvol_intraday_prune, today_iso)
        intraday_saved = True
    meta = {"last_run": now.isoformat(timespec="seconds"), "reason": reason,
            "last_data_date": latest["date"], "daily_rows": n,
            "intraday_saved": intraday_saved}
    _db.set(_MKVOL_AGG_META_KEY, meta, ttl_seconds=365 * 86400, category="home")
    logger.info(f"mkvol aggregate[{reason}]: daily={n} intraday={intraday_saved} "
                f"data@{latest['date']}")
    return meta


async def _mkvol_run(reason: str, save_intraday: bool) -> dict | None:
    """聚合入口: running 守卫防调度/手动并发重叠。"""
    if _mkvol_state["running"]:
        logger.debug(f"mkvol aggregate[{reason}] skipped: already running")
        return None
    _mkvol_state["running"] = True
    try:
        return await _mkvol_aggregate(reason, save_intraday)
    except Exception as exc:
        logger.warning(f"mkvol aggregate[{reason}] failed: {exc}")
        return None
    finally:
        _mkvol_state["running"] = False


def _mkvol_slots(now: "_dt.datetime") -> list[tuple[int, str, bool]]:
    """当日聚合时隙表 [(分钟, slot_key, 是否记盘中点)]。
    交易日: 09:00 盘前刷新 / 盘中每半小时 / 16:00 盘后正式快照 / 22:00 刷新;
    周末: 16:00 每天一次(只刷新, 不保存)。"""
    if now.weekday() >= 5:
        return [(16 * 60, "weekend", False)]
    slots = [(9 * 60, "pre", False)]
    for h, m in ((9, 30), (10, 0), (10, 30), (11, 0), (11, 30),
                 (13, 0), (13, 30), (14, 0), (14, 30), (15, 0)):
        slots.append((h * 60 + m, f"t{h:02d}{m:02d}", True))
    slots += [(16 * 60, "post", True), (22 * 60, "eve", False)]
    return slots


async def _mkvol_scheduler() -> None:
    """量能预聚合调度(提前聚合, 看板读库秒回)。QF_NO_MKVOL_SCHED=1 关。
    冷启动若库空(<30天)先聚合一轮 seed; 每分钟检查时隙, 重启后只补最近一个
    错过的时隙(更早的作废, 避免连环重拉)。"""
    if os.getenv("QF_NO_MKVOL_SCHED", "") == "1":
        return
    await asyncio.sleep(120)               # 错峰: 让启动期重活先跑
    try:
        if len(await asyncio.to_thread(_db.mkvol_daily_recent, 130)) < 30:
            await _mkvol_run("startup-seed", save_intraday=True)
    except Exception as exc:
        logger.debug(f"mkvol seed failed: {exc}")
    while True:
        try:
            now = _dt.datetime.now()
            if _mkvol_state["fired_date"] != now.date().isoformat():
                _mkvol_state["fired_date"] = now.date().isoformat()
                _mkvol_state["fired"] = set()
            t = now.hour * 60 + now.minute
            due = [(m, k, iv) for m, k, iv in _mkvol_slots(now)
                   if t >= m and k not in _mkvol_state["fired"]]
            if due:
                for s in due[:-1]:
                    _mkvol_state["fired"].add(s[1])    # 错过的旧时隙作废
                m, key, intraday = due[-1]
                _mkvol_state["fired"].add(key)
                await _mkvol_run(key, save_intraday=intraday)
        except Exception as exc:
            logger.debug(f"mkvol scheduler tick: {exc}")
        await asyncio.sleep(45)


@router.get("/market-volume-history")
async def get_market_volume_history():
    """全市场量能历史(预聚合落库, 秒回): items=已完成交易日(每日16:00快照, 升序~130),
    today=今日最新聚合点(盘中半小时一次+手动刷新; 收盘后=全天), meta=聚合状态。
    冷库(首次部署/被清)时同步聚合一轮兜底。"""
    items = await asyncio.to_thread(_db.mkvol_daily_recent, 130)
    if len(items) < 30:
        await _mkvol_run("cold-seed", save_intraday=True)
        items = await asyncio.to_thread(_db.mkvol_daily_recent, 130)
    today_row = await asyncio.to_thread(
        _db.mkvol_intraday_last, _dt.date.today().isoformat())
    today = None
    if today_row:
        today = {"date": today_row["trade_date"], "amount_yi": today_row["amount_yi"],
                 "volume_yi": today_row["volume_yi"], "ratio": today_row["ratio"],
                 "vs_prev_pct": today_row["vs_prev_pct"], "sh_chg": today_row["sh_chg"],
                 "ts": today_row["ts"], "is_today": True}
    return {"items": items, "today": today,
            "meta": _db.get(_MKVOL_AGG_META_KEY), "updated_at": _now()}


@router.post("/market-volume-history/refresh")
async def refresh_market_volume_history():
    """手动触发重新聚合: 后台立即执行(与调度时隙互斥), 前端轮询 GET 观察变化。
    盘中会记今日点, 盘前/盘后只刷新历史。"""
    meta = _db.get(_MKVOL_AGG_META_KEY)
    if _mkvol_state["running"]:
        return {"started": False, "reason": "already-running", "meta": meta}
    now = _dt.datetime.now()
    intraday = now.weekday() < 5 and _in_trading_window(now)
    _mkvol_state["manual_task"] = asyncio.create_task(
        _mkvol_run("manual", save_intraday=intraday))   # 持引用防 GC
    return {"started": True, "intraday": intraday, "meta": meta}


# ---------------------------------------------------------------------------
# 首页投资日历: 财联社未来时间线(带具体日期) + 月度投资提醒(动态生成)
# ---------------------------------------------------------------------------
# 纯财联社: 只解析「下周资本市场大事提醒」帖为带具体日期的未来事件(过滤过去、过滤
# 无日期条目), 不再用"下周"模糊节点, 不再自建 akshare 解禁/新股/财报聚合, 不再用
# macro_events.json。月度提醒由 LLM 综合当月财联社素材动态生成, 按月缓存。

_WEEKDAYS_ZH = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def _classify_cls_item(text: str) -> str:
    """财联社时间线条目按关键词分类, 供前端彩色 tag。"""
    t = text or ""
    if "解禁" in t:
        return "unlock"
    if any(k in t for k in ("新股", "发行", "打新", "申购")):
        return "ipo"
    if any(k in t for k in ("财报", "季报", "二季报", "三季报", "年报", "半年报", "业绩")):
        return "earnings"
    if any(k in t for k in ("CPI", "PPI", "PMI", "非农", "GDP", "社零", "经济数据", "工业增加值")):
        return "economic"
    if any(k in t for k in ("FOMC", "美联储", "议息", "联邦基金")):
        return "fomc"
    if any(k in t for k in ("大会", "峰会", "论坛", "会议", "开幕")):
        return "meeting"
    if any(k in t for k in ("LPR", "MLF", "逆回购", "降息", "降准")):
        return "lpr"
    return "other"


# 日期匹配: 7月15日。range 端点(至X月Y日 / 至Y日)单独识别后跳过。
_DATE_RE = re.compile(r"(\d{1,2})月(\d{1,2})日")
# 文末「下周重要经济事件概览」按日分组: 周一（6月29日）：xxx
_OVERVIEW_RE = re.compile(r"周([一二三四五六日])\s*[（(]\s*(\d{1,2})月(\d{1,2})日\s*[）)]\s*[:：]\s*(.+)")


def _resolve_date(y: int, mo: int, d: int, pub: _dt.date) -> _dt.date | None:
    """月/日 + 发布年 -> 日期。跨年帖(日期明显早于发布日 3 天以上)顺延到次年。"""
    try:
        dt = _dt.date(y, mo, d)
    except ValueError:
        return None
    if dt < pub - _dt.timedelta(days=3):
        try:
            dt = _dt.date(y + 1, mo, d)
        except ValueError:
            return None
    return dt


def _parse_cls_next_week_dated(content: str, pub: _dt.date) -> list[dict]:
    """把财联社「下周资本市场大事提醒」帖解析成 [{date, title}] 带具体日期条目。

    每个编号条目(1、2、…)作为一个完整事件: title 取整条原文, 保留上下文, 不再按
    内部日期切碎(旧逻辑会把"宇树科技…8月12日缴款"切成"8月12日缴款"这种残句, 且
    把"8月5日已完成"这种帖内回顾日期误顺延到次年); date 取条目内首个落在
    [今日, 今日+45天]的日期(_resolve_date 已顺延跨年帖的次年日期, 45天窗口排除
    被顺延的远期回顾日期), 全为过去日期的条目丢弃。文末「下周重要经济事件概览」
    按日分组段也解析。按 (date, 归一化标题) 去重。
    """
    if not content:
        return []
    out: list[dict] = []
    today = _dt.date.today()
    horizon = today + _dt.timedelta(days=45)
    # ① 编号条目: 整条作为一个事件, date 取首个未来日期
    #    （文末「概览」段若紧贴最后一条编号条目会被连进其标题, 在概览行处截断）
    for raw in re.split(r"\d+、", content)[1:]:
        _ov = _OVERVIEW_RE.search(raw)
        if _ov:
            raw = raw[:_ov.start()]
        seg = raw.strip().rstrip("。；;").strip()
        if not seg:
            continue
        matches = list(_DATE_RE.finditer(seg))
        if not matches:
            continue  # 无具体月日日期 -> 丢弃, 不进"下周"模糊节点
        chosen: _dt.date | None = None
        for m in matches:
            mo, d = int(m.group(1)), int(m.group(2))
            dt = _resolve_date(pub.year, mo, d, pub)
            if dt is None:
                continue
            if today <= dt <= horizon:  # 未来且未跨年过远(排除被顺延的回顾日期)
                chosen = dt
                break
        if chosen is None:
            continue  # 条目日期全在过去(纯回顾)或太远 -> 丢弃
        out.append({"date": chosen.isoformat(), "title": seg})
    # ② 文末概览按日分组
    for line in content.splitlines():
        m = _OVERVIEW_RE.search(line)
        if not m:
            continue
        mo, d = int(m.group(2)), int(m.group(3))
        text = m.group(4).strip().rstrip("。；;").strip()
        if not text:
            continue
        dt = _resolve_date(pub.year, mo, d, pub)
        if dt and today <= dt <= horizon:
            out.append({"date": dt.isoformat(), "title": f"{m.group(1)}：{text}"})
    # 去重 (date + 归一化标题前 24 字)
    seen, dedup = set(), []
    for e in out:
        key = (e["date"], re.sub(r"\s+", "", e["title"])[:24])
        if key in seen:
            continue
        seen.add(key)
        dedup.append(e)
    return dedup


def _fetch_cls_future_timeline() -> list[dict]:
    """财联社未来时间线: 取最新「下周资本市场大事提醒」帖, 解析为带日期的未来事件。

    返回 [{date, weekday, du, items:[{title, type}]}], date 升序, 仅含 >= 今日。
    失败/空静默返回 []。
    """
    from quantforge.api.routes.news import _search_cls_telegraph
    try:
        items = _search_cls_telegraph("下周资本市场", page=0, rn=5)
    except Exception as exc:
        logger.debug(f"cls future timeline search failed: {exc}")
        return []
    if not items:
        return []
    latest = max(items, key=lambda x: x.get("ctime") or 0)
    try:
        pub = _dt.date.fromisoformat((latest.get("date") or "")[:10])
    except ValueError:
        return []
    parsed = _parse_cls_next_week_dated(latest.get("content") or "", pub)
    today = _dt.date.today()
    by_date: dict[str, list[dict]] = {}
    for e in parsed:
        try:
            d = _dt.date.fromisoformat(e["date"])
        except ValueError:
            continue
        if d < today:
            continue
        by_date.setdefault(e["date"], []).append(
            {"title": e["title"], "type": _classify_cls_item(e["title"])})
    out = []
    for d_iso in sorted(by_date):
        d = _dt.date.fromisoformat(d_iso)
        out.append({
            "date": d_iso,
            "weekday": _WEEKDAYS_ZH[d.weekday()],
            "du": (d - today).days,
            "items": by_date[d_iso],
        })
    return out


def _default_month_alert() -> dict:
    """LLM 失败时的极简兜底(通用文案, 非旧 12 月静态表)。"""
    m = _dt.date.today().month
    return {
        "month": m,
        "themes": [],
        "logic": "本月投资提醒生成中,请稍后刷新查看。",
        "tactic": "结合当月政策面、业绩窗口与资金面均衡配置,控制仓位。",
        "risks": "外部不确定性、业绩爆雷、题材轮动加快。",
        "updated_at": _now(),
    }


async def _generate_monthly_alert() -> dict:
    """动态月度投资提醒: 抓财联社当月素材 + 最新电报, LLM 综合生成主题/逻辑/策略/风险。

    按月缓存由调用方负责。失败回退 _default_month_alert, 不抛。
    """
    import json
    from quantforge.api.routes.news import _search_cls_telegraph, _fetch_cls_telegraph
    from quantforge.api import ai_client

    today = _dt.date.today()
    m, y = today.month, today.year

    # 1) 素材: 多关键词搜财联社 + 最新电报作当期市场语境
    queries = [f"{m}月金股", "下半年投资策略", f"{m}月投资", "机构观点"]
    snippets: list[str] = []

    def _gather():
        for kw in queries:
            try:
                for it in _search_cls_telegraph(kw, page=0, rn=8):
                    t = (it.get("title") or "").strip()
                    c = (it.get("content") or "").strip()
                    if t or c:
                        snippets.append(f"【{t}】{c[:160]}")
            except Exception as exc:
                logger.debug(f"month_alert gather '{kw}' failed: {exc}")
        try:
            for it in _fetch_cls_telegraph("", 20):
                t = (it.get("title") or "").strip()
                c = (it.get("content") or "").strip()
                if t or c:
                    snippets.append(f"【{t}】{c[:120]}")
        except Exception as exc:
            logger.debug(f"month_alert gather latest failed: {exc}")

    await asyncio.to_thread(_gather)
    material = "\n".join(snippets)[:6000] or "(暂无素材)"

    # 2) LLM 综合 -> 严格 JSON
    system = (
        f"你是A股资深策略分析师。基于给定网络素材,综合判断【{y}年{m}月】A股投资方向。"
        "只输出严格JSON,不要任何解释或代码块标记:"
        '{"themes":["3-5个关注方向或板块"],"logic":"核心逻辑","tactic":"操作策略","risks":"风险点"}。'
        "紧扣当月实际市场环境与素材,具体不空泛。"
        "文字务必简洁明了:themes 每项不超过 8 字;logic/tactic/risks 各不超过 40 字,一句话点到关键,不堆砌长句。"
    )
    user = f"以下是【{y}年{m}月】相关网络素材:\n{material}\n\n请输出JSON。"
    try:
        text = await ai_client.chat(system, user, max_tokens=600,
                                    caller="home_month_alert", disable_reasoning=True)
    except Exception as exc:
        logger.warning(f"home/month_alert LLM failed: {exc}")
        return _default_month_alert()

    # 3) 解析 JSON
    parsed: dict = {}
    if text:
        m_js = re.search(r"\{[\s\S]*\}", text)
        if m_js:
            try:
                obj = json.loads(m_js.group(0))
                if isinstance(obj, dict):
                    parsed = obj
            except Exception:
                parsed = {}
    raw_themes = parsed.get("themes") if isinstance(parsed.get("themes"), list) else []
    clean_themes: list[str] = []
    for t in raw_themes:
        if isinstance(t, dict):
            v = next((str(v) for v in t.values() if v), "")
        else:
            v = str(t)
        v = v.strip()
        if v:
            clean_themes.append(v)
    def _shorten(s, limit: int = 50) -> str:
        """LLM 偶发超长时截到句读边界, 保证提醒简洁明了。"""
        s = (s or "").strip()
        if len(s) <= limit:
            return s
        cut = s[:limit]
        for i in range(len(cut) - 1, int(limit * 0.55), -1):
            if cut[i] in "。;;,,、":
                return cut[:i]
        return cut + "…"

    logic = _shorten(parsed.get("logic"))
    tactic = _shorten(parsed.get("tactic"))
    risks = _shorten(parsed.get("risks"))
    if not (clean_themes or logic):
        return _default_month_alert()
    return {
        "month": m,
        "themes": clean_themes[:6],
        "logic": logic,
        "tactic": tactic,
        "risks": risks,
        "updated_at": _now(),
    }


@router.get("/macro-timeline")
async def macro_timeline():
    """首页投资日历: 财联社未来时间线(带具体日期, 当日缓存) + 月度投资提醒(动态生成, 按月缓存)。

    保留 /macro-timeline 路径兼容; 返回字段精简为 {timeline, month_alert, updated_at}。
    """
    today = _dt.date.today().isoformat()

    # ① 财联社未来时间线(按日缓存 6h, 空 1h)
    # cache_key 带 :v3 —— 解析算法变动后必须 bump, 否则旧解析结果仍被 6h sqlite 缓存
    # 命中遮蔽新代码(v2: 整条保留; v3: 编号条目在文末「概览」行处截断, 防概览连进标题)。
    tl_key = f"home:cls_future_tl:v3:{today}"
    timeline = _db.get(tl_key, ttl_seconds=6 * 3600)
    if timeline is None:
        timeline = await asyncio.to_thread(_fetch_cls_future_timeline)
        _db.set(tl_key, timeline,
                ttl_seconds=6 * 3600 if timeline else 3600, category="home")

    # ② 月度投资提醒(按月缓存 10 天, 月中刷新); 30s 超时保护不阻塞端点
    # v2: 提示词改为简洁短句输出, bump 后旧月度缓存不再命中遮蔽新文案
    mkey = f"home:month_alert:v2:{_dt.date.today().strftime('%Y-%m')}"
    month_alert = _db.get(mkey, ttl_seconds=10 * 86400)
    if month_alert is None:
        try:
            month_alert = await asyncio.wait_for(_generate_monthly_alert(), timeout=30)
            if month_alert and (month_alert.get("themes") or month_alert.get("logic")):
                _db.set(mkey, month_alert, ttl_seconds=10 * 86400, category="home")
        except Exception as exc:
            logger.warning(f"home/month_alert generate failed: {exc}")
            month_alert = _db.get_stale(mkey) or _default_month_alert()

    return {
        "timeline": timeline or [],
        "month_alert": month_alert,
        "updated_at": _now(),
    }
