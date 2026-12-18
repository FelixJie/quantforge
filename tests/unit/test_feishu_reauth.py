"""飞书抓取 UAT 失效自动重试的单元测试。

_list_chats_with_reauth / _fetch_messages_with_reauth：撞 99991668 等
FeishuAuthError 时强制续期(force=True)重试一次。本地+线上双实例抢同一条
user token 链时，被对端 refresh 作废的 UAT 可即时自愈，无需干等本地 expire
到点（否则 list_chats 一直 99991668、整轮抓取空转）。

用 asyncio.run 包裹，不依赖 pytest-asyncio 配置；_fs.list_chats /
_fs.fetch_messages / F._ensure_token 均 monkeypatch 替换，不触网络。
"""

import asyncio
import json
import pathlib
import tempfile
import threading

import pytest
from fastapi import HTTPException

from quantforge.data.feed import feishu as _fs
from quantforge.api.routes import feishu as F
from quantforge.data.storage import db_cache as db


def _run(coro):
    return asyncio.run(coro)


def test_list_chats_reauth_retries_once(monkeypatch):
    """list_chats 首次 FeishuAuthError -> force 续期 -> 重试成功，返回新 token。"""
    calls = {"list": 0, "force": 0}

    async def fake_ensure_token(app, force=False):
        if force:
            calls["force"] += 1
        return "new_uat"

    def fake_list_chats(uat, page_size=100):
        calls["list"] += 1
        if calls["list"] == 1:
            raise _fs.FeishuAuthError("list_chats 鉴权失败: 99991668")
        assert uat == "new_uat"   # 重试用的是 force 后的新 token
        return [{"chat_id": "c1", "name": "G"}]

    monkeypatch.setattr(F, "_ensure_token", fake_ensure_token)
    monkeypatch.setattr(_fs, "list_chats", fake_list_chats)

    chats, token = _run(F._list_chats_with_reauth({"id": "a"}, "old_uat"))
    assert token == "new_uat"
    assert chats == [{"chat_id": "c1", "name": "G"}]
    assert calls["list"] == 2
    assert calls["force"] == 1


def test_list_chats_reauth_no_retry_when_ok(monkeypatch):
    """list_chats 首次即成功 -> 不触发 force 续期，token 不变。"""
    async def fake_ensure_token(app, force=False):
        raise AssertionError("不应调用 force 续期")

    def fake_list_chats(uat, page_size=100):
        return [{"chat_id": "c1"}]

    monkeypatch.setattr(F, "_ensure_token", fake_ensure_token)
    monkeypatch.setattr(_fs, "list_chats", fake_list_chats)

    chats, token = _run(F._list_chats_with_reauth({"id": "a"}, "uat"))
    assert token == "uat"
    assert chats == [{"chat_id": "c1"}]


def test_list_chats_reauth_propagates_when_refresh_fails(monkeypatch):
    """force 续期时 RT 也失效(抛 HTTPException 401)-> 透传给调用方，不无限重试。"""
    async def fake_ensure_token(app, force=False):
        if force:
            raise HTTPException(status_code=401, detail="feishu_token_expired")
        return "uat"

    def fake_list_chats(uat, page_size=100):
        raise _fs.FeishuAuthError("list_chats 鉴权失败: 99991668")

    monkeypatch.setattr(F, "_ensure_token", fake_ensure_token)
    monkeypatch.setattr(_fs, "list_chats", fake_list_chats)

    with pytest.raises(HTTPException) as exc:
        _run(F._list_chats_with_reauth({"id": "a"}, "uat"))
    assert exc.value.status_code == 401


def test_fetch_messages_reauth_retries_once(monkeypatch):
    """fetch_messages 首次 FeishuAuthError -> force 续期 -> 重试成功。"""
    calls = {"fetch": 0}

    async def fake_ensure_token(app, force=False):
        return "new_uat" if force else "uat"

    def fake_fetch(uat, chat_id, start_time=None, end_time=None, page_size=50, max_pages=20):
        calls["fetch"] += 1
        if calls["fetch"] == 1:
            raise _fs.FeishuAuthError("fetch_messages 鉴权失败: 99991668")
        assert uat == "new_uat"
        return [{"message_id": "m1"}]

    monkeypatch.setattr(F, "_ensure_token", fake_ensure_token)
    monkeypatch.setattr(_fs, "fetch_messages", fake_fetch)

    msgs, token = _run(F._fetch_messages_with_reauth({"id": "a"}, "uat", "oc_x", 1700000000))
    assert token == "new_uat"
    assert msgs == [{"message_id": "m1"}]
    assert calls["fetch"] == 2


# ── isolated_db：两条从 test_qq_push.py 平移过来的 DB 依赖测试共用 ──────────

