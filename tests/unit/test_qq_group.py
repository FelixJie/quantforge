"""qq_group 模块（NapCat/OneBot-11 webhook 入库）+ push QQ 来源转发 单元测试。

纯函数（消息段解析/签名校验/LLM 回复解析/正文构建）+ 入库去重/群过滤 +
claim_push 可推条件矩阵 + OCR 卡死回收 + QQ→飞书全链路
（claim→读盘→上传→发送→mark）。

用 asyncio.run 包裹，不依赖 pytest-asyncio；requests/LLM/飞书发送均
monkeypatch 替换，不触网络。
"""

import asyncio
import hashlib
import hmac
import json
import pathlib
import tempfile
import threading

import pytest

from quantforge.data.storage import db_cache as db
from quantforge.api.routes import qq_group as Q
from quantforge.api.routes import push as P


@pytest.fixture
def isolated_db():
    """重定向 _DB_PATH 到临时库；换新 _local 让所有线程（含线程池）重连。"""
    tmp = pathlib.Path(tempfile.mkdtemp()) / "t.db"
    _orig_db_path = db._DB_PATH
    db._DB_PATH = tmp
    db._local = threading.local()
    yield tmp
    db._DB_PATH = _orig_db_path  # 恢复真实库路径, 防泄漏污染后续触库测试
    db._local = threading.local()


@pytest.fixture(autouse=True)
def _clear_state():
    P._push_attempts.clear()
    P._warned.clear()
    yield
    P._push_attempts.clear()
    P._warned.clear()


def _ev(mid="m1", text="hello", urls=None, gid=1060879122, sender="张三"):
    segs = []
    if text:
        segs.append({"type": "text", "data": {"text": text}})
    for u in urls or []:
        segs.append({"type": "image", "data": {"url": u}})
    return {"post_type": "message", "message_type": "group", "group_id": gid,
            "user_id": 12345, "time": 1789900000, "message_id": mid,
            "message": segs, "sender": {"card": sender, "nickname": "n"}}


# ── 纯函数：OneBot 消息段解析 ───────────────────────────────────────────────

def test_extract_segments_array():
    msg = [{"type": "text", "data": {"text": "看这个"}},
           {"type": "image", "data": {"url": "https://x/1.jpg"}},
           {"type": "at", "data": {"qq": "123"}},
           {"type": "text", "data": {"text": "图"}},
           {"type": "reply", "data": {"id": "9"}}]
    text, urls = Q._extract_segments(msg)
    assert text == "看这个\n图"
    assert urls == ["https://x/1.jpg"]


def test_extract_segments_cq_string():
    msg = ("看看[CQ:image,file=a.jpg,url=https://x/a.jpg]"
           "[CQ:at,qq=123]这张[CQ:image,file=b.jpg,url=https://x/b.jpg]")
    text, urls = Q._extract_segments(msg)
    assert urls == ["https://x/a.jpg", "https://x/b.jpg"]
    assert "CQ:" not in text and "看看" in text and "这张" in text


def test_extract_segments_empty():
    assert Q._extract_segments(None) == ("", [])
    assert Q._extract_segments([]) == ("", [])
    assert Q._extract_segments([{"type": "at", "data": {"qq": "1"}}]) == ("", [])


# ── 纯函数：上报鉴权 ────────────────────────────────────────────────────────

def test_secret_ok_bearer_and_bare():
    s = "tok123"
    assert Q._secret_ok(f"Bearer {s}", "", s)
    assert Q._secret_ok(s, "", s)
    assert Q._secret_ok("", f"access={s}", s) is False      # qp_token 原样比对
    assert Q._secret_ok("", s, s)
    assert Q._secret_ok("wrong", "", s) is False
    assert Q._secret_ok("x", "y", "") is False              # 空 secret 全拒


def test_signature_ok_hmac_sha1():
    secret, body = "tok123", b'{"post_type":"message"}'
    sig = "sha1=" + hmac.new(secret.encode(), body, hashlib.sha1).hexdigest()
    assert Q._signature_ok(sig, body, secret)
    assert Q._signature_ok(sig.upper(), body, secret)
    assert Q._signature_ok(sig, body + b"x", secret) is False
    assert Q._signature_ok("", body, secret) is False
    assert Q._signature_ok("sha1=" + "0" * 40, body, secret) is False
    assert Q._signature_ok("sha1=abc", body, secret) is False  # 长度不符


