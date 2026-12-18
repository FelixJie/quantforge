"""趋势预测三维度评分:技术面 / 情绪面 / 信息面。

在 ``trend_engine`` 纯技术预测之上,叠加情绪面(市场宽度/涨停梯队/财联社情绪/
板块拥挤度)与信息面(财联社电报/个股新闻/研报/涨价信号/外部搜索)的量化证据,
合成最终方向与分维度理由,供前端做"曲线 + 原因"展示。

设计原则:
- **DB/缓存信号优先,网络兜底,失败静默降级**--任一维度取数失败不阻断预测,
  该维度回退中性 50 + "数据暂不可用"理由。
- **轻量模式(light=True)**:只用共享信号(breadth/limit/sentiment/crowding/surge),
  一次取数覆盖全部标的,用于 forecast 批量构建(快,~1-2s 冷启)。
- **完整模式(light=False)**:加每标的网络信号(cls_search/stock_news/web_search/reports),
  用于详情端点按需 + 缓存(全,带具体标题)。
- **score 归一 0-100,50 为中性**;reasons 是给前端展示的具体证据短句。
- **技术面主导**(0.5),情绪(0.3)/信息(0.2)为辅--价格行为最客观,情绪/信息是语境。

对外主入口 ``build_full_forecast``(async):调 predict_trend + 取共享信号 + 算三维度
+ 合成最终方向 + AI 三维度研判,返回带 ``dimensions_3`` 的完整 forecast。
"""

from __future__ import annotations

import asyncio
import logging

from quantforge.analysis.trend_engine import predict_trend, ai_narrative

logger = logging.getLogger("quantforge.analysis.trend_dimensions")

# ── 权重与阈值 ────────────────────────────────────────────────────────────────
_W_TECH, _W_SENT, _W_INFO = 0.5, 0.3, 0.2
_SHARED_TTL = 120.0          # 共享信号进程内缓存(秒)
_SHARED_TIMEOUT = 8.0        # 单个共享源超时(秒)--防网络源 hang 拖垮全局 gather
_DIR_UP, _DIR_DOWN, _DIR_FLAT = "up", "down", "flat"
# 最终方向判定带宽(比技术 vote 更宽,避免情绪噪声频繁翻向)
# 58/42:弱方向 -> flat(回测:final 中性区命中率偏低,收紧后低质预测转震荡
# 退出 hit/miss 统计,剩余方向预测更纯,趋近高置信段 73.9% 命中率)。
_FINAL_UP_BAND, _FINAL_DOWN_BAND = 58.0, 42.0

# 进程内共享信号缓存(单 worker 内所有标的共用一次取数)
_SHARED: dict = {"ts": 0.0, "data": None}


# ── 小工具 ───────────────────────────────────────────────────────────────────
def _clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    if v is None:
        return 50.0
    return max(lo, min(hi, float(v)))


async def _safe(coro, default=None, name: str = "", timeout: float | None = None):
    """await 容错:失败/超时返回 default,不抛。

    timeout 默认用 _SHARED_TIMEOUT(共享源);详情的网络源可传更长 timeout。
    注:对 to_thread 的同步调用,超时后线程仍在后台跑(结果丢弃),但 await 立即返回。
    """
    to = timeout if timeout is not None else _SHARED_TIMEOUT
    try:
        return await asyncio.wait_for(coro, timeout=to)
    except asyncio.TimeoutError:
        logger.debug(f"trend_dim[{name}] 超时(>{to}s)降级")
        return default
    except Exception as exc:
        logger.debug(f"trend_dim[{name}] 取数失败降级: {exc}")
        return default


def _dir_from_score(score: float) -> str:
    if score >= _FINAL_UP_BAND:
        return _DIR_UP
    if score <= _FINAL_DOWN_BAND:
        return _DIR_DOWN
    return _DIR_FLAT


def _sent_label(score: float) -> str:
    if score >= 65:
        return "偏多"
    if score >= 55:
        return "温和偏多"
    if score <= 35:
        return "偏空"
    if score <= 45:
        return "温和偏空"
    return "中性"


