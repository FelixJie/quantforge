"""飞书消息抓取 — OAuth 用户授权 + 群消息拉取。

授权流程
========
1. 前端打开 GET /api/feishu/auth-url 返回的链接（飞书网页授权）
2. 用户确认，飞书跳回 GET /api/feishu/callback?code=xxx
3. 后端用 code + app_access_token 换 user_access_token / refresh_token，存 app_config
4. 后台每 90 分钟用 refresh_token 自动续期（UAT 有效期 2h，RT 有效期 30 天）

所需飞书权限
============
im:message:readonly   读取消息
im:chat:readonly      读取群列表
im:message:send_as_bot 机器人发送消息（发送原语 send_message）
im:resource           上传图片/文件（发送原语 upload_image）
"""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
import urllib.parse
from typing import Optional

import requests
from loguru import logger

_BASE = "https://open.feishu.cn/open-apis"
_TIMEOUT = 15

# app_access_token 内存缓存（按 app_id 分桶，有效期 2h，提前 5min 刷新）
# 必须按 app_id 分桶：多个飞书自建应用（不同 app_id）共用一个全局缓存时，后一个
# 应用会拿到前一个应用的 aat 去续自己的 refresh_token，飞书报 code 20024（app id
# 不一致）拒绝续期 -> 应用互相踩掉线（"一个上一个掉"循环）。
_aat_cache: dict[str, dict] = {}
_aat_lock = threading.Lock()

# tenant_access_token 内存缓存（应用身份，自动授权用，按 app_id 分桶，有效期 2h，提前 5min 刷新）
_tat_cache: dict[str, dict] = {}
_tat_lock = threading.Lock()


class FeishuError(Exception):
    pass


class FeishuAuthError(FeishuError):
    """user_access_token / refresh_token 失效，需重新 OAuth 授权。"""


# ── app_access_token ──────────────────────────────────────────────────────

def get_app_access_token(app_id: str, app_secret: str) -> str:
    now = time.time()
    with _aat_lock:
        c = _aat_cache.get(app_id)
        if c and c["expire_at"] > now + 300:
            return c["token"]
    try:
        r = requests.post(
            f"{_BASE}/auth/v3/app_access_token/internal",
            json={"app_id": app_id, "app_secret": app_secret},
            timeout=_TIMEOUT,
        )
        d = r.json()
    except Exception as exc:
        raise FeishuError(f"获取 app_access_token 失败: {exc}") from exc
    if d.get("code") != 0:
        raise FeishuError(f"app_access_token 错误: {d}")
    token = d["app_access_token"]
    expire = int(d.get("expire", 7200))
    with _aat_lock:
        _aat_cache[app_id] = {"token": token, "expire_at": now + expire}
    return token


# ── tenant_access_token（应用身份，自动授权，无需用户 OAuth）────────────────

def get_tenant_access_token(app_id: str, app_secret: str, force: bool = False) -> str:
    """换取 tenant_access_token（应用身份），用于直接读取机器人所在群的消息。

    与用户授权不同，这条通路完全不需要用户点确认；前提是应用（机器人）已被拉进
    目标群，且具备 im:message / im:chat 读权限。force=True 时无视内存缓存强制重换
    （token 被作废后自愈用，避开 2h 缓存窗口）。
    """
    now = time.time()
    if not force:
        with _tat_lock:
            c = _tat_cache.get(app_id)
            if c and c["expire_at"] > now + 300:
                return c["token"]
    try:
        r = requests.post(
            f"{_BASE}/auth/v3/tenant_access_token/internal",
            json={"app_id": app_id, "app_secret": app_secret},
            timeout=_TIMEOUT,
        )
        d = r.json()
    except Exception as exc:
        raise FeishuError(f"获取 tenant_access_token 失败: {exc}") from exc
    if d.get("code") != 0:
        raise FeishuError(f"tenant_access_token 错误: {d}")
    token = d["tenant_access_token"]
    expire = int(d.get("expire", 7200))
    with _tat_lock:
        _tat_cache[app_id] = {"token": token, "expire_at": now + expire}
    return token


# ── OAuth ─────────────────────────────────────────────────────────────────

def build_auth_url(app_id: str, redirect_uri: str, state: str = "feishu_oauth") -> str:
    params = {
        "app_id": app_id,
        "redirect_uri": redirect_uri,
        "scope": "im:message:readonly im:chat:readonly",
        "state": state,
    }
    return f"{_BASE}/authen/v1/authorize?" + urllib.parse.urlencode(params)


