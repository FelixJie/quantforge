"""push 模块（公众号新增 → 飞书目标群）单元测试。

纯函数（post 构建/拆分/清洗/迁移）+ Henry 水位矩阵 + 飞书全链路
（claim→下载→上传→发送→mark）+ 门禁 skipped + 旧 qq_push:* 配置迁移。

用 asyncio.run 包裹，不依赖 pytest-asyncio；_fs.send_message /
upload_image / get_tenant_access_token 均 monkeypatch 替换，不触网络。
"""

import asyncio
import json
import pathlib
import tempfile
import threading
from datetime import datetime, timedelta

import pytest

from quantforge.data.storage import db_cache as db
from quantforge.api.routes import push as P


@pytest.fixture
def isolated_db():
    """重定向 _DB_PATH 到临时库；换新 _local 让所有线程（含 push 线程池）重连。

    仅清主线程 __dict__ 不够——claim_push 等在专属线程池里跑，池线程的
    线程本地连接会指向**上一个测试**的临时库。整个换掉 _local 对象，
    池线程下次 _conn() 自然重建到当前 _DB_PATH。
    """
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
    P._SRC_CHAT_NAMES = [dict(c) for c in P._DEFAULT_SRC_CHATS]
    P._EXTRA_CHAT_NAMES = []
    yield
    P._push_attempts.clear()
    P._warned.clear()
    P._SRC_CHAT_NAMES = [dict(c) for c in P._DEFAULT_SRC_CHATS]
    P._EXTRA_CHAT_NAMES = []


# ── 纯函数 ─────────────────────────────────────────────────────────────────

def test_split_text_segments():
    assert P._split_text("") == []
    assert P._split_text("短文") == ["短文"]
    # 超长按 _TEXT_SEG 分段，不丢内容
    long = "字" * (P._TEXT_SEG * 2 + 10)
    segs = P._split_text(long)
    assert len(segs) == 3
    assert all(len(s) <= P._TEXT_SEG for s in segs)
    assert "".join(segs) == long


def test_split_head():
    assert P._split_head("标题\n正文") == ("标题", "正文")
    assert P._split_head("a\nb\nc") == ("a", "b\nc")
    assert P._split_head("单行") == ("单行", "")
    assert P._split_head("") == ("", "")


def test_build_post_content_segments_and_imgs():
    # 短文+2图：单条 post，文字按行成段，img 独占段落且在最后
    out = P._build_post_content("标题", "行1\n行2", ["k1", "k2"])
    assert len(out) == 1
    zh = out[0]["zh_cn"]
    assert zh["title"] == "标题"
    assert zh["content"] == [
        [{"tag": "text", "text": "行1"}],
        [{"tag": "text", "text": "行2"}],
        [{"tag": "img", "image_key": "k1"}],
        [{"tag": "img", "image_key": "k2"}],
    ]
    # 超长正文：拆多条，续条 title 加(续)、不带图（图只在首条）
    long = "字" * (P._TEXT_SEG + 5)
    out = P._build_post_content("T", long, ["k1"])
    assert len(out) == 2
    assert out[0]["zh_cn"]["title"] == "T"
    assert out[1]["zh_cn"]["title"] == "T(续)"
    assert all(p[0]["tag"] == "text" for p in out[1]["zh_cn"]["content"])
    # 无正文只有图：一条，仅图段落
    out = P._build_post_content("T", "", ["k1"])
    assert out == [{"zh_cn": {"title": "T",
                               "content": [[{"tag": "img", "image_key": "k1"}]]}}]
    # 图片数封顶 _MAX_IMGS_PER_MSG
    out = P._build_post_content("T", "x", [f"k{i}" for i in range(15)])
    imgs = [p for p in out[0]["zh_cn"]["content"] if p[0]["tag"] == "img"]
    assert len(imgs) == P._MAX_IMGS_PER_MSG


def test_img_mime():
    assert P._img_mime(b"\x89PNG\r\n\x1a\nxx") == ("image.png", "image/png")
    assert P._img_mime(b"GIF89a") == ("image.gif", "image/gif")
    assert P._img_mime(b"\xff\xd8\xffxx") == ("image.jpg", "image/jpeg")


def test_build_henry_text():
    p = {"time": "2026-09-03 15:09", "title": "", "text": "正文A"}
    assert P._build_henry_text(p) == "🟣【Henry】2026-09-03 15:09\n正文A"
    p2 = {"time": "2026-09-03 15:09", "title": "标题", "text": "正文"}
    assert P._build_henry_text(p2) == "🟣【Henry】2026-09-03 15:09\n标题\n正文"


def test_idnum_garbage():
    assert P._idnum({"id": "14271043"}) == 14271043
    assert P._idnum({"id": 123}) == 123
    assert P._idnum({}) == 0
    assert P._idnum({"id": "abc"}) == 0


def test_clean_feishu_body_strips_card_noise():
    # A姆爷卡片头（【公众号名】→ 说话人位，不进正文）+ 震哥62「3:」前缀 + 干净正文
    assert P._clean_feishu_body(
        "自定义机器人\n【姆爷的投资之路】\n\n麦格米特进了10%") == (
        "麦格米特进了10%", "姆爷的投资之路")
    assert P._clean_feishu_body("3:\n风偏小的，早盘低吸完") == ("风偏小的，早盘低吸完", "")
    assert P._clean_feishu_body("3：日内不动") == ("日内不动", "")
    assert P._clean_feishu_body("午盘0903：\n市场情绪还行") == ("午盘0903：\n市场情绪还行", "")
    assert P._clean_feishu_body("3:") == ("", "")
    assert P._clean_feishu_body("") == ("", "")
    # 说话人前缀：六边形野人等转发群（名字可含全角括号），单独成行或带转发时间尾缀
    assert P._clean_feishu_body(
        "【泡面加肉（大金融是渣男）】\n量化对你们太好了") == (
        "量化对你们太好了", "泡面加肉（大金融是渣男）")
    assert P._clean_feishu_body("【六边形野人】09-21 14:02\n没去") == ("没去", "六边形野人")
    # 问答体首行（问：【…】）不是说话人行：原样保留
    assert P._clean_feishu_body(
        "问：【0591】\n野哥接下来看什么？") == ("问：【0591】\n野哥接下来看什么？", "")


def test_speaker_same_origin():
    # 卡片标题与群名同源（含剥拉丁前缀再比）→ True：不当说话人标
    assert P._speaker_same_origin("A姆爷", "姆爷的投资之路") is True
    assert P._speaker_same_origin("A天赢居", "天赢居") is True
    assert P._speaker_same_origin("六边形野人", "六边形野人") is True
    # 空值 → False（无说话人/无群名都不标）
    assert P._speaker_same_origin("震哥62", "") is False
    assert P._speaker_same_origin("", "泡面加肉") is False
    assert P._speaker_same_origin("", "") is False
    # 不同源 → False：要标说话人
    assert P._speaker_same_origin("六边形野人", "泡面加肉（大金融是渣男）") is False
    assert P._speaker_same_origin("六边形野人", "全能的野人") is False
    assert P._speaker_same_origin("首富群", "六边形野人") is False