# ── 共享信号(一次取数,覆盖全部标的) ─────────────────────────────────────────
async def _shared_signals() -> dict:
    """全市场共享信号:宽度/涨停/财联社情绪/成交额/拥挤度/涨价信号。

    缓存 120s。所有维度函数只读这份快照,不重复触网。任一源失败该键为 None,
    调用方按 None 降级。
    """
    now = asyncio.get_event_loop().time()
    if _SHARED["data"] and now - _SHARED["ts"] < _SHARED_TTL:
        return _SHARED["data"]

    # 懒导入避免 analysis -> api.routes 循环依赖。显式传参绕开 FastAPI Query 默认。
    from quantforge.api.routes.market import (
        get_market_breadth, get_limit_pool, get_market_turnover,
    )
    from quantforge.api.routes.news import get_market_sentiment
    from quantforge.api.routes.sector import get_crowding, _CROWD_LOOKBACK
    from quantforge.api.routes.price_surge import get_signals

    breadth, limit_pool, msent, turn, cr_ind, cr_con, signals = await asyncio.gather(
        _safe(get_market_breadth(), None, "breadth"),
        _safe(get_limit_pool(), None, "limit_pool"),
        _safe(get_market_sentiment(), None, "msent"),
        _safe(get_market_turnover(), None, "turnover"),
        _safe(get_crowding(kind="industry", lookback=_CROWD_LOOKBACK), None, "cr_ind"),
        _safe(get_crowding(kind="concept", lookback=_CROWD_LOOKBACK), None, "cr_con"),
        _safe(get_signals(force=False), None, "signals"),
    )
    data = {
        "breadth": breadth,
        "limit_pool": limit_pool,
        "sentiment": msent,
        "turnover": turn,
        "crowding_industry": cr_ind,
        "crowding_concept": cr_con,
        "signals": signals,
    }
    _SHARED["data"] = data
    _SHARED["ts"] = now
    return data


def _reset_shared_cache() -> None:
    """测试/强制刷新用:清共享信号缓存。"""
    _SHARED["data"] = None
    _SHARED["ts"] = 0.0


# ── 技术面(纯函数,从 forecast 提取) ─────────────────────────────────────────
def _technical_dim(fc: dict) -> dict:
    """技术面评分:复用 momentum score(0-100,50 中点)+ key_signals 作为理由。

    技术面是 forecast 本身的核心输出,这里只做归一与理由整理,不重算指标。
    """
    score = _clamp(fc.get("score"))
    state = fc.get("state")
    vote = fc.get("vote") or 0.0
    rsi = fc.get("rsi")
    reasons: list[str] = []

    state_cn = {"buy": "动能买入", "sell": "动能卖出",
                "reduce": "动能减持", "hold": "动能持有"}.get(state or "", "")
    if state_cn:
        reasons.append(state_cn)
    # vote 方向(加权投票值,-1..1)
    if vote > 0.15:
        reasons.append(f"多信号投票偏多({vote:+.2f})")
    elif vote < -0.15:
        reasons.append(f"多信号投票偏空({vote:+.2f})")
    if rsi is not None:
        if rsi >= 72:
            reasons.append(f"RSI 超买({rsi:.0f})")
        elif rsi <= 28:
            reasons.append(f"RSI 超卖({rsi:.0f})")
    # 追加 engine 已提炼的 key_signals(均线排列/主力意图/相对强弱等)
    for s in (fc.get("key_signals") or [])[:6]:
        if s and s not in reasons:
            reasons.append(s)

    return {
        "score": round(score, 1),
        "label": _sent_label(score),
        "reasons": reasons[:8],
        "signals": {
            "state": state, "vote": vote, "rsi": rsi,
            "momentum_direction": fc.get("momentum_direction"),
        },
    }