@pytest.fixture
def isolated_db():
    """重定向 _DB_PATH 到临时库；换新 _local 让所有线程（含抓取线程池）重连。"""
    tmp = pathlib.Path(tempfile.mkdtemp()) / "t.db"
    _orig_db_path = db._DB_PATH
    db._DB_PATH = tmp
    db._local = threading.local()
    yield tmp
    db._DB_PATH = _orig_db_path  # 恢复真实库路径, 防泄漏污染后续触库测试
    db._local = threading.local()


def test_crawl_chats_once_routing(isolated_db, monkeypatch):
    """feishu.crawl_chats_once：按 feishu_chats.app_id 路由所属应用拉取；
    路由不到的群逐应用兜底试拉；无可用应用直接空返回不触网。"""
    # 无应用：no-op（测试库不配应用时快路径必须零网络）
    out = asyncio.run(F.crawl_chats_once(["oc_a"]))
    assert out == {"chats": 1, "added": 0, "error": "无可用应用"}

    # 配一个已授权应用（user 模式，UAT 未过期）
    db.app_config_set("feishu:apps", json.dumps([{
        "id": "app1", "name": "xin", "app_id": "cli_1", "app_secret": "s",
        "uat": "t", "uat_expire_at": "9999999999",
    }], ensure_ascii=False))
    db.feishu_upsert_chats([{"chat_id": "oc_a", "name": "群A", "app_id": "app1"}])
    pulled = []

    async def fake_pull(app, token, chat_id, chat_name):
        pulled.append((app["id"], chat_id))
        return 1, token, ""

    async def fake_token(app, force=False):
        return "tok"

    monkeypatch.setattr(F, "_pull_chat_new_msgs", fake_pull)
    monkeypatch.setattr(F, "_ensure_token", fake_token)
    out = asyncio.run(F.crawl_chats_once(["oc_a", "oc_b"]))
    # oc_a 按 feishu_chats 路由 app1；oc_b 无路由 → 兜底也用 app1
    assert pulled == [("app1", "oc_a"), ("app1", "oc_b")]
    assert out == {"chats": 2, "added": 2, "error": ""}

    # 空入参 no-op
    assert asyncio.run(F.crawl_chats_once([])) == {"chats": 0, "added": 0, "error": ""}


def test_ensure_valid_uat_heals_used_rt(isolated_db, monkeypatch):
    """20038（RT 被别处使用，滚动一次性）自愈：复用库中已刷新的新 UAT；
    库中 UAT 也过期则用库中新 RT 重试；非 20038 普通失败不自愈抛 502。"""

    def _seed(app_id_uat, db_rt, db_expire):
        db.app_config_set("feishu:apps", json.dumps([{
            "id": "app1", "name": "xin", "app_id": "cli_1", "app_secret": "s",
            "uat": app_id_uat, "rt": db_rt, "uat_expire_at": db_expire,
        }], ensure_ascii=False))

    # 场景1：本地视图过期旧 RT；库里已被别处刷新出有效 UAT → 直接复用
    # （生产 refresh_user_token 是同步函数——requests 实现，_run 跑线程池，mock 须同步）
    def refresh_20038_for_old(app_id, app_secret, rt):
        if rt == "old-rt":
            raise _fs.FeishuError(
                "refresh_user_token 失败: {'code': 20038, 'message': 'used'}")
        return {"access_token": "u2", "refresh_token": "rt2", "expire_in": 7200}

    monkeypatch.setattr(F._fs, "refresh_user_token", refresh_20038_for_old)
    _seed("new-uat", "new-rt", "9999999999")
    stale = dict(F._get_app("app1"))
    stale.update({"uat": "old-uat", "rt": "old-rt", "uat_expire_at": "1"})
    assert asyncio.run(F._ensure_valid_uat(stale)) == "new-uat"
    assert stale["uat"] == "new-uat" and stale["rt"] == "new-rt"

    # 场景2：库中 UAT 也过期但 RT 已换新 → 用新 RT 续期成功
    _seed("old-uat", "new-rt", "1")
    stale2 = dict(F._get_app("app1"))
    stale2.update({"uat": "old-uat", "rt": "old-rt", "uat_expire_at": "1"})
    assert asyncio.run(F._ensure_valid_uat(stale2)) == "u2"

    # 场景3：非 20038 的普通失败不自愈，抛 502（stale2 已被场景2原地刷新成有效，
    # 重取过期视图）
    def refresh_other_err(app_id, app_secret, rt):
        raise _fs.FeishuError(
            "refresh_user_token 失败: {'code': 9999, 'message': 'x'}")

    monkeypatch.setattr(F._fs, "refresh_user_token", refresh_other_err)
    stale3 = dict(F._get_app("app1"))
    stale3.update({"uat": "old-uat", "rt": "dead-rt", "uat_expire_at": "1"})
    with pytest.raises(HTTPException) as ei:
        asyncio.run(F._ensure_valid_uat(stale3))
    assert ei.value.status_code == 502
