"""僵尸中断自愈补跑：worker 被强杀后，任务应自动落失败记录并重新入队。

回归背景（2026-08-20 线上实例）：uvicorn worker 无声崩溃把进程内 asyncio 产业链
任务连根拔起，既不走 done 也不走 except 兜底；僵尸自愈只删 running 记录，手动 POST
的关键词不在每日清单里，于是报告永缺、无人补跑（5G-A/kw_6ffe80d092）。
"""
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from quantforge.api.routes import research
from quantforge.data.storage import db_cache


KW = "5G-A"


def _stale_running(slug: str, keyword: str, age_sec: int = 3600) -> None:
    """写一条 age_sec 秒未更新（必然僵尸）的 running 记录。"""
    stale_ts = (datetime.now() - timedelta(seconds=age_sec)).isoformat()
    research._RUNNING_TASKS[slug] = {
        "status": "running", "slug": slug, "keyword": keyword,
        "stage": "REDUCE 汇总", "progress": 60,
        "started_at": stale_ts, "updated_at": stale_ts,
    }


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    """把 db_cache 与任务目录都指到临时目录，互不污染真实 data/。

    注意 _conn() 的连接按线程缓存在 db_cache._local.conn --若该线程（pytest 主
    线程）此前已连过真实库，仅改 _DB_PATH 不生效，须同时清掉缓存连接。
    """
    db_path = tmp_path / "cache.db"
    monkeypatch.setattr(db_cache, "_DB_PATH", db_path)
    monkeypatch.setattr(db_cache, "_DB_DIR", tmp_path)
    monkeypatch.delattr(db_cache._local, "conn", raising=False)
    tasks_dir = tmp_path / "industry_tasks"
    tasks_dir.mkdir()
    monkeypatch.setattr(research, "_TASKS_DIR", tasks_dir)
    yield db_path, tasks_dir
    monkeypatch.delattr(db_cache._local, "conn", raising=False)


def test_zombie_clear_records_failure_and_requeues(isolated_db):
    db_path, tasks_dir = isolated_db
    slug = research._slug(KW)

    # 1) 僵尸 running 记录：items() 自愈时应先落 reason=zombie 失败记录再删
    _stale_running(slug, KW)
    research._RUNNING_TASKS.items()
    assert slug not in [s for s, _t in research._RUNNING_TASKS.items()]
    f = research._all_failures().get(slug)
    assert f and f["reason"] == "zombie" and f["keyword"] == KW
    assert f["deaths"] == 1 and f["requeues"] == 0

    # 2) 自愈扫描：无成品文件 -> 重新入队，requeues 计 1
    assert research._recover_zombie_failures() == 1
    q = research._get_queue()
    assert [it["slug"] for it in q] == [slug]
    assert research._all_failures()[slug]["requeues"] == 1

    # 3) 已补跑过（deaths<=requeues）且已在队列：不再重复入队
    assert research._recover_zombie_failures() == 0
    assert len(research._get_queue()) == 1


def test_zombie_requeue_respects_retry_cap(isolated_db):
    _, _ = isolated_db
    slug = research._slug(KW)
    cap = research._ZOMBIE_RETRY_MAX

    for death in range(1, cap + 2):          # 死 cap+1 次，只应补跑 cap 次
        _stale_running(slug, KW)
        research._RUNNING_TASKS.items()      # 触发僵尸自愈（deaths++）
        research._recover_zombie_failures()
        research._dequeue(slug)              # 模拟已出队跑过、又崩了
        f = research._all_failures()[slug]
        assert f["deaths"] == death
        assert f["requeues"] == min(death, cap)
        if death > cap:
            assert research._recover_zombie_failures() == 0  # 超限不再补


def test_done_file_present_clears_failure(isolated_db):
    _, tasks_dir = isolated_db
    slug = research._slug(KW)

    _stale_running(slug, KW)
    research._RUNNING_TASKS.items()
    assert slug in research._all_failures()

    # 强杀发生在成品落盘之后：扫描应视为已完成，清失败记录且不入队
    (tasks_dir / f"{slug}.json").write_text("{}", encoding="utf-8")
    assert research._recover_zombie_failures() == 0
    assert slug not in research._all_failures()
    assert research._get_queue() == []


def test_normal_failure_not_auto_requeued(isolated_db):
    """任务自己抛错的普通失败（reason 非 zombie）不自动重试，避免 LLM 故障时打转。"""
    _, _ = isolated_db
    slug = research._slug(KW)
    research._record_failure(slug, KW, "empty reply from model", stage="MAP")
    assert research._recover_zombie_failures() == 0
    assert research._get_queue() == []


def test_admission_zombie_also_records(isolated_db):
    """_admission_check 路径的僵尸清理同样落失败记录（与 items() 路径一致）。"""
    _, _ = isolated_db
    slug = research._slug(KW)
    _stale_running(slug, KW)
    research._admission_check(slug)          # 应放行（返回 None）并落 zombie 记录
    f = research._all_failures().get(slug)
    assert f and f["reason"] == "zombie"
    research._clear_failure(slug)