def test_build_feishu_text_keeps_body_and_ocr():
    row = {"created_at": "2026-09-03T10:26:03",
           "content_text": "自定义机器人\n【姆爷的投资之路】\n\n麦格米特进了10%",
           "ocr_text": ""}
    assert P._build_feishu_text(row, "A姆爷") == (
        "【A姆爷】09-03 10:26\n麦格米特进了10%")
    # 震哥62：正文只有前缀，OCR 文字承载内容
    row2 = {"created_at": "2026-09-03T11:35:02", "content_text": "3：", "ocr_text": "中际翻红"}
    assert P._build_feishu_text(row2, "震哥62") == "【震哥62】09-03 11:35\n中际翻红"
    # OCR 终态空格标记：不算内容
    row3 = {"created_at": "2026-09-03T10:00:00", "content_text": "纯文字", "ocr_text": " "}
    assert P._build_feishu_text(row3, "🍊不糊涂").endswith("纯文字")
    # 说话人以「名字：」进正文首行（六边形野人等转发群）
    row4 = {"created_at": "2026-09-21T14:39:00",
            "content_text": "【全能的野人】\n我发布了新作品，快来看看！",
            "ocr_text": ""}
    assert P._build_feishu_text(row4, "六边形野人") == (
        "【六边形野人】09-21 14:39\n全能的野人：我发布了新作品，快来看看！")
    # 名字后带转发时间的变体：整行剥掉，时间不重复
    row5 = {"created_at": "2026-09-21T14:05:00",
            "content_text": "【六边形野人】09-21 14:02\n去的时候，给你们报备",
            "ocr_text": ""}
    assert P._build_feishu_text(row5, "首富群") == (
        "【首富群】09-21 14:05\n六边形野人：去的时候，给你们报备")
    # 正文空（视频/图片消息）：说话人拼 OCR；OCR 也空仍保留名字
    row6 = {"created_at": "2026-09-21T15:00:00", "content_text": "【泡面加肉】",
            "ocr_text": "图里的字"}
    assert P._build_feishu_text(row6, "六边形野人") == (
        "【六边形野人】09-21 15:00\n泡面加肉：图里的字")
    row7 = {"created_at": "2026-09-21T15:01:00", "content_text": "【泡面加肉】",
            "ocr_text": " "}
    assert P._build_feishu_text(row7, "六边形野人") == (
        "【六边形野人】09-21 15:01\n泡面加肉：")


# ── 配置：来源群清洗 / 防回环 / 旧键迁移 ────────────────────────────────────

ZHENGE = P._DEFAULT_SRC_CHATS[0]["chat_id"]      # 震哥62
MUYE = P._DEFAULT_SRC_CHATS[1]["chat_id"]        # A姆爷


def test_chat_emoji_of():
    # 默认来源群带彩色标注；未知群返回 ''（不加标注）
    assert P._chat_emoji_of(ZHENGE) == "🟠"
    assert P._chat_emoji_of(MUYE) == "🔵"
    assert P._chat_emoji_of("oc_unknown") == ""


def test_clean_source_chats_pure():
    # 去空 / 去重 / 剔除目标群（防回环第 1 层）
    out = P._clean_source_chats(
        [{"chat_id": "oc_t", "name": "目标"}, {"chat_id": "oc_z", "name": "震哥"},
         {"chat_id": "oc_z", "name": "dup"}, {"chat_id": "", "name": "空"},
         "不是dict"], "oc_t")
    assert out == [{"chat_id": "oc_z", "name": "震哥", "emoji": ""}]


def test_load_source_chats_filters_target_and_falls_back(isolated_db):
    db.app_config_set("push:target_chat", "oc_t")
    db.app_config_set("push:source_chats", json.dumps(
        [{"chat_id": "oc_t", "name": "目标"}, {"chat_id": "oc_z", "name": "震哥", "emoji": "🟠"},
         {"chat_id": "oc_z", "name": "dup"}, {"chat_id": "", "name": "空"}], ensure_ascii=False))
    chats = P._load_source_chats()
    assert [c["chat_id"] for c in chats] == ["oc_z"]
    assert chats[0]["emoji"] == "🟠"
    # 坏 JSON → 默认三人（防回环第 2 层：默认也不含目标群）
    db.app_config_set("push:source_chats", "not-json{{")
    chats = P._load_source_chats()
    assert [c["chat_id"] for c in chats] == [c["chat_id"] for c in P._DEFAULT_SRC_CHATS]
    assert all(c["chat_id"] != "oc_t" for c in chats)


def test_migrate_legacy_cfg(isolated_db):
    db.app_config_set("qq_push:fenchuan_max_id", "110")
    db.app_config_set("qq_push:count_henry", "7")
    db.app_config_set("qq_push:count_feishu", "3")
    db.app_config_set("qq_push:enabled", "0")
    db.app_config_set("qq_push:feishu_chats",
                      json.dumps([{"chat_id": "oc_x", "name": "X"}]))
    P._migrate_legacy_cfg()
    assert db.app_config_get("push:fenchuan_max_id") == "110"    # 水位保连续
    assert db.app_config_get("push:count_henry") == "7"
    assert db.app_config_get("push:count_feishu") == "3"
    assert db.app_config_get("push:enabled") == "0"
    assert json.loads(db.app_config_get("push:source_chats")) == [
        {"chat_id": "oc_x", "name": "X"}]
    # 旧键已清空；再跑幂等
    assert db.app_config_get("qq_push:fenchuan_max_id", "") == ""
    P._migrate_legacy_cfg()
    assert db.app_config_get("push:fenchuan_max_id") == "110"
    # 新键非空时旧键不覆盖（用户已改新配置的场景）
    db.app_config_set("qq_push:fenchuan_max_id", "999")
    P._migrate_legacy_cfg()
    assert db.app_config_get("push:fenchuan_max_id") == "110"


def test_config_payload(isolated_db):
    db.app_config_set("push:target_chat", "oc_target")
    db.app_config_set("feishu:apps", json.dumps([{
        "id": "app1", "name": "bot", "app_id": "cli_1", "app_secret": "s"}]))
    _fs_insert("a", MUYE, text="x")
    payload = P._config_payload()
    assert payload["enabled"] is True
    assert payload["target_chat"] == "oc_target"
    assert payload["send_app"]["id"] == "app1"
    assert payload["pending_feishu"] == 1


def test_summary_target_fallback_and_config(isolated_db):
    """总结群目标：未配置回落主目标群；空串=取消独立总结群；payload/config 读写。"""
    db.app_config_set("push:target_chat", "oc_main")
    assert P._get_summary_target_chat() == "oc_main"
    db.app_config_set("push:target_chat_summary", "oc_sum")
    assert P._get_summary_target_chat() == "oc_sum"
    db.app_config_set("push:target_chat_summary", "")
    assert P._get_summary_target_chat() == "oc_main"
    # set_config 路由写入 + payload 暴露配置值（群名查不到=空串）
    P.set_config(P.PushConfig(target_chat_summary="oc_sum"))
    assert db.app_config_get("push:target_chat_summary") == "oc_sum"
    payload = P._config_payload()
    assert payload["target_chat_summary"] == "oc_sum"
    assert payload["target_name_summary"] == ""


# ── feishu claim 条件矩阵（DB 层）──────────────────────────────────────────

def _fs_insert(mid, chat_id, text="", raw="", ocr="", created="2026-09-03T10:00:00",
               app_id="app1", msg_type="post", sender_id="cli_x"):
    db.feishu_upsert_messages([{
        "message_id": mid, "chat_id": chat_id, "chat_name": "",
        "sender_id": sender_id, "msg_type": msg_type, "content_text": text,
        "content_raw": raw, "created_at": created, "app_id": app_id,
    }])
    if ocr:
        db.feishu_set_ocr_text(mid, ocr)