def test_auth_sync_prefers_secret_or_signature(monkeypatch):
    secret, body = "tok123", b"{}"
    monkeypatch.setattr(Q, "_get_secret", lambda: secret)
    sig = "sha1=" + hmac.new(secret.encode(), body, hashlib.sha1).hexdigest()
    assert Q._auth_sync(f"Bearer {secret}", "", "", body)
    assert Q._auth_sync("", "", sig, body)
    assert Q._auth_sync("", "", "", body) is False


# ── 纯函数：LLM 整理回复解析 ────────────────────────────────────────────────

def test_parse_refine_reply_plain_and_fenced():
    assert Q._parse_refine_reply(
        '{"source":"liuge","dialogs":["a","b"]}', 2) == ("liuge", ["a", "b"])
    # markdown 围栏 + 前后缀文
    r = "好的，结果如下：\n```json\n{\"source\":\"野哥\",\"dialogs\":[\"x\"]}\n```"
    assert Q._parse_refine_reply(r, 1) == ("yege", ["x"])
    # dialogs 数量对齐：缺补 ''，多截断
    src, dl = Q._parse_refine_reply(
        '{"source":"other","dialogs":["a"]}', 3)
    assert src == "other" and dl == ["a", "", ""]


def test_parse_refine_reply_failures():
    assert Q._parse_refine_reply("", 1) == ("", [])
    assert Q._parse_refine_reply(None, 1) == ("", [])
    assert Q._parse_refine_reply("不是json", 1) == ("", [])
    assert Q._parse_refine_reply('{"source":"liuge","dialogs":[]}', 1) == ("", [])
    assert Q._parse_refine_reply('{"source":"liuge","dialogs":[1,2]}', 2) == ("", [])


def test_build_refine_user_numbering():
    u = Q._build_refine_user(["a", "b"])
    assert u.startswith("逐图 OCR 原文如下")
    assert "【图1】\na" in u and "【图2】\nb" in u


def test_parse_refine_reply_unwraps_screenshot_lines():
    # 截图宽度硬换行（震哥62 实例）：句中被截断的多行拼回一行，句末标点才留换行
    r = ('{"source":"other","dialogs":["机器人继续回流，宁波东\\n力，襄阳轴承模仿'
         '光洋想\\n走二波连板，不管如何无疑都是助攻光洋明天溢\\n价。"]}')
    src, dl = Q._parse_refine_reply(r, 1)
    assert src == "other"
    assert dl == ["机器人继续回流，宁波东力，襄阳轴承模仿光洋想走二波连板，"
                  "不管如何无疑都是助攻光洋明天溢价。"]


def test_unwrap_keeps_speaker_lines_and_sentence_ends():
    t = ("真的爱你: 明天看好光洋\n继续顶一字\n"
         "群友: 溢价没问题。\n光洋要起飞")
    assert Q._unwrap_wrapped_lines(t) == (
        "真的爱你: 明天看好光洋继续顶一字\n群友: 溢价没问题。\n光洋要起飞")


# ── 入库（真 sqlite）────────────────────────────────────────────────────────

def test_store_group_message_dedup_and_types(isolated_db):
    assert Q._store_group_message(_ev()) is True            # text
    assert Q._store_group_message(_ev()) is False           # 同 message_id 去重
    rows, total, _, _ = db.qq_msg_query()
    assert total == 1 and rows[0]["msg_type"] == "text"
    assert rows[0]["sender"] == "张三" and rows[0]["pushed"] == 0

    assert Q._store_group_message(
        _ev(mid="m2", text="配图", urls=["https://x/1.jpg"])) is True
    row2 = db.qq_msg_query(group_id=1060879122)[0][0]
    types = {r["message_id"]: r["msg_type"] for r in db.qq_msg_query(limit=10)[0]}
    assert types["m2"] == "mixed"
    pending = db.qq_msg_query(has_image=True, limit=10)[0]
    assert pending[0]["ocr_status"] == "pending"

    # 无文本无图不入库
    assert Q._store_group_message(_ev(mid="m3", text="", urls=None)) is False


