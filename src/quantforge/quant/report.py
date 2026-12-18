"""每日量化日报组装:候选表 + 板块热度 + 市场语境 + 可选 AI 总评。

section 化,每段独立失败不影响整体。结果落 ``cache_entries``(category="quant_pipeline")。
AI 总评走 ``ai_client.chat``(单次、bounded tokens),``QF_QUANT_AI_THESIS=0`` 可关。
"""

from __future__ import annotations

import asyncio
from typing import Any

from loguru import logger

# AI 总评 token 上限(单次、便宜)
_AI_SUMMARY_MAX_TOKENS = 600


async def _market_context() -> dict[str, Any]:
    """当日市场语境:主要指数快照 + 涨跌分布。失败返回空 dict。"""
    try:
        from quantforge.api.routes.market import get_market_indices
        idx = await get_market_indices()
        indices = idx.get("indices") or []
        dist = idx.get("distribution") or {}
        return {"indices": indices[:8], "distribution": dist}
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"quant.report: market context failed: {exc}")
        return {}


def _picks_table(ranked: list[dict]) -> list[dict]:
    """候选表(精简字段,前端表格直接用)。"""
    rows = []
    for i, r in enumerate(ranked, 1):
        levels = r.get("levels") or {}
        rows.append({
            "rank": i,
            "code": r["code"],
            "name": r["name"],
            "score_pct": r.get("score_pct"),
            "votes": r.get("votes"),
            "sources": r.get("sources"),
            "price": r.get("price"),
            "buy": levels.get("buy"),
            "stop": levels.get("stop"),
            "target": levels.get("target"),
            "change_pct": r.get("change_pct"),
            "industry": r.get("industry"),
            "confidence": r.get("confidence"),
        })
    return rows


def _sector_heat(ranked: list[dict]) -> list[dict]:
    """候选行业热度:按行业聚合候选数 + 平均分。"""
    agg: dict[str, dict[str, Any]] = {}
    for r in ranked:
        ind = r.get("industry") or "未分类"
        a = agg.setdefault(ind, {"industry": ind, "count": 0, "scores": []})
        a["count"] += 1
        if r.get("score_pct") is not None:
            a["scores"].append(r["score_pct"])
    out = []
    for a in agg.values():
        scores = a.pop("scores")
        a["avg_score"] = round(sum(scores) / len(scores), 1) if scores else 0.0
        out.append(a)
    out.sort(key=lambda x: (-x["count"], -x["avg_score"]))
    return out


def _risk_flags(ranked: list[dict]) -> list[dict]:
    """风险标记:近期涨幅过大(>30% 当日 change_pct 不可知,用 levels 推 upside)。"""
    flags = []
    for r in ranked:
        levels = r.get("levels") or {}
        buy = levels.get("buy")
        target = levels.get("target")
        if buy and target:
            upside = (target - buy) / buy * 100 if buy else 0
            if upside > 20:
                flags.append({"code": r["code"], "name": r["name"],
                              "flag": "目标空间偏大(波动风险)", "upside_pct": round(upside, 1)})
    return flags


async def _ai_summary(ranked: list[dict], market: dict, date_str: str) -> str | None:
    """对 TopN 候选做一次 AI 总评(单次、bounded)。失败/关闭返回 None。"""
    import os
    if os.getenv("QF_QUANT_AI_THESIS", "1") != "1":
        return None
    if not ranked:
        return None
    try:
        from quantforge.api.ai_client import chat
        picks_blob = "\n".join(
            f"{i}. {r['code']} {r.get('name','')} 分{r.get('score_pct')} "
            f"票{r.get('votes')}源{r.get('sources')} 买{(r.get('levels') or {}).get('buy')}"
            for i, r in enumerate(ranked[:10], 1)
        )
        system = (
            "你是 A 股量化助手。基于今日多源融合候选与市场语境,给一段"
            f"(≤150字)的「今日量化决策」总评:主线/共识票/风险点。不要 markdown 符号。"
        )
        user = f"日期:{date_str}\n候选:\n{picks_blob}\n市场:{market.get('indices', [])[:3]}"
        text = await chat(system, user, max_tokens=_AI_SUMMARY_MAX_TOKENS,
                          caller="quant_summary", timeout=30)
        return (text or "").replace("*", "").replace("#", "").strip() or None
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"quant.report: ai summary failed: {exc}")
        return None


async def build_report(ranked: list[dict], date_str: str,
                       source_counts: dict[str, int] | None = None) -> dict[str, Any]:
    """组装完整日报 dict。

    结构::

        date, generated_at, market, picks, sector_heat, risk_flags,
        source_counts, ai_summary, n_candidates
    """
    import datetime as _dt
    market = await _market_context()
    picks = await asyncio.to_thread(_picks_table, ranked)
    heat = await asyncio.to_thread(_sector_heat, ranked)
    flags = await asyncio.to_thread(_risk_flags, ranked)
    ai = await _ai_summary(ranked, market, date_str)

    return {
        "date": date_str,
        "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "n_candidates": len(ranked),
        "market": market,
        "picks": picks,
        "sector_heat": heat,
        "risk_flags": flags,
        "source_counts": source_counts or {},
        "ai_summary": ai,
    }
