"""AI 推荐策略长期回测 job 端点（历史截面重构 + 组合模拟，后台跑 + 轮询）。

POST /api/ai-picks/backtest   提交 {strategy, start, end, top_n, initial_capital, max_hold}
GET  /api/ai-picks/backtest/{job_id}  轮询 {status, progress, phase, equity_curve(部分), result}

实现层在 :mod:`quantforge.backtest.ai_replay`（重构+模拟纯函数）；这里只管 job 生命周期：
内存 dict + ``asyncio.create_task`` + 全局 Lock 串行（1G 小机器同一时刻只允许一个回测，
防止两个 job 同时全市场扫 K 线顶爆内存），进度期间就回吐已算出的部分权益曲线，
前端得以「曲线动态生长」。job 模式照搬 quant_pipeline（只留最近 20 个）。
"""

from __future__ import annotations

import asyncio
import datetime as _dt
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from loguru import logger
from pydantic import BaseModel, Field

from quantforge.api.routes.auth import get_current_user

router = APIRouter(prefix="/ai-picks", tags=["ai-replay"])

_BT_JOBS: dict[str, dict] = {}
_BT_LOCK = asyncio.Lock()  # 全局串行：重构/模拟都是全市场级重活

_REPLAYABLE = {"momentum", "probe", "dip", "ambush", "addsig"}


class AiBacktestRequest(BaseModel):
    strategy: str = "momentum"
    start: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    end: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    top_n: int = Field(10, ge=1, le=30)
    initial_capital: float = Field(1_000_000.0, gt=0)
    max_hold: int = Field(20, ge=3, le=60)


@router.post("/backtest")
async def submit_backtest(req: AiBacktestRequest,
                          _: dict = Depends(get_current_user)):
    """提交一个 AI 策略历史回测 job，返回 job_id 供轮询。"""
    if req.strategy == "ultra":
        raise HTTPException(400, "超短量价为盘前竞价型策略（9:20-9:25 量价），日线数据无法如实还原，不支持回测")
    if req.strategy not in _REPLAYABLE:
        raise HTTPException(400, f"strategy 须为 {'/'.join(sorted(_REPLAYABLE))}")
    try:
        d0 = _dt.date.fromisoformat(req.start)
        d1 = _dt.date.fromisoformat(req.end)
    except ValueError as exc:
        raise HTTPException(400, f"日期格式非法: {exc}")
    if d1 < d0:
        raise HTTPException(400, "end 不能早于 start")
    if (d1 - d0).days > 365:
        raise HTTPException(400, "回测区间过长（上限 365 自然日），请缩短周期")

    job_id = f"abt_{uuid4().hex[:10]}"
    _BT_JOBS[job_id] = {
        "status": "pending", "progress": 0.0, "phase": "queued",
        "equity_curve": [], "benchmark_curve": [], "result": None, "error": None,
    }
    if len(_BT_JOBS) > 20:  # 只留最近 20 个
        for k in list(_BT_JOBS)[:-20]:
            _BT_JOBS.pop(k, None)

    async def _run():
        job = _BT_JOBS.get(job_id)
        if job is None:
            return
        from quantforge.backtest.ai_replay import reconstruct_daily_picks, simulate_portfolio

        async with _BT_LOCK:
            if job_id not in _BT_JOBS:
                return
            job["status"] = "running"
            try:
                def on_prog(done: int, total: int) -> None:
                    job["phase"] = "reconstruct"
                    job["progress"] = round(0.02 + 0.63 * done / total, 3) if total else 0.02

                def on_curve(date: str, equity: float, bench_eq: float, frac: float) -> None:
                    job["phase"] = "simulate"
                    job["progress"] = round(0.68 + 0.30 * frac, 3)
                    job["equity_curve"].append({"date": date, "equity": equity})
                    job["benchmark_curve"].append({"date": date, "equity": bench_eq})

                daily = await asyncio.to_thread(
                    reconstruct_daily_picks, req.strategy, req.start, req.end,
                    req.top_n, on_prog)
                if not daily:
                    job["status"] = "error"
                    job["error"] = f"区间 [{req.start},{req.end}] 内该策略无任何历史选股信号（或本地 K 线覆盖不足）"
                    return
                result = await asyncio.to_thread(
                    simulate_portfolio, daily, req.start, req.end,
                    req.initial_capital, req.top_n, req.max_hold,
                    req.strategy, None, on_curve)
                if result.get("error"):
                    job["status"] = "error"
                    job["error"] = result["error"]
                    return
                job["result"] = result
                job["progress"] = 1.0
                job["status"] = "done"
                logger.info(f"ai_replay job {job_id} done: {result.get('summary', '')}")
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"ai_replay job {job_id} error: {exc}")
                job["status"] = "error"
                job["error"] = f"{type(exc).__name__}: {exc}"

    asyncio.create_task(_run())
    return {"job_id": job_id, "poll": f"/api/ai-picks/backtest/{job_id}"}


@router.get("/backtest/{job_id}")
async def get_backtest(job_id: str, _: dict = Depends(get_current_user)):
    """轮询回测 job；progress 期间就带已算出的部分 equity_curve（动态生长）。"""
    job = _BT_JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "job 不存在（或服务重启后已丢弃，请重新提交）")
    return {
        "job_id": job_id,
        "status": job["status"],
        "progress": job["progress"],
        "phase": job["phase"],
        "equity_curve": job["equity_curve"],
        "benchmark_curve": job["benchmark_curve"],
        "result": job["result"] if job["status"] == "done" else None,
        "error": job.get("error"),
    }
