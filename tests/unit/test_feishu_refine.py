"""feishu LLM 二段整理（去水印/复原对话，白名单群）单元测试。

_run_ocr_round 写 ocr_text 前：白名单群消息先过 LLM 整理（复用 qq_group 提示
词）；LLM 失败计次重试，耗尽回退原 OCR 文字；非白名单群直写原文。
ai_client.chat / _ocr.ocr_message_media / _ensure_token 均 monkeypatch，
不触网络与真模型。
"""

import asyncio
import json
import pathlib
import tempfile
import threading
import time

import pytest

from quantforge.api import ai_client
from quantforge.data.storage import db_cache as db
from quantforge.api.routes import feishu as F

REFINE_CHAT = "oc_refine"
RAW_OCR = "一手Q无延迟361308313 / 野哥: 把握 / 消息 / 建议 / 不住的"
CLEAN_TEXT = "野哥: 把握不住的"


@pytest.fixture
def isolated_db():
    tmp = pathlib.Path(tempfile.mkdtemp()) / "t.db"
    _orig_db_path = db._DB_PATH
    db._DB_PATH = tmp
    db._local = threading.local()
    yield tmp
    db._DB_PATH = _orig_db_path  # 恢复真实库路径, 防泄漏污染后续触库测试
    db._local = threading.local()


@pytest.fixture(autouse=True)
def _clear_state():
    F._refine_attempts.clear()
    F._refine_chats_cache = (0.0, frozenset())
    F._refine_fail_streak = 0
    F._refine_open_until = 0.0
    yield
    F._refine_attempts.clear()
    F._refine_chats_cache = (0.0, frozenset())
    F._refine_fail_streak = 0
    F._refine_open_until = 0.0


def _insert_pending(mid, chat_id=REFINE_CHAT, app_id="app1"):
    db.feishu_upsert_messages([{
        "message_id": mid, "chat_id": chat_id, "chat_name": "",
        "sender_id": "u1", "msg_type": "post",
        "content_text": "",
        "content_raw": '{"title":"t","elements":[[{"tag":"img","image_key":"k"}]]}',
        "created_at": "2026-11-10T10:00:00", "app_id": app_id,
    }])


def _mock_ocr(monkeypatch, raw=RAW_OCR, used=1):
    async def fake_ocr(token, m):
        return raw, used
    monkeypatch.setattr(F._ocr, "ocr_message_media", fake_ocr)


def _mock_chat(monkeypatch, replies):
    """按调用次序弹回复；replies 可含 Exception（抛出）。记录调用次数。"""
    calls = {"n": 0}

    async def fake_chat(system, user, **kw):
        i = min(calls["n"], len(replies) - 1)
        calls["n"] += 1
        r = replies[i]
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(ai_client, "chat", fake_chat)
    return calls


def _mock_token(monkeypatch):
    async def fake_ensure(app, force=False):
        return "uat"
    monkeypatch.setattr(F, "_ensure_token", fake_ensure)


def _run_round():
    return asyncio.run(F._run_ocr_round({"id": "app1", "name": "t", "enabled": True}))


def test_load_refine_chats_config(isolated_db):
    assert F._load_refine_chats() == frozenset()          # 缺省=关
    db.app_config_set("feishu:refine_chats",
                      json.dumps([REFINE_CHAT, "oc_b"], ensure_ascii=False))
    F._refine_chats_cache = (0.0, frozenset())            # 失效缓存再读
    assert F._load_refine_chats() == frozenset({REFINE_CHAT, "oc_b"})
    db.app_config_set("feishu:refine_chats", "0")
    F._refine_chats_cache = (0.0, frozenset())
    assert F._load_refine_chats() == frozenset()
    db.app_config_set("feishu:refine_chats", "{bad")
    F._refine_chats_cache = (0.0, frozenset())
    assert F._load_refine_chats() == frozenset()


def test_refine_success_writes_llm_text(isolated_db, monkeypatch):
    db.app_config_set("feishu:refine_chats", json.dumps([REFINE_CHAT]))
    _insert_pending("r1")
    _mock_ocr(monkeypatch)
    calls = _mock_chat(monkeypatch, [
        json.dumps({"source": "yege", "dialogs": [CLEAN_TEXT]}, ensure_ascii=False)])
    _mock_token(monkeypatch)

    res = _run_round()
    assert res["processed"] == 1 and res.get("refined") == 1
    assert calls["n"] == 1
    row = db._conn().execute(
        "SELECT ocr_text FROM feishu_messages WHERE message_id='r1'").fetchone()
    assert row[0] == CLEAN_TEXT
    assert F._refine_attempts == {}


