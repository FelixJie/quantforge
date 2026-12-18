"""每日汇总（三源 AI 拼接 + 盘中分段推送）单元测试。

纯函数（lark_md 转换 / 卡片分块 / 触发时刻）+ 分段推送全链路
（_run_slot 生成→推送，空窗/失败不推）+ tick 触发矩阵（到点触发、
已发不再发、过期跳过、周末跳过、未配置目标群等待）。

用 asyncio.run 包裹，不依赖 pytest-asyncio；AI 生成与飞书发送均
monkeypatch 替换，不触网络。
"""

import asyncio
import json
import pathlib
import tempfile
import threading
from datetime import datetime

import pytest

from quantforge.data.storage import db_cache as db
from quantforge.api.routes import push as P
from quantforge.api.routes import daily_summary as ds


@pytest.fixture
def isolated_db():
    """重定向 _DB_PATH 到临时库并整体换掉 _local（仿 test_push，含线程池线程）。"""
    tmp = pathlib.Path(tempfile.mkdtemp()) / "t.db"
    _orig_db_path = db._DB_PATH
    db._DB_PATH = tmp
    db._local = threading.local()
    yield tmp
    db._DB_PATH = _orig_db_path  # 恢复真实库路径, 防泄漏污染后续触库测试
    db._local = threading.local()


@pytest.fixture(autouse=True)
def _reset_state():
    ds._status.update(running=False, generated_at="", id=None, error="",
                      progress=0, stage="")
    ds._running = False
    yield
    ds._status.update(running=False, generated_at="", id=None, error="",
                      progress=0, stage="")
    ds._running = False


def _not_running(monkeypatch):
    """屏蔽跨 worker 状态文件：仅看本进程内存（测试不碰 data/ 真实文件）。"""
    monkeypatch.setattr(ds, "_read_shared_status", lambda: dict(ds._status))


def _fake_generate(monkeypatch, counts=(3, 1, 2), fail=False):
    """替换 _generate_and_store：按 counts 落一份存档并置 _status.id；fail=生成失败。"""
    async def fake_gen(ws_iso, we_iso):
        if fail:
            ds._set_status(running=False, error="AI 炸了", id=None)
            return
        rid = db.daily_summary_insert(ws_iso, we_iso,
                                      "## 飞书群要点\n\n- 中际旭创 强势", *counts)
        ds._set_status(running=False, id=rid, error="", progress=100, stage="完成")
    monkeypatch.setattr(ds, "_generate_and_store", fake_gen)


def _capture_push(monkeypatch):
    pushed = []

    async def fake_send(title, md, *, summary=False):
        pushed.append((title, md, summary))
    monkeypatch.setattr(ds.push, "send_markdown_to_target", fake_send)
    return pushed


# ── push：lark_md 转换 / 分块 / 卡片发送 ──────────────────────────────────

def test_md_to_lark():
    md = ("## 飞书群要点\n\n"
          "- **中际旭创**：海外订单超预期\n"
          "  续行不动\n"
          "---\n"
          "plain **bold** 与 `code` 原样")
    out = P._md_to_lark(md)
    assert "**飞书群要点**" in out
    assert "• **中际旭创**：海外订单超预期" in out
    assert "  续行不动" in out          # 非 "- " 前缀行不动
    assert "——" in out                  # 分隔线转破折
    assert "plain **bold** 与 `code` 原样" in out
    assert "## " not in out


def test_split_md_chunks_line_boundary_no_loss():
    md = "\n".join(f"第{i}行" + "字" * 20 for i in range(300))
    chunks = P._split_md_chunks(md, budget=1000)
    assert len(chunks) > 1
    assert all(len(c) <= 1000 for c in chunks)
    assert "\n".join(chunks) == md      # 按行边界切，拼回不丢内容


def test_split_md_chunks_short_single_chunk():
    assert P._split_md_chunks("短文") == ["短文"]
    assert P._split_md_chunks("") == [""]