def exchange_code(app_id: str, app_secret: str, code: str) -> dict:
    """用 code 换 user_access_token + refresh_token。

    返回 {access_token, refresh_token, expire_in, open_id, name}。
    """
    aat = get_app_access_token(app_id, app_secret)
    try:
        r = requests.post(
            f"{_BASE}/authen/v1/oidc/access_token",
            json={"grant_type": "authorization_code", "code": code},
            headers={"Authorization": f"Bearer {aat}"},
            timeout=_TIMEOUT,
        )
        d = r.json()
    except Exception as exc:
        raise FeishuError(f"换取 user_access_token 失败: {exc}") from exc
    if d.get("code") != 0:
        raise FeishuError(f"exchange_code 失败: {d}")
    data = d.get("data") or {}
    return {
        "access_token": data.get("access_token", ""),
        "refresh_token": data.get("refresh_token", ""),
        "expire_in": data.get("expires_in", 7200),
        "open_id": data.get("open_id", ""),
        "name": data.get("name", ""),
    }


def refresh_user_token(app_id: str, app_secret: str, refresh_token: str) -> dict:
    """用 refresh_token 续期，返回新的 {access_token, refresh_token, expire_in}。"""
    aat = get_app_access_token(app_id, app_secret)
    try:
        r = requests.post(
            f"{_BASE}/authen/v1/oidc/refresh_access_token",
            json={"grant_type": "refresh_token", "refresh_token": refresh_token},
            headers={"Authorization": f"Bearer {aat}"},
            timeout=_TIMEOUT,
        )
        d = r.json()
    except Exception as exc:
        raise FeishuError(f"刷新 user_access_token 失败: {exc}") from exc
    if d.get("code") != 0:
        if d.get("code") in (99991663, 99991661, 99991664, 99991668):
            raise FeishuAuthError(f"refresh_token 已失效（code={d.get('code')}），需重新授权")
        raise FeishuError(f"refresh_user_token 失败: {d}")
    data = d.get("data") or {}
    return {
        "access_token": data.get("access_token", ""),
        "refresh_token": data.get("refresh_token", ""),
        "expire_in": data.get("expires_in", 7200),
    }


# ── 群列表 ────────────────────────────────────────────────────────────────

def _uat_headers(uat: str) -> dict:
    return {"Authorization": f"Bearer {uat}", "Content-Type": "application/json; charset=utf-8"}


def _is_auth_error(code: int) -> bool:
    return code in (99991663, 99991661, 99991664, 99991668)


def list_chats(uat: str, page_size: int = 100) -> list[dict]:
    """列出用户所在的全部群（分页，最多 400 个）。"""
    chats: list[dict] = []
    page_token: Optional[str] = None
    for _ in range(4):
        params: dict = {"page_size": page_size}
        if page_token:
            params["page_token"] = page_token
        try:
            r = requests.get(f"{_BASE}/im/v1/chats", headers=_uat_headers(uat),
                             params=params, timeout=_TIMEOUT)
            d = r.json()
        except Exception as exc:
            raise FeishuError(f"list_chats 失败: {exc}") from exc
        if d.get("code") != 0:
            if _is_auth_error(d.get("code", 0)):
                raise FeishuAuthError(f"list_chats 鉴权失败: {d}")
            raise FeishuError(f"list_chats 错误: {d}")
        data = d.get("data") or {}
        for item in (data.get("items") or []):
            chats.append({
                "chat_id": item.get("chat_id", ""),
                "name": item.get("name", ""),
                "description": item.get("description", ""),
                "avatar": item.get("avatar", ""),
                "chat_type": item.get("chat_type", ""),
            })
        if not data.get("has_more"):
            break
        page_token = data.get("page_token")
        if not page_token:
            break
    return chats


# ── 消息列表 ──────────────────────────────────────────────────────────────

