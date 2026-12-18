"""Deterministic investment committee. No execution interfaces."""

from statistics import mean

from quantforge.data.feed.us_sectors import US_STOCK_LEADERS

from .evidence import distinct, mood
from .feeds import BARS
from .sessions import day, following
from .store import digest

GROUPS = {t: group["group"] for group in US_STOCK_LEADERS for t in group["tickers"]}
STRATEGY = "US-research-1"


def cap(n):
    return round(max(0, min(100, n)), 1)


def price(symbol, bars, quotes, market, ts):
    q = quotes.get(symbol)
    if bars and (
        not q
        or (market["phase"] != "盘中" and bars[-1]["datetime"] == market["last"])
        or q["date"] < bars[-1]["datetime"]
        or (not q.get("ts") and q["date"] == bars[-1]["datetime"])
    ):
        latest = bars[-1]
        q = dict(
            price=latest["close"],
            date=latest["datetime"],
            source="新浪 · 日线收盘",
            url=BARS + symbol,
            ts=None,
            change=round((latest["close"] / bars[-2]["close"] - 1) * 100, 2)
            if len(bars) > 1
            else None,
        )
    if not q:
        return None
    live = bool(
        market["phase"] == "盘中"
        and q.get("ts")
        and market["hours"][0] <= q["ts"] <= ts
        and ts - q["ts"] <= 120
    )
    close = bool(
        market["phase"] in ("盘前", "盘后", "休市")
        and q["date"] == market["last"]
        and not q.get("ts")
        and q["source"] == "新浪 · 日线收盘"
    )
    return dict(q, live=live, usable=live or close)


