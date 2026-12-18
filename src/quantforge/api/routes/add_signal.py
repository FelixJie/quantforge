"""补仓（加仓）信号 API —— 算法见 :mod:`quantforge.analysis.add_signal`。

v2（2026-10-16）：标的从「用户自选」改为**全市场 A 股**（行情快照全集，剔 ST/退市），
并移入 AI 推荐 tab。全市场 5000+ 只不能在请求路径现拉现算（K 线/行情现拉慢且易
限流，请求会挂死），改为后台循环模式：

  - 标的清单：行情快照 stock_quote 全集（market._market_codes_from_snapshot）；
  - 日 K 线：**只读本地 stock_kline 库**（db_cache.kline_load，绝不触网），
    由 kline_warmer 低速灌库（复用 market.prewarm_market_klines，覆盖率达标后空转）；
  - 实时价：stock_quote 快照（SNAPSHOT 循环盘中每 30s 全量刷新），盘中叠加到最后一根；
  - 计算：refresh_loop 仅盘中每 120s 全市场算一遍 -> 写 KV 缓存，纯本地读 + numpy，
    单轮 ~20s；午休/收盘后/周末休眠到下一开盘时点，不再盘后空转重算——盘后叠加
    逻辑关闭且本地 K 线长尾当天收盘 bar 多半未落库，重算会把 payload 锚回旧日期
    （劣化晚间视图），当日终值以收盘前最后一轮为准，晚间由 KV 过期兜底继续服务；
  - API：只读缓存（get -> stale -> warming 占位），毫秒级返回，不触发计算。

payload 只返回「今日触发 / 近 7 日内触发过」的标的（近 30 日触发过的能到 4800+ 只，
塞进列表是噪音，故按 7 日窗口过滤）+ 覆盖统计；过滤后的列表不截断，全量返回。
"""

from __future__ import annotations

import asyncio
from datetime import datetime, time as dtime, timezone, timedelta

import numpy as np
from fastapi import APIRouter, Depends
from loguru import logger

from quantforge.analysis.add_signal import compute_add_signals, daily_gain_stats
from quantforge.data.storage import db_cache as _db
from quantforge.api.routes.auth import get_current_user

router = APIRouter(prefix="/add-signal", tags=["add-signal"])

_CACHE_KEY = "add_signal:v3"  # v3: items 不再截 600 条上限全量返回（v2 是截断版）；v1 是自选版，勿混读
_BAR_COUNT = 300      # 日 K 根数：300 根足够 EMA 双层 warmup 收敛（库里有就给）
_HISTORY_WINDOW = 30  # 历史信号回看窗口（根）
_REFRESH_TRADE = 120  # 盘中重算间隔（秒），对齐 market._kline_read_ttl 节奏
_REFRESH_IDLE = 3600  # 盘后写缓存 TTL 基数（仅手动刷新会走到；循环已不盘后跑）
_CHUNK = 400          # 分块算，压平内存峰值（1G 小机器护栏）


def _now_bj() -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=8)  # 北京时间


def _now_iso() -> str:
    return _now_bj().strftime("%Y-%m-%dT%H:%M:%S")


def _today_str() -> str:
    return _now_bj().strftime("%Y-%m-%d")


def _is_trade_hours() -> bool:
    from quantforge.data.feed.snapshot import is_trade_hours
    return is_trade_hours()


def _next_session_delay() -> float:
    """距离下一个开盘时点（今日 9:25 / 13:00 / 下一工作日 9:25）的秒数。

    供两个后台循环在非交易时段休眠：午休睡到 13:00，收盘后/周末睡到下一工作日
    9:25。节假日按普通工作日处理（is_trade_hours 本身不识别节假日，与旧逻辑一致）。
    """
    now = _now_bj()
    t = now.time()
    if dtime(11, 30) < t < dtime(13, 0):           # 午休 -> 13:00
        target = now.replace(hour=13, minute=0, second=0, microsecond=0)
    elif t < dtime(9, 25) and now.weekday() < 5:   # 早盘前 -> 今日 9:25
        target = now.replace(hour=9, minute=25, second=0, microsecond=0)
    else:                                          # 收盘后/周末 -> 下一工作日 9:25
        d = now + timedelta(days=1)
        while d.weekday() >= 5:
            d += timedelta(days=1)
        target = d.replace(hour=9, minute=25, second=0, microsecond=0)
    return max(1.0, (target - now).total_seconds())


