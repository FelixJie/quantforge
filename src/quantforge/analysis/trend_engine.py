"""趋势预测引擎 - 前瞻走势预测。

在已有技术分析之上做「方向聚合」:把 ``compute_momentum``(四维动能 + state + RSI
+ ATR levels)与 ``mainforce``(主力吸筹/出货/承接/控盘意图)多信号投票,输出
未来 1/3/5 个交易日的方向展望 + 置信度 + 强度 + 关键信号 + 关键位。

设计原则:
- **透明可解释**:方向来自显式信号投票,非黑盒;``key_signals`` 给出人类可读依据。
- **复用不重写**:技术指标全部来自 momentum/mainforce,本模块只做聚合与前瞻映射。
- **降级容错**:AI 研判为可选增强,失败/超时回退模板文案,不阻断主流程。

对外主入口 ``predict_trend`` 是纯函数(同步、无 IO),便于单元自测;
``ai_narrative`` 为异步可选增强(调 GLM-5.2,小预算关思考)。
"""

from __future__ import annotations

import logging

from quantforge.analysis.momentum import MomentumConfig, compute_momentum
from quantforge.analysis.mainforce import (
    detect_accumulation, detect_control, detect_discharge, detect_support,
    compose_intent,
)

logger = logging.getLogger("quantforge.analysis.trend_engine")

# ── 阈值 ────────────────────────────────────────────────────────────────────
# momentum score 映射 0-100(中点 50);buy>57 / sell<45(与 MomentumConfig 对齐)。
_DIR_UP = "up"
_DIR_DOWN = "down"
_DIR_FLAT = "flat"

# 方向投票聚合阈值(|vote| 超过此值才判定为单边,否则震荡)。
# 0.22:弱信号判 flat 退出方向结算(回测:mid 置信度命中率仅 35%,收紧带宽让
# 低质预测转震荡,剩余 up/down 趋近高置信段 73.9% 命中率)。
_VOTE_BAND = 0.22

# 结算方向命中阈值:窗口收益绝对值需 >= 此值才算 hit(过滤毛刺)。
HIT_RETURN_PCT = 0.8

# horizon 展望窗口(交易日)。
HORIZONS = (1, 2)


# ── 小工具 ───────────────────────────────────────────────────────────────────
def _ma(values: list[float], n: int) -> float | None:
    if len(values) < n:
        return None
    return sum(values[-n:]) / n


def _multi_ma_align(closes: list[float]) -> tuple[str | None, dict]:
    """均线排列:多头 MA5>MA10>MA20(>MA60) / 空头反之。返回 (align, detail)。"""
    ma5 = _ma(closes, 5)
    ma10 = _ma(closes, 10)
    ma20 = _ma(closes, 20)
    ma60 = _ma(closes, 60)
    if not (ma5 and ma10 and ma20):
        return None, {}
    detail = {"ma5": round(ma5, 2), "ma10": round(ma10, 2),
              "ma20": round(ma20, 2)}
    if ma60:
        detail["ma60"] = round(ma60, 2)
        if ma5 > ma10 > ma20 > ma60:
            return "bull", detail
        if ma5 < ma10 < ma20 < ma60:
            return "bear", detail
    else:
        if ma5 > ma10 > ma20:
            return "bull", detail
        if ma5 < ma10 < ma20:
            return "bear", detail
    return None, detail


def _slope_pct(closes: list[float], n: int) -> float:
    """近 n 日收盘首尾涨跌幅(%) - 近端趋势陡峭度。"""
    if len(closes) < n + 1 or not closes[-n]:
        return 0.0
    seg = closes[-n:]
    return (seg[-1] - seg[0]) / seg[0] * 100.0


def _sign_to_dir(x: float) -> str:
    if x > 0.15:
        return _DIR_UP
    if x < -0.15:
        return _DIR_DOWN
    return _DIR_FLAT