def test_handle_event_sync_group_filter(isolated_db, monkeypatch):
    monkeypatch.setattr(Q, "_get_groups", lambda: [1060879122])
    monkeypatch.setattr(Q, "_is_enabled", lambda: True)
    # 监控群入库
    Q._handle_event_sync(_ev(mid="ok1"))
    assert db.qq_msg_count() == 1
    # 非监控群：登记 seen 但不入库
    Q._handle_event_sync(_ev(mid="no1", gid=999))
    assert db.qq_msg_count() == 1
    assert "999" in Q._seen_groups()
    # 非群消息事件忽略
    Q._handle_event_sync({"post_type": "notice", "message_type": "group"})
    assert db.qq_msg_count() == 1
    # 开关关闭不入库
    monkeypatch.setattr(Q, "_is_enabled", lambda: False)
    Q._handle_event_sync(_ev(mid="off1"))
    assert db.qq_msg_count() == 1


# ── db_cache：claim_push 可推条件矩阵 ───────────────────────────────────────

def _ins(mid, g=1060879122, mt="text", ocr="", refined=0, text="t"):
    assert db.qq_msg_insert({"message_id": mid, "group_id": g, "user_id": 1,
                             "sender": "s", "ts": int(mid[1:]), "msg_type": mt,
                             "text": text, "image_urls": "[]", "images": "[]",
                             "ocr_status": ocr, "ocr_texts": "[]"})
    if ocr or refined:
        db.qq_msg_update_refine(mid, "other", "[]", refined)


def test_claim_push_matrix(isolated_db):
    _ins("a1", mt="text")                                   # 纯文字 → 可推
    _ins("a2", mt="mixed", ocr="pending")                   # OCR 在途 → 不捞
    _ins("a3", mt="mixed", ocr="done", refined=0)           # 整理在途 → 不捞
    _ins("a4", mt="mixed", ocr="done", refined=1)           # 终态 → 可推
    _ins("a5", mt="image", ocr="failed")                    # 下载全败 → 可推
    _ins("a6", g=888, mt="text")                            # 非监控群 → 不捞
    rows = db.qq_msg_claim_push([1060879122], 10)
    got = sorted(r["message_id"] for r in rows)
    assert got == ["a1", "a4", "a5"]
    # pushed=0 升序：ts a1<a4<a5
    assert [r["message_id"] for r in rows] == ["a1", "a4", "a5"]
    assert db.qq_msg_pending_push_count([1060879122]) == 5


def test_claim_pending_stale_reset(isolated_db, monkeypatch):
    from datetime import datetime, timedelta
    _ins("b1", mt="image", ocr="pending")
    # 认领 → processing；claimed_at 拨回 20 分钟前 → 下次 claim 回收重置
    first = db.qq_msg_claim_pending(5)
    assert [r["message_id"] for r in first] == ["b1"]
    conn = db._conn()
    conn.execute("UPDATE qq_group_messages SET claimed_at = ?",
                 ((datetime.now() - timedelta(seconds=1200)).isoformat(),))
    again = db.qq_msg_claim_pending(5)
    assert [r["message_id"] for r in again] == ["b1"]
    assert again[0]["ocr_status"] == "processing"


def test_update_media_and_refine_flow(isolated_db):
    _ins("c1", mt="mixed", ocr="pending")
    db.qq_msg_claim_pending(5)
    db.qq_msg_update_media("c1", '["c1_0.jpg"]', "done", '["原文"]')
    row = db.qq_msg_claim_refine(5)[0]
    assert row["message_id"] == "c1"
    assert json.loads(row["ocr_raw"]) == ["原文"]
    db.qq_msg_update_refine("c1", "yege", '["整理后"]', 1)
    # refine 后 ocr_texts 覆写为整理结果，refined 终态 → 可推
    row2 = db.qq_msg_claim_push([1060879122], 5)[0]
    assert row2["source"] == "yege" and row2["refined"] == 1
    assert json.loads(row2["ocr_texts"]) == ["整理后"]
    # 全部无文字的 done 消息不进 refine
    _ins("c2", mt="image", ocr="done")
    db.qq_msg_update_media("c2", '["c2_0.jpg"]', "done", '[""]')
    assert all(r["message_id"] != "c2" for r in db.qq_msg_claim_refine(5))


# ── push：QQ→飞书全链路 ─────────────────────────────────────────────────────

def test_build_qq_text_format(isolated_db):
    row = {"group_id": 1060879122, "sender": "野人", "ts": 1789900000,
           "text": "今天行情不错", "ocr_texts": "[]"}
    s = P._build_qq_text(row, "六野会yuan")
    assert s.startswith("🔴【六野会yuan】")
    assert "野人：今天行情不错" in s
    # 截图消息：无正文，OCR 整理文字进段
    row2 = {"group_id": 1060879122, "sender": "张三", "ts": 1789900000,
            "text": "", "ocr_texts": '["【图1】整理对话"]'}
    s2 = P._build_qq_text(row2, "六野会yuan")
    assert "张三：" in s2 and "整理对话" in s2