def test_fs_claim_push_matrix(isolated_db):
    # a: 无媒体纯文本 → 可推
    _fs_insert("a", MUYE, text="麦格米特进了10%", created="2026-09-03T10:00:00")
    # b: 含图 + OCR 已回填 → 可推（post 卡片图在 elements 的 img 元素里）
    _fs_insert("b", MUYE,
               raw='{"title":"t","elements":[[{"tag":"img","image_key":"img_b"}]]}',
               ocr="图里的字", created="2026-09-03T10:01:00")
    # c: 含图 OCR 在途 → 不捞
    _fs_insert("c", MUYE,
               raw='{"title":"t","elements":[[{"tag":"img","image_key":"img_c"}]]}',
               created="2026-09-03T10:02:00")
    # d: 含视频(mp4 直链卡片) + OCR 终态空格 → 可推（无文字但终态）
    _fs_insert("d", ZHENGE,
               raw='{"title":"t","elements":[[{"tag":"a","href":"http://x/a.mp4"}]]}',
               ocr=" ", created="2026-09-03T10:03:00")
    # e: 非来源群 → 永不捞（防回环第 3 层：claim 只捞来源群）
    _fs_insert("e", "oc_other", text="别的群", created="2026-09-03T10:04:00")
    # f: 已推 → 不捞
    _fs_insert("f", MUYE, text="推过了", created="2026-09-03T10:05:00")
    db.feishu_msg_mark_pushed("f", 1)
    # g: 系统消息（加退群/admin 设置变更）→ 不是聊天内容，不捞也不计待推
    _fs_insert("g", MUYE, text="{admin}开启了 全部成员可发言",
               msg_type="system", created="2026-09-03T10:06:00")

    chats = [c["chat_id"] for c in P._DEFAULT_SRC_CHATS]
    rows = db.feishu_msg_claim_push(chats, 10)
    assert [r["message_id"] for r in rows] == ["a", "b", "d"]   # created_at ASC
    assert db.feishu_msg_pending_push_count(chats) == 4         # c 在途也算待推

    db.feishu_msg_mark_pushed("a", 1)
    db.feishu_msg_mark_pushed("b", 3)                           # 放弃也不再捞
    rows = db.feishu_msg_claim_push(chats, 10)
    assert [r["message_id"] for r in rows] == ["d"]
    # c 的 OCR 回填后变可推
    db.feishu_set_ocr_text("c", "文字来了")
    rows = db.feishu_msg_claim_push(chats, 10)
    assert {r["message_id"] for r in rows} == {"c", "d"}


def test_fs_claim_only_configured_chats(isolated_db):
    # 配置成只剩一个群：只捞该群
    db.app_config_set("push:source_chats",
                      json.dumps([{"chat_id": ZHENGE, "name": "震哥62"}], ensure_ascii=False))
    _fs_insert("a", ZHENGE, text="震哥的", created="2026-09-03T10:00:00")
    _fs_insert("b", MUYE, text="姆爷的", created="2026-09-03T10:01:00")
    chats = [c["chat_id"] for c in P._load_source_chats()]
    assert chats == [ZHENGE]
    rows = db.feishu_msg_claim_push(chats, 10)
    assert [r["message_id"] for r in rows] == ["a"]


# ── 六野会镜像守望（换群后自动接新镜像飞书群）──────────────────────────────

BOT = "cli_c08abc1da138d00f"          # 外部转投 bot（与线上同号）


def _seed_active_watch():
    """种一个在有效期内的守望配置。

    键缺省时走 _DEFAULT_WATCH，其 until 是固定日期（2026-10-07 已过期，
    按设计到期自动关守望）——测试若依赖默认值就会随墙钟失效，必须自备。
    """
    db.app_config_set("push:mirror_watch", json.dumps({
        "speakers": ["【泡面加肉", "【全能的野人"],
        "name": "六边形野人", "emoji": "🔴", "until": "2099-12-31",
    }, ensure_ascii=False))


def test_watch_adopts_new_mirror_chat(isolated_db):
    _seed_active_watch()
    recent = (datetime.now() - timedelta(hours=1)).isoformat()
    # 新镜像群：转投 bot 近期消息带六野会独有说话人签名
    _fs_insert("w1", "oc_new_mirror", text="【泡面加肉（大金融是渣男）】\n新群开张",
               msg_type="text", created=recent, sender_id=BOT)
    P._watch_mirror_group()
    chats = P._load_source_chats()
    assert {"chat_id": "oc_new_mirror", "name": "六边形野人",
            "emoji": "🔴"} in chats
    # 幂等：再跑不重复加
    P._watch_mirror_group()
    assert [c["chat_id"] for c in P._load_source_chats()].count("oc_new_mirror") == 1


def test_watch_ignores_nonbot_old_known(isolated_db):
    _seed_active_watch()
    recent = (datetime.now() - timedelta(hours=1)).isoformat()
    old = (datetime.now() - timedelta(days=10)).isoformat()
    # 非转投 bot 发的同样文字（普通用户）→ 不认
    _fs_insert("n1", "oc_a", text="【泡面加肉（大金融是渣男）】\n假消息",
               msg_type="text", created=recent)
    # 转投 bot 但消息太老（出 3 天窗口）→ 不认
    _fs_insert("n2", "oc_b", text="【泡面加肉（大金融是渣男）】\n旧消息",
               msg_type="text", created=old, sender_id=BOT)
    # 转投 bot、够新、但群已是来源群（A姆爷）→ 不认（排除名单兜底）
    _fs_insert("n3", MUYE, text="【泡面加肉（大金融是渣男）】\n来源群里的",
               msg_type="text", created=recent, sender_id=BOT)
    P._watch_mirror_group()
    ids = [c["chat_id"] for c in P._load_source_chats()]
    assert "oc_a" not in ids and "oc_b" not in ids
    assert ids.count(MUYE) == 1


def test_watch_disabled_by_config(isolated_db):
    recent = (datetime.now() - timedelta(hours=1)).isoformat()
    db.app_config_set("push:mirror_watch", json.dumps({"speakers": []}))
    _fs_insert("w1", "oc_new_mirror", text="【泡面加肉（大金融是渣男）】\n新群开张",
               msg_type="text", created=recent, sender_id=BOT)
    P._watch_mirror_group()
    assert "oc_new_mirror" not in [c["chat_id"] for c in P._load_source_chats()]


# ── 发送 mock 工具 ─────────────────────────────────────────────────────────

def _mock_send(monkeypatch, sent):
    """种一个可用发送应用 + mock 底层飞书调用；返回上传记录列表。

    crawl/ocr 一并 no-op——种了应用后真函数会试图拉消息触网。
    """
    db.app_config_set("feishu:apps", json.dumps([{
        "id": "app1", "name": "bot", "app_id": "cli_1", "app_secret": "s",
    }], ensure_ascii=False))
    monkeypatch.setattr(P._fs, "get_tenant_access_token",
                        lambda app_id, app_secret, force=False: "tat")

    def fake_send(tat, receive_id, msg_type, content):
        sent.append((receive_id, msg_type, content))
        return {"message_id": "om_x"}
    monkeypatch.setattr(P._fs, "send_message", fake_send)

    ups = []

    def fake_upload(tat, data, filename="image.jpg", mime="image/jpeg"):
        ups.append((filename, mime))
        return f"ik_{len(data)}"
    monkeypatch.setattr(P._fs, "upload_image", fake_upload)

    async def no_crawl(chat_ids, reason="push"):
        return {"chats": len(chat_ids), "added": 0, "error": ""}

    async def no_ocr(chat_ids, limit=10):
        return {"processed": 0, "skipped": 0}

    monkeypatch.setattr(P.feishu, "crawl_chats_once", no_crawl)
    monkeypatch.setattr(P.feishu, "ocr_chats_once", no_ocr)
    return ups


# ── Henry 帖（fenchuan 快照）───────────────────────────────────────────────

def _mk_snap(tmp_ids, max_id=None, updated_at=None):
    posts = [{"id": str(i), "title": "", "author": "Henry",
              "text": f"帖子{i}", "time": "2026-09-03 15:09",
              "images": []} for i in tmp_ids]
    return {"posts": posts, "updated_at": updated_at or 9999999999,
            "max_id": max_id or (max(tmp_ids) if tmp_ids else 0),
            "status": "ok", "error": "", "qz_id": "105371"}