# ── 情绪面 ───────────────────────────────────────────────────────────────────
def _index_sentiment(shared: dict) -> tuple[float, list[str]]:
    """大盘指数情绪:宽度(涨跌家数)+ 涨停梯队 + 财联社情绪分。

    指数本身即市场,故全用全市场共享信号。
    """
    reasons: list[str] = []
    terms: list[tuple[float, float]] = []  # (score, weight)

    br = shared.get("breadth")
    if br:
        up = br.get("up_count") or 0
        down = br.get("down_count") or 0
        total = max(br.get("total") or (up + down), 1)
        net = (up - down) / total
        term = _clamp(50 + net * 60)
        terms.append((term, 0.4))
        ad = br.get("advance_decline_ratio")
        ad_txt = f"{ad:.2f}" if isinstance(ad, (int, float)) else "—"
        reasons.append(f"全市场涨{up}/跌{down}(涨跌比{ad_txt})")
    else:
        terms.append((50, 0.4))
        reasons.append("宽度数据暂不可用")

    lp = shared.get("limit_pool")
    if lp:
        zt = lp.get("zt_count") or 0
        zb = lp.get("zb_count") or 0
        seal = lp.get("seal_rate")
        term = _clamp(50 + zt * 0.8 - zb * 1.2)
        terms.append((term, 0.25))
        seal_txt = f",封板率{seal:.0f}%" if isinstance(seal, (int, float)) else ""
        reasons.append(f"涨停{zt}/炸板{zb}{seal_txt}")
    else:
        terms.append((50, 0.25))
        reasons.append("涨停池数据暂不可用")

    ms = shared.get("sentiment") or {}
    ms_score = ms.get("score") if isinstance(ms, dict) else None
    if ms_score is not None:
        term = _clamp(50 + float(ms_score) * 0.5)
        terms.append((term, 0.35))
        reasons.append(f"财联社情绪分{ms_score}({ms.get('label') or '—'})")
    else:
        terms.append((50, 0.35))
        reasons.append("财联社情绪暂不可用")

    score = sum(v * w for v, w in terms) / max(sum(w for _, w in terms), 1e-6)
    return _clamp(score), reasons


def _sector_sentiment(fc: dict, shared: dict) -> tuple[float, list[str]]:
    """板块情绪:自身涨跌幅 + 拥挤度 + 市场情绪语境。"""
    reasons: list[str] = []
    terms: list[tuple[float, float]] = []

    chg = fc.get("change_pct")
    if chg is None:
        # 板块 forecast 无 change_pct 时,从 levels/最近收盘推不出当日涨跌,用 50
        terms.append((50, 0.45))
    else:
        terms.append((_clamp(50 + float(chg) * 10), 0.45))
        reasons.append(f"板块今日{float(chg):+.2f}%")

    # 拥挤度:在对应 kind 的 boards 里按名找
    name = fc.get("name") or ""
    kind = fc.get("kind") or "concept"
    cr_key = "crowding_concept" if kind == "concept" else "crowding_industry"
    cr = shared.get(cr_key) or {}
    boards = cr.get("boards") if isinstance(cr, dict) else None
    board = next((b for b in (boards or []) if b.get("name") == name), None) \
        if boards else None
    if board:
        crowd = board.get("crowding")
        sig = board.get("signal") or "normal"
        term = _clamp(crowd) if crowd is not None else 50
        # 过热/退潮信号扣分(拥挤度高但 signal=risk 说明泡沫风险)
        if sig == "risk":
            term = _clamp(term - 15)
        elif sig == "fade":
            term = _clamp(term - 8)
        terms.append((term, 0.3))
        reasons.append(f"拥挤度{crowd:.0f}({sig})" if crowd is not None else f"拥挤度信号{sig}")
    else:
        terms.append((50, 0.3))
        reasons.append("拥挤度数据暂不可用")

    ms = shared.get("sentiment") or {}
    ms_score = ms.get("score") if isinstance(ms, dict) else None
    if ms_score is not None:
        terms.append((_clamp(50 + float(ms_score) * 0.4), 0.25))
        reasons.append(f"市场情绪{ms.get('label') or '—'}")
    else:
        terms.append((50, 0.25))

    score = sum(v * w for v, w in terms) / max(sum(w for _, w in terms), 1e-6)
    return _clamp(score), reasons


