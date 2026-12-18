"""每日量化决策流水线包。

复用现有引擎(screener / momentum / trend_engine / darkflow / signal_hub /
quarterly / price_surge),收盘后自主运行,落 predictions 表闭环跟踪胜率。

- :func:`run_once` - 跑一遍当日流水线(幂等)。
- :func:`run_forever` - 自主调度主循环(接 app.py lifespan)。
"""

from quantforge.quant.pipeline import run_forever, run_once  # noqa: F401

__all__ = ["run_forever", "run_once"]
