"""Sector (板块) analysis API routes.

板块口径(2026-11-23 统一):**行业与概念均用同花顺** (q.10jqka.com.cn，
见 :mod:`quantforge.data.feed.ths_concept`)。行业 = 同花顺行业(thshy 二级,
kind='ths_industry',半导体/元件/光学光电子…);概念 = 同花顺概念指数(kind='concept',
AI视频/PCB概念/共封装光学(CPO)…)。两者均由 sector_summary_warmer 周期预热落库,
用户请求只读快照;同花顺行业无快照时回退旧新浪行业(kind='industry',newSinaHy)。

  - Industry boards/stocks:  同花顺行业 (ths_concept.industry_boards/industry_stocks)
  - Concept boards/stocks:   同花顺概念指数 (ths_concept 模块)
  - Fund flow rank:          akshare ak.stock_sector_fund_flow_rank

Column mapping uses positional indexing to avoid GBK/UTF-8 encoding issues.
"""

from __future__ import annotations

import asyncio
import json
import math
import datetime as _dt
from pathlib import Path

import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from loguru import logger

from quantforge.data.storage import db_cache
from quantforge.data.feed import ths_concept
from quantforge.data.feed.akshare_compat import resolve_ak_fn

router = APIRouter(prefix="/sector", tags=["sector"])

_CACHE_DIR = Path("data/cache/sector")
_TTL_BOARDS = 15 * 60   # 15 minutes for board lists
_TTL_STOCKS = 10 * 60   # 10 minutes for constituent stocks
_TTL_FLOW   = 10 * 60   # 10 minutes for fund flow
_TTL_PE     = 20 * 60   # 20 minutes for industry summary


# ── Cache helpers ─────────────────────────────────────────────────────────────

def _cache_path(key: str) -> Path:
    return _CACHE_DIR / f"{key}.json"


def _load_cache(key: str, ttl: int) -> dict | None:
    f = _cache_path(key)
    if not f.exists():
        return None
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        ts = _dt.datetime.fromisoformat(data.get("_cached_at", "2000-01-01"))
        if (_dt.datetime.now() - ts).total_seconds() > ttl:
            return None
        return data
    except Exception:
        return None