def test_push_qq_round_end_to_end(isolated_db, monkeypatch, tmp_path):
    monkeypatch.setattr(P, "_QQ_IMG_DIR", tmp_path)
    monkeypatch.setattr(P, "_qq_enabled", lambda: True)
    monkeypatch.setattr(P, "_qq_groups", lambda: [1060879122])
    db.app_config_set("qq:seen_groups",
                      json.dumps({"1060879122": {"name": "六野会yuan",
                                                 "last_ts": 1}}))
    # 一条文字 + 一条含图（OCR 终态、图已落盘）
    _ins("d1", mt="text", text="纯文字消息")
    db.qq_msg_insert({"message_id": "d2", "group_id": 1060879122,
                      "user_id": 2, "sender": "李四", "ts": 1789900002,
                      "msg_type": "mixed", "text": "带图",
                      "image_urls": '["https://x/1.jpg"]',
                      "images": '["d2_0.jpg"]', "ocr_status": "done",
                      "ocr_texts": '[]'})
    db.qq_msg_update_refine("d2", "other", "[]", 3)
    (tmp_path / "d2_0.jpg").write_bytes(b"\xff\xd8\xff fakejpg")

    sent: list[tuple] = []
    uploaded: list[bytes] = []

    async def fake_upload(tat, data):
        uploaded.append(data)
        return f"img_key_{len(uploaded)}"
    monkeypatch.setattr(P, "_upload_image_safe", fake_upload)

    async def fake_send(tat, title, body, keys):
        sent.append((title, body, tuple(keys)))
    monkeypatch.setattr(P, "_send_post", fake_send)

    async def fake_token():
        return {"id": "app"}, "tat"
    monkeypatch.setattr(P, "_send_token", fake_token)

    out = asyncio.run(P._push_qq_round())
    assert out == {"claimed": 2, "done": 2, "skipped": 0}
    assert uploaded == [b"\xff\xd8\xff fakejpg"]
    # 文字消息：无图
    assert sent[0][2] == ()
    assert sent[0][0].startswith("🔴【六野会yuan】")
    assert "纯文字消息" in sent[0][1] or sent[0][1] == ""
    # 含图消息：带 image_key
    assert sent[1][2] == ("img_key_1",)
    # 已推标记
    assert db.qq_msg_claim_push([1060879122], 5) == []
    assert int(str(db.app_config_get(P._CFG_COUNT_QQ, "0") or "0")) == 2


def test_push_qq_round_disabled(isolated_db, monkeypatch):
    monkeypatch.setattr(P, "_qq_enabled", lambda: False)
    out = asyncio.run(P._push_qq_round())
    assert out == {"skipped": "disabled"}


def test_push_qq_round_retry_gives_up(isolated_db, monkeypatch):
    monkeypatch.setattr(P, "_qq_enabled", lambda: True)
    monkeypatch.setattr(P, "_qq_groups", lambda: [1060879122])
    _ins("e1", mt="text")

    calls = {"n": 0}

    async def boom(row, seen, tat):
        calls["n"] += 1
        raise RuntimeError("发送失败")
    monkeypatch.setattr(P, "_push_qq_message", boom)

    async def fake_token():
        return {"id": "app"}, "tat"
    monkeypatch.setattr(P, "_send_token", fake_token)

    for _ in range(P._MAX_ATTEMPTS):
        asyncio.run(P._push_qq_round())
    assert calls["n"] == P._MAX_ATTEMPTS
    row = db.qq_msg_query(limit=1)[0][0]
    assert row["pushed"] == 3            # 重试耗尽放弃


# ── NapCat 调用（mock 网络）────────────────────────────────────────────────

def test_napcat_call_ok_and_fail(monkeypatch):
    class R:
        def __init__(self, obj):
            self._obj = obj
        def json(self):
            return self._obj
    monkeypatch.setattr(Q.requests, "post",
                        lambda *a, **kw: R({"retcode": 0, "status": "ok",
                                            "data": {"user_id": 543702535}}))
    assert Q._napcat_call("get_login_info") == {"user_id": 543702535}
    monkeypatch.setattr(Q.requests, "post",
                        lambda *a, **kw: R({"retcode": 1200, "status": "failed",
                                            "msg": "bot offline"}))
    with pytest.raises(RuntimeError):
        Q._napcat_call("get_group_list")
