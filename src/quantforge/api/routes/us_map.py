"""美股映射板块：美股上一交易日哪个板块涨了 -> 对应 A 股板块与个股。

两层视角：
- 板块映射：腾讯/东财板块 ETF 行情（us_sectors，GICS 大行业 + 黄金/铜/半导体等
  主题）-> 静态映射表命中新浪 A 股行业板块 + 概念板块（黄金概念/锂矿/核电核能
  等主题只存在于概念列表）-> 复用 sector.py 的成分股 DB 缓存取板块内个股；
  新浪没有的细分方向（铜/白银/光模块）用映射表里的 a_stock_picks 精选个股
  （腾讯批量行情）合成板块卡 -> 综合「当日涨幅 + 成交额」排名出每板块 top N。
- 个股映射：美股龙头个股（NVDA/AAPL/TSLA/云四巨头…）隔夜涨跌 -> 人工维护的
  A股映射个股名单（含映射关系说明），全市场映射码一次腾讯批量拉。
最后 GLM 生成跨市场传导逻辑解读（板块视角）。
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query
from loguru import logger

from quantforge.data.feed import us_sectors
from quantforge.data.feed.mootdx_feed import _normalize_code, _tencent_quote
from quantforge.data.storage import db_cache
from quantforge.api.routes import sector as sector_mod
from quantforge.api.research_helpers import _chat_json

router = APIRouter(prefix="/us-map", tags=["us-map"])

_TTL_QUOTES = 30 * 60          # 美股收盘后数据不变，盘中 30min 滚动足够
_TTL_MAPPING = 30 * 60         # 成分股盘中涨幅会变，随 TTL 滚动
_TTL_INSIGHT = 12 * 60 * 60    # AI 解读按交易日缓存
_CAT = "us_map"


# ── 美股板块行情（缓存 + 回退陈旧） ──────────────────────────────────────────

async def _quotes_cached(force: bool = False) -> dict:
    # v3：主题 ETF 从 6 扩到 27（含 board_notes/reason_map），旧缓存无新 ETF 直接换 key
    ck = "us_map:sectors:v3"
    if not force:
        cached = db_cache.get(ck, _TTL_QUOTES)
        if cached and cached.get("sectors"):
            return cached
    try:
        quotes = await asyncio.to_thread(us_sectors.fetch_us_sector_quotes)
        db_cache.set(ck, quotes, _TTL_QUOTES, category=_CAT)
        return quotes
    except Exception as e:
        stale = db_cache.get_stale(ck)
        if stale and stale.get("sectors"):
            logger.warning(f"[us_map] 行情双源失败，用陈旧缓存: {e}")
            return stale
        raise HTTPException(status_code=503, detail=f"美股板块行情获取失败: {e}")


@router.get("/sectors")
async def get_us_sectors():
    """美股板块 ETF（GICS 大行业 + 主题）最新完整交易日涨跌榜（按涨跌幅降序）。"""
    quotes = await _quotes_cached()
    return quotes


# ── 个股映射：美股龙头 -> A股个股 ────────────────────────────────────────────

async def _attach_leader_boards(leaders: list[dict], top: int = 8) -> None:
    """给配置了 a_boards 的美股龙头附「全量成分」板块卡。

    概念/行业双池按板块名精确匹配（全站同花顺口径，与板块视图共享 sector_boards
    快照），成分股只读 sector_constituents 表（预热器灌库），单板未灌跳过不拖垮。
    """
    want = {c["id"]: (c.get("a_boards") or []) for c in us_sectors.US_STOCK_LEADERS}
    if not any(want.get(l["id"]) for l in leaders):
        return
    by_name: dict[str, tuple[dict, str]] = {}
    for boards, kind in _a_board_pools():
        for b in boards or []:
            by_name.setdefault(b.get("name", ""), (b, kind))
    for l in leaders:
        cards = []
        for bname in want.get(l["id"]) or []:
            hit = by_name.get(bname)
            if not hit:
                logger.warning(f"[us_map] 龙头 {l['id']} 映射的板块不存在: {bname}")
                continue
            meta, kind = hit
            stocks = _pool_constituents(kind, meta.get("name") or "")
            if not stocks:
                logger.warning(f"[us_map] 龙头 {l['id']} 成分未就绪({bname})，跳过")
                continue
            cards.append({
                "name": bname,
                "a_change_pct": meta.get("change_pct"),
                "count": meta.get("count") or len(stocks),
                "leader": meta.get("leader"),
                "stocks": _pick_stocks(stocks, top),
            })
        if cards:
            l["boards"] = cards


async def _stock_leaders_cached(force: bool = False) -> dict:
    """美股龙头行情 + 各自 A股映射股实时行情，一次组装（30min 滚动缓存）。"""
    # v2：龙头卡扩容（VRT/ETN/GEV/EDA/AA/网安双雄），旧缓存无新卡直接换 key
    ck = "us_map:stocks:v2"
    if not force:
        cached = db_cache.get(ck, _TTL_QUOTES)
        if cached and cached.get("leaders"):
            return cached
    try:
        us_quotes = await asyncio.to_thread(us_sectors.fetch_us_leader_quotes)
    except Exception as e:
        stale = db_cache.get_stale(ck)
        if stale and stale.get("leaders"):
            logger.warning(f"[us_map] 美股龙头行情失败，用陈旧缓存: {e}")
            return stale
        raise HTTPException(status_code=503, detail=f"美股龙头行情获取失败: {e}")

    # 全部 A股映射码分批拉（130+ 只，单批 60 防超长 URL；单批失败不拖垮整体）
    a_codes = us_sectors.US_LEADER_A_CODES
    a_quotes: dict[str, dict] = {}
    for i in range(0, len(a_codes), 60):
        try:
            a_quotes.update(await asyncio.to_thread(
                _tencent_quote, [_normalize_code(c) for c in a_codes[i:i + 60]]))
        except Exception as e:
            logger.warning(f"[us_map] A股映射股行情失败(批{i // 60}): {e}")

    leaders, as_of = [], ""
    for cfg in us_sectors.US_STOCK_LEADERS:
        us_cards, pcts = [], []
        for t in cfg["tickers"]:
            q = us_quotes.get(t)
            if not q:
                continue
            us_cards.append({k: q.get(k) for k in ("etf", "name", "close", "prev_close",
                                                   "change_pct", "trade_date")})
            pcts.append(q.get("change_pct") or 0)
            if not as_of and q.get("trade_date"):
                as_of = q["trade_date"]
        stocks = []
        for code, reason in cfg["a_stocks"]:
            q = a_quotes.get(code) or {}
            if not q.get("price"):
                continue
            stocks.append({
                "code": code,
                "name": q.get("name") or "",
                "reason": reason,
                "price": q.get("price"),
                "change_pct": q.get("change_pct") or 0,
                "turnover": (q.get("amount_wan") or 0) * 1e4,    # 万元 -> 元
                "turnover_rate": q.get("turnover_pct") or 0,
                "pe": q.get("pe_ttm") or 0,
                "pb": q.get("pb") or 0,
                "market_cap": (q.get("mcap_yi") or 0) * 1e8,      # 亿元 -> 元
            })
        # 顺序保持映射表 curated 顺序（核心受益在前），不按当日涨幅重排
        leaders.append({
            "id": cfg["id"], "name": cfg["name"], "group": cfg["group"],
            "note": cfg["note"],
            "change_pct": round(sum(pcts) / len(pcts), 2) if pcts else 0.0,
            "us": us_cards, "a_stocks": stocks,
        })
    # a_boards：核心映射之外附「全量成分」板块卡（与板块视图共享成分缓存）
    try:
        await _attach_leader_boards(leaders)
    except Exception as e:
        logger.warning(f"[us_map] 龙头板块成分附加失败: {e}")

    if not any(l["us"] for l in leaders):
        raise HTTPException(status_code=503, detail="美股龙头行情均缺失")
    leaders.sort(key=lambda l: l["change_pct"], reverse=True)
    result = {"as_of": as_of, "is_live": us_sectors.us_market_open_et(),
              "leaders": leaders, "generated_at": datetime.now().isoformat(timespec="seconds")}
    # A股行情整体失败时不落缓存，避免空表页被缓存 30 分钟
    if a_quotes:
        db_cache.set(ck, result, _TTL_QUOTES, category=_CAT)
    return result


@router.get("/stocks")
async def get_us_stock_leaders():
    """美股龙头个股 -> A股映射个股（隔夜涨跌 + 映射关系 + A股实时行情，按涨跌幅降序）。"""
    return await _stock_leaders_cached()


# ── 映射：美股板块 -> A股板块 -> 个股 ────────────────────────────────────────

def _pick_stocks(stocks: list[dict], top: int) -> list[dict]:
    """板块成分股综合排名：当日涨幅名次 55% + 成交额名次 45%，剔 ST/退市。

    纯涨幅会把涨停妖股排最前，纯成交额又偏大盘蓝筹，综合名次兼顾弹性与流动性。
    """
    pool = [s for s in stocks if s.get("code") and not re.search(r"ST|退", s.get("name") or "")]
    chg_rank = {s["code"]: i for i, s in enumerate(
        sorted(pool, key=lambda x: x.get("change_pct") or 0, reverse=True))}
    amt_rank = {s["code"]: i for i, s in enumerate(
        sorted(pool, key=lambda x: x.get("turnover") or 0, reverse=True))}
    pool.sort(key=lambda s: chg_rank[s["code"]] * 0.55 + amt_rank[s["code"]] * 0.45)
    out = []
    for s in pool[:top]:
        out.append({k: s.get(k) for k in (
            "code", "name", "price", "change_pct", "turnover", "turnover_rate",
            "market_cap", "pe", "pb", "reason")})
    return out


async def _picks_board(picks: dict, top: int) -> dict | None:
    """映射表精选个股合成板块卡（腾讯批量行情，字段对齐板块成分股口径）。

    铜/白银/光模块这类细分主题新浪没有对应板块，用人工维护的龙头名单兜底。
    reason_map（代码->映射理由）与 note（名单说明）透出到前端「映射关系」列。
    行情失败或全空返回 None，由板块命中兜底。
    """
    codes = [c for c in picks.get("codes") or [] if re.fullmatch(r"\d{6}", c)]
    if not codes:
        return None
    try:
        quotes = await asyncio.to_thread(_tencent_quote, [_normalize_code(c) for c in codes])
    except Exception as e:
        logger.warning(f"[us_map] 精选股行情失败({picks.get('name')}): {e}")
        return None
    rmap = picks.get("reason_map") or {}
    stocks = []
    for code in codes:
        q = quotes.get(code) or {}
        if not q.get("price"):
            continue
        stocks.append({
            "code": code,
            "name": q.get("name") or "",
            "reason": rmap.get(code, ""),
            "price": q.get("price"),
            "change_pct": q.get("change_pct") or 0,
            "turnover": (q.get("amount_wan") or 0) * 1e4,    # 万元 -> 元
            "turnover_rate": q.get("turnover_pct") or 0,
            "pe": q.get("pe_ttm") or 0,
            "pb": q.get("pb") or 0,
            "market_cap": (q.get("mcap_yi") or 0) * 1e8,      # 亿元 -> 元
        })
    if not stocks:
        return None
    return {
        "name": picks.get("name") or "精选个股",
        "reason": picks.get("note") or "",
        "a_change_pct": round(sum(s["change_pct"] for s in stocks) / len(stocks), 2),
        "count": len(stocks),
        "leader": max(stocks, key=lambda s: s["change_pct"])["name"],
        "matched_by": "picks",
        "stocks": _pick_stocks(stocks, min(len(stocks), max(top, 10))),
    }


def _a_board_pools() -> list[tuple[list[dict], str]]:
    """A股板块池（全站同花顺口径，2026-11-23）：
    概念 = 同花顺概念指数快照(kind=concept)，行业 = 同花顺行业快照(kind=ths_industry)。

    快照由 sector.py 的 sector_summary_warmer 周期预热落库，此处只读不触网；
    同花顺行业缺快照时回退旧新浪行业(kind=industry，旧名通常对不上 a_boards，自然
    no-hit)。成分读取同样只读 sector_constituents（预热器分批补抓），绝不在线抓。"""
    pools: list[tuple[list[dict], str]] = []
    cons = sector_mod.cached_concept_boards()
    if cons:
        pools.append((cons, "concept"))
    ind = db_cache.get_sector_boards("ths_industry")
    if ind:
        pools.append((ind, "ths_industry"))
    else:
        stale = db_cache.get_sector_boards("industry") or []
        if stale:
            pools.append((stale, "industry"))
    return pools


def _pool_constituents(kind: str, name: str) -> list[dict]:
    """板块成分只读库（预热器灌库）。us_map 是用户请求路径，同花顺成分抓取
    限频敏感，统一交给 sector.py 的预热器/drill-down。"""
    return db_cache.get_sector_constituents(kind, name) or []


async def _build_mapping(etf: str, top: int, force: bool = False) -> dict:
    day = datetime.now().strftime("%Y%m%d")
    # v2:板块池换同花顺口径(概念+行业),a_boards 全部重映射,旧缓存作废
    ck = f"us_map:mapping:v2:{etf}:{day}"
    if not force:
        cached = db_cache.get(ck, _TTL_MAPPING)
        if cached:
            return cached

    cfg = us_sectors.US_ETF_CONFIG.get(etf)
    if not cfg:
        raise HTTPException(status_code=404, detail=f"未知美股板块 ETF: {etf}")

    quotes = await _quotes_cached()
    us = next((s for s in quotes["sectors"] if s["etf"] == etf), None)
    if not us:
        raise HTTPException(status_code=503, detail=f"美股行情中缺少 {etf}")

    # 概念 + 行业两个板块池（同花顺口径，主题映射如 CPO/PCB/黄金概念只在概念池）。
    pools = _a_board_pools()
    if not pools:
        raise HTTPException(status_code=503, detail="A股板块快照未就绪（预热器尚未落库）")

    hits, keyword_hits = [], []   # hits: (board_meta, matched_by, kind)
    for boards, kind in pools:
        for b in boards:
            bname = b.get("name", "")
            if bname in cfg["a_boards"]:
                hits.append((b, "exact", kind))
            else:
                for kw in cfg["keywords"]:
                    if kw in bname:
                        hits.append((b, f"keyword:{kw}", kind))
                        keyword_hits.append(f"{bname}({kind})")
                        break
    if keyword_hits:
        logger.info(f"[us_map] {etf} 关键词兜底命中(建议补进映射表): {keyword_hits}")
    board_names = {b.get("name") for boards, _ in pools for b in boards}
    unmatched = [n for n in cfg["a_boards"] if n not in board_names]
    if unmatched:
        logger.warning(f"[us_map] {etf} 映射的同花顺板块不存在: {unmatched}")

    out_boards = []
    board_notes = cfg.get("board_notes") or {}
    for meta, matched_by, kind in hits:
        stocks = _pool_constituents(kind, meta.get("name") or "")
        if not stocks:
            logger.warning(f"[us_map] {meta.get('name')} 成分未就绪(预热器未灌库)，跳过")
        out_boards.append({
            "name": meta.get("name"),
            "reason": board_notes.get(meta.get("name"), ""),
            "a_change_pct": meta.get("change_pct"),
            "count": meta.get("count"),
            "leader": meta.get("leader"),
            "matched_by": matched_by,
            "stocks": _pick_stocks(stocks, top),
        })
    # 精选个股合成卡（铜/白银/光模块等无板块主题）
    if cfg.get("a_stock_picks"):
        board = await _picks_board(cfg["a_stock_picks"], top)
        if board:
            out_boards.append(board)
    # 命中板块按 A 股当日板块涨幅降序，强的在前
    out_boards.sort(key=lambda b: b.get("a_change_pct") or 0, reverse=True)

    result = {
        "etf": etf,
        "name": cfg["name"],
        "note": cfg["note"],
        "us": {k: us.get(k) for k in ("close", "prev_close", "change_pct", "trade_date", "is_live")},
        "as_of": quotes.get("as_of"),
        "boards": out_boards,
        "unmatched": unmatched,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    if out_boards:
        db_cache.set(ck, result, _TTL_MAPPING, category=_CAT)
    return result


@router.get("/mapping")
async def get_mapping(etf: str = Query(..., description="美股板块 ETF 代码，如 XLK"),
                      top: int = Query(6, ge=1, le=20)):
    """单个美股板块的 A 股映射：命中板块 + 板块当日涨幅 + 每板块 top 个股。"""
    return await _build_mapping(etf.upper(), top)


# ── AI 传导逻辑解读 ──────────────────────────────────────────────────────────

_INSIGHT_SYSTEM = (
    "你是资深A股量化分析师，擅长美股-A股跨市场板块传导分析。"
    "分析美股板块上涨/下跌向A股映射板块的传导逻辑（产业链供需、"
    "定价权、情绪共振、独立周期干扰等）。只输出严格合法的 JSON，不要 markdown 代码块。"
)


async def _get_insight(etfs: list[str], force: bool = False) -> dict:
    etfs = [e for e in etfs if e in us_sectors.US_ETF_CONFIG][:3]
    if not etfs:
        raise HTTPException(status_code=404, detail="未提供有效的美股板块 ETF")
    day = datetime.now().strftime("%Y%m%d")
    key = ",".join(sorted(etfs))
    ck = f"us_map:insight:{day}:{key}"
    if not force:
        cached = db_cache.get(ck, _TTL_INSIGHT)
        if cached:
            return cached

    quotes = await _quotes_cached()
    by_etf = {s["etf"]: s for s in quotes["sectors"]}
    lines, boards_meta = [], {}
    for etf in etfs:
        mp = await _build_mapping(etf, 4)
        us = mp["us"]
        lines.append(
            f"美股板块 {etf}({mp['name']}) 涨跌幅 {us.get('change_pct')}%：")
        for b in mp["boards"][:4]:
            stocks = "、".join(
                f"{s['name']}({s.get('change_pct')}%)"
                for s in b["stocks"][:4] if s.get("name"))
            lines.append(
                f"  - A股板块[{b['name']}] 当日 {b.get('a_change_pct')}%，代表股: {stocks or '无'}")
            boards_meta.setdefault(etf, {})[b["name"]] = True
    user = "\n".join(lines) + """

