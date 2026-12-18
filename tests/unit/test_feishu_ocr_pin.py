"""飞书图片/视频 OCR + 置顶标签升级的单元测试。

- extract_media_keys：纯函数，各 msg_type 媒体 key 解析。
- GroupPrefs.pinned：模型校验 + set_group_prefs 去重保序。
- ocr_text 存取/搜索/挑活：DB 层（隔离临时库，不碰真实 data/cache.db）。
"""

import json
import pathlib
import tempfile

import pytest

from quantforge.data.feed import feishu as _fs
from quantforge.data.feed import feishu_ocr as _ocr
from quantforge.data.storage import db_cache as db
from quantforge.api.routes import feishu as F


# ── extract_media_keys（纯函数）──────────────────────────────────────────────

def test_extract_media_keys_image():
    r = _fs.extract_media_keys("image", json.dumps({"image_key": "img_1"}))
    assert r == {"images": ["img_1"], "video": None, "video_urls": []}


def test_extract_media_keys_video():
    r = _fs.extract_media_keys("video", json.dumps({"file_key": "fk_1", "video_key": "vk"}))
    assert r["video"] == {"file_key": "fk_1"}
    assert r["images"] == []


def test_extract_media_keys_post_rich():
    post = {"zh_cn": {"title": "T", "content": [
        [{"tag": "text", "text": "hi "}, {"tag": "img", "image_key": "img_x"}]]}}
    r = _fs.extract_media_keys("post", json.dumps(post))
    assert r["images"] == ["img_x"]


def test_extract_media_keys_interactive_card():
    card = {"title": "c", "elements": [[{"tag": "img", "image_key": "img_y"}]]}
    r = _fs.extract_media_keys("interactive", json.dumps(card))
    assert r["images"] == ["img_y"]


def test_extract_media_keys_text_and_bad():
    assert _fs.extract_media_keys("text", json.dumps({"text": "hi"})) == {"images": [], "video": None, "video_urls": []}
    assert _fs.extract_media_keys("image", "not json") == {"images": [], "video": None, "video_urls": []}
    assert _fs.extract_media_keys("image", "") == {"images": [], "video": None, "video_urls": []}


# ── DB 层（隔离临时库）──────────────────────────────────────────────────────

@pytest.fixture
def isolated_db():
    """重定向 _DB_PATH 到临时库并清线程本地缓存，迫使 _conn 重连，不碰真实库。"""
    tmp = pathlib.Path(tempfile.mkdtemp()) / "t.db"
    _orig_db_path = db._DB_PATH
    db._DB_PATH = tmp
    db._local.__dict__.clear()
    yield tmp
    db._DB_PATH = _orig_db_path  # 恢复真实库路径, 防泄漏污染后续触库测试
    db._local.__dict__.clear()


def _msg(mid, mtype, raw, chat="c1", text=None):
    return {"message_id": mid, "chat_id": chat, "chat_name": "G1",
            "msg_type": mtype, "content_text": text or f"[{mtype}]",
            "content_raw": raw, "created_at": "2026-07-14T10:00:00", "app_id": "a1"}


def test_ocr_text_set_and_no_overwrite(isolated_db):
    db.feishu_upsert_messages([_msg("m1", "image", json.dumps({"image_key": "ik"}))])
    assert db.feishu_set_ocr_text("m1", "") is False            # 空串不写
    assert db.feishu_set_ocr_text("m1", "贵州茅台 600519") is True
    assert db.feishu_set_ocr_text("m1", "别的") is False          # 已非空，不覆盖
    rows, _ = db.feishu_query(chat_id="c1")
    assert rows[0]["ocr_text"] == "贵州茅台 600519"


def test_ocr_search_hits_ocr_text(isolated_db):
    db.feishu_upsert_messages([_msg("m1", "image", json.dumps({"image_key": "ik"}),
                                   text="[图片]")])
    db.feishu_set_ocr_text("m1", "宁德时代 300750")
    # content_text 是 "[图片]"，不含「宁德」-- 命中只能来自 ocr_text
    rows, total = db.feishu_query(search="宁德")
    assert total == 1 and rows[0]["message_id"] == "m1"