def test_fenchuan_first_run_initializes_watermark(isolated_db, monkeypatch):
    db.app_config_set("fenchuan:cache",
                      json.dumps(_mk_snap([100, 105, 110]), ensure_ascii=False))
    sent = []
    _mock_send(monkeypatch, sent)
    out = asyncio.run(P._push_fenchuan_round())
    assert out["claimed"] == 0 and out["watermark"] == 110   # 首启只初始化水位
    assert sent == []                                        # 不推历史
    assert db.app_config_get("push:fenchuan_max_id") == "110"


def test_fenchuan_pushes_new_posts_in_id_order(isolated_db, monkeypatch):
    db.app_config_set("push:target_chat", "oc_target")
    db.app_config_set("fenchuan:cache",
                      json.dumps(_mk_snap([100, 105, 110]), ensure_ascii=False))
    sent = []
    _mock_send(monkeypatch, sent)
    asyncio.run(P._push_fenchuan_round())                    # 初始化水位 110

    db.app_config_set("fenchuan:cache",
                      json.dumps(_mk_snap([100, 105, 110, 115, 120]), ensure_ascii=False))
    out = asyncio.run(P._push_fenchuan_round())
    assert out["done"] == 2 and out["watermark"] == 120      # 按 id 升序推到 120
    assert len(sent) == 2                                    # 每帖一条卡片
    assert sent[0][0] == "oc_target" and sent[0][1] == "interactive"
    assert sent[0][2]["header"]["title"]["content"] == "🟣【Henry】2026-09-03 15:09"
    assert sent[0][2]["body"]["elements"] == [{"tag": "markdown", "content": "帖子115"}]
    assert sent[1][2]["body"]["elements"] == [{"tag": "markdown", "content": "帖子120"}]
    assert db.app_config_get("push:fenchuan_max_id") == "120"
    assert db.app_config_get("push:count_henry") == "2"

    # 再跑一轮：无新帖不推
    out = asyncio.run(P._push_fenchuan_round())
    assert out["claimed"] == 0 and len(sent) == 2


def test_fenchuan_post_with_images(isolated_db, monkeypatch):
    db.app_config_set("push:target_chat", "oc_target")
    db.app_config_set("push:fenchuan_max_id", "99")          # 跳过首启初始化
    db.app_config_set("fenchuan:cache", json.dumps({
        "posts": [{"id": "100", "title": "T", "author": "Henry", "text": "正文",
                   "time": "2026-09-03 15:09",
                   "images": [{"full": "http://x/1.jpg"}, {"full": "http://x/2.jpg"}]}],
        "updated_at": 9999999999, "max_id": 100,
        "status": "ok", "error": "", "qz_id": "1"}, ensure_ascii=False))
    sent = []
    ups = _mock_send(monkeypatch, sent)
    monkeypatch.setattr(P, "_download_henry_image", lambda url: b"abcdef")  # 6B → ik_6
    out = asyncio.run(P._push_fenchuan_round())
    assert out["done"] == 1
    assert len(ups) == 2                                     # 两图都下载+上传
    els = sent[0][2]["body"]["elements"]
    assert els[0] == {"tag": "markdown", "content": "T\n正文"}
    assert [e["img_key"] for e in els[1:]] == ["ik_6", "ik_6"]   # 两图平铺正文后


def test_fenchuan_failure_keeps_watermark(isolated_db, monkeypatch):
    db.app_config_set("push:target_chat", "oc_target")
    db.app_config_set("fenchuan:cache",
                      json.dumps(_mk_snap([100, 110]), ensure_ascii=False))
    sent = []
    _mock_send(monkeypatch, sent)
    asyncio.run(P._push_fenchuan_round())                    # 水位 110

    db.app_config_set("fenchuan:cache",
                      json.dumps(_mk_snap([100, 110, 115]), ensure_ascii=False))

    def boom(tat, receive_id, msg_type, content):
        raise RuntimeError("feishu send down")
    monkeypatch.setattr(P._fs, "send_message", boom)
    out = asyncio.run(P._push_fenchuan_round())
    assert out["done"] == 0
    assert db.app_config_get("push:fenchuan_max_id") == "110"   # 水位不动，下轮重试


def test_fenchuan_empty_snapshot_noop(isolated_db, monkeypatch):
    db.app_config_set("fenchuan:cache", "")                   # fenchuan 未启用
    sent = []
    _mock_send(monkeypatch, sent)
    out = asyncio.run(P._push_fenchuan_round())
    assert out == {"claimed": 0}
    assert sent == []


# ── 飞书群转发（震哥62 / A姆爷 / 🍊不糊涂 / 六野会…）────────────────────────

def test_push_feishu_round_full_link(isolated_db, monkeypatch):
    db.app_config_set("push:target_chat", "oc_target")
    # 无媒体一条 + 含图一条（OCR 已回填）
    _fs_insert("m1", MUYE, text="自定义机器人\n【姆爷的投资之路】\n\n麦格米特进了10%",
               created="2026-09-03T10:00:00")
    _fs_insert("m2", ZHENGE,
               raw='{"title":"t","elements":[[{"tag":"img","image_key":"img_2"}]]}',
               ocr="中际翻红", created="2026-09-03T10:01:00")

    async def fake_tokens(app_ids):
        return {a: f"tok-{a}" for a in app_ids}
    monkeypatch.setattr(P, "_ensure_fs_tokens", fake_tokens)
    monkeypatch.setattr(P, "_download_feishu_image",
                        lambda tok, mid, key: b"0123456789")   # 10B → ik_10

    sent = []
    _mock_send(monkeypatch, sent)
    out = asyncio.run(P._push_feishu_round())
    assert out == {"claimed": 2, "done": 2, "skipped": 0}
    # m1: 纯文字一张卡片；m2: 文字（含OCR）+图合并一张卡片
    assert len(sent) == 2
    rid, mt, c1 = sent[0]
    assert rid == "oc_target" and mt == "interactive"
    assert c1["header"]["title"]["content"] == "🔵【A姆爷】09-03 10:00"
    assert c1["body"]["elements"] == [{"tag": "markdown", "content": "麦格米特进了10%"}]
    _, _, c2 = sent[1]
    assert c2["header"]["title"]["content"] == "🟠【震哥62】09-03 10:01"
    c2_els = c2["body"]["elements"]
    assert c2_els[0] == {"tag": "markdown", "content": "中际翻红"}
    assert c2_els[1]["img_key"] == "ik_10"
    # mark + 计数 + 日志 + 不再捞
    chats = [c["chat_id"] for c in P._DEFAULT_SRC_CHATS]
    assert db.feishu_msg_claim_push(chats, 10) == []
    assert db.app_config_get("push:count_feishu") == "2"
    logs = json.loads(db.app_config_get("push:log", "[]"))
    assert [l["source"] for l in logs] == ["震哥62", "A姆爷"]
    assert all(l["ok"] for l in logs)


def test_feishu_textonly_fallback_message(isolated_db, monkeypatch):
    # 正文被清洗成空（「3:」+ OCR 空格终态）且无图：降级纯 text 消息只发标题
    db.app_config_set("push:target_chat", "oc_target")
    _fs_insert("m9", ZHENGE, text="3:", ocr=" ", created="2026-09-03T10:00:00")
    sent = []
    _mock_send(monkeypatch, sent)
    out = asyncio.run(P._push_feishu_round())
    assert out["done"] == 1
    assert sent[0][1] == "text"
    assert sent[0][2] == {"text": "🟠【震哥62】09-03 10:00"}