# ── 计算 ─────────────────────────────────────────────────────────────────────

def _signal_for(code: str, quote: dict) -> dict | None:
    """一只标的：读本地 K 线 + 快照价叠加 -> 信号结果。K 线不足/异常返回 None。"""
    bars = _db.kline_load(code, "day", _BAR_COUNT)
    bars = [b for b in bars if b.get("close") is not None]
    if len(bars) < 15:  # warmup 不足，信号无意义
        return None

    bars = sorted(bars, key=lambda b: str(b.get("datetime") or b.get("date") or ""))
    dates = [str(b["datetime"])[:10] for b in bars]
    closes = [float(b["close"]) for b in bars]

    # 价位口径：止损/目标窗口只用「已完成交易日」（截到倒数第二根）——最后一根盘中
    # 会被快照叠加成进行中 K 线、low/high 未定型；且信号日自己的 low 常就是近10日
    # 最低，计入窗口会在结算时「入场即止损」，系统性压垮胜率。
    lows = [float(b["low"]) for b in bars[:-1] if b.get("low") is not None]
    highs = [float(b["high"]) for b in bars[:-1] if b.get("high") is not None]

    # 盘中把快照价叠加到收盘序列（覆盖/追加语义与 v1 一致）：
    # 最后一根就是今天 -> 原地覆盖；K 线滞后 -> 追加一根今天的进行中 K 线。
    price = float(quote.get("price") or 0)
    live_today = False  # 今日进行中 K 线（叠加快照价）——不参与历史涨幅结算
    if price > 0 and _is_trade_hours():
        today = _today_str()
        if dates[-1] == today:
            closes[-1] = price
            live_today = True
        elif dates[-1] < today:
            dates.append(today)
            closes.append(price)
            live_today = True

    add = compute_add_signals(np.asarray(closes, dtype=float))

    hits = [dates[i] for i in range(len(dates)) if add[i] == 1]
    window_from = max(0, len(dates) - _HISTORY_WINDOW)
    history = [dates[i] for i in range(window_from, len(dates)) if add[i] == 1]

    # 历史信号后逐日涨幅（D1..D5）：样本 = 300 根内全部历史触发；今日进行中 K 线
    # 整根剔除（盘中价当结算价会歪样本），前瞻 5 根未走满的信号由 stats 自动剔除。
    stat_dates, stat_closes = (dates[:-1], closes[:-1]) if live_today else (dates, closes)
    hist5 = daily_gain_stats(stat_dates, stat_closes, hits)

    def _f(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    last_close = closes[-1]
    stop_price = round(min(lows[-10:]), 2) if len(lows) >= 10 else None
    target_price = round(max(highs[-60:]), 2) if len(highs) >= 20 else None
    return {
        "code": code,
        "name": (quote.get("name") or "").strip(),
        "cycle": "day",
        "signal": int(add[-1]),
        "signal_time": hits[-1] if hits else "",
        "history": history,
        "hist5": hist5,
        # ── 统一卡片/胜率结算所需（多出的键旧消费者忽略即可）──
        "price": round(price if price > 0 else last_close, 2),
        "change_pct": _f(quote.get("change_pct")),
        "pe": _f(quote.get("pe")),
        "pb": _f(quote.get("pb")),
        "buy_price": round(price if price > 0 else last_close, 2),
        "stop_price": stop_price,
        "target_price": target_price,
        "signals": ["补仓信号"] if int(add[-1]) == 1 else ["近7日触发"],
    }


def _compute_chunk(codes: list[str], quotes: dict, recent_cut: str) -> tuple[list[dict], int, int]:
    """算一批：返回 (值得展示的 items, 可算数, 失败数)。单只失败隔离。

    全市场 5000+ 只，近 30 个交易日里触发过信号的能到 4800+ 只——全塞进列表是
    噪音。只保留「今日触发」与「近 7 日内触发过（最近一次信号）」，正对齐
    「近5个交易日触发」统计卡；每行的历史 chips 仍回看 30 根。
    """
    items: list[dict] = []
    scanned = failed = 0
    for code in codes:
        try:
            item = _signal_for(code, quotes.get(code) or {})
        except Exception as exc:
            logger.debug(f"add_signal {code} 计算失败: {exc}")
            item = None
        if item is None:
            failed += 1
            continue
        scanned += 1
        sig_time = item["signal_time"] or ""
        if item["signal"] == 1 or sig_time >= recent_cut:
            items.append(item)
    return items, scanned, failed


async def _compute_payload() -> dict:
    """全市场算一轮。K 线/行情全部只读本地库，不触网。"""
    from quantforge.api.routes.market import _market_codes_from_snapshot

    codes = await _market_codes_from_snapshot()
    if not codes:
        return {"updated_at": _now_iso(), "demo": False, "warming": False,
                "total_universe": 0, "scanned": 0, "failed_count": 0,
                "today_count": 0, "recent_count": 0, "items": []}

    quotes = await asyncio.to_thread(_db.quote_get_many, codes)
    recent_cut = (_now_bj() - timedelta(days=7)).strftime("%Y-%m-%d")

    items: list[dict] = []
    scanned = failed = 0
    for i in range(0, len(codes), _CHUNK):
        part, sc, fd = await asyncio.to_thread(
            _compute_chunk, codes[i : i + _CHUNK], quotes, recent_cut)
        items.extend(part)
        scanned += sc
        failed += fd

    # 稳定多趟排序：触发在前 -> 信号时间倒序（空时间垫底）-> 代码升序
    items.sort(key=lambda r: r["code"])
    items.sort(key=lambda r: r["signal_time"] or "", reverse=True)
    items.sort(key=lambda r: r["signal"], reverse=True)

    today_count = sum(1 for r in items if r["signal"] == 1)
    recent_count = sum(1 for r in items if (r["signal_time"] or "") >= recent_cut)

    return {"updated_at": _now_iso(), "demo": False, "warming": False,
            "total_universe": len(codes), "scanned": scanned,
            "failed_count": failed, "today_count": today_count,
            "recent_count": recent_count, "items": items}


# ── 胜率闭环落库 ─────────────────────────────────────────────────────────────

_recorded: set[tuple[str, str]] = set()  # {(date, code)} 已落库，防 2min 循环内重复 upsert


def _record_predictions(payload: dict) -> None:
    """把「今日触发」的信号落 predictions（pick_strategy=addsig），供 VERIFY_DAILY 结算胜率。

    幂等：主键 ``{date}_addsig_{code}`` upsert，重复写无副作用（结算字段不在 UPDATE
    子句内）；模块级 set 只是省去每轮无谓写库。口径：
      - 只落 signal==1 且 signal_time==今天 —— 盘后 1h 循环跨午夜后，同一根已完成
        K 线的信号不能按新日期再落一条；
      - 目标>现价>止损 口径守卫 —— 止损/目标窗口不含信号日（见 _signal_for），
        但仍防御异常数据污染结算。
    """
    from quantforge.prediction.tracker import PredictionTracker

    today = _today_str()
    if any(d != today for d, _ in _recorded):  # 跨天清理
        for d, c in list(_recorded):
            if d != today:
                _recorded.discard((d, c))

    picks = []
    for it in payload.get("items") or []:
        if it.get("signal") != 1 or (it.get("signal_time") or "") != today:
            continue
        if (today, it["code"]) in _recorded:
            continue
        price, stop, target = it.get("buy_price"), it.get("stop_price"), it.get("target_price")
        if not (price and stop and target and target > price > stop):
            continue
        picks.append({
            "code": it["code"],
            "name": it.get("name") or "",
            "buy_price": price,
            "stop_price": stop,
            "target_price": target,
            "signals": it.get("signals") or ["补仓信号"],
            "risk_level": "中",
        })
        _recorded.add((today, it["code"]))
    if picks:
        PredictionTracker.record_picks(picks, date=today, pick_strategy="addsig")
        logger.info(f"add_signal: recorded {len(picks)} addsig predictions for {today}")


# ── 后台循环 ─────────────────────────────────────────────────────────────────

_compute_lock = asyncio.Lock()


async def _compute_and_store() -> dict:
    """重算一轮全市场 + 写 KV + 落 predictions。

    refresh_loop 与管理员手动刷新（ai_picks._generate("addsig")）共用；加锁串行，
    避免两条路径同时全市场重算（单轮 ~20s、内存峰值不小）。
    """
    async with _compute_lock:
        payload = await _compute_payload()
        interval = _REFRESH_TRADE if _is_trade_hours() else _REFRESH_IDLE
        await asyncio.to_thread(_db.set, _CACHE_KEY, payload, interval * 5, "add_signal")
        try:
            await asyncio.to_thread(_record_predictions, payload)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"add_signal record predictions error: {exc}")
        return payload


