"""季报分析（一级板块）——披露日历 / 季报预增 / 季报预亏 / 净利润断层策略（二级板块）。

独立于「AI 每日精选」的板块。当前实现「净利润断层」子策略，纯规则、不走 AI：
  净利润断层 = ①净利润惊喜(业绩超预期，用净利同比>20%近似) + ②断层(业绩公告后首个
  交易日向上跳空高开≥3%且收阳线)。股票池：消费 / 医药 / 电子 / 通信 四大行业。

数据：东财 datacenter 业绩报表 + 业绩预告 + 预约披露时间表（公告日 / 净利同比 / 行业），
见 ``quantforge.analysis.jegap``；断层判定走本地日 K 缓存（市场 K 线预热器已灌库）。
产出结构与 ai_picks 的 picks 一致，前端复用同一套卡片渲染。

Endpoints:
  GET  /api/quarterly/calendar            → 披露日历：未来预约披露+已披露当季财报（按时间排列，提前埋伏）
  POST /api/quarterly/calendar/refresh    → 后台强制重算（无 AI，秒级）
  GET  /api/quarterly/notice/{code}       → 业绩预告公告原文链接（按需查询，日历点开看文章）
  GET  /api/quarterly/preincrease         → 季报预增推荐（缓存优先；无缓存后台 AI 生成，返回 pending）
  POST /api/quarterly/preincrease/refresh → 后台强制重算
  GET  /api/quarterly/preloss             → 季报预亏推荐（缓存优先；无缓存后台 AI 生成，返回 pending）
  POST /api/quarterly/preloss/refresh     → 后台强制重算
  GET  /api/quarterly/jegap               → 今日净利润断层榜（缓存优先，缺则现场生成）
  POST /api/quarterly/jegap/refresh       → 后台强制重算
  GET  /api/quarterly/jegap/status        → 运行状态 + 缓存覆盖度
  GET  /api/quarterly/clue-log            → 每日线索日志（按策略，当日新增推荐）
"""

from __future__ import annotations

import asyncio
import json
import datetime as _dt
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks
from loguru import logger

router = APIRouter(prefix="/quarterly", tags=["quarterly"])

_CACHE_DIR = Path("data/cache/quarterly")
_RUNNING: dict[str, bool] = {}
_JEGAP_CONCURRENCY = 16


# ── 缓存 helpers（按交易日一份）─────────────────────────────────────────────────

def _trade_date(now: _dt.datetime | None = None) -> _dt.date:
    now = now or _dt.datetime.now()
    day = now.date()
    while day.weekday() >= 5:
        day += _dt.timedelta(days=1)
    return day


def _cache_path(strategy: str, day: str | None = None) -> Path:
    day = day or _trade_date().isoformat()
    return _CACHE_DIR / f"{strategy}_{day}.json"


def _load_cache(strategy: str) -> dict | None:
    f = _cache_path(strategy)
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return None


def _save_cache(strategy: str, data: dict) -> None:
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _cache_path(strategy).write_text(
            json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8"
        )
    except Exception as e:
        logger.warning(f"quarterly cache save failed: {e}")


# ── 每日线索日志：记录每天「新增推荐」了哪些股票 ──────────────────────────────────
_CLUE_LOG_PATH = _CACHE_DIR / "clue_log.json"
_CLUE_LOG_KEEP_DAYS = 90


def _load_clue_log() -> dict:
    if not _CLUE_LOG_PATH.exists():
        return {"jegap": [], "preincrease": [], "preloss": []}
    try:
        data = json.loads(_CLUE_LOG_PATH.read_text(encoding="utf-8"))
        data.setdefault("jegap", [])
        data.setdefault("preincrease", [])
        data.setdefault("preloss", [])
        return data
    except Exception:
        return {"jegap": [], "preincrease": [], "preloss": []}


def _save_clue_log(log: dict) -> None:
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _CLUE_LOG_PATH.write_text(
            json.dumps(log, ensure_ascii=False, default=str), encoding="utf-8"
        )
    except Exception as e:
        logger.warning(f"quarterly clue log save failed: {e}")