def assess(s, bars, quotes, events, macro, cred, cfg, market, ts, failed):
    last = market["last"]
    bars = [b for b in bars if last and b["datetime"] <= last][-40:]
    q = price(s, bars, quotes, market, ts)
    p = q["price"] if q else None
    delta = q["change"] if q else None
    cutoff = ts - 7 * 86400
    independent = distinct(
        [r for r in events if r["published"] >= cutoff and r["kind"] != "earnings"]
    )
    proof = [r for r in independent if r["verified"] and not r["facts"]["rumor"]]
    positive = [r for r in proof if r["direction"] > 0]
    bad = [r for r in proof if r["direction"] < 0]
    critical = [r for r in events if r["verdict"] == "critical"]
    views = [
        r
        for r in independent
        if r["kind"] == "opinion" and not r["facts"].get("conflict") and not r["facts"]["promo"]
    ]
    voices = {}
    reversals = []
    for r in sorted(views, key=lambda x: -x["published"]):
        if r["author"] in voices and voices[r["author"]] * r["direction"] < 0:
            reversals.append(r["author"])
        if r["direction"]:
            voices.setdefault(r["author"], r["direction"])
    trusted = [v for k, v in voices.items() if (cred.get(k) or 0) >= 60]
    emotion = mood(independent)
    macro_mood = mood(macro)
    earnings = next(
        (r for r in events if r["kind"] == "earnings" and ts - r["collected"] <= 90 * 86400), None
    )
    why = []
    risks = []
    veto = []
    conditions = []
    trend = volume = plan = None
    if not q or not q["live"]:
        veto.append("缺少盘中两分钟内的授权报价")
    if failed:
        veto.append("启用的数据源异常 · " + ", ".join(failed))
    if not positive:
        veto.append("缺少近七日已人工核实的正面官方证据")
    else:
        why.append(positive[0]["note"])
    if bad or critical:
        veto.append("存在已核实负面事件或重大财务风险")
    if any(r["facts"]["rumor"] for r in independent):
        risks.append("存在未经证实的传闻，已排除")
    if reversals:
        risks.append("观点反转 · " + ", ".join(set(reversals)))
    if len(trusted) >= 2 and all(x == 1 for x in trusted):
        why.append("多位有验证记录的独立作者看多")
    if len(bars) < 21 or bars[-1]["datetime"] != last:
        veto.append("缺少最近完整交易日或不足 21 根日线")
    elif p:
        closes = [b["close"] for b in bars]
        avg = mean(closes[-20:])
        prior = mean(b["volume"] for b in bars[-21:-1])
        ratio = bars[-1]["volume"] / prior
        trend = cap(50 + 500 * (p / avg - 1))
        volume = cap(50 + 40 * (ratio - 1) * (1 if closes[-1] >= closes[-2] else -1))
        why.append(f"价格相对 20 日均线 {(p / avg - 1) * 100:+.1f}% · 上日量比 {ratio:.2f}")
        if prior < cfg.min_volume:
            veto.append("平均成交量低于流动性下限")
        if any(abs(b / a - 1) > 0.3 for a, b in zip(closes, closes[1:])):
            veto.append("日线跳变，需核查拆股或异常行情")
        if trend < 50 or ratio <= 1 or closes[-1] <= closes[-2]:
            conditions.append("等待站上均线及上涨放量确认")
        low, high = round(avg * 0.99, 2), round(avg * 1.02, 2)
        stop = round(min(b["low"] for b in bars[-10:]) * 0.995, 2)
        if stop < low and stop > 0 and p > stop:
            risk = round(p - stop, 4)
            plan = dict(
                low=low,
                high=high,
                stop=stop,
                targets=[round(p + v * risk, 2) for v in (1.5, 2.5)],
                basis="20 日均线的 99%–102% · 10 日低点下方 0.5% 失效 · 按参考价至失效价距离的 1.5 / 2.5 倍估算目标，未计费用",
            )
            if p > high:
                conditions.append("价格超出观察区间，等待回调")
            elif p < low:
                conditions.append("尚未进入观察区间")
            if risk / p > 0.1:
                conditions.append("至失效位距离超过 10%")
        else:
            veto.append("无法建立合理失效位")
    hot = (delta is not None and delta >= cfg.max_gain) or (
        emotion["count"] >= 4 and emotion["score"] >= 90
    )
    if hot:
        conditions.append("涨幅或情绪过热，暂停追高")
    earnings_score = None
    surprise = None
    if earnings:
        f = earnings["facts"]
        surprise = round(f["actual"] - f["estimate"], 4)
        earnings_score = 75 if surprise > 0 else 25 if surprise < 0 else 50
        if surprise < 0:
            risks.append("上期 EPS 低于一致预期")
    else:
        risks.append("缺少可核对的 EPS 预期差")
    if delta is not None and emotion["score"] is not None and (emotion["score"] - 50) * delta < 0:
        risks.append("舆情与日涨跌方向背离")
    event_score = 0 if bad or critical else 90 if positive else 50 if independent else None
    dims = dict(
        event=event_score,
        mood=emotion["score"],
        trend=trend,
        opinion=cap(50 + mean(trusted) * 35) if trusted else None,
        volume=volume,
        earnings=earnings_score,
        macro=macro_mood["score"],
    )
    coverage = sum(cfg.weights[k] for k, v in dims.items() if v is not None)
    score = (
        round(sum((v if v is not None else 50) * cfg.weights[k] for k, v in dims.items()) / 100, 1)
        if coverage
        else None
    )
    if coverage < 65:
        veto.append("有效维度权重不足 65%")
    if score is None or score < cfg.threshold:
        conditions.append(f"研究分尚未达到 {cfg.threshold}")
    if not plan and not veto:
        veto.append("交易计划不完整")
    if not risks:
        risks.append("利好可能已反映在价格中，需复核预期与流动性")
    action = (
        "信息不足"
        if not q or not coverage
        else "等待回调"
        if hot
        else "仅观察"
        if veto
        else "等待确认"
        if conditions
        else "条件满足"
    )
    committee = [
        ("情报", f"{len(proof)} 条已核实 · {len(independent)} 个独立事件"),
        ("情绪", f"正 {emotion['positive']} · 中 {emotion['neutral']} · 负 {emotion['negative']}"),
        ("博主", f"{len(voices)} 位有方向 · {len(trusted)} 位达到验证门槛"),
        ("技术", why[-1] if trend is not None else "缺少完整日线"),
        (
            "基本面",
            f"上期 EPS 与预期差 {surprise:+}" if surprise is not None else "缺少有效财报数据",
        ),
        ("宏观", f"近七日 {len(macro)} 条独立信息" if macro else "没有近期证据"),
        ("空头审查", " · ".join(risks)),
        ("风险控制", " · ".join(veto) or "通过硬性限制"),
    ]
    refs = {
        r["id"]: r for r in [*critical, *independent, *([earnings] if earnings else []), *macro]
    }
    # Compare the last complete close before a release with the current reference.
    reaction = None
    if p and independent:
        latest = max(independent, key=lambda r: r["published"])
        previous = [b for b in bars if b["datetime"] < day(latest["published"])]
        if previous and (
            q["date"] > day(latest["published"]) or (q["live"] and q["ts"] >= latest["published"])
        ):
            base = previous[-1]
            reaction = dict(
                event=latest["id"],
                base=base["datetime"],
                move=round((p / base["close"] - 1) * 100, 2),
            )
    return dict(
        symbol=s,
        market="US",
        sector=GROUPS.get(s, "其他"),
        quote=q,
        reaction=reaction,
        action=action,
        score=score,
        coverage=coverage,
        dims=dims,
        emotion=emotion,
        sentiment_events=[
            dict(cluster=r["cluster"], url=r["url"], direction=r["direction"], kind=r["kind"])
            for r in independent
            if not any(r["facts"].get(k) for k in ("conflict", "promo", "rumor"))
        ],
        plan=plan,
        why=why,
        risks=risks,
        veto=veto,
        conditions=conditions,
        committee=committee,
        horizon="5–20 个交易日",
        ts=ts,
        trigger="盘中有效报价、核实正面公告、均线上方区间、上日上涨放量、研究分和风险审查均通过",
        references=[
            {
                k: r.get(k)
                for k in (
                    "id",
                    "title",
                    "url",
                    "source",
                    "author",
                    "published",
                    "collected",
                    "analyzed",
                    "verdict",
                    "note",
                    "model",
                    "kind",
                    "direction",
                    "reviewed",
                )
            }
            for r in refs.values()
        ],
        reversals=sorted(set(reversals)),
        bar_hash=digest(bars),
        model=sorted({r["model"] for r in refs.values()}) or ["rules-1"],
    )


