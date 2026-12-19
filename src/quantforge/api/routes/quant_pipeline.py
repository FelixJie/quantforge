"""每日量化决策流水线 API。

端点(只读为主,前端轮询 ``/status``)::

    GET  /api/quant/status        当日流水线状态(阶段/进度/错误)
    GET  /api/quant/candidates   当日融合排序候选(TopN,带 levels/sources)
    GET  /api/quant/report       当日统一日报
    GET  /api/quant/history      历史 + 命中率(pick_strategy="quant" 聚合)
    POST /api/quant/run          手动触发当日(需登录)
    GET  /api/quant/paper/summary   虚拟盘汇总(持仓/盈亏/可卖)
    GET  /api/quant/paper/trades    虚拟盘交易流水(长期存档)
    GET  /api/quant/paper/history   虚拟盘每日快照 + 权益曲线
    POST /api/quant/paper/{start,stop,reset,step}  虚拟盘控制(需登录)
    GET  /api/quant/strategy       策略定义(信号源/融合/买卖/sizing/T+1/费用)
    POST /api/quant/replay          提交策略复盘(需登录,后台跑)
    GET  /api/quant/replay/{job_id}  轮询复盘结果

状态/候选/日报存 ``cache_entries``(category="quant_pipeline",7天TTL);跟踪预测落
``predictions`` 表,由现有 ``/api/predictions`` 结算体系统一算胜率。
"""

from __future__ import annotations

import asyncio
import datetime as _dt
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from quantforge.api.routes.auth import get_current_user
from quantforge.data.storage import db_cache
from quantforge.quant.pipeline import (
    run_once, _load_status, _candidates_key, _report_key,
)

router = APIRouter(prefix="/quant", tags=["quant"])

_TTL = 7 * 86400
_SHANGHAI = ZoneInfo("Asia/Shanghai")


def _today_cn() -> _dt.date:
    return _dt.datetime.now(_SHANGHAI).date()


@router.get("/status")
async def get_status(date: str | None = None) -> dict:
    """当日流水线状态。未传 date 则取今天;没跑过返回 pending。"""
    date_str = date or _today_cn().isoformat()
    status = _load_status(date_str)
    if not status:
        return {"date": date_str, "stage": "pending", "pending": True}
    return status


@router.get("/candidates")
async def get_candidates(date: str | None = None) -> dict:
    """当日融合排序候选(TopN)。"""
    date_str = date or _today_cn().isoformat()
    ranked = db_cache.get(_candidates_key(date_str), _TTL)
    if ranked is None:
        return {"date": date_str, "candidates": [], "pending": True}
    return {"date": date_str, "count": len(ranked), "candidates": ranked}


@router.get("/report")
async def get_report(date: str | None = None) -> dict:
    """当日统一日报。没生成完返回 pending + 状态。"""
    date_str = date or _today_cn().isoformat()
    report = db_cache.get(_report_key(date_str), _TTL)
    if report is None:
        status = _load_status(date_str) or {}
        return {"date": date_str, "pending": True, "status": status.get("stage")}
    return report


@router.get("/history")
async def get_history(days: int = Query(30, ge=1, le=90)) -> dict:
    """历史日报 + 滚动命中率。

    - 命中率复用 ``PredictionTracker.get_strategy_winrate(pick_strategy="quant")``。
    - 近 ``days`` 天每日状态/候选数(从 cache_entries 读,缺失跳过)。
    """
    out_days: list[dict] = []
    today = _today_cn()
    for i in range(days):
        d = (today - _dt.timedelta(days=i)).isoformat()
        status = _load_status(d)
        if not status:
            continue
        out_days.append({
            "date": d,
            "stage": status.get("stage"),
            "finished_at": status.get("finished_at"),
            "n_candidates": status.get("n_candidates", 0),
            "n_registered": status.get("n_registered", 0),
            "source_counts": status.get("source_counts", {}),
            "error": status.get("error"),
        })

    # 命中率(复用 predictions 结算体系)
    winrate: Any = None
    try:
        from quantforge.prediction.tracker import PredictionTracker
        winrate = PredictionTracker.get_strategy_winrate(pick_strategy="quant")
    except Exception:
        winrate = None

    return {"days": out_days, "winrate": winrate}