def _stock_sentiment(fc: dict, shared: dict, *, light: bool) -> tuple[float, list[str]]:
    """个股情绪:自身涨跌幅 + 是否涨停 + 市场情绪;完整模式叠加个股新闻情绪。"""
    reasons: list[str] = []
    terms: list[tuple[float, float]] = []

    chg = fc.get("change_pct")
    if chg is None:
        terms.append((50, 0.5))
    else:
        terms.append((_clamp(50 + float(chg) * 10), 0.5))
        reasons.append(f"今日{float(chg):+.2f}%")

    # 是否在涨停梯队
    code = (fc.get("code") or "").upper()
    lp = shared.get("limit_pool") or {}
    ladder_hit = None
    for ld in (lp.get("ladders") or []):
        for s in (ld.get("stocks") or []):
            sc = s.get("code") if isinstance(s, dict) else str(s)
            if sc and sc.upper() == code:
                ladder_hit = ld
                break
        if ladder_hit:
            break
    if ladder_hit:
        terms.append((85, 0.2))
        reasons.append(f"涨停{ladder_hit.get('height', 1)}板")
    else:
        terms.append((50, 0.2))

    ms = shared.get("sentiment") or {}
    ms_score = ms.get("score") if isinstance(ms, dict) else None
    if ms_score is not None:
        terms.append((_clamp(50 + float(ms_score) * 0.4), 0.3))
        reasons.append(f"市场情绪{ms.get('label') or '—'}")
    else:
        terms.append((50, 0.3))

    score = sum(v * w for v, w in terms) / max(sum(w for _, w in terms), 1e-6)
    return _clamp(score), reasons


async def _compute_sentiment(fc: dict, shared: dict, *, light: bool) -> dict:
    kind = fc.get("kind")
    if kind == "index":
        score, reasons = _index_sentiment(shared)
    elif kind == "sector":
        score, reasons = _sector_sentiment(fc, shared)
    else:
        score, reasons = _stock_sentiment(fc, shared, light=light)
        # 完整模式:叠加个股新闻情绪
        if not light:
            code = (fc.get("code") or "").upper()
            from quantforge.api.routes.news import get_stock_news
            sn = await _safe(get_stock_news(code, count=15), None, "stock_news",
                             timeout=15.0)
            if sn and isinstance(sn, dict):
                snt = sn.get("sentiment") or {}
                s_score = snt.get("score")
                items_n = sn.get("total") or 0
                if s_score is not None and items_n:
                    news_term = _clamp(50 + float(s_score) * 0.5)
                    score = _clamp(score * 0.6 + news_term * 0.4)
                    reasons.append(f"{items_n}条个股新闻情绪{snt.get('label') or '—'}({s_score})")
    return {
        "score": round(score, 1),
        "label": _sent_label(score),
        "reasons": reasons[:8],
    }


# ── 信息面 ───────────────────────────────────────────────────────────────────
def _match_signals(fc: dict, shared: dict) -> list[str]:
    """在涨价信号里找命中本标的的主题(轻量,纯共享数据)。"""
    kind = fc.get("kind")
    name = fc.get("name") or ""
    code = (fc.get("code") or "").upper()
    sigs = (shared.get("signals") or {}).get("signals") or []
    hits: list[str] = []
    for sg in sigs:
        theme = sg.get("theme") or sg.get("title") or ""
        if kind == "stock":
            for s in (sg.get("stocks") or []):
                # stocks 元素可能是 {code,name} dict 或纯代码字符串,兼容两者
                sc = s.get("code") if isinstance(s, dict) else str(s)
                if sc and sc.upper() == code:
                    hits.append(theme)
                    break
        elif kind == "sector" and name and theme and (
            name in theme or theme in name):
            hits.append(theme)
        elif kind == "index":
            # 指数看涨价主题活跃度(数量多=信息环境活跃)
            pass
    return hits


def _info_light(fc: dict, shared: dict) -> tuple[float, list[str]]:
    """轻量信息面:涨价主题命中 + 热点主题命中(纯共享,无网络)。"""
    reasons: list[str] = []
    score = 50.0
    hits = _match_signals(fc, shared)
    if hits:
        score += min(20, 5 * len(hits))
        reasons.append(f"入选涨价主题:{'、'.join(hits[:3])}")
    # 热点主题命中(板块名在财联社热点里)
    name = fc.get("name") or ""
    ms = shared.get("sentiment") or {}
    hot = ms.get("hot_themes") or []
    hot_hit = [h for h in hot if name and (name in h or h in name)]
    if hot_hit:
        score += 8
        reasons.append(f"属当前热点:{hot_hit[0]}")
    # 指数:涨价主题总数作为信息活跃度
    if fc.get("kind") == "index":
        n_sigs = len((shared.get("signals") or {}).get("signals") or [])
        if n_sigs >= 8:
            score += 8
            reasons.append(f"涨价主线活跃({n_sigs}条)")
        elif n_sigs:
            reasons.append(f"涨价主线{n_sigs}条")
    if not reasons:
        reasons.append("暂无显著信息催化")
    return _clamp(score), reasons