def test_upload_fail_skips_image_message_still_sends(isolated_db, monkeypatch):
    # 图片上传失败（如 im:resource 未开）：跳图仍发文字，消息不算失败
    db.app_config_set("push:target_chat", "oc_target")
    sent = []
    _mock_send(monkeypatch, sent)

    async def fake_tokens(app_ids):
        return {a: f"tok-{a}" for a in app_ids}
    monkeypatch.setattr(P, "_ensure_fs_tokens", fake_tokens)
    monkeypatch.setattr(P, "_download_feishu_image", lambda tok, mid, key: b"0123456789")

    def up_boom(tat, data, filename="image.jpg", mime="image/jpeg"):
        raise RuntimeError("im:resource not open")
    monkeypatch.setattr(P._fs, "upload_image", up_boom)
    _fs_insert("m8", ZHENGE,
               raw='{"title":"t","elements":[[{"tag":"img","image_key":"img_8"}]]}',
               ocr="文字", created="2026-09-03T10:00:00")
    out = asyncio.run(P._push_feishu_round())
    assert out["done"] == 1
    assert len(sent) == 1 and sent[0][1] == "interactive"
    els = sent[0][2]["body"]["elements"]
    assert els == [{"tag": "markdown", "content": "文字"}]   # 无图元素


def test_push_feishu_round_media_without_token_kept(isolated_db, monkeypatch):
    # 含图但所属应用拿不到 token：留待下轮（不 mark、不计失败）
    db.app_config_set("push:target_chat", "oc_target")
    _fs_insert("m3", ZHENGE,
               raw='{"title":"t","elements":[[{"tag":"img","image_key":"img_3"}]]}',
               ocr="文字", created="2026-09-03T10:00:00")

    async def no_tokens(app_ids):
        return {}
    monkeypatch.setattr(P, "_ensure_fs_tokens", no_tokens)
    sent = []
    _mock_send(monkeypatch, sent)
    out = asyncio.run(P._push_feishu_round())
    assert out == {"claimed": 1, "done": 0, "skipped": 0}
    assert sent == []
    chats = [c["chat_id"] for c in P._DEFAULT_SRC_CHATS]
    assert db.feishu_msg_pending_push_count(chats) == 1     # 仍在待推


def test_push_feishu_round_gives_up_after_attempts(isolated_db, monkeypatch):
    db.app_config_set("push:target_chat", "oc_target")
    _fs_insert("m4", MUYE, text="重试", created="2026-09-03T10:00:00")
    sent = []
    _mock_send(monkeypatch, sent)

    def boom(tat, receive_id, msg_type, content):
        raise RuntimeError("feishu send down")
    monkeypatch.setattr(P._fs, "send_message", boom)
    for _ in range(P._MAX_ATTEMPTS - 1):
        out = asyncio.run(P._push_feishu_round())
        assert out["done"] == 0
    out = asyncio.run(P._push_feishu_round())               # 第 3 次耗尽 → 放弃
    assert out["skipped"] == 1
    chats = [c["chat_id"] for c in P._DEFAULT_SRC_CHATS]
    assert db.feishu_msg_claim_push(chats, 10) == []
    logs = json.loads(db.app_config_get("push:log", "[]"))
    assert logs[0]["ok"] is False and logs[0]["source"] == "A姆爷"


def test_push_feishu_round_fast_path(isolated_db, monkeypatch):
    """快路径：每轮先定向抓取 + 定向 OCR（同轮即推的基础），参数是来源群。"""
    db.app_config_set("push:target_chat", "oc_target")
    _fs_insert("m6", MUYE, text="快路径", created="2026-09-03T10:00:00")
    sent = []
    _mock_send(monkeypatch, sent)
    calls = []

    async def fake_crawl(chat_ids, reason="push"):
        calls.append(("crawl", tuple(chat_ids), reason))
        return {"chats": len(chat_ids), "added": 0, "error": ""}

    async def fake_ocr(chat_ids, limit=10):
        calls.append(("ocr", tuple(chat_ids), limit))
        return {"processed": 0, "skipped": 0}

    monkeypatch.setattr(P.feishu, "crawl_chats_once", fake_crawl)
    monkeypatch.setattr(P.feishu, "ocr_chats_once", fake_ocr)
    out = asyncio.run(P._push_feishu_round())
    assert out["done"] == 1
    assert calls[0][0] == "crawl" and calls[1][0] == "ocr"
    assert calls[0][2] == "push"
    assert set(calls[0][1]) == {c["chat_id"] for c in P._DEFAULT_SRC_CHATS}

    # 快路径抛异常：只告警不阻塞，照常转发已有可推消息
    async def boom(chat_ids, *a, **kw):
        raise RuntimeError("feishu down")

    monkeypatch.setattr(P.feishu, "crawl_chats_once", boom)
    monkeypatch.setattr(P.feishu, "ocr_chats_once", boom)
    _fs_insert("m7", MUYE, text="失败也不阻塞", created="2026-09-03T10:05:00")
    out2 = asyncio.run(P._push_feishu_round())
    assert out2["done"] == 1


# ── 震哥62 裸说话人行 + 邻近去重（同步 bot 重复投递）──────────────────────

def test_zg62_bare_speaker_line():
    # 白名单命中（长名/带空格名只能靠白名单）
    assert P._is_zg62_speaker_line("Zz")
    assert P._is_zg62_speaker_line("3")
    assert P._is_zg62_speaker_line("三块广告牌")
    assert P._is_zg62_speaker_line("Allan 胡钦品")
    # ≤4 字无标点兜底（新面孔）
    assert P._is_zg62_speaker_line("新来的")
    # 正文/回复引用/分隔线/链接/at/长正文行 均不命中
    assert not P._is_zg62_speaker_line("回复 3：在吗")
    assert not P._is_zg62_speaker_line("`----`")
    assert not P._is_zg62_speaker_line("http://x/a.mp4")
    assert not P._is_zg62_speaker_line("@Zz")
    assert not P._is_zg62_speaker_line("长线角度有逻辑的都能拿")   # 10 字正文行
    assert not P._is_zg62_speaker_line("")


def test_clean_feishu_body_bare_speaker():
    text = "Zz\n回复 冲高果断跑：三哥应该是满仓吧\n`----`\n今天稍微留了点仓位"
    body, speaker = P._clean_feishu_body(text, bare_speaker=True)
    assert speaker == "Zz"
    assert body == "回复 冲高果断跑：三哥应该是满仓吧\n`----`\n今天稍微留了点仓位"
    # 开关关（非震哥62 群）：名字原样留在正文，旧行为不变
    body2, speaker2 = P._clean_feishu_body(text)
    assert speaker2 == "" and body2.startswith("Zz\n")
    # 无名字行的消息（首行直接是回复引用）：不误伤
    body3, speaker3 = P._clean_feishu_body("回复 3：在吗", bare_speaker=True)
    assert speaker3 == "" and body3 == "回复 3：在吗"
    # 「3」作名字行 + mp4 视频消息（三哥常发）
    body4, speaker4 = P._clean_feishu_body("3\nhttp://x/a.mp4", bare_speaker=True)
    assert speaker4 == "3" and body4 == "http://x/a.mp4"


def test_feishu_msg_has_pushed_twin(isolated_db):
    # 同步 bot 秒级连投两遍（不同 message_id、内容一字不差，2026-09-22 实测形态）
    _fs_insert("t1", ZHENGE, text="同一句话", created="2026-09-22T19:01:51.291000")
    _fs_insert("t2", ZHENGE, text="同一句话", created="2026-09-22T19:01:51.631000")
    db.feishu_msg_mark_pushed("t1", 1)
    kw = dict(chat_id=ZHENGE, sender_id="cli_x", sender_type="user",
              content_text="同一句话")
    # t2 视角：存在已推孪生 t1
    assert db.feishu_msg_has_pushed_twin(created_at="2026-09-22T19:01:51.631000",
                                         exclude_message_id="t2", **kw)
    # t1 视角：t2 未推，无孪生（先到的不会被跳过）
    assert not db.feishu_msg_has_pushed_twin(created_at="2026-09-22T19:01:51.291000",
                                             exclude_message_id="t1", **kw)
    # 窗口外（>5s）不算
    assert not db.feishu_msg_has_pushed_twin(created_at="2026-09-22T19:02:20.000000",
                                             exclude_message_id="t2", **kw)
    # 内容不同不算
    assert not db.feishu_msg_has_pushed_twin(
        created_at="2026-09-22T19:01:51.631000",
        chat_id=ZHENGE, sender_id="cli_x", sender_type="user", content_text="另一句话")