基于以上数据输出 JSON（中文）：
{"etfs": {"<ETF代码>": {"driver": "美股该板块涨/跌的主要驱动(1句)",
  "chain": "向A股映射板块的传导路径与强弱判断(2-3句，说明直接受益/情绪联动/独立周期)",
  "boards": {"<A股板块名>": "该板块受益逻辑与关注要点(1句)"}}},
 "summary": "总体结论：今晚美股表现对明日A股哪些方向影响最大(2-3句)"}

要求：driver/chain 基于 ETF 与板块常识谨慎推断，不编造具体数据；boards 只覆盖上面给出的板块名。"""

    try:
        data = await _chat_json(
            system=_INSIGHT_SYSTEM, user=user, max_tokens=4096, caller="us_map",
            timeout=120, disable_reasoning=True,
        )
    except Exception as e:
        logger.warning(f"[us_map] AI 传导解读失败: {e}")
        raise HTTPException(status_code=503, detail=f"AI 传导解读生成失败: {e}")
    result = {"etfs": etfs, "data": data, "generated_at": datetime.now().isoformat(timespec="seconds")}
    db_cache.set(ck, result, _TTL_INSIGHT, category=_CAT)
    return result


@router.get("/ai-insight")
async def get_ai_insight(etfs: str = Query(..., description="逗号分隔的 ETF 代码，如 XLK,XLF")):
    """AI 生成的跨市场传导逻辑解读（按交易日缓存）。"""
    etf_list = [e.strip().upper() for e in etfs.split(",") if e.strip()]
    return await _get_insight(etf_list)


# ── 后台预热 ─────────────────────────────────────────────────────────────────

async def us_map_warmer(interval: int = 30 * 60):
    """周期预热：刷新美股行情 + 涨幅前 3 板块与全部主题 ETF 的映射 + 榜首 AI 解读。

    主题 ETF（黄金/铜/光模块…）不随涨幅进前 3 也要预热——用户看的就是这些方向
    本身的映射，而非只有领涨时才关心。默认开，QF_NO_US_MAP_WARM=1 关。
    AI 只预热榜首一个，控制 token 消耗。"""
    await asyncio.sleep(15)  # 让 app 完成启动
    while True:
        try:
            quotes = await _quotes_cached(force=True)
            top_up = [s["etf"] for s in quotes["sectors"] if (s.get("change_pct") or 0) > 0][:3]
            for etf in dict.fromkeys(us_sectors.US_THEME_ETFS + top_up):
                try:
                    await _build_mapping(etf, 6)
                except Exception as e:
                    logger.debug(f"[us_map_warmer] {etf} 映射预热失败: {e}")
                # 主题扩到 27 个后冷启动新浪请求量大，间隔打撒避免 456 限流
                await asyncio.sleep(0.3)
            try:
                await _stock_leaders_cached(force=True)
            except Exception as e:
                logger.debug(f"[us_map_warmer] 个股映射预热失败: {e}")
            if top_up:
                try:
                    await _get_insight(top_up[:1])
                except Exception as e:
                    logger.debug(f"[us_map_warmer] AI 解读预热失败: {e}")
            logger.info(f"[us_map_warmer] 预热完成: 主题 {us_sectors.US_THEME_ETFS} 涨幅榜 {top_up or '全部下跌'}")
        except Exception as e:
            logger.warning(f"[us_map_warmer] 本轮预热失败: {e}")
        await asyncio.sleep(interval)
