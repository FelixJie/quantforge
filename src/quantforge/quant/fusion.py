"""信号融合层:多源候选 -> 归一化 -> 加权 -> 去重合并 -> 排序取 TopN。

纯函数、无 IO、无网络,便于单测。输入是各信号源采集器(``signals.py``)产出的
候选列表,每条形如::

    {
        "code": "600519", "name": "贵州茅台",
        "score": 7.3,                 # 该源的原始分(越高越好)
        "sources": ["momentum"],       # 采集器产出固定单源
        "price": 1680.0, "industry": "白酒", "market_cap": 2.1e12,
        "change_pct": 1.2,
        "levels": {"buy":..,"stop":..,"target":..} | None,
        "meta": {...}
    }

输出 ``RankedCandidate`` 见 :func:`fuse`。融合策略:各源内部 min-max 归一到 [0,1]
(消除量纲差异),再加权求和;多源命中(投票数高)给小幅共识加成。levels 优先
momentum > trend > 价格推导。
"""

from __future__ import annotations

from typing import Any

# 默认权重:选股打分骨干 + 动能买点 + 趋势方向 + 资金暗盘 + 市场信号 + 基本面线索 + AI选股
# + AI物料链(仅链上行时注入,选择性最强故权重最低)。
# 权重之和不必为 1(fuse 内部按实际参与源加权,不归一),相对大小决定影响力。
DEFAULT_WEIGHTS: dict[str, float] = {
    "screener": 0.30,
    "momentum": 0.22,
    "ai_picks": 0.18,
    "trend": 0.16,
    "capital": 0.14,
    "market_sig": 0.10,
    "fundamental": 0.08,
    "ai_materials": 0.06,
}

# 共识加成:每多一个源命中,综合分乘以 (1 + 0.05*(votes-1))。鼓励多源共振,但
# 封顶避免单票被噪声源刷分。
_CONSENSUS_BONUS = 0.05
_MAX_CONSENSUS_VOTES = 6  # 全部源都命中即封顶

# 归一地板:某源"提到"该代码即至少贡献 0.3 的归一分(再按相对分放大到 1.0)。
# 这样多源共振能压过单源高分--否则一个 screener 榜尾(norm=0)的票,即便另外 3 个
# 源都命中(单候选源 norm=0.5),也追不上 screener 榜首(norm=1.0)。地板让"被提及"
# 本身有基线价值,符合"多源共振是最强信号"的设计意图。
_NORM_FLOOR = 0.3


def _minmax(scores: list[float]) -> list[float]:
    """把一组分数归一到 [0,1];全相同给 0.5(避免单点爆 1.0)。"""
    n = len(scores)
    if n == 0:
        return []
    if n == 1:
        return [0.5]
    lo, hi = min(scores), max(scores)
    if hi <= lo:
        return [0.5] * n
    return [(s - lo) / (hi - lo) for s in scores]


def _derive_levels(price: float | None) -> dict[str, float | None] | None:
    """无动能/趋势级别时,按价格推导保守级别:止损 6%、目标 12%(盈亏比 2:1)。"""
    if not price or price <= 0:
        return None
    return {
        "buy": round(price, 2),
        "stop": round(price * 0.94, 2),
        "target": round(price * 1.12, 2),
    }


def fuse(
    by_source: dict[str, list[dict]],
    weights: dict[str, float] | None = None,
    top_n: int = 20,
) -> list[dict]:
    """多源候选融合排序。

    Args:
        by_source: ``{源名: [ScoredCandidate, ...]}``。
        weights: 源权重;默认 :data:`DEFAULT_WEIGHTS`。未列出的源权重为 0(忽略)。
        top_n: 返回前 N 名。

    Returns:
        排序后的 ``RankedCandidate`` 列表(综合分降序),每条含::

            code, name, composite_score, score_pct, votes, sources,
            source_scores, price, industry, market_cap, change_pct,
            levels, confidence
    """
    weights = weights or DEFAULT_WEIGHTS

    # 1) 各源内部 min-max 归一,再叠地板(被提及即有基线),挂到 c["norm"]
    normed: dict[str, list[dict]] = {}
    for src, cands in by_source.items():
        if not cands:
            continue
        scores = [float(c.get("score") or 0.0) for c in cands]
        mm = _minmax(scores)
        normed[src] = [{**c, "norm": _NORM_FLOOR + (1 - _NORM_FLOOR) * m} for c, m in zip(cands, mm)]

    # 2) 按代码聚合:加权求和 + 计票 + 合并展示字段
    agg: dict[str, dict[str, Any]] = {}
    for src, cands in normed.items():
        w = weights.get(src, 0.0)
        if w <= 0:
            continue
        for c in cands:
            code = c.get("code") or ""
            if not code:
                continue
            a = agg.get(code)
            if a is None:
                a = {
                    "code": code,
                    "name": c.get("name") or "",
                    "composite": 0.0,
                    "votes": 0,
                    "sources": [],
                    "source_scores": {},
                    "price": c.get("price"),
                    "industry": c.get("industry"),
                    "market_cap": c.get("market_cap"),
                    "change_pct": c.get("change_pct"),
                    "levels": None,
                    "_real_levels": False,
                }
                agg[code] = a
            a["composite"] += w * c["norm"]
            if src not in a["sources"]:
                a["sources"].append(src)
                a["votes"] = len(a["sources"])
            a["source_scores"][src] = c.get("score")
            # 展示字段补缺
            for k in ("name", "price", "industry", "market_cap", "change_pct"):
                if not a.get(k) and c.get(k):
                    a[k] = c.get(k)
            # levels:只接受候选的真实 levels(momentum/trend),不在这里推导
            cand_levels = c.get("levels")
            if cand_levels and not a["_real_levels"]:
                a["levels"] = cand_levels
                a["_real_levels"] = True

    if not agg:
        return []

    # 3) 共识加成(多源共振)+ 对无真实级别者按价格推导
    for a in agg.values():
        bonus = 1.0 + _CONSENSUS_BONUS * (min(a["votes"], _MAX_CONSENSUS_VOTES) - 1)
        a["composite"] *= bonus
        if not a["_real_levels"]:
            a["levels"] = _derive_levels(a.get("price"))
        a.pop("_real_levels", None)

    # 4) 排序取 TopN
    ranked = sorted(agg.values(), key=lambda x: x["composite"], reverse=True)[:top_n]

    # 5) 归一到 0..1 派生 score_pct / confidence
    maxc = max((r["composite"] for r in ranked), default=1.0) or 1.0
    out = []
    for r in ranked:
        conf = min(1.0, r["composite"] / maxc)
        out.append({
            "code": r["code"],
            "name": r["name"],
            "composite_score": round(r["composite"], 4),
            "score_pct": round(r["composite"] / maxc * 100, 1),
            "votes": r["votes"],
            "sources": r["sources"],
            "source_scores": r["source_scores"],
            "price": r.get("price"),
            "industry": r.get("industry"),
            "market_cap": r.get("market_cap"),
            "change_pct": r.get("change_pct"),
            "levels": r.get("levels"),
            "confidence": round(conf, 3),
        })
    return out