def monitor(card, holding, ts):
    q = card["quote"]
    p = q["price"] if q and q["usable"] else None
    h = holding
    new = [
        r for r in card["references"] if r["published"] >= h["opened"] and r["kind"] != "opinion"
    ]
    negative = [
        r
        for r in card["references"]
        if r["verdict"] == "critical"
        or (
            r["verdict"] == "negative"
            and max(r["published"], r.get("reviewed") or 0) >= h["opened"]
        )
    ]
    changes = []
    thesis = "没有足够证据确认原逻辑"
    action = "继续观察"
    if h.get("invalidated"):
        changes.append("用户确认原始假设失效 · " + h["reason"])
        thesis = "已由持有人确认失效"
        action = "评估退出"
    if p and p <= h["stop"]:
        action = "评估退出"
        changes.append("已触及预设失效价")
    if negative:
        changes.append("已核实新增负面事件 · " + negative[0]["title"])
        if action != "评估退出":
            action = "重新评估"
    elif any(r["direction"] < 0 for r in new):
        changes.append("出现未经人工核实的负面信息，需核对原文")
        if action == "继续观察":
            action = "重新评估"
    if p and p >= h["target"]:
        changes.append("已达到原定目标")
        if action == "继续观察":
            action = "评估减仓"
    if card["reversals"]:
        changes.append("博主观点反转，需复核独立证据")
        if action == "继续观察":
            action = "重新评估"
    if card["market"] == "US" and ts > h["opened"]:
        try:
            if day(ts) >= following(day(h["opened"]), h["horizon"])[-1]:
                changes.append("原定持有期已到")
                if action == "继续观察":
                    action = "重新评估"
        except (ImportError, ValueError, IndexError):
            pass
    if not p:
        changes.append("报价缺失或过期，暂停价格触发")
    if not changes:
        changes.append(f"未触及目标或失效价 · {len(new)} 条新增非博主信息")
        if new and not any(r["direction"] < 0 for r in new):
            thesis = "新增证据未显示原逻辑失效，仍需人工核实"
            action = "继续持有"
    return dict(
        card,
        action=action,
        holding=h,
        changes=changes,
        thesis_status=thesis,
        pnl=round((p / h["cost"] - 1) * 100, 2) if p else None,
        exposure=round(p * h["shares"], 2) if p else None,
        exit_met=action == "评估退出",
    )