async def _info_full(fc: dict, shared: dict) -> tuple[float, list[str], dict]:
    """完整信息面:轻量命中 + 财联社电报 + 个股新闻/研报 + 外部搜索。

    返回 (score, reasons, evidence) --evidence 带具体标题/链接供前端展示。
    """
    score, reasons = _info_light(fc, shared)
    evidence: dict = {"cls": [], "news": [], "web": [], "reports": 0}
    kind = fc.get("kind")
    name = fc.get("name") or ""
    code = (fc.get("code") or "").upper()
    keyword = name or code

    # 财联社电报历史搜索(已带 sentiment + 关联个股)
    from quantforge.api.routes.news import _search_cls_telegraph
    cls_items = await _safe(asyncio.to_thread(_search_cls_telegraph, keyword, 0, 20),
                            [], "cls_search", timeout=15.0)
    if cls_items:
        evidence["cls"] = [{"title": it.get("title"), "sentiment": it.get("sentiment"),
                            "time": it.get("time"), "url": it.get("url")}
                           for it in cls_items[:6] if it.get("title")]
        pos = sum(1 for it in cls_items if it.get("sentiment") == "positive")
        neg = sum(1 for it in cls_items if it.get("sentiment") == "negative")
        net = pos - neg
        score = _clamp(score + min(15, net * 2))
        reasons.append(f"财联社{len(cls_items)}条(多{pos}/空{neg})")
        if pos > neg and pos:
            reasons.append(f"利好居多:{cls_items[0].get('title','')[:24]}")

    # 个股新闻情绪
    if kind == "stock":
        from quantforge.api.routes.news import get_stock_news
        sn = await _safe(get_stock_news(code, count=15), None, "stock_news_full",
                         timeout=15.0)
        if sn and isinstance(sn, dict):
            items = sn.get("items") or []
            evidence["news"] = [{"title": it.get("title"), "sentiment": it.get("sentiment"),
                                 "date": it.get("date"), "url": it.get("url")}
                                for it in items[:6] if it.get("title")]
            snt = sn.get("sentiment") or {}
            s_score = snt.get("score")
            if s_score is not None:
                score = _clamp(score + min(12, float(s_score) * 0.3))
                reasons.append(f"个股新闻情绪{snt.get('label') or '—'}({s_score})")

    # 外部搜索(必应 SERP,5min 缓存,失败静默降级)
    try:
        from quantforge.data.feed.web_search import search as web_search, WebSearchError
        query = f"{keyword} 利好 利空 最新消息"
        web_items = await _safe(asyncio.to_thread(web_search, query, 6, 10),
                                [], "web_search", timeout=15.0)
        if web_items:
            evidence["web"] = [{"title": it.get("title"), "url": it.get("url"),
                                "snippet": (it.get("snippet") or "")[:80],
                                "site": it.get("site"), "date": it.get("date")}
                               for it in web_items[:5] if it.get("title")]
            # 启发式:snippet 含"利好/增长/超预期"加,"利空/下滑/亏损"减
            pos_kw = ("利好", "增长", "超预期", "突破", "大单", "中标", "回购")
            neg_kw = ("利空", "下滑", "亏损", "减持", "违规", "警示", "退市")
            wp = sum(1 for it in web_items if any(k in (it.get("snippet") or "")
                                                  for k in pos_kw))
            wn = sum(1 for it in web_items if any(k in (it.get("snippet") or "")
                                                  for k in neg_kw))
            if wp or wn:
                score = _clamp(score + min(10, (wp - wn) * 3))
                reasons.append(f"外部搜索{len(web_items)}条(偏多词{wp}/偏空词{wn})")
    except Exception as exc:
        logger.debug(f"trend_dim web_search 降级: {exc}")

    # 个股研报覆盖度
    if kind == "stock":
        try:
            from quantforge.api.routes.research import get_reports
            rp = await _safe(get_reports(code, max_pages=3, page_size=50), None,
                             "reports", timeout=15.0)
            if rp and isinstance(rp, dict):
                n = rp.get("count") or 0
                evidence["reports"] = n
                if n >= 10:
                    score = _clamp(score + 8)
                    reasons.append(f"研报覆盖{n}篇(机构关注)")
                elif n >= 3:
                    score = _clamp(score + 4)
                    reasons.append(f"研报覆盖{n}篇")
        except Exception as exc:
            logger.debug(f"trend_dim reports 降级: {exc}")

    return _clamp(score), reasons, evidence


