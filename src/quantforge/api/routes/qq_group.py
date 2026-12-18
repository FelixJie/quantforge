"""QQ 群消息接入（NapCat / OneBot-11 协议端 HTTP 上报）。

场景：NapCat（无头 QQ 客户端，QQ 号扫码登录并加群）把群消息事件经「HTTP
客户端」上报到本模块 webhook；含图消息由后台循环下载原图（NT rkey 会过期，
须尽快）→ 本地 RapidOCR（复用 :mod:`feishu_ocr` 单例）复原文字 → LLM 二段
整理（去水印、复原对话、来源分类）→ push 循环推送到飞书目标群。

历史：2026-09-20 六野会迁飞书时随 QQ/NapCat 链路整体退役，本模块被删（仅存
线上 pyc）；2026-09-23 旧 QQ 群解散、外部转投断流，2026-09-24 六野会回归 QQ
（旧群 1060879122 恢复），按 pyc 反编译还原重建。表结构/历史数据/app_config
配置（``qq:groups`` 等）线上未删，原样接管。

鉴权：NapCat 配置 token = ``qq:webhook_secret``（首次访问自动生成）。NapCat 的
HTTP 客户端**不发** ``Authorization``/``?access_token=``，只发 OneBot 规范的
签名头 ``x-signature: sha1=<HMAC-SHA1(token, body)>``——按原始 body 字节校验；
``Authorization: Bearer <token>``（兼容裸 token / ``?access_token=``）保留给手工
测试与其它 OneBot 实现。

端点::

    POST /api/qq/webhook       NapCat 事件上报（免 JWT，secret/签名鉴权，秒回）
    GET  /api/qq/messages      消息列表（搜索/群过滤/只看图/游标分页 + facets）
    GET  /api/qq/image/{name}  本地截图文件（免鉴权，文件名白名单防穿越）
    GET  /api/qq/status        接入状态（消息量/待OCR/NapCat 在线=主动探测）
    GET  /api/qq/napcat/qr     NapCat 登录二维码（掉线扫码恢复；root cron 同步落盘）
    GET  /api/qq/groups        群列表（admin；NapCat get_group_list ∪ 本地 seen）
    POST /api/qq/backfill      补拉群历史消息（admin；get_group_msg_history 翻页）
    GET  /api/qq/config        配置（admin；secret 明文返回供 NapCat 配置复制）
    PUT  /api/qq/config        更新配置（admin；即时生效）

后台循环 ``ocr_loop``（下载+RapidOCR）与 ``refine_loop``（LLM 二段整理：去水印、
复原对话、来源分类）由 app.py 在 leader worker 上启动（``QF_NO_QQ_GROUP=1`` 关）。
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

import requests
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from loguru import logger
from pydantic import BaseModel

from quantforge.api.routes.auth import get_admin_user, get_current_user
from quantforge.data.storage import db_cache

router = APIRouter(prefix="/qq", tags=["qq"])

# ── 配置键（app_config）────────────────────────────────────────────────────
_CFG_ENABLED = "qq:enabled"            # "1"/"0" 总开关
_CFG_SECRET = "qq:webhook_secret"      # NapCat 上报 token（HMAC-SHA1 签名密钥）
_CFG_GROUPS = "qq:groups"              # 监控群号 JSON [1060879122]
_CFG_OCR = "qq:ocr_enabled"            # "1"/"0" 含图消息 OCR 开关
_CFG_API_URL = "qq:napcat_api_url"     # NapCat「HTTP 服务端」地址（OneBot API）
_CFG_LAST_TS = "qq:last_event_ts"      # 最近一次事件 Unix 秒（在线佐证/状态页）
_CFG_SEEN = "qq:seen_groups"           # 见过的群注册表 {gid: {name, last_ts}}

_DEFAULT_API_URL = "http://127.0.0.1:3000"
_WEBHOOK_URL = "http://127.0.0.1:8000/api/qq/webhook"
_IMG_DIR = Path("data/qq_images")

_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="qqgroup")
_OCR_INTERVAL = 20      # OCR 一轮间隔（秒）
_OCR_CLAIM = 10         # 单轮认领消息数
_IMG_MAX_BYTES = 20 * 1024 * 1024
_QR_PATH = Path("data/napcat_qr.png")
_QR_FRESH = 300         # 二维码有效期（秒）
_UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}

_ocr_running = False    # 防重入（轮内超间隔时跳过下一轮）

_REFINE_INTERVAL = 20
_REFINE_CLAIM = 3
_REFINE_MAX_ATTEMPTS = 2
_refine_running = False
_refine_attempts: dict[str, int] = {}   # message_id -> 已失败次数（进程内存）


async def _run(fn, *args):
    return await asyncio.get_event_loop().run_in_executor(_EXECUTOR, fn, *args)


# ── 配置读写（同步小函数；db_cache 调用不上事件循环）───────────────────────

def _is_enabled() -> bool:
    return (db_cache.app_config_get(_CFG_ENABLED, "1") or "1") == "1"


def _ocr_enabled() -> bool:
    return (db_cache.app_config_get(_CFG_OCR, "1") or "1") == "1"


def _get_secret() -> str:
    s = str(db_cache.app_config_get(_CFG_SECRET, "") or "").strip()
    if not s:
        s = secrets.token_hex(16)
        db_cache.app_config_set(_CFG_SECRET, s)
    return s


def _get_groups() -> list[int]:
    """监控群号列表（JSON 数组 → 去重升序 int）。"""
    raw = str(db_cache.app_config_get(_CFG_GROUPS, "") or "").strip()
    arr: list = []
    try:
        obj = json.loads(raw) if raw else []
        if isinstance(obj, list):
            arr = obj
    except Exception:
        arr = []
    out: list[int] = []
    for g in arr:
        try:
            v = int(str(g).strip())
        except (TypeError, ValueError):
            continue
        if v > 0 and v not in out:
            out.append(v)
    return sorted(out)


def _get_api_url() -> str:
    u = str(db_cache.app_config_get(_CFG_API_URL, "") or "").strip()
    return u or _DEFAULT_API_URL


def _seen_groups() -> dict:
    raw = str(db_cache.app_config_get(_CFG_SEEN, "") or "").strip()
    try:
        d = json.loads(raw) if raw else {}
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_seen_groups(d: dict) -> None:
    db_cache.app_config_set(_CFG_SEEN, json.dumps(d or {}, ensure_ascii=False))


def _register_seen_group(gid, name: str = "", last_ts: int = 0) -> None:
    """登记/合并一个见过的群（未监控也记，管理页据此发现群号；name/last_ts 只升不降）。"""
    if not gid:
        return
    seen = _seen_groups()
    key = str(gid)
    ent = seen.get(key) if isinstance(seen.get(key), dict) else {}
    upd: dict = {}
    if name and str(ent.get("name") or "") != str(name):
        upd["name"] = str(name)
    if last_ts and int(ent.get("last_ts") or 0) < int(last_ts):
        upd["last_ts"] = int(last_ts)
    if not upd:
        return
    ent.update(upd)
    seen[key] = ent
    _save_seen_groups(seen)


def _touch_last_event_ts() -> None:
    now = int(time.time())
    prev = str(db_cache.app_config_get(_CFG_LAST_TS, "") or "")
    if prev.isdigit() and int(prev) == now:
        return
    db_cache.app_config_set(_CFG_LAST_TS, str(now))


# ── OneBot 事件解析 ─────────────────────────────────────────────────────────

_CQ_IMG_RE = re.compile(r"\[CQ:image,([^\]]*)\]")
_CQ_ANY_RE = re.compile(r"\[CQ:[^\]]+\]")


def _extract_segments(message) -> tuple[str, list]:
    """OneBot message（array 或 CQ string 格式）-> (文本, 图片 URL 列表)。

    array（推荐，NapCat messagePostFormat=array）：text 段拼接、image 段取
    ``data.url``；reply/at/face/video 等其它段忽略。string：CQ 码逐键值解析抽
    url（逗号是分隔符，值内逗号按 CQ 规范应转义），剔掉全部 CQ 码留文本。
    """
    texts: list[str] = []
    urls: list[str] = []
    if isinstance(message, list):
        for seg in message:
            if not isinstance(seg, dict):
                continue
            stype = str(seg.get("type") or "")
            data = seg.get("data") if isinstance(seg.get("data"), dict) else {}
            if stype == "text":
                t = str(data.get("text") or "").strip()
                if not t:
                    continue
                texts.append(t)
                continue
            if stype != "image":
                continue
            u = str(data.get("url") or "").strip()
            if u:
                urls.append(u)
    elif isinstance(message, str) and message:
        for m in _CQ_IMG_RE.finditer(message):
            for kv in m.group(1).split(","):
                if not kv.startswith("url="):
                    continue
                u = kv[4:].strip()
                if u:
                    urls.append(u)
        t = _CQ_ANY_RE.sub(" ", message).strip()
        if t:
            texts.append(t)
    return "\n".join(texts), urls


# ── 鉴权（NapCat 上报）─────────────────────────────────────────────────────

def _secret_ok(auth_header: str, qp_token: str, secret: str) -> bool:
    """校验上报鉴权：Authorization 头（兼容带/不带 Bearer 前缀）或 ?access_token=。"""
    if not secret:
        return False
    for tok in (auth_header or "", qp_token or ""):
        tok = tok.strip()
        if not tok:
            continue
        if tok[:7].lower() == "bearer ":
            tok = tok[7:].strip()
        if not tok:
            continue
        if secrets.compare_digest(tok, secret):
            return True
    return False


def _signature_ok(sig_header: str, body: bytes, secret: str) -> bool:
    """校验 NapCat HTTP 客户端的 OneBot 签名头：``x-signature: sha1=<hex>``。

    NapCat 上报**不带** Authorization/access_token，只带
    ``HMAC-SHA1(key=token, body)`` 签名（源码 createHmac，与 go-cqhttp 规范一致）。
    必须按**原始 body 字节**计算——先 json.loads 再 dumps 会因键序/转义差异必挂。
    """
    sig = (sig_header or "").strip()
    if (not sig and secret) or not body:
        return False
    if sig[:5].lower() == "sha1=":
        sig = sig[5:].strip()
    if len(sig) != 40:
        return False
    digest = hmac.new(secret.encode(), body, hashlib.sha1).hexdigest()
    return secrets.compare_digest(sig.lower(), digest)


def _auth_sync(auth_header: str, qp_token: str, sig_header: str,
               body: bytes) -> bool:
    secret = _get_secret()
    if _secret_ok(auth_header, qp_token, secret):
        return True
    return _signature_ok(sig_header, body, secret)


# ── 事件入库 ────────────────────────────────────────────────────────────────

def _store_group_message(ev: dict) -> bool:
    """一条群消息事件/历史消息 -> 入库（message_id 主键去重）。返回是否新插入。

    webhook 事件与 get_group_msg_history 历史消息字段同构（message_id/message/
    sender/time/group_id），共用此入口；含图消息置 pending，OCR 循环自动接管。
    """
    mid = str(ev.get("message_id") or "")
    if not mid:
        return False
    text, urls = _extract_segments(ev.get("message"))
    if not text and not urls:
        return False
    sender = ev.get("sender") if isinstance(ev.get("sender"), dict) else {}
    sender_name = str(sender.get("card") or sender.get("nickname") or "")
    if urls and text:
        msg_type = "mixed"
    elif urls:
        msg_type = "image"
    else:
        msg_type = "text"
    try:
        gid = int(ev.get("group_id") or 0)
        uid = int(ev.get("user_id") or 0)
        ts = int(ev.get("time") or 0)
    except (TypeError, ValueError):
        return False
    return db_cache.qq_msg_insert({
        "message_id": mid,
        "group_id": gid,
        "user_id": uid,
        "sender": sender_name,
        "ts": ts,
        "msg_type": msg_type,
        "text": text,
        "image_urls": json.dumps(urls, ensure_ascii=False),
        "images": "[]",
        "ocr_status": "pending" if urls else "",
        "ocr_texts": "[]",
    })


def _handle_event_sync(ev: dict) -> None:
    """同步处理一条 OneBot 事件（线程池里跑）。任何异常只 log，不影响回包。"""
    try:
        _touch_last_event_ts()
        if ev.get("post_type") != "message" or ev.get("message_type") != "group":
            return
        try:
            gid = int(ev.get("group_id") or 0)
            ts = int(ev.get("time") or 0)
            _register_seen_group(gid, last_ts=ts)
            if not _is_enabled() or gid not in _get_groups():
                return
            _store_group_message(ev)
        except Exception as exc:
            logger.warning(f"qq_group.webhook: 事件处理失败: {exc}")
    except Exception as exc:
        logger.warning(f"qq_group.webhook: 事件处理异常: {exc}")


@router.post("/webhook")
async def qq_webhook(request: Request):
    """NapCat(OneBot-11) 事件上报入口：secret/签名鉴权，处理完/出错都尽快 200。"""
    body = await request.body()
    ok = await asyncio.to_thread(
        _auth_sync,
        request.headers.get("authorization") or "",
        request.query_params.get("access_token") or "",
        request.headers.get("x-signature") or "",
        body)
    if not ok:
        raise HTTPException(status_code=401, detail="unauthorized")
    try:
        ev = json.loads(body)
        if isinstance(ev, dict):
            await asyncio.to_thread(_handle_event_sync, ev)
    except Exception:
        pass
    return {"ok": True}


# ── 图片下载 + OCR 循环 ─────────────────────────────────────────────────────

def _download_image(url: str) -> bytes:
    """下载一张截图（网络错误重试 1 次）。失败/超限/魔数不符返回 b''。

    魔数校验很关键：rkey 过期后 NT 图片 URL 返回的是 HTML 错误页（200），
    不校验会把错误页当图片落盘再喂给 OCR。
    """
    for attempt in range(2):
        try:
            with requests.get(url, timeout=20, stream=True, headers=_UA) as resp:
                if resp.status_code != 200:
                    continue
                buf = bytearray()
                for chunk in resp.iter_content(chunk_size=65536):
                    buf.extend(chunk)
                    if len(buf) > _IMG_MAX_BYTES:
                        return b""
                data = bytes(buf)
            if data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n" \
                    or data[:4] == b"GIF8":
                return data
            logger.debug(f"qq_group: 图片魔数不符(可能 rkey 过期): {url[:96]}")
            return b""
        except Exception as exc:
            if attempt == 1:
                logger.debug(f"qq_group: 图片下载失败: {exc}")
    return b""


def _save_image(name: str, data: bytes) -> None:
    """原子落盘（tmp + replace，仿 android.py）；目录按需创建（服务用户可写）。"""
    _IMG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _IMG_DIR / (name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(_IMG_DIR / name)


def _safe_mid(mid) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]", "_", str(mid))[:40] or "msg"


async def _run_ocr_round() -> dict:
    """认领一批 pending 消息：逐图下载落盘 + RapidOCR 复原文字，回填。"""
    global _ocr_running
    if _ocr_running:
        return {"skipped": True}
    _ocr_running = True
    try:
        rows = await asyncio.to_thread(db_cache.qq_msg_claim_pending, _OCR_CLAIM)
        if not rows:
            return {"claimed": 0}
        from quantforge.data.feed import feishu_ocr as _ocr
        done = 0
        for row in rows:
            try:
                urls = json.loads(row.get("image_urls") or "[]")
                if not isinstance(urls, list):
                    urls = []
                images: list[str] = []
                texts: list[str] = []
                for i, url in enumerate(urls):
                    data = await _run(_download_image, str(url or "")) if url else b""
                    if data:
                        if data[:8] == b"\x89PNG\r\n\x1a\n":
                            ext = "png"
                        elif data[:4] == b"GIF8":
                            ext = "gif"
                        else:
                            ext = "jpg"
                        fname = f"{_safe_mid(row['message_id'])}_{i}.{ext}"
                        await _run(_save_image, fname, data)
                        text = await asyncio.to_thread(_ocr._ocr_bytes_sync, data)
                    else:
                        fname, text = "", ""
                    images.append(fname)
                    texts.append(text)
                status = "done" if any(images) else "failed"
                await asyncio.to_thread(
                    db_cache.qq_msg_update_media, row["message_id"],
                    json.dumps(images, ensure_ascii=False), status,
                    json.dumps(texts, ensure_ascii=False))
                done += 1
            except Exception as exc:
                logger.warning(
                    f"qq_group.ocr: 消息 {row.get('message_id')} 处理失败: {exc}")
        return {"claimed": len(rows), "done": done}
    finally:
        _ocr_running = False


async def ocr_loop():
    """图片下载+OCR 常驻循环（仅 leader worker；webhook 只落 pending，这里收尾）。"""
    logger.info(f"qq_group.ocr_loop: 启动（{_OCR_INTERVAL}s 一轮）")
    await asyncio.sleep(15)
    while True:
        try:
            if _is_enabled() and _ocr_enabled():
                await _run_ocr_round()
        except asyncio.CancelledError:
            logger.info("qq_group.ocr_loop: cancelled")
            raise
        except Exception as exc:
            logger.warning(f"qq_group.ocr_loop: {exc}")
        await asyncio.sleep(_OCR_INTERVAL)


# ── LLM 二段整理（refine）循环 ─────────────────────────────────────────────

_REFINE_SYSTEM = (
    "你整理 QQ 群聊截图的 OCR 文字。输入是截图的 OCR 原文，混有界面元素、斜纹水印碎"
    "片和被水印打断的句子；你要输出去噪后的对话实录与来源分类。\n"
    "分类规则（看截图标题栏的群名，按优先级）：\n"
    "1. 含「攻略群」→ source=\"liuge\"（六哥的群）；含「野哥」或「野人」"
    "（如「【VIP】野哥的专属会员群」——标题栏常被水印打散，拆开也要认出）"
    "→ source=\"yege\"（野哥的群）\n"
    "2. 截图没拍到标题栏时按主要发言人判：「真的爱你」（攻略群管理员）→ liuge；"
    "「全能的野人」（野哥本尊）→ yege\n"
    "3. 都判断不了 → source=\"other\"\n"
    "对话整理规则：\n"
    "1. 删水印碎片（多为单独成行的短串）：纯数字/QQ 号（如 384795735、735）、"
    "「QQ: xxx」、「手闲鱼店」「诚信工作室」「工作室2」「作室2」「消息」「建议」"
    "「资建议」「不构成任何投资建议」、「撤回了一条消息」（「X撤回了一条氵」"
    "类被水印打断的撤回提示也算）等\n"
    "1b. QQ 群防盗水印整行删除（OCR 常拆成碎片行，全部不算内容）：「一手Q」「一手Q无延迟」"
    "「无延迟」「361308313」「如果不是就是二手三手四手搬运」「二手三手四手搬运」"
    "「三手四手搬运」「四手搬运」「手搬运」，以及这些碎片的错字变体"
    "（如「一手光延迟」「千Q天延迟」「一手Q元」「Q无延送」）；碎片偶尔会被 OCR 粘在"
    "正文行首/行中（如「一手Q于啊。我上午都睡觉了」）——只删碎片本身，保留正文\n"
    "2. 删界面元素：时间（8:42/12:46）、「N名群友在线」「聊天」「公告」「置顶」"
    "「收藏」「设置」「返回」「群主」「管理员」「+N」「+N人」、成员名单行"
    "（「昵称，昵称…+N人」）、进群通知整行（「X加入了群聊」「X 通过 Y 加入了群聊」"
    "「新成员可查看历史消息」）、「只有群主（和指定成员/和管理员）可以发消息」"
    "「图文」「拍同款」、「Aa」字号按钮，以及 app 水印行（「同花顺10:08」"
    "「东方财富 09:30」这类「app名+时间」行）和字母数字防伪乱码短行"
    "（如 55A74、5A 574）\n"
    "3. 被水印打断的句子拼回完整（如「把握/消息/建议/不住的」→「把握不住的」）\n"
    "3b. 截图按宽度硬换行不是分段：一条发言/一句话被截断成多行的必须拼回一行，"
    "不要照抄截图排版换行；只在一句话/一条发言真正结束（。！？等收尾）或换新"
    "发言人时才换行\n"
    "4. 复原成对话形式：每行「昵称: 发言」；昵称识别不了用「群友」；"
    "不编造、不增删观点、不总结\n"
    "5. 同一内容出现多份（同一张截图重发/多图内容相同）时只保留一份，不重复输出\n"
    "6. 分享的评论/文章/语录类截图没有昵称时，不要硬造「昵称:」前缀，"
    "直接输出去噪后的正文\n"
    "只输出 JSON（不要 markdown 围栏）："
    "{\"source\":\"liuge|yege|other\",\"dialogs\":[\"图1对话文本\",…]}，"
    "dialogs 数组与输入图数一致——dialogs 是**逐图**的：每张图的整理结果是一个"
    "元素，元素内部用 \\n 换行分隔该图的全部对话（多张图才有多元素）；"
    "严禁把每条对话拆成单独的数组元素。"
)
_SOURCE_ALIASES = {
    "liuge": "liuge", "六哥": "liuge", "攻略": "liuge", "攻略群": "liuge",
    "yege": "yege", "野哥": "yege", "野人": "yege", "vip野人": "yege",
}


def _build_refine_user(texts: list) -> str:
    """逐图编号拼 user 消息（多图一次调用，dialogs 数组按序对齐）。"""
    parts = [f"【图{i + 1}】\n{t}" for i, t in enumerate(texts)]
    return "逐图 OCR 原文如下，整理之：\n\n" + "\n\n".join(parts)


_MSG_TERMINAL = "。！？；…!?;~："
_WRAP_SPEAKER_RE = re.compile(r"^[^\\s:：]{1,16}[:：]")


def _unwrap_wrapped_lines(text: str) -> str:
    """截图排版换行拼回一行（2026-11-11 用户要求）。

    LLM 整理会照抄截图宽度的硬换行，把一句话拆成多行原样推出；规则=上一行
    未以句末标点收尾且下一行不是新发言人（「昵称:」开头）时并入上一行，
    句子/发言真正结束才保留换行。
    """
    out: list[str] = []
    for ln in (text or "").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        if (out and out[-1][-1] not in _MSG_TERMINAL
                and not _WRAP_SPEAKER_RE.match(ln)):
            out[-1] += ln
        else:
            out.append(ln)
    return "\n".join(out)


def _parse_refine_reply(reply, n_images) -> tuple[str, list]:
    """解析 LLM 整理回复 -> (source, dialogs)。

    容错：剥 markdown 围栏/前后缀文（截首尾花括号）、中文 source 别名归一、
    dialogs 数量对齐（缺补 ''、多截断）。整体解析失败返回 ('', [])——
    调用方按一次失败计（重试/放弃），不落脏数据。
    """
    s = (reply or "").strip() if reply else ""
    if not s:
        return "", []
    m = re.search(r"\{.*\}", s, re.S)
    if m:
        s = m.group(0)
    try:
        obj = json.loads(s)
        if not isinstance(obj, dict):
            return "", []
        src = _SOURCE_ALIASES.get(str(obj.get("source") or "").strip().lower(),
                                  "other")
        dl = obj.get("dialogs")
        if not isinstance(dl, list) or not any(
                isinstance(x, str) and x.strip() for x in dl):
            return "", []
        n = max(int(n_images), 1)
        strs = [d.strip() if isinstance(d, str) else "" for d in dl]
        # 模型偶发把「每条对话」拆成数组元素而非「每图」一个元素（schema 误读，
        # 2026-11-10 实测：1 图 4 条气泡 → 4 个元素，旧逻辑截断只留 dl[0]，
        # 落库只剩一句话）。元素多于图数时合并而不丢弃：单图=全部拼进一个
        # 多行字符串；多图=前 n-1 按位对齐、剩余溢出并入最后一图，保证不丢内容。
        if len(strs) > n:
            nonempty = [s for s in strs if s]
            if len(nonempty) > n:
                if n == 1:
                    strs = ["\n".join(nonempty)]
                else:
                    strs = nonempty[:n - 1] + ["\n".join(nonempty[n - 1:])]
            else:
                strs = (nonempty + [""] * n)[:n]   # 只是多了空串，压实对齐
        out = [_unwrap_wrapped_lines(strs[i]) if i < len(strs) else ""
               for i in range(n)]
        return src, out
    except Exception:
        return "", []


async def _llm_refine_call(texts: list) -> str:
    """调 LLM 整理一批图的 OCR 原文（单测 monkeypatch 本函数即可，不碰真模型）。"""
    from quantforge.api.ai_client import chat
    return await chat(_REFINE_SYSTEM, _build_refine_user(texts),
                      max_tokens=4096, caller="qq_ocr", timeout=90,
                      disable_reasoning=True)


async def _refine_message(row: dict) -> bool:
    """对一条已 OCR 消息跑 LLM 整理：去水印 + 复原对话 + 来源分类，成功回填。

    dialogs 里某图为空时回退该图原 OCR 文字（至少有原文可看）。返回 False =
    本次失败（调用方计重试次数）。
    """
    mid = str(row.get("message_id") or "")
    texts = _parse_json_list(row.get("ocr_raw")) or _parse_json_list(row.get("ocr_texts"))
    texts = [t for t in texts if isinstance(t, str) and t.strip()]
    if not texts:
        return True
    try:
        reply = await _llm_refine_call(texts)
        source, dialogs = _parse_refine_reply(reply, len(texts))
        if not dialogs:
            return False
        # 某图整理结果为空时回退原 OCR 文字（至少有原文可看）
        dialogs = [d or texts[i] for i, d in enumerate(dialogs)]
        await asyncio.to_thread(db_cache.qq_msg_update_refine, mid, source,
                                json.dumps(dialogs, ensure_ascii=False), 1)
        return True
    except Exception as exc:
        logger.warning(f"qq_group.refine: LLM 调用失败({mid}): {exc}")
        return False


async def _run_refine_round() -> dict:
    """认领一批 OCR done 未整理的消息，逐条过 LLM 并回填。"""
    global _refine_running
    if _refine_running:
        return {"skipped": True}
    _refine_running = True
    try:
        rows = await asyncio.to_thread(db_cache.qq_msg_claim_refine, _REFINE_CLAIM)
        done = 0
        for row in rows:
            mid = str(row.get("message_id") or "")
            try:
                ok = await _refine_message(row)
            except Exception as exc:
                logger.warning(f"qq_group.refine: 消息 {mid} 整理异常: {exc}")
                ok = False
            if ok:
                done += 1
                _refine_attempts.pop(mid, None)
                continue
            n = _refine_attempts.get(mid, 0) + 1
            _refine_attempts[mid] = n
            if n >= _REFINE_MAX_ATTEMPTS:
                # 重试耗尽放弃：标 other + 原 OCR 文字 + refined=3（终态，可推送）
                await asyncio.to_thread(
                    db_cache.qq_msg_update_refine, mid, "other",
                    str(row.get("ocr_texts") or "[]"), 3)
                _refine_attempts.pop(mid, None)
        return {"claimed": len(rows), "done": done}
    finally:
        _refine_running = False


async def refine_loop():
    """LLM 整理常驻循环（仅 leader worker）：OCR done 的截图 -> 去水印/对话复原/分类。

    与 ocr_loop 分开跑——图片下载（rkey 过期敏感）绝不因 LLM 慢而排队。
    """
    logger.info(f"qq_group.refine_loop: 启动（{_REFINE_INTERVAL}s 一轮）")
    await asyncio.sleep(25)
    while True:
        try:
            if _is_enabled():
                await _run_refine_round()
        except asyncio.CancelledError:
            logger.info("qq_group.refine_loop: cancelled")
            raise
        except Exception as exc:
            logger.warning(f"qq_group.refine_loop: {exc}")
        await asyncio.sleep(_REFINE_INTERVAL)


# ── 查询端点 ────────────────────────────────────────────────────────────────

def _parse_json_list(raw) -> list:
    try:
        v = json.loads(str(raw or "[]"))
        return v if isinstance(v, list) else []
    except Exception:
        return []


@router.get("/messages")
def list_messages(search: Optional[str] = None, group_id: Optional[int] = None,
                  has_image: Optional[bool] = None, before_ts: Optional[int] = None,
                  source: Optional[str] = None,
                  limit: int = Query(100, ge=1, le=200),
                  _user: dict = Depends(get_current_user)):
    if source not in ("liuge", "yege", "other"):
        source = None
    rows, total, days, groups = db_cache.qq_msg_query(
        search=search, group_id=group_id, has_image=has_image,
        before_ts=before_ts, source=source, limit=limit)
    seen = _seen_groups()
    msgs = []
    for r in rows:
        m = dict(r)
        m.pop("ocr_raw", None)
        m["image_urls"] = _parse_json_list(m.get("image_urls"))
        m["images"] = _parse_json_list(m.get("images"))
        m["ocr_texts"] = _parse_json_list(m.get("ocr_texts"))
        ent = seen.get(str(m.get("group_id") or ""))
        m["group_name"] = str(ent.get("name") or "") if isinstance(ent, dict) else ""
        msgs.append(m)
    return {
        "messages": msgs,
        "total": total,
        "days": days,
        "groups": groups,
        "sources": db_cache.qq_msg_source_counts(),
        "latest_ts": db_cache.qq_msg_latest_ts(),
        "pending_ocr": db_cache.qq_msg_pending_count(),
    }


_MEDIA_TYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".gif": "image/gif", ".webp": "image/webp",
}


@router.api_route("/image/{name}", methods=["GET", "HEAD"])
def get_image(name: str, request: Request):
    if not re.match(r"^[A-Za-z0-9_.\-]{1,120}$", name) or ".." in name:
        raise HTTPException(status_code=404, detail="not found")
    path = _IMG_DIR / name
    try:
        if path.is_file():
            ok = path.resolve().parent == _IMG_DIR.resolve()
            if not ok:
                raise HTTPException(status_code=404, detail="not found")
            if request.method == "HEAD":
                return Response(headers={
                    "content-type": _MEDIA_TYPES.get(path.suffix.lower(), "image/jpeg"),
                    "content-length": str(path.stat().st_size),
                    "cache-control": "public, max-age=86400"})
            return FileResponse(
                path, media_type=_MEDIA_TYPES.get(path.suffix.lower(), "image/jpeg"),
                headers={"Cache-Control": "public, max-age=86400"})
    except HTTPException:
        raise
    except Exception:
        pass
    raise HTTPException(status_code=404, detail="not found")


# ── NapCat API 调用与状态 ───────────────────────────────────────────────────

def _napcat_call(action: str, params: dict | None = None, timeout: int = 10):
    """调 NapCat「HTTP 服务端」OneBot API（如 get_group_list）。失败抛异常。"""
    resp = requests.post(f"{_get_api_url()}/{action}",
                         headers={"Authorization": f"Bearer {_get_secret()}"},
                         json=params or {}, timeout=timeout)
    obj = resp.json()
    if obj.get("retcode") != 0 and obj.get("status") != "ok":
        raise RuntimeError(f"retcode={obj.get('retcode')} {obj.get('msg')} "
                           f"{obj.get('wording') or ''}")
    return obj.get("data")


_login_probe: dict = {"ts": 0.0, "ok": False, "user_id": 0, "nickname": ""}
_PROBE_TTL = 20


def _probe_login_sync() -> dict:
    """主动探测 NapCat get_login_info：QQ 是否真的登录。

    旧逻辑「最近 5 分钟有事件=在线」在群安静时必误报离线（HTTP 上报无心跳，
    只有真实消息才触发），改为直接问 NapCat，结果缓存 _PROBE_TTL 秒防轮询打爆。
    """
    now = time.time()
    if now - _login_probe["ts"] < _PROBE_TTL:
        return _login_probe
    r = {"ts": now, "ok": False, "user_id": 0, "nickname": ""}
    try:
        info = _napcat_call("get_login_info", timeout=4)
        if isinstance(info, dict) and info.get("user_id"):
            r.update(ok=True, user_id=int(info.get("user_id") or 0),
                     nickname=str(info.get("nickname") or ""))
    except Exception:
        pass
    _login_probe.update(r)
    return _login_probe


@router.get("/status")
def qq_status(_user: dict = Depends(get_current_user)):
    raw = str(db_cache.app_config_get(_CFG_LAST_TS, "") or "")
    last = int(raw) if raw.isdigit() else 0
    probe = _probe_login_sync()
    return {
        "enabled": _is_enabled(),
        "ocr_enabled": _ocr_enabled(),
        "message_count": db_cache.qq_msg_count(),
        "pending_ocr": db_cache.qq_msg_pending_count(),
        "last_event_ts": last,
        "napcat_alive": bool(probe["ok"]),
        "login_user_id": probe["user_id"],
        "login_nickname": probe["nickname"],
        "groups": _get_groups(),
        "seen_groups": _seen_groups(),
    }


@router.get("/napcat/qr")
def napcat_login_qr(_user: dict = Depends(get_current_user)):
    try:
        fresh = time.time() - _QR_PATH.stat().st_mtime < _QR_FRESH
    except OSError:
        fresh = False
    if not fresh:
        raise HTTPException(status_code=404,
                            detail="暂无有效二维码(NapCat 已登录或未在登录流程中)")
    return FileResponse(_QR_PATH, media_type="image/png",
                        headers={"Cache-Control": "no-store"})


@router.get("/groups")
def list_groups(_admin: dict = Depends(get_admin_user)):
    """群列表（admin）：NapCat get_group_list ∪ 本地 seen 注册表，供管理页选监控群。"""
    napcat_ok = True
    remote: list = []
    try:
        remote = _napcat_call("get_group_list") or []
        if not isinstance(remote, list):
            remote = []
    except Exception as exc:
        napcat_ok = False
        logger.debug(f"qq_group: get_group_list 失败（NapCat 未起/未配 HTTP 服务端）: {exc}")
    seen = _seen_groups()
    monitored = set(_get_groups())
    merged: dict = {}
    for g in remote:
        if isinstance(g, dict) and g.get("group_id"):
            merged[int(g["group_id"])] = str(g.get("group_name") or "")
    for key, ent in seen.items():
        try:
            gid = int(key)
        except (TypeError, ValueError):
            continue
        if gid and gid not in merged:
            merged[gid] = str(ent.get("name") or "") if isinstance(ent, dict) else ""
    out = [{"group_id": gid, "group_name": name,
            "monitored": gid in monitored, "seen": str(gid) in seen}
           for gid, name in merged.items()]
    # 回写 seen 的群名（NapCat 在线时把最新群名沉淀进注册表）
    changed = False
    for gid, name in merged.items():
        if name:
            ent = seen.get(str(gid)) if isinstance(seen.get(str(gid)), dict) else {}
            if str(ent.get("name") or "") != name:
                changed = True
            _register_seen_group(gid, name=name)
    if changed:
        _save_seen_groups(_seen_groups())
    out.sort(key=lambda g: (not g["monitored"], not g["seen"], g["group_id"]))
    return {"groups": out, "napcat_ok": napcat_ok}


# ── 管理端点（配置/补拉） ───────────────────────────────────────────────────

class QQConfig(BaseModel):
    enabled: Optional[bool] = None
    webhook_secret: Optional[str] = None
    groups: Optional[list[int]] = None
    ocr_enabled: Optional[bool] = None
    napcat_api_url: Optional[str] = None


class QQBackfill(BaseModel):
    group_id: int
    count: int = 100
    page_size: int = 20


def _backfill_sync(gid: int, want: int, page_size: int) -> dict:
    """一次大 count 拉 NapCat get_group_msg_history 补拉群历史（线程池里跑）。

    翻页机制变更（2026-09-28 实测）：当前 NapCat 版本**忽略** message_id/
    message_seq 锚点 + reverse_order——锚点翻页无论传什么都返回同一最新窗
    （坏掉后曾 400 页扫 8000 条 0 新增）。唯一有效姿势=一次大 ``count``：
    返回「最近 count 条」，QQ 本地缓存见底即止（实测一群缓存底 138 条、
    回溯到 09-18，count 再大不变）。``page_size`` 参数保留仅为接口兼容。
    历史图片 URL 的 NT rkey 可能已过期，下载失败会被 OCR 循环标 failed。
    """
    inserted = 0
    scanned = 0
    group_name = ""
    stop = ""
    data = _napcat_call("get_group_msg_history",
                        {"group_id": int(gid), "message_seq": 0,
                         "count": int(want)}, timeout=30)
    if not isinstance(data, dict):
        stop = "napcat"
    else:
        if data.get("group_name"):
            group_name = str(data.get("group_name"))
            _register_seen_group(gid, name=group_name)
        msgs = data.get("messages")
        if isinstance(msgs, list) and msgs:
            scanned = len(msgs)
            for m in msgs:
                if _store_group_message(m):
                    inserted += 1
            # 返回数 < 请求量说明缓存见底；== 请求量则缓存可能更深（无翻页手段）
            stop = "cache_bottom" if scanned < int(want) else "maybe_more"
        else:
            stop = "empty"
    return {"inserted": inserted, "scanned": scanned, "pages": 1 if scanned else 0,
            "stop": stop, "group_name": group_name}


@router.post("/backfill")
async def backfill_history(req: QQBackfill, _admin: dict = Depends(get_admin_user)):
    want = max(1, min(int(req.count), 500))
    page_size = max(1, min(int(req.page_size), 20))
    try:
        return await asyncio.to_thread(_backfill_sync, int(req.group_id), want,
                                       page_size)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"NapCat 调用失败: {exc}")


def _config_payload() -> dict:
    return {
        "enabled": _is_enabled(),
        "webhook_secret": _get_secret(),
        "groups": _get_groups(),
        "ocr_enabled": _ocr_enabled(),
        "napcat_api_url": _get_api_url(),
        "webhook_url": _WEBHOOK_URL,
    }


@router.get("/config")
def get_config(_admin: dict = Depends(get_admin_user)):
    return _config_payload()


@router.put("/config")
def set_config(cfg: QQConfig, _admin: dict = Depends(get_admin_user)):
    """更新配置（admin）。即时生效——webhook 每事件现读配置，无需重启。"""
    if cfg.enabled is not None:
        db_cache.app_config_set(_CFG_ENABLED, "1" if cfg.enabled else "0")
    if cfg.webhook_secret is not None and cfg.webhook_secret.strip():
        db_cache.app_config_set(_CFG_SECRET, cfg.webhook_secret.strip())
    if cfg.groups is not None:
        db_cache.app_config_set(
            _CFG_GROUPS, json.dumps(sorted({int(g) for g in cfg.groups if g})))
    if cfg.ocr_enabled is not None:
        db_cache.app_config_set(_CFG_OCR, "1" if cfg.ocr_enabled else "0")
    if cfg.napcat_api_url is not None and cfg.napcat_api_url.strip():
        db_cache.app_config_set(_CFG_API_URL, cfg.napcat_api_url.strip())
    return _config_payload()