async def refresh_loop() -> None:
    """全市场补仓信号后台重算（仅 leader 启动）。纯本地读，仅盘中 2min 一轮。

    收盘后/午休/周末休眠到下一开盘时点，不再盘后空转：盘后叠加逻辑关闭，本地
    K 线长尾当天收盘 bar 多半未落库，重算会把 payload 锚回旧日期（劣化晚间视图）。
    当日终值 = 收盘前最后一轮，晚间由 KV 过期兜底（get_stale）继续服务。
    """
    logger.info("add_signal.refresh_loop: 全市场补仓信号后台计算启动（仅盘中跑）")
    while True:
        if _is_trade_hours():
            try:
                payload = await _compute_and_store()
                logger.info(
                    f"add_signal refreshed: scanned={payload['scanned']}"
                    f"/{payload['total_universe']} today={payload['today_count']}")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(f"add_signal refresh error: {exc}")
            await asyncio.sleep(_REFRESH_TRADE)
        else:
            logger.info(
                f"add_signal refresh_loop: 非交易时段，休眠 {_next_session_delay()/3600:.1f}h 至下一开盘")
            await asyncio.sleep(_next_session_delay())


async def kline_warmer() -> None:
    """全市场日 K 覆盖度守卫：覆盖不足时低速补灌，达标后只查不灌。

    复用 market.prewarm_market_klines（并发 5 / 批 60 / 批间 3s，限流友好）。
    覆盖率按「库里有 ≥60 根日 K 的代码数 / 快照全集」近似。
    """
    from quantforge.api.routes.market import _market_codes_from_snapshot, prewarm_market_klines
    logger.info("add_signal.kline_warmer: 全市场日 K 覆盖守卫启动")
    while True:
        try:
            codes = await _market_codes_from_snapshot()
            covered = await asyncio.to_thread(_db.kline_code_count, "day", 60)
            if codes and covered < int(len(codes) * 0.97):
                logger.info(
                    f"add_signal kline warmer: 覆盖不足({covered}/{len(codes)})，低速补灌")
                attempted, ok = await prewarm_market_klines()
                logger.info(f"add_signal kline warmer: warmed {ok}/{attempted}")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(f"add_signal kline warmer error: {exc}")
        # 盘中轻查（补灌本身是低速的，查完即歇）；盘后/周末休眠到下一开盘，不再空转
        await asyncio.sleep(1800 if _is_trade_hours() else _next_session_delay())


# ── API ──────────────────────────────────────────────────────────────────────

@router.get("")
async def get_add_signals(current_user: dict = Depends(get_current_user)):
    """只读缓存：后台循环负责算，这里绝不现算（全市场请求路径算不动）。

    缓存空 -> 先给过期旧值兜底 -> 都没有就回 warming 占位（前端自动轮询）。
    """
    cached = await asyncio.to_thread(_db.get, _CACHE_KEY)
    if cached is not None:
        return cached

    stale = await asyncio.to_thread(_db.get_stale, _CACHE_KEY)
    if stale is not None:
        return stale

    return {"updated_at": _now_iso(), "demo": False, "warming": True,
            "total_universe": 0, "scanned": 0, "failed_count": 0,
            "today_count": 0, "recent_count": 0, "items": [],
            "hint": "全市场信号后台计算中；若 K 线库冷启动，首次灌库约需 15-25 分钟"}
