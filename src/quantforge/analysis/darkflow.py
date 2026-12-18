"""Dark-flow (暗盘资金) detection - 等量手数拆单识别, rule-based, explainable.

纯计算模块:无 IO、无网络。输入当日逐笔成交,输出「主力拆单」嫌疑判定与
暗盘资金流重建。

核心原理
--------
机构分单时, 大额订单拆成若干**等手数**子单(如 2 万手拆 4 次 × 5000 手),
子单手数必然一致 -- 这是「分单」无法避免的指纹。按 ``(方向, 手数)`` 聚类逐笔,
同一手数同方向反复出现即拆单嫌疑, 累计其金额为暗盘资金。

四维口径(互斥, 不重复计入)
------------------------
- **明盘** = 非拆单的大单+超大单(单笔金额 ≥ ``mid_max``=20 万)主动买卖
  -- 主力直接出击, 可见。
- **暗盘** = 等量拆单组的**全部**金额(组内不论单笔大小, 按方向分流入/流出)
  -- 主力分单隐藏意图。
- 零散中小单(非拆单组的中小单)-- 散户随机, 不计入四维。

与 ``mainforce`` 的关系: mainforce 看日级量价+净额背离(粗, 可回测全市场);
darkflow 看当日逐笔手数聚类(细, 能定位拆单手数, 但只有当日、不可回测)。

数据源约束(实测):
  - mootdx ``transactions`` 返回 ``[time, price, vol, buyorsell, volume]``,
    ``buyorsell`` 0=主动卖 / 1=主动买 / 其它=中性(跳过)。
  - 单笔金额 = price * vol * 100(vol 单位: 手=100 股)。
  - 手数匹配为精确相等; 若机构拆单手数有微小浮动(4999/5000/5001), 可调
    ``vol_bucket`` 做手数分桶容错(0=精确)。

Self-test:
    python3.13 -m quantforge.analysis.darkflow
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass


# ── Config ───────────────────────────────────────────────────────────────────

@dataclass
class DarkFlowConfig:
    """等量拆单判定的可调阈值。

    判定逻辑(逐笔 -> (方向,手数) 聚类 -> 拆单组 -> 四维)::

        分档  : 单笔 amt=price*vol*100; is_big = amt >= mid_max(20万)
        聚类  : 按 (方向 buy/sell, 手数 vol) 分组, 累计 count/total_amt/big_amt
        拆单组: count >= min_repeat 且 total_amt >= min_group_amt
        四维  : dark_in/out  = 拆单组总金额(按方向)
                bright_in/out= 非拆单组的 big_amt(大单+超大单, 按方向)
        校验  : visible_main(全部大单净额) vs 东财 main_net 一致性 < consistency_low -> 降级
    """
    mid_max: float = 2e5            # ≥此值视为大单(明盘口径: 大单+超大单)
    small_max: float = 4e4         # 单笔<此值为散户小单; 拆单组平均单笔需≥此值(过滤散户噪声)
    min_repeat: int = 3             # 同手数同方向最少出现次数(拆单指纹)
    min_group_amt: float = 5e5      # 拆单组最小总金额(元), 过滤散户高频小单巧合
    vol_bucket: int = 0             # 手数分桶容错(0=精确; >0=按此手数取整, 如 100)
    # 等级阈值
    dark_ratio_high: float = 0.05   # |dark_ratio| ≥ 5% 且组数 ≥ min_groups_high -> 高
    dark_ratio_mid: float = 0.02     # |dark_ratio| ≥ 2% 或组数 ≥ 1 -> 中
    min_groups_high: int = 3        # 触发"高"所需拆单组数
    consistency_low: float = 0.7    # 还原 vs 东财一致性低于此值 -> 降级(逐笔可能不全)
    min_ticks_confident: int = 5000 # 低于此且无东财校验 -> 标注样本可能不全


# ── Helpers ──────────────────────────────────────────────────────────────────

def _safe(v) -> float | None:
    """Return a JSON-safe float (None for NaN/inf)."""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def _round(v, n: int = 2):
    f = _safe(v)
    return None if f is None else round(f, n)


def _empty(msg: str) -> dict:
    return {"detected": False, "level": "低", "score": 0,
            "reasons": [], "msg": msg, "metrics": {},
            "flow4": {"dark_in": 0, "dark_out": 0,
                      "bright_in": 0, "bright_out": 0,
                      "dark_net": 0, "bright_net": 0},
            "top_windows": []}


def _fmt_amt(v: float | None) -> str:
    """金额自适应格式化:≥1亿用亿,≥1万用万,否则元。"""
    if v is None:
        return "N/A"
    a = abs(v)
    if a >= 1e8:
        return f"{v/1e8:.2f}亿"
    if a >= 1e4:
        return f"{v/1e4:.1f}万"
    return f"{v:.0f}元"


def _bucket_vol(vol: float, cfg: DarkFlowConfig) -> float:
    """手数分桶: vol_bucket=0 精确, >0 按 bucket 取整容错。"""
    if cfg.vol_bucket <= 0:
        return vol
    return math.floor(vol / cfg.vol_bucket) * cfg.vol_bucket


# ── Core ─────────────────────────────────────────────────────────────────────

def detect_darkflow(ticks: list[dict], cfg: DarkFlowConfig | None = None,
                    context: dict | None = None) -> dict:
    """对当日逐笔判定「主力等量拆单」嫌疑。

    Args:
        ticks: 逐笔 dicts(keys ``time/price/vol/buyorsell``)。``buyorsell``
              1=主动买, 0=主动卖, 其它跳过。
        cfg: 可选 DarkFlowConfig。
        context: 可选日级上下文, keys:
            ``amount`` 当日成交额(元, 算 dark_ratio);
            ``main_net_eastmoney`` 东财主力净流入(元, 一致性校验);
            ``realtime`` 是否盘中未收盘; ``truncated`` 逐笔是否截断。

    Returns:
        dict: ``detected/level/score/reasons/msg/metrics/flow4/top_windows``。
              ``flow4`` 为四维(暗盘/明盘 流入流出); ``top_windows`` 为前 3 拆单组。
    """
    cfg = cfg or DarkFlowConfig()
    ctx = context or {}
    if not ticks:
        return _empty("无逐笔数据,无法分析暗盘")

    # ── 按 (方向, 手数) 聚类 ─────────────────────────────────────────────
    # groups[(dir, vol)] = {count, total_amt, big_amt, first_time}
    groups: dict[tuple, dict] = defaultdict(lambda: {
        "count": 0, "total_amt": 0.0, "big_amt": 0.0, "first_time": None,
    })
    valid = 0
    visible_main = 0.0  # 全部大单+超大单净额(signed), 用于一致性校验
    for t in ticks:
        price = _safe(t.get("price"))
        vol = _safe(t.get("vol"))
        if price is None or vol is None or price <= 0 or vol <= 0:
            continue
        bs = t.get("buyorsell")
        if bs == 1:
            d = "buy"
            sign = 1
        elif bs == 0:
            d = "sell"
            sign = -1
        else:
            continue  # 中性/未知方向, 跳过
        amt = price * vol * 100.0
        is_big = amt >= cfg.mid_max
        key = (d, _bucket_vol(vol, cfg))
        g = groups[key]
        g["count"] += 1
        g["total_amt"] += amt
        if is_big:
            g["big_amt"] += amt
            visible_main += sign * amt
        if g["first_time"] is None:
            g["first_time"] = t.get("time")
        valid += 1

    if not valid:
        return _empty("逐笔无有效主动买卖方向(可能为历史/中性数据)")

    # ── 识别拆单组: 同手数同方向 ≥ min_repeat 且组金额 ≥ min_group_amt ─────
    split_vols: dict[str, set] = {"buy": set(), "sell": set()}
    split_groups: list[dict] = []
    for (d, vol), g in groups.items():
        avg_amt = g["total_amt"] / g["count"]
        if (g["count"] >= cfg.min_repeat and g["total_amt"] >= cfg.min_group_amt
                and avg_amt >= cfg.small_max):
            split_vols[d].add(vol)
            split_groups.append({"dir": d, "vol": vol, "count": g["count"],
                                 "amt": g["total_amt"], "big_amt": g["big_amt"],
                                 "first_time": g["first_time"]})

    # ── 四维(互斥)──────────────────────────────────────────────────────
    # 暗盘 = 拆单组全部金额(按方向); 明盘 = 非拆单组的大单+超大单(按方向)
    dark_in = sum(g["amt"] for g in split_groups if g["dir"] == "buy")
    dark_out = sum(g["amt"] for g in split_groups if g["dir"] == "sell")
    bright_in = sum(g["big_amt"] for (d, vol), g in groups.items()
                    if d == "buy" and vol not in split_vols["buy"])
    bright_out = sum(g["big_amt"] for (d, vol), g in groups.items()
                     if d == "sell" and vol not in split_vols["sell"])

    dark_net = dark_in - dark_out
    amount = _safe(ctx.get("amount"))
    dark_ratio = (dark_net / amount) if (amount and amount > 0) else None

    # 一致性校验: 逐笔还原 visible_main vs 东财 main_net
    em_main = _safe(ctx.get("main_net_eastmoney"))
    consistency: float | None = None
    if em_main is not None:
        denom = max(abs(em_main), abs(visible_main), 1.0)
        consistency = 1.0 - abs(visible_main - em_main) / denom
        if consistency < 0:
            consistency = 0.0

    # ── 诊断 ───────────────────────────────────────────────────────────
    n_groups = len(split_groups)
    detected = n_groups >= 1
    split_sorted = sorted(split_groups, key=lambda g: g["amt"], reverse=True)
    peak = split_sorted[0] if split_sorted else None
    top_windows = [{
        "vol": g["vol"], "dir": g["dir"], "count": g["count"],
        "amt": _round(g["amt"], 0),
    } for g in split_sorted[:3]]

    # 评分
    score = 0
    if dark_ratio is not None:
        if abs(dark_ratio) >= cfg.dark_ratio_high and n_groups >= cfg.min_groups_high:
            score += 55
        elif abs(dark_ratio) >= cfg.dark_ratio_mid or n_groups >= 1:
            score += 30
    else:
        if n_groups >= cfg.min_groups_high:
            score += 40
        elif n_groups >= 1:
            score += 25
    if n_groups >= cfg.min_groups_high:
        score += 15
    if n_groups >= 6:
        score = min(100, score + 10)
    if consistency is not None and consistency >= 0.85:
        score = min(100, score + 10)
    if ctx.get("truncated"):
        score = max(0, score - 10)
    score = max(0, min(100, score))

    strong = (n_groups >= cfg.min_groups_high and
              (dark_ratio is None or abs(dark_ratio) >= cfg.dark_ratio_mid))
    cap_mid = (consistency is not None and consistency < cfg.consistency_low)

    # reasons
    reasons: list[dict] = []
    if n_groups >= 1:
        reasons.append({"type": "split_groups", "value": n_groups,
                        "msg": f"命中 {n_groups} 个等量拆单组"})
    if dark_ratio is not None:
        reasons.append({"type": "dark_ratio", "value": _round(dark_ratio, 4),
                        "msg": f"暗盘净额占当日成交额 {dark_ratio*100:.2f}%"})
    if peak is not None:
        dir_cn = "吃货" if peak["dir"] == "buy" else "出货"
        reasons.append({"type": "peak", "value": _round(peak["amt"], 0),
                        "msg": (f"最强拆单 {peak['vol']:.0f}手×{peak['count']}次,"
                                f"方向{dir_cn},金额 {_fmt_amt(peak['amt'])}")})
    if consistency is not None and consistency < cfg.consistency_low:
        reasons.append({"type": "consistency", "value": _round(consistency, 2),
                        "msg": f"逐笔还原与东财主力净额一致性仅 {consistency*100:.0f}%,逐笔可能不全"})
    elif consistency is None and valid < cfg.min_ticks_confident:
        reasons.append({"type": "sample_size", "value": valid,
                        "msg": f"逐笔仅 {valid} 笔(TDX免费源可能非全量),结果供参考"})
    if ctx.get("truncated"):
        reasons.append({"type": "truncated", "value": None,
                        "msg": "逐笔达分页上限,可能截断,结果供参考"})

    # level / msg
    if not detected:
        level = "低"
        msg = "未检测到等量拆单迹象"
    else:
        if strong and score >= 60 and not cap_mid:
            level = "高"
        elif score >= 40:
            level = "中" if cap_mid else ("高" if strong else "中")
        else:
            level = "低"
        rt = "(盘中实时,未收盘)" if ctx.get("realtime") else ""
        if dark_net > 0:
            tag = "✅ 等量拆单吃货" if level == "高" else "🟡 拆单吃货迹象"
            msg = (f"{tag}:暗盘净流入 {_fmt_amt(dark_net)},"
                   f"{n_groups} 组同手数主动买{rt}")
        else:
            tag = "⚠️ 等量拆单出货" if level == "高" else "🟠 拆单出货迹象"
            msg = (f"{tag}:暗盘净流出 {_fmt_amt(abs(dark_net))},"
                   f"{n_groups} 组同手数主动卖{rt}")
        if cap_mid:
            msg += "(逐笔可能不全,已降级)"

    metrics = {
        "dark_net": _round(dark_net, 0),
        "dark_windows": n_groups,   # 保留 key 名, 实为拆单组数
        "dark_ratio": _round(dark_ratio, 4),
        "visible_main": _round(visible_main, 0),
        "eastmoney_main": _round(em_main, 0),
        "consistency": _round(consistency, 2),
        "peak_window": ({"vol": peak["vol"], "dir": peak["dir"],
                         "count": peak["count"], "net": _round(peak["amt"], 0)}
                        if peak else None),
        "realtime": bool(ctx.get("realtime")),
        "truncated": bool(ctx.get("truncated")),
        "tick_count": valid,
    }

    return {
        "detected": detected,
        "level": level,
        "score": _round(score, 0),
        "reasons": reasons,
        "msg": msg,
        "metrics": metrics,
        "flow4": {
            "dark_in": _round(dark_in, 0),
            "dark_out": _round(dark_out, 0),
            "bright_in": _round(bright_in, 0),
            "bright_out": _round(bright_out, 0),
            "dark_net": _round(dark_in - dark_out, 0),
            "bright_net": _round(bright_in - bright_out, 0),
        },
        "top_windows": top_windows,
    }


# ── Self-test ────────────────────────────────────────────────────────────────

def _mk_tick(time: str, price: float, vol: int, buyorsell: int) -> dict:
    return {"time": time, "price": price, "vol": vol, "buyorsell": buyorsell}


if __name__ == "__main__":
    import json

    # 场景A: 等量拆单吃货 -- vol=100手(amt=10万,中小单)主动买, 重复6次(组60万≥50万)
    # 机构把 600 手拆 6×100手 隐藏; 价格微升
    ticksA = [_mk_tick(f"10:0{i}", 10.00 + i * 0.01, 100, 1) for i in range(6)]
    amtA = sum(t["price"] * t["vol"] * 100 for t in ticksA)
    resA = detect_darkflow(ticksA, context={"amount": amtA, "main_net_eastmoney": 0})
    print("场景A 等量拆单吃货:", json.dumps(resA, ensure_ascii=False, indent=2))
    assert resA["detected"], "应触发拆单"
    assert resA["metrics"]["dark_net"] > 0, "应为净流入"
    f4a = resA["flow4"]
    assert f4a["dark_in"] > 0 and f4a["dark_out"] == 0, "场景A应有暗盘流入无流出"
    assert f4a["bright_in"] == 0, "场景A全中小单,明盘应为0"
    print("场景A flow4:", json.dumps(f4a, ensure_ascii=False))

    # 场景B: 大单直接出击 -- vol=10000手(amt=1000万,超大单)只1次, 非拆单 -> 明盘
    ticksB = [_mk_tick("10:00", 10.00, 10000, 1)]
    amtB = sum(t["price"] * t["vol"] * 100 for t in ticksB)
    resB = detect_darkflow(ticksB, context={"amount": amtB, "main_net_eastmoney": 0})
    print("场景B 大单直接出击:", json.dumps(resB, ensure_ascii=False, indent=2))
    assert not resB["detected"], "单笔大单非拆单,不应触发"
    f4b = resB["flow4"]
    assert f4b["bright_in"] > 0, "场景B大单主动买,明盘流入应>0"
    assert f4b["dark_in"] == 0, "场景B无拆单,dark_in应为0"
    print("场景B flow4:", json.dumps(f4b, ensure_ascii=False))

    # 场景C: 等量拆单出货 -- vol=100手主动卖, 重复6次 -> 暗盘流出
    ticksC = [_mk_tick(f"14:0{i}", 10.00 - i * 0.01, 100, 0) for i in range(6)]
    amtC = sum(t["price"] * t["vol"] * 100 for t in ticksC)
    resC = detect_darkflow(ticksC, context={"amount": amtC, "main_net_eastmoney": 0})
    print("场景C 等量拆单出货:", json.dumps(resC, ensure_ascii=False, indent=2))
    assert resC["detected"], "应触发拆单出货"
    assert resC["metrics"]["dark_net"] < 0, "应为净流出"
    f4c = resC["flow4"]
    assert f4c["dark_out"] > 0 and f4c["dark_in"] == 0, "场景C应有暗盘流出无流入"
    print("场景C flow4:", json.dumps(f4c, ensure_ascii=False))

    # 场景D: 逐笔不全(还原 visible_main 与东财严重背离)-> 一致性低, 降级
    # 复用场景A逐笔(visible_main=0), 但东财 main_net 给 5亿 -> 一致性≈0
    resD = detect_darkflow(ticksA, context={"amount": amtA, "main_net_eastmoney": 5e8})
    print("场景D 逐笔不全降级:", json.dumps(resD, ensure_ascii=False, indent=2))
    assert resD["metrics"]["consistency"] is not None
    assert resD["metrics"]["consistency"] < 0.7, "一致性应低"
    assert resD["level"] != "高", "一致性低应封顶中级"

    # 场景E: 空逐笔 -> 友好降级
    resE = detect_darkflow([])
    assert not resE["detected"] and "无逐笔" in resE["msg"]
    print("场景E 空逐笔降级 OK")

    print("OK")
