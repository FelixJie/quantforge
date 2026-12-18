"""Bounded executor + hard timeout for external (third-party) blocking fetches.

外部数据源(东财 reportapi / efinance / akshare)在本环境间歇被代理劫持,单请求可挂
数十秒甚至上百秒。直接 ``asyncio.to_thread`` 走默认线程池(app.py lifespan 里调到 64)
时,这些挂起调用会把池子占满,连缓存命中的请求(也要 to_thread 读 sqlite)都排队 →
全站卡(见 app.py:138 注释)。

这里给「外部拉取」一个**独立的有界线程池**(默认 8 worker):即便全部挂死,也只占 8
个线程,用户请求所在的默认池不受影响;再叠加 ``asyncio.wait_for`` 硬超时,调用方不会
干等,可及时降级(返回空 / 陈旧缓存)。

注意:``wait_for`` 超时只取消 await 端,**底层线程仍会跑到 fn 自然返回**(Python 无法
强杀线程)——故 fn 自身仍应尽量带 socket 超时;有界池是最后兜底,把泄漏线程数限制住。
"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

from loguru import logger

# 独立于 asyncio 默认池的有界池:承载所有「外部阻塞拉取」。
# 8 worker 足够覆盖 report_sync(2 并发) + news akshare(1-2) + 偶发研报现拉,留余量。
_EXTERNAL_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="qf-ext")


async def run_external(fn, *args, timeout: float | None = 12.0):
    """在独立有界线程池里跑 ``fn(*args)``。

    - ``timeout`` 为正数:硬超时秒数,超时抛 ``asyncio.TimeoutError``,由调用方降级
      (返回空 / 陈旧缓存)。适用于可能挂死的短拉取(akshare 快讯、单股研报)。
    - ``timeout=None``:不设硬超时,仅借用有界池隔离(适用于 reportapi 全量补灌这类
      合法的长任务——单页已有 socket 超时兜底,整轮可能跑几分钟,不该被硬砍)。

    底层线程无法强杀,wait_for 超时后仍会跑到 fn 自然返回,但被有界池(8 worker)兜住,
    不会外溢到用户请求池。
    """
    loop = asyncio.get_event_loop()
    fut = loop.run_in_executor(_EXTERNAL_EXECUTOR, fn, *args)
    if timeout is None:
        return await fut
    try:
        return await asyncio.wait_for(fut, timeout=timeout)
    except asyncio.TimeoutError:
        name = getattr(fn, "__name__", fn)
        logger.warning(f"run_external timeout after {timeout}s: {name} (thread leaked, bounded)")
        raise