def test_push_feishu_round_dedup_twin(isolated_db, monkeypatch):
    """两条孪生消息同轮 claim：只推第一条，第二条跳过并标记（防成对转发）。"""
    db.app_config_set("push:target_chat", "oc_target")
    _fs_insert("d1", ZHENGE, text="Zz\n早盘除了东山，其他都高抛了一些做了收缩",
               created="2026-09-22T19:06:03.562000")
    _fs_insert("d2", ZHENGE, text="Zz\n早盘除了东山，其他都高抛了一些做了收缩",
               created="2026-09-22T19:06:03.811000")
    sent = []
    _mock_send(monkeypatch, sent)
    out = asyncio.run(P._push_feishu_round())
    assert out == {"claimed": 2, "done": 1, "skipped": 0}
    assert len(sent) == 1                       # 只推第一条
    # 震哥62 裸名字行 → 说话人以「Zz：」进正文首行
    _, mt, content = sent[0]
    assert mt == "interactive"
    assert content["body"]["elements"] == [
        {"tag": "markdown",
         "content": "Zz：早盘除了东山，其他都高抛了一些做了收缩"}]
    # 两条都标记完，下轮不再捞
    chats = [c["chat_id"] for c in P._DEFAULT_SRC_CHATS]
    assert db.feishu_msg_claim_push(chats, 10) == []
    # 跳过也记一条日志（状态页可见去重生效）
    logs = json.loads(db.app_config_get("push:log", "[]"))
    assert any(l["summary"].startswith("重复跳过") for l in logs)


# ── _push_round（门禁 + 双源）──────────────────────────────────────────────

def test_push_round_skips_when_no_target(isolated_db):
    out = asyncio.run(P._push_round())
    assert out == {"skipped": "no_target"}


def test_push_round_skips_when_no_send_app(isolated_db):
    db.app_config_set("push:target_chat", "oc_target")     # 无 feishu:apps → 无发送应用
    out = asyncio.run(P._push_round())
    assert out == {"skipped": "no_send_app"}


def test_push_round_runs_both_sources(isolated_db, monkeypatch):
    db.app_config_set("push:target_chat", "oc_target")
    sent = []
    _mock_send(monkeypatch, sent)
    # fenchuan 侧已初始化水位且有一条新帖；飞书侧一条待推
    db.app_config_set("fenchuan:cache",
                      json.dumps(_mk_snap([100, 110]), ensure_ascii=False))
    asyncio.run(P._push_fenchuan_round())                  # 水位 110
    db.app_config_set("fenchuan:cache",
                      json.dumps(_mk_snap([100, 110, 111]), ensure_ascii=False))
    _fs_insert("m5", MUYE, text="三分支", created="2026-09-03T10:00:00")

    out = asyncio.run(P._push_round())
    assert out["fenchuan"]["done"] == 1 and out["feishu"]["done"] == 1


def test_push_round_migrates_legacy_watermark(isolated_db, monkeypatch):
    # 旧 qq_push:fenchuan_max_id 经 _push_round 迁移：水位连续、不重推历史
    db.app_config_set("qq_push:fenchuan_max_id", "105")
    db.app_config_set("fenchuan:cache",
                      json.dumps(_mk_snap([100, 105, 110]), ensure_ascii=False))
    sent = []
    _mock_send(monkeypatch, sent)
    db.app_config_set("push:target_chat", "oc_target")
    out = asyncio.run(P._push_round())
    assert out["fenchuan"]["done"] == 1                    # 只推 110
    assert db.app_config_get("push:fenchuan_max_id") == "110"
    assert db.app_config_get("qq_push:fenchuan_max_id", "") == ""


# ── 兜底转发（分享/赠送结尾，来源群之外 → 目标群）──────────────────────────

def test_load_filter_suffixes_default_off_custom(isolated_db):
    # 缺省（键不存在）= 关（按内容过滤范围大易误转，须显式开启）
    assert P._load_filter_suffixes() == []
    # "0"/off = 关
    db.app_config_set("push:filter_suffixes", "0")
    assert P._load_filter_suffixes() == []
    db.app_config_set("push:filter_suffixes", "off")
    assert P._load_filter_suffixes() == []
    # JSON 数组 = 自定义开启
    db.app_config_set("push:filter_suffixes", json.dumps(["福利"], ensure_ascii=False))
    assert P._load_filter_suffixes() == ["福利"]
    # 坏 JSON / 非数组 → 回退默认=关
    db.app_config_set("push:filter_suffixes", "{bad")
    assert P._load_filter_suffixes() == []
    db.app_config_set("push:filter_suffixes", '"text"')
    assert P._load_filter_suffixes() == []


def test_fs_claim_push_filtered_matrix(isolated_db):
    ex = [MUYE, "oc_target"]
    # 来源群消息 → 排除（全量转发路已覆盖，防重复推）
    _fs_insert("s1", MUYE, text="跟大家分享", created="2026-09-03T10:00:00")
    # 命中：结尾「的分享」（网盘资源型）
    _fs_insert("s2", "oc_other",
               text="通过网盘分享的文件：周策略.pdf\n--来自百度网盘超级会员v4的分享",
               created="2026-09-03T10:01:00")
    # 命中：赠送结尾
    _fs_insert("s3", "oc_other", text="点赞满 66 赠送", created="2026-09-03T10:02:00")
    # 命中：尾随空白 TRIM 掉后仍按「分享」结尾
    _fs_insert("s4", "oc_other", text="资料分享 \n\t", created="2026-09-03T10:03:00")
    # 不命中：中段含「分享」非结尾
    _fs_insert("s5", "oc_other", text="盘中分享一段思路", created="2026-09-03T10:04:00")
    # 目标群 → 防回环永不捞
    _fs_insert("s6", "oc_target", text="资料分享", created="2026-09-03T10:05:00")
    # 已推 → 不捞
    _fs_insert("s7", "oc_other", text="推过的分享", created="2026-09-03T10:06:00")
    db.feishu_msg_mark_pushed("s7", 1)

    rows = db.feishu_msg_claim_push_filtered(ex, ["分享", "赠送"], 10)
    assert [r["message_id"] for r in rows] == ["s2", "s3", "s4"]   # created_at ASC
    # 含媒体 OCR 在途 → 不捞；OCR 终态且后缀命中 → 捞
    _fs_insert("s8", "oc_other",
               raw='{"title":"t","elements":[[{"tag":"img","image_key":"k"}]]}',
               created="2026-09-03T10:07:00")
    rows = db.feishu_msg_claim_push_filtered(ex, ["分享"], 10)
    assert [r["message_id"] for r in rows] == ["s2", "s4"]   # 只看「分享」后缀
    db.feishu_set_ocr_text("s8", "海报：资料分享")
    assert "s8" in [r["message_id"]
                    for r in db.feishu_msg_claim_push_filtered(ex, ["分享"], 10)]
    # OCR 终态空格（图里无文字）→ 不命中
    _fs_insert("s9", "oc_other",
               raw='{"title":"t","elements":[[{"tag":"img","image_key":"k2"}]]}',
               ocr=" ", created="2026-09-03T10:08:00")
    assert "s9" not in [r["message_id"]
                        for r in db.feishu_msg_claim_push_filtered(ex, ["分享"], 10)]
    # 待推计数同口径：s2/s3/s4/s8（s8 OCR 已回填可推）
    assert db.feishu_msg_pending_push_filtered_count(ex, ["分享", "赠送"]) == 4
    # 空后缀 / 空排除 → 空结果（防御）
    assert db.feishu_msg_claim_push_filtered(ex, [], 10) == []
    assert db.feishu_msg_claim_push_filtered([], ["分享"], 10) == []