@router.post("/run")
async def trigger_run(
    date: str | None = None,
    force: bool = True,
    _: dict = Depends(get_current_user),
) -> dict:
    """手动触发当日流水线(需登录)。默认 force=True(覆盖重跑)。"""
    date_str = date or _today_cn().isoformat()
    # 后台跑,立即返回"已接受";前端轮询 /status
    asyncio.create_task(run_once(date_str, force=force))
    return {"accepted": True, "date": date_str, "note": "poll /api/quant/status for progress"}


# ──────────────────────────── 虚拟盘 ────────────────────────────
# 实时决策循环 + 模拟成交(见 quantforge.quant.live / paper)

def _hold_prices(state: dict, extra: list[str] | None = None) -> dict[str, float]:
    """读持仓(+候选)的实时价(快照表)。"""
    codes = set(state.get("positions", {}).keys())
    if extra:
        codes |= set(extra)
    codes.discard(None)
    if not codes:
        return {}
    quotes = db_cache.quote_get_many(list(codes)) or {}
    # API 汇总与实时决策必须共用同一行情有效性规则，避免前端展示过期估值。
    from quantforge.quant.live import _fresh_quote_prices
    return _fresh_quote_prices(quotes)


@router.get("/paper/summary")
async def paper_summary() -> dict:
    """虚拟盘汇总(持仓/盈亏/现金)。无组合返回 pending。"""
    from quantforge.quant import paper as _paper
    state = _paper.load_portfolio()
    if not state:
        return {"status": "none", "pending": True}
    prices = _hold_prices(state)
    return _paper.summary(state, prices)


@router.get("/paper/trades")
async def paper_trades(limit: int = Query(2000, ge=1, le=5000)) -> dict:
    """虚拟盘交易流水(最近 limit 条,长期存档)。"""
    from quantforge.quant import paper as _paper
    trades = _paper.load_trades()
    return {"count": len(trades), "trades": trades[-limit:]}


@router.get("/paper/history")
async def paper_history(limit: int = Query(365, ge=1, le=730)) -> dict:
    """虚拟盘历史:每日收盘快照(权益曲线)+ 流水统计。

    - ``snapshots``:每日一条组合快照(权益/现金/持仓/盈亏)。
    - ``equity_curve``:精简曲线点(date/equity/total_pnl_pct/n_positions)供前端绘图。
    """
    from quantforge.quant import paper as _paper
    snaps = _paper.load_snapshots()
    snaps = snaps[-limit:]
    curve = [{
        "date": s["date"], "equity": s["equity"],
        "total_pnl_pct": s["total_pnl_pct"], "n_positions": s["n_positions"],
    } for s in snaps]
    return {
        "count": len(snaps),
        "trades_count": len(_paper.load_trades()),
        "snapshots": snaps,
        "equity_curve": curve,
    }


@router.post("/paper/start")
async def paper_start(_: dict = Depends(get_current_user)) -> dict:
    """启动虚拟盘(无则初始化;有则置 running)。"""
    from quantforge.quant import paper as _paper, live as _live
    state = _paper.load_portfolio()
    if not state:
        state = _paper.init_portfolio(_live.DEFAULT_CAPITAL, status="running")
    else:
        updated = _paper.update_portfolio_fields(status="running")
        if not updated:
            raise HTTPException(503, "无法安全更新虚拟盘状态")
        state = updated
    return {"status": "running", "started_at": state.get("started_at")}


@router.post("/paper/stop")
async def paper_stop(_: dict = Depends(get_current_user)) -> dict:
    """暂停虚拟盘(只不再决策,持仓保留)。"""
    from quantforge.quant import paper as _paper
    state = _paper.load_portfolio()
    if not state:
        return {"status": "none"}
    if not _paper.update_portfolio_fields(status="stopped"):
        raise HTTPException(503, "无法安全暂停虚拟盘")
    return {"status": "stopped"}