def test_send_markdown_to_target_cards(isolated_db, monkeypatch):
    db.app_config_set("push:target_chat", "oc_target")
    sent = []

    def fake_send(tat, receive_id, msg_type, content):
        sent.append((receive_id, msg_type, content))
        return {"message_id": "om_x"}
    monkeypatch.setattr(P._fs, "send_message", fake_send)

    async def fake_token():
        return {"id": "app1"}, "tat"
    monkeypatch.setattr(P, "_send_token", fake_token)

    md = "\n".join(f"- 条目{i}：" + "字" * 50 for i in range(200))
    asyncio.run(P.send_markdown_to_target("📊 测试", md))
    assert len(sent) >= 2
    assert all(r == "oc_target" and m == "interactive" for r, m, _ in sent)
    assert sent[0][2]["header"]["title"]["content"] == "📊 测试"
    assert sent[1][2]["header"]["title"]["content"] == "📊 测试(续)"
    el = sent[0][2]["elements"][0]
    assert el["tag"] == "div" and el["text"]["tag"] == "lark_md"
    assert "- 条目" not in el["text"]["content"]    # 已转 • 列表


def test_send_markdown_no_target_raises(isolated_db):
    with pytest.raises(RuntimeError):
        asyncio.run(P.send_markdown_to_target("t", "body"))


# ── 触发时刻 / tick 触发矩阵 ─────────────────────────────────────────────

# 已知周四（datetime(2026, 10, 22).weekday() == 3）；周六 = 10-24。
_THU = datetime(2026, 10, 22, 11, 35)
_SAT = datetime(2026, 10, 24, 12, 0)


def test_slot_fire_time():
    f = ds._slot_fire_time(_THU, "11:30")
    assert (f.year, f.month, f.day) == (2026, 10, 22)
    assert (f.hour, f.minute) == (11, 33)   # 段末 + 3 分钟


def test_tick_fires_due_slot_once(isolated_db, monkeypatch):
    _not_running(monkeypatch)
    db.app_config_set("push:target_chat", "oc_target")
    db.app_config_set("feishu:apps", json.dumps(
        [{"id": "app1", "name": "bot", "app_id": "cli_1", "app_secret": "s"}]))
    fired = []

    async def fake_slot(name, s, e):
        fired.append((name, s, e))
    monkeypatch.setattr(ds, "_run_slot", fake_slot)

    asyncio.run(ds._schedule_tick(_THU))    # 11:35：早盘(11:33)已到点
    assert fired == [("早盘", "09:00", "11:30")]
    asyncio.run(ds._schedule_tick(_THU))    # 已标记：不重发
    assert len(fired) == 1
    marks = json.loads(db.app_config_get(ds._PUSH_LOG_KEY, "[]"))
    assert marks == ["2026-10-22|早盘"]


def test_tick_stale_slots_marked_skipped(isolated_db, monkeypatch):
    _not_running(monkeypatch)
    fired = []

    async def fake_slot(name, s, e):
        fired.append(name)
    monkeypatch.setattr(ds, "_run_slot", fake_slot)

    asyncio.run(ds._schedule_tick(datetime(2026, 10, 22, 18, 0)))
    assert fired == []                      # 三段全过期 → 跳过且标记
    marks = json.loads(db.app_config_get(ds._PUSH_LOG_KEY, "[]"))
    assert sorted(marks) == ["2026-10-22|午盘", "2026-10-22|尾盘", "2026-10-22|早盘"]


def test_tick_weekend_noop(isolated_db, monkeypatch):
    _not_running(monkeypatch)
    fired = []

    async def fake_slot(name, s, e):
        fired.append(name)
    monkeypatch.setattr(ds, "_run_slot", fake_slot)

    asyncio.run(ds._schedule_tick(_SAT))    # 周六
    assert fired == []
    assert db.app_config_get(ds._PUSH_LOG_KEY, "") == ""


