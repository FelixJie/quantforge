"""每日量化决策流水线:状态机 + 自主调度。

流水线(收盘后跑,默认 15:30)::

    S1 signals   并发跑 7 个采集器(screener/momentum/ai_picks/trend/capital/market_sig/fundamental)
    S2 fusion   多源融合排序 -> TopN 候选
    S3 register 落 predictions 表(pick_strategy="quant") -> 由 VERIFY_DAILY(16:00)自动结算
    S4 report   组装统一日报

每步写 ``cache_entries``(category="quant_pipeline")状态,可恢复、可观测、幂等(同日重跑覆盖)。
接入 ``app.py`` lifespan(``QF_NO_QUANT_PIPELINE=1`` 关)。复用现有引擎,不重造轮子。
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import os
from zoneinfo import ZoneInfo

from loguru import logger

from quantforge.quant.signals import collect_all
from quantforge.quant.fusion import fuse, DEFAULT_WEIGHTS
from quantforge.quant.report import build_report
from quantforge.quant.signals import _BENCHMARK_CODE
from quantforge.quant.calendar import is_a_share_trading_day

# cache_entries TTL:7 天
_TTL = 7 * 86400
_CATEGORY = "quant_pipeline"
_SHANGHAI = ZoneInfo("Asia/Shanghai")


def _now_cn() -> _dt.datetime:
    """调度、交易日期和状态时间统一使用上海时区。"""
    return _dt.datetime.now(_SHANGHAI)

STAGES = ["signals", "fusion", "register", "report", "done"]


# ──────────────────────────── 配置 ────────────────────────────

def _start_hour() -> int:
    return int(os.getenv("QF_QUANT_START_HOUR", "15"))

def _start_minute() -> int:
    return int(os.getenv("QF_QUANT_START_MINUTE", "30"))

def _top_n() -> int:
    return int(os.getenv("QF_QUANT_TOPN", "20"))


def _regime_topn(ranked: list[dict]) -> tuple[list[dict], dict | None]:
    """大盘风控:沪深300 收盘 < 前 N 日均线 -> TopN 减半(下限5)。

    弹性成长画像的候选是高 beta 小盘,确认下跌趋势中回撤显著放大。回放实证
    (2026-08-10..21,scripts/quant_profile_replay.py + quant_profile_variant.py):
    MA10 风控避开 08-19/20 cohort,策略混合收益 -2.02%->-1.66% 且止盈胜率不掉;
    而直觉方案「止损封顶8%」胜率 100%->51%(高ATR票被噪声扫损)、「板块限额」
    换入的低分候选同样挨跌,均被同窗数据否决,故只上 MA 风控。
    ``QF_QUANT_REGIME_MA`` 设 0 关闭,N 可调(默认10)。
    """
    ma_n = int(os.getenv("QF_QUANT_REGIME_MA", "10"))
    top_n = _top_n()
    half = max(5, top_n // 2)
    if ma_n <= 0:
        return ranked[:top_n], None
    from quantforge.data.storage import db_cache
    try:
        bars = db_cache.kline_load(_BENCHMARK_CODE, "day", ma_n + 5)
    except Exception:  # noqa: BLE001
        bars = []
    closes = [float(b.get("close") or 0) for b in (bars or []) if b.get("close")]
    if len(closes) < ma_n + 1:
        return ranked[:top_n], None
    today, ma = closes[-1], sum(closes[-(ma_n + 1):-1]) / ma_n
    if today >= ma or len(ranked) <= half:
        return ranked[:top_n], None
    info = {"below_ma": True, "bench_close": round(today, 2), "ma": round(ma, 2),
            "ma_n": ma_n, "top_n": top_n, "top_n_reduced": half,
            "note": f"沪深300 收盘 {today:.2f} < MA{ma_n} {ma:.2f},候选减半({top_n}->{half})"}
    return ranked[:half], info


# ──────────────────────────── 状态读写 ────────────────────────────

def _status_key(date_str: str) -> str:
    return f"quant:{date_str}:status"

def _candidates_key(date_str: str) -> str:
    return f"quant:{date_str}:candidates"

def _report_key(date_str: str) -> str:
    return f"quant:{date_str}:report"

def _signals_key(date_str: str) -> str:
    return f"quant:{date_str}:signals"

def _load_status(date_str: str) -> dict | None:
    from quantforge.data.storage import db_cache
    return db_cache.get(_status_key(date_str), _TTL)

def _save_status(date_str: str, status: dict) -> None:
    from quantforge.data.storage import db_cache
    db_cache.set(_status_key(date_str), status, _TTL, _CATEGORY)

def _new_status(date_str: str) -> dict:
    return {
        "date": date_str,
        "stage": "init",
        "started_at": _now_cn().isoformat(timespec="seconds"),
        "updated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "finished_at": None,
        "error": None,
        "n_candidates": 0,
        "source_counts": {},
        "durations": {},
    }


def _touch(status: dict, stage: str) -> float:
    """标记进入某阶段,返回该阶段开始时间戳(用于算耗时)。"""
    status["stage"] = stage
    status["updated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
    if stage != "done":
        status["finished_at"] = None
    return _dt.datetime.now().timestamp()


def _finish_stage(status: dict, stage: str, t0: float) -> None:
    status["durations"][stage] = round(_dt.datetime.now().timestamp() - t0, 2)
    status["updated_at"] = _dt.datetime.now().isoformat(timespec="seconds")


# ──────────────────────────── 调度时序 ────────────────────────────

def _is_weekday(d: _dt.datetime) -> bool:
    """兼容旧函数名；实际按上交所交易日历判断，节假日不运行。"""
    return is_a_share_trading_day(d.date())


def _next_run_time(now: _dt.datetime) -> _dt.datetime:
    """下一个运行时刻:下一个 A 股交易日 15:30(可配);跳过周末和法定休市日。"""
    target = now.replace(hour=_start_hour(), minute=_start_minute(), second=0, microsecond=0)
    if now < target and _is_weekday(now):
        return target
    # 找下一个工作日
    d = now + _dt.timedelta(days=1)
    # 日历数据缺失/越界时 fail closed；避免错误配置导致调度器无限循环。
    for _ in range(370):
        if _is_weekday(d):
            return d.replace(hour=_start_hour(), minute=_start_minute(), second=0, microsecond=0)
        d += _dt.timedelta(days=1)
    raise RuntimeError("XSHG calendar returned no trading session within 370 days")


def _is_post_close(now: _dt.datetime) -> bool:
    """是否已过收盘时刻(15:00)。"""
    return now.hour > 15 or (now.hour == 15 and now.minute >= 0)


# ──────────────────────────── 注册预测(闭环跟踪) ────────────────────────────

def _register_picks(ranked: list[dict], date_str: str) -> int:
    """把 TopN 落 predictions 表(pick_strategy="quant"),后续 VERIFY_DAILY 自动结算。

    只注册有完整 levels(buy/stop/target)的候选;无级别的(纯提及信号)不构成可跟踪预测。
    """
    from quantforge.prediction.tracker import PredictionTracker

    picks: list[dict] = []
    for r in ranked:
        levels = r.get("levels") or {}
        buy = levels.get("buy") or r.get("price")
        stop = levels.get("stop")
        target = levels.get("target")
        if not (buy and stop and target):
            continue
        picks.append({
            "code": r["code"],
            "name": r["name"],
            "buy_price": float(buy),
            "stop_price": float(stop),
            "target_price": float(target),
            "confidence": float(r.get("confidence") or 0.5),
            "risk_level": "中",
            "sector": r.get("industry"),
            "signals": r.get("sources", []),
            "hit_strategies": [{"name": s} for s in r.get("sources", [])],
        })
    if picks:
        PredictionTracker.record_picks(picks, date_str, pick_strategy="quant")
    return len(picks)


# ──────────────────────────── 单次运行(状态机) ────────────────────────────

async def run_once(date_str: str | None = None, force: bool = False) -> dict:
    """跑一遍当日流水线。幂等:同日重跑覆盖缓存与 predictions。

    Args:
        date_str: 日期(YYYY-MM-DD),默认今天。
        force: 即使已完成也重跑。

    Returns:
        最终 status dict。
    """
    date_str = date_str or _now_cn().date().isoformat()
    # 手动 force 可用于补录/回放；普通调度和 API 调用不得在休市日生成信号。
    try:
        run_date = _dt.date.fromisoformat(date_str)
    except ValueError as exc:
        raise ValueError(f"date_str must be YYYY-MM-DD: {date_str!r}") from exc
    if not force and not is_a_share_trading_day(run_date):
        logger.info(f"quant.pipeline: {date_str} is not an XSHG session; skip")
        return {"date": date_str, "stage": "skipped", "reason": "non_trading_day"}

    # 幂等:已完成且非强制 -> 直接返回已有状态
    existing = _load_status(date_str)
    if existing and existing.get("stage") == "done" and not force:
        logger.info(f"quant.pipeline: {date_str} already done, skip (force=True to rerun)")
        return existing

    status = existing if (existing and not force) else _new_status(date_str)
    status["error"] = None
    logger.info(f"quant.pipeline: start {date_str}")

    from quantforge.data.storage import db_cache

    try:
        # ── S1 signals ──
        t0 = _touch(status, "signals")
        _save_status(date_str, status)
        by_source = await collect_all(date_str)
        source_counts = {k: len(v) for k, v in by_source.items()}
        status["source_counts"] = source_counts
        # 存原始信号(调试用)
        await asyncio.to_thread(db_cache.set, _signals_key(date_str), by_source, _TTL, _CATEGORY)
        _finish_stage(status, "signals", t0)
        _save_status(date_str, status)
        logger.info(f"quant.pipeline: signals done {source_counts}")

        # ── S2 fusion ──
        t0 = _touch(status, "fusion")
        _save_status(date_str, status)
        ranked = fuse(by_source, DEFAULT_WEIGHTS, top_n=_top_n())
        ranked, regime = _regime_topn(ranked)
        status["regime"] = regime
        status["n_candidates"] = len(ranked)
        await asyncio.to_thread(db_cache.set, _candidates_key(date_str), ranked, _TTL, _CATEGORY)
        _finish_stage(status, "fusion", t0)
        _save_status(date_str, status)
        logger.info(f"quant.pipeline: fusion done -> {len(ranked)} candidates")

        # ── S3 register(闭环跟踪) ──
        t0 = _touch(status, "register")
        _save_status(date_str, status)
        n_registered = await asyncio.to_thread(_register_picks, ranked, date_str)
        status["n_registered"] = n_registered
        _finish_stage(status, "register", t0)
        _save_status(date_str, status)
        logger.info(f"quant.pipeline: registered {n_registered} predictions (pick_strategy=quant)")

        # ── S4 report ──
        t0 = _touch(status, "report")
        _save_status(date_str, status)
        report = await build_report(ranked, date_str, source_counts)
        if regime:
            report["regime"] = regime
        await asyncio.to_thread(db_cache.set, _report_key(date_str), report, _TTL, _CATEGORY)
        _finish_stage(status, "report", t0)

        # ── done ──
        _touch(status, "done")
        status["finished_at"] = _dt.datetime.now().isoformat(timespec="seconds")
        _save_status(date_str, status)
        logger.info(f"quant.pipeline: done {date_str}, {len(ranked)} candidates, "
                    f"{n_registered} tracked")
        return status

    except Exception as exc:  # noqa: BLE001
        status["stage"] = "error"
        status["error"] = f"{type(exc).__name__}: {exc}"
        status["updated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
        _save_status(date_str, status)
        logger.exception(f"quant.pipeline: FAILED {date_str} at {status['stage']}: {exc}")
        return status


# ──────────────────────────── 自主调度循环 ────────────────────────────

async def _startup_catchup() -> None:
    """启动补跑:若今天是工作日且已过收盘且当日未完成,立刻跑一遍。"""
    now = _now_cn()
    if not _is_weekday(now) or not _is_post_close(now):
        return
    today = now.date().isoformat()
    existing = _load_status(today)
    if not existing or existing.get("stage") not in ("done",):
        if not existing or existing.get("stage") != "signals":
            logger.info(f"quant.pipeline: startup catch-up for {today}")
            try:
                await run_once(today)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"quant.pipeline: catch-up failed: {exc}")


async def run_forever() -> None:
    """自主调度主循环:启动补跑 + 每工作日 15:30 跑一遍。

    被 ``app.py`` lifespan 以 ``asyncio.create_task`` 启动;``QF_NO_QUANT_PIPELINE=1``
    在 lifespan 层就不会起。shutdown 时 task.cancel() 即优雅退出。
    """
    await _startup_catchup()
    logger.info("quant.pipeline: scheduler started "
                f"(daily {_start_hour():02d}:{_start_minute():02d} on weekdays)")
    while True:
        try:
            now = _dt.datetime.now()
            target = _next_run_time(now)
            sleep_s = (target - now).total_seconds()
            if sleep_s > 0:
                logger.debug(f"quant.pipeline: next run at {target}, sleeping {sleep_s:.0f}s")
                await asyncio.sleep(sleep_s)
            # 到点再校验工作日(防周末/节假日)
            fire = _now_cn()
            if _is_weekday(fire):
                await run_once(fire.date().isoformat())
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            logger.info("quant.pipeline: scheduler cancelled, exiting")
            raise
        except Exception as exc:  # noqa: BLE001
            logger.error(f"quant.pipeline: loop error: {exc}")
            await asyncio.sleep(300)
