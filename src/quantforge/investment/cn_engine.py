"""Conditional A-share pullback plans. Overseas links are displayed, never scored."""

from statistics import mean

from .cn_data import quote, risky, volume_consistent
from .engine import cap, monitor
from .sessions import cn_day, cn_following
from .store import digest


def assess(code, info, bars, bench, live, links, cfg, market, ts):
    bars = [r for r in bars if market["last"] and r["datetime"] <= market["last"]][-40:]
    q = quote(code, bars, live, market, ts)
    name = (q or {}).get("name") or info.get("name") or code
    sector = info.get("board") or "未分类"
    why, veto, conditions, risks = [], [], [], []
    plan = score = ratio = relative = None
    dims = {k: None for k in cfg.weights}
    wide = False
    hot = False
    below = False
    if not q or not q["usable"]:
        veto.append(
            "盘中需两分钟内的成交报价" if market["phase"] == "盘中" else "等待可用收盘价或连续竞价"
        )
    if name == code or risky(name):
        veto.append("名称缺失、风险警示、新股或除权除息，暂停入场")
    if q and q["live"]:
        if not 0 < q["limit_down"] < q["price"] < q["limit_up"]:
            veto.append("触及涨跌停或缺少价格限制，需复核可成交性")
        if bars and abs(q["prev"] - bars[-1]["close"]) > 0.011:
            veto.append("昨收与日线不一致，需复核除权与复权口径")
    if len(bars) < 21 or bars[-1]["datetime"] != market["last"]:
        veto.append("缺少最新完整日线或历史不足 21 日")
    elif q:
        b = bars[-21:]
        closes = [r["close"] for r in b]
        p = q["price"]
        ma5 = mean(closes[-5:])
        ma20 = mean(closes[-20:])
        slope = (ma20 / mean(closes[:-1]) - 1) * 100
        change = (closes[-1] / closes[-2] - 1) * 100
        if any(abs(y / x - 1) > 0.215 for x, y in zip(closes, closes[1:])):
            veto.append("价格序列跳变，需核查复权口径")
        if b[-1]["high"] == b[-1]["low"]:
            veto.append("最近一日为一字行情，需复核流动性")
        if volume_consistent(b[-6:]):
            ratio = b[-1]["volume"] / mean(r["volume"] for r in b[-6:-1])
            dims["volume"] = cap(45 + 60 * (ratio - 0.8) if change > 0 else 40 - 20 * ratio)
            if ratio < cfg.min_volume_ratio or change <= 0:
                conditions.append(f"等日线收涨且成交量达前 5 日均量的 {cfg.min_volume_ratio:g} 倍")
            why.append(f"上个完整交易日涨跌 {change:+.2f}% · 量比 {ratio:.2f} 倍")
        else:
            veto.append("成交量量纲或波动异常，暂停量价判断")
        baseline = {r["datetime"]: r["close"] for r in bench}
        if (
            cn_following(b[0]["datetime"], 20) != [r["datetime"] for r in b[1:]]
            or not all(r["datetime"] in baseline for r in b)
            or [r["datetime"] for r in b] != [r["datetime"] for r in bench[-21:]]
        ):
            veto.append("个股与上证指数交易日不齐，需复核停牌或缺口")
        else:
            diff = 100 * (
                closes[-1] / closes[-6] - baseline[b[-1]["datetime"]] / baseline[b[-6]["datetime"]]
            )
            relative = round(diff, 2)
            dims["relative"] = cap(50 + diff * 5)
            why.append(f"近 5 日相对上证指数 {relative:+.2f} 个百分点")
        dims["trend"] = cap(50 + 600 * (ma5 / ma20 - 1) + 25 * slope)
        dims["location"] = cap(100 - 1000 * abs(p / ma20 - 1.01))
        dims["strength"] = cap(50 + 4 * (q["change"] or 0) + 300 * (p / ma5 - 1))
        if ma5 < ma20 or slope < 0:
            conditions.append("等 5 日线站上 20 日线，且 20 日线不再下行")
        why.append(f"MA5 {ma5:.2f} · MA20 {ma20:.2f} · 20 日线日变动 {slope:+.2f}%")
        low = round(ma20, 2)
        high = round(ma20 * 1.025, 2)
        stop = round(min(r["low"] for r in b[-10:]) * 0.995, 2)
        if not 0 < stop < low < high:
            veto.append("十日低点无法构成有效保护位")
        else:
            # Levels do not move as the live price moves.
            entry = round((low + high) / 2, 2)
            risk = (high - stop) / high * 100
            targets = [round(entry + multiple * (entry - stop), 2) for multiple in (1.5, 2.5)]
            plan = dict(
                low=low,
                high=high,
                stop=stop,
                entry=entry,
                risk=round(risk, 2),
                targets=targets,
                basis="20 日均线至其上方 2.5% 为观察区。失效位设在 10 日低点下方 0.5%。以区间中点到失效位的距离为 1R，目标为中点上方 1.5R 和 2.5R。风险按区间上沿估算，未计费用。",
            )
            if risk > cfg.max_risk:
                wide = True
                conditions.insert(0, f"上沿至失效位回撤 {risk:.1f}%，超过 {cfg.max_risk:g}% 上限")
            if p > high:
                conditions.append(f"等回落至 {high:.2f} 元以内并守住 {low:.2f} 元")
            if p < low:
                below = True
                conditions.append(f"等重新站上 {low:.2f} 元，再确认量价")
            if p <= stop:
                veto.append("已跌破保护位，原计划失效")
        hot = (q["change"] or 0) >= cfg.max_gain
        if hot:
            conditions.insert(0, f"涨幅达到 {cfg.max_gain:g}% 防追高线")
        if q["live"] and q["change"] <= 0:
            conditions.append("等待盘中价格翻红")
        if (
            not q["live"]
            and info.get("price")
            and (info.get("updated_at") or "")[:10] >= market["last"]
            and abs(info["price"] - p) > 0.011
        ):
            veto.append("行情快照与日线收盘不符，等待核对")
            q["usable"] = False
        if not veto and q["live"] and (not info.get("turnover") or info["turnover"] <= 0):
            veto.append("缺少成交额，需复核流动性")
    coverage = sum(cfg.weights[k] for k, v in dims.items() if v is not None)
    if coverage == 100:
        score = round(sum((v or 0) * cfg.weights[k] for k, v in dims.items()) / 100, 1)
        if score < cfg.threshold:
            conditions.append(f"研究分未达 {cfg.threshold} 分")
    if score is None or veto:
        plan = None
    action = (
        "暂停判断"
        if veto or not plan
        else "不追高"
        if hot
        else "风险过高"
        if wide
        else "等企稳"
        if below
        else "等回调"
        if q["price"] > plan["high"]
        else "等待确认"
        if conditions
        else "条件满足"
        if q["live"]
        else "次日关注"
    )
    if plan:
        risks.append(f"失守 {plan['stop']:.2f} 元取消入场，持仓复核止损。跳空或跌停可能扩大损失。")
    risks.append("仅用量价筛选，需另核实公告、停复牌和可卖数量。")
    trigger = f"连续竞价中价格翻红且落在观察区，涨幅低于 {cfg.max_gain:g}%。MA5 ≥ MA20，MA20 不下行，上个完整交易日收涨且成交量与前 5 日均量之比 ≥ {cfg.min_volume_ratio:g}，研究分 ≥ {cfg.threshold}，上沿风险 ≤ {cfg.max_risk:g}%。"
    return dict(
        symbol=code,
        market="CN",
        name=name,
        sector=sector,
        quote=q,
        action=action,
        score=score,
        coverage=coverage,
        dims=dims,
        plan=plan,
        why=why,
        risks=risks,
        veto=veto,
        conditions=conditions,
        horizon="5–20 个交易日",
        ts=ts,
        trigger=trigger,
        links=links,
        ratio=round(ratio, 3) if ratio is not None else None,
        relative=relative,
        references=[],
        reversals=[],
        sentiment_events=[],
        bar_hash=digest(bars),
        model=["CN-pullback-1"],
    )