def fetch_messages(uat: str, chat_id: str,
                   start_time: Optional[int] = None,
                   end_time: Optional[int] = None,
                   page_size: int = 50,
                   max_pages: int = 20) -> list[dict]:
    """拉取某群消息（按时间范围，时间戳单位：秒），自动翻页到无更多或达 max_pages。

    早期版本只拉一页，活跃群两轮抓取间消息超 page_size 会被永久漏掉；现翻页兜底，
    上限 max_pages（默认 20 = 1000 条）防失控。鉴权失败抛 FeishuAuthError；其余错误
    返回已累积的消息（best-effort，不因中途某页失败丢弃已拉的）。
    """
    base: dict = {
        "container_id_type": "chat",
        "container_id": chat_id,
        "page_size": page_size,
        "sort_type": "ByCreateTimeDesc",
    }
    if start_time:
        base["start_time"] = str(start_time)
    if end_time:
        base["end_time"] = str(end_time)

    items: list[dict] = []
    page_token: Optional[str] = None
    for _ in range(max(1, max_pages)):
        params = dict(base)
        if page_token:
            params["page_token"] = page_token
        try:
            r = requests.get(f"{_BASE}/im/v1/messages", headers=_uat_headers(uat),
                             params=params, timeout=_TIMEOUT)
            d = r.json()
        except Exception as exc:
            if items:
                logger.debug(f"fetch_messages({chat_id}) 中途失败，返回已拉 {len(items)} 条: {exc}")
                return items
            raise FeishuError(f"fetch_messages({chat_id}) 失败: {exc}") from exc
        if d.get("code") != 0:
            if _is_auth_error(d.get("code", 0)):
                raise FeishuAuthError(f"fetch_messages 鉴权失败: {d}")
            logger.debug(f"fetch_messages({chat_id}) code={d.get('code')}: {d}")
            return items
        data = d.get("data") or {}
        items.extend(data.get("items") or [])
        if not data.get("has_more"):
            break
        page_token = data.get("page_token")
        if not page_token:
            break
    return items


# ── 媒体下载（图片/视频二进制，供 OCR 抽文字）──────────────────────────────

def _check_binary(resp: requests.Response, ctx: str) -> bytes:
    """飞书媒体接口成功返回二进制、失败返回 JSON。统一判错后返回 bytes。"""
    if resp.status_code != 200 or not resp.content:
        raise FeishuError(f"{ctx} 状态={resp.status_code} 无内容")
    ctype = (resp.headers.get("content-type") or "").lower()
    if "json" in ctype:
        try:
            d = resp.json()
        except Exception:
            d = {}
        if d.get("code") not in (0, None):
            if _is_auth_error(d.get("code", 0)):
                raise FeishuAuthError(f"{ctx} 鉴权失败: {d}")
            raise FeishuError(f"{ctx} 错误: {d}")
    return resp.content


def download_image(uat: str, image_key: str) -> bytes:
    """下载飞书图片二进制（GET /im/v1/images/{image_key}，image_type=message）。"""
    ctx = f"download_image({image_key})"
    try:
        r = requests.get(f"{_BASE}/im/v1/images/{image_key}",
                         headers=_uat_headers(uat),
                         params={"image_type": "message"},
                         timeout=30)
    except Exception as exc:
        raise FeishuError(f"{ctx} 失败: {exc}") from exc
    return _check_binary(r, ctx)


def download_message_resource(uat: str, message_id: str,
                              file_key: str, type: str = "video") -> bytes:
    """下载消息内文件资源二进制（GET /im/v1/messages/{message_id}/resources/{file_key}）。

    type: image / video / file 等。视频用 type=video。
    """
    ctx = f"download_resource({message_id},{file_key})"
    try:
        r = requests.get(f"{_BASE}/im/v1/messages/{message_id}/resources/{file_key}",
                         headers=_uat_headers(uat),
                         params={"type": type},
                         timeout=60)
    except Exception as exc:
        raise FeishuError(f"{ctx} 失败: {exc}") from exc
    return _check_binary(r, ctx)


# ── 发送（机器人身份，tenant_access_token）─────────────────────────────────
# 与读取通路完全独立：任何应用（含用户 OAuth 模式的）都能用 app_id/secret 换
# tenant token 做机器人发送——一个应用可同时承担「用户 OAuth 读」+「机器人发」。
# 前提：飞书后台已开 im:message:send_as_bot + im:resource 并发布版本，且机器人
# 已被拉进目标群（否则 230002）。