def test_push_feishu_filtered_round_full_link(isolated_db, monkeypatch):
    db.app_config_set("push:target_chat", "oc_target")
    db.app_config_set("push:filter_suffixes",
                      json.dumps(["分享", "赠送"], ensure_ascii=False))
    sent = []
    _mock_send(monkeypatch, sent)
    # 非来源群网盘分享（chat_name 入库 → 标题显示群名）；来源群消息不重复推
    db.feishu_upsert_messages([{
        "message_id": "f1", "chat_id": "oc_other", "chat_name": "格兰投研",
        "sender_id": "u1", "msg_type": "text",
        "content_text": "20261108格兰：周策略.pdf\n链接: https://pan.baidu.com/s/1\n"
                        "--来自百度网盘超级会员v4的分享",
        "content_raw": "", "created_at": "2026-09-03T10:00:00", "app_id": "app1",
    }])
    _fs_insert("f2", MUYE, text="来源群不重复推", created="2026-09-03T10:01:00")

    out = asyncio.run(P._push_feishu_filtered_round())
    assert out == {"claimed": 1, "done": 1, "skipped": 0}
    assert len(sent) == 1
    rid, mt, c1 = sent[0]
    assert rid == "oc_target" and mt == "interactive"
    # 非来源群显示名：消息自带 chat_name（无配置 emoji）
    assert c1["header"]["title"]["content"] == "【格兰投研】09-03 10:00"
    assert c1["body"]["elements"] == [
        {"tag": "markdown", "content": "20261108格兰：周策略.pdf\n链接: https://pan.baidu.com/s/1\n--来自百度网盘超级会员v4的分享"},
    ]
    # mark + 计数 + 日志；来源群消息 f2 不在兜底路（留给全量路），不再捞
    assert db.feishu_msg_claim_push_filtered(["oc_x"], ["分享"], 10) == []
    assert db.app_config_get("push:count_feishu") == "1"
    logs = json.loads(db.app_config_get("push:log", "[]"))
    assert logs[0]["source"] == "格兰投研" and logs[0]["ok"] is True
    # f2 未被兜底路碰（pushed 仍 0）
    row = [r for r in db.feishu_msg_claim_push(
        [MUYE], 10) if r["message_id"] == "f2"]
    assert len(row) == 1


def test_push_feishu_filtered_round_disabled(isolated_db, monkeypatch):
    db.app_config_set("push:target_chat", "oc_target")
    sent = []
    _mock_send(monkeypatch, sent)
    db.app_config_set("push:filter_suffixes", "0")
    _fs_insert("f1", "oc_other", text="资料分享", created="2026-09-03T10:00:00")
    out = asyncio.run(P._push_feishu_filtered_round())
    assert out == {"claimed": 0}
    assert sent == []
    # 自定义后缀生效：只按新后缀匹配
    db.app_config_set("push:filter_suffixes", json.dumps(["福利"], ensure_ascii=False))
    _fs_insert("f2", "oc_other", text="点赞满 66 送福利", created="2026-09-03T10:01:00")
    out = asyncio.run(P._push_feishu_filtered_round())
    assert out == {"claimed": 1, "done": 1, "skipped": 0}
    assert len(sent) == 1


def test_set_config_filter_suffixes(isolated_db):
    db.app_config_set("push:target_chat", "oc_target")
    P.set_config(P.PushConfig(filter_suffixes=["分享", "福利"]))
    assert P._load_filter_suffixes() == ["分享", "福利"]
    P.set_config(P.PushConfig(filter_suffixes=[]))
    assert P._load_filter_suffixes() == []            # 空数组=关
    payload = P._config_payload()
    assert payload["filter_suffixes"] == []
    assert payload["pending_filtered"] == 0


# ── 卡片 2.0（长文折叠）────────────────────────────────────────────────────

def test_build_card_content_collapse_and_segments():
    # 短文直排 markdown + 图片平铺；长文/多行折叠进面板；(续) 分段
    out = P._build_card_content("T", "短", ["k1"])
    assert out[0]["schema"] == "2.0"
    assert out[0]["body"]["elements"] == [
        {"tag": "markdown", "content": "短"},
        {"tag": "img", "img_key": "k1",
         "alt": {"tag": "plain_text", "content": ""}},
    ]
    long = "\n".join(f"行{i}" for i in range(10))          # 10 行 → 折叠
    el = P._build_card_content("T", long, [])[0]["body"]["elements"][0]
    assert el["tag"] == "collapsible_panel" and el["expanded"] is False
    assert el["header"]["title"]["content"] == "展开查看全文"
    assert el["elements"][0]["content"] == long
    el = P._build_card_content("T", "x" * 121, [])[0]["body"]["elements"][0]
    assert el["tag"] == "collapsible_panel"                # 121 字 → 折叠
    el = P._build_card_content("T", "x" * 120, [])[0]["body"]["elements"][0]
    assert el["tag"] == "markdown"                         # 120 字整 → 直排
    out = P._build_card_content("T", "x" * (P._TEXT_SEG * 2 + 1), [])
    assert len(out) == 3                                   # 3 段 → 3 张卡片
    assert out[1]["header"]["title"]["content"] == "T(续)"
    assert out[1]["body"]["elements"][0]["tag"] == "collapsible_panel"


def test_card_send_failure_falls_back_to_post(isolated_db, monkeypatch):
    # 卡片被拒（旧客户端/组件异常）：同段回退 post 富文本，内容不丢
    db.app_config_set("push:target_chat", "oc_target")
    _fs_insert("mf", ZHENGE, text="早盘先看东山，不追高。\n下午再看收紧。",
               created="2026-09-03T10:00:00")

    async def fake_tokens(app_ids):
        return {a: f"tok-{a}" for a in app_ids}
    monkeypatch.setattr(P, "_ensure_fs_tokens", fake_tokens)
    sent = []
    _mock_send(monkeypatch, sent)                          # 种 feishu:apps + token

    def send(tat, receive_id, msg_type, content):
        sent.append((msg_type, content))
        if msg_type == "interactive":
            raise RuntimeError("card not supported")
        return {"message_id": "om_x"}
    monkeypatch.setattr(P._fs, "send_message", send)

    out = asyncio.run(P._push_feishu_round())
    assert out["done"] == 1
    assert sent[0][0] == "interactive"                     # 先试卡片
    assert sent[1][0] == "post"                            # 失败回退 post
    assert sent[1][1]["zh_cn"]["title"].startswith("🟠【震哥62】")
    assert sent[1][1]["zh_cn"]["content"] == [
        [{"tag": "text", "text": "早盘先看东山，不追高。"}],
        [{"tag": "text", "text": "下午再看收紧。"}],
    ]


# ── 第二目标群通道（pushed_extra / extra_target，首富欣哥 2026-11-10）──────