def _save_cache(key: str, data: dict):
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        data["_cached_at"] = _dt.datetime.now().isoformat()
        _cache_path(key).write_text(
            json.dumps(data, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
    except Exception as e:
        logger.debug(f"Sector cache save failed: {e}")


def _load_stale(key: str) -> dict | None:
    """Return stale cache as fallback when live fetch fails."""
    f = _cache_path(key)
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return None


def _safe_float(v) -> float | None:
    try:
        f = float(v)
        return None if math.isnan(f) or math.isinf(f) else round(f, 4)
    except (TypeError, ValueError):
        return None


def _safe_str(v) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ""
    return str(v).strip()


# ── Board list normaliser ─────────────────────────────────────────────────────
# Positional columns for stock_board_industry_name_em / stock_board_concept_name_em:
# 0=序号, 1=板块名称, 2=板块代码, 3=最新价, 4=涨跌额, 5=涨跌幅,
# 6=总市值, 7=换手率, 8=上涨家数, 9=下跌家数, 10=领涨股票, 11=领涨股票-涨跌幅

def _normalise_boards(df: pd.DataFrame) -> list[dict]:
    result = []
    for _, row in df.iterrows():
        try:
            result.append({
                "name":          _safe_str(row.iloc[1]),
                "change_pct":    _safe_float(row.iloc[5]),
                "market_cap":    _safe_float(row.iloc[6]),
                "turnover_rate": _safe_float(row.iloc[7]),
                "up_count":      int(row.iloc[8]) if pd.notna(row.iloc[8]) else 0,
                "down_count":    int(row.iloc[9]) if pd.notna(row.iloc[9]) else 0,
                "leader":        _safe_str(row.iloc[10]),
                "leader_change": _safe_float(row.iloc[11]),
            })
        except (IndexError, Exception):
            continue
    return result


# Positional columns for stock_board_industry_cons_em / stock_board_concept_cons_em:
# 0=序号, 1=代码, 2=名称, 3=最新价, 4=涨跌额, 5=涨跌幅,
# 6=成交量, 7=成交额, 8=振幅, 9=最高, 10=最低, 11=开盘, 12=收盘,
# 13=换手率, 14=市盈率-动态, 15=市净率

def _normalise_cons(df: pd.DataFrame) -> list[dict]:
    result = []
    for _, row in df.iterrows():
        try:
            result.append({
                "code":          _safe_str(row.iloc[1]),
                "name":          _safe_str(row.iloc[2]),
                "price":         _safe_float(row.iloc[3]),
                "change_pct":    _safe_float(row.iloc[5]),
                "volume":        _safe_float(row.iloc[6]),
                "turnover":      _safe_float(row.iloc[7]),
                "high":          _safe_float(row.iloc[9]),
                "low":           _safe_float(row.iloc[10]),
                "turnover_rate": _safe_float(row.iloc[13]),
                "pe":            _safe_float(row.iloc[14]) if len(row) > 14 else None,
                "pb":            _safe_float(row.iloc[15]) if len(row) > 15 else None,
            })
        except (IndexError, Exception):
            continue
    return result


# Fund flow rank columns (stock_sector_fund_flow_rank / 新 stock_fund_flow_sector_rank_em):
# named cols first, positional fallback — see _normalise_flow docstring

def _normalise_flow(df: pd.DataFrame) -> list[dict]:
    """板块资金流排名 → 统一结构。列结构兼容新旧两版接口:
    旧 stock_sector_fund_flow_rank 首列=名称(位置: 名称/涨跌幅/净额/净占比/超大单);
    新 stock_fund_flow_sector_rank_em 首列多一个"序号", 5日/10日 indicator 的列名还带前缀。
    一律按列名子串匹配(名称/涨跌幅/主力净流入-净额/主力净流入-净占比/超大单净流入-净额),
    匹配不到才回退旧位置语义。"""
    cols = list(df.columns)

    def _col(key: str) -> int | None:
        for i, c in enumerate(cols):
            if key in str(c):
                return i
        return None

    i_name = _col("名称")
    i_chg = _col("涨跌幅")
    i_net = _col("主力净流入-净额")
    i_pct = _col("主力净流入-净占比")
    i_main = _col("超大单净流入-净额")
    if i_name is None:                     # 陌生结构 → 旧位置语义兜底
        i_name, i_chg, i_net, i_pct, i_main = 0, 1, 2, 3, 4

    def _val(row, idx: int | None):
        if idx is None or idx >= len(row):
            return None
        return _safe_float(row.iloc[idx])

    result = []
    for _, row in df.iterrows():
        try:
            d = {
                "name":       _safe_str(row.iloc[i_name]),
                "change_pct": _val(row, i_chg),
                "net_flow":   _val(row, i_net),
                "net_flow_pct": _val(row, i_pct),
                "main_flow":  _val(row, i_main),
            }
            result.append(d)
        except Exception:
            continue
    return result


# ── Sina data source (industry boards) ────────────────────────────────────────
# EastMoney push2 is unreachable behind some proxies (TUN/fake-IP hijack), so
# industry boards are sourced from Sina Finance, which exposes the board list
# plus per-constituent PE/PB/market-cap in one place.

import re as _re
import urllib.request as _urlreq

_SINA_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
_SINA_REFERER = "https://finance.sina.com.cn"


def _sina_http(url: str, decode: str = "gbk") -> str:
    req = _urlreq.Request(url, headers={"User-Agent": _SINA_UA, "Referer": _SINA_REFERER})
    return _urlreq.urlopen(req, timeout=12).read().decode(decode, "replace")


def _sina_parse_boards(obj: dict) -> list[dict]:
    """Parse Sina board map → board dicts.

    Each value is CSV: ``node,name,count,avg_price,avg_chg_amt,avg_chg_pct,
    volume,amount,leader_symbol,...,leader_name``.
    """
    boards = []
    for node, line in obj.items():
        parts = str(line).split(",")
        if len(parts) < 13:
            continue
        boards.append({
            "node":       parts[0],
            "name":       parts[1],
            "count":      int(float(parts[2])) if parts[2] else 0,
            "change_pct": _safe_float(parts[5]),
            "amount":     _safe_float(parts[7]),
            "leader":     parts[12],
        })
    return boards


def _sina_board_list(url: str) -> list[dict]:
    raw = _sina_http(url)
    m = _re.search(r"=\s*(\{.*\})", raw, _re.S)
    return _sina_parse_boards(json.loads(m.group(1))) if m else []


def _sina_industry_list() -> list[dict]:
    """新浪行业板块列表 (newSinaHy.php)。"""
    return _sina_board_list("https://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php")


def _sina_concept_list() -> list[dict]:
    """新浪概念板块列表 (newFLJK.php?param=class)，node 前缀 gn_。"""
    return _sina_board_list("https://vip.stock.finance.sina.com.cn/q/view/newFLJK.php?param=class")


def _sina_node_stocks(node: str, count: int = 0) -> list[dict]:
    """新浪板块成分股（含 PE/PB/市值），按需翻页。"""
    per = 80
    pages = max(1, (count + per - 1) // per) if count else 1
    stocks = []
    for page in range(1, pages + 1):
        url = (
            "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
            f"Market_Center.getHQNodeData?page={page}&num={per}&sort=symbol&asc=1"
            f"&node={node}&symbol=&_s_r_a=page"
        )
        try:
            arr = json.loads(_sina_http(url))
        except Exception:
            break
        if not arr:
            break
        for s in arr:
            mcap_wan = _safe_float(s.get("mktcap"))
            stocks.append({
                "code":          _safe_str(s.get("code")),
                "name":          _safe_str(s.get("name")),
                "price":         _safe_float(s.get("trade")),
                "change_pct":    _safe_float(s.get("changepercent")),
                "volume":        _safe_float(s.get("volume")),
                "turnover":      _safe_float(s.get("amount")),
                "high":          _safe_float(s.get("high")),
                "low":           _safe_float(s.get("low")),
                "turnover_rate": _safe_float(s.get("turnoverratio")),
                "pe":            _safe_float(s.get("per")),
                "pb":            _safe_float(s.get("pb")),
                "market_cap":    round(mcap_wan * 10000, 2) if mcap_wan else None,  # 万元→元
            })
        if len(arr) < per:
            break
    return stocks


async def _sina_boards_cached() -> list[dict]:
    ck = "sector:sina_industry_list"
    cached = db_cache.get(ck, _TTL_BOARDS)
    if cached:
        return cached.get("boards", [])
    boards = await asyncio.to_thread(_sina_industry_list)
    if boards:
        db_cache.set(ck, {"boards": boards}, _TTL_BOARDS, category="sector")
    return boards


async def _sina_concept_boards_cached() -> list[dict]:
    ck = "sector:sina_concept_list"
    cached = db_cache.get(ck, _TTL_BOARDS)
    if cached:
        return cached.get("boards", [])
    boards = await asyncio.to_thread(_sina_concept_list)
    if boards:
        db_cache.set(ck, {"boards": boards}, _TTL_BOARDS, category="sector")
    return boards


# ── 行业口径统一(2026-11-23):全站「行业板块」= 同花顺行业(thshy,半导体/元件/…) ──
# 消费端(板块页/拥挤度/板块龙头/超跌/首页/聊天/AI选股/复盘)统一读 kind='ths_industry'
# (sector_summary_warmer 周期预热指数快照+成分股);同花顺行业无快照时回退旧新浪
# 行业 kind='industry'。前端 kind key 仍是 'industry'/'concept',后端在此翻译。

def _industry_boards_snapshot() -> list[dict]:
    """行业板块快照:同花顺行业优先,空回退旧新浪行业(陈旧)。"""
    return (db_cache.get_sector_boards("ths_industry")
            or db_cache.get_sector_boards("industry") or [])


def _industry_kind() -> str:
    """行业成分/历史用的落库 kind:与 _industry_boards_snapshot 同源。"""
    if db_cache.get_sector_boards("ths_industry"):
        return "ths_industry"
    return "industry"


def _crowd_data_kind(kind: str) -> str:
    """拥挤度板块快照/历史的落库 kind:对外 'industry' 翻译成同花顺行业。"""
    return "ths_industry" if kind == "industry" else kind


def _enrich_ths_industry_valuation(boards: list[dict]) -> list[dict]:
    """同花顺行业快照用库内成分补算估值列(avg_pe/median_pe/avg_pb/换手/家数)。

    同花顺指数快照本身无 PE/PB(与概念同构),但成分表(kind=ths_industry,预热器
    灌库)带 pe/换手 —— 一条 SQL 全量取回按板分组补算,板块卡自带指数口径的
    成交额/涨跌家数保留不覆盖。纯 DB 读,不触网;成分未灌的板保持空。"""
    if not boards:
        return boards
    try:
        rows = db_cache._conn().execute(
            "SELECT board, code, name, price, change_pct, turnover_rate, "
            "turnover, market_cap, pe, pb FROM sector_constituents "
            "WHERE kind='ths_industry'"
        ).fetchall()
    except Exception:
        return boards
    by_board: dict[str, list[dict]] = {}
    for r in rows:
        by_board.setdefault(r["board"], []).append(dict(r))
    if not by_board:
        return boards
    out = []
    for b in boards:
        nm = b.get("name") or ""
        stocks = by_board.get(nm)
        if stocks:
            orig_amount = b.get("amount")
            orig_cap = b.get("market_cap")
            b = {**b, **_summarise_industry_board(dict(b), stocks)}
            # 指数口径字段优先(板块卡自带),不回退成成分合计
            if orig_amount is not None:
                b["amount"] = orig_amount
            if orig_cap is not None:
                b["market_cap"] = orig_cap
            # 领涨股:同花顺指数快照无 leader,从库内成分取当日涨幅最高
            leader = max(stocks, key=lambda s: s.get("change_pct") or -1e9, default=None)
            if leader and leader.get("name"):
                b["leader"] = leader["name"]
                b["leader_change"] = leader.get("change_pct")
        out.append(b)
    return out


# ── Industry endpoints ────────────────────────────────────────────────────────

@router.get("/industry")
async def get_industry_boards():
    """All A-share industry boards (同花顺行业指数, thshy 口径)."""
    try:
        boards = _industry_boards_snapshot()
        if not boards:
            raise RuntimeError("空列表")
        return {"boards": boards, "count": len(boards), "type": "industry"}
    except Exception as e:
        logger.warning(f"Industry boards fetch failed: {e}")
        raise HTTPException(status_code=503, detail=f"行业板块数据获取失败: {e}")


@router.get("/industry/{name}")
async def get_industry_stocks(name: str):
    """Constituent stocks for an industry board (同花顺行业, stored in DB)."""
    # 同花顺行业成分:库新鲜直读 -> 在线抓(industry_stocks) -> 库陈旧 -> 旧新浪成分兜底
    if db_cache.sector_constituents_fresh("ths_industry", name, _TTL_STOCKS):
        stocks = db_cache.get_sector_constituents("ths_industry", name) or []
        return {"board": name, "stocks": stocks, "count": len(stocks)}
    try:
        stocks = await asyncio.to_thread(ths_concept.industry_stocks, name)
    except Exception as e:
        logger.warning(f"THS industry cons fetch failed for {name}: {e}")
        stocks = None
    if stocks:
        db_cache.replace_sector_constituents("ths_industry", name, stocks)
        return {"board": name, "stocks": stocks, "count": len(stocks)}
    stale = (db_cache.get_sector_constituents("ths_industry", name)
             or db_cache.get_sector_constituents("industry", name))
    if stale:
        return {"board": name, "stocks": stale, "count": len(stale)}
    # 同花顺行业没有该板块(可能是旧新浪行业名) -> 新浪通路兜底
    try:
        return await _drill_down("industry", name, _sina_boards_cached, "行业板块")
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"industry cons fetch failed for {name}: {e}")
        raise HTTPException(status_code=503, detail=f"行业板块成分股获取失败: {name}")


# ── Concept endpoints (同花顺指数) ─────────────────────────────────────────────
# 概念板块取自同花顺概念指数 (ths_concept)；DB(sector_boards/sector_constituents,
# kind="concept") 作新鲜缓存 + 数据源不可达时的陈旧回退。

async def _ths_concept_boards() -> list[dict] | None:
    """概念板块快照。**用户请求永远只读落库快照，绝不内联抓取**——抓取(373 详情页)
    统一交给后台预热器 `sector_summary_warmer`，避免用户流量在缓存过期后各自触发
    373 次详情页请求、反复撞同花顺限频。仅在「从未落过库」(冷启动)时做一次性兜底抓取。"""
    boards = db_cache.get_sector_boards("concept")
    if boards:
        return boards
    # 冷启动且无任何快照：一次性兜底抓取（含 60% 残缺护栏）。
    fresh = await asyncio.to_thread(ths_concept.concept_boards)
    if fresh:
        db_cache.replace_sector_boards("concept", fresh)
    return fresh or []


def cached_concept_boards() -> list[dict]:
    """已落库的同花顺概念板块（不触发抓取，可能陈旧/为空）。

    供首页榜单 / 聊天上下文等轻量场景复用概念页预热的指数数据，
    为空时调用方自行回退到新浪概念列表。"""
    return db_cache.get_sector_boards("concept") or []


@router.get("/concept")
async def get_concept_boards():
    """All A-share concept boards (同花顺指数). market_cap proxied by turnover so
    the treemap still renders (概念无板块市值)。"""
    boards = await _ths_concept_boards()
    if not boards:
        raise HTTPException(status_code=503, detail="概念板块数据获取失败（同花顺源不可达）")
    return {"boards": boards, "count": len(boards), "type": "concept"}


@router.get("/concept/{name}")
async def get_concept_stocks(name: str):
    """Constituent stocks for a specific concept board (同花顺, stored in DB)."""
    if db_cache.sector_constituents_fresh("concept", name, _TTL_STOCKS):
        stocks = db_cache.get_sector_constituents("concept", name) or []
        return {"board": name, "stocks": stocks, "count": len(stocks)}
    try:
        stocks = await asyncio.to_thread(ths_concept.concept_stocks, name)
    except Exception as e:
        logger.warning(f"THS concept cons fetch failed for {name}: {e}")
        stocks = None
    if stocks:
        db_cache.replace_sector_constituents("concept", name, stocks)
        return {"board": name, "stocks": stocks, "count": len(stocks)}
    stale = db_cache.get_sector_constituents("concept", name)
    if stale:
        return {"board": name, "stocks": stale, "count": len(stale)}
    raise HTTPException(status_code=503, detail=f"概念板块成分股获取失败: {name}")


# ── Fund flow endpoint ────────────────────────────────────────────────────────

@router.get("/fund-flow")
async def get_fund_flow(indicator: str = Query("今日", enum=["今日", "5日", "10日"])):
    """Industry fund flow ranking (net inflow/outflow)."""
    ck = f"fund_flow_v2_{indicator}"    # v2: 新接口列名匹配修复, 甩掉序号错位时代的坏缓存
    cached = _load_cache(ck, _TTL_FLOW)
    if cached:
        return cached

    try:
        # 1.20.45 更名 stock_fund_flow_sector_rank_em, 兼容层解析(参数/列一致)
        fn = resolve_ak_fn("stock_sector_fund_flow_rank")
        if fn is None:
            raise RuntimeError("akshare 板块资金流接口不可用")
        df = await asyncio.to_thread(
            fn,
            indicator=indicator,
            sector_type="行业资金流",
        )
        boards = _normalise_flow(df)
        # Sort by net_flow desc
        boards.sort(key=lambda x: x.get("net_flow") or 0, reverse=True)
        for i, b in enumerate(boards):
            b["rank"] = i + 1
        result = {"indicator": indicator, "boards": boards, "count": len(boards)}
        _save_cache(ck, result)
        return result
    except Exception as e:
        logger.warning(f"Fund flow fetch failed: {e}")
        stale = _load_stale(ck)
        if stale:
            return stale
        raise HTTPException(status_code=503, detail=f"资金流向数据获取失败（非交易时间可能无数据）: {e}")


# ── Industry summary endpoint ─────────────────────────────────────────────────

async def _node_stocks_cached(meta: dict, kind: str) -> list[dict]:
    """Constituents for a board, stored in the sector_constituents table.

    Summary and drill-down share the same per-board rows (keyed kind+name)."""
    name = meta["name"]
    if db_cache.sector_constituents_fresh(kind, name, _TTL_STOCKS):
        return db_cache.get_sector_constituents(kind, name) or []
    stocks = await asyncio.to_thread(_sina_node_stocks, meta["node"], meta["count"])
    stocks.sort(key=lambda x: x.get("change_pct") or 0, reverse=True)
    if stocks:
        db_cache.replace_sector_constituents(kind, name, stocks)
    else:
        stale = db_cache.get_sector_constituents(kind, name)
        if stale:
            return stale
    return stocks


async def _drill_down(kind: str, name: str, boards_loader, label: str) -> dict:
    """Resolve a board's constituents (DB-first, then Sina) for a drill-down."""
    if db_cache.sector_constituents_fresh(kind, name, _TTL_STOCKS):
        stocks = db_cache.get_sector_constituents(kind, name) or []
        return {"board": name, "stocks": stocks, "count": len(stocks)}
    try:
        boards = await boards_loader()
        meta = next((b for b in boards if b["name"] == name or b["node"] == name), None)
        if meta is None:
            raise HTTPException(status_code=404, detail=f"未找到{label}: {name}")
        stocks = await _node_stocks_cached(meta, kind)
        return {"board": name, "stocks": stocks, "count": len(stocks)}
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"{kind} cons fetch failed for {name}: {e}")
        stale = db_cache.get_sector_constituents(kind, name)
        if stale:
            return {"board": name, "stocks": stale, "count": len(stale)}
        raise HTTPException(status_code=503, detail=f"{label}成分股获取失败: {e}")


def _summarise_industry_board(board: dict, stocks: list[dict]) -> dict:
    """Merge board-level stats with aggregated constituent valuations."""
    pe_vals = sorted(s["pe"] for s in stocks
                     if s.get("pe") is not None and 0 < s["pe"] < 1000)
    pb_vals = [s["pb"] for s in stocks if s.get("pb") is not None and s["pb"] > 0]
    amount  = sum(s["turnover"] for s in stocks if s.get("turnover"))

    n = len(pe_vals)
    median_pe = None
    avg_pe = None
    if n:
        median_pe = round(pe_vals[n // 2] if n % 2 else (pe_vals[n // 2 - 1] + pe_vals[n // 2]) / 2, 2)
        avg_pe = round(sum(pe_vals) / n, 2)

    return {
        **board,   # name, change_pct, market_cap, turnover_rate, up_count, down_count, leader, leader_change
        "total":     len(stocks),
        "avg_pe":    avg_pe,
        "median_pe": median_pe,
        "pe_valid":  n,
        "avg_pb":    round(sum(pb_vals) / len(pb_vals), 2) if pb_vals else None,
        "amount":    round(amount, 2) if amount else None,
    }


async def _build_summary(boards: list[dict], prefix: str) -> list[dict]:
    """Aggregate each board's constituents into board-level valuation stats."""
    sem = asyncio.Semaphore(6)

    async def enrich(meta: dict) -> dict:
        async with sem:
            try:
                stocks = await _node_stocks_cached(meta, prefix)
            except Exception as e:
                logger.debug(f"{prefix} summary cons fetch failed for {meta['name']}: {e}")
                stocks = []

        up = sum(1 for s in stocks if (s.get("change_pct") or 0) > 0)
        down = sum(1 for s in stocks if (s.get("change_pct") or 0) < 0)
        mcap = sum(s["market_cap"] for s in stocks if s.get("market_cap"))
        turs = [s["turnover_rate"] for s in stocks if s.get("turnover_rate") is not None]
        leader = max(stocks, key=lambda s: s.get("change_pct") or -1e9, default=None)

        board = {
            "name":          meta["name"],
            "node":          meta.get("node"),
            "change_pct":    meta.get("change_pct"),
            "market_cap":    round(mcap, 2) if mcap else None,
            "turnover_rate": round(sum(turs) / len(turs), 4) if turs else None,
            "up_count":      up,
            "down_count":    down,
            "leader":        (leader or {}).get("name") or meta.get("leader", ""),
            "leader_change": (leader or {}).get("change_pct"),
        }
        return _summarise_industry_board(board, stocks)

    return await asyncio.gather(*[enrich(b) for b in boards])


def _boards_result(kind: str, boards: list[dict]) -> dict:
    return {"boards": boards, "count": len(boards), "type": kind}


async def _summary_endpoint(kind: str, boards_loader, label: str) -> dict:
    # Serve from the sector_boards table while fresh.
    if db_cache.sector_boards_fresh(kind, _TTL_PE):
        return _boards_result(kind, db_cache.get_sector_boards(kind) or [])

    try:
        metas = await boards_loader()
    except Exception as e:
        logger.warning(f"{kind} summary board list fetch failed: {e}")
        stale = db_cache.get_sector_boards(kind)
        if stale:
            return _boards_result(kind, stale)
        raise HTTPException(status_code=503, detail=f"{label}数据获取失败（数据源不可达）: {e}")

    if not metas:
        stale = db_cache.get_sector_boards(kind)
        if stale:
            return _boards_result(kind, stale)
        raise HTTPException(status_code=503, detail=f"{label}列表为空")

    enriched = await _build_summary(metas, kind)
    db_cache.replace_sector_boards(kind, enriched)
    return _boards_result(kind, enriched)


@router.get("/industry-summary")
async def industry_summary():
    """行业板块汇总。**行业=同花顺行业指数**(涨跌幅/资金净流入/成交额为指数口径),
    PE/PB/换手列由库内成分补算(成分未灌的板留空);同花顺行业无快照时回退旧新浪
    聚合口径(含成分估值)。"""
    boards = db_cache.get_sector_boards("ths_industry")
    if boards:
        return _boards_result("industry", _enrich_ths_industry_valuation(boards))
    return await _summary_endpoint("industry", _sina_boards_cached, "行业板块")


@router.get("/concept-summary")
async def concept_summary():
    """All concept boards with 同花顺指数 (涨跌幅/资金净流入/成交额)。

    概念板块无统一板块 PE/PB，故 PE/PB 列留空（成分股下钻仍含 PE）。"""
    boards = await _ths_concept_boards()
    if not boards:
        raise HTTPException(status_code=503, detail="概念板块数据获取失败（同花顺源不可达）")
    return _boards_result("concept", boards)


# ── 板块拥挤度 ─────────────────────────────────────────────────────────────────
# 拥挤度 = 资金/交易/动量/估值在某板块的过度集中度，合成 0-100 评分并分 6 档。
# 主因子用**横截面分位**(在全部板块中排名)，冷启动当天即可算；时序因子(放量
# 倍数 / N日动量 / 成交占比时序分位)在 sector_metric_history 攒够历史后自动叠加。
import bisect

_CROWD_LOOKBACK = 60          # 时序分位/动量回看天数
_MOM_WINDOW     = 20          # N日动量窗口(交易日)
_TS_MIN_PTS     = 5           # 时序因子所需最少历史点

# 因子基础权重(行业含估值；缺失因子按可用权重归一)
_CROWD_WEIGHTS = {
    "amount_share": 0.28,     # 成交额占全市场比 —— 拥挤核心
    "turnover":     0.20,     # 换手率(投机强度)
    "momentum":     0.18,     # 近期动量(过热)
    "valuation":    0.13,     # 估值分位(贵=拥挤；概念无 PE/PB 自动跳过)
    "breadth":      0.12,     # 赚钱效应一致性(上涨家数占比)
    "volume":       0.14,     # 放量倍数(今日量 vs 自身均量；无历史跳过)
}

# 因子中文短名(用于归因/关键特征标签)
_FACTOR_LABEL = {
    "amount_share": "资金集中",
    "turnover":     "换手过热",
    "momentum":     "动量过热",
    "valuation":    "估值偏贵",
    "breadth":      "普涨一致",
    "volume":       "放量异动",
}

_BANDS = [
    (85, "极度拥挤", "extreme"),
    (70, "拥挤",     "high"),
    (55, "偏热",     "warm"),
    (40, "中性",     "neutral"),
    (25, "偏冷",     "cool"),
    (0,  "冷清",     "cold"),
]


def _band_of(score: float) -> tuple[str, str]:
    for lo, label, key in _BANDS:
        if score >= lo:
            return label, key
    return "冷清", "cold"


def _pctile_map(pairs: list[tuple[int, float | None]]) -> dict[int, float]:
    """横截面分位(0-100，升序：值越大分位越高)。并列取平均秩。"""
    valid = [(i, v) for i, v in pairs if v is not None]
    if not valid:
        return {}
    if len(valid) == 1:
        return {valid[0][0]: 50.0}
    svals = sorted(v for _, v in valid)
    n = len(svals)
    out = {}
    for i, v in valid:
        lo = bisect.bisect_left(svals, v)
        hi = bisect.bisect_right(svals, v)
        rank = (lo + hi - 1) / 2.0
        out[i] = round(rank / (n - 1) * 100, 1)
    return out


def _ts_percentile(series: list[float], value: float) -> float | None:
    """value(今日，外部样本)在自身历史 series 中的时序分位(0-100)。

    用 (低于数 + 0.5·并列数)/n 公式 —— value 超出历史区间时自然落在 0/100，
    不会像横截面 /(n-1) 那样越界(>100)。"""
    vals = [v for v in series if v is not None]
    if len(vals) < _TS_MIN_PTS:
        return None
    svals = sorted(vals)
    n = len(svals)
    lo = bisect.bisect_left(svals, value)
    hi = bisect.bisect_right(svals, value)
    rank = (lo + hi) / 2.0
    return round(rank / n * 100, 1)


def _compute_crowding(kind: str, boards: list[dict], history: dict[str, list[dict]],
                      store_history: bool = False) -> dict:
    """从板块快照(横截面) + 历史(时序)合成拥挤度。

    返回 {boards, summary, has_history, history_days}。``store_history`` 为真时
    把当日合成分写回 sector_metric_history(供趋势对比)。
    """
    boards = [b for b in boards if b.get("name")]
    total_amount = sum((b.get("amount") or 0) for b in boards) or 1.0
    hist_days = max((len(v) for v in history.values()), default=0)
    has_history = hist_days >= _TS_MIN_PTS

    # ── 1) 每板块原始因子值 ──────────────────────────────────────
    rows = []
    for b in boards:
        name = b["name"]
        amount = b.get("amount") or 0
        share = amount / total_amount * 100        # 成交占比 %
        hseries = history.get(name, [])
        hist_amts   = [h["amount"] for h in hseries if h.get("amount")]
        hist_shares = [h["amount_share"] for h in hseries if h.get("amount_share") is not None]
        hist_chgs   = [h["change_pct"] for h in hseries if h.get("change_pct") is not None]

        # 动量：近 N 日累计涨幅(历史 change_pct 求和)；无历史回退当日涨跌
        momentum = None
        if len(hist_chgs) >= 3:
            momentum = round(sum(hist_chgs[-_MOM_WINDOW:]), 2)
        else:
            momentum = b.get("change_pct")

        # 放量倍数：今日成交额 / 自身历史均量(剔今日)
        volume_surge = None
        if len(hist_amts) >= _TS_MIN_PTS:
            base = hist_amts[:-1] if len(hist_amts) > 1 else hist_amts
            avg = sum(base) / len(base) if base else 0
            if avg > 0 and amount > 0:
                volume_surge = round(amount / avg, 2)

        # 成交占比时序分位 + 趋势
        share_ts_pct = _ts_percentile(hist_shares, share) if hist_shares else None
        trend_delta = None
        if len(hist_shares) >= 3:
            base_share = sum(hist_shares) / len(hist_shares)
            trend_delta = round(share - base_share, 3)

        up = b.get("up_count") or 0
        tot = b.get("total") or (up + (b.get("down_count") or 0)) or 0
        breadth = (up / tot * 100) if tot else None

        rows.append({
            "b": b, "name": name, "share": round(share, 3), "amount": amount,
            "_raw": {
                "amount_share": share,
                "turnover":     b.get("turnover_rate"),
                "momentum":     momentum,
                "valuation":    b.get("avg_pb"),
                "breadth":      breadth,
                "volume":       volume_surge,
            },
            "momentum_nd":  momentum,
            "volume_surge": volume_surge,
            "share_ts_pct": share_ts_pct,
            "trend_delta":  trend_delta,
        })

    # ── 2) 各因子横截面分位 ──────────────────────────────────────
    pct_by_factor: dict[str, dict[int, float]] = {}
    for f in _CROWD_WEIGHTS:
        pct_by_factor[f] = _pctile_map([(i, r["_raw"][f]) for i, r in enumerate(rows)])

    # ── 3) 合成 + 分档 + 归因 ────────────────────────────────────
    out_boards = []
    for i, r in enumerate(rows):
        factors = {}
        contrib = {}                  # 每因子对总分的贡献(归一后) = w*p/den
        num = den = 0.0
        for f, w in _CROWD_WEIGHTS.items():
            p = pct_by_factor[f].get(i)
            factors[f] = p
            if p is not None:
                num += w * p
                den += w
        crowding = round(num / den, 1) if den else 50.0
        for f, w in _CROWD_WEIGHTS.items():
            p = factors[f]
            contrib[f] = round(w * p / den, 1) if (p is not None and den) else None
        label, band_key = _band_of(crowding)
        b = r["b"]
        td = r["trend_delta"]
        trend = "up" if (td or 0) > 0.02 else "down" if (td or 0) < -0.02 else "flat"

        # 主导因子：贡献最大者(只在拥挤度偏高时才有归因意义)
        valid_contrib = {f: c for f, c in contrib.items() if c is not None}
        lead_factor = max(valid_contrib, key=valid_contrib.get) if valid_contrib else None

        # 关键特征标签：分位 ≥75 的因子(按分位降序，最多 3 个)，外加放量/抬升信号
        tags = []
        hi_factors = sorted(
            [(f, factors[f]) for f in _CROWD_WEIGHTS if (factors[f] or 0) >= 75],
            key=lambda x: x[1], reverse=True,
        )
        for f, _p in hi_factors[:3]:
            tags.append(_FACTOR_LABEL[f])
        if (r["volume_surge"] or 0) >= 2 and "放量异动" not in tags:
            tags.append("放量异动")
        if trend == "up" and (r["share_ts_pct"] or 0) >= 70 and "占比抬升" not in tags:
            tags.append("占比抬升")

        # 风险信号：高位拥挤+上涨动量=踩踏风险；低位+占比抬升=左侧蓄势
        mom = r["momentum_nd"] or 0
        if crowding >= 70 and mom > 0:
            signal = "risk"
        elif crowding >= 70:
            signal = "fade"           # 高拥挤但动量转弱=退潮
        elif crowding <= 35 and trend == "up":
            signal = "watch"          # 低位关注度抬升
        else:
            signal = "normal"

        out_boards.append({
            "name":         r["name"],
            "crowding":     crowding,
            "band":         band_key,
            "band_label":   label,
            "factors":      factors,             # {factor: 分位 or None}
            "contrib":      contrib,             # {factor: 对总分贡献 or None}
            "lead_factor":  lead_factor,         # 主导因子 key
            "lead_label":   _FACTOR_LABEL.get(lead_factor) if lead_factor else None,
            "tags":         tags,                # 关键特征中文标签
            "signal":       signal,              # risk|fade|watch|normal
            "amount_share": r["share"],          # %
            "amount":       r["amount"],
            "change_pct":   b.get("change_pct"),
            "turnover_rate": b.get("turnover_rate"),
            "avg_pb":       b.get("avg_pb"),
            "median_pe":    b.get("median_pe"),
            "momentum_nd":  r["momentum_nd"],
            "volume_surge": r["volume_surge"],
            "net_flow":     b.get("net_flow"),
            "market_cap":   b.get("market_cap"),
            "up_count":     b.get("up_count"),
            "down_count":   b.get("down_count"),
            "leader":       b.get("leader"),
            "share_ts_pct": r["share_ts_pct"],
            "trend":        trend,
            "trend_delta":  td,
        })

    out_boards.sort(key=lambda x: x["crowding"], reverse=True)

    # ── 4) 市场概览 ──────────────────────────────────────────────
    scores = sorted(x["crowding"] for x in out_boards)
    n = len(scores)
    median = scores[n // 2] if n % 2 else (scores[n // 2 - 1] + scores[n // 2]) / 2 if n else 0
    avg = round(sum(scores) / n, 1) if n else 0
    band_counts = {}
    for x in out_boards:
        band_counts[x["band"]] = band_counts.get(x["band"], 0) + 1
    bands_summary = [
        {"band": key, "label": label, "count": band_counts.get(key, 0)}
        for lo, label, key in _BANDS
    ]
    hot = sum(1 for x in out_boards if x["crowding"] >= 70)
    hot_ratio = hot / n if n else 0
    regime = ("过热" if hot_ratio >= 0.18 else "升温" if hot_ratio >= 0.10
              else "均衡" if hot_ratio >= 0.04 else "清淡")
    rising = sorted(
        [x for x in out_boards if x.get("trend_delta") is not None],
        key=lambda x: x["trend_delta"], reverse=True,
    )[:5]
    risk_count = sum(1 for x in out_boards if x.get("signal") == "risk")

    if store_history:
        today = _dt.date.today().isoformat()
        db_cache.sector_history_append(kind, today, [
            {"name": x["name"], "change_pct": x["change_pct"],
             "turnover_rate": x["turnover_rate"], "amount": x["amount"],
             "market_cap": x["market_cap"], "net_flow": x["net_flow"],
             "amount_share": x["amount_share"], "crowding": x["crowding"]}
            for x in out_boards
        ])

    return {
        "kind": kind,
        "count": n,
        "has_history": has_history,
        "history_days": hist_days,
        "summary": {
            "avg": avg,
            "median": round(median, 1),
            "temp": round(median, 1),
            "regime": regime,
            "hot_count": hot,
            "risk_count": risk_count,
            "bands": bands_summary,
            "most_crowded": [x["name"] for x in out_boards[:5]],
            "rising": [{"name": x["name"], "delta": x["trend_delta"],
                        "crowding": x["crowding"]} for x in rising],
        },
        "boards": out_boards,
    }


# ── 历史回填：3因子近似拥挤度(成交占比+动量+放量) ──────────────────────────────
# 系统上线后才每日追加 sector_metric_history，早期历史为空。用本地 stock_kline
# (已有~350交易日日K)聚合回填：成交额=close×volume×100、涨跌=close pct_change，
# 按当前成分股快照聚合到板块 -> 成交占比/20日动量/放量倍数 三因子横截面分位合成。
# 缺历史换手/估值/赚钱效应 -> 与实时6因子绝对值不可比，仅供趋势对比，approx=1 标记。
_BACKILL_RUN: dict[str, bool] = {}
_BACKILL_W = {"amount_share": 0.28, "momentum": 0.18, "volume": 0.14}  # 归一用


def _backfill_crowding_sync(kind: str, lookback: int = 250) -> int:
    """同步回填 ~1年板块拥挤度历史(3因子近似)。返回回填的交易日数。

    成分股用当前快照(历史变动无法还原)；已有数据的日期不覆盖(保留实时6因子)。
    """
    import pandas as pd
    boards = db_cache.get_sector_boards(kind) or []
    names = [b["name"] for b in boards if b.get("name")]
    if not names:
        logger.warning(f"backfill {kind}: 板块列表为空，跳过")
        return 0
    # code -> [boards] 反向映射(当前成分股快照)
    code2boards: dict[str, list[str]] = {}
    for nm in names:
        for s in (db_cache.get_sector_constituents(kind, nm) or []):
            code = str(s.get("code") or "").strip()
            if code:
                code2boards.setdefault(code, []).append(nm)
    if not code2boards:
        logger.warning(f"backfill {kind}: 成分股表为空，跳过(概念侧需先补抓成分股)")
        return 0

    # 一次性读 stock_kline(分批避 IN 占位符 999 上限)
    conn = db_cache._conn()
    codes = list(code2boards.keys())
    frames: list = []
    for i in range(0, len(codes), 900):
        ch = codes[i:i + 900]
        qmarks = ",".join("?" * len(ch))
        frames.append(pd.read_sql_query(
            f"SELECT code, date, close, volume FROM stock_kline "
            f"WHERE period='day' AND code IN ({qmarks})", conn, params=ch))
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    if df.empty:
        logger.warning(f"backfill {kind}: stock_kline 无匹配日K")
        return 0
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce")
    df = df.dropna(subset=["close", "volume"])
    df["amount"] = df["close"] * df["volume"] * 100.0            # 成交额(元)，volume单位:手
    df = df.sort_values(["code", "date"])
    df["chg"] = df.groupby("code")["close"].pct_change() * 100.0
    df["chg"] = df["chg"].fillna(0.0)
    df["board"] = df["code"].map(code2boards)
    df = df.explode("board").dropna(subset=["board"])
    if df.empty:
        return 0
    # 逐日聚合到板块:成交额=sum;涨跌=按成交额加权
    df["chg_amt"] = df["chg"] * df["amount"]
    g = df.groupby(["date", "board"])
    agg = g.agg(amount=("amount", "sum"), chg_amt=("chg_amt", "sum")).reset_index()
    agg["change_pct"] = agg["chg_amt"] / agg["amount"]
    agg = agg.drop(columns=["chg_amt"])

    amt = agg.pivot(index="date", columns="board", values="amount").sort_index()
    chg = agg.pivot(index="date", columns="board", values="change_pct").sort_index()
    total = amt.sum(axis=1).replace(0, pd.NA)
    share = amt.div(total, axis=0) * 100.0                        # 成交占比 %
    mom = chg.rolling(20, min_periods=3).sum()                   # 20日动量
    mom = mom.fillna(chg)                                         # <3日回退当日
    avg_amt = amt.rolling(5, min_periods=5).mean().shift(1)      # 过去均量(剔今日)
    vol = amt.div(avg_amt)                                        # 放量倍数

    dates = amt.index.tolist()[-lookback:]
    # 已有数据的日期(实时6因子或之前回填)不覆盖
    existing: set[str] = set()
    try:
        ex = db_cache._conn().execute(
            "SELECT DISTINCT date FROM sector_metric_history WHERE kind=?", (kind,)).fetchall()
        existing = {r["date"] for r in ex}
    except Exception:
        pass

    filled = 0
    for d in dates:
        if d in existing:
            continue
        shares = share.loc[d].dropna()
        if shares.empty:
            continue
        sp = _pctile_map([(b, float(v)) for b, v in shares.items()])
        mp = _pctile_map([(b, float(v)) for b, v in mom.loc[d].items() if pd.notna(v)])
        vp = _pctile_map([(b, float(v)) for b, v in vol.loc[d].items() if pd.notna(v)])
        rows = []
        for b in amt.columns:
            a = amt.loc[d, b]
            if not pd.notna(a):
                continue
            s = share.loc[d, b]
            c = chg.loc[d, b]
            p1, p2, p3 = sp.get(b), mp.get(b), vp.get(b)
            num = den = 0.0
            if p1 is not None:
                num += _BACKILL_W["amount_share"] * p1; den += _BACKILL_W["amount_share"]
            if p2 is not None:
                num += _BACKILL_W["momentum"] * p2; den += _BACKILL_W["momentum"]
            if p3 is not None:
                num += _BACKILL_W["volume"] * p3; den += _BACKILL_W["volume"]
            crowding = round(num / den, 1) if den else None
            if crowding is None:
                continue
            rows.append({
                "name": b,
                "change_pct": round(float(c), 2) if pd.notna(c) else None,
                "amount": round(float(a), 2),
                "amount_share": round(float(s), 3) if pd.notna(s) else None,
                "crowding": crowding,
                "approx": 1,
            })
        if rows:
            db_cache.sector_history_append(kind, d, rows)
            filled += 1
    logger.info(f"backfill {kind}: 回填 {filled} 个交易日(3因子近似)，板块 {len(amt.columns)} 个")
    return filled


async def backfill_sector_history(kind: str, lookback: int = 250) -> int:
    """回填 ~1年板块拥挤度历史(3因子近似)，后台线程跑，防重入。"""
    if _BACKILL_RUN.get(kind):
        logger.debug(f"backfill {kind}: 已在跑，跳过")
        return 0
    _BACKILL_RUN[kind] = True
    try:
        return await asyncio.to_thread(_backfill_crowding_sync, kind, lookback)
    except Exception as e:
        logger.warning(f"backfill {kind} 失败: {e}")
        return 0
    finally:
        _BACKILL_RUN[kind] = False


async def _crowding_boards(kind: str) -> list[dict]:
    """拥挤度所需的板块快照：优先读 sector_boards 落库(预热器维护)，
    冷启动时回退到对应汇总加载。``kind`` 传对外口径('industry'/'concept')，
    行业在此翻译成同花顺行业 kind='ths_industry'。"""
    db_kind = _crowd_data_kind(kind)
    boards = db_cache.get_sector_boards(db_kind)
    if boards:
        if db_kind == "ths_industry":
            # 估值因子(权重13%)需要 PE:成分补算后行业拥挤度保留估值维度
            boards = _enrich_ths_industry_valuation(boards)
        return boards
    if db_kind == "concept":
        return await _ths_concept_boards() or []
    if db_kind == "ths_industry":
        # 同花顺行业快照缺失:回退旧新浪行业(陈旧),保证拥挤度页不整段空
        return db_cache.get_sector_boards("industry") or []
    # 旧新浪行业直调(兼容未知调用):同花顺行业优先
    return _industry_boards_snapshot()


@router.get("/crowding")
async def get_crowding(
    kind: str = Query("industry", enum=["industry", "concept"]),
    lookback: int = Query(_CROWD_LOOKBACK, ge=5, le=250),
):
    """板块拥挤度：多因子合成 0-100 评分 + 6 档分类 + 市场拥挤温度概览。

    每个板块都有评分(不止前 N%)，附各因子横截面分位、成交占比时序分位与趋势。
    ``kind`` 为对外口径；行业数据的落库 kind 是 ths_industry(同花顺行业)。"""
    boards = await _crowding_boards(kind)
    if not boards:
        raise HTTPException(status_code=503,
                            detail=f"{'概念' if kind=='concept' else '行业'}板块数据未就绪，请稍后重试")
    db_kind = _crowd_data_kind(kind)
    history = await asyncio.to_thread(db_cache.sector_history_load, db_kind, lookback)
    result = await asyncio.to_thread(_compute_crowding, db_kind, boards, history, False)
    return result


@router.get("/crowding-trend")
async def get_crowding_trend(
    name: str = Query(..., min_length=1),
    kind: str = Query("industry", enum=["industry", "concept"]),
    lookback: int = Query(250, ge=5, le=400),
):
    """单一板块近一年（默认 250 交易日）拥挤度趋势：逐日合成拥挤度 + 成交占比。

    数据来自 sector_metric_history（预热器每日追加当日合成分），首次上线时历史
    较短，会随天数累积逐渐变长。行业数据的落库 kind 是 ths_industry。"""
    rows = await asyncio.to_thread(db_cache.sector_history_one, _crowd_data_kind(kind), name, lookback)
    points = [
        {
            "date":          r["date"],
            "crowding":      _safe_float(r.get("crowding")),
            "amount_share":  _safe_float(r.get("amount_share")),
            "change_pct":    _safe_float(r.get("change_pct")),
            "turnover_rate": _safe_float(r.get("turnover_rate")),
            "approx":        int(r["approx"]) if r.get("approx") else 0,
        }
        for r in rows if r.get("crowding") is not None
    ]
    return {"kind": kind, "name": name, "count": len(points), "points": points}


@router.get("/crowding-trend-batch")
async def get_crowding_trend_batch(
    names: str = Query(..., min_length=1, description="逗号分隔的板块名，最多8个"),
    kind: str = Query("industry", enum=["industry", "concept"]),
    lookback: int = Query(250, ge=5, le=400),
):
    """多板块近一年拥挤度趋势对比(最多8个)，供前端多选对比图。

    每个板块返回 ``{name, points}``，points 含 date/crowding/amount_share/approx。
    """
    name_list = [n.strip() for n in names.split(",") if n.strip()][:8]
    if not name_list:
        raise HTTPException(status_code=400, detail="names 不能为空")
    series = []
    db_kind = _crowd_data_kind(kind)
    for nm in name_list:
        rows = await asyncio.to_thread(db_cache.sector_history_one, db_kind, nm, lookback)
        pts = [
            {
                "date":         r["date"],
                "crowding":     _safe_float(r.get("crowding")),
                "amount_share": _safe_float(r.get("amount_share")),
                "approx":       int(r["approx"]) if r.get("approx") else 0,
            }
            for r in rows if r.get("crowding") is not None
        ]
        series.append({"name": nm, "points": pts})
    return {"kind": kind, "lookback": lookback, "series": series}


# ── 拥挤度 × 涨跌关联回测 + AI 规律总结 ──────────────────────────────────────
# 把 sector_metric_history 的「当日拥挤度」与「后续 1/5/20 日涨跌」配对回测，
# 调 GLM-5.2 总结可操作规律。行业侧 253 天样本已验证：拥挤度是动量确认信号
# （横截面越高后续越好），但时序拥挤度（自身历史分位）呈反转，两者方向相反。
# 概念侧数据不足时降级，不调 AI。结果按 kind 缓存 6h。

_CROWD_INSIGHT_SYSTEM = """你是A股量化研究员。基于给定的「板块拥挤度与后续涨跌」历史回测统计，总结出可落地、可操作的规律。

要求：
1. 先点明最核心、最反直觉的发现（一两句）。
2. 区分「有效信号」与「失效信号」——哪些能指导操作，哪些直觉但其实没用。
3. 把「横截面拥挤度」与「时序拥挤度(自身历史分位)」的区别讲清楚（两者方向是否相反）。
4. 给出3-5条具体可操作结论（什么情况关注/回避、持有多久）。
5. 诚实标注样本局限（样本期、牛熊beta、概念侧覆盖等），不要过度宣称。
用中文，分点，markdown，800字以内。直接给结论，不要复述原始数字表。"""

_CROWD_INSIGHT_TTL = 6 * 3600   # AI 总结缓存 6h（统计 + 调用较贵，无需实时）


def _compound_ret(chgs) -> float | None:
    """复合累计收益(%)。任一 None/NaN 返回 None。"""
    p = 1.0
    for x in chgs:
        if x is None:
            return None
        try:
            x = float(x)
        except (TypeError, ValueError):
            return None
        if math.isnan(x):
            return None
        p *= (1 + x / 100.0)
    return round((p - 1) * 100, 4)


def _stat_block(vals) -> dict | None:
    """{n, mean, med, win} 或 None。win=上涨占比%。"""
    v = []
    for x in vals:
        if x is None:
            continue
        try:
            x = float(x)
        except (TypeError, ValueError):
            continue
        if math.isnan(x):
            continue
        v.append(x)
    n = len(v)
    if not n:
        return None
    s = sorted(v)
    med = s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2
    return {"n": n, "mean": round(sum(v) / n, 4), "med": round(med, 4),
            "win": round(sum(1 for x in v if x > 0) / n * 100, 1)}


def _pearson(xs, ys) -> float | None:
    pts = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    n = len(pts)
    if n < 30:
        return None
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    cov = sum((p[0] - mx) * (p[1] - my) for p in pts)
    vx = sum((p[0] - mx) ** 2 for p in pts)
    vy = sum((p[1] - my) ** 2 for p in pts)
    if vx <= 0 or vy <= 0:
        return None
    return round(cov / math.sqrt(vx * vy), 3)


def _crowding_return_stats(kind: str, lookback: int = 250) -> dict | None:
    """回测拥挤度 -> 后续涨跌 关联。数据不足返回 None。

    t 日拥挤度与 t+1/+5/+20 日复合收益配对，统计 6 档后续收益、相关性、
    成交占比时序极端、踩踏信号验证。返回结构喂给 AI 生成规律总结。"""
    history = db_cache.sector_history_load(kind, lookback)
    if not history:
        return None

    samples = []
    approx_cnt = 0
    dates: set[str] = set()
    for name, arr in history.items():
        n = len(arr)
        for i in range(n):
            cr = arr[i].get("crowding")
            if cr is None:
                continue
            d = arr[i].get("date")
            if d:
                dates.add(d)
            if arr[i].get("approx"):
                approx_cnt += 1
            chg_today = arr[i].get("change_pct")
            ret1 = arr[i + 1].get("change_pct") if i + 1 < n else None
            ret5 = _compound_ret([arr[j].get("change_pct") for j in range(i + 1, i + 6)]) if i + 5 < n else None
            ret20 = _compound_ret([arr[j].get("change_pct") for j in range(i + 1, i + 21)]) if i + 20 < n else None
            prev5 = arr[i - 5].get("crowding") if i - 5 >= 0 else None
            d5 = (cr - prev5) if prev5 is not None else None
            samples.append({"name": name, "date": d, "cr": cr, "chg_today": chg_today,
                            "ret1": ret1, "ret5": ret5, "ret20": ret20, "d5": d5,
                            "share": arr[i].get("amount_share")})

    if len(samples) < 200:
        return None

    # 1) 6 档 × 后续收益
    bands = []
    for lo, label, _key in _BANDS:
        grp = [s for s in samples if s["cr"] >= lo]
        s1 = _stat_block([s["ret1"] for s in grp])
        if not s1:
            continue
        s5 = _stat_block([s["ret5"] for s in grp])
        s20 = _stat_block([s["ret20"] for s in grp])
        bands.append({"band": label, "lo": lo, "n": s1["n"],
                      "ret1_mean": s1["mean"], "ret1_win": s1["win"],
                      "ret5_mean": s5["mean"] if s5 else None, "ret5_win": s5["win"] if s5 else None,
                      "ret20_mean": s20["mean"] if s20 else None, "ret20_win": s20["win"] if s20 else None})

    # 2) 成交占比时序极端(相对自身历史分位) -> 后续 5 日
    sbn = {(s["name"], s["date"]): s for s in samples}
    share_hi: list[dict] = []
    share_lo: list[dict] = []
    for name, arr in history.items():
        shs = sorted([a.get("amount_share") for a in arr if a.get("amount_share") is not None])
        if len(shs) < 20:
            continue
        nn = len(shs)
        for a in arr:
            sh = a.get("amount_share")
            if sh is None:
                continue
            cnt = sum(1 for v in shs if v < sh)
            tie = sum(1 for v in shs if v == sh)
            pct = (cnt + tie / 2) / nn * 100
            s = sbn.get((name, a.get("date")))
            if not s:
                continue
            if pct >= 90:
                share_hi.append(s)
            elif pct <= 10:
                share_lo.append(s)
    sh5_hi = _stat_block([s["ret5"] for s in share_hi])
    sh5_lo = _stat_block([s["ret5"] for s in share_lo])

    # 3) 「踩踏风险」信号验证: 高拥挤(≥70)+当日涨 -> 后续 5 日
    risk = [s for s in samples if s["cr"] >= 70 and (s["chg_today"] or 0) > 0]
    risk5 = _stat_block([s["ret5"] for s in risk])

    # 4) 相关性
    corr = {
        "today":    _pearson([s["cr"] for s in samples], [s["chg_today"] for s in samples]),
        "next1":    _pearson([s["cr"] for s in samples], [s["ret1"] for s in samples]),
        "next5":    _pearson([s["cr"] for s in samples], [s["ret5"] for s in samples]),
        "next20":   _pearson([s["cr"] for s in samples], [s["ret20"] for s in samples]),
        "d5_next5": _pearson([s["d5"] for s in samples], [s["ret5"] for s in samples]),
    }

    boards = {s["name"] for s in samples}
    return {
        "bands": bands,
        "corr": corr,
        "share_extreme": {"hi90_ret5": sh5_hi, "lo10_ret5": sh5_lo},
        "risk_signal": {"ret5": risk5, "n": len(risk)},
        "meta": {
            "n_samples": len(samples),
            "n_boards": len(boards),
            "history_days": len(dates),
            "approx_ratio": round(approx_cnt / len(samples), 2) if samples else 0,
        },
    }


def _crowding_stats_text(r: dict) -> str:
    """把统计结构格式化成喂给 AI 的文本。"""
    m = r["meta"]
    L = [f"回测标的：A股{r.get('_kind','行业')}板块 | 样本：{m['n_samples']}个板块-日 | "
         f"覆盖{m['n_boards']}个板块 | 历史{m['history_days']}个交易日"
         f"（其中{int(m['approx_ratio']*100)}%为日K回填3因子近似段）"]
    L.append("\n【拥挤度6档 × 后续涨跌】(拥挤度=资金/换手/动量/估值/赚钱效应/放量六因子横截面分位合成0-100)")
    L.append(f"{'档位':<8}{'样本':>6}{'次日均值':>9}{'次日胜率':>8}{'5日均值':>9}{'5日胜率':>8}{'20日均值':>10}{'20日胜率':>9}")
    for b in r["bands"]:
        L.append(f"{b['band']:<8}{b['n']:>6}{b['ret1_mean']:>8.2f}%{b['ret1_win']:>7.0f}%"
                 f"{b['ret5_mean']:>8.2f}%{b['ret5_win']:>7.0f}%"
                 f"{b['ret20_mean']:>9.2f}%{b['ret20_win']:>8.0f}%")
    c = r["corr"]
    L.append("\n【相关性(Pearson)】")
    L.append(f"拥挤度 vs 当日涨跌(同步): {c['today']:+.3f}" if c['today'] is not None else "拥挤度 vs 当日涨跌: N/A")
    L.append(f"拥挤度 vs 次日涨跌: {c['next1']:+.3f}" if c['next1'] is not None else "拥挤度 vs 次日涨跌: N/A")
    L.append(f"拥挤度 vs 5日收益: {c['next5']:+.3f}" if c['next5'] is not None else "拥挤度 vs 5日收益: N/A")
    L.append(f"拥挤度 vs 20日收益: {c['next20']:+.3f}" if c['next20'] is not None else "拥挤度 vs 20日收益: N/A")
    L.append(f"5日拥挤度变化 vs 5日收益: {c['d5_next5']:+.3f}" if c['d5_next5'] is not None else "5日拥挤度变化 vs 5日收益: N/A")
    se = r["share_extreme"]
    L.append("\n【成交占比时序极端 × 后续5日】(板块成交占全市场比 相对自身历史的分位)")
    if se["hi90_ret5"]:
        L.append(f"占比≥自身90分位(创自身新高): 5日均{se['hi90_ret5']['mean']:+.2f}% 胜率{se['hi90_ret5']['win']:.0f}% N={se['hi90_ret5']['n']}")
    if se["lo10_ret5"]:
        L.append(f"占比≤自身10分位(创自身新低): 5日均{se['lo10_ret5']['mean']:+.2f}% 胜率{se['lo10_ret5']['win']:.0f}% N={se['lo10_ret5']['n']}")
    rs = r["risk_signal"]
    L.append("\n【「踩踏风险」信号验证】高拥挤(≥70)+当日上涨 -> 后续5日")
    if rs["ret5"]:
        L.append(f"5日均{rs['ret5']['mean']:+.2f}% 胜率{rs['ret5']['win']:.0f}% N={rs['n']}")
    return "\n".join(L)


@router.get("/crowding-insight")
async def get_crowding_insight(
    kind: str = Query("industry", enum=["industry", "concept"]),
    force: bool = Query(False, description="强制重新生成(忽略缓存)"),
):
    """拥挤度 × 涨跌关联回测 + AI 规律总结。

    返回 6 档后续收益统计、相关性、成交占比时序极端、踩踏信号验证，
    以及 GLM-5.2 基于统计生成的可操作规律总结。按 kind 缓存 6h。
    概念侧历史不足时返回 ``ready=false``，不调 AI。"""
    ck = f"crowding_insight:{kind}"
    if not force:
        cached = db_cache.get(ck, _CROWD_INSIGHT_TTL)
        if cached:
            return cached

    db_kind = _crowd_data_kind(kind)
    stats = await asyncio.to_thread(_crowding_return_stats, db_kind)
    if stats is None:
        # 数据不足:不调 AI,告诉前端需积累多少天
        history = db_cache.sector_history_load(db_kind, 10)
        days = max((len(v) for v in history.values()), default=0)
        return {"kind": kind, "ready": False,
                "reason": "历史数据不足，需积累约 30 个交易日",
                "history_days": days, "need": 30}

    stats["_kind"] = "行业" if kind == "industry" else "概念"
    stats_text = _crowding_stats_text(stats)
    stats.pop("_kind", None)

    summary = ""
    try:
        from quantforge.api.ai_client import chat
        summary = await chat(
            system=_CROWD_INSIGHT_SYSTEM, user=stats_text,
            max_tokens=1600, caller="crowding_insight",
            disable_reasoning=True,
        )
    except Exception as e:
        logger.warning(f"crowding-insight AI summary failed ({kind}): {e}")
        summary = "（AI 总结生成失败，稍后点击刷新重试）"

    payload = {
        "kind": kind, "ready": True, "stats": stats, "summary": summary,
        "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "n_samples": stats["meta"]["n_samples"],
        "history_days": stats["meta"]["history_days"],
    }
    db_cache.set(ck, payload, _CROWD_INSIGHT_TTL, category="sector")
    return payload


# ── 板块汇总后台预热 ───────────────────────────────────────────────────────────
# 概念板块冷抓要逐个请求 ~373 个同花顺详情页(~30-75s)；行业汇总要聚合成分股估值。
# 缓存(sector_boards 表, TTL=_TTL_PE=20min)一旦过期，下一个访问的用户就要扛整段冷抓。
# 本预热器周期性地在后台重灌 DB，使前台访问几乎永远命中缓存(实测 <0.1s)。


def _history_days(kind: str) -> int:
    """sector_metric_history 已积累的交易日数(distinct date)。"""
    try:
        r = db_cache._conn().execute(
            "SELECT COUNT(DISTINCT date) AS n FROM sector_metric_history WHERE kind=?",
            (kind,),
        ).fetchone()
        return int(r["n"]) if r else 0
    except Exception:
        return 0


async def _backfill_concept_constituents(batch: int = 15) -> int:
    """分批补抓缺失的概念成分股(同花顺源，限频敏感，小批量)。

    概念板块在 sector_boards 有但 sector_constituents 缺失的，每轮抓 ``batch`` 个。
    被限频立即 break，下轮再试。返回本轮成功抓取的概念数。
    """
    return await _backfill_ths_constituents("concept", batch)


async def _backfill_ths_constituents(kind: str, batch: int = 15) -> int:
    """分批补抓缺失的同花顺板块成分股(concept/ths_industry 共用，限频敏感)。

    板块在 sector_boards 有但 sector_constituents 缺失的，每轮抓 ``batch`` 个。
    被限频立即 break，下轮再试。返回本轮成功抓取的板块数。"""
    fetch = ths_concept.concept_stocks if kind == "concept" else ths_concept.industry_stocks
    boards = db_cache.get_sector_boards(kind) or []
    if not boards:
        return 0
    have: set[str] = set()
    try:
        rows = db_cache._conn().execute(
            f"SELECT DISTINCT board FROM sector_constituents WHERE kind='{kind}'"
        ).fetchall()
        have = {r["board"] for r in rows}
    except Exception:
        pass
    missing = [b["name"] for b in boards if b.get("name") and b["name"] not in have]
    if not missing:
        return 0
    todo = missing[:batch]
    got = 0
    for nm in todo:
        try:
            stocks = await asyncio.to_thread(fetch, nm)
            if stocks:
                db_cache.replace_sector_constituents(kind, nm, stocks)
                got += 1
        except Exception as e:
            logger.debug(f"[sector_warmer] {kind} 成分股补抓 {nm} 失败(疑似限频): {e}")
            break
    if got:
        logger.info(f"[sector_warmer] {kind} 成分股补抓 {got}/{len(todo)}，剩 {len(missing)-got} 个待抓")
    return got


async def sector_summary_warmer(interval: int = 20 * 60, cooldown: int = 45 * 60):
    """**唯一**抓取概念板块的地方：周期性预热概念/行业汇总落库，用户请求只读快照。

    概念抓取要逐个请求 ~373 个同花顺详情页，是限频高危动作。被限频(concept_boards
    因 60% 护栏返回 None)时**退避到 cooldown**，不硬刚加重封禁；正常则按 interval 刷新。
    行业(同花顺行业)同通路预热；旧新浪行业聚合仅在同花顺行业快照缺失时降级跑。"""
    await asyncio.sleep(8)  # 让 app 完成启动
    # 启动时回填行业/概念历史(若不足~200天)：用本地日K聚合3因子近似拥挤度
    # 行业历史键 = ths_industry(同花顺行业,与消费端一致)
    for bk in ("ths_industry", "concept"):
        if _history_days(bk) < 200:
            asyncio.create_task(backfill_sector_history(bk))
    while True:
        concept_ok = False
        # 概念：抓同花顺指数并落库（含 60% 残缺护栏，残缺不覆盖旧快照）
        try:
            boards = await asyncio.to_thread(ths_concept.concept_boards)
            if boards:
                db_cache.replace_sector_boards("concept", boards)
                concept_ok = True
                logger.info(f"[sector_warmer] 概念板块预热完成: {len(boards)} 个")
            else:
                logger.warning(f"[sector_warmer] 概念抓取失败/残缺(疑似限频)，退避 {cooldown // 60} 分钟")
        except Exception as e:
            logger.warning(f"[sector_warmer] 概念板块预热失败: {e}")
        # 旧新浪行业聚合:仅在同花顺行业快照缺失时降级跑(兜底行业页/拥挤度回退源)
        if not db_cache.get_sector_boards("ths_industry"):
            try:
                metas = await _sina_boards_cached()
                if metas:
                    enriched = await _build_summary(metas, "industry")
                    db_cache.replace_sector_boards("industry", enriched)
                    logger.info(f"[sector_warmer] 行业板块预热完成(新浪兜底): {len(enriched)} 个")
            except Exception as e:
                logger.warning(f"[sector_warmer] 行业板块预热失败: {e}")
        # 拥挤度时序：把当日两类板块指标 + 合成拥挤度追加进历史(同日 upsert)，
        # 供拥挤度页的放量倍数/N日动量/成交占比时序分位逐日累积。
        for kind in ("ths_industry", "concept"):
            try:
                boards = db_cache.get_sector_boards(kind)
                if boards:
                    history = db_cache.sector_history_load(kind, _CROWD_LOOKBACK)
                    _compute_crowding(kind, boards, history, store_history=True)
            except Exception as e:
                logger.debug(f"[sector_warmer] {kind} 拥挤度历史追加失败: {e}")
        # 同花顺行业板块(thshy,半导体/元件/光学光电子…):预热指数快照落库
        try:
            ind_boards = await asyncio.to_thread(ths_concept.industry_boards)
            if ind_boards:
                db_cache.replace_sector_boards("ths_industry", ind_boards)
                logger.info(f"[sector_warmer] 同花顺行业板块预热完成: {len(ind_boards)} 个")
        except Exception as e:
            logger.warning(f"[sector_warmer] 同花顺行业板块预热失败: {e}")
        # 概念成分股分批补抓(限频敏感，每轮小批量)；抓到后触发概念历史回填
        try:
            got = await _backfill_concept_constituents(batch=15)
            if got > 0 and _history_days("concept") < 200:
                asyncio.create_task(backfill_sector_history("concept"))
        except Exception as e:
            logger.debug(f"[sector_warmer] 概念成分股补抓失败: {e}")
        # 同花顺行业成分股分批补抓(同限频敏感)
        try:
            await _backfill_ths_constituents("ths_industry", batch=10)
        except Exception as e:
            logger.debug(f"[sector_warmer] 同花顺行业成分股补抓失败: {e}")
        # 概念被限频时拉长冷却，让封禁自然消退
        await asyncio.sleep(interval if concept_ok else cooldown)