def upload_image(token: str, image_bytes: bytes,
                 filename: str = "image.jpg", mime: str = "image/jpeg") -> str:
    """上传图片得 image_key（POST /im/v1/images，multipart，image_type=message）。

    限制：≤10MB、分辨率 ≤12000×12000。返回 image_key（用于 post 富文本 img 元素）。
    """
    ctx = f"upload_image({filename}, {len(image_bytes)}B)"
    try:
        r = requests.post(f"{_BASE}/im/v1/images",
                          headers={"Authorization": f"Bearer {token}"},
                          data={"image_type": "message"},
                          files={"image": (filename, image_bytes, mime)},
                          timeout=30)
        d = r.json()
    except Exception as exc:
        raise FeishuError(f"{ctx} 失败: {exc}") from exc
    if d.get("code") != 0:
        if _is_auth_error(d.get("code", 0)):
            raise FeishuAuthError(f"{ctx} 鉴权失败: {d}")
        raise FeishuError(f"{ctx} 错误: {d}")
    key = (d.get("data") or {}).get("image_key", "")
    if not key:
        raise FeishuError(f"{ctx} 无 image_key: {d}")
    return key


def send_message(token: str, receive_id: str, msg_type: str, content: dict,
                 receive_id_type: str = "chat_id") -> dict:
    """发消息到群/单聊（POST /im/v1/messages）。返回 data（含 message_id）。

    receive_id_type: chat_id(默认,发群)/open_id(单聊私发,如看门狗私发刘华杰)。
    content 传 dict（如 post 富文本结构），内部序列化为 JSON 字符串——飞书要求
    content 字段是**字符串化的 JSON**，由这里统一处理转义。msg_type: text / post。
    机器人必须在群里（230002），且应用已开 im:message:send_as_bot。
    """
    ctx = f"send_message({receive_id}, {msg_type})"
    try:
        r = requests.post(f"{_BASE}/im/v1/messages",
                          headers=_uat_headers(token),
                          params={"receive_id_type": receive_id_type},
                          json={"receive_id": receive_id, "msg_type": msg_type,
                                "content": json.dumps(content, ensure_ascii=False)},
                          timeout=15)
        d = r.json()
    except Exception as exc:
        raise FeishuError(f"{ctx} 失败: {exc}") from exc
    if d.get("code") != 0:
        if _is_auth_error(d.get("code", 0)):
            raise FeishuAuthError(f"{ctx} 鉴权失败: {d}")
        raise FeishuError(f"{ctx} 错误: {d}")
    return d.get("data") or {}


# ── 消息解析 ──────────────────────────────────────────────────────────────

def parse_message(msg: dict, chat_id: str = "", chat_name: str = "") -> dict:
    """把一条原始飞书消息归一化为入库结构。"""
    msg_id = msg.get("message_id", "")
    msg_type = msg.get("msg_type", "text")
    sender = msg.get("sender") or {}
    sender_id = sender.get("id", "")
    sender_type = sender.get("sender_type", "user")
    create_ms = int(msg.get("create_time") or 0)
    created_at = (dt.datetime.fromtimestamp(create_ms / 1000).isoformat()
                  if create_ms else "")
    content_raw = (msg.get("body") or {}).get("content", "")
    content_text = _extract_text(msg_type, content_raw)
    return {
        "message_id": msg_id,
        "chat_id": chat_id,
        "chat_name": chat_name,
        "sender_id": sender_id,
        "sender_type": sender_type,
        "msg_type": msg_type,
        "content_text": content_text,
        "content_raw": content_raw,
        "created_at": created_at,
    }


def _extract_text(msg_type: str, content_raw: str) -> str:
    """从 body.content（JSON 字符串）提取纯文本。"""
    if not content_raw:
        return ""
    try:
        data = json.loads(content_raw)
    except Exception:
        return content_raw[:500]

    if msg_type == "text":
        return (data.get("text") or "").strip()

    # 富文本(post)/卡片(interactive)：结构相近，统一解析
    #   post:        {zh_cn|en_us: {title, content: [[{tag,text}]]}} 或直接 {title, content}
    #   interactive: {title, elements: [[{tag:text}, {tag:a, href}]]}（多为图片）
    if msg_type in ("post", "interactive"):
        return _extract_rich(data)

    if msg_type == "system":
        return _extract_system(data)

    _TYPE_LABELS = {
        "image": "[图片]", "file": "[文件]", "sticker": "[表情包]",
        "audio": "[语音]", "video": "[视频]", "merge_forward": "[合并转发]",
        "location": "[位置]", "share_user": "[名片]", "share_chat": "[群名片]",
    }
    if msg_type in _TYPE_LABELS:
        if msg_type == "file":
            name = data.get("file_name", "")
            return f"[文件: {name}]" if name else "[文件]"
        return _TYPE_LABELS[msg_type]

    return str(data)[:200]


