"""量化策略定义(展示用)。

动态从各模块常量组装「策略是什么」,供前端 /api/quant/strategy 展示。
不重复写死数值,改配置即自动反映。
"""

from __future__ import annotations

import os


def get_strategy_definition() -> dict:
    """返回完整策略定义(信号源/融合/买卖/sizing/T+1/费用/调度/回测说明)。"""
    from quantforge.quant.fusion import (
        DEFAULT_WEIGHTS, _NORM_FLOOR, _CONSENSUS_BONUS, _MAX_CONSENSUS_VOTES,
        _derive_levels,
    )
    from quantforge.quant import paper as _paper
    from quantforge.quant import live as _live
    from quantforge.quant import pipeline as _qp

    # 用一个示例价演示 levels 推导
    demo = _derive_levels(10.0) or {}

    return {
        "name": "quant",
        "title": "多源融合量化决策",
        "summary": "6 源信号采集 -> 加权融合排序 -> 突破买入/止损止盈卖出 -> 落库跟踪测胜率",
        "signal_sources": [
            {"key": k, "weight": w, "label": _SRC_LABELS.get(k, k)}
            for k, w in DEFAULT_WEIGHTS.items()
        ],
        "fusion": {
            "norm_floor": _NORM_FLOOR,
            "consensus_bonus_per_source": _CONSENSUS_BONUS,
            "consensus_votes_cap": _MAX_CONSENSUS_VOTES,
            "note": "归一地板 0.3(被提及即有基线);多源共振每多 1 源 +5% 加成(封顶 6 源)",
        },
        "levels_derive": {
            "buy": "price (突破价=现价)",
            "stop": "price × 0.94 (止损 -6%)",
            "target": "price × 1.12 (目标 +12%)",
            "risk_reward": "2 : 1",
            "demo": demo,
        },
        "buy_rule": {
            "condition": "buy_level ≤ price ≤ buy_level × 1.03",
            "meaning": "突破确认买入,不追涨超 3%",
            "open_only_in_market": True,
        },
        "sell_rules": [
            {"reason": "stop_loss", "condition": "price ≤ stop_price", "price": "stop_price"},
            {"reason": "take_profit", "condition": "price ≥ target_price", "price": "target_price"},
        ],
        "sizing": {
            "method": "风险等额 (risk parity)",
            "formula": "volume = floor((权益 × risk_pct) / (买-止) / LOT) × LOT",
            "risk_pct": _live.RISK_PCT,
            "max_positions": _live.MAX_POSITIONS,
            "max_positions_label": "不限" if _live.MAX_POSITIONS <= 0 else str(_live.MAX_POSITIONS),
            "max_pos_pct": _live.MAX_POS_PCT,
            "max_pos_pct_label": "不限" if _live.MAX_POS_PCT >= 1.0 else f"{_live.MAX_POS_PCT:.0%}",
            "cash_buffer": 0.05,
        },
        "t_plus_1": {
            "enabled": True,
            "rule": "A 股 T+1:当日买入不可当日卖出",
            "mechanism": "按 lot 批次记录买入日期;只卖 date<today 的 lot;FIFO 扣减",
        },
        "fees": {
            "commission_rate": _paper.COMMISSION_RATE,
            "commission_min": _paper.COMMISSION_MIN,
            "stamp_duty": _paper.STAMP_DUTY,
            "stamp_duty_side": "sell only",
            "lot": _paper.LOT,
        },
        "schedule": {
            "pipeline": f"工作日 {_qp._start_hour():02d}:{_qp._start_minute():02d} 自主跑",
            "live_loop": f"盘中每 {_live.POLL_SEC}s 轮询;盘外每 300s 查平仓",
            "settle": "VERIFY_DAILY 16:00 结算 predictions 测胜率",
        },
        "tracking": {
            "pick_strategy": "quant",
            "table": "predictions",
        },
        "backtest_proxy": {
            "note": "复盘(replay)每日重构历史截面重跑选股+精算+融合,K线截断防前视,其后真实K线按止损优先/级别定格结算;线上实盘序列直接结算当日缓存候选",
            "signals": ["screener", "momentum", "trend"],
            "rules_same": True,
        },
        "env_overrides": {
            "QF_QUANT_START_HOUR": os.getenv("QF_QUANT_START_HOUR", "15"),
            "QF_QUANT_TOPN": os.getenv("QF_QUANT_TOPN", "20"),
            "QF_QUANT_MAX_POSITIONS": os.getenv("QF_QUANT_MAX_POSITIONS", "0"),
            "QF_QUANT_MAX_POS_PCT": os.getenv("QF_QUANT_MAX_POS_PCT", "1.0"),
            "QF_QUANT_RISK_PCT": os.getenv("QF_QUANT_RISK_PCT", "0.01"),
        },
    }


_SRC_LABELS = {
    "screener": "选股器(骨干,top50)",
    "momentum": "四维动能",
    "trend": "趋势引擎",
    "capital": "资金/暗盘",
    "market_sig": "市场信号",
    "fundamental": "基本面",
}