@router.post("/paper/reset")
async def paper_reset(
    capital: float | None = None,
    _: dict = Depends(get_current_user),
) -> dict:
    """重置虚拟盘(清空持仓+流水,现金回本金)。"""
    from quantforge.quant import paper as _paper, live as _live
    cap = capital if capital and capital > 0 else _live.DEFAULT_CAPITAL
    state = _paper.init_portfolio(cap, status="running")
    return {"status": "running", "initial_capital": cap, "started_at": state["started_at"]}


@router.post("/paper/step")
async def paper_step(_: dict = Depends(get_current_user)) -> dict:
    """手动触发一轮决策(盘中自动;此接口供测试/盘外手动)。"""
    from quantforge.quant import live as _live
    return _live.step_once()


@router.get("/paper/market")
async def paper_market() -> dict:
    """盘中状态(前端显示当前是否交易时段)。"""
    from quantforge.quant import live as _live
    return {"market_open": _live.is_market_open()}


# ──────────────────────────── 策略定义 ────────────────────────────

@router.get("/strategy")
async def get_strategy() -> dict:
    """策略说明(动态读后端配置):信号源/融合/买卖/sizing/T+1/费用/调度。"""
    from quantforge.quant.strategy import get_strategy_definition
    return get_strategy_definition()


# ──────────────────────────── 策略复盘(历史截面回放) ────────────────────────────
# 内存 job 存储(同 backtest 模式);后台跑,前端轮询。复盘比代理回测重
# (每日重构截面+精算 ~1-3s),限窗口 _MAX_DAYS 并串行(replay 内部 asyncio.Lock)。

_rp_jobs: dict[str, dict] = {}


class QuantReplayRequest(BaseModel):
    start: str
    end: str
    top_n: int = Field(20, ge=1, le=50)
    compare: bool = True  # 附带旧画像对照


@router.post("/replay")
async def submit_replay(
    req: QuantReplayRequest,
    _: dict = Depends(get_current_user),
) -> dict:
    """提交策略复盘(需登录)。后台跑,返 job_id;轮询 /api/quant/replay/{job_id}。"""
    import uuid
    try:
        d0 = _dt.date.fromisoformat(req.start)
        d1 = _dt.date.fromisoformat(req.end)
    except ValueError:
        raise HTTPException(400, "start/end 须为 YYYY-MM-DD")
    if d1 < d0:
        raise HTTPException(400, "end 早于 start")
    if (d1 - d0).days > 60:
        raise HTTPException(400, "复盘区间过长(上限60自然日)")

    job_id = f"qrp_{uuid.uuid4().hex[:10]}"
    _rp_jobs[job_id] = {"status": "pending", "progress": 0, "result": None, "error": None}
    if len(_rp_jobs) > 20:  # 防泄漏:只留最近20个已完成 job
        for k in list(_rp_jobs)[:-20]:
            _rp_jobs.pop(k, None)

    async def _run():
        _rp_jobs[job_id]["status"] = "running"
        try:
            from quantforge.quant.replay import run_replay

            def _on_prog(done, total):
                _rp_jobs[job_id]["progress"] = round(done / total, 2) if total else 0

            result = await run_replay(req.start, req.end, req.top_n, req.compare, _on_prog)
            _rp_jobs[job_id]["result"] = result
            _rp_jobs[job_id]["status"] = "done"
        except Exception as exc:  # noqa: BLE001
            _rp_jobs[job_id]["status"] = "error"
            _rp_jobs[job_id]["error"] = f"{type(exc).__name__}: {exc}"

    asyncio.create_task(_run())
    return {"job_id": job_id, "note": "poll /api/quant/replay/{job_id} for result"}


@router.get("/replay/{job_id}")
async def get_replay(job_id: str) -> dict:
    """轮询复盘 job。done 返回 result;running 返回 progress。"""
    job = _rp_jobs.get(job_id)
    if not job:
        raise HTTPException(404, "job not found")
    return {
        "job_id": job_id,
        "status": job["status"],
        "progress": job.get("progress", 0),
        "result": job["result"] if job["status"] == "done" else None,
        "error": job.get("error"),
    }