def test_messages_without_ocr_and_space_marker(isolated_db):
    db.feishu_upsert_messages([
        _msg("m1", "image", json.dumps({"image_key": "ik"})),
        _msg("m2", "video", json.dumps({"file_key": "fk"})),
        _msg("m3", "text", json.dumps({"text": "plain"})),  # 无媒体
    ])
    pend = {p["message_id"] for p in db.feishu_messages_without_ocr(50)}
    assert pend == {"m1", "m2"}                              # m3 无媒体不计
    assert db.feishu_ocr_pending_count() == 2

    db.feishu_set_ocr_text("m1", "有文字")
    db.feishu_set_ocr_text("m2", " ")                        # 已处理无文字 -> 空格标记
    assert db.feishu_ocr_pending_count() == 0                # 两者都排除出 pending
    # 空格标记的 m2 在 search/summary 里按 strip 隐藏
    rows, _ = db.feishu_query(chat_id="c1")
    by = {r["message_id"]: r["ocr_text"] for r in rows}
    assert by["m1"] == "有文字"
    assert by["m2"].strip() == ""


# ── 置顶标签（pinned）服务端持久化 ────────────────────────────────────────────

def test_group_prefs_pinned_dedup_and_order(isolated_db):
    # 插一个真实群，使 _resolve_groups / 顶层 pinned 过滤有数据
    db.feishu_upsert_chats([{"chat_id": "c1", "name": "群1", "app_id": "a1"}])
    # GroupPrefs 模型接受 pinned；set_group_prefs 去重保序、去空
    F.set_group_prefs(F.GroupPrefs(pinned=["c2", "c2", "c1", ""]))
    assert F._load_prefs().get("pinned") == ["c2", "c1"]

    # _resolve_groups 每项带 pinned 标记
    g = {x["chat_id"]: x for x in F._resolve_groups()}
    assert g["c1"]["pinned"] is True

    # /groups 顶层 pinned 只含现存群（c2 不在 feishu_chats，应被过滤）
    prefs = F._load_prefs()
    ids = {x["chat_id"] for x in F._resolve_groups()}
    top = [c for c in (prefs.get("pinned") or []) if c in ids]
    assert top == ["c1"]


def test_prune_prefs_removes_stale_pinned(isolated_db):
    db.feishu_upsert_chats([{"chat_id": "c1", "name": "群1", "app_id": "a1"}])
    F.set_group_prefs(F.GroupPrefs(pinned=["c1", "c2"]))
    F._prune_prefs({"c2"})                                   # c2 失效
    assert F._load_prefs().get("pinned") == ["c1"]


# ── 视频链接卡片(.mp4 直链)提取 + OCR + 分页 ──────────────────────────────────

def test_extract_media_keys_post_video_url():
    post = {"zh_cn": {"title": "T", "content": [
        [{"tag": "text", "text": "视频："},
         {"tag": "a", "href": "https://pic.guhai888.cn/view.php/abc.mp4", "text": "v"}]]}}
    r = _fs.extract_media_keys("post", json.dumps(post))
    assert r["video_urls"] == ["https://pic.guhai888.cn/view.php/abc.mp4"]
    assert r["images"] == [] and r["video"] is None


def test_extract_media_keys_video_url_query_and_uppercase():
    # 带查询参数、大写后缀也认
    post = {"content": [[{"tag": "a", "href": "https://x.com/v.MP4?t=1"}]]}
    r = _fs.extract_media_keys("post", json.dumps(post))
    assert r["video_urls"] == ["https://x.com/v.MP4?t=1"]


def test_extract_media_keys_non_video_href():
    post = {"content": [[{"tag": "a", "href": "https://example.com/page", "text": "link"}]]}
    r = _fs.extract_media_keys("post", json.dumps(post))
    assert r["video_urls"] == []  # 非视频后缀不提取