def test_extra_channel_round_full_link(isolated_db, monkeypatch):
    """第二通道：来源子集 → extra_target；主通道（首富群）全量不受影响。"""
    db.app_config_set("push:target_chat", "oc_target")
    db.app_config_set("push:extra_target", "oc_xinge")
    db.app_config_set("push:extra_sources", json.dumps(
        [{"chat_id": ZHENGE, "name": "震哥62", "emoji": "🟠"}], ensure_ascii=False))
    _fs_insert("e1", ZHENGE, text="早盘先看东山", created="2026-11-10T10:00:00")
    _fs_insert("e2", MUYE, text="姆爷不进第二通道", created="2026-11-10T10:01:00")

    sent = []
    _mock_send(monkeypatch, sent)
    out = asyncio.run(P._push_feishu_extra_round())
    assert out == {"claimed": 1, "done": 1, "skipped": 0}   # 只捞名单内震哥62
    assert len(sent) == 1
    rid, mt, card = sent[0]
    assert rid == "oc_xinge" and mt == "interactive"
    assert card["header"]["title"]["content"] == "🟠【震哥62】11-10 10:00"
    # 主通道水位不受影响：两条主通道都仍待推
    chats = [ZHENGE, MUYE]
    assert {r["message_id"] for r in db.feishu_msg_claim_push(chats, 10)} == {"e1", "e2"}
    # 第二通道已推不重捞；计数与日志带通道标记
    assert asyncio.run(P._push_feishu_extra_round())["claimed"] == 0
    assert db.app_config_get("push:count_extra") == "1"
    logs = json.loads(db.app_config_get("push:log", "[]"))
    assert logs[0]["ch"] == "extra"


def test_extra_channel_disabled_when_unconfigured(isolated_db, monkeypatch):
    db.app_config_set("push:target_chat", "oc_target")
    sent = []
    _mock_send(monkeypatch, sent)
    _fs_insert("e1", ZHENGE, text="没人收", created="2026-11-10T10:00:00")
    assert asyncio.run(P._push_feishu_extra_round()) == {"claimed": 0}
    assert sent == []
    # 只配目标群不配来源群同样关
    db.app_config_set("push:extra_target", "oc_xinge")
    assert asyncio.run(P._push_feishu_extra_round()) == {"claimed": 0}
    assert sent == []


def test_extra_channel_excludes_targets(isolated_db):
    """防回环：extra_target 与主 target 都不得出现在 extra_sources。"""
    db.app_config_set("push:target_chat", "oc_target")
    db.app_config_set("push:extra_target", "oc_xinge")
    db.app_config_set("push:extra_sources", json.dumps([
        {"chat_id": ZHENGE, "name": "震哥62", "emoji": "🟠"},
        {"chat_id": "oc_xinge", "name": "自己", "emoji": "🟣"},
        {"chat_id": "oc_target", "name": "首富群", "emoji": "🟢"},
    ], ensure_ascii=False))
    assert [c["chat_id"] for c in P._load_extra_source_chats()] == [ZHENGE]


def test_extra_channel_independent_watermark(isolated_db):
    """pushed_extra 与 pushed 互不影响；非法 flag_col 回落主列。"""
    _fs_insert("w1", ZHENGE, text="双通道", created="2026-11-10T10:00:00")
    db.feishu_msg_mark_pushed("w1", 1, flag_col="pushed_extra")
    assert db.feishu_msg_claim_push([ZHENGE], 10) != []          # 主通道仍可推
    assert db.feishu_msg_claim_push([ZHENGE], 10,
                                    flag_col="pushed_extra") == []  # 二通道已推
    db.feishu_msg_mark_pushed("w1", 1, flag_col="evil; DROP TABLE x")
    assert db.feishu_msg_claim_push([ZHENGE], 10) == []          # 回落 pushed


def test_extra_twin_dedup_independent(isolated_db):
    """邻近去重按通道独立：主通道已推不影响第二通道判定。"""
    _fs_insert("t1", ZHENGE, text="同款", created="2026-11-10T10:00:00")
    _fs_insert("t2", ZHENGE, text="同款", created="2026-11-10T10:00:02")
    db.feishu_msg_mark_pushed("t1", 1)                           # 只标主通道
    assert db.feishu_msg_has_pushed_twin(ZHENGE, "cli_x", "user", "同款",
                                         "2026-11-10T10:00:02", "t2")
    assert not db.feishu_msg_has_pushed_twin(ZHENGE, "cli_x", "user", "同款",
                                             "2026-11-10T10:00:02", "t2",
                                             flag_col="pushed_extra")
    db.feishu_msg_mark_pushed("t1", 1, flag_col="pushed_extra")  # 二通道也推过
    assert db.feishu_msg_has_pushed_twin(ZHENGE, "cli_x", "user", "同款",
                                         "2026-11-10T10:00:02", "t2",
                                         flag_col="pushed_extra")


def test_config_payload_extra_and_set(isolated_db):
    db.app_config_set("push:target_chat", "oc_target")
    P.set_config(P.PushConfig(extra_target="oc_xinge", extra_sources=[
        {"chat_id": ZHENGE, "name": "震哥62", "emoji": "🟠"},
        {"chat_id": "oc_target", "name": "首富群", "emoji": "🟢"},
    ]))
    payload = P._config_payload()
    assert payload["extra"]["target_chat"] == "oc_xinge"
    assert payload["extra"]["target_name"] == ""
    assert [c["chat_id"] for c in payload["extra"]["sources"]] == [ZHENGE]
    assert payload["extra"]["pending"] == 0 and payload["extra"]["count"] == 0


# ── 汇总/AI信号镜像到第二目标群（push:extra_summary_mirror，2026-11-11）─────

def test_send_markdown_extra_summary_mirror(isolated_db, monkeypatch):
    """summary=True 且镜像开 → 汇总内容同步推第二目标群；关/失败/非 summary 场景。"""
    db.app_config_set("push:target_chat", "oc_target")
    db.app_config_set("push:target_chat_summary", "oc_sum")
    db.app_config_set("push:extra_target", "oc_xinge")
    sent = []
    _mock_send(monkeypatch, sent)
    # 镜像默认关：只发总结群
    asyncio.run(P.send_markdown_to_target("t1", "正文", summary=True))
    assert [rid for rid, _, _ in sent] == ["oc_sum"]
    assert P._config_payload()["extra"]["summary_mirror"] is False
    # 镜像开：总结群 + 第二目标群各一份
    db.app_config_set("push:extra_summary_mirror", "1")
    assert P._config_payload()["extra"]["summary_mirror"] is True
    asyncio.run(P.send_markdown_to_target("t2", "正文", summary=True))
    assert [rid for rid, _, _ in sent] == ["oc_sum", "oc_sum", "oc_xinge"]
    # 非 summary 推送不镜像
    n = len(sent)
    asyncio.run(P.send_markdown_to_target("t3", "正文"))          # 主目标群
    assert [rid for rid, _, _ in sent[n:]] == ["oc_target"]
    # 镜像发送失败不连坐主推送（主通道已发出即算成功）
    def send_fail_mirror(tat, rid, mt, content):
        if rid == "oc_xinge":
            raise RuntimeError("230002 not in group")
        sent.append((rid, mt, content))
        return {"message_id": "om_x"}
    monkeypatch.setattr(P._fs, "send_message", send_fail_mirror)
    n = len(sent)
    asyncio.run(P.send_markdown_to_target("t4", "正文", summary=True))   # 不抛
    assert [rid for rid, _, _ in sent[n:]] == ["oc_sum"]


def test_send_markdown_mirror_skips_same_target(isolated_db, monkeypatch):
    """extra 目标与 summary 目标相同 → 跳过镜像（防同群双发）。"""
    db.app_config_set("push:target_chat", "oc_target")
    db.app_config_set("push:target_chat_summary", "oc_sum")
    db.app_config_set("push:extra_target", "oc_sum")
    db.app_config_set("push:extra_summary_mirror", "1")
    sent = []
    _mock_send(monkeypatch, sent)
    asyncio.run(P.send_markdown_to_target("t", "正文", summary=True))
    assert [rid for rid, _, _ in sent] == ["oc_sum"]              # 只发一份
