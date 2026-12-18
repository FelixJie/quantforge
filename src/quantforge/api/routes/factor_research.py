"""因子研究工作台路由: 提交研究任务 -> 轮询状态 -> HTML 报告。

模式照搬 api/routes/backtest.py: 内存 dict 存 job + BackgroundTasks 后台跑 +
轮询 + HTMLResponse 报告。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from quantforge.data.storage import db_cache
from quantforge.research.panel import list_available_factors
from quantforge.research.pipeline import FactorResearchRunner, ResearchConfig
from quantforge.research.report import generate_research_report

router = APIRouter(prefix="/factor-research", tags=["factor-research"])

# 内存 job 存储 (重启丢失, 研究任务可随时重跑)
_jobs: dict[str, dict] = {}
_reports: dict[str, str] = {}  # job_id -> HTML 报告


class ResearchRequest(BaseModel):
    factor_names: list[str]
    universe: str = "all"  # "all" | "custom"  (板块成分留后续)
    codes: list[str] | None = None  # universe="custom" 时用
    start_date: str | None = None
    end_date: str | None = None
    lookback_days: int = 250
    n_layers: int = 5
    return_horizons: list[int] = Field(default_factory=lambda: [1, 5, 10, 20])
    fetch_concurrency: int = 8


async def _run_research(job_id: str, req: ResearchRequest) -> None:
    _jobs[job_id]["status"] = "running"
    try:
        cfg = ResearchConfig(
            factor_names=req.factor_names,
            universe=req.universe,
            codes=req.codes,
            start_date=req.start_date,
            end_date=req.end_date,
            lookback_days=req.lookback_days,
            n_layers=req.n_layers,
            return_horizons=req.return_horizons,
            fetch_concurrency=req.fetch_concurrency,
        )

        def on_progress(phase: str, done: int, total: int) -> None:
            _jobs[job_id]["phase"] = phase
            _jobs[job_id]["progress"] = {"done": done, "total": total}

        runner = FactorResearchRunner()
        result = await runner.run(cfg, on_progress=on_progress)
        data = result.to_dict()

        # 生成 HTML 报告 (非关键, 失败不影响 JSON 结果)
        try:
            _reports[job_id] = generate_research_report(result)
            data["has_report"] = True
        except Exception:  # noqa: BLE001
            data["has_report"] = False

        _jobs[job_id].update(
            {
                "status": "done",
                "result": data,
                "finished_at": datetime.now().isoformat(),
            }
        )
        db_cache.save_research_job(_jobs[job_id], _reports.get(job_id))
    except Exception as e:  # noqa: BLE001
        _jobs[job_id]["status"] = "error"
        _jobs[job_id]["error"] = str(e)
        db_cache.save_research_job(_jobs[job_id])


@router.get("/factors")
async def list_factors():
    """列出所有可研究的技术因子 (name/description/category/window)。"""
    return list_available_factors()


@router.post("/run")
async def submit_research(req: ResearchRequest, background_tasks: BackgroundTasks):
    """提交因子研究任务, 返回 job_id 用于轮询。

    后台异步跑: 取数 -> 算因子 -> IC/分层/衰减/相关 -> HTML 报告。
    """
    if not req.factor_names:
        raise HTTPException(400, "factor_names 不能为空")
    if req.universe == "custom" and not req.codes:
        raise HTTPException(400, "universe=custom 时 codes 不能为空")
    job_id = str(uuid.uuid4())[:8]
    _jobs[job_id] = {
        "job_id": job_id,
        "status": "queued",
        "factor_names": req.factor_names,
        "universe": req.universe,
        "n_codes": len(req.codes) if req.codes else None,
        "created_at": datetime.now().isoformat(),
    }
    background_tasks.add_task(_run_research, job_id, req)
    return {"job_id": job_id, "status": "queued"}


@router.get("/report/{job_id}", response_class=HTMLResponse)
async def get_report(job_id: str):
    """返回 HTML 因子研究报告 (自包含, ECharts)。"""
    html = _reports.get(job_id) or db_cache.load_research_report(job_id)
    if not html:
        raise HTTPException(404, "Report not found or not yet generated")
    return HTMLResponse(content=html)


@router.get("/history")
async def list_history():
    """列出历史研究任务 (摘要, 按 created_at 倒序)。后端持久化, 重启不丢。"""
    return db_cache.list_research_history()


# 注意: /{job_id} 必须在 /factors /report/{job_id} /history 之后, 否则会吞掉它们
@router.get("/{job_id}")
async def get_job(job_id: str):
    """轮询任务状态/进度/结果。

    状态: queued | running | done | error。
    done 时含 result (完整 ResearchResult) 和 has_report。
    running 时含 phase + progress。
    内存未命中时回退 DB (刷新/重启后恢复历史)。
    """
    job = _jobs.get(job_id) or db_cache.load_research_job(job_id)
    if job is None:
        raise HTTPException(404, f"Job {job_id} not found")
    return job