def test_refine_fail_then_retry_then_fallback(isolated_db, monkeypatch):
    db.app_config_set("feishu:refine_chats", json.dumps([REFINE_CHAT]))
    _insert_pending("r2")
    _mock_ocr(monkeypatch)
    calls = _mock_chat(monkeypatch, ["不是json", "还不是", "仍不是"])   # 恒解析失败
    _mock_token(monkeypatch)

    # 第 1 轮失败：不落库（计 1 次 < 上限 2）
    res = _run_round()
    assert res["skipped"] == 1 and res["processed"] == 0
    row = db._conn().execute(
        "SELECT ocr_text FROM feishu_messages WHERE message_id='r2'").fetchone()
    assert row[0] == ""
    assert F._refine_attempts["r2"] == 1
    # 第 2 轮再失败：达到上限，回退原 OCR 文字落库
    res = _run_round()
    assert res["processed"] == 1 and "refined" not in res
    row = db._conn().execute(
        "SELECT ocr_text FROM feishu_messages WHERE message_id='r2'").fetchone()
    assert row[0] == RAW_OCR
    assert F._refine_attempts == {}
    assert calls["n"] == 2


def test_non_whitelist_chat_writes_raw_directly(isolated_db, monkeypatch):
    _insert_pending("r3", chat_id="oc_other")
    _mock_ocr(monkeypatch)
    calls = _mock_chat(monkeypatch, ["不应被调用"])
    _mock_token(monkeypatch)

    res = _run_round()
    assert res["processed"] == 1
    assert calls["n"] == 0
    row = db._conn().execute(
        "SELECT ocr_text FROM feishu_messages WHERE message_id='r3'").fetchone()
    assert row[0] == RAW_OCR


def test_no_text_ocr_marks_space(isolated_db, monkeypatch):
    db.app_config_set("feishu:refine_chats", json.dumps([REFINE_CHAT]))
    _insert_pending("r4")
    _mock_ocr(monkeypatch, raw="  ")          # 图里无文字
    calls = _mock_chat(monkeypatch, ["不应被调用"])
    _mock_token(monkeypatch)

    res = _run_round()
    assert res["processed"] == 1
    assert calls["n"] == 0                    # 空文字不进 LLM
    row = db._conn().execute(
        "SELECT ocr_text FROM feishu_messages WHERE message_id='r4'").fetchone()
    assert row[0] == " "                      # 终态空格标记


def test_refine_breaker_opens_on_consecutive_failures(isolated_db, monkeypatch):
    """连续失败达阈值：熔断开启，期内白名单群直写原 OCR（保流通）。"""
    db.app_config_set("feishu:refine_chats", json.dumps([REFINE_CHAT]))
    _insert_pending("b1")
    _insert_pending("b2")
    _mock_ocr(monkeypatch)
    _mock_chat(monkeypatch, ["不是json"])      # 恒解析失败
    _mock_token(monkeypatch)

    # 第 1 轮：b1、b2 各失败 1 次（streak=2），均不落库
    res = _run_round()
    assert res["skipped"] == 2 and F._refine_fail_streak == 2
    # 第 2 轮：b1 失败第 2 次 → 重试耗尽回退原文，streak=3 → 熔断开启；
    # b2 处于熔断期 → 直写原文
    res = _run_round()
    assert F._refine_open_until > time.monotonic()
    for mid in ("b1", "b2"):
        row = db._conn().execute(
            "SELECT ocr_text FROM feishu_messages WHERE message_id=?", (mid,)).fetchone()
        assert row[0] == RAW_OCR


def test_refine_per_round_cap(isolated_db, monkeypatch):
    """每轮整理额度用完后，其余白名单消息保持待处理（不落库、不浪费 LLM）。"""
    db.app_config_set("feishu:refine_chats", json.dumps([REFINE_CHAT]))
    for i in range(4):
        _insert_pending(f"c{i}")
    _mock_ocr(monkeypatch)
    calls = _mock_chat(monkeypatch, [
        json.dumps({"source": "yege", "dialogs": [CLEAN_TEXT]}, ensure_ascii=False)])
    _mock_token(monkeypatch)

    res = _run_round()
    assert res["processed"] == 3 and res.get("refined") == 3
    assert res["skipped"] == 1
    assert calls["n"] == 3                    # 第 4 条不再进 LLM
    n_clean = db._conn().execute(
        "SELECT count(*) FROM feishu_messages WHERE ocr_text=?", (CLEAN_TEXT,)).fetchone()[0]
    assert n_clean == 3
    n_inflight = db._conn().execute(
        "SELECT count(*) FROM feishu_messages WHERE ocr_text=''").fetchone()[0]
    assert n_inflight == 1                    # 第 4 条下轮再整理
