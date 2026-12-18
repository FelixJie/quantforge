"""当日信号每日推送 —— 把「AI 推荐」三类当日触发信号的股票发到飞书目标群。

节奏（用户选定，2026-11-09）：每天两条
  · **09:26 超短量价**：9:20-9:25 集合竞价扫描定格后的量价突破标的，开盘即可操作；
    只读当日 preopen 缓存（ai_picks ultra），扫描未跑出缓存则等（20min 内），
    超时记日志跳过。
  · **15:05 动能买点 + 补仓信号**：收盘数据定稿后推送。触发后先低速补一轮
    **全市场日 K 增量**（market.prewarm_market_klines，并发5/批60/批间3s，约15-20min
    ——QF_NO_MARKET_KLINE=1 时这是全市场 K 线唯一的每日刷新来源，2026-09 底 warmer
    关闭后全市场日K只有自选范围约275只在更新），再生成动能收盘荐股并筛「当日信号」，
    最后重算一轮补仓信号，拼一条卡片推送。

「当日信号」口径（宁缺毋滥——K 线库滞后的票会把几天前的穿越显示成
「今日首次买点」，entry_bars_ago==0 不能直接信）：
  · 动能买点：state==buy 且最后一条信号为 buy 且**信号日==今天**；
  · 超短量价：当日 preopen 缓存全部 picks（竞价扫描本身就是当日信号）；
  · 补仓信号：signal==1 且 signal_time==今天。

非交易日守卫：close 槽先拉沪深300 日 K 验「今天这根 bar 存在」，不存在即视为
节假日，跳过（不浪费 prewarm/AI）；ultra 槽以「今日 preopen 缓存存在」为准
（扫描器只在工作日窗口内运行）。

复用 push 模块：目标群 ``push:target_chat_summary``（总结群，未配置回落
``push:target_chat``）/ 发送应用，send_markdown_to_target(summary=True)
发卡片、_append_log 记推送日志；防重发标记 ``signal_push:push_log``（同
daily_summary:push_log 语义：重启不重发、错过触发点 90min 内补跑、未配置目标群
不标记）。默认开，QF_NO_SIGNAL_PUSH=1 关。
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Query
from loguru import logger

from quantforge.api.routes.auth import get_current_user
from quantforge.api.routes import ai_picks as _ai_picks
from quantforge.api.routes import push as _push
from quantforge.data.storage import db_cache as _db

router = APIRouter(prefix="/signal-push", tags=["signal-push"])

_PUSH_LOG_KEY = "signal_push:push_log"   # 已推送槽标记 JSON（防重启重发）
_CATCHUP_MAX_MIN = 90     # 错过触发点（重启/停机）最多补跑窗口；超出跳过
_ULTRA_WAIT_MAX_MIN = 20  # ultra 缓存未出现（扫描器没跑）最多等多久
_RETRY_MAX = 3            # 推送失败重试上限（每 30s tick 重试一次），超出放弃并标记
_SECTION_CAP = 50         # 每个分节最多列多少只，超出折一行计数

_ULTRA_FIRE = "09:26"
_CLOSE_FIRE = "15:05"

_last_cfg_warn = 0.0
_attempts: dict[str, int] = {}   # {mark: 已失败次数}，推送失败重试计数


# ── 防重发标记 ────────────────────────────────────────────────────────────────

def _load_marks() -> set[str]:
    raw = str(_db.app_config_get(_PUSH_LOG_KEY, "") or "")
    try:
        obj = json.loads(raw)
        return {str(x) for x in obj} if isinstance(obj, list) else set()
    except Exception:
        return set()


def _save_marks(marks: set[str]) -> None:
    keep = sorted(marks)[-30:]   # 只留最近 30 条，防键膨胀
    _db.app_config_set(_PUSH_LOG_KEY, json.dumps(keep, ensure_ascii=False))


def _fire_time(now: datetime, hm: str) -> datetime:
    h, m = map(int, hm.split(":"))
    return now.replace(hour=h, minute=m, second=0, microsecond=0)


# ── 当日信号过滤（纯函数，供单测）─────────────────────────────────────────────

def _filter_momo_today(payload: dict | None, day: str) -> list[dict]:
    """动能买点「当日信号」：仍处 buy 态、最后一条信号是 buy、且信号日==今天。

    不用 entry_bars_ago==0：那是「库内最后一根K线处触发」，K 线库滞后的票会把
    几天前的穿越冒充成当日买点（线上实测 000591 信号日 11-02 却标今日首次）。
    """
    rows: list[dict] = []
    for p in (payload or {}).get("picks") or []:
        m = p.get("momentum") or {}
        ls = m.get("last_signal") or {}
        if str(m.get("state") or "") != "buy":
            continue
        if str(ls.get("type") or "") != "buy":
            continue
        if str(ls.get("date") or "")[:10] != day:
            continue
        rows.append(p)
    rows.sort(key=lambda p: -((p.get("momentum") or {}).get("score") or 0))
    return rows


def _filter_addsig_today(payload: dict | None, day: str) -> list[dict]:
    """补仓信号「当日触发」：signal==1 且信号日==今天。按涨幅倒序。"""
    rows = [it for it in (payload or {}).get("items") or []
            if int(it.get("signal") or 0) == 1
            and str(it.get("signal_time") or "")[:10] == day]
    rows.sort(key=lambda it: -(it.get("change_pct") if it.get("change_pct") is not None else -999))
    return rows


# ── 消息拼装（纯函数，供单测）─────────────────────────────────────────────────

# 纯交易机制类板块标签，不是题材概念，推送里滤掉（含同花顺属性板词条，此为防御）
_MECHANICAL_CONCEPTS = {
    "融资融券", "转融券标的", "转融通标的", "沪股通", "深股通", "富时罗素概念股",
    "MSCI中国", "标普道琼斯A股", "机构重仓", "基金重仓", "社保重仓", "QFII重仓",
    "股权激励", "增持回购", "高送转", "次新股", "AH股", "B股", "GDR",
    "摘帽", "壳资源", "举牌", "同花顺漂亮100", "百元股", "低价股", "微盘股",
    "证金持股", "汇金概念", "国家队持股", "养老金持股", "险资重仓",
    # 同花顺属性板(2026-11-23 口径统一后出现在概念库里)
    "ST板块", "新股与次新股", "注册制次新股", "科创次新股", "独角兽概念",
    "昨日涨停", "昨日连板", "昨日触板",
}


def _clean_concepts(cs) -> list[str]:
    out: list[str] = []
    for c in cs or []:
        n = str(c or "").strip()
        if n and n not in _MECHANICAL_CONCEPTS and n not in out:
            out.append(n)
        if len(out) >= 2:
            break
    return out


def _concept_str(code: str, cls: dict | None, pick: dict | None = None) -> str:
    """一只票的「概念」短语（≤2个，/分隔，无则空串）。

    momentum 荐股优先用 AI 挑好的 ``key_concepts``（最相关1-2个）；其余（超短/补仓、
    AI 未给）取权威概念表前 2 个（过滤交易机制类标签）。``cls`` 为
    ai_picks._build_code_classification() 的映射（code(zfill6)→{"concepts":[...]}）。
    """
    if not cls:
        return ""
    kcs: list[str] = []
    if pick:
        ai_kc = pick.get("key_concepts")
        if isinstance(ai_kc, list):
            kcs = [str(x).strip() for x in ai_kc if str(x).strip()]
    if not kcs:
        info = cls.get(str(code or "").strip().zfill(6)) or {}
        kcs = _clean_concepts(info.get("concepts") or [])
    return "/".join(kcs[:2])

def _fmt_price(v) -> str:
    try:
        return f"{float(v):.2f}"
    except (TypeError, ValueError):
        return "-"


def _fmt_pct(v) -> str:
    try:
        return f"{float(v):+.2f}%"
    except (TypeError, ValueError):
        return "-"


def _row(p: dict, extra: str = "", concepts: str = "") -> str:
    name = str(p.get("name") or "").strip() or str(p.get("code") or "")
    head = f"{name}({p.get('code')})"
    if concepts:
        head += f"·{concepts}"
    return (f"{head} 现价{_fmt_price(p.get('price'))} "
            f"{_fmt_pct(p.get('change_pct'))}"
            f"｜买{_fmt_price(p.get('buy_price'))} 止{_fmt_price(p.get('stop_price'))} "
            f"目{_fmt_price(p.get('target_price'))}{extra}")


def _section(title: str, rows: list[dict], extra_of=None, concept_of=None,
             cap: int = _SECTION_CAP) -> str:
    lines = [f"**{title}（{len(rows)}只）**"]
    if not rows:
        lines[0] = f"**{title}**：今日无"
        return lines[0]
    for p in rows[:cap]:
        concepts = concept_of(p) if concept_of else ""
        lines.append("• " + _row(p, extra_of(p) if extra_of else "", concepts))
    if len(rows) > cap:
        lines.append(f"• ……另有 {len(rows) - cap} 只未列出，见 AI 推荐对应页签")
    return "\n".join(lines)


def _build_ultra_md(payload: dict | None, cls: dict | None = None) -> str:
    """超短量价卡片正文：当日 preopen 缓存全部 picks。"""
    picks = (payload or {}).get("picks") or []
    gen = str((payload or {}).get("generated_at") or "")[:16]

    def _extra(p: dict) -> str:
        vr = (p.get("momentum") or {}).get("vol_ratio")
        try:
            return f"｜量比{float(vr):.1f}"
        except (TypeError, ValueError):
            return ""

    def _concept(p: dict) -> str:
        return _concept_str(p.get("code") or "", cls, p)

    lines = [
        f"9:20-9:25 集合竞价扫描定格（{gen}）。创业板/科创板 5日均量首次上穿60日均量"
        "+竞价涨幅≥3%、近10日涨幅≤20% 未过热。",
        "",
        _section("竞价量价突破", picks, _extra, _concept),
        "",
        "⚠️ 竞价标的波动大：开盘涨幅维持且非一字才可操作，止损-5%/目标+10%，1-3日超短。",
    ]
    return "\n".join(lines)


def _build_close_md(momo_rows: list[dict], addsig_rows: list[dict],
                    day: str, notes: list[str], gen_hm: str,
                    cls: dict | None = None) -> str:
    """收盘卡片正文：动能买点当日触发 + 补仓信号今日触发（含概念标签）。"""

    def _momo_extra(p: dict) -> str:
        score = (p.get("momentum") or {}).get("score")
        try:
            return f"｜动能分{float(score):.0f}"
        except (TypeError, ValueError):
            return ""

    def _concept(p: dict) -> str:
        return _concept_str(p.get("code") or "", cls, p)

    lines = [f"收盘定稿口径（{gen_hm} 生成）。", ""]
    lines.append(_section("🚀 动能买点·今日触发", momo_rows, _momo_extra, _concept))
    lines.append("")
    lines.append(_section("➕ 补仓信号·今日触发", addsig_rows,
                          concept_of=lambda p: _concept_str(p.get("code") or "", cls)))
    lines.append("")
    for n in notes:
        lines.append(n)
    lines.append("口径：动能=今日首次出现买入穿越且仍处买点；补仓=今日触发（创7日新低后动量修复上穿均线）。"
                 "超短量价已于 09:26 单独推送。")
    return "\n".join(lines)


# ── 发送 ─────────────────────────────────────────────────────────────────────

async def _send(title: str, md: str) -> None:
    await _push.send_markdown_to_target(title, md, summary=True)
    _push._append_log("当日信号", title, True)
    logger.info(f"signal_push: 已推送「{title}」")


async def _load_cls() -> dict | None:
    """行业/概念映射（ai_picks 按交易日缓存，纯本地库读；失败不阻断推送）。"""
    try:
        return await asyncio.to_thread(_ai_picks._build_code_classification)
    except Exception as exc:   # noqa: BLE001
        logger.warning(f"signal_push: 概念映射构建失败(本条不带概念): {exc}")
        return None


async def _run_ultra(day: str) -> str:
    """超短量价槽：读当日 preopen 缓存并推送。返回 done/wait/fail。"""
    cached = _ai_picks._latest_today("ultra")
    if not cached:
        return "wait"   # 扫描器还没落盘：下个 tick 再试（等待上限在 _tick 控制）
    if (cached.get("picks") or []):
        title = f"⚡ 当日信号｜超短量价·竞价突破 {day}"
    else:
        title = f"⚡ 当日信号｜超短量价 {day}"
    md = _build_ultra_md(cached, await _load_cls())
    try:
        await _send(title, md)
        return "done"
    except Exception as exc:
        logger.warning(f"signal_push: ultra 推送失败: {exc}")
        return "fail"


async def _momentum_close_payload() -> dict:
    """动能收盘荐股：当前槽有缓存用缓存；没有则现生成；正在被生成则等它落盘。"""
    cached = _ai_picks._load_current_slot("momentum")
    if cached:
        return cached
    try:
        return await _ai_picks._generate("momentum")
    except Exception as exc:   # noqa: BLE001  409=用户/另一路径正在生成
        logger.info(f"signal_push: 动能现生成让路/失败({exc})，等待已有生成落盘")
        for _ in range(16):    # 最多等 4min
            await asyncio.sleep(15)
            cached = _ai_picks._load_current_slot("momentum")
            if cached:
                return cached
        return _ai_picks._latest_today("momentum") or {}


def _is_trading_day_data(day: str) -> bool:
    """今天这根日K是否存在（沪深300 基准）：节假日守卫，防在节假日白跑 prewarm/AI。"""
    try:
        bars = _ai_picks._load_benchmark_bars()
        return bool(bars) and str(bars[-1].get("date") or "")[:10] == day
    except Exception as exc:   # noqa: BLE001
        logger.warning(f"signal_push: 交易日校验失败(按交易日继续): {exc}")
        return True


async def _run_close(day: str) -> str:
    """收盘槽：K线增量 → 动能收盘荐股 → 筛当日信号 → 补仓信号重算 → 推送。"""
    if not await asyncio.to_thread(_is_trading_day_data, day):
        logger.info(f"signal_push: {day} 无当日日K（节假日？），close 槽跳过")
        return "done"   # 标记完成，不再重试

    notes: list[str] = []
    # 1) 全市场日 K 增量（低速率；QF_NO_MARKET_KLINE=1 时这是全市场唯一每日刷新）
    try:
        from quantforge.api.routes.market import prewarm_market_klines
        attempted, ok = await prewarm_market_klines()
        logger.info(f"signal_push: 盘后全市场K线增量 {ok}/{attempted}")
        notes.append(f"📊 已增量更新全市场日K（{ok}/{attempted}只），当日信号覆盖全市场。")
    except Exception as exc:   # noqa: BLE001
        logger.warning(f"signal_push: K线增量失败(沿用本地库继续): {exc}")
        notes.append("📊 全市场日K增量本轮失败，沿用本地库（当日信号覆盖以库内新鲜票为限）。")

    # 2) 动能买点：收盘槽缓存（缺则现生成），筛「当日信号」
    momo = await _momentum_close_payload()
    momo_rows = _filter_momo_today(momo, day)

    # 3) 补仓信号：重算一轮收盘定稿口径（纯本地读+numpy，~20s；失败回退 KV 缓存）
    addsig_rows: list[dict] = []
    try:
        from quantforge.api.routes import add_signal as _as
        payload = await _as._compute_and_store()
        addsig_rows = _filter_addsig_today(payload, day)
    except Exception as exc:   # noqa: BLE001
        logger.warning(f"signal_push: 补仓信号重算失败(读KV缓存兜底): {exc}")
        p = _db.get("add_signal:v3") or _db.get_stale("add_signal:v3") or {}
        addsig_rows = _filter_addsig_today(p, day)
        notes.append("➕ 补仓信号本轮重算失败，用最后一次循环快照。")

    title = f"📈 当日信号｜动能买点+补仓 {day}"
    md = _build_close_md(momo_rows, addsig_rows, day, notes,
                         datetime.now().strftime("%H:%M"), cls=await _load_cls())
    try:
        await _send(title, md)
        return "done"
    except Exception as exc:
        logger.warning(f"signal_push: close 推送失败: {exc}")
        return "fail"


async def _tick(now: datetime) -> None:
    """schedule_loop 单次检查体。仅周一~五（法定节假日由各槽内部守卫兜住）。"""
    global _last_cfg_warn
    if now.weekday() >= 5:
        return
    marks = _load_marks()
    day = _ai_picks._trade_date().isoformat()
    for slot, fire_hm in (("ultra", _ULTRA_FIRE), ("close", _CLOSE_FIRE)):
        mark = f"{day}|{slot}"
        if mark in marks:
            continue
        fire = _fire_time(now, fire_hm)
        if now < fire:
            continue
        if now - fire > timedelta(minutes=_CATCHUP_MAX_MIN):
            marks.add(mark)
            _save_marks(marks)
            logger.info(f"signal_push: {mark} 错过触发点超 {_CATCHUP_MAX_MIN}min，跳过")
            continue
        if not _push._get_summary_target_chat() or _push._get_send_app() is None:
            if time.time() - _last_cfg_warn > 3600:
                _last_cfg_warn = time.time()
                logger.warning("signal_push: 未配置 push:target_chat(_summary) / 发送应用，"
                               "当日信号暂不推送")
            continue   # 不标记：配置好后下个 tick 补推
        if slot == "ultra":
            status = await _run_ultra(day)
            if status == "wait" and now - fire > timedelta(minutes=_ULTRA_WAIT_MAX_MIN):
                logger.info(f"signal_push: {mark} ultra 缓存 {_ULTRA_WAIT_MAX_MIN}min 未出现，跳过")
                status = "done"   # 标记跳过，防整个补跑窗口内每 30s 重查
        else:
            status = await _run_close(day)
        if status == "done":
            _attempts.pop(mark, None)
            marks.add(mark)
            _save_marks(marks)
        elif status == "fail":
            n = _attempts.get(mark, 0) + 1
            _attempts[mark] = n
            if n >= _RETRY_MAX:
                logger.warning(f"signal_push: {mark} 推送连续失败 {n} 次，放弃")
                marks.add(mark)
                _save_marks(marks)
            # 未达上限：下个 tick 重试
        # wait: 什么都不做，下个 tick 再来


async def schedule_loop() -> None:
    """当日信号推送循环：每 30s 醒一次，到点触发对应槽。"""
    logger.info(f"signal_push.schedule_loop: 当日信号推送已启动"
                f"（超短量价 {_ULTRA_FIRE} / 动能+补仓 {_CLOSE_FIRE}）")
    while True:
        try:
            await _tick(datetime.now())
        except Exception as exc:   # noqa: BLE001
            logger.warning(f"signal_push tick 异常: {exc}")
        await asyncio.sleep(30)


# ── 手动验证端点 ─────────────────────────────────────────────────────────────

@router.post("/test")
async def test_push(slot: str = Query("close", description="ultra | close"),
                    full: bool = Query(False, description="close槽是否走完整管线(含K线增量+现生成，约20-30min)"),
                    _user: dict = Depends(get_current_user)):
    """手动构建并立即推送一条当日信号（不写防重发标记），用于上线验证。

    fast 路径（默认）：只读现有缓存（动能当日槽缓存/latest + 补仓 KV 快照），
    不跑 K 线增量、不触发 AI 生成，秒级返回；full=true 走与定时推送完全一致的
    完整管线（K线增量 → 动能现生成 → 补仓重算，约 20-30min）。
    """
    day = _ai_picks._trade_date().isoformat()
    if slot == "ultra":
        cached = _ai_picks._latest_today("ultra")
        if not cached:
            return {"status": "empty", "detail": "今日尚无超短量价 preopen 缓存"}
        md = _build_ultra_md(cached, await _load_cls())
        title = f"⚡ 当日信号｜超短量价·竞价突破 {day}"
        await _send(title, md)
        return {"status": "sent", "title": title, "markdown": md}

    if full:
        status = await _run_close(day)
        return {"status": status}
    # fast：跳过 prewarm/生成/重算，纯读缓存
    momo = _ai_picks._load_current_slot("momentum") or _ai_picks._latest_today("momentum") or {}
    momo_rows = _filter_momo_today(momo, day)
    p = _db.get("add_signal:v3") or _db.get_stale("add_signal:v3") or {}
    addsig_rows = _filter_addsig_today(p, day)
    md = _build_close_md(momo_rows, addsig_rows, day,
                         ["📊 fast 验证路径：未跑K线增量/重算，读现有缓存。"],
                         datetime.now().strftime("%H:%M"), cls=await _load_cls())
    title = f"📈 当日信号｜动能买点+补仓 {day}"
    await _send(title, md)
    return {"status": "sent", "title": title,
            "momo_today": len(momo_rows), "addsig_today": len(addsig_rows),
            "markdown": md}
