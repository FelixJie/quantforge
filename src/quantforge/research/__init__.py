"""Quantitative factor research workbench.

把散落的 factor/ 组件串成一条因子研究流水线: 取数 -> 算因子 -> 前瞻收益 ->
IC / 分层回测 / 衰减 / 相关性 -> HTML 报告。
"""

from quantforge.research.layered import LayeredResult, layered_backtest

__all__ = ["LayeredResult", "layered_backtest"]