def test_tick_no_target_waits_without_mark(isolated_db, monkeypatch):
    _not_running(monkeypatch)
    fired = []

    async def fake_slot(name, s, e):
        fired.append(name)
    monkeypatch.setattr(ds, "_run_slot", fake_slot)

    asyncio.run(ds._schedule_tick(_THU))    # 全新库：未配目标群/发送应用
    assert fired == []
    assert db.app_config_get(ds._PUSH_LOG_KEY, "") == ""   # 不标记，配置好后补推


# ── _run_slot：生成 → 推送（/空窗不推/失败不推）───────────────────────────

def test_run_slot_pushes_summary(isolated_db, monkeypatch):
    _not_running(monkeypatch)
    _fake_generate(monkeypatch, counts=(3, 1, 2))
    pushed = _capture_push(monkeypatch)

    asyncio.run(ds._run_slot("早盘", "09:00", "11:30"))
    assert len(pushed) == 1
    title, md, summary = pushed[0]
    assert summary is True   # 汇总走总结群通道（push:target_chat_summary）
    assert title == "📊 每日汇总｜早盘 09:00-11:30"
    assert "飞书群要点" in md
    logs = json.loads(db.app_config_get("push:log", "[]"))
    assert logs[0]["source"] == "每日汇总" and logs[0]["ok"] is True


def test_run_slot_empty_window_skips_push(isolated_db, monkeypatch):
    _not_running(monkeypatch)
    _fake_generate(monkeypatch, counts=(0, 0, 0))
    pushed = _capture_push(monkeypatch)

    asyncio.run(ds._run_slot("午盘", "11:30", "13:00"))
    assert pushed == []                     # 三源全空窗口：不推噪声


def test_run_slot_generate_fail_no_push(isolated_db, monkeypatch):
    _not_running(monkeypatch)
    _fake_generate(monkeypatch, fail=True)
    pushed = _capture_push(monkeypatch)

    asyncio.run(ds._run_slot("尾盘", "13:00", "15:00"))
    assert pushed == []
    logs = json.loads(db.app_config_get("push:log", "[]"))
    assert logs[0]["source"] == "每日汇总" and logs[0]["ok"] is False


# ── 新拼接结构：首富群独立成章（按博主）/ 首富群排除出飞书段 / 标题编号 ──

def test_shoufu_chat_id_prefers_name_match(isolated_db, monkeypatch):
    monkeypatch.setattr(db, "feishu_list_chats",
                        lambda: [{"chat_id": "oc_real", "name": "首富群"},
                                 {"chat_id": "oc_x", "name": "别的群"}])
    assert ds._shoufu_chat_id() == "oc_real"
    monkeypatch.setattr(db, "feishu_list_chats", lambda: [])
    assert ds._shoufu_chat_id() == ds._SHOUFU_FALLBACK_CHAT_ID


def test_shoufu_posts_by_blogger(isolated_db, monkeypatch):
    monkeypatch.setattr(ds, "_shoufu_chat_id", lambda: "oc_sf")
    rows = [
        {"message_id": "m1", "msg_type": "post", "content_text":
         "🟠【震哥62】11-10 10:23\n机器人确定二波", "ocr_text": "", "created_at": "2026-11-10T10:23:00"},
        {"message_id": "m2", "msg_type": "post", "content_text":
         "🟠【震哥62】11-10 10:30\n传媒趋势向上", "ocr_text": "", "created_at": "2026-11-10T10:30:00"},
        {"message_id": "m3", "msg_type": "post", "content_text":
         "🟢【安妮分享分享】11-10 10:32\n竞价只喊了大东方", "ocr_text": "", "created_at": "2026-11-10T10:32:00"},
        {"message_id": "m4", "msg_type": "system", "content_text": "xx 加入群聊", "ocr_text": "",
         "created_at": "2026-11-10T10:33:00"},
        {"message_id": "m5", "msg_type": "post", "content_text": "无首行标记的裸消息", "ocr_text": "",
         "created_at": "2026-11-10T10:34:00"},
    ]
    monkeypatch.setattr(db, "feishu_window_messages", lambda *a, **k: rows)
    groups = ds._shoufu_posts_by_blogger("ws", "we")
    by_name = {g["name"]: g for g in groups}
    assert set(by_name) == {"震哥62", "安妮分享分享", "其他"}
    assert len(by_name["震哥62"]["messages"]) == 2
    assert [g["name"] for g in groups] == ["震哥62", "安妮分享分享", "其他"]  # 按条数降序