# ── 主力意图 ─────────────────────────────────────────────────────────────────
def compute_mainforce(bars: list[dict]) -> dict:
    """跑四信号(出货/承接/建仓/控盘)+ compose_intent,返回 {intent, signals}。

    detectors 容错:任一失败不影响其余。bars 不足时返回中性意图。
    """
    if not bars or len(bars) < 20:
        intent = {"score": 0, "label": "➖ 主力观望", "msg": "数据不足", "breakdown": {}}
        return {"intent": intent, "signals": {}}
    mf: dict = {}
    for key, fn in (
        ("discharge", detect_discharge),
        ("support", detect_support),
        ("accumulation", detect_accumulation),
        ("control", detect_control),
    ):
        try:
            mf[key] = fn(bars)
        except Exception as exc:  # 单信号失败不阻断
            logger.debug(f"trend_engine: {key} 失败: {exc}")
            mf[key] = {"detected": False, "level": "低", "score": 0}
    try:
        intent = compose_intent(mf)
    except Exception as exc:
        logger.debug(f"trend_engine: compose_intent 失败: {exc}")
        intent = {"score": 0, "label": "➖ 主力观望", "msg": "意图合成失败", "breakdown": {}}
    return {"intent": intent, "signals": mf}


# ── 方向投票 ─────────────────────────────────────────────────────────────────
def _vote_direction(current: dict | None, intent: dict,
                    align: str | None, closes: list[float]) -> tuple[str, float]:
    """多信号投票聚合方向。

    票源(权重):momentum score(2.0) / state(1.0) / 主力意图(1.2) /
    均线排列(1.0) / 近 5 日斜率(0.8)。加权平均得 vote∈[-1,1]。
    """
    votes: list[tuple[float, float]] = []

    score = current.get("score") if current else None
    state = current.get("state") if current else None

    # 1) momentum score(0-100 -> -1..1)
    if score is not None:
        votes.append(((score - 50) / 50.0, 2.0))
    # 2) state
    if state == "buy":
        votes.append((0.8, 1.0))
    elif state == "sell":
        votes.append((-0.8, 1.0))
    elif state == "reduce":
        votes.append((-0.4, 0.8))
    elif state == "hold":
        votes.append((0.0, 0.4))
    # 3) 主力意图(-100..100 -> -1..1)
    iscore = intent.get("score", 0) or 0
    votes.append((max(-1.0, min(1.0, iscore / 100.0)), 1.2))
    # 4) 均线排列
    if align == "bull":
        votes.append((0.6, 1.0))
    elif align == "bear":
        votes.append((-0.6, 1.0))
    # 5) 近 5 日斜率(归一化到 -1..1,2.5% 满档)
    sl5 = _slope_pct(closes, 5)
    votes.append((max(-1.0, min(1.0, sl5 / 2.5)), 0.8))

    # 先汇总前 5 票得初步方向,再加反转压力票(惩罚同向动量看多)
    total_w = sum(w for _, w in votes) or 1.0
    prelim = sum(v * w for v, w in votes) / total_w
    prelim = max(-1.0, min(1.0, prelim))

    # 6) 反转压力(复用 momentum 已算的 reverse 维度:RSI 超买 + 动能掉头 +
    #    放量长上影 + MACD 收敛)。压力高(>=55)时,看多遭反转风险减分、
    #    看空顺势加分--修正转折点(均线仍多头但动能已衰竭)盲目看多的失误。
    rev_pressure = None
    if current:
        rev = (current.get("dimensions") or {}).get("reverse") or {}
        rev_pressure = rev.get("score")
    if rev_pressure is not None and rev_pressure >= 55:
        if prelim > 0:
            votes.append((-0.6, 1.0))   # 看多遭反转压力 -> 减分
        elif prelim < 0:
            votes.append((0.4, 0.6))     # 看空 + 反转 -> 顺势加分

    total_w = sum(w for _, w in votes) or 1.0
    vote = sum(v * w for v, w in votes) / total_w
    vote = max(-1.0, min(1.0, vote))

    if vote > _VOTE_BAND:
        direction = _DIR_UP
    elif vote < -_VOTE_BAND:
        direction = _DIR_DOWN
    else:
        direction = _DIR_FLAT
    return direction, vote