def _extract_rich(data: dict) -> str:
    """解析富文本/卡片为纯文本(含图片用 markdown ![](url) 表达，前端可渲染)。

    兼容 post 的 {zh_cn:{title,content}} / {title,content} 与 interactive 的
    {title, elements}。元素 tag 支持 text / a / at / img。
    """
    node = data.get("zh_cn") or data.get("en_us") or data
    title = (node.get("title") or "").strip()
    rows = node.get("content") or node.get("elements") or []

    lines: list[str] = []
    if title:
        lines.append(title)
    for row in (rows or []):
        seg: list[str] = []
        for elem in (row or []):
            if not isinstance(elem, dict):
                continue
            tag = (elem.get("tag") or "").lower()
            if tag == "text":
                seg.append(elem.get("text", ""))
            elif tag == "a":
                # 飞书卡片里图片常以 ![图片]( + a.href(末尾带")") 两段拼出
                seg.append(elem.get("href", "") or elem.get("text", ""))
            elif tag == "at":
                seg.append(f"@{elem.get('user_name', '')}")
            elif tag in ("img", "image"):
                url = elem.get("image_url") or elem.get("url") or ""
                if url:
                    seg.append(f"![图片]({url})")
        line = "".join(seg).strip()
        if line:
            lines.append(line)
    return "\n".join(lines).strip()


def _extract_system(data: dict) -> str:
    """系统消息(入群/撤回等)：套用模板并填充用户名，英文常见入群语翻成中文。"""
    tmpl = (data.get("template") or "").strip()
    if not tmpl:
        return "[系统消息]"

    def _names(key: str) -> str:
        vals = data.get(key) or []
        return "、".join(str(v) for v in vals) if isinstance(vals, list) else str(vals)

    out = tmpl.replace("{to_chatters}", _names("to_chatters")) \
              .replace("{from_user}", _names("from_user"))
    # 高频英文入群提示 → 中文
    if "joined the group" in tmpl:
        to = _names("to_chatters") or "新成员"
        frm = _names("from_user")
        return f"{to} 加入了群聊" + (f"（由 {frm} 邀请）" if frm else "")
    return out.strip() or "[系统消息]"


_VIDEO_EXT = (".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v")


def extract_media_keys(msg_type: str, content_raw: str) -> dict:
    """从消息 content_raw 解析媒体 key，供下载/OCR 用。

    返回 ``{"images": [image_key, ...], "video": {"file_key": ...} | None,
    "video_urls": [url, ...]}``。
    - image 消息：``{"image_key": "..."}`` -> images
    - video 消息：``{"file_key": "..."}`` -> video（下载还需 message_id，调用处带）
    - post / interactive：遍历元素取 image_key（img/image tag）；对 ``a`` tag，
      若 href 指向视频文件（.mp4/.mov/...）则计入 video_urls（公网直链，OCR 时
      直接下载抽帧，无需飞书 token——第三方同步群的视频常以这种卡片存在）
    其余类型或解析失败返回空（images=[], video=None, video_urls=[]）。
    """
    out: dict = {"images": [], "video": None, "video_urls": []}
    if not content_raw:
        return out
    try:
        data = json.loads(content_raw)
    except Exception:
        return out

    if msg_type == "image":
        k = data.get("image_key")
        if k:
            out["images"].append(k)
        return out
    if msg_type == "video":
        fk = data.get("file_key")
        if fk:
            out["video"] = {"file_key": fk}
        return out
    if msg_type in ("post", "interactive"):
        node = data.get("zh_cn") or data.get("en_us") or data
        rows = node.get("content") or node.get("elements") or []
        for row in (rows or []):
            for elem in (row or []):
                if not isinstance(elem, dict):
                    continue
                tag = (elem.get("tag") or "").lower()
                if tag in ("img", "image"):
                    k = elem.get("image_key") or elem.get("media_id") or ""
                    if k:
                        out["images"].append(k)
                elif tag == "a":
                    href = elem.get("href") or ""
                    if href and href.split("?", 1)[0].lower().endswith(_VIDEO_EXT):
                        out["video_urls"].append(href)
    return out