async def _compute_info(fc: dict, shared: dict, *, light: bool) -> dict:
    if light:
        score, reasons = _info_light(fc, shared)
        return {"score": round(score, 1), "label": _sent_label(score),
                "reasons": reasons[:8], "evidence": None}
    score, reasons, evidence = await _info_full(fc, shared)
    return {"score": round(score, 1), "label": _sent_label(score),
            "reasons": reasons[:10], "evidence": evidence}


# ── 合成最终方向 ─────────────────────────────────────────────────────────────
def _synthesize(tech: dict, sent: dict, info: dict, fc: dict) -> dict:
    """三维度加权合成最终方向 + 置信度 + 一致性。

    方向用 final_score 带宽判定(比技术 vote 宽,抗情绪噪声);置信度由技术置信度
    基底 + 三维度一致性调节;一致性 = 三维度方向同向程度(0-1)。
    """
    ts, ss, is_ = tech["score"], sent["score"], info["score"]
    final = ts * _W_TECH + ss * _W_SENT + is_ * _W_INFO

    # 三维度方向(用原始子分,不受下方分歧拉回影响)
    td = _dir_from_score(ts)
    sd = _dir_from_score(ss)
    id_ = _dir_from_score(is_)
    votes = [td, sd, id_]
    # 一致性:同向占比(忽略 flat)
    non_flat = [v for v in votes if v != _DIR_FLAT]
    if non_flat:
        up_n = non_flat.count(_DIR_UP)
        dn_n = non_flat.count(_DIR_DOWN)
        agree = max(up_n, dn_n) / len(non_flat)
    else:
        agree = 0.5
    # 三维全同向 -> 1.0;两同一反 -> 0.67;一非flat -> 1.0(自身)
    agreement = round(agree, 2)

    # 三维分歧 -> 倾向 flat:把 final 拉向 50,降低分歧方向的结算噪音
    divergent = agreement <= 0.5 and len(non_flat) >= 2
    if divergent:
        final = final * 0.7 + 50.0 * 0.3
    direction = _dir_from_score(final)

    # 置信度:技术置信度基底 + 一致性加分 + |final-50| 强度
    base = (fc.get("confidence") or 50) * 0.6 + (40 + abs(final - 50) * 0.9) * 0.4
    if agreement >= 0.99 and len(non_flat) >= 2:
        base += 8  # 多维共振
    elif divergent:
        base -= 8  # 维度分歧,降置信
    confidence = int(_clamp(base, 20, 95))

    return {
        "score": round(final, 1),
        "direction": direction,
        "confidence": confidence,
        "agreement": agreement,
        "dim_directions": {"technical": td, "sentiment": sd, "info": id_},
    }


# ── AI 三维度研判 ────────────────────────────────────────────────────────────
async def ai_narrative_3d(fc: dict, timeout: float = 25.0) -> str:
    """三维度综合研判文字(GLM-5.2,小预算关思考,降级容错)。

    把三维度分数 + 理由 + 最终方向喂给 AI,产出一段覆盖技术/情绪/信息面的研判。
    失败回退模板。
    """
    dims = fc.get("dimensions_3") or {}
    tech = dims.get("technical") or {}
    sent = dims.get("sentiment") or {}
    info = dims.get("info") or {}
    final = fc.get("final_score")
    dir_cn = {"up": "偏多", "down": "偏空", "flat": "震荡"}.get(
        fc.get("final_direction") or fc.get("direction"), "震荡")
    tmpl = (
        f"{fc.get('name') or fc.get('code')} 综合走势{dir_cn}(综合分{final})。"
        f"技术面{tech.get('score')}({tech.get('label')}),"
        f"情绪面{sent.get('score')}({sent.get('label')}),"
        f"信息面{info.get('score')}({info.get('label')})。"
    )
    try:
        from quantforge.api.ai_client import chat
        system = (
            "你是客观的A股市场分析师。基于给定的三维度(技术/情绪/信息)量化证据,用一段"
            "(120-200字)中文给出综合研判:先点明短期方向与综合结论,再分别用一句话点评"
            "技术面/情绪面/信息面的核心依据,最后提示主要风险。不得推荐买卖、不得编造"
            "证据外的信息。"
        )
        user = (
            f"标的:{fc.get('name') or fc.get('code')}({fc.get('kind')})\n"
            f"最终方向:{fc.get('final_direction')} 综合分:{final} "
            f"置信度:{fc.get('final_confidence')} 一致性:{fc.get('agreement')}\n"
            f"技术面[{tech.get('score')}/{tech.get('label')}]:"
            f"{'、'.join(tech.get('reasons') or [])}\n"
            f"情绪面[{sent.get('score')}/{sent.get('label')}]:"
            f"{'、'.join(sent.get('reasons') or [])}\n"
            f"信息面[{info.get('score')}/{info.get('label')}]:"
            f"{'、'.join(info.get('reasons') or [])}\n"
            f"关键位:支撑{(fc.get('levels') or {}).get('support')} "
            f"阻力{(fc.get('levels') or {}).get('resistance')}\n"
            f"请给出三维度综合研判。"
        )
        text = await chat(system, user, max_tokens=360, caller="trend",
                          timeout=timeout, disable_reasoning=True)
        text = (text or "").strip()
        return text or tmpl
    except Exception as exc:
        logger.debug(f"trend_dim.ai_narrative_3d 降级: {exc}")
        return tmpl