def _confidence(vote: float, current: dict | None, intent: dict,
                align: str | None) -> int:
    """置信度合成(0-100):|vote| 为基底,信号一致性 / 主力确认 / 均线共振加减。"""
    base = 40 + abs(vote) * 45  # 40..85
    # 信号一致性:momentum state 与 vote 同向加分
    state = current.get("state") if current else None
    if (state == "buy" and vote > 0) or (state == "sell" and vote < 0):
        base += 6
    elif (state == "reduce" and vote < 0):
        base += 3
    # 主力确认:意图分同向且不弱
    iscore = intent.get("score", 0) or 0
    if (iscore > 30 and vote > 0) or (iscore < -30 and vote < 0):
        base += 6
    elif (iscore > 0 and vote > 0) or (iscore < 0 and vote < 0):
        base += 3
    # 均线共振
    if (align == "bull" and vote > 0) or (align == "bear" and vote < 0):
        base += 4
    # 主力出货反向 -> 强减分(危险信号)
    if iscore < -30 and vote > 0:
        base -= 10
    # 反转压力高 -> 不确定大,减置信(momentum reverse 维度)
    rev_pressure = None
    if current:
        rev = (current.get("dimensions") or {}).get("reverse") or {}
        rev_pressure = rev.get("score")
    if rev_pressure is not None and rev_pressure >= 55:
        base -= 8
    # 弱信号 -> 压到 flat 区(避免 mid 温水区产出 35% 命中率的方向预测)
    if abs(vote) < _VOTE_BAND:
        base = min(base, 45)
    return int(max(20, min(95, round(base))))


def _strength(confidence: int) -> str:
    if confidence >= 70:
        return "strong"
    if confidence >= 50:
        return "moderate"
    return "weak"


def _horizon_outlooks(vote: float, closes: list[float], direction: str) -> dict:
    """1/2 日展望:1 日看近端动能,2 日(结算窗口)近端斜率与主投票混合。"""
    sl3 = _slope_pct(closes, 3)
    sl5 = _slope_pct(closes, 5)
    # 1d:近 3 日斜率主导(短期动能)
    o1 = _sign_to_dir(sl3 / 1.5)
    # 2d:近 5 日斜率与主投票混合(2 日为结算窗口)
    blend2 = 0.5 * (sl5 / 2.5) + 0.5 * vote
    o2 = _sign_to_dir(blend2)
    return {"1d": o1, "2d": o2}


def _path_from_outlooks(o1: str, o2: str) -> str:
    """2 日日线路径:由 D+1 / D+2 方向组合推断形态。

    先涨后跌(D+1 涨 D+2 跌)/ 先跌后涨 / 单边涨 / 单边跌 / 震荡(含 flat)。
    """
    UP, DOWN, FLAT = _DIR_UP, _DIR_DOWN, _DIR_FLAT
    if o1 == UP and o2 == DOWN:
        return "先涨后跌"
    if o1 == DOWN and o2 == UP:
        return "先跌后涨"
    if o1 == UP and o2 == UP:
        return "单边涨"
    if o1 == DOWN and o2 == DOWN:
        return "单边跌"
    return "震荡"