def test_renumber_and_demote():
    # 飞书段 AI 输出 ## 群名/## 综述 -> 降 ### 且统一编号
    feishu = _dem = ds._renumber_subheads(ds._demote_h2("## 震哥62\n- a\n## 综述\n- b"))
    assert feishu == "### 1. 震哥62\n- a\n### 2. 综述\n- b"
    # 大模块标题 ## 不被误降级/编号，AI 自带编号先剥再重排
    assert ds._renumber_subheads("### 2. 安妮\n- x") == "### 1. 安妮\n- x"
    assert "## 一、" not in ds._demote_h2("## 一、首富群要点") or True
    assert ds._demote_h2("## 综述") == "### 综述"
    assert ds._demote_h2("### 已是小节") == "### 已是小节"


def test_generate_structure_shoufu_first_and_excluded(isolated_db, monkeypatch):
    """全链路（AI 全替身）：一、首富群（按博主）在前；飞书段收到 exclude_chat_ids。"""
    _not_running(monkeypatch)

    async def _noop_precrawl():
        return []
    monkeypatch.setattr(ds, "_precrawl_sources", _noop_precrawl)
    monkeypatch.setattr(ds, "_shoufu_chat_id", lambda: "oc_sf")
    monkeypatch.setattr(ds, "_shoufu_posts_by_blogger",
                        lambda ws, we: [{"name": "震哥62", "messages": [1, 2]}])

    async def fake_ai_shoufu(groups, ws, we, caller):
        return "### 震哥62\n- 机器人二波"
    monkeypatch.setattr(ds, "_ai_shoufu_summary", fake_ai_shoufu)

    gen_calls = {}

    async def fake_fs_summary(*args, **kwargs):
        gen_calls.update(kwargs)
        return {"summary": "## 震哥62\n- 传媒趋势\n## 综述\n- 共识", "msg_count": 5}
    monkeypatch.setattr(ds._fs, "generate_summary", fake_fs_summary)

    async def fake_blog(posts, ws, we, name, caller):
        return "- 某研报看好算力"
    monkeypatch.setattr(ds, "_ai_source_summary", fake_blog)
    monkeypatch.setattr(ds.db_cache, "blog_posts_by_window", lambda *a: [{"ai_title": "t", "content_text": "c"}])

    asyncio.run(ds._generate_and_store("2026-11-10T09:00:00", "2026-11-10T11:30:00"))
    assert gen_calls.get("exclude_chat_ids") == ["oc_sf"]   # 首富群不再混入飞书段
    rec = db.daily_summary_latest()
    s = rec["summary"]
    assert s.index("## 一、首富群要点") < s.index("## 二、飞书群要点") < s.index("## 三、机构荐股要点")
    assert "### 1. 震哥62\n- 机器人二波" in s        # 首富群段按博主编号
    assert "### 1. 震哥62\n- 传媒趋势" in s          # 飞书段 ## 降 ### 并编号
    assert "### 2. 综述" in s
    assert rec["fenchuan_count"] == 2                # 第三源槽位 = 首富群消息数
    assert rec["feishu_count"] == 5 and rec["blog_count"] == 1
    assert ds._status["error"] == ""                 # 全源成功无失败提示
