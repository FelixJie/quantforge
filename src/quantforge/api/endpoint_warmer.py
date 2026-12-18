"""端点预热器: 把「首点慢」的懒聚合端点变成后台定时预计算(提前计算提前存储)。

- 只预热纯抓取+计算的数据端点; LLM 生成类(ai-brief / ai-summary / 晨报 / 研报精读)
  一律不自动跑 —— token 成本, 保持用户触发。
- 走 HTTP 自调(127.0.0.1:$QF_INTERNAL_PORT, 默认 8000), 复用真实代码路径与各端点
  自带缓存: 预热命中即续 TTL → 用户任意时刻打开页面都是热数据, 不再吃首次冷拉
  (实测 market-overview 冷 23s / oversold 12s / overheat 7s, 预热后毫秒级)。
- 盘中密集、盘后稀疏; realtime 采样类(涨速)盘后不跑(无意义)。
- 并发上限 4(semaphore), 单请求超时 120s, 失败静默下轮再试。
- QF_NO_ENDPOINT_WARMER=1 关。
"""
import asyncio
import datetime as _dt
import os
import time as _time

from loguru import logger

# (路径, 盘中间隔s, 盘后间隔s | None=盘后不跑) —— 间隔须 ≤ 各端点缓存 TTL,
# 保证缓存永不过期、首点永远命中; 重建成本 <1s 的可放宽。
_WARM_TARGETS: list[tuple[str, int, int | None]] = [
    # ── 首点重灾区(懒聚合, 冷拉 8-23s) ──
    ("/api/market-overview",           120,  600),   # 大盘全景六维评分(冷23s, TTL 90s盘中/15min盘后)
    ("/api/oversold",                 1200, 1200),   # 超跌反弹榜(冷12s, 整榜缓存20min)
    ("/api/overheat",                 1200, 1200),   # 超涨回调榜(冷7s)
    ("/api/lianban/overview",          180,  300),   # 连板总览(盘中60s/盘后300s KV)
    ("/api/sector/fund-flow",          600, 1800),   # 板块资金流(akshare, 10min缓存)
    ("/api/news/flash",                900,  300),   # 快讯双源(3min缓存, 重建<1s)
    # ── 轻量但看板关键(保 5min TTL 常热) ──
    ("/api/home/market-volume-risk",   300,  600),
    ("/api/home/margin",              3600, 3600),   # 两融(双源 ~15s)
    ("/api/home/macro-timeline",      3600, 3600),   # 投资日历(6h缓存)
    ("/api/home/gainers",               60,  600),
    # ── realtime 采样类: 定期自调维持滚动采样基准(盘后不跑) ──
    ("/api/home/speed/stocks?top=15",   60, None),
    ("/api/home/board-speed?kind=industry",  60, None),
    ("/api/home/board-speed?kind=concept",   60, None),
]

_warm_sem = asyncio.Semaphore(4)
_last_run: dict[str, float] = {}
_last_cost: dict[str, float] = {}


def _in_trading(now: "_dt.datetime") -> bool:
    if now.weekday() >= 5:
        return False
    t = now.hour * 60 + now.minute
    return (9 * 60 + 30 <= t <= 11 * 60 + 30) or (13 * 60 <= t <= 15 * 60)


async def _warm(base: str, path: str) -> None:
    async with _warm_sem:
        try:
            import requests

            def _do():
                return requests.get(base + path, timeout=120,
                                    headers={"User-Agent": "qf-endpoint-warmer/1.0"})

            t0 = _time.monotonic()
            r = await asyncio.to_thread(_do)
            cost = _time.monotonic() - t0
            _last_cost[path] = cost
            logger.debug(f"warmer {path} -> {r.status_code} {cost:.1f}s")
        except Exception as exc:      # noqa: BLE001
            logger.debug(f"warmer {path} failed: {exc}")


async def run_forever() -> None:
    if os.getenv("QF_NO_ENDPOINT_WARMER", "") == "1":
        return
    port = os.getenv("QF_INTERNAL_PORT", "8000")
    base = f"http://127.0.0.1:{port}"
    await asyncio.sleep(180)          # 错峰: 让快照/元数据等首批启动重活先跑
    logger.info(f"endpoint_warmer: {len(_WARM_TARGETS)} targets @ {base}")
    while True:
        try:
            trading = _in_trading(_dt.datetime.now())
            for path, t_in, t_out in _WARM_TARGETS:
                itv = t_in if trading else t_out
                if itv is None:
                    continue          # realtime 类盘后无意义
                if _time.monotonic() - _last_run.get(path, 0.0) < itv:
                    continue
                _last_run[path] = _time.monotonic()
                asyncio.create_task(_warm(base, path))
        except Exception as exc:      # noqa: BLE001
            logger.debug(f"endpoint_warmer tick: {exc}")
        await asyncio.sleep(20)


def status() -> dict:
    """预热状态(调试/管理页可用): 各目标最近一次耗时。"""
    return {"targets": len(_WARM_TARGETS),
            "last_cost": dict(sorted(_last_cost.items()))}
