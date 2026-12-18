"""AI物料/AI服务器价格追踪 API。

Endpoints:
  GET  /api/ai-materials/overview   -> 总览（DXI 序列 + 链内动量 + 台厂月营收，纯读库）
  POST /api/ai-materials/refresh    -> 后台立即采集一轮（DXI+链动量+月营收检查）
  GET  /api/ai-materials/status     -> 采集状态/库概况

数据采集与分析见 analysis/ai_materials 模块 docstring（数据源 2026-11-23 逐一实测）。
空库时 GET overview 自动触发首采并返回 pending（模式同 national_team/overview）。
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, BackgroundTasks
from loguru import logger

from quantforge.analysis import ai_materials as _am

router = APIRouter(prefix="/ai-materials", tags=["ai-materials"])

_RUNNING: dict[str, bool] = {}


async def _ensure_data() -> None:
    """空库首采（DXI + 链动量 + 月营收，约 30-90 秒）。"""
    if _RUNNING.get("collect"):
        return
    _RUNNING["collect"] = True
    try:
        res = await _am.collect_once()
        logger.info(f"ai_materials: 首采完成 {res.get('status')}")
    finally:
        _RUNNING["collect"] = False


@router.get("/overview")
async def get_overview(days: int = 120):
    """AI物料价格总览（纯读库；空库自动触发首采并返回 pending）。"""
    days = max(30, min(days, 365))
    payload = await asyncio.to_thread(_am.load_overview, days)
    has_data = bool(payload.get("dxi", {}).get("series") or payload["tw_revenue"]["yms"])
    if has_data:
        return payload
    if not _RUNNING.get("collect"):
        asyncio.create_task(_ensure_data())
    return {
        "pending": True,
        "message": "首次采集中——正在拉取存储芯片现货价、34 只算力股行情、台厂月营收"
                   "（约 30-90 秒），页面每 6 秒自动刷新…",
    }


@router.post("/refresh")
async def refresh(background_tasks: BackgroundTasks):
    """后台立即采集一轮（手动补数）。"""
    if _RUNNING.get("collect"):
        return {"status": "already_running", "message": "采集正在进行中"}

    async def _job():
        _RUNNING["collect"] = True
        try:
            await _am.collect_once()
        finally:
            _RUNNING["collect"] = False

    background_tasks.add_task(_job)
    return {"status": "started", "message": "已在后台触发一轮采集（DXI+链动量+月营收，约 1 分钟）"}


@router.get("/status")
async def get_status():
    return {"running": bool(_RUNNING.get("collect")), "module": _am.status()}