def position(card, h, ts):
    pos = monitor(card, h, ts)
    pos["plan"] = None
    if pos["pnl"] is not None:
        pos["thesis_status"] = (
            "请核实原始逻辑是否仍成立" if not h.get("invalidated") else pos["thesis_status"]
        )
        if pos["action"] == "继续观察":
            pos["changes"] = ["未触及预设止盈或失效价"]
            pos["action"] = "继续持有"
    locked = h.get("bought_today") and cn_day(h["opened"]) == cn_day(ts)
    expiry = cn_following(cn_day(h["opened"]), h["horizon"])
    if expiry and cn_day(ts) >= expiry[-1]:
        pos["changes"].append("原定持有期已到")
        if pos["action"] in ("继续观察", "继续持有"):
            pos["action"] = "重新评估"
    if locked:
        pos["changes"].append("当日买入部分受 T+1 限制，下一交易日再核对可卖数量")
    q = pos["quote"]
    if q and q["live"] and q.get("limit_down") and q["price"] <= q["limit_down"]:
        pos["changes"].append("触及跌停，可能无法成交")
    pos["risks"] = [
        f"按持仓原计划跟踪，失效价 {h['stop']:.2f} 元，止盈价 {h['target']:.2f} 元。跳空或跌停时可能无法按计划成交。"
    ]
    pos["locked"] = bool(locked)
    return pos
