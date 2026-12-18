"""国家队动向 API（块1:宽基ETF资金监测 / 块2:个股持仓信号）。

Endpoints:
  GET  /api/national-team/etf-flow             -> 宽基ETF资金监测（读库现算,毫秒级）
  GET  /api/national-team/etf-flow/holdings    -> 单只ETF基金季报前十大持仓（缓存7天）
  GET  /api/national-team/etf-flow/index-kline -> 宽基指数日K（K线参考,缓存30分钟）
  POST /api/national-team/etf-flow/refresh     -> 后台立即采集一轮（手动补数）
  GET  /api/national-team/overview             -> 个股持仓信号（缓存优先；无缓存后台生成）
  POST /api/national-team/overview/refresh     -> 后台强制重算
  GET  /api/national-team/status               -> 生成状态 + 缓存/采集概况

块1 数据来自沪深交易所官方每日 ETF 份额快照（analysis/etf_flow,每日 23:10/08:30
自动采集落库），净流入 = 份额差 × 收盘价，读取层现算,不走 json 缓存。
块2 是东财 datacenter 十大流通股东反查（较慢 30-60 秒）,沿用 pending/轮询模式,
数据落 data/cache/national_team/ 按日一份。
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import json
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks
from loguru import logger

from quantforge.analysis import etf_flow as _ef
from quantforge.analysis import national_team as _nt
from quantforge.data.storage import db_cache

router = APIRouter(prefix="/national-team", tags=["national-team"])

_CACHE_DIR = Path("data/cache/national_team")
_RUNNING: dict[str, bool] = {}
_HOLDINGS_TTL = 7 * 86400
_KLINE_TTL = 1800          # 指数日 K 缓存 30 分钟（盘中有最新一根的半价更新）


# ── 缓存 helpers ───────────────────────────────────────────────────────────────

def _today() -> str:
    return _dt.date.today().isoformat()


def _cache_path(kind: str) -> Path:
    return _CACHE_DIR / f"{kind}_{_today()}.json"


def _load_cache(kind: str, ttl_hours: float | None = None) -> dict | None:
    f = _cache_path(kind)
    if not f.exists():
        return None
    if ttl_hours is not None:
        age = _dt.datetime.now().timestamp() - f.stat().st_mtime
        if age > ttl_hours * 3600:
            return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return None


def _save_cache(kind: str, data: dict) -> None:
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _cache_path(kind).write_text(
            json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
    except Exception as e:
        logger.warning(f"national_team cache save failed: {e}")


# ── 块1: 宽基ETF资金监测 ──────────────────────────────────────────────────────

async def _ensure_etf_flow_data() -> None:
    """空库时首次采集（回溯 + 当日），供 GET 首次请求自动触发。"""
    if _RUNNING.get("etf_flow"):
        return
    _RUNNING["etf_flow"] = True
    try:
        try:
            n = db_cache._conn().execute(
                "SELECT COUNT(*) AS c FROM etf_share_daily").fetchone()["c"]
        except Exception:
            n = 0
        if not n:
            await _ef.backfill_sse(60)
        await _ef.collect_once()
    except Exception as e:
        logger.error(f"national_team: etf_flow 首采失败: {e}")
    finally:
        _RUNNING["etf_flow"] = False


@router.get("/etf-flow")
async def get_etf_flow(days: int = 20):
    """宽基ETF资金监测（读库现算；空库自动触发首采并返回 pending）。"""
    payload = await asyncio.to_thread(_ef.load_window, days)
    if payload.get("ready"):
        return payload
    asyncio.create_task(_ensure_etf_flow_data())
    return {"pending": True,
            "message": "ETF 份额数据首次采集中（回溯近 60 个交易日沪市份额 + 当日双所快照，"
                       "约 1-3 分钟），稍后刷新查看…"}


@router.get("/etf-flow/holdings")
async def get_etf_holdings(code: str):
    """单只 ETF 基金季报前十大持仓（东财 F10 自解析,缓存 7 天）。"""
    code = code.strip()
    if not code.isdigit() or len(code) != 6:
        return {"error": "code 应为 6 位基金代码"}
    key = f"etf_holdings_{code}"
    cached = db_cache.get(key, ttl_seconds=_HOLDINGS_TTL)
    if cached:
        cached["cached"] = True
        return cached
    try:
        data = await asyncio.to_thread(_ef.fetch_holdings, code)
        db_cache.set(key, data, _HOLDINGS_TTL, category="etf_flow")
        data["cached"] = False
        return data
    except Exception as e:
        stale = db_cache.get_stale(key)
        if stale:
            stale["cached"] = "stale"
            return stale
        return {"error": f"持仓拉取失败：{e}"}


@router.get("/etf-flow/index-kline")
async def get_index_kline(index: str):
    """宽基指数日 K（净流入图的 K 线参考;东财行情,KV 缓存 30 分钟）。"""
    if index not in _ef.INDEX_SECIDS:
        return {"error": f"未知指数: {index}"}
    key = f"etf_index_kline_{index}"
    cached = db_cache.get(key, ttl_seconds=_KLINE_TTL)
    if cached:
        cached["cached"] = True
        return cached
    try:
        data = await asyncio.to_thread(_ef.fetch_index_kline, index)
        db_cache.set(key, data, _KLINE_TTL, category="etf_flow")
        data["cached"] = False
        return data
    except Exception as e:
        stale = db_cache.get_stale(key)
        if stale:
            stale["cached"] = "stale"
            return stale
        return {"error": f"指数K线拉取失败：{e}"}


@router.post("/etf-flow/refresh")
async def refresh_etf_flow(background_tasks: BackgroundTasks):
    if _RUNNING.get("etf_flow"):
        return {"status": "already_running", "message": "ETF 份额采集正在进行中"}

    async def _job():
        _RUNNING["etf_flow"] = True
        try:
            await _ef.collect_once()
        finally:
            _RUNNING["etf_flow"] = False

    background_tasks.add_task(_job)
    return {"status": "started", "message": "已在后台触发一轮 ETF 份额采集（约 10-60 秒）"}


# ── 块2: 个股持仓信号（十大流通股东反查,精简版） ──────────────────────────────

async def _generate_overview(periods: int = 8) -> dict:
    if _RUNNING.get("overview"):
        return {"pending": True}
    _RUNNING["overview"] = True
    try:
        payload = await asyncio.to_thread(_nt.build_overview, periods)
        _save_cache("overview", payload)
        logger.info(f"national_team: overview 生成完成（{payload.get('latest_label')}）")
        return payload
    except Exception as e:
        logger.error(f"national_team: overview 生成失败: {e}")
        return {"error": f"生成失败：{e}"}
    finally:
        _RUNNING["overview"] = False


@router.get("/overview")
async def get_overview(periods: int = 8):
    """国家队个股持仓信号（缓存优先；无缓存后台生成，返回 pending 占位）。"""
    periods = max(2, min(periods, 12))
    cached = _load_cache("overview")
    if cached:
        cached["from_cache"] = True
        return cached
    if not _RUNNING.get("overview"):
        asyncio.create_task(_generate_overview(periods))
    return {
        "pending": True,
        "message": "正在从东财 datacenter 反查国家队近几期十大流通股东持仓（约 20-60 秒），稍后刷新查看…",
    }


@router.post("/overview/refresh")
async def refresh_overview(background_tasks: BackgroundTasks, force: bool = True):
    if _RUNNING.get("overview"):
        return {"status": "already_running", "message": "国家队调仓分析正在生成中"}
    if not force and _load_cache("overview"):
        return {"status": "fresh", "message": "今日国家队调仓总览已是最新"}
    background_tasks.add_task(_generate_overview)
    return {"status": "started", "message": "国家队调仓分析已在后台启动，约 1 分钟后刷新查看"}


@router.get("/status")
async def get_status():
    ov = _load_cache("overview")
    return {
        "overview_running": bool(_RUNNING.get("overview")),
        "overview_cached": bool(ov),
        "overview_latest_period": (ov or {}).get("latest_period"),
        "overview_generated_at": (ov or {}).get("generated_at"),
        "etf_flow_running": bool(_RUNNING.get("etf_flow")),
        "etf_flow": _ef.status(),
    }