async def test_ocr_video_url_ok(monkeypatch):
    monkeypatch.setattr(_ocr, "_download_video_url", lambda url: b"FAKE")
    monkeypatch.setattr(_ocr, "extract_video_frames", lambda b: [b"f1", b"f2"])
    async def fake_ocr(b64):
        return "文字"
    monkeypatch.setattr(_ocr, "ocr_image_bytes", fake_ocr)
    text, frames = await _ocr.ocr_video_url("https://x/v.mp4")
    assert frames == 2
    assert text == "文字"  # 两帧同文去重成一条


async def test_ocr_video_url_download_fail(monkeypatch):
    monkeypatch.setattr(_ocr, "_download_video_url", lambda url: b"")
    text, frames = await _ocr.ocr_video_url("https://x/v.mp4")
    assert text == "" and frames == 0


def test_messages_without_ocr_picks_mp4(isolated_db):
    # content_raw 含 .mp4 链接卡片，无 image_key/file_key —— 旧 SQL 漏挑，新 SQL 应挑中
    raw = json.dumps({"content": [[{"tag": "a", "href": "https://x/v.mp4"}]]})
    db.feishu_upsert_messages([_msg("m1", "post", raw)])
    pend = {p["message_id"] for p in db.feishu_messages_without_ocr(50)}
    assert "m1" in pend


def test_fetch_messages_pagination(monkeypatch):
    calls = {"n": 0}

    class FakeResp:
        def __init__(self, p):
            self._p = p
        def json(self):
            return self._p

    def fake_get(url, headers=None, params=None, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return FakeResp({"code": 0, "data": {
                "items": [{"message_id": "a"}, {"message_id": "b"}],
                "has_more": True, "page_token": "t2"}})
        return FakeResp({"code": 0, "data": {"items": [{"message_id": "c"}], "has_more": False}})

    monkeypatch.setattr(_fs.requests, "get", fake_get)
    items = _fs.fetch_messages("uat", "chat1", start_time=100)
    assert [i["message_id"] for i in items] == ["a", "b", "c"]
    assert calls["n"] == 2


# ── list_messages 路由：全局去重再分页（修「拉到最下翻不了页」）──────────────
# dedup 开启时跨群同源转发只留一条，且 total 用去重后条数、跨页不漏不重。

def test_list_messages_dedup_global_then_paginate(isolated_db):
    # 4 条原始消息，m1/m2 是跨群同源转发（正文一致），应合并成 1 条
    db.feishu_upsert_messages([
        _msg("m1", "text", json.dumps({"text": "涨停突破"}), chat="c1", text="涨停突破"),
        _msg("m2", "text", json.dumps({"text": "涨停突破"}), chat="c2", text="涨停突破"),
        _msg("m3", "text", json.dumps({"text": "另一条"}),   chat="c1", text="另一条"),
        _msg("m4", "text", json.dumps({"text": "第三条"}),   chat="c2", text="第三条"),
    ])
    # 用 created_at 制造稳定倒序：m4 最新 -> m1 最旧
    db._conn().executemany(
        "UPDATE feishu_messages SET created_at=? WHERE message_id=?",
        [("2026-07-14T10:03:00", "m4"), ("2026-07-14T10:02:00", "m3"),
         ("2026-07-14T10:01:00", "m2"), ("2026-07-14T10:00:00", "m1")])
    db._conn().commit()

    # 不去重：total=4，正常分页
    r0 = F.list_messages(page=1, page_size=2, search=None, chat_id=None, start=None, end=None, has_image=None, dedup=False, _user={"id": "t"})
    assert r0["total"] == 4 and len(r0["messages"]) == 2

    # 去重：跨群同源 m1/m2 合并，total=3；第 1 页 2 条（m4,m3），第 2 页 1 条（m2）
    r1 = F.list_messages(page=1, page_size=2, search=None, chat_id=None, start=None, end=None, has_image=None, dedup=True, _user={"id": "t"})
    assert r1["total"] == 3
    assert [m["message_id"] for m in r1["messages"]] == ["m4", "m3"]

    r2 = F.list_messages(page=2, page_size=2, search=None, chat_id=None, start=None, end=None, has_image=None, dedup=True, _user={"id": "t"})
    assert r2["total"] == 3
    assert [m["message_id"] for m in r2["messages"]] == ["m2"]  # m1 跨页也不会再出现