# ── 主入口 ───────────────────────────────────────────────────────────────────
async def build_full_forecast(code: str, name: str, kind: str, bars: list[dict],
                              benchmark_bars: list[dict] | None, date: str, *,
                              light: bool = True, with_narrative: bool = False,
                              change_pct: float | None = None) -> dict | None:
    """对一个标的构建三维度完整预测。

    Args:
        light: True=只用共享信号(批量 forecast);False=加每标的网络信号(详情)。
        with_narrative: 是否调 AI 三维度研判(批量只对头条开,详情开)。
        change_pct: 标的当日涨跌幅(板块/个股情绪面用;None 则该信号退出)。

    Returns:
        带 ``dimensions_3`` / ``final_score`` / ``final_direction`` /
        ``final_confidence`` / ``agreement`` 的 forecast dict;bars 不足返回 None。
    """
    fc = await asyncio.to_thread(
        predict_trend, code, name, kind, bars, benchmark_bars, date)
    if not fc:
        return None
    if change_pct is not None:
        fc["change_pct"] = change_pct

    shared = await _shared_signals()
    tech = _technical_dim(fc)
    sent = await _compute_sentiment(fc, shared, light=light)
    info = await _compute_info(fc, shared, light=light)
    final = _synthesize(tech, sent, info, fc)

    fc["dimensions_3"] = {
        "technical": tech,
        "sentiment": sent,
        "info": info,
        "weights": {"technical": _W_TECH, "sentiment": _W_SENT, "info": _W_INFO},
    }
    fc["final_score"] = final["score"]
    fc["final_direction"] = final["direction"]
    fc["final_confidence"] = final["confidence"]
    fc["agreement"] = final["agreement"]
    fc["dim_directions"] = final["dim_directions"]

    if with_narrative:
        try:
            fc["narrative"] = await ai_narrative_3d(fc, timeout=25.0)
        except Exception as exc:
            logger.debug(f"trend_dim narrative 降级: {exc}")
            fc["narrative"] = None
    return fc


def dims_to_record(fc: dict) -> dict:
    """提取落库用的轻量 dim_scores(只存分数+理由,不存 evidence 大对象)。"""
    d = fc.get("dimensions_3") or {}
    return {
        "technical": {"score": (d.get("technical") or {}).get("score"),
                      "label": (d.get("technical") or {}).get("label"),
                      "reasons": (d.get("technical") or {}).get("reasons") or []},
        "sentiment": {"score": (d.get("sentiment") or {}).get("score"),
                      "label": (d.get("sentiment") or {}).get("label"),
                      "reasons": (d.get("sentiment") or {}).get("reasons") or []},
        "info": {"score": (d.get("info") or {}).get("score"),
                 "label": (d.get("info") or {}).get("label"),
                 "reasons": (d.get("info") or {}).get("reasons") or []},
        "final_score": fc.get("final_score"),
        "final_direction": fc.get("final_direction"),
        "final_confidence": fc.get("final_confidence"),
        "agreement": fc.get("agreement"),
        "weights": (d.get("weights")),
    }