def _update_clue_log(strategy: str, picks: list[dict], date: str,
                     brief_fn) -> list[dict]:
    """把今日推荐与历史对比，记录**当日新增**的标的；返回当日新增列表。

    «新增» = 该 code 此前从未在本策略推荐过。按日存一条，同日重算则覆盖。
    """
    log = _load_clue_log()
    entries = [e for e in log.get(strategy, []) if e.get("date") != date]
    seen: set[str] = set()
    for e in entries:
        for it in e.get("new", []):
            if it.get("code"):
                seen.add(it["code"])
    new_items: list[dict] = []
    for p in picks:
        code = (p.get("code") or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        new_items.append({"code": code, "name": p.get("name") or "",
                          "brief": brief_fn(p)})
    entries.append({"date": date, "count": len(new_items), "new": new_items})
    entries.sort(key=lambda e: e.get("date", ""), reverse=True)
    cutoff = (_dt.date.today() - _dt.timedelta(days=_CLUE_LOG_KEEP_DAYS)).isoformat()
    entries = [e for e in entries if e.get("date", "") >= cutoff]
    log[strategy] = entries
    _save_clue_log(log)
    return new_items


def _first_seen_map(strategy: str) -> dict[str, str]:
    """从线索日志构建 {code: 该票首次被本策略推荐的日期}，用于标注「推荐时间」。"""
    log = _load_clue_log()
    out: dict[str, str] = {}
    for e in log.get(strategy, []):
        d = e.get("date") or ""
        if not d:
            continue
        for it in e.get("new", []):
            code = (it.get("code") or "").strip()
            if code and (code not in out or d < out[code]):
                out[code] = d
    return out


def _annotate_first_rec(strategy: str, picks: list[dict], today: str) -> None:
    """给每只 pick 标注首次推荐日期（first_rec_date）+ 是否当日新增（is_new_today）。

    须在 ``_update_clue_log`` 之后调用（此时今日新增已落库，首次日期才完整）。
    """
    seen = _first_seen_map(strategy)
    for p in picks:
        code = (p.get("code") or "").strip()
        d = seen.get(code) or today
        p["first_rec_date"] = d
        p["is_new_today"] = (d == today)


# ── 概念逻辑：3 句话概念逻辑 + 行业 + 最相关 1-2 概念（两榜共用）────────────────────
# 用户要求：季报分析里所有股票都用 3 句话说明其概念逻辑（可参考调研纪要/研报/韭研公社），
# 并标注行业及最相关的 1-2 个概念。直接复用「AI 每日精选」那套：分类映射(行业/概念)取自
# sector_* 落库快照、研报标题取自 stock_reports(全市场入库)作事实锚，AI 据实提炼防臆造。

def _build_concept_logic_prompt(picks: list[dict]) -> str:
    """把每只候选的「行业 / 概念 / 近期研报标题」拼成 AI 写概念逻辑的素材。"""
    lines: list[str] = []
    for i, p in enumerate(picks, 1):
        rc = p.get("_research") or {}
        name = (p.get("name") or "").strip()
        code = (p.get("code") or "").strip().zfill(6)
        bits = []
        if rc.get("industry"):
            bits.append(f"行业：{rc['industry']}")
        concepts = rc.get("concepts") or []
        if concepts:
            bits.append("概念：" + "、".join(concepts[:8]))
        head = f"{i}. {name}({code})"
        lines.append(head + ("  " + " | ".join(bits) if bits else ""))
        titles = rc.get("titles") or []
        if titles:
            lines.append("   近期研报：" + "；".join(titles))
    return "\n".join(lines)


async def _run_concept_logic_ai(picks: list[dict]) -> dict:
    """对一批候选调一次 AI，返回 ``{code|name → {concept_logic, key_concepts}}``。"""
    from quantforge.api.ai_client import chat
    from quantforge.api.research_helpers import _loads_lenient

    material = _build_concept_logic_prompt(picks)
    system = (
        "你是A股行业研究员。任务：对下列每只股票，用**恰好3句话**概括其『概念逻辑』"
        "——它属于什么主题/赛道、核心驱动与看点是什么。只依据所附的「行业/概念/近期研报」"
        "事实展开（可参考研报、调研纪要、韭研公社口径），无相关研报时就行业与概念稳健概括，"
        "**严禁编造业绩数据或不存在的业务**。并从所附「概念」里挑出最相关的1-2个作 key_concepts，不要自创概念名。"
    )
    user = (
        "股票清单（每只附行业/概念/近期研报标题）：\n\n" + material +
        "\n\n请输出一个 JSON 对象，格式如下：\n"
        '{"items":[{"code":"6位代码","name":"简称",'
        '"concept_logic":"恰好3句话的概念逻辑（一段连续文字，句号分隔3句）",'
        '"key_concepts":["最相关概念1","最相关概念2"]}]}\n'
        "要求：1. 为清单里**每一只**都输出一条；2. concept_logic 恰好3句话、据实不臆造；"
        "3. key_concepts 从该只所附「概念」里挑1-2个，没有概念则留空数组；"
        "4. 只输出 JSON 对象本身，不要任何额外文字或代码块标记。"
    )
    text = await chat(system, user, max_tokens=8000,
                      caller="quarterly_concept_logic", timeout=300,
                      disable_reasoning=True)
    data = _loads_lenient(text)
    out: dict[str, dict] = {}
    if isinstance(data, dict):
        for it in (data.get("items") or []):
            if not isinstance(it, dict):
                continue
            entry = {
                "concept_logic": str(it.get("concept_logic") or "").strip(),
                "key_concepts": [c for c in (it.get("key_concepts") or [])
                                 if isinstance(c, str) and c.strip()][:2],
            }
            code = (str(it.get("code") or "")).strip().zfill(6)
            if code and code != "000000":
                out[code] = entry
            nm = str(it.get("name") or "").strip()
            if nm:
                out.setdefault(nm, entry)
    return out


async def _attach_concept_logic(picks: list[dict]) -> None:
    """给季报分析 picks 逐只补 concept_logic(3句) / industry / concepts / key_concepts。

    与「AI 每日精选」同源：分类映射(`_build_code_classification`)给权威行业/概念，研报标题
    (`_attach_research_context`)作事实锚，AI 据实写概念逻辑并挑最相关概念。原地修改 picks。
    """
    targets = [p for p in (picks or []) if (p.get("code") or "").strip()]
    if not targets:
        return
    from quantforge.api.routes import ai_picks as _ap
    try:
        cls = await asyncio.to_thread(_ap._build_code_classification)
    except Exception as e:
        logger.warning(f"quarterly 概念逻辑：分类映射构建失败: {e}")
        cls = {}
    try:
        await asyncio.to_thread(_ap._attach_research_context, targets, cls)
    except Exception as e:
        logger.debug(f"quarterly 概念逻辑：研报素材挂载失败: {e}")
    try:
        logic_map = await _run_concept_logic_ai(targets)
    except Exception as e:
        logger.warning(f"quarterly 概念逻辑 AI 失败: {e}")
        logic_map = {}
    for p in targets:
        code6 = (p.get("code") or "").strip().zfill(6)
        lg = logic_map.get(code6) or logic_map.get((p.get("name") or "").strip()) or {}
        if lg.get("concept_logic"):
            p["concept_logic"] = lg["concept_logic"]
        if lg.get("key_concepts"):
            p["key_concepts"] = lg["key_concepts"]
        p.pop("_research", None)
    # 用权威分类回填 industry/sw_industry/concepts，并校验 key_concepts（防 AI 自创概念名）
    try:
        _ap._apply_classification({"picks": targets}, cls)
    except Exception as e:
        logger.debug(f"quarterly 概念逻辑：分类回填失败: {e}")


# ── 净利润断层：采集 → 断层判定 → 构建 picks ────────────────────────────────────

async def _collect_jegap() -> tuple[list[dict], dict]:
    """采集四大行业预增标的，逐只判定业绩公告后首日是否形成断层 + 漏斗计数。

    返回 ``(候选, funnel)``。候选含 ``_gap``(断层元数据) / ``_ann``(触发公告) /
    ``_days_since_gap``，已按断层日由近及远排序。
    """
    from quantforge.analysis import jegap
    from quantforge.api.routes.ai_picks import _load_bars_cache_only

    # 本季度（用户口径）：6/26 → Q2(06-30)。只看当季正在披露/预告的标的，未披露则为空。
    period = jegap.current_report_period()
    reports, forecasts, qoq_map = await asyncio.gather(
        asyncio.to_thread(jegap.fetch_reports, period),
        asyncio.to_thread(jegap.fetch_forecasts, period),
        asyncio.to_thread(jegap.compute_qoq_map, period),
    )
    # 行业仅财报口径有；预告无行业，按代码回填财报的行业归类
    code_sector = {r["code"]: (r["sector"], r["industry"]) for r in reports}

    merged: dict[str, dict] = {}

    def _add(item: dict, sector: str, industry):
        code = item["code"]
        m = merged.get(code)
        if not m:
            m = merged[code] = {
                "code": code, "name": item["name"], "sector": sector,
                "industry": industry, "growth": item["growth"],
                "period_label": item["period_label"], "anns": [],
            }
        m["growth"] = max(m["growth"], item["growth"])
        if item.get("name"):
            m["name"] = item["name"]
        m["anns"].append({
            "notice_date": item["notice_date"], "source": item["source"],
            "growth": item["growth"], "predict_type": item.get("predict_type"),
        })

    for r in reports:
        _add(r, r["sector"], r["industry"])
    forecast_only = 0
    for f in forecasts:
        sec = code_sector.get(f["code"])
        if sec:
            _add(f, sec[0], sec[1])
        else:
            forecast_only += 1         # 纯预告(暂无财报、无行业)——取消行业限制后仍纳入
            _add(f, "", "")

    # 单季净利环比（仅财报已披露的标的有，纯预告无精确数字）
    for code, m in merged.items():
        q = qoq_map.get(code)
        if q:
            m["qoq"] = q.get("qoq")
            m["qoq_note"] = q.get("note")

    funnel = {
        "market_total": len(reports) + len(forecasts),  # 抓取到的预增公告条数
        "after_filter": len(merged),                    # 全市场去重预增标的
        "scored": 0,                                    # 有日 K 缓存可判定断层
        "buy_points": 0,                                # 形成断层(高开≥3%+收阳)
        "selected": 0,                                  # 断层日落在近窗口(可参与)
        "cap": 0,
        "period": period,
        "period_label": jegap._period_label(period),
        "forecast_only": forecast_only,
    }
    if not merged:
        return [], funnel

    today = _dt.date.today()
    sem = asyncio.Semaphore(_JEGAP_CONCURRENCY)
    scored = 0

    async def _scan(m: dict):
        nonlocal scored
        async with sem:
            bars = await asyncio.to_thread(_load_bars_cache_only, m["code"])
        if not bars or len(bars) < 2:
            return None
        scored += 1
        # 对每个公告日检测断层，保留断层日最新的合格者（预告/财报哪个先触发都纳入）
        best = None
        for a in m["anns"]:
            g = jegap.detect_gap(bars, a["notice_date"])
            if not g:
                continue
            if best is None or g["gap_date"] > best["_gap"]["gap_date"]:
                best = {"_gap": g, "_ann": a}
        if not best:
            return None
        c = {**m}
        c["_gap"] = best["_gap"]
        c["_ann"] = best["_ann"]
        c["_bars"] = bars   # 保留日 K，供前端「日线走势」小图内嵌
        return c

    scanned = await asyncio.gather(*[_scan(m) for m in merged.values()])
    cands = [c for c in scanned if c]
    funnel["scored"] = scored
    funnel["buy_points"] = len(cands)

    kept: list[dict] = []
    for c in cands:
        try:
            days = (today - _dt.date.fromisoformat(c["_gap"]["gap_date"])).days
        except Exception:
            days = 999
        c["_days_since_gap"] = days
        if 0 <= days <= jegap.RECENT_DAYS:
            kept.append(c)
    funnel["selected"] = len(kept)

    # 断层日越新越靠前，再按净利同比、高开幅度
    kept.sort(key=lambda c: (c["_days_since_gap"], -(c["growth"] or 0),
                             -(c["_gap"]["gap_open_pct"] or 0)))
    return kept, funnel


# 断层后价格已涨离缺口收盘价超此幅度 → 入场机会已过，列为「已兑现·观察」
_JEGAP_RUNUP_MAX = 12.0
# 止损相对现价的最大幅度——缺口下沿离现价过远时改用技术止损，避免出现 -50% 的荒谬止损
_JEGAP_STOP_CAP = 10.0


def _build_jegap_picks(cands: list[dict]) -> list[dict]:
    """把断层候选转成 picks（规则化，不走 AI）。需先 enrich 回填现价。

    入场状态三档：
      · 可参与(actionable)：现价仍贴近缺口（涨幅未兑现）、缺口未回补 → 优先推荐。
      · 已兑现(ran_up)：断层后已大涨远离缺口、追高风险大 → 标「观察」、排后。
      · 已回补(filled)：现价跌回缺口下沿之下、断层失效 → 标「观察」、排最后。
    """
    rows: list[dict] = []
    for c in cands:
        g = c["_gap"]
        ann = c["_ann"]
        days = c.get("_days_since_gap", 0)
        growth = c.get("growth")
        qoq = c.get("qoq")
        qoq_note = c.get("qoq_note")
        sector = c.get("sector") or ""
        source = ann.get("source") or "财报"
        ptype = ann.get("predict_type")
        notice_date = ann.get("notice_date") or ""   # 业绩公告日(排序主键)
        prev_close = g.get("prev_close")       # 缺口下沿/回补位
        gap_close = g.get("gap_close")         # 断层日收盘
        gap_open_pct = g.get("gap_open_pct")
        gap_date = g.get("gap_date")
        when = "今日" if days == 0 else f"{days}日前"

        price = c.get("price") or gap_close
        buy = round(price, 2) if price else None

        # 断层后涨幅（相对断层日收盘）
        rise_since = ((price / gap_close - 1.0) * 100.0) if (price and gap_close) else 0.0
        filled = bool(price and prev_close and price < prev_close)     # 缺口回补、失效
        ran_up = bool(not filled and rise_since > _JEGAP_RUNUP_MAX)    # 已大幅兑现
        actionable = not filled and not ran_up

        # 止损 = 缺口下沿(前收)；离现价过远则改技术止损（现价-10%），避免荒谬止损幅度
        stop = prev_close
        if buy and stop and stop < buy and (1 - stop / buy) * 100 <= _JEGAP_STOP_CAP:
            stop_pct = round((1 - stop / buy) * 100, 1)
        else:
            stop = round(buy * (1 - _JEGAP_STOP_CAP / 100), 2) if buy else None
            stop_pct = _JEGAP_STOP_CAP
        target_pct = 15.0
        target = round(buy * (1 + target_pct / 100), 2) if buy else None

        conf = 60
        conf += int(min((growth or 0) / 5.0, 20))          # 净利同比越高越加分
        conf += int(min((gap_open_pct or 0) * 2.0, 12))    # 高开越猛越加分
        conf += max(0, 8 - days // 3)                      # 断层越新越加分
        if ran_up:
            conf -= 18
        if filled:
            conf -= 28
        conf = int(min(95, max(35, conf)))

        if filled:
            state, entry_label = "sell", "缺口回补"
        elif ran_up:
            state, entry_label = "hold", "已兑现·观察"
        else:
            state, entry_label = "buy", "可参与"

        # 环比措辞（单季净利环比，仅财报已披露者有）
        if qoq is not None:
            qoq_txt = f"净利环比{qoq:+.0f}%"
        elif qoq_note:
            qoq_txt = qoq_note
        else:
            qoq_txt = None

        signals = [
            f"净利同比{growth:+.0f}%" if growth is not None else "业绩预增",
            f"高开{gap_open_pct:+.1f}%", "收阳线", f"{when}断层", source,
        ]
        if qoq_txt:
            signals.append(qoq_txt)
        if sector:
            signals.append(sector)

        type_clause = f"{source}{ptype}" if (source == "预告" and ptype) else source
        if qoq is not None:
            qoq_clause = f"单季净利润环比{qoq:+.1f}%，"
        elif qoq_note:
            qoq_clause = f"单季净利润{qoq_note}，"
        else:
            qoq_clause = ""
        reason = (
            f"{c.get('period_label', '')}净利润同比{growth:+.1f}%（{type_clause}），{qoq_clause}"
            f"{ann.get('notice_date')}业绩公告后，{gap_date}首个交易日跳空高开{gap_open_pct:+.1f}%、"
            f"收阳线（断层日全天{g.get('gap_day_chg'):+.1f}%），市场以向上跳空认可业绩超预期，形成净利润断层。"
            f"属{sector}板块。"
        )
        if filled:
            reason += "注意：现价已跌回缺口下沿之下（缺口回补），断层失效，仅供观察、勿抄底。"
        elif ran_up:
            reason += f"注意：断层后现价已较断层收盘上涨{rise_since:+.0f}%，入场机会基本兑现，追高风险大，仅作观察。"

        # 日线走势小图：取本地日 K 缓存最近 60 根收盘，前端 StockMiniChart(intraday=false) 渲染
        bars = c.get("_bars") or []
        kline = [
            {"datetime": b.get("date"), "close": b.get("close")}
            for b in bars[-60:]
            if b.get("close") is not None
        ]

        rows.append({
            "code": c["code"], "name": c["name"], "sector": sector,
            "notice_date": notice_date, "kline": kline,
            "reason": reason, "signals": signals,
            "buy_price": buy, "stop_price": stop, "target_price": target,
            "target_pct": target_pct, "stop_pct": stop_pct,
            "checklist": [
                f"回踩不破缺口下沿(前收 {prev_close})且快速收复，再顺势跟进，勿追高断层当日大阳",
                "成交量较断层日不持续放大、无放量长阴；分时承接有力",
                "业绩高增可持续（非资产处置/补贴等一次性损益），所属板块景气向上",
                f"止损：跌破缺口下沿 {prev_close} 即视为缺口回补、断层失效，离场",
            ],
            "confidence": conf, "risk_level": "中", "holding_period": "2-8周",
            "no_buy_point": not actionable,
            "entry_state": state, "entry_label": entry_label,
            "price": price, "change_pct": c.get("change_pct"),
            "pe": c.get("pe"), "pb": c.get("pb"),
            # 复用 ai_picks 卡片的 momentum 槽位承载断层信息
            "momentum": {
                "score": conf, "state": state,
                "growth": growth, "qoq": qoq, "qoq_note": qoq_note,
                "gap_date": gap_date, "notice_date": notice_date, "days_since": days,
                "gap_open_pct": gap_open_pct, "gap_day_chg": g.get("gap_day_chg"),
                "rise_since": round(rise_since, 1), "source": source,
                "prev_close": prev_close, "gap_close": gap_close,
                "gap_filled": filled, "ran_up": ran_up, "entry_label": entry_label,
                "buy_price": buy, "stop_price": stop, "target_price": target,
                "stop_pct": stop_pct, "target_pct": target_pct,
            },
            "_sortkey": (0 if actionable else (1 if ran_up else 2), days, -(growth or 0)),
            "_notice_date": notice_date,
        })

    # 主键：业绩公告日降序(最新公告在前)；同日再按 可参与>已兑现>已回补、断层越近、增速越高
    rows.sort(key=lambda r: r["_sortkey"])
    rows.sort(key=lambda r: r.get("_notice_date") or "", reverse=True)
    for i, r in enumerate(rows, 1):
        r["rank"] = i
        r.pop("_sortkey", None)
        r.pop("_notice_date", None)
    return rows


def _jegap_summary(picks: list[dict], funnel: dict) -> tuple[str, str]:
    label = funnel.get("period_label", "季报")
    if picks:
        n_act = sum(1 for p in picks if not p.get("no_buy_point"))
        summary = (
            f"净利润断层·{label}：全市场范围内，净利润同比>20%（业绩超预期近似）"
            f"且业绩公告后首个交易日高开≥3%并收阳线的标的共 {len(picks)} 只，"
            f"其中现价仍贴近缺口、可参与 {n_act} 只（其余已大幅兑现或缺口回补，仅供观察）。"
            "断层=市场以向上跳空对业绩报告的认可，跳空越坚决、净利增速越高越受关注。"
        )
        op = ("断层战法：优先参与近期新形成、缺口未回补的断层标的；回踩缺口下沿不破再跟进，"
              "跌破缺口下沿（缺口回补）即断层失效止损。重业绩可持续性、轻短线追涨。")
    else:
        summary = (
            f"净利润断层·{label}：全市场暂无「净利同比>20% + 公告后首日高开≥3%收阳」"
            "的标的；可能因当季披露窗已过较久或断层标的现价已回补缺口，建议耐心等待下一轮业绩季。"
        )
        op = "当前无新形成的净利润断层标的，等待业绩季新的跳空确认。"
    return summary, op


async def _generate_jegap(with_concept: bool = True) -> dict:
    """净利润断层产出：东财业绩榜单 → 缓存断层判定 → 实时回填现价 → 规则化 picks（断层判定不走 AI）。

    ``with_concept``：是否内联生成概念逻辑(走 AI、较慢)。定时/refresh 走 True；冷缓存的实时
    GET 走 False 先快速返回，再由后台 `_enrich_jegap_concept_bg` 补概念逻辑并回写缓存。
    """
    from quantforge.api.routes.ai_picks import _enrich_candidates

    if _RUNNING.get("jegap"):
        cached = _load_cache("jegap")
        if cached:
            return cached
    _RUNNING["jegap"] = True
    try:
        cands, funnel = await _collect_jegap()
        cands = await _enrich_candidates(cands)   # 回填现价/涨跌，用于缺口回补判定
        picks = _build_jegap_picks(cands)
        if with_concept:
            await _attach_concept_logic(picks)    # 概念逻辑(3句)+行业+最相关概念
        funnel["recommended"] = len(picks)
        funnel["actionable"] = sum(1 for p in picks if not p.get("no_buy_point"))
        has_buy_point = funnel["actionable"] > 0
        summary, op = _jegap_summary(picks, funnel)

        now = _dt.datetime.now()
        payload = {
            "generated_at": now.isoformat(),
            "date": _trade_date(now).isoformat(),
            "strategy": "jegap",
            "strategy_label": "净利润断层",
            "no_buy_point": not has_buy_point,
            "market_summary": summary,
            "operation_strategy": op,
            "picks": picks,
            "candidate_count": funnel.get("after_filter", 0),
            "funnel": funnel,
        }
        try:
            new_items = _update_clue_log(
                "jegap", picks, payload["date"],
                lambda p: f"净利同比{(p.get('momentum') or {}).get('growth')}% · "
                          f"{(p.get('entry_label') or '断层')}",
            )
            payload["new_today"] = new_items
            _annotate_first_rec("jegap", picks, payload["date"])
        except Exception as e:
            logger.warning(f"quarterly jegap clue log failed: {e}")
        _save_cache("jegap", payload)
        logger.info(
            f"quarterly[jegap]: 漏斗 预增公告{funnel['market_total']} → 全市场{funnel['after_filter']} "
            f"→ 可评分{funnel['scored']} → 断层{funnel['buy_points']} → 近{funnel.get('selected')}只可参与 "
            f"→ 产出{len(picks)}（报告期 {funnel.get('period_label')}）"
        )

        # 记录预测用于次日验证（与其它策略一致，走 levels 结算）
        try:
            from quantforge.prediction.tracker import PredictionTracker
            PredictionTracker.record_picks(payload["picks"], date=payload["date"],
                                           pick_strategy="jegap")
        except Exception as e:
            logger.warning(f"quarterly jegap: prediction recording failed: {e}")

        return payload
    finally:
        _RUNNING["jegap"] = False


# ── 季报预增：多源(机构荐股/研报/公众号/韭研公社)搜索预增线索 → AI 逐个分析 → 推荐 ──
# 用户需求：从机构荐股、研报、公众号、韭研公社、雪球等网站搜索「预增」类信息找线索，
# 再结合标的逐个分析预增幅度与理由后做出推荐。
# 说明：雪球无稳定免登录通路（本项目一贯不接入，见 review_framework 注释），故以
# 上述四源 + 东财官方业绩预告为骨架；东财预告提供「官方预增幅度」用于校正 AI 输出。

# 预增关键词：聚焦「业绩/利润同比大幅增长、超预期、扭亏、预喜」等措辞。
_PREINC_KEYWORDS: tuple[str, ...] = (
    "预增", "业绩预增", "净利预增", "利润预增", "预增公告", "业绩大增", "净利大增",
    "利润大增", "净利暴增", "业绩暴增", "业绩翻倍", "净利翻倍", "利润翻倍", "业绩高增",
    "业绩高增长", "净利高增", "超预期", "业绩超预期", "大超预期", "预喜", "业绩预喜",
    "扭亏", "扭亏为盈", "减亏", "预盈", "同比大增", "环比大增", "业绩拐点", "困境反转",
    "量利齐升", "增收增利", "业绩爆发", "盈利大增", "盈利高增",
)

_PREINC_LOOKBACK_DAYS = 20      # 预增线索回看天数（业绩季披露较集中，放宽到 20 天）
_PREINC_PER_SOURCE_CAP = 70
_PREINC_MAX_SIGNALS = 130

# 预亏关键词：聚焦「亏损 / 由盈转亏 / 业绩大幅下滑 / 不及预期 / 暴雷」等措辞。
# 与预增对称，用于季报预亏板块的多源线索采集（风险预警 / 排雷口径）。
_PRELOSS_KEYWORDS: tuple[str, ...] = (
    "预亏", "业绩预亏", "亏损", "首亏", "续亏", "由盈转亏", "转亏", "亏损扩大",
    "预减", "业绩预减", "利润预减", "净利大降", "业绩大降", "利润大降", "净利大减",
    "业绩下滑", "利润下滑", "大幅下降", "大幅下滑", "腰斩", "断崖", "暴跌",
    "不及预期", "业绩不及预期", "低于预期", "miss", "业绩变脸", "商誉减值",
    "资产减值", "业绩暴雷", "雷了", "下滑",
)


def _hit_keywords(text: str, keywords) -> list[str]:
    """返回 text 命中的关键词（去重保序）。预增/预亏采集器共用。"""
    t = text or ""
    out: list[str] = []
    for kw in keywords:
        if kw in t and kw not in out:
            out.append(kw)
    return out


def _preinc_hit(text: str) -> list[str]:
    """返回 text 命中的预增关键词（去重保序）。"""
    return _hit_keywords(text, _PREINC_KEYWORDS)


def _preinc_begin(days: int = _PREINC_LOOKBACK_DAYS) -> str:
    return (_dt.date.today() - _dt.timedelta(days=days)).isoformat()


# ── 多源预增线索采集 ──────────────────────────────────────────────────────────

def _harvest_preinc_blog(keywords: tuple = _PREINC_KEYWORDS) -> list[dict]:
    """机构荐股 / 调研纪要（知识星球）：标题/正文含指定关键词（预增/预亏共用）。"""
    from quantforge.data.storage import db_cache as _db
    begin = _preinc_begin()
    out: list[dict] = []
    try:
        rows = _db.blog_posts_search(list(keywords), begin_date=begin, limit=250)
    except Exception as e:
        logger.debug(f"preinc harvest blog failed: {e}")
        rows = []
    for r in rows:
        title = (r.get("ai_title") or r.get("title") or "").strip()
        body = (r.get("content_text") or "").strip()
        kws = _hit_keywords(f"{title} {body}", keywords)
        if not kws:
            continue
        out.append({
            "source": "机构荐股", "source_kind": "blog",
            "title": title or body[:40], "snippet": body[:160],
            "date": (r.get("created_at") or "")[:10], "keywords": kws, "stocks": [],
        })
    return out[:_PREINC_PER_SOURCE_CAP]


def _harvest_preinc_stock_reports(keywords: tuple = _PREINC_KEYWORDS) -> list[dict]:
    """个股研报：标题含指定关键词；自带 stockCode 可直接定位个股。"""
    import sqlite3
    from quantforge.data.storage import db_cache as _db
    from quantforge.data.storage import stock_meta_cache
    out: list[dict] = []
    try:
        conn: sqlite3.Connection = _db._conn()
        like = " OR ".join(["title LIKE ?"] * len(keywords))
        params: list = [f"%{kw}%" for kw in keywords]
        params.append(_preinc_begin())
        rows = conn.execute(
            f"SELECT code, title, org, publish_date FROM stock_reports "
            f"WHERE ({like}) AND publish_date >= ? ORDER BY publish_date DESC LIMIT 250",
            params,
        ).fetchall()
    except Exception as e:
        logger.debug(f"preinc harvest stock_reports failed: {e}")
        rows = []
    names = {}
    try:
        names = stock_meta_cache.get_all_names()
    except Exception:
        pass
    for r in rows:
        title = (r["title"] or "").strip()
        kws = _hit_keywords(title, keywords)
        if not kws:
            continue
        code = (r["code"] or "").strip()
        nm = names.get(code) or names.get(code.zfill(6)) or ""
        out.append({
            "source": "个股研报", "source_kind": "stock_report",
            "title": title, "snippet": (r["org"] or "").strip(),
            "date": (r["publish_date"] or "")[:10], "keywords": kws,
            "stocks": [f"{nm}({code})"] if nm else ([code] if code else []),
        })
    return out[:_PREINC_PER_SOURCE_CAP]


def _harvest_preinc_industry_reports(keywords: tuple = _PREINC_KEYWORDS) -> list[dict]:
    """行业研报：标题/行业名含指定关键词（多为行业景气/业绩前瞻，作补充）。"""
    from quantforge.data.storage import db_cache as _db
    begin = _preinc_begin()
    out: list[dict] = []
    try:
        rows = _db.industry_reports_search(list(keywords), begin_date=begin, limit=200)
    except Exception as e:
        logger.debug(f"preinc harvest industry reports failed: {e}")
        rows = []
    for r in rows:
        title = (r.get("title") or "").strip()
        ind = (r.get("industry_name") or "").strip()
        kws = _hit_keywords(f"{title} {ind}", keywords)
        if not kws:
            continue
        out.append({
            "source": "行业研报", "source_kind": "industry_report",
            "title": title, "snippet": ind, "date": (r.get("publish_date") or "")[:10],
            "keywords": kws, "stocks": [],
        })
    return out[:_PREINC_PER_SOURCE_CAP]


def _harvest_preinc_fenchuan(keywords: tuple = _PREINC_KEYWORDS) -> list[dict]:
    """公众号（纷传快照）：标题/正文含指定关键词。"""
    out: list[dict] = []
    try:
        from quantforge.api.routes import fenchuan as _fc
        posts = (_fc._load_cache() or {}).get("posts") or []
    except Exception as e:
        logger.debug(f"preinc harvest fenchuan failed: {e}")
        posts = []
    begin = _preinc_begin()
    today = _dt.date.today().isoformat()
    for p in posts:
        title = (p.get("title") or "").strip()
        text = (p.get("text") or "").strip()
        kws = _hit_keywords(f"{title} {text}", keywords)
        if not kws:
            continue
        ptime = (p.get("time") or "")[:10]
        if ptime and not (begin <= ptime <= today):
            continue
        out.append({
            "source": "公众号", "source_kind": "fenchuan",
            "title": title or text[:40], "snippet": text[:160],
            "date": ptime, "keywords": kws, "stocks": [],
        })
    return out[:_PREINC_PER_SOURCE_CAP]


def _harvest_preinc_jiuyan(keywords: tuple = _PREINC_KEYWORDS) -> list[dict]:
    """韭研公社社区文章流：标题/正文含指定关键词（免登录签名抓取，带关联个股）。"""
    out: list[dict] = []
    try:
        from quantforge.data.feed import jiuyan
        rows = jiuyan.harvest_keyword_signals(
            list(keywords), lookback_days=_PREINC_LOOKBACK_DAYS, pages=8,
        )
    except Exception as e:
        logger.debug(f"preinc harvest jiuyan failed: {e}")
        rows = []
    for r in rows:
        out.append({
            "source": "韭研公社", "source_kind": "jiuyan",
            "title": r.get("title") or "", "snippet": r.get("snippet") or "",
            "date": r.get("date") or "", "keywords": r.get("keywords") or [],
            "stocks": r.get("stocks") or [],
            "url": f"https://www.jiuyangongshe.com/a/{r.get('article_id')}" if r.get("article_id") else "",
        })
    return out[:_PREINC_PER_SOURCE_CAP]


def _harvest_preinc_signals(keywords: tuple = _PREINC_KEYWORDS) -> dict:
    """汇总各源线索，去重 + 按时间倒序排序（最新在前；同日再按源权重/带个股；预增/预亏共用）。"""
    raw: list[dict] = []
    raw += _harvest_preinc_blog(keywords)       # 主源：机构荐股 / 调研纪要
    raw += _harvest_preinc_jiuyan(keywords)     # 主源：韭研公社
    raw += _harvest_preinc_stock_reports(keywords)
    raw += _harvest_preinc_industry_reports(keywords)
    raw += _harvest_preinc_fenchuan(keywords)

    seen: set[str] = set()
    uniq: list[dict] = []
    for s in raw:
        key = (s.get("title") or "")[:24]
        if not key or key in seen:
            continue
        seen.add(key)
        uniq.append(s)

    def _day_ord(s: dict) -> int:
        """线索日期 → 序数（越大越新；无日期/非法日期返回 0 垫底）。"""
        try:
            return _dt.datetime.strptime((s.get("date") or "")[:10], "%Y-%m-%d").date().toordinal()
        except Exception:
            return 0

    def _rank(s: dict) -> float:
        # 次级排序（仅同日线索间比）：源权重 × 关键词命中数 × 是否带个股
        src_w = {
            "blog": 1.0, "jiuyan": 1.0, "stock_report": 0.85,
            "fenchuan": 0.7, "industry_report": 0.6,
        }.get(s.get("source_kind"), 0.6)
        kw_w = min(1.3, 1.0 + 0.08 * len(s.get("keywords") or []))
        stk_w = 1.15 if s.get("stocks") else 1.0
        return src_w * kw_w * stk_w

    # 用户要求：线索按时间倒序（最新在前），不再按时效×源权重加权混排；
    # 同日之间再按源权重/关键词/带个股加权分，无日期线索垫底。
    uniq.sort(key=lambda s: (_day_ord(s), _rank(s)), reverse=True)
    signals = uniq[:_PREINC_MAX_SIGNALS]
    by_source: dict[str, int] = {}
    for s in signals:
        by_source[s["source"]] = by_source.get(s["source"], 0) + 1
    return {
        "signals": signals, "by_source": by_source, "total": len(signals),
        "updated_at": _dt.datetime.now().isoformat(),
    }


# ── 东财官方业绩预告（提供「官方预增幅度」用于校正 AI 输出）─────────────────────────

def _official_forecasts(period: str) -> tuple[dict, dict, list[dict]]:
    """全市场业绩预告（净利同比>20%）：返回 (按名索引, 按代码索引, 按幅度降序的精简榜)。

    period 为**预测目标季**（本季度）：公司发布的业绩预告即是对当季业绩的预测。
    """
    from quantforge.analysis import jegap
    rows = jegap.fetch_forecasts(period)   # [{code,name,growth,notice_date,predict_type,...}]
    by_name: dict[str, dict] = {}
    by_code: dict[str, dict] = {}
    for r in rows:
        by_code[r["code"]] = r
        if r.get("name"):
            by_name[r["name"]] = r
    compact = [
        {"code": r["code"], "name": r["name"], "growth": r.get("growth"),
         "predict_type": r.get("predict_type"), "notice_date": r.get("notice_date")}
        for r in sorted(rows, key=lambda x: -(x["growth"] or 0))
    ]
    return by_name, by_code, compact


def _official_forecasts_loss(period: str) -> tuple[dict, dict, list[dict]]:
    """全市场业绩预告（预亏口径：预减/首亏/续亏 或 净利同比 < LOSS_MAX）。

    返回 ``(按名索引, 按代码索引, 按幅度升序的精简榜——越亏越靠前)``。与
    ``_official_forecasts`` 对称，供季报预亏板块校正 AI 输出（官方预亏数字优先）。
    """
    from quantforge.analysis import jegap
    rows = jegap.fetch_forecasts_loss(period)   # [{code,name,growth,notice_date,predict_type,...}]
    by_name: dict[str, dict] = {}
    by_code: dict[str, dict] = {}
    for r in rows:
        by_code[r["code"]] = r
        if r.get("name"):
            by_name[r["name"]] = r
    # 预亏榜按 growth 升序（越亏越靠前；growth 为 None 时视为大亏置前）
    def _loss_key(x: dict) -> float:
        g = x.get("growth")
        return g if g is not None else -10**9
    compact = [
        {"code": r["code"], "name": r["name"], "growth": r.get("growth"),
         "predict_type": r.get("predict_type"), "notice_date": r.get("notice_date")}
        for r in sorted(rows, key=_loss_key)
    ]
    return by_name, by_code, compact


# ── AI 逐个分析预增幅度与理由 → 推荐 ───────────────────────────────────────────

def _build_preinc_material(signals: list[dict], forecast_rows: list[dict]) -> str:
    groups: dict[str, list[dict]] = {}
    for s in signals:
        groups.setdefault(s["source"], []).append(s)
    parts: list[str] = []
    for src, items in groups.items():
        lines = []
        for s in items[:45]:
            tag = "/".join(s.get("keywords") or [])
            stk = ("｜相关：" + "、".join(s["stocks"])) if s.get("stocks") else ""
            d = s.get("date") or ""
            lines.append(f"· [{d}][{tag}] {s['title']}{stk}")
        parts.append(f"【{src}】\n" + "\n".join(lines))
    material = "\n\n".join(parts)[:11000]
    if forecast_rows:
        fl = []
        for r in forecast_rows[:70]:
            t = r.get("predict_type") or ""
            fl.append(f"· {r['name']}({r['code']}) 净利同比+{r.get('growth')}% {t}")
        material += "\n\n【东财官方业绩预告·预增幅度（净利同比，权威数据）】\n" + "\n".join(fl)
    return material[:13500]


async def _run_preinc_ai(harvest: dict, forecast_rows: list[dict],
                         by_name: dict, by_code: dict, period_label: str = "") -> dict:
    """综合多源预增线索 + 官方预告 → AI 逐个标的分析预增幅度/理由 → 推荐清单。"""
    from quantforge.api.ai_client import chat
    from quantforge.api.research_helpers import _loads_lenient
    from quantforge.api.routes.price_surge import _enrich_stocks, _name_to_code

    signals = harvest.get("signals") or []
    if not signals and not forecast_rows:
        return {
            "picks": [],
            "summary": "近期暂未从机构荐股/研报/公众号/韭研公社等源捕捉到明显的业绩预增线索。",
            "signal_count": 0, "generated_at": _dt.datetime.now().isoformat(),
        }

    material = _build_preinc_material(signals, forecast_rows)
    target = period_label or "本季度"
    system = (
        f"你是A股「业绩预增」主题分析师。任务：从下列多源线索（机构荐股/调研纪要、韭研公社"
        "为主，个股研报/公众号/行业研报为辅）与东财官方业绩预告中，挑出**当季（即预测目标季"
        f" {target}）业绩确实预增（净利润大幅增长/扭亏/超预期）**且逻辑扎实的个股，逐个**预测"
        f"其 {target} 的业绩**，分析『预增幅度（同比）』『环比趋势』与『预增理由』，给出推荐。"
        "要求实事求是：**预增幅度优先采用【官方业绩预告】里的净利同比数字**；无官方预告的标的，"
        "用线索中卖方/媒体提到的幅度并注明是观点预估、不得编造精确数字；环比（较上一季度的"
        "单季净利环比趋势）结合线索定性判断（明显改善/持平/走弱），无依据则写「待披露」；"
        "预增理由要落到具体驱动（量价齐升/订单放量/产品涨价/产能释放/新品/降本/并表/低基数等）。"
        "**只对有明确预增或扭亏线索的标的做预测**，没有预增/扭亏线索的标的不要预测、不要硬凑。"
        "**increase_source 必须区分机构预测与官方预增**：仅当该标的确实出现在上文【官方业绩预告】"
        "清单中才可填『官方预告』，其余（机构荐股/研报/公众号/韭研公社等线索推断）一律填"
        "『机构预测』或『媒体观点』，严禁把机构预测标成官方预告。"
    )
    user = (
        f"预测目标季：**{target}**（对每只标的，预测其该季业绩；若该标的最新仅披露上一季，"
        "则预测本季）。以下是近期多源采集到的『业绩预增』线索与官方业绩预告：\n\n" + material +
        "\n\n请综合判断，输出一个 JSON 对象，格式如下：\n"
        '{"summary":"一句话整体判断（本季哪些方向/标的的预增最值得关注，2-3句）",'
        '"picks":[{'
        '"name":"股票简称（A股，不要代码）",'
        '"increase":"预增幅度（如 净利同比+120%~150% / 净利同比+80% / 扭亏为盈；'
        '有官方预告的用官方数字，无则写机构/媒体预估并标注）",'
        '"increase_source":"官方预告|机构预测|媒体观点",'
        '"qoq":"环比趋势（如 单季净利环比明显改善/环比走强/环比持平/环比走弱/环比扭亏/待披露）",'
        '"reason":"预增理由（具体驱动因素，结合线索，2-3句）",'
        '"evidence":["支撑判断的线索标题1","线索标题2"],'
        '"catalyst":"短期催化（业绩披露窗、订单、涨价落地等）",'
        '"confidence":"高|中|低"}]}\n'
        "要求：\n"
        "1. **列出所有有预增/扭亏证据的标的，不要人为限制数量、不要自行删减**；按确定性与弹性排序；\n"
        "2. 每只必须给出 increase、qoq 与 reason，并尽量给 evidence（引用上文线索标题）；\n"
        "3. increase 有官方业绩预告的，increase_source 填『官方预告』并采用其净利同比数字；"
        "仅限官方预告清单内出现的标的，其余一律填『机构预测』或『媒体观点』；\n"
        "4. **只预测有预增或扭亏线索的标的**，没有此类线索的不要纳入；\n"
        "5. confidence：高=官方预告已出且增幅大/多源印证；中=卖方明确预估、趋势确立；低=预期/传闻；\n"
        "6. 只输出 JSON 对象本身，不要任何额外文字或代码块标记。"
    )

    text = await chat(system, user, max_tokens=8000, caller="quarterly_preincrease", timeout=420, disable_reasoning=True)
    data = _loads_lenient(text)
    if not isinstance(data, dict):
        data = {}
    picks = [p for p in (data.get("picks") or []) if isinstance(p, dict)]

    rev = _name_to_code()
    out_picks: list[dict] = []
    for p in picks:
        nm = str(p.get("name") or "").strip()
        if not nm:
            continue
        enr = _enrich_stocks([nm], rev)
        info = enr[0] if enr else {"name": nm, "code": ""}
        p["name"] = info.get("name") or nm
        p["code"] = info.get("code") or ""
        p["price"] = info.get("price")
        p["change_pct"] = info.get("change_pct")
        p["market_cap"] = info.get("market_cap")
        # 官方预告幅度校正：以东财权威数据覆盖 AI 的幅度判断
        off = (by_code.get(p["code"]) if p["code"] else None) or by_name.get(nm)
        if off:
            p["official_growth"] = off.get("growth")
            p["predict_type"] = off.get("predict_type")
            p["notice_date"] = off.get("notice_date")
            if off.get("growth") is not None:
                p["increase"] = f"净利同比+{off['growth']}%" + (f"（{off.get('predict_type')}）" if off.get("predict_type") else "")
                p["increase_source"] = "官方预告"
        elif p.get("increase_source") == "官方预告":
            # 官方预告表查无此标的：AI 自称的『官方预告』不可信，降级为机构预测（防误标）
            p["increase_source"] = "机构预测"
        ev = p.get("evidence")
        if isinstance(ev, str):
            p["evidence"] = [ev]
        elif not isinstance(ev, list):
            p["evidence"] = []
        out_picks.append(p)

    # 排序（用户要求）：把官方预告与机构预测分开，**机构预测在前、官方预告在后**；
    # 组内再按置信度、增幅排序。官方预告本身另有「官方业绩预告增幅榜」可查。
    conf_rank = {"高": 0, "中": 1, "低": 2}
    out_picks.sort(key=lambda p: (
        1 if p.get("increase_source") == "官方预告" else 0,   # 机构预测/媒体观点在前
        conf_rank.get(p.get("confidence"), 3),
        -(p.get("official_growth") or 0),
    ))
    for i, p in enumerate(out_picks, 1):
        p["rank"] = i

    return {
        "picks": out_picks,
        "summary": str(data.get("summary") or ""),
        "signal_count": len(signals),
        "by_source": harvest.get("by_source", {}),
        "generated_at": _dt.datetime.now().isoformat(),
    }


# ── 季报预亏：多源搜索预亏/不及预期线索 → AI 逐个分析 → 风险预警 ──────────────

def _build_preloss_material(signals: list[dict], forecast_rows: list[dict]) -> str:
    groups: dict[str, list[dict]] = {}
    for s in signals:
        groups.setdefault(s["source"], []).append(s)
    parts: list[str] = []
    for src, items in groups.items():
        lines = []
        for s in items[:45]:
            tag = "/".join(s.get("keywords") or [])
            stk = ("｜相关：" + "、".join(s["stocks"])) if s.get("stocks") else ""
            d = s.get("date") or ""
            lines.append(f"· [{d}][{tag}] {s['title']}{stk}")
        parts.append(f"【{src}】\n" + "\n".join(lines))
    material = "\n\n".join(parts)[:11000]
    if forecast_rows:
        fl = []
        for r in forecast_rows[:70]:
            t = r.get("predict_type") or ""
            g = r.get("growth")
            gs = f"{g}%" if g is not None else "—"
            fl.append(f"· {r['name']}({r['code']}) 净利同比{gs} {t}")
        material += "\n\n【东财官方业绩预告·预亏幅度（净利同比，权威数据）】\n" + "\n".join(fl)
    return material[:13500]


async def _run_preloss_ai(harvest: dict, forecast_rows: list[dict],
                          by_name: dict, by_code: dict, period_label: str = "") -> dict:
    """综合多源预亏线索 + 官方预亏预告 → AI 逐个标的分析下滑/亏损 → 风险预警清单。"""
    from quantforge.api.ai_client import chat
    from quantforge.api.research_helpers import _loads_lenient
    from quantforge.api.routes.price_surge import _enrich_stocks, _name_to_code

    signals = harvest.get("signals") or []
    if not signals and not forecast_rows:
        return {
            "picks": [],
            "summary": "近期暂未从机构荐股/研报/公众号/韭研公社等源捕捉到明显的业绩预亏/不及预期线索。",
            "signal_count": 0, "generated_at": _dt.datetime.now().isoformat(),
        }

    material = _build_preloss_material(signals, forecast_rows)
    target = period_label or "本季度"
    system = (
        f"你是A股「业绩预亏 / 不及预期」风险分析师。任务：从下列多源线索（机构荐股/调研纪要、韭研公社"
        "为主，个股研报/公众号/行业研报为辅）与东财官方业绩预告中，挑出**当季（即预测目标季"
        f" {target}）业绩可能预亏（首亏/续亏/由盈转亏）、大幅下滑（预减）或不及预期**的个股，逐个**预测"
        f"其 {target} 的业绩**，分析『下滑幅度（净利同比）』『环比趋势』与『预亏理由』，给出风险预警。"
        "要求实事求是：**下滑幅度优先采用【官方业绩预告】里的净利同比数字**；无官方预告的标的，"
        "用线索中卖方/媒体提到的幅度并注明是观点预估、不得编造精确数字；环比（较上一季度的"
        "单季净利环比趋势）结合线索定性判断（明显恶化/持平/改善），无依据则写「待披露」；"
        "预亏理由要落到具体驱动（需求下滑/价格下跌/成本上升/减值计提/汇兑损失/费用大增/高基数/并表变动等）。"
        "**只对有明确预亏、大幅下滑或不及预期线索的标的做预测**，没有此类线索的标的不要预测、不要硬凑。"
        "**decrease_source 必须区分机构预测与官方预亏预告**：仅当该标的确实出现在上文【官方业绩预告】"
        "清单中才可填『官方预告』，其余（机构荐股/研报/公众号/韭研公社等线索推断）一律填"
        "『机构预测』或『媒体观点』，严禁把机构预测标成官方预告。"
    )
    user = (
        f"预测目标季：**{target}**（对每只标的，预测其该季业绩；若该标的最新仅披露上一季，"
        "则预测本季）。以下是近期多源采集到的『业绩预亏 / 不及预期』线索与官方业绩预告：\n\n" + material +
        "\n\n请综合判断，输出一个 JSON 对象，格式如下：\n"
        '{"summary":"一句话整体判断（本季哪些方向/标的的预亏风险最值得警惕，2-3句）",'
        '"picks":[{'
        '"name":"股票简称（A股，不要代码）",'
        '"decrease":"预亏/下滑幅度（如 净利同比-50%~-30% / 净利同比-80% / 首亏·由盈转亏 / 续亏·亏损扩大；'
        '有官方预告的用官方数字，无则写机构/媒体预估并标注）",'
        '"decrease_source":"官方预告|机构预测|媒体观点",'
        '"qoq":"环比趋势（如 单季净利环比明显恶化/环比走弱/环比持平/环比改善/待披露）",'
        '"reason":"预亏理由（具体驱动因素，结合线索，2-3句）",'
        '"evidence":["支撑判断的线索标题1","线索标题2"],'
        '"catalyst":"短期风险点（业绩披露窗、减值、订单取消等）",'
        '"confidence":"高|中|低"}]}\n'
        "要求：\n"
        "1. **列出所有有预亏/下滑/不及预期证据的标的，不要人为限制数量、不要自行删减**；按确定性与风险程度排序；\n"
        "2. 每只必须给出 decrease、qoq 与 reason，并尽量给 evidence（引用上文线索标题）；\n"
        "3. decrease 有官方业绩预告的，decrease_source 填『官方预告』并采用其净利同比数字；"
        "仅限官方预告清单内出现的标的，其余一律填『机构预测』或『媒体观点』；\n"
        "4. **只预测有预亏/下滑/不及预期线索的标的**，没有此类线索的不要纳入；\n"
        "5. confidence：高=官方预告已出且明确预亏/多源印证；中=卖方明确指出下滑、趋势确立；低=传闻/推测；\n"
        "6. 只输出 JSON 对象本身，不要任何额外文字或代码块标记。"
    )

    text = await chat(system, user, max_tokens=8000, caller="quarterly_preloss", timeout=420, disable_reasoning=True)
    data = _loads_lenient(text)
    if not isinstance(data, dict):
        data = {}
    picks = [p for p in (data.get("picks") or []) if isinstance(p, dict)]

    rev = _name_to_code()
    out_picks: list[dict] = []
    for p in picks:
        nm = str(p.get("name") or "").strip()
        if not nm:
            continue
        enr = _enrich_stocks([nm], rev)
        info = enr[0] if enr else {"name": nm, "code": ""}
        p["name"] = info.get("name") or nm
        p["code"] = info.get("code") or ""
        p["price"] = info.get("price")
        p["change_pct"] = info.get("change_pct")
        p["market_cap"] = info.get("market_cap")
        # 官方预亏预告校正：以东财权威数据覆盖 AI 的幅度判断
        off = (by_code.get(p["code"]) if p["code"] else None) or by_name.get(nm)
        if off:
            p["official_growth"] = off.get("growth")
            p["predict_type"] = off.get("predict_type")
            p["notice_date"] = off.get("notice_date")
            if off.get("growth") is not None:
                g = off["growth"]
                p["decrease"] = f"净利同比{g}%" + (f"（{off.get('predict_type')}）" if off.get("predict_type") else "")
                p["decrease_source"] = "官方预告"
        elif p.get("decrease_source") == "官方预告":
            # 官方预告表查无此标的：AI 自称的『官方预告』不可信，降级为机构预测（防误标）
            p["decrease_source"] = "机构预测"
        ev = p.get("evidence")
        if isinstance(ev, str):
            p["evidence"] = [ev]
        elif not isinstance(ev, list):
            p["evidence"] = []
        out_picks.append(p)

    # 排序（与预增对称）：机构预测在前、官方预告在后；组内按置信度、下滑幅度（越亏越前）
    conf_rank = {"高": 0, "中": 1, "低": 2}

    def _drop_key(p: dict) -> float:
        g = p.get("official_growth")
        return g if g is not None else 0.0

    out_picks.sort(key=lambda p: (
        1 if p.get("decrease_source") == "官方预告" else 0,   # 机构预测/媒体观点在前
        conf_rank.get(p.get("confidence"), 3),
        _drop_key(p),    # 越亏（数字越小）越靠前
    ))
    for i, p in enumerate(out_picks, 1):
        p["rank"] = i

    return {
        "picks": out_picks,
        "summary": str(data.get("summary") or ""),
        "signal_count": len(signals),
        "by_source": harvest.get("by_source", {}),
        "generated_at": _dt.datetime.now().isoformat(),
    }


def _preinc_fallback_picks(forecast_rows: list[dict]) -> list[dict]:
    """AI 不可用/无产出时的兜底：按官方预告全量列出（已是预增/扭亏标的，不删减）。"""
    picks: list[dict] = []
    for i, r in enumerate(forecast_rows, 1):
        g = r.get("growth")
        t = r.get("predict_type") or ""
        picks.append({
            "rank": i, "name": r["name"], "code": r["code"],
            "increase": f"净利同比+{g}%" + (f"（{t}）" if t else ""),
            "increase_source": "官方预告",
            "qoq": "待披露",
            "official_growth": g, "predict_type": t, "notice_date": r.get("notice_date"),
            "reason": f"东财业绩预告净利润同比+{g}%（{t or '预增'}），具体增长驱动与环比趋势待结合公告与研报进一步跟踪。",
            "evidence": [], "catalyst": "业绩披露窗", "confidence": "中",
            "price": None, "change_pct": None,
        })
    return picks


def _preloss_fallback_picks(forecast_rows: list[dict]) -> list[dict]:
    """AI 不可用/无产出时的兜底：按官方预亏预告全量列出（已是预亏/下滑标的，不删减）。"""
    picks: list[dict] = []
    for i, r in enumerate(forecast_rows, 1):
        g = r.get("growth")
        t = r.get("predict_type") or ""
        gs = f"{g}%" if g is not None else "—"
        picks.append({
            "rank": i, "name": r["name"], "code": r["code"],
            "decrease": f"净利同比{gs}" + (f"（{t}）" if t else ""),
            "decrease_source": "官方预告",
            "qoq": "待披露",
            "official_growth": g, "predict_type": t, "notice_date": r.get("notice_date"),
            "reason": f"东财业绩预告净利润同比{gs}（{t or '预亏/下滑'}），具体下滑驱动与环比趋势待结合公告与研报进一步跟踪。",
            "evidence": [], "catalyst": "业绩披露窗", "confidence": "中",
            "price": None, "change_pct": None,
        })
    return picks


async def _generate_preincrease() -> dict:
    """季报预增：多源搜集预增线索 + 官方预告 → AI 逐个分析幅度/理由 → 推荐清单。"""
    if _RUNNING.get("preincrease"):
        cached = _load_cache("preincrease")
        if cached:
            return cached
    _RUNNING["preincrease"] = True
    try:
        from quantforge.analysis import jegap
        # 预测目标 = 本季度（最近已披露季的下一季）：Q1已出→预测Q2，Q2已出→预测Q3。
        period = jegap.current_report_period()
        period_label = jegap._period_label(period)

        harvest = await asyncio.to_thread(_harvest_preinc_signals)
        by_name, by_code, forecast_rows = await asyncio.to_thread(_official_forecasts, period)

        try:
            result = await _run_preinc_ai(harvest, forecast_rows, by_name, by_code, period_label)
        except Exception as e:
            logger.warning(f"quarterly preincrease AI failed, fallback to 官方预告榜: {e}")
            result = {"picks": [], "summary": "", "by_source": harvest.get("by_source", {})}

        picks = result.get("picks") or []
        if not picks and forecast_rows:
            picks = _preinc_fallback_picks(forecast_rows)
            result["summary"] = result.get("summary") or (
                f"季报预增·{period_label}：AI 线索分析暂未产出，先以东财官方业绩预告增幅榜兜底展示。"
            )

        await _attach_concept_logic(picks)        # 概念逻辑(3句)+行业+最相关概念

        now = _dt.datetime.now()
        payload = {
            "generated_at": now.isoformat(),
            "date": _trade_date(now).isoformat(),
            "strategy": "preincrease",
            "strategy_label": "季报预增",
            "period_label": period_label,
            "summary": result.get("summary") or (
                f"季报预增·{period_label}：从机构荐股/研报/公众号/韭研公社等源搜集预增线索，"
                f"结合东财官方业绩预告逐个分析后推荐 {len(picks)} 只。"
            ),
            "picks": picks,
            "count": len(picks),
            "signal_count": harvest.get("total", 0),
            "by_source": harvest.get("by_source", {}),
            "forecast_top": forecast_rows[:40],     # 官方预增榜参考（精简，无行情）
            "forecast_count": len(forecast_rows),
        }
        try:
            new_items = _update_clue_log(
                "preincrease", picks, payload["date"],
                lambda p: f"{p.get('increase') or '预增'} · {p.get('confidence') or '中'}信心",
            )
            payload["new_today"] = new_items
            _annotate_first_rec("preincrease", picks, payload["date"])
        except Exception as e:
            logger.warning(f"quarterly preincrease clue log failed: {e}")
        _save_cache("preincrease", payload)
        logger.info(
            f"quarterly[preincrease]: {period_label} 线索{harvest.get('total', 0)}条 "
            f"+ 官方预告{len(forecast_rows)}只 → 推荐{len(picks)}只"
        )
        # 披露日历的「机构预测」标注依赖本榜：若日历缓存已在，同步刷新（无 AI，秒级）
        if _load_cache("calendar"):
            try:
                await _generate_calendar()
            except Exception as e:
                logger.warning(f"quarterly: calendar refresh after preincrease failed: {e}")
        return payload
    finally:
        _RUNNING["preincrease"] = False


async def _generate_preloss() -> dict:
    """季报预亏：多源搜集预亏/不及预期线索 + 官方预亏预告 → AI 逐个分析下滑/亏损 → 风险预警清单。"""
    if _RUNNING.get("preloss"):
        cached = _load_cache("preloss")
        if cached:
            return cached
    _RUNNING["preloss"] = True
    try:
        from quantforge.analysis import jegap
        # 预测目标 = 本季度（最近已披露季的下一季）：Q1已出→预测Q2，Q2已出→预测Q3。
        period = jegap.current_report_period()
        period_label = jegap._period_label(period)

        harvest = await asyncio.to_thread(_harvest_preinc_signals, _PRELOSS_KEYWORDS)
        by_name, by_code, forecast_rows = await asyncio.to_thread(_official_forecasts_loss, period)

        try:
            result = await _run_preloss_ai(harvest, forecast_rows, by_name, by_code, period_label)
        except Exception as e:
            logger.warning(f"quarterly preloss AI failed, fallback to 官方预亏预告榜: {e}")
            result = {"picks": [], "summary": "", "by_source": harvest.get("by_source", {})}

        picks = result.get("picks") or []
        if not picks and forecast_rows:
            picks = _preloss_fallback_picks(forecast_rows)
            result["summary"] = result.get("summary") or (
                f"季报预亏·{period_label}：AI 线索分析暂未产出，先以东财官方业绩预亏预告榜兜底展示。"
            )

        await _attach_concept_logic(picks)        # 概念逻辑(3句)+行业+最相关概念

        now = _dt.datetime.now()
        payload = {
            "generated_at": now.isoformat(),
            "date": _trade_date(now).isoformat(),
            "strategy": "preloss",
            "strategy_label": "季报预亏",
            "period_label": period_label,
            "summary": result.get("summary") or (
                f"季报预亏·{period_label}：从机构荐股/研报/公众号/韭研公社等源搜集预亏/不及预期线索，"
                f"结合东财官方业绩预告逐个分析后预警 {len(picks)} 只。"
            ),
            "picks": picks,
            "count": len(picks),
            "signal_count": harvest.get("total", 0),
            "by_source": harvest.get("by_source", {}),
            "forecast_top": forecast_rows[:40],     # 官方预亏榜参考（精简，无行情，升序·越亏越前）
            "forecast_count": len(forecast_rows),
        }
        try:
            new_items = _update_clue_log(
                "preloss", picks, payload["date"],
                lambda p: f"{p.get('decrease') or '预亏'} · {p.get('confidence') or '中'}信心",
            )
            payload["new_today"] = new_items
            _annotate_first_rec("preloss", picks, payload["date"])
        except Exception as e:
            logger.warning(f"quarterly preloss clue log failed: {e}")
        _save_cache("preloss", payload)
        logger.info(
            f"quarterly[preloss]: {period_label} 线索{harvest.get('total', 0)}条 "
            f"+ 官方预亏预告{len(forecast_rows)}只 → 预警{len(picks)}只"
        )
        # 披露日历的「机构预测」标注依赖本榜：若日历缓存已在，同步刷新（无 AI，秒级）
        if _load_cache("calendar"):
            try:
                await _generate_calendar()
            except Exception as e:
                logger.warning(f"quarterly: calendar refresh after preloss failed: {e}")
        return payload
    finally:
        _RUNNING["preloss"] = False


# ── 披露日历：未来预约披露 + 已披露当季财报（按时间排列，找临近披露的票提前埋伏）──

def _inst_forecast_map() -> dict[str, str]:
    """机构预测预增/预亏映射 ``{code: 预增|预亏}``，供披露日历与官方预告区分标注。

    取当日季报预增/预亏 AI 榜中**非官方来源**（机构预测/媒体观点）的标的；
    官方预告标的由 fetch_forecast_type_map 覆盖，此处跳过防口径打架。
    无当日 AI 缓存时返回空表（日历暂不标机构预测，定时生成 AI 榜后刷新即有）。
    """
    out: dict[str, str] = {}
    for strategy, ftype, src_key in (
        ("preincrease", "预增", "increase_source"),
        ("preloss", "预亏", "decrease_source"),
    ):
        cached = _load_cache(strategy) or {}
        for p in cached.get("picks") or []:
            if not isinstance(p, dict) or p.get(src_key) == "官方预告":
                continue
            code = str(p.get("code") or "").strip()
            if code:
                out.setdefault(code, ftype)
    return out


def _build_calendar_payload(period: str, period_label: str,
                            cal: dict, fc_types: dict[str, str],
                            inst_map: dict[str, str] | None = None,
                            fc_info: dict[str, dict] | None = None) -> dict:
    """把披露日历原始行组装成前端 payload（同步、纯计算）。

    upcoming 逐只标注 forecast_type（已发预告类型：预增/扭亏=利好已明，
    预减/首亏/续亏=利空已明；未发预告=业绩悬念大，埋伏价值与风险都更高），
    并区分来源 forecast_source：**官方预告与机构预测都有时，显示官方预告**
    （权威口径优先）；无官方预告但当季预增/预亏 AI 榜有机构预测（机构预测/
    媒体观点）的标『机构预测』。官方预告行附 forecast_info（公告日期/预告原文/
    变动原因/增幅区间，前端点开看详情，公告原文链接由 /notice/{code} 按需取）；
    并做按日聚合 daily（披露节奏）与统计。
    """
    today = _dt.date.today()
    today_iso = today.isoformat()
    upcoming = cal.get("upcoming") or []
    published = cal.get("published") or []
    inst_map = inst_map or {}
    fc_info = fc_info or {}
    for u in upcoming:
        t = fc_types.get(u["code"])
        if t:
            u["forecast_type"] = t
            u["forecast_source"] = "官方预告"
            info = fc_info.get(u["code"])
            if info:
                u["forecast_info"] = {
                    "date": info.get("notice_date") or "",
                    "content": info.get("content") or "",
                    "reason": info.get("reason") or "",
                    "add_low": info.get("add_low"),
                    "add_high": info.get("add_high"),
                }
        elif inst_map.get(u["code"]):
            u["forecast_type"] = inst_map[u["code"]]
            u["forecast_source"] = "机构预测"

    daily: dict[str, int] = {}
    for u in upcoming:
        daily[u["date"]] = daily.get(u["date"], 0) + 1
    daily_pub: dict[str, int] = {}
    for p in published:
        daily_pub[p["date"]] = daily_pub.get(p["date"], 0) + 1

    week_later = (today + _dt.timedelta(days=7)).isoformat()
    return {
        "generated_at": _dt.datetime.now().isoformat(),
        "date": _trade_date(_dt.datetime.combine(today, _dt.time())).isoformat(),
        "strategy": "calendar",
        "strategy_label": "披露日历",
        "period": period,
        "period_label": period_label,
        "total": len(upcoming) + len(published),
        "upcoming_count": len(upcoming),
        "published_count": len(published),
        "today_count": daily.get(today_iso, 0),
        "next7_count": sum(n for d, n in daily.items() if today_iso <= d <= week_later),
        "overdue_count": sum(n for d, n in daily.items() if d < today_iso),
        # 预告来源区分（仅 upcoming；官方=东财业绩预告，机构=AI 榜机构预测/媒体观点）
        "official_fc_count": sum(1 for u in upcoming if u.get("forecast_source") == "官方预告"),
        "inst_fc_count": sum(1 for u in upcoming if u.get("forecast_source") == "机构预测"),
        # 按日聚合（仅未披露者的预约日；published 为当日实际披露家数）
        "daily": [{"date": d, "count": daily[d], "published": daily_pub.get(d, 0)}
                  for d in sorted(daily)],
        "upcoming": upcoming,       # 预约日升序（最近待披露在前）
        "published": published,     # 实际披露日降序（最新公布在前）
    }


async def _generate_calendar() -> dict:
    """披露日历：东财预约披露时间表 + 业绩预告富信息（官方优先，机构预测叠加）→ 按时间排列的披露清单。

    纯规则抓取、不走 AI（约 12 页请求，秒级），无缓存时 GET 可现场生成；
    机构预测标注读当日预增/预亏 AI 榜缓存（非官方来源标的）。
    """
    from quantforge.analysis import jegap
    if _RUNNING.get("calendar"):
        cached = _load_cache("calendar")
        if cached:
            return cached
    _RUNNING["calendar"] = True
    try:
        period = jegap.current_report_period()
        period_label = jegap._period_label(period)
        cal, fc_info = await asyncio.gather(
            asyncio.to_thread(jegap.fetch_disclosure_calendar, period),
            asyncio.to_thread(jegap.fetch_forecast_info_map, period),
        )
        fc_types = {c: v["type"] for c, v in fc_info.items()}
        payload = _build_calendar_payload(period, period_label, cal, fc_types,
                                          _inst_forecast_map(), fc_info)
        _save_cache("calendar", payload)
        logger.info(
            f"quarterly[calendar]: {period_label} 共{payload['total']}家 "
            f"已披露{payload['published_count']} 待披露{payload['upcoming_count']} "
            f"(今日{payload['today_count']} 未来7天{payload['next7_count']} 逾期{payload['overdue_count']})"
        )
        return payload
    finally:
        _RUNNING["calendar"] = False


# ── 定时生成 ─────────────────────────────────────────────────────────────────
# 每日 22:00（晚10点，用户要求）重算三榜：净利润断层取当日最新行情/业绩判定，季报预增/季报预亏
# 重新搜集多源线索 + AI 分析；同时落每日线索日志（当日新增推荐）。启动时补跑当天缺失缓存。
# 默认开，QF_NO_QUARTERLY=1 关。
_SCHED_HM = (22, 0)


def _seconds_until(hour: int, minute: int) -> float:
    now = _dt.datetime.now()
    nxt = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if nxt <= now:
        nxt += _dt.timedelta(days=1)
    return (nxt - now).total_seconds()


async def quarterly_scheduler() -> None:
    """季报预增 / 季报预亏 / 净利润断层 / 披露日历 每日定时生成；启动补跑当天缺失的缓存。"""
    await asyncio.sleep(60)  # 让启动其它预热先跑(尤其市场 K 线预热)
    try:
        # 先 AI 榜后日历：日历的「机构预测」标注读当日预增/预亏榜缓存，须在其后生成
        if not _load_cache("preincrease"):
            await _generate_preincrease()
        if not _load_cache("preloss"):
            await _generate_preloss()
        if not _load_cache("jegap"):
            await _generate_jegap()
        if not _load_cache("calendar"):
            await _generate_calendar()      # 无 AI、秒级，最后跑给「提前埋伏」用
    except Exception as e:
        logger.warning(f"quarterly startup backfill failed: {e}")

    while True:
        try:
            await asyncio.sleep(max(60, _seconds_until(*_SCHED_HM)))
            await _generate_preincrease()
            await _generate_preloss()
            await _generate_jegap()
            await _generate_calendar()      # 日历最后：机构预测标注依赖当日 AI 榜
            logger.info("quarterly: 披露日历/季报预增/季报预亏/净利润断层 定时重算完成")
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.warning(f"quarterly scheduler loop error: {e}")
            await asyncio.sleep(300)


# ── API endpoints ──────────────────────────────────────────────────────────────

@router.get("/calendar")
async def get_calendar():
    """当季财报披露日历：未来预约披露 + 已披露，按时间排列（提前埋伏用）。

    无 AI、秒级生成，无缓存时现场拉取不返回 pending。
    """
    cached = _load_cache("calendar")
    if cached:
        cached["from_cache"] = True
        return cached
    return await _generate_calendar()


@router.post("/calendar/refresh")
async def refresh_calendar(background_tasks: BackgroundTasks, force: bool = False):
    """后台强制重算披露日历（预约日随时可能变更，可随时刷新）。"""
    if _RUNNING.get("calendar"):
        return {"status": "already_running", "message": "披露日历正在生成中"}
    if not force and _load_cache("calendar"):
        return {"status": "fresh", "message": "今日披露日历已是最新"}
    background_tasks.add_task(_generate_calendar)
    return {"status": "started", "message": "披露日历已在后台刷新，约 10 秒后刷新查看"}


@router.get("/notice/{code}")
async def forecast_notice(code: str, date: str = ""):
    """业绩预告公告原文链接（披露日历点开看文章用，按需查询）。

    东财公告接口按个股取公告列表，标题含「业绩预告」优先、其次预增/预亏等，
    再优先命中公告日=预告披露日（date=YYYYMMDD，其次 45 天内最近）的那条，
    返回东财公告详情页链接；结果（仅命中项）缓存 24h。
    查无匹配则兜底东财 F10「业绩预告」页（该页必有，不缓存以便重试）。
    """
    import re

    import requests
    from quantforge.data.storage import db_cache as _db

    code = (code or "").strip()
    if not re.fullmatch(r"\d{6}", code):
        return {"code": code, "matched": False, "url": "", "title": "", "error": "bad code"}
    date = re.sub(r"\D", "", date or "")[:8]
    key = f"quarterly:notice:{code}:{date}"
    cached = _db.get(key, ttl_seconds=86400)
    if cached:
        return cached

    pfx = "BJ" if code[0] in "489" else ("SH" if code[0] == "6" else "SZ")
    fallback = {
        "code": code, "date": date, "matched": False, "source": "f10",
        "title": "业绩预告（F10）",
        "url": f"https://emweb.securities.eastmoney.com/pc_hsf10/pages/index.html"
               f"?type=web&code={pfx}{code}#/yjyg",
    }
    try:
        r = await asyncio.to_thread(
            requests.get,
            "https://np-anotice-stock.eastmoney.com/api/security/ann",
            params={"sr": -1, "page_size": 100, "page_index": 1,
                    "ann_type": "A", "stock_list": code},
            headers={"User-Agent": "Mozilla/5.0",
                     "Referer": "https://data.eastmoney.com/"},
            timeout=10,
        )
        rows = ((r.json() or {}).get("data") or {}).get("list") or []
    except Exception as e:
        logger.warning(f"quarterly notice {code} fetch failed: {e}")
        rows = []

    def _iso(x: dict) -> str:
        return (x.get("notice_date") or "")[:10]

    target = f"{date[:4]}-{date[4:6]}-{date[6:8]}" if len(date) == 8 else ""
    best = None
    for kws in (("业绩预告",),
                ("业绩预增", "业绩预减", "业绩预亏", "业绩预盈", "扭亏", "预盈")):
        cands = [x for x in rows if any(k in (x.get("title") or "") for k in kws)]
        if not cands:
            continue
        if target:
            exact = [x for x in cands if _iso(x) == target]
            if exact:
                best = exact[0]
                break
            def _dist(x: dict) -> int:
                try:
                    return abs((_dt.date.fromisoformat(_iso(x))
                                - _dt.date.fromisoformat(target)).days)
                except Exception:
                    return 9999
            near = sorted(cands, key=_dist)
            if _dist(near[0]) <= 45:
                best = near[0]
                break
        best = cands[0]      # 无目标日：取最新一条
        break

    if best and (best.get("art_code") or "").strip():
        art = best["art_code"].strip()
        out = {
            "code": code, "date": _iso(best), "matched": True, "source": "eastmoney",
            "title": (best.get("title") or "").strip(),
            "url": f"https://data.eastmoney.com/notices/detail/{code}/{art}.html",
        }
        try:
            _db.set(key, out, ttl_seconds=86400, category="quarterly_notice")
        except Exception:
            pass
        return out
    return fallback


@router.get("/preincrease")
async def get_preincrease():
    """季报预增推荐（缓存优先；无缓存则后台启动 AI 分析并返回生成中占位）。"""
    cached = _load_cache("preincrease")
    if cached:
        cached["from_cache"] = True
        return cached
    # AI 分析较慢（可达数分钟），不阻塞首个请求：后台生成，返回 pending 占位。
    if not _RUNNING.get("preincrease"):
        asyncio.create_task(_generate_preincrease())
    return {
        "strategy": "preincrease", "strategy_label": "季报预增",
        "pending": True, "picks": [], "count": 0,
        "summary": "正在从机构荐股/研报/公众号/韭研公社搜集预增线索并 AI 分析，约 1-2 分钟后刷新查看…",
    }


@router.post("/preincrease/refresh")
async def refresh_preincrease(background_tasks: BackgroundTasks, force: bool = False):
    if _RUNNING.get("preincrease"):
        return {"status": "already_running", "message": "季报预增榜正在生成中"}
    if not force and _load_cache("preincrease"):
        return {"status": "fresh", "message": "今日季报预增榜已是最新"}
    background_tasks.add_task(_generate_preincrease)
    return {"status": "started", "message": "季报预增分析已在后台启动，约 1-2 分钟后刷新查看"}


@router.get("/preloss")
async def get_preloss():
    """季报预亏推荐（缓存优先；无缓存则后台启动 AI 分析并返回生成中占位）。"""
    cached = _load_cache("preloss")
    if cached:
        cached["from_cache"] = True
        return cached
    # AI 分析较慢（可达数分钟），不阻塞首个请求：后台生成，返回 pending 占位。
    if not _RUNNING.get("preloss"):
        asyncio.create_task(_generate_preloss())
    return {
        "strategy": "preloss", "strategy_label": "季报预亏",
        "pending": True, "picks": [], "count": 0,
        "summary": "正在从机构荐股/研报/公众号/韭研公社搜集预亏/不及预期线索并 AI 分析，约 1-2 分钟后刷新查看…",
    }


@router.post("/preloss/refresh")
async def refresh_preloss(background_tasks: BackgroundTasks, force: bool = False):
    if _RUNNING.get("preloss"):
        return {"status": "already_running", "message": "季报预亏榜正在生成中"}
    if not force and _load_cache("preloss"):
        return {"status": "fresh", "message": "今日季报预亏榜已是最新"}
    background_tasks.add_task(_generate_preloss)
    return {"status": "started", "message": "季报预亏分析已在后台启动，约 1-2 分钟后刷新查看"}


async def _refresh_jegap_prices(payload: dict) -> None:
    """命中缓存返回前，用实时报价刷新每只 pick 的「当日股价/涨跌」。

    净利润断层 22:00 生成落库，次日盘中再看待显示最新价。复用 ai_picks 的批量报价
    (Tencent/iFinD，非东财，规避被劫持)；超时/失败静默回落到缓存里的价，不阻塞页面。
    """
    picks = payload.get("picks") or []
    codes = [(p.get("code") or "").strip() for p in picks if p.get("code")]
    if not codes:
        return
    try:
        from quantforge.api.routes.ai_picks import _enrich_candidates
        await asyncio.wait_for(_enrich_candidates(picks), timeout=8)
    except asyncio.TimeoutError:
        logger.debug("quarterly[jegap]: 当日价刷新超时，沿用缓存价")
    except Exception as e:
        logger.debug(f"quarterly[jegap]: 当日价刷新失败，沿用缓存价: {e}")


@router.get("/jegap")
async def get_jegap():
    """今日净利润断层榜（缓存优先，缺则现场生成）。"""
    cached = _load_cache("jegap")
    if cached:
        await _refresh_jegap_prices(cached)   # 刷新当日股价
        cached["from_cache"] = True
        return cached
    return await _generate_jegap()


@router.post("/jegap/refresh")
async def refresh_jegap(background_tasks: BackgroundTasks, force: bool = False):
    """后台强制重算今日净利润断层榜。"""
    if _RUNNING.get("jegap"):
        return {"status": "already_running", "message": "净利润断层分析正在进行中"}
    if not force and _load_cache("jegap"):
        return {"status": "fresh", "message": "今日净利润断层榜已是最新"}
    background_tasks.add_task(_generate_jegap)
    return {"status": "started", "message": "净利润断层分析已在后台启动，约30秒后刷新查看"}


@router.get("/clue-log")
async def get_clue_log(strategy: str = "", days: int = 30):
    """每日线索日志：每天新增推荐了哪些股票（按策略，倒序）。

    strategy 为空返回三策略；否则只返回该策略（jegap / preincrease / preloss）。
    """
    log = _load_clue_log()
    def _trim(entries):
        return [e for e in entries if e.get("new")][:days]
    if strategy in ("jegap", "preincrease", "preloss"):
        return {"strategy": strategy, "entries": _trim(log.get(strategy, []))}
    return {
        "jegap": _trim(log.get("jegap", [])),
        "preincrease": _trim(log.get("preincrease", [])),
        "preloss": _trim(log.get("preloss", [])),
    }


@router.get("/jegap/status")
async def jegap_status():
    """运行状态 + K 线缓存覆盖度（断层判定依赖本地日 K 缓存）。"""
    cached = _load_cache("jegap")
    try:
        from quantforge.data.storage import db_cache as _db
        kline_codes = await asyncio.to_thread(_db.kline_code_count, "day", 40)
        market_codes = await asyncio.to_thread(_db.quote_count)
    except Exception:
        kline_codes = market_codes = 0
    return {
        "running": bool(_RUNNING.get("jegap")),
        "has_today": cached is not None,
        "generated_at": cached.get("generated_at") if cached else None,
        "pick_count": len(cached.get("picks", [])) if cached else 0,
        "kline_cached_codes": kline_codes,
        "market_codes": market_codes,
    }
