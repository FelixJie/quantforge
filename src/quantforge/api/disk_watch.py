"""磁盘巡检：防「磁盘写满 → SQLite 全写失败 → worker 起不来 → 全站崩」重演。

2026-09-08 事故根因：research_pdfs 缓存无清理机制堆 17G 把 40G 盘写满，
SQLite 全部写入报 "database or disk is full"，uvicorn worker 重启失败后
父进程以 status=0 退出，服务停摆 1h49m。

每轮（默认 1h，环境变量 QF_DISK_WATCH_INTERVAL 秒可调，下限 60s）：
- 检查数据所在分区的使用率：>=85% WARNING、>=90% ERROR 告警落 journal；
- 达到阈值时顺手清理 research_pdfs 下超龄的 .pdf/.part 残留（正常路径已
  「抽取即删」，残留 = 进程中途被杀的漏网文件），给运维留出处置窗口。

leader worker 内运行；QF_NO_DISK_WATCH=1 关闭。
"""

import asyncio
import os
import shutil
import time
from pathlib import Path

from loguru import logger

_LIB_DIR = Path("data/cache/research_pdfs")
_WARN_PCT = 85.0
_CRIT_PCT = 90.0
# 正常路径抽取完即删；超过 1 天仍存在的 .pdf/.part 都按漏网残留清理。
_MAX_PDF_AGE_DAYS = 1.0


def cleanup_pdf_leftovers() -> int:
    """删 research_pdfs 下超龄 .pdf/.part 残留，返回删除数。"""
    removed = 0
    cutoff = time.time() - _MAX_PDF_AGE_DAYS * 86400
    try:
        files = list(_LIB_DIR.glob("*.pdf")) + list(_LIB_DIR.glob("*.part"))
    except Exception:
        return 0
    for f in files:
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink(missing_ok=True)
                removed += 1
        except Exception:
            continue
    return removed


def check_once() -> float:
    """检查磁盘使用率并按阈值告警/清理，返回使用率百分比。"""
    target = _LIB_DIR if _LIB_DIR.is_dir() else Path(".")
    try:
        u = shutil.disk_usage(str(target))
    except Exception as e:
        logger.warning(f"disk_watch: disk_usage failed: {e}")
        return -1.0
    pct = u.used / u.total * 100.0
    free_gib = u.free / 2**30
    if pct >= _CRIT_PCT:
        removed = cleanup_pdf_leftovers()
        logger.error(
            f"disk_watch: CRIT 磁盘使用率 {pct:.1f}% >= {_CRIT_PCT:.0f}%"
            f"（剩余 {free_gib:.1f}GiB），已清理 research_pdfs 残留 {removed} 个；"
            f"请尽快人工排查大文件，避免 SQLite 写满全站崩（2026-09-08 事故）"
        )
    elif pct >= _WARN_PCT:
        removed = cleanup_pdf_leftovers()
        logger.warning(
            f"disk_watch: 磁盘使用率 {pct:.1f}% >= {_WARN_PCT:.0f}%"
            f"（剩余 {free_gib:.1f}GiB），已清理 research_pdfs 残留 {removed} 个"
        )
    else:
        logger.debug(f"disk_watch: 磁盘使用率 {pct:.1f}% 正常")
    return pct


async def run_forever() -> None:
    try:
        interval = float(os.getenv("QF_DISK_WATCH_INTERVAL", "3600") or 3600)
    except ValueError:
        interval = 3600.0
    interval = max(60.0, interval)
    while True:
        try:
            await asyncio.to_thread(check_once)
        except Exception as e:
            logger.warning(f"disk_watch: check failed: {e}")
        await asyncio.sleep(interval)