def _key_signals(current: dict | None, intent: dict, align: str | None,
                 closes: list[float], dimensions: dict | None) -> list[str]:
    """人类可读的关键信号列表(前端 chips 展示)。"""
    sigs: list[str] = []
    if not current:
        return sigs

    state = current.get("state")
    state_map = {"buy": "动能买入信号", "sell": "动能卖出信号",
                 "reduce": "动能减持信号", "hold": "动能中性/持有"}
    if state in state_map:
        sigs.append(state_map[state])

    mdir = current.get("direction")  # accelerating/rising/flat/falling
    mdir_map = {"accelerating": "动量加速", "rising": "动量上行",
                "falling": "动量下行", "flat": "动量走平"}
    if mdir in mdir_map:
        sigs.append(mdir_map[mdir])

    if align == "bull":
        sigs.append("均线多头排列")
    elif align == "bear":
        sigs.append("均线空头排列")

    rsi = current.get("rsi")
    if rsi is not None:
        if rsi >= 72:
            sigs.append(f"RSI 超买({rsi:.0f})")
        elif rsi <= 28:
            sigs.append(f"RSI 超卖({rsi:.0f})")

    # 四维动能:相对大盘强弱
    if dimensions:
        rel = dimensions.get("relative") or {}
        rel_label = rel.get("label") or rel.get("state")
        if isinstance(rel_label, str):
            if "强" in rel_label or "跑赢" in rel_label:
                sigs.append("相对大盘走强")
            elif "弱" in rel_label or "跑输" in rel_label:
                sigs.append("相对大盘走弱")

    # 主力意图
    iscore = intent.get("score", 0) or 0
    ilabel = intent.get("label") or ""
    if iscore >= 30:
        sigs.append("主力偏多介入")
    elif iscore <= -30:
        sigs.append("主力偏空出货")
    # 具体信号
    for key, label in (("accumulation", "主力吸筹"), ("discharge", "主力出货"),
                       ("control", "主力控盘"), ("support", "主力承接")):
        # intent.breakdown 反映贡献,正贡献=该信号偏多
        bd = intent.get("breakdown") or {}
        if bd.get(key, 0) > 0 and key != "discharge":
            sigs.append(label)
        if key == "discharge" and bd.get(key, 0) < 0:
            sigs.append(label)

    # 近端斜率
    sl5 = _slope_pct(closes, 5)
    if sl5 > 3:
        sigs.append(f"近5日涨{sl5:.1f}%")
    elif sl5 < -3:
        sigs.append(f"近5日跌{sl5:.1f}%")

    # 去重保序
    seen, out = set(), []
    for s in sigs:
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


# ── 主入口 ───────────────────────────────────────────────────────────────────
def predict_trend(code: str, name: str, kind: str, bars: list[dict],
                  benchmark_bars: list[dict] | None, date: str,
                  cfg: MomentumConfig | None = None) -> dict | None:
    """对一个标的(指数/板块/个股)做前瞻趋势预测。

    Args:
        code/name: 标的代码与名称。
        kind: index | sector | stock。
        bars: 升序 OHLCV(date/open/high/low/close/volume)。
        benchmark_bars: 基准日 K(大盘或板块基准),无则维度3 退出加权。
        date: 预测日(YYYY-MM-DD)。
        cfg: MomentumConfig,默认 None。

    Returns:
        预测 dict(direction/confidence/strength/outlook_*/key_signals/levels/...);
        bars 不足(<30)返回 None。
    """
    if not bars or len(bars) < 30:
        return None

    momo = compute_momentum(bars, cfg, benchmark_bars=benchmark_bars,
                            benchmark_label="大盘")
    current = momo.get("current")
    if not current:
        return None

    closes = [float(b.get("close") or 0) for b in bars]
    align, _align_detail = _multi_ma_align(closes)
    mf = compute_mainforce(bars)
    intent = mf["intent"]

    direction, vote = _vote_direction(current, intent, align, closes)
    confidence = _confidence(vote, current, intent, align)
    strength = _strength(confidence)
    outlooks = _horizon_outlooks(vote, closes, direction)
    key_signals = _key_signals(current, intent, align, closes,
                               current.get("dimensions"))
    levels = {
        "buy_price": current.get("buy_price"),
        "support": current.get("support"),
        "resistance": current.get("resistance"),
        "target_price": current.get("target_price"),
        "stop_price": current.get("stop_price"),
        "atr": current.get("atr"),
    }

    return {
        "code": code,
        "name": name,
        "kind": kind,
        "date": date,
        "direction": direction,
        "confidence": confidence,
        "strength": strength,
        "vote": round(vote, 3),
        "outlook_1d": outlooks["1d"],
        "outlook_2d": outlooks["2d"],
        "path": _path_from_outlooks(outlooks["1d"], outlooks["2d"]),
        "key_signals": key_signals,
        "levels": levels,
        "score": current.get("score"),
        "rsi": current.get("rsi"),
        "state": current.get("state"),
        "momentum_direction": current.get("direction"),
        "dimensions": current.get("dimensions"),
        "intent": intent,
        "narrative": None,  # AI 研判由 ai_narrative 后填
    }


