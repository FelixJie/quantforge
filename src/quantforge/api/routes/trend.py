"""趋势预测板块 - 前瞻走势预测(大盘指数 / 板块 / 个股)。

与已有 ``predictions``(回看荐股命中验证)正交:本模块在预测日 D 给出标的未来
1/3/5 个交易日的方向展望(up/flat/down)+ 置信度 + 关键信号 + 关键位,到期后用
实际收益结算命中率,滚动追踪准确率。

预测引擎为**透明规则信号 + AI 综合研判**:方向来自 momentum(四维动能)+ mainforce
(主力意图)+ 均线排列多信号投票(见 ``analysis.trend_engine``);AI 仅把信号合成
一段研判文字(GLM-5.2,小预算关思考,降级容错)。

数据全部走本地缓存(快照 + stock_kline 库),不触网;intraday KV 缓存 + leader 选举
防多 worker 重算重灌。
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import logging
import os
import uuid

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query

from quantforge.data.storage import db_cache as _db
from quantforge.analysis.trend_engine import predict_trend, ai_narrative
from quantforge.analysis.trend_dimensions import (
    build_full_forecast, dims_to_record, ai_narrative_3d, _reset_shared_cache,
)
from quantforge.analysis.trend_settle import settle_trend

logger = logging.getLogger("quantforge.api.trend")

router = APIRouter(prefix="/trend", tags=["trend"])

# ── 配置 ────────────────────────────────────────────────────────────────────
# 大盘指数清单(头条):code -> 名称。沪深300 兼作基准。
_INDEX_CODES: list[tuple[str, str]] = [
    ("SH000001", "上证指数"),
    ("SZ399001", "深证成指"),
    ("SZ399006", "创业板指"),
    ("SH000688", "科创50"),
    ("SH000905", "中证500"),
    ("SH000016", "上证50"),
]
_BENCHMARK_CODE = "SH000300"
_BENCHMARK_NAME = "沪深300"

_FORECAST_TTL = 300          # 当日预测总览 intraday 缓存(秒)
_FORECAST_CACHE_KEY = "trend:forecast:{date}"
_DETAIL_NARRATIVE_TTL = 6 * 3600  # 单标的 AI 研判缓存(秒)

_STOCK_SCAN_N = 50           # 个股扫描池上限(按成交额取头部)
_STOCK_TOP = 10              # 个股多/空榜各取前 N
_SECTOR_LIMIT = 12           # 板块趋势榜上限
_SECTOR_CONS_N = 8           # 板块合成指数取成分数
_KLINE_DAYS = 200            # 取数日数

_MOMO_CONCURRENCY = 16       # 个股扫描并发上限(只读 DB)
_LEADER_NAME = "trend_forecast"
_LEADER_TTL = 120.0
_OWNER = f"trend-{os.getpid()}-{uuid.uuid4().hex[:6]}"

_VERIFY_STATUS_KEY = "trend:verify:status"


# ── 小工具 ───────────────────────────────────────────────────────────────────
def _today_str() -> str:
    return _dt.date.today().isoformat()


def _load_bars(code: str, days: int = _KLINE_DAYS) -> list[dict]:
    """带 fallback 的日 K 取数(个股 + 指数通用)。"""
    from quantforge.api.routes.stock_analysis import _load_bars as _lb
    try:
        return _lb(code, days) or []
    except Exception as exc:
        logger.debug(f"trend: _load_bars({code}) 失败: {exc}")
        return []


def _load_bars_cache_only(code: str) -> list[dict]:
    """只读 stock_kline 缓存(全市场扫描专用,不触网)。"""
    try:
        from quantforge.api.routes.ai_picks import _load_bars_cache_only as _lbc
        return _lbc(code) or []
    except Exception as exc:
        logger.debug(f"trend: cache-only bars({code}) 失败: {exc}")
        return []


def _load_benchmark() -> list[dict]:
    """沪深300 基准日 K(缓存优先)。"""
    try:
        from quantforge.api.routes.ai_picks import _load_benchmark_bars
        return _load_benchmark_bars() or []
    except Exception:
        return _load_bars(_BENCHMARK_CODE, _KLINE_DAYS)


# ── 板块合成指数(成分等权聚合) ───────────────────────────────────────────────
def _build_sector_bars(name: str, kind: str = "concept",
                       max_n: int = _SECTOR_CONS_N, days: int = 150) -> list[dict]:
    """从成分股等权聚合出板块合成指数日 K(成分归一化到首日=100 后等权平均)。

    板块行无 kline 代码,故用成分股聚合;成分缺失或不足 3 只返回空(调用方跳过)。
    只读缓存,不触网。
    """
    stocks = _db.get_sector_constituents(kind, name) or []
    if not stocks:
        # 概念缺则试行业
        if kind == "concept":
            stocks = _db.get_sector_constituents("industry", name) or []
        if not stocks:
            return []
    stocks = sorted(stocks, key=lambda s: -(s.get("turnover") or 0))[:max_n]

    per_code: dict[str, dict[str, dict]] = {}
    for s in stocks:
        code = (s.get("code") or "").strip().upper()
        if not code:
            continue
        bars = _load_bars_cache_only(code)
        if bars and len(bars) >= 30:
            per_code[code] = {str(b.get("date") or "")[:10]: b for b in bars[-days:]}
    if len(per_code) < 3:
        return []

    common = set.intersection(*[set(m.keys()) for m in per_code.values()])
    dates = sorted(d for d in common if d)
    if len(dates) < 30:
        return []
    dates = dates[-120:]
    first = dates[0]

    # 每只成分归一化到首日收盘=100
    norm: dict[str, dict[str, dict]] = {}
    for code, m in per_code.items():
        fc = (m.get(first) or {}).get("close")
        if not fc:
            continue
        norm[code] = {}
        for d in dates:
            b = m.get(d)
            if not b:
                continue
            c = b.get("close") or fc
            norm[code][d] = {
                "open": (b.get("open") or c) / fc * 100.0,
                "high": (b.get("high") or c) / fc * 100.0,
                "low": (b.get("low") or c) / fc * 100.0,
                "close": c / fc * 100.0,
                "volume": b.get("volume") or 0,
            }
    if len(norm) < 3:
        return []

    out: list[dict] = []
    for d in dates:
        vals = [nc[d] for nc in norm.values() if d in nc]
        if len(vals) < 3:
            continue
        n = len(vals)
        out.append({
            "date": d,
            "open": sum(v["open"] for v in vals) / n,
            "high": sum(v["high"] for v in vals) / n,
            "low": sum(v["low"] for v in vals) / n,
            "close": sum(v["close"] for v in vals) / n,
            "volume": sum(v["volume"] for v in vals),
        })
    return out


def _sector_list() -> list[dict]:
    """板块清单(概念优先,行业补):按 |涨跌幅| 排序取头部。"""
    boards = _db.get_sector_boards("concept") or []
    if not boards:
        boards = _db.get_sector_boards("industry") or []
    kind = "concept" if (_db.get_sector_boards("concept")) else "industry"
    for b in boards:
        b["_kind"] = kind
    boards.sort(key=lambda b: -abs((b.get("change_pct") or 0)))
    return boards[:_SECTOR_LIMIT], kind


# ── 预测生成 ─────────────────────────────────────────────────────────────────
def _forecast_id(date: str, kind: str, code: str) -> str:
    return f"{date}_{kind}_{code}"


def _to_record(fc: dict, benchmark: str, predicted_at: str) -> dict:
    """把 forecast dict 转成 trend_predictions 表记录(upsert 用)。"""
    return {
        "id": _forecast_id(fc["date"], fc["kind"], fc["code"]),
        "date": fc["date"],
        "kind": fc["kind"],
        "code": fc["code"],
        "name": fc.get("name"),
        "direction": fc.get("final_direction") or fc.get("direction"),
        "confidence": fc.get("final_confidence") or fc.get("confidence"),
        "strength": fc.get("strength"),
        "horizon_days": 2,
        "outlook_1d": fc.get("outlook_1d"),
        "outlook_2d": fc.get("outlook_2d"),
        "path": fc.get("path"),
        "key_signals": fc.get("key_signals") or [],
        "levels": fc.get("levels") or {},
        "narrative": fc.get("narrative"),
        "benchmark": benchmark,
        "predicted_at": predicted_at,
        "dim_scores": dims_to_record(fc),
    }


def _record_to_forecast(rec: dict) -> dict:
    """把 trend_predictions 存档记录重组为 forecast 形状 dict,供历史回放用与
    「今日预测」同款的富展示。dim_scores 还原成 dimensions_3(无 evidence 大对象,
    详情弹窗的 evidence 列有 v-if 守卫,缺失自动隐藏)。结算字段一并透传供徽标。"""
    ds = rec.get("dim_scores") or {}
    return {
        "date": rec.get("date"),
        "kind": rec.get("kind"),
        "code": rec.get("code"),
        "name": rec.get("name"),
        "direction": rec.get("direction"),
        "confidence": rec.get("confidence"),
        "final_direction": ds.get("final_direction") or rec.get("direction"),
        "final_confidence": ds.get("final_confidence") or rec.get("confidence"),
        "final_score": ds.get("final_score"),
        "agreement": ds.get("agreement"),
        "strength": rec.get("strength"),
        "vote": None,  # 未落库,voteLabel 显示 '-'
        "outlook_1d": rec.get("outlook_1d"),
        "outlook_2d": rec.get("outlook_2d"),
        "path": rec.get("path"),
        "key_signals": rec.get("key_signals") or [],
        "levels": rec.get("levels") or {},
        "narrative": rec.get("narrative"),
        "dimensions_3": {
            "technical": ds.get("technical") or {},
            "sentiment": ds.get("sentiment") or {},
            "info": ds.get("info") or {},
            "weights": ds.get("weights"),
        },
        # 结算结果(历史徽标用)
        "verified": rec.get("verified"),
        "outcome": rec.get("outcome"),
        "actual_return_pct": rec.get("actual_return_pct"),
        "bench_change_pct": rec.get("bench_change_pct"),
    }


async def _build_index_forecasts(benchmark_bars, date, predicted_at) -> list[dict]:
    out = []
    for code, name in _INDEX_CODES:
        bars = await asyncio.to_thread(_load_bars, code, _KLINE_DAYS)
        if not bars or len(bars) < 30:
            continue
        # 指数本身即市场,基准用沪深300 仅对非大盘指数有意义;统一不传基准,
        # 维度3 退出加权(指数预测看自身动能,不与自身比)。
        fc = await build_full_forecast(code, name, "index", bars, None, date,
                                       light=True, with_narrative=False)
        if not fc:
            continue
        out.append(fc)
    # 头条(上证指数)补 AI 三维度研判
    if out:
        try:
            out[0]["narrative"] = await ai_narrative_3d(out[0], timeout=25.0)
        except Exception as exc:
            logger.debug(f"trend: index narrative 降级: {exc}")
    return out


async def _build_sector_forecasts(benchmark_bars, date, predicted_at) -> list[dict]:
    boards, kind = _sector_list()
    out = []

    async def _one(b: dict) -> dict | None:
        name = b.get("name") or ""
        if not name:
            return None
        sbars = await asyncio.to_thread(_build_sector_bars, name, kind)
        if not sbars or len(sbars) < 30:
            return None
        # 板块用名称作统一标识(成分聚合需名称;node 不透明且 build_sector_bars 用不到)
        fc = await build_full_forecast(
            name, name, "sector", sbars, benchmark_bars, date,
            light=True, with_narrative=False, change_pct=b.get("change_pct"))
        return fc

    results = await asyncio.gather(*[_one(b) for b in boards], return_exceptions=True)
    for r in results:
        if isinstance(r, dict) and r:
            out.append(r)
    out.sort(key=lambda f: -abs(f.get("vote") or 0))
    return out


async def _build_stock_forecasts(benchmark_bars, date, predicted_at) -> dict:
    """扫描流动性头部个股,产出多/空榜。"""
    from quantforge.api.routes.ai_picks import _build_pool
    try:
        pool, _total = await asyncio.to_thread(_build_pool)
    except Exception as exc:
        logger.warning(f"trend: stock pool 构建失败: {exc}")
        return {"bull": [], "bear": []}
    if not pool:
        return {"bull": [], "bear": []}
    # 按成交额取头部
    pool.sort(key=lambda r: -(r.get("turnover") or 0))
    pool = pool[:_STOCK_SCAN_N]

    sem = asyncio.Semaphore(_MOMO_CONCURRENCY)

    async def _one(r: dict) -> dict | None:
        code = (r.get("code") or "").strip().upper()
        if not code:
            return None
        async with sem:
            bars = await asyncio.to_thread(_load_bars_cache_only, code)
        if not bars or len(bars) < 40:
            return None
        name = r.get("name") or code
        fc = await build_full_forecast(
            code, name, "stock", bars, benchmark_bars, date,
            light=True, with_narrative=False, change_pct=r.get("change_pct"))
        return fc

    results = await asyncio.gather(*[_one(r) for r in pool], return_exceptions=True)
    fcs = [r for r in results if isinstance(r, dict) and r]
    # 用 final_direction(三维度合成,与落库一致)分多空;回退技术 direction。
    bull = [f for f in fcs if (f.get("final_direction") or f.get("direction")) == "up"]
    bear = [f for f in fcs if (f.get("final_direction") or f.get("direction")) == "down"]
    bull.sort(key=lambda f: -(f.get("final_confidence") or f.get("confidence") or 0))
    bear.sort(key=lambda f: -(f.get("final_confidence") or f.get("confidence") or 0))
    return {"bull": bull[:_STOCK_TOP], "bear": bear[:_STOCK_TOP]}


async def _build_forecast(date: str) -> dict:
    """构建当日预测总览(大盘 + 板块 + 个股多空),落库,返回。"""
    predicted_at = _dt.datetime.now().isoformat()
    benchmark_bars = await asyncio.to_thread(_load_benchmark)

    index_fcs, sector_fcs, stock_board = await asyncio.gather(
        _build_index_forecasts(benchmark_bars, date, predicted_at),
        _build_sector_forecasts(benchmark_bars, date, predicted_at),
        _build_stock_forecasts(benchmark_bars, date, predicted_at),
    )

    # 落库(upsert 幂等)。个股榜单每次刷新可能换标的,先清掉同日不在新榜单的
    # 陈旧个股记录(同日预测均为 open、未结算,删除无损),避免准确率页混入幻影预测。
    new_stock_ids = {
        _forecast_id(date, "stock", f["code"])
        for f in (stock_board["bull"] + stock_board["bear"])
    }
    try:
        stale = [p["id"] for p in _db.trend_all(kind="stock", date_from=date, date_to=date)
                 if p.get("id") not in new_stock_ids]
        if stale:
            _db.trend_delete(stale)
    except Exception as exc:
        logger.debug(f"trend: 清理陈旧个股记录失败: {exc}")

    records = []
    for fc in index_fcs + sector_fcs + stock_board["bull"] + stock_board["bear"]:
        records.append(_to_record(fc, _BENCHMARK_CODE, predicted_at))
    if records:
        try:
            _db.trend_upsert_many(records)
        except Exception as exc:
            logger.warning(f"trend: 落库失败: {exc}")

    return {
        "date": date,
        "generated_at": predicted_at,
        "benchmark": _BENCHMARK_CODE,
        "benchmark_name": _BENCHMARK_NAME,
        "index": index_fcs,
        "sectors": sector_fcs,
        "stocks": stock_board,
    }


async def _get_forecast_cached(date: str) -> dict:
    """intraday KV 缓存 + leader 选举防多 worker 重算。"""
    key = _FORECAST_CACHE_KEY.format(date=date)
    cached = _db.get(key, ttl_seconds=_FORECAST_TTL)
    if cached:
        return cached

    # leader 选举:抢到锁才构建,未抢到则短轮询等结果
    if not _db.try_acquire_leader(_LEADER_NAME, _OWNER, ttl=_LEADER_TTL):
        for _ in range(20):
            await asyncio.sleep(0.5)
            cached = _db.get(key, ttl_seconds=_FORECAST_TTL)
            if cached:
                return cached
        # 等不到就自己兜底构建(锁可能已 stale)
        logger.warning("trend: 等待 leader 构建超时,本 worker 兜底")

    try:
        forecast = await _build_forecast(date)
        try:
            _db.set(key, forecast, ttl_seconds=_FORECAST_TTL, category="trend")
        except Exception as exc:
            logger.debug(f"trend: 写缓存失败: {exc}")
        return forecast
    finally:
        # 释放锁(改 owner 让其过期即可,这里简单不主动清,靠 TTL)
        pass


# ── 准确率统计 ───────────────────────────────────────────────────────────────
def _accuracy_stats(date_from: str | None = None, date_to: str | None = None) -> dict:
    preds = _db.trend_all(date_from=date_from, date_to=date_to)
    verified = [p for p in preds if p.get("verified")]
    decided = [p for p in verified if p.get("outcome") in ("hit", "miss")]
    hit = sum(1 for p in decided if p["outcome"] == "hit")
    miss = sum(1 for p in decided if p["outcome"] == "miss")
    neutral = sum(1 for p in verified if p.get("outcome") == "neutral")
    open_n = sum(1 for p in preds if not p.get("verified"))

    def _bucket(items: list, key_fn):
        groups: dict[str, list] = {}
        for it in items:
            k = key_fn(it)
            groups.setdefault(k, []).append(it)
        out = {}
        for k, its in groups.items():
            d = [x for x in its if x.get("outcome") in ("hit", "miss")]
            h = sum(1 for x in d if x["outcome"] == "hit")
            out[k] = {
                "total": len(its), "decided": len(d),
                "hit": h, "miss": len(d) - h,
                "hit_rate": round(h / len(d), 4) if d else None,
                "avg_return": round(
                    sum((x.get("actual_return_pct") or 0) for x in its) / len(its), 3
                ) if its else None,
            }
        return out

    by_kind = _bucket(verified, lambda p: p.get("kind") or "unknown")
    by_path = _bucket(verified, lambda p: p.get("path") or "未知")
    by_conf = _bucket(verified, lambda p: (
        "high" if (p.get("confidence") or 0) >= 70
        else "mid" if (p.get("confidence") or 0) >= 50 else "low"))
    by_horizon = _bucket(verified, lambda p: str(p.get("horizon_days") or 5))

    # 近 30 个预测日命中率序列
    by_date: dict[str, list] = {}
    for p in decided:
        by_date.setdefault(p.get("date") or "", []).append(p)
    dates_sorted = sorted(by_date.keys())[-30:]
    recent = []
    for d in dates_sorted:
        its = by_date[d]
        h = sum(1 for x in its if x["outcome"] == "hit")
        recent.append({"date": d, "n": len(its),
                       "hit_rate": round(h / len(its), 4) if its else None})

    return {
        "total": len(preds), "verified": len(verified),
        "decided": len(decided), "hit": hit, "miss": miss,
        "neutral": neutral, "open": open_n,
        "hit_rate": round(hit / len(decided), 4) if decided else None,
        "by_kind": by_kind, "by_path": by_path, "by_confidence": by_conf,
        "by_horizon": by_horizon, "recent_30d": recent,
    }


# ── 结算(后台) ──────────────────────────────────────────────────────────────
async def verify_pending_trends(force: bool = False) -> dict:
    """扫描未定格的趋势预测,到期者用实际收益结算。

    ``force=True`` 时连已定格的一起重算(用于行情补灌后复算);窗口未满(outcome=open)
    者永远不强制结算--只能等行情自然推进到期。
    """
    preds = _db.trend_all(verified=None if force else False)
    if not preds:
        return {"scanned": 0, "settled": 0, "open": 0}

    _db.set(_VERIFY_STATUS_KEY, {"status": "running", "total": len(preds),
                                 "settled": 0, "started_at": _dt.datetime.now().isoformat()},
            ttl_seconds=600, category="trend")

    # 按 code 聚合,每只取一次 bars
    by_code: dict[str, list[dict]] = {}
    for p in preds:
        by_code.setdefault(p.get("code") or "", []).append(p)

    settled = 0
    open_n = 0
    bench_bars = _load_benchmark()
    for code, group in by_code.items():
        bars = await asyncio.to_thread(_load_bars, code, _KLINE_DAYS + 30) if code else []
        for p in group:
            try:
                res = settle_trend(p, bars, bench_bars if p.get("kind") != "index" else None)
            except Exception as exc:
                logger.debug(f"trend verify settle 失败 {p.get('id')}: {exc}")
                res = None
            if not res:
                continue
            if res.get("outcome") == "open":
                # 窗口未满:不写回(保持 verified=0),仅计数
                open_n += 1
                continue
            res["verified_at"] = _dt.datetime.now().isoformat()
            try:
                _db.trend_update_settlement(p["id"], res)
                settled += 1
            except Exception as exc:
                logger.warning(f"trend verify 写回失败 {p.get('id')}: {exc}")

    _db.set(_VERIFY_STATUS_KEY, {"status": "done", "total": len(preds),
                                 "settled": settled, "open": open_n,
                                 "finished_at": _dt.datetime.now().isoformat()},
            ttl_seconds=600, category="trend")
    return {"scanned": len(preds), "settled": settled, "open": open_n}


# ── 路由 ─────────────────────────────────────────────────────────────────────
@router.get("/forecast")
async def get_forecast(refresh: bool = False):
    """当日预测总览(大盘 + 板块 + 个股多空榜)。intraday 缓存。"""
    date = _today_str()
    if refresh:
        # 清 KV 缓存 + 共享信号进程缓存后走缓存路径:重建结果会写回缓存,后续命中即取。
        try:
            _db.delete(_FORECAST_CACHE_KEY.format(date=date))
        except Exception:
            pass
        _reset_shared_cache()
    return await _get_forecast_cached(date)


@router.get("/forecast/{kind}/{code}")
async def get_forecast_detail(kind: str, code: str, name: str | None = None,
                              refresh: bool = False):
    """单标的预测详情:全三维度(含网络信息面 evidence)+ AI 研判 + 历史轨迹。

    全维度 forecast 走 KV 缓存(_DETAIL_NARRATIVE_TTL);refresh 强制重算。
    板块 code 即名称(build_sector_bars 需名称);个股/指数 code 为标准代码。
    """
    date = _today_str()
    pid = _forecast_id(date, kind, code)
    rec = _db.trend_get(pid)
    # 历史预测轨迹(近 30 日同标的)
    history = _db.trend_all(kind=kind, date_to=date, limit=30)
    history = [h for h in history if h.get("code") == code][-30:]

    ck = f"trend:detail:{kind}:{code}:{date}"
    if refresh:
        try:
            _db.delete(ck)
        except Exception:
            pass
    fc = _db.get(ck, ttl_seconds=_DETAIL_NARRATIVE_TTL) if not refresh else None
    if not fc:
        # 取 bars(板块用合成指数)
        if kind == "sector":
            nm = name or code
            bars = await asyncio.to_thread(_build_sector_bars, nm, "concept")
        else:
            bars = await asyncio.to_thread(_load_bars, code, _KLINE_DAYS)
            nm = name or (rec.get("name") if rec else code)
        if not bars or len(bars) < 30:
            # 无 bars 但有当日记录 -> 用记录的轻量 dims 兜底
            if rec:
                return {"forecast": rec, "record": rec, "history": history, "full": False}
            raise HTTPException(status_code=404, detail=f"无 {code} 行情数据")
        bench = _load_benchmark() if kind != "index" else None
        chg = rec.get("change_pct") if rec else None
        fc = await build_full_forecast(
            code, nm, kind, bars, bench, date,
            light=False, with_narrative=True, change_pct=chg)
        if not fc:
            raise HTTPException(status_code=404, detail=f"{code} 数据不足,无法预测")
        try:
            _db.set(ck, fc, ttl_seconds=_DETAIL_NARRATIVE_TTL, category="trend")
        except Exception as exc:
            logger.debug(f"trend detail 缓存写失败: {exc}")
    return {"forecast": fc, "record": rec, "history": history, "full": True}


@router.get("/bars/{kind}/{code}")
async def get_trend_bars(kind: str, code: str, subkind: str = "concept",
                         count: int = Query(90, ge=20, le=240),
                         to_date: str | None = None):
    """返回标的日 K(供前端画趋势曲线)。sector 用成分等权合成指数。

    count 为返回的最近交易日数(默认 90);sector 的 code 即板块名称。
    to_date 给定时先截断 ``date<=to_date`` 再取末尾 count 根——历史回放只画到
    预测日,不泄漏未来 K 线。不传则原行为(最近 count 根)。
    """
    if kind == "sector":
        bars = await asyncio.to_thread(_build_sector_bars, code, subkind)
    else:
        bars = await asyncio.to_thread(_load_bars, code, _KLINE_DAYS)
    if not bars:
        raise HTTPException(status_code=404, detail=f"无 {code} 行情数据")
    if to_date:
        bars = [b for b in bars if str(b.get("date") or "")[:10] <= to_date]
    bars = bars[-count:]
    return {"kind": kind, "code": code, "count": len(bars), "bars": bars}


@router.get("/accuracy")
async def get_accuracy(date_from: str | None = None, date_to: str | None = None):
    """滚动准确率(整体 + 按 kind/置信度/horizon 分桶 + 近30日序列)。"""
    return _accuracy_stats(date_from=date_from, date_to=date_to)


@router.get("/history")
async def get_history(date: str | None = None):
    """历史预测存档:不传 date 返回日期清单;传 date 返回当日回放。

    回放 payload 与 ``/forecast`` 同形状(index/sectors/stocks),数据全部来自
    存档记录(``_record_to_forecast`` 重组),**不重算、不触网**;前端历史 tab
    直接复用「今日预测」的富布局渲染。每项附带 verified/outcome/actual_return_pct
    供结算徽标。指数按 ``_INDEX_CODES`` 顺序排,确保上证居首作头条。
    """
    if not date:
        return {"dates": _db.trend_dates(limit=60)}
    recs = _db.trend_get_by_date(date)
    if not recs:
        raise HTTPException(status_code=404, detail=f"无 {date} 预测存档")
    index_recs = [r for r in recs if r.get("kind") == "index"]
    sector_recs = [r for r in recs if r.get("kind") == "sector"]
    stock_recs = [r for r in recs if r.get("kind") == "stock"]
    # 指数按 _INDEX_CODES 顺序排,上证(SH000001)居首作头条
    order = {c: i for i, (c, _) in enumerate(_INDEX_CODES)}
    index_recs.sort(key=lambda r: order.get(r.get("code"), 999))
    bull = [r for r in stock_recs if r.get("direction") == "up"]
    bear = [r for r in stock_recs if r.get("direction") == "down"]
    predicted_at = max((r.get("predicted_at") or "" for r in recs), default="")
    return {
        "date": date,
        "generated_at": predicted_at,
        "benchmark": _BENCHMARK_CODE,
        "benchmark_name": _BENCHMARK_NAME,
        "index": [_record_to_forecast(r) for r in index_recs],
        "sectors": [_record_to_forecast(r) for r in sector_recs],
        "stocks": {
            "bull": [_record_to_forecast(r) for r in bull],
            "bear": [_record_to_forecast(r) for r in bear],
        },
    }


@router.post("/verify")
async def trigger_verify(background: BackgroundTasks, force: bool = False):
    """触发到期结算(后台任务,跨 worker status key)。"""
    status = _db.get(_VERIFY_STATUS_KEY, ttl_seconds=600)
    if status and status.get("status") == "running":
        return {"status": "already_running", **status}
    background.add_task(verify_pending_trends, force=force)
    return {"status": "started"}


@router.get("/verify/status")
async def verify_status():
    return _db.get(_VERIFY_STATUS_KEY, ttl_seconds=600) or {"status": "idle"}


# ── 每日自动结算调度 ─────────────────────────────────────────────────────────
async def daily_trend_verify_scheduler():
    """每日收盘后自动结算到期趋势预测,用户进准确率页即最新。

    启动补一次(覆盖停机期间到期窗口),之后每天 16:30 复算(晚于荐股结算 16:00,
    避开并发)。结算幂等:已定格的不动,仅推进仍在窗口内到期的。
    """
    import asyncio
    from loguru import logger

    async def _settle_all():
        try:
            res = await verify_pending_trends()
            logger.info(f"daily_trend_verify: settled {res.get('settled')} "
                        f"(open {res.get('open')})")
        except Exception as exc:
            logger.warning(f"daily_trend_verify failed: {exc}")

    await asyncio.sleep(45)          # 让启动其它预热先跑
    await _settle_all()
    while True:
        now = _dt.datetime.now()
        nxt = now.replace(hour=16, minute=30, second=0, microsecond=0)
        if nxt <= now:
            nxt += _dt.timedelta(days=1)
        await asyncio.sleep(max(60, (nxt - now).total_seconds()))
        await _settle_all()


# ── 每日定时预测(收盘后自动落库,不等用户访问) ─────────────────────────────────
async def daily_trend_forecast_scheduler():
    """每工作日 15:35 定时构建当日趋势预测并落库。

    收盘后跑(当日完整收盘数据就绪),错开 quant pipeline(15:30 选股)避免同时
    扫描头部股争 CPU;周末跳过。复用 ``_get_forecast_cached`` 的 leader 选举/缓存路径
    (内部 build + 落库 + 预热 KV)。启动补跑今日(若未落库),保证停机/错过时段也有数据。

    被 ``app.py`` lifespan 以 ``asyncio.create_task`` 启动;``QF_NO_TREND_FORECAST=1``
    关。时刻可配 ``QF_TREND_FORECAST_HOUR/MINUTE``(默认 15:35)。
    """
    import asyncio
    from loguru import logger

    _HOUR = int(os.getenv("QF_TREND_FORECAST_HOUR", "15"))
    _MIN = int(os.getenv("QF_TREND_FORECAST_MINUTE", "35"))

    def _is_weekday(d: _dt.datetime) -> bool:
        return d.weekday() < 5  # 0-4 周一至周五

    def _next_run(now: _dt.datetime) -> _dt.datetime:
        """下一个运行时刻:工作日 15:35(可配);当天未到则今天,否则下一工作日。"""
        target = now.replace(hour=_HOUR, minute=_MIN, second=0, microsecond=0)
        if now < target and _is_weekday(now):
            return target
        d = now + _dt.timedelta(days=1)
        while not _is_weekday(d):
            d += _dt.timedelta(days=1)
        return d.replace(hour=_HOUR, minute=_MIN, second=0, microsecond=0)

    async def _once():
        try:
            date = _today_str()
            await _get_forecast_cached(date)  # build + 落库 + 预热 KV
            logger.info(f"daily_trend_forecast: built & persisted for {date}")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"daily_trend_forecast failed: {exc}")

    await asyncio.sleep(60)  # 让启动其它预热先跑
    # 启动补跑:今日已落库则跳过(避免覆盖定时已跑的),否则补一次
    try:
        today = _today_str()
        if not _db.trend_get_by_date(today):
            logger.info(f"daily_trend_forecast: startup catch-up for {today}")
            await _once()
    except Exception:  # noqa: BLE001
        pass

    logger.info(f"daily_trend_forecast: scheduler started "
                f"(daily {_HOUR:02d}:{_MIN:02d} on weekdays)")
    while True:
        try:
            now = _dt.datetime.now()
            target = _next_run(now)
            sleep_s = (target - now).total_seconds()
            if sleep_s > 0:
                await asyncio.sleep(sleep_s)
            # 到点再校验工作日(防周末/节假日)
            fire = _dt.datetime.now()
            if _is_weekday(fire):
                await _once()
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            logger.info("daily_trend_forecast: scheduler cancelled, exiting")
            raise
        except Exception as exc:  # noqa: BLE001
            logger.error(f"daily_trend_forecast: loop error: {exc}")
            await asyncio.sleep(300)