# ── AI 综合研判(可选增强,降级容错) ──────────────────────────────────────────
async def ai_narrative(forecast: dict, timeout: float = 30.0) -> str:
    """把预测信号合成一段客观研判文字(GLM-5.2,小预算关思考)。

    失败/超时回退模板文案,不抛异常--narrative 永远有值。
    """
    if not forecast:
        return ""
    direction_cn = {"up": "偏多", "down": "偏空", "flat": "震荡"}.get(
        forecast.get("direction"), "震荡")
    tmpl = (
        f"{forecast.get('name') or forecast.get('code')} 未来数日走势{direction_cn},"
        f"置信度 {forecast.get('confidence')}。"
        f"关键信号:{'、'.join(forecast.get('key_signals') or []) or '暂无显著信号'}。"
    )
    try:
        from quantforge.api.ai_client import chat
        system = (
            "你是客观的A股市场技术分析员。基于给定的趋势预测信号,用一段(80-150字)"
            "中文给出综合研判:点明短期方向、关键支撑/阻力位与主要风险。"
            "不得推荐买卖、不得编造信号外的信息。"
        )
        levels = forecast.get("levels") or {}
        user = (
            f"标的:{forecast.get('name') or forecast.get('code')}({forecast.get('kind')})\n"
            f"方向:{forecast.get('direction')} 置信度:{forecast.get('confidence')} "
            f"强度:{forecast.get('strength')}\n"
            f"动量分:{forecast.get('score')} RSI:{forecast.get('rsi')} "
            f"动能状态:{forecast.get('state')}\n"
            f"主力意图:{(forecast.get('intent') or {}).get('label')} "
            f"(意图分:{(forecast.get('intent') or {}).get('score')})\n"
            f"关键信号:{'、'.join(forecast.get('key_signals') or [])}\n"
            f"支撑:{levels.get('support')} 阻力:{levels.get('resistance')}\n"
            f"请给出综合研判。"
        )
        text = await chat(system, user, max_tokens=260, caller="trend",
                          timeout=timeout, disable_reasoning=True)
        text = (text or "").strip()
        return text or tmpl
    except Exception as exc:
        logger.debug(f"trend_engine.ai_narrative 降级: {exc}")
        return tmpl


# ── 自测 ────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import random

    random.seed(11)
    px = 10.0
    bars: list[dict] = []
    for i in range(120):
        drift = 0.05 if i < 80 else -0.03
        px = max(1.0, px * (1 + drift / 10 + random.uniform(-0.015, 0.015)))
        hi = px * (1 + random.uniform(0, 0.02))
        lo = px * (1 - random.uniform(0, 0.02))
        bars.append({
            "date": f"2025-{1 + i // 30:02d}-{1 + i % 30:02d}",
            "open": round(lo + (hi - lo) * random.random(), 2),
            "high": round(hi, 2), "low": round(lo, 2), "close": round(px, 2),
            "volume": int(1e6 * (1 + random.uniform(-0.3, 0.5))),
        })
    fc = predict_trend("SH000001", "测试指数", "index", bars, None, "2025-03-01")
    import json
    print(json.dumps(fc, ensure_ascii=False, indent=2, default=str))
