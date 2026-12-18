"""飞书群消息抓取 API。

OAuth 用户授权 → 拉取用户所在全部群的消息 → 存入 feishu_messages 表。
后台每 30 分钟增量拉一轮。

端点::
    GET  /api/feishu/auth-url      获取飞书授权 URL（前端跳转用）
    GET  /api/feishu/callback      OAuth 回调（飞书跳回，code→token）
    GET  /api/feishu/chats         已缓存群列表
    GET  /api/feishu/messages      消息列表（分页/搜索/群过滤）
    POST /api/feishu/refresh       立即抓取一轮
    GET  /api/feishu/status        抓取状态
    GET  /api/feishu/config        当前配置
    PUT  /api/feishu/config        更新 App ID / App Secret
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from loguru import logger
from pydantic import BaseModel

from quantforge.api.routes.auth import get_current_user
from quantforge.api import ai_client
from quantforge.data.storage import db_cache
from quantforge.data.feed import feishu as _fs
from quantforge.data.feed import feishu_ocr as _ocr

router = APIRouter(prefix="/feishu", tags=["feishu"])

# ── 群标签偏好（全部群可见 + 自定义顺序 + 每群多前缀过滤 + 计入汇总）─────────
# 偏好存 app_config 一个 JSON（feishu:group_prefs）：
#   {
#     "order":   [chat_id, ...],          # 标签显示顺序（不在表里的群按群名补到末尾）
#     "summary": [chat_id, ...],          # 计入每日汇总的群（空=全部群都汇总）
#     "markers": {chat_id: [前缀, ...]},   # 该群只看「机器人转发中以此开头」的消息（可多选）
#   }
# 例：震哥群 markers=["3","胡汉三"] = 只看正文以「3：」「3:」「胡汉三：」「胡汉三:」开头的转发。
_CFG_GROUP_PREFS = "feishu:group_prefs"
_LEGACY_ZHENGE_MARKER = "feishu:marker_zhenge"   # 旧单群标记，启动时迁移一次


def _markers_to_prefixes(markers: list[str] | None) -> list[str]:
    """多标记 → 正文起始前缀列表（每个标记产生全角/半角冒号两种）；空返回 []。"""
    out: list[str] = []
    for m in markers or []:
        m = (m or "").strip()
        if m:
            out += [f"{m}：", f"{m}:"]
    return out


_WS_RE = re.compile(r"\s+")
_MARKER_HEAD_RE = re.compile(r"^[^\s：:]{1,12}[：:]")  # 去掉「发言人/标记：」前缀再比对


def _norm_content(text: str) -> str:
    """正文归一化指纹（用于跨群去重）：去发言前缀、压空白、取前 120 字。"""
    t = (text or "").strip()
    t = _MARKER_HEAD_RE.sub("", t, count=1).strip()
    t = _WS_RE.sub("", t)
    return t[:120]


def _dedup_messages(msgs: list[dict]) -> list[dict]:
    """同一条（或转发同源）消息在多个群重复时只保留第一条。"""
    seen: set[str] = set()
    out: list[dict] = []
    for m in msgs:
        key = _norm_content(m.get("content_text", ""))
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        out.append(m)
    return out

# ── 配置键 ────────────────────────────────────────────────────────────────
# 多应用：feishu:apps 存 JSON 数组，每项一个飞书应用（独立 app_id/secret/token）。
# 下列旧单值键仅用于一次性迁移到 apps[0]，迁移后不再读取。
_CFG_APPS         = "feishu:apps"
_CFG_APP_ID       = "feishu:app_id"
_CFG_APP_SECRET   = "feishu:app_secret"
_CFG_UAT          = "feishu:user_access_token"
_CFG_RT           = "feishu:refresh_token"
_CFG_UAT_EXPIRE   = "feishu:uat_expire_at"   # Unix 时间戳（字符串）
_CFG_OPEN_ID      = "feishu:open_id"
_CFG_USER_NAME    = "feishu:user_name"
_CFG_ENABLED      = "feishu:enabled"
_CFG_REDIRECT_URI = "feishu:redirect_uri"
_CFG_AUTH_MODE    = "feishu:auth_mode"   # "tenant"=应用身份自动授权 / "user"=OAuth用户授权

_DEFAULT_APP_ID     = os.getenv("QF_FEISHU_APP_ID", "")
_DEFAULT_APP_SECRET = os.getenv("QF_FEISHU_APP_SECRET", "")
_DEFAULT_REDIRECT   = os.getenv("QF_FEISHU_REDIRECT", "http://62.234.61.169/api/feishu/callback")

_CRAWL_INTERVAL = 300    # 5 分钟增量拉一轮（2026-09-11 起，原 30 分钟）
_crawl_lock = asyncio.Lock()   # 全量 crawl_once 与定向快抓 crawl_chats_once 互斥
                                # （两路并发刷新 UAT 会作废滚动 token）
_MSG_PAGE_SIZE  = 50     # 每次每群拉 N 条
_LOOKBACK_DAYS  = 7      # 首次抓取回溯天数

_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="feishu")
# 汇总状态：apps=各应用本轮结果，added/chats/error 为汇总，兼容旧前端 last_run。
_last_status: dict = {"at": None, "ok": None, "added": 0, "error": "", "chats": 0, "apps": []}


async def _run(fn, *args):
    return await asyncio.get_event_loop().run_in_executor(_EXECUTOR, fn, *args)


# ── 配置读写 ──────────────────────────────────────────────────────────────

def _cfg(key: str, default: str = "") -> str:
    return db_cache.app_config_get(key, default) or default


def _set_cfg(key: str, val: str) -> None:
    db_cache.app_config_set(key, val)


# ── 多应用配置模型 ─────────────────────────────────────────────────────────
# feishu:apps = JSON 数组，每项一个飞书应用：
#   {id, name, app_id, app_secret, redirect_uri, auth_mode, enabled,
#    uat, rt, uat_expire_at, open_id, user_name}
# id 为本地标识（关联 feishu_messages/feishu_chats.app_id 与 OAuth state）。

def _new_app_id() -> str:
    return uuid.uuid4().hex[:8]


def _migrate_legacy_apps() -> list[dict]:
    """旧单值配置 → 一个应用（保留现有 auth_mode/redirect_uri/token）。"""
    old_app_id = _cfg(_CFG_APP_ID, _DEFAULT_APP_ID)
    if not old_app_id:
        return []
    return [{
        "id": "default",
        "name": _cfg(_CFG_USER_NAME, "") or "默认应用",
        "app_id": old_app_id,
        "app_secret": _cfg(_CFG_APP_SECRET, _DEFAULT_APP_SECRET),
        "redirect_uri": _cfg(_CFG_REDIRECT_URI, _DEFAULT_REDIRECT),
        "auth_mode": _cfg(_CFG_AUTH_MODE, "").strip().lower(),
        "enabled": _cfg(_CFG_ENABLED, "1") == "1",
        "uat": _cfg(_CFG_UAT, ""),
        "rt": _cfg(_CFG_RT, ""),
        "uat_expire_at": _cfg(_CFG_UAT_EXPIRE, ""),
        "open_id": _cfg(_CFG_OPEN_ID, ""),
        "user_name": _cfg(_CFG_USER_NAME, ""),
    }]


def _load_apps() -> list[dict]:
    """读取全部飞书应用；首次无配置时迁移旧单值。"""
    raw = _cfg(_CFG_APPS, "")
    apps: list[dict] = []
    if raw:
        try:
            apps = json.loads(raw)
        except Exception:
            apps = []
    if not isinstance(apps, list):
        apps = []
    if not apps:
        apps = _migrate_legacy_apps()
        if apps:
            _save_apps(apps)
    out: list[dict] = []
    for a in apps:
        if not isinstance(a, dict):
            continue
        a.setdefault("id", _new_app_id())
        a.setdefault("name", a.get("app_id") or "飞书应用")
        a.setdefault("app_id", "")
        a.setdefault("app_secret", "")
        a.setdefault("redirect_uri", _DEFAULT_REDIRECT)
        a.setdefault("auth_mode", "")
        a.setdefault("enabled", True)
        a.setdefault("uat", "")
        a.setdefault("rt", "")
        a.setdefault("uat_expire_at", "")
        a.setdefault("open_id", "")
        a.setdefault("user_name", "")
        out.append(a)
    return out


def _save_apps(apps: list[dict]) -> None:
    _set_cfg(_CFG_APPS, json.dumps(apps, ensure_ascii=False))


def _get_app(app_id: str) -> dict | None:
    for a in _load_apps():
        if a["id"] == app_id:
            return a
    return None


def _persist_app(app: dict) -> None:
    """把单个应用的字段变更写回 apps 列表并持久化。"""
    apps = _load_apps()
    for i, a in enumerate(apps):
        if a["id"] == app["id"]:
            apps[i] = app
            break
    _save_apps(apps)


# ── 应用级辅助（接受 app 配置 dict）──────────────────────────────────────

def _has_creds(app: dict) -> bool:
    """是否已配置应用凭据（app_id + app_secret）——任何 token 通路都依赖它。"""
    return bool(app.get("app_id") and app.get("app_secret"))


def _auth_mode(app: dict) -> str:
    """授权模式。显式配置优先；未显式配置时按 token 状态智能选择：

    - 已有 user_access_token / refresh_token → 'user'（用户授权过，走 OAuth）；
    - 否则有 app_id/secret → 'tenant'（机器人身份零点击自动抓取）；
    - 都没有 → 'user'（引导用户去 OAuth）。

    注意：user OAuth 换 token 同样需要 app_id/secret，故「有凭据」不等同于
    「要用 tenant」。否则配了凭据的 OAuth 用户会被误切到机器人模式——OAuth
    拿到的 token 被忽略、机器人又不在群，最终一个群都抓不到。
    """
    raw = (app.get("auth_mode") or "").strip().lower()
    if raw in ("tenant", "user"):
        return raw
    if app.get("uat") or app.get("rt"):
        return "user"
    return "tenant" if _has_creds(app) else "user"


def _is_tenant_mode(app: dict) -> bool:
    return _auth_mode(app) == "tenant"


def _has_auth(app: dict) -> bool:
    """是否具备抓取所需凭据。

    - 应用身份模式：必须已配置 app_id/secret（缺则抓不了，不再假装已授权）。
    - 用户模式：有未过期的 UAT，或有 RT + 应用凭据可自动续期。
    """
    if _is_tenant_mode(app):
        return _has_creds(app)
    if app.get("uat") and not _uat_expired(app):
        return True
    return bool(app.get("rt") and _has_creds(app))


# ── 群标签偏好读写 ──────────────────────────────────────────────────────────

def _load_prefs() -> dict:
    """读取群标签偏好 JSON（容错 + 补默认键）。"""
    raw = _cfg(_CFG_GROUP_PREFS, "")
    prefs: dict = {}
    if raw:
        try:
            prefs = json.loads(raw)
        except Exception:
            prefs = {}
    if not isinstance(prefs, dict):
        prefs = {}
    prefs.setdefault("order", [])
    prefs.setdefault("summary", [])
    prefs.setdefault("markers", {})
    prefs.setdefault("pinned", [])
    # 旧单群「震哥」标记一次性迁移：按群名找到 chat_id 写进 markers
    legacy = _cfg(_LEGACY_ZHENGE_MARKER, "")
    if legacy and not prefs["markers"]:
        for c in db_cache.feishu_list_chats():
            if "震哥" in (c.get("name") or ""):
                prefs["markers"][c.get("chat_id", "")] = [legacy.strip()]
                _save_prefs(prefs)
                _set_cfg(_LEGACY_ZHENGE_MARKER, "")
                break
    return prefs


def _save_prefs(prefs: dict) -> None:
    _set_cfg(_CFG_GROUP_PREFS, json.dumps(prefs, ensure_ascii=False))


def _resolve_groups() -> list[dict]:
    """全部已抓到的群 + 偏好，按用户自定义顺序返回。

    每项 {chat_id, name, markers:[...], in_summary:bool, pinned:bool}。
    """
    prefs = _load_prefs()
    order = prefs.get("order") or []
    markers = prefs.get("markers") or {}
    pinned_set = set(prefs.get("pinned") or [])
    sel = set(prefs.get("summary") or [])
    idx = {cid: i for i, cid in enumerate(order)}
    chats = db_cache.feishu_list_chats()
    chats.sort(key=lambda c: (idx.get(c.get("chat_id", ""), 10 ** 6), c.get("name", "")))
    out: list[dict] = []
    for c in chats:
        cid = c.get("chat_id", "")
        if not cid:
            continue
        out.append({
            "chat_id": cid,
            "name": c.get("name", "") or cid,
            "markers": [m for m in markers.get(cid, []) if m],
            # 未做任何选择时默认全部计入汇总
            "in_summary": (cid in sel) if sel else True,
            "pinned": cid in pinned_set,
        })
    return out


def _markers_for_chat(chat_id: str) -> list[str]:
    """某 chat_id 的正文前缀过滤标记列表（无则空）。"""
    if not chat_id:
        return []
    return [m for m in (_load_prefs().get("markers") or {}).get(chat_id, []) if m]


def _prune_prefs(stale_ids: set[str]) -> None:
    """从群标签偏好里移除已失效群的 chat_id（order/summary/markers），保持偏好干净。"""
    if not stale_ids:
        return
    prefs = _load_prefs()
    changed = False
    new_order = [cid for cid in (prefs.get("order") or []) if cid not in stale_ids]
    if len(new_order) != len(prefs.get("order") or []):
        prefs["order"] = new_order
        changed = True
    new_summary = [cid for cid in (prefs.get("summary") or []) if cid not in stale_ids]
    if len(new_summary) != len(prefs.get("summary") or []):
        prefs["summary"] = new_summary
        changed = True
    new_pinned = [cid for cid in (prefs.get("pinned") or []) if cid not in stale_ids]
    if len(new_pinned) != len(prefs.get("pinned") or []):
        prefs["pinned"] = new_pinned
        changed = True
    markers = prefs.get("markers") or {}
    new_markers = {cid: v for cid, v in markers.items() if cid not in stale_ids}
    if len(new_markers) != len(markers):
        prefs["markers"] = new_markers
        changed = True
    if changed:
        _save_prefs(prefs)
        logger.info(f"feishu._prune_prefs: 清理 {len(stale_ids)} 个失效群的偏好脏 id")


def _reconcile_chats(live_by_app: dict[str, set[str]]) -> dict:
    """对比本地群列表与各应用实际群列表，删除确认失效的群标签。

    失效判定（2026-10-08 收紧）：群的【归属应用本轮成功拉到群列表】且【所有成功拉取
    的应用的列表里都没有它】才删。归属应用拉取失败（token 过期/限流/网络）时其群一律
    保留——旧逻辑用成功应用的并集直接差减，单应用一次 transient 失败就把整批群连同
    用户勾选/置顶/标记静默抹掉（10-06 vv UAT 过期丢 29 群事故，浑水调研等汇总勾选丢失）。
    仅删 feishu_chats 行（不动 feishu_messages），并清理 group_prefs 里的脏 id。
    live_by_app: {本地 app_id: 该应用本轮拉到的 chat_id 集合}（仅 chats_fetched=True 的应用）。
    返回 {removed, live}。
    """
    local_chats = db_cache.feishu_list_chats()
    live_union: set[str] = set()
    for ids in live_by_app.values():
        live_union.update(ids)
    stale = {
        c.get("chat_id", "")
        for c in local_chats
        if c.get("chat_id")
        and str(c.get("app_id") or "") in live_by_app
        and c.get("chat_id") not in live_union
    }
    if not stale:
        return {"removed": 0, "live": len(live_union)}
    removed = db_cache.feishu_delete_chats(list(stale))
    _prune_prefs(stale)
    sample = sorted(stale)[:10]
    logger.info(f"feishu.reconcile_chats: 本地 {len(local_chats)} 群，"
                f"{len(live_by_app)} 个应用实拉 {len(live_union)} 群，"
                f"清理失效 {removed} 群：{sample}{'…' if len(stale) > 10 else ''}")
    return {"removed": removed, "live": len(live_union)}


def _uat_expired(app: dict) -> bool:
    """user_access_token 是否已过期（保守：提前 5min 认为过期）。"""
    expire_str = app.get("uat_expire_at") or ""
    if not expire_str:
        return True
    try:
        return time.time() > float(expire_str) - 300
    except Exception:
        return True


def _save_token(app: dict, data: dict) -> None:
    """把换/续期结果写回应用配置并持久化。"""
    if data.get("access_token"):
        app["uat"] = data["access_token"]
    if data.get("refresh_token"):
        app["rt"] = data["refresh_token"]
    expire_in = int(data.get("expire_in", 7200))
    app["uat_expire_at"] = str(time.time() + expire_in)
    if data.get("open_id"):
        app["open_id"] = data["open_id"]
    if data.get("name"):
        app["user_name"] = data["name"]
    _persist_app(app)


# ── token 自动续期 ────────────────────────────────────────────────────────

async def _ensure_token(app: dict, force: bool = False) -> str:
    """返回可用于读群/读消息的 Bearer token。

    - 应用身份模式：换 tenant_access_token，完全自动、无需用户点确认。
    - 用户授权模式：返回有效的 user_access_token（过期自动续期）。
    force=True：强制续期/重换，绕过本地缓存判断--用于 UAT/TAT 被别处 refresh
    作废（飞书 99991668）后的即时自愈，否则要干等本地 expire 到点才换 token。
    """
    if _is_tenant_mode(app):
        try:
            return await _run(_fs.get_tenant_access_token, app["app_id"], app["app_secret"], force)
        except _fs.FeishuError as exc:
            logger.warning(f"feishu({app.get('name')}): 取 tenant_access_token 失败: {exc}")
            raise HTTPException(status_code=502, detail=f"飞书应用鉴权失败: {exc}")
    return await _ensure_valid_uat(app, force=force)


async def _heal_used_rt(app: dict, tried_rt: str, err: str) -> Optional[str]:
    """RT 被别处使用（code 20038）后的自愈：重读库中 token 状态恢复可用 UAT。

    飞书 RT 滚动一次性——等锁/并发期间别的调用方刷新落库后，本地手里的旧
    RT 再刷必 20038。库中 UAT 已有效就直接复用；否则用库中新 RT 再续一次。
    返回可用 UAT；非 20038 或无法自愈返回 None（调用方按原错误处理）。
    """
    if "20038" not in err:
        return None
    fresh = _get_app(app["id"]) or {}
    if fresh.get("uat") and not _uat_expired(fresh):
        app.update({k: fresh.get(k) for k in ("uat", "rt", "uat_expire_at")})
        logger.info(f"feishu({app.get('name')}): RT 被别处使用，复用库中新 UAT 自愈")
        return app["uat"]
    new_rt = fresh.get("rt") or ""
    if new_rt and new_rt != tried_rt:
        try:
            data = await _run(_fs.refresh_user_token,
                              app["app_id"], app["app_secret"], new_rt)
            _save_token(app, data)
            logger.info(f"feishu({app.get('name')}): 用库中新 RT 续期自愈成功")
            return data["access_token"]
        except _fs.FeishuError:
            return None
    return None


async def _ensure_valid_uat(app: dict, force: bool = False) -> str:
    """返回有效的 user_access_token；过期则自动用 refresh_token 续期。

    若无 RT 或 RT 也失效，抛 HTTPException 401 提示重新授权。
    force=True 时无视本地 expire 判断直接续期（UAT 被别处作废后自愈用）。
    """
    uat = app.get("uat") or ""
    if not uat:
        raise HTTPException(status_code=401, detail="feishu_not_authed")
    if not force and not _uat_expired(app):
        return uat
    rt = app.get("rt") or ""
    if not rt:
        raise HTTPException(status_code=401, detail="feishu_not_authed")
    try:
        data = await _run(_fs.refresh_user_token, app["app_id"], app["app_secret"], rt)
        _save_token(app, data)
        return data["access_token"]
    except _fs.FeishuAuthError as exc:
        logger.warning(f"feishu({app.get('name')}): refresh_token 失效，需重新授权: {exc}")
        raise HTTPException(status_code=401, detail="feishu_token_expired")
    except _fs.FeishuError as exc:
        healed = await _heal_used_rt(app, rt, str(exc))
        if healed is not None:
            return healed
        logger.warning(f"feishu({app.get('name')}): 续期失败: {exc}")
        raise HTTPException(status_code=502, detail=f"飞书续期失败: {exc}")


# ── 抓取逻辑 ──────────────────────────────────────────────────────────────

async def _list_chats_with_reauth(app: dict, token: str) -> tuple[list[dict], str]:
    """拉群列表；撞 UAT 失效(99991668 等)则强制续期重试一次，返回 (chats, 最新token)。

    user_access_token 可能被另一实例 refresh 作废（飞书 refresh_token 一次性），
    此时本地 expire 判断还没到点、_ensure_token 会复用废 token -> list_chats 抛
    FeishuAuthError。这里 force 续期拿新 UAT 重试，避免干等到本地 expire。
    """
    try:
        return await _run(_fs.list_chats, token), token
    except _fs.FeishuAuthError:
        token = await _ensure_token(app, force=True)
        return await _run(_fs.list_chats, token), token


async def _fetch_messages_with_reauth(app: dict, token: str, chat_id: str,
                                      start_ts: int | None) -> tuple[list[dict], str]:
    """拉某群消息；撞 UAT 失效则强制续期重试一次，返回 (msgs, 最新token)。"""
    try:
        return await _run(_fs.fetch_messages, token, chat_id, start_ts, None, _MSG_PAGE_SIZE), token
    except _fs.FeishuAuthError:
        token = await _ensure_token(app, force=True)
        return await _run(_fs.fetch_messages, token, chat_id, start_ts, None, _MSG_PAGE_SIZE), token


async def _pull_chat_new_msgs(app: dict, token: str, chat_id: str,
                              chat_name: str) -> tuple[int, str, str]:
    """按水位增量拉一个群的新消息入库。返回 (新增条数, 最新token, err)。

    err: ''=成功（含无新消息）；'auth'=鉴权失败（token 作废，调用方应中断该
    应用本轮后续群）；'fail'=单群拉取失败（跳过该群继续）。全量抓取
    （_crawl_one_app）与定向快抓（crawl_chats_once）共用。
    """
    # 增量：从库里最新一条往后拉；首次则回溯 _LOOKBACK_DAYS 天
    latest = await _run(db_cache.feishu_latest_msg_time, chat_id)
    if latest:
        try:
            start_dt = datetime.fromisoformat(latest)
            start_ts = int(start_dt.timestamp()) + 1
        except Exception:
            start_ts = None
    else:
        cutoff = datetime.now(timezone.utc) - timedelta(days=_LOOKBACK_DAYS)
        start_ts = int(cutoff.timestamp())

    try:
        msgs, token = await _fetch_messages_with_reauth(app, token, chat_id, start_ts)
    except (_fs.FeishuAuthError, HTTPException) as exc:
        logger.warning(f"feishu({app.get('name')}): {chat_name} 鉴权失败: {exc}")
        return 0, token, "auth"
    except Exception as exc:
        logger.debug(f"feishu({app.get('name')}): {chat_name} 拉消息失败: {exc}")
        return 0, token, "fail"
    if not msgs:
        return 0, token, ""

    # 去重
    all_ids = [m.get("message_id", "") for m in msgs if m.get("message_id")]
    existing = await _run(db_cache.feishu_existing_ids, all_ids)
    new_msgs = [m for m in msgs if m.get("message_id") and m["message_id"] not in existing]

    rows = [_fs.parse_message(m, chat_id=chat_id, chat_name=chat_name) for m in new_msgs]
    for r in rows:
        r["app_id"] = app["id"]
    added = 0
    if rows:
        added = await _run(db_cache.feishu_upsert_messages, rows)
    return added, token, ""


async def _crawl_one_app(app: dict) -> dict:
    """抓取单个飞书应用可见的全部群消息。返回该应用的抓取结果。"""
    name = app.get("name") or app.get("app_id") or "?"
    res = {"app_id": app["id"], "name": name, "ok": True, "added": 0, "chats": 0, "error": "",
           # chats_fetched=True 表示本轮从飞书 API 真正拉到了群列表（可用于失效群清理）；
           # 拉取失败走本地兜底时为 False，该应用不贡献 live chat_id，避免误删。
           "chats_fetched": False, "chat_ids": []}

    if not app.get("enabled", True):
        res["ok"] = False
        res["error"] = "已禁用"
        return res
    if not _has_creds(app):
        res["ok"] = False
        res["error"] = "缺应用凭据（App ID/Secret）"
        return res
    if not _has_auth(app):
        res["ok"] = False
        res["error"] = "未授权（请重新 OAuth 授权）" if not _is_tenant_mode(app) else "鉴权失败"
        return res

    try:
        token = await _ensure_token(app)
    except HTTPException as exc:
        res["ok"] = False
        res["error"] = f"未授权: {exc.detail}"
        return res

    app_tag = app["id"]  # 本地标识，写入 feishu_messages/chats.app_id 标记来源

    # 刷新群列表（同群跨应用覆盖 app_id 为最近来源）。UAT 被别处作废时自动续期重试。
    try:
        chats, token = await _list_chats_with_reauth(app, token)
        for c in chats:
            c["app_id"] = app_tag
        await _run(db_cache.feishu_upsert_chats, chats)
        res["chats_fetched"] = True
        res["chat_ids"] = [c.get("chat_id", "") for c in chats if c.get("chat_id")]
    except _fs.FeishuAuthError as exc:
        res["ok"] = False
        res["error"] = f"鉴权失败: {exc}"
        return res
    except HTTPException as exc:
        res["ok"] = False
        res["error"] = f"未授权: {exc.detail}"
        return res
    except Exception as exc:
        logger.warning(f"feishu({name}): list_chats 失败: {exc}")
        chats = db_cache.feishu_list_chats()   # 本地兜底：chats_fetched 保持 False，不贡献 live id

    errors = []
    for chat in chats:
        chat_id = chat.get("chat_id", "")
        chat_name = chat.get("name", "")
        if not chat_id:
            continue
        added, token, err = await _pull_chat_new_msgs(app, token, chat_id, chat_name)
        if err == "auth":
            errors.append(f"{chat_name}: 鉴权失败")
            break
        if err == "fail":
            errors.append(f"{chat_name}: 拉取失败")
            continue
        res["added"] += added

    res["chats"] = len(chats)
    res["ok"] = (not errors) or res["added"] > 0
    if errors:
        res["error"] = "；".join(errors)
    logger.info(f"feishu.crawl({name}): chats={len(chats)} new={res['added']}")
    return res


async def crawl_once(reason: str = "manual") -> dict:
    """增量抓取一轮（全量群）。与定向快抓 crawl_chats_once 共用 _crawl_lock，
    防两路并发刷新 UAT（滚动续期会作废线上 token）。"""
    async with _crawl_lock:
        return await _crawl_once_unlocked(reason)


async def crawl_chats_once(chat_ids: list[str], reason: str = "push") -> dict:
    """定向增量抓取：只拉指定群的新消息（push 快路径，60s 一轮）。

    群→应用路由取 feishu_chats.app_id（最近抓到该群的应用）；路由不到的群
    依次用已授权应用试拉（消息按 message_id 全局去重，跨应用重复拉取无害）。
    与全量 crawl_once 共用 _crawl_lock。
    """
    ids = [str(c) for c in (chat_ids or []) if c]
    res: dict = {"chats": len(ids), "added": 0, "error": ""}
    if not ids:
        return res
    async with _crawl_lock:
        # 拿到锁后再读应用/群列表：等锁期间全量抓取可能已刷新 UAT 落库，
        # 拿着等锁前读到的旧 RT 去续期会被飞书滚动续期机制判 20038「已被使用」。
        apps = [a for a in _load_apps()
                if a.get("enabled", True) and _has_creds(a) and _has_auth(a)]
        if not apps:
            res["error"] = "无可用应用"
            return res
        chats_tbl = await _run(db_cache.feishu_list_chats)
        app_of = {str(c.get("chat_id") or ""): str(c.get("app_id") or "")
                  for c in chats_tbl}
        name_of = {str(c.get("chat_id") or ""): str(c.get("name") or "")
                   for c in chats_tbl}

        routed: dict[str, list[str]] = {}
        unrouted: list[str] = []
        for cid in ids:
            aid = app_of.get(cid, "")
            if any(a["id"] == aid for a in apps):
                routed.setdefault(aid, []).append(cid)
            else:
                unrouted.append(cid)

        # 已路由的群按所属应用拉（鉴权失败中断该应用本轮，下轮重试）
        for app in apps:
            targets = routed.get(app["id"], [])
            if not targets:
                continue
            try:
                token = await _ensure_token(app)
            except HTTPException as exc:
                res["error"] = f"未授权: {exc.detail}"
                continue
            for cid in targets:
                added, token, err = await _pull_chat_new_msgs(
                    app, token, cid, name_of.get(cid, cid))
                if err == "auth":
                    break
                res["added"] += added
        # 路由不到所属应用的群（新库/群列表未建）：逐应用试拉，不报错即止
        for cid in unrouted:
            for app in apps:
                try:
                    token = await _ensure_token(app)
                except HTTPException:
                    continue
                added, token, err = await _pull_chat_new_msgs(
                    app, token, cid, name_of.get(cid, cid))
                if err == "":
                    res["added"] += added
                    break
    if res["added"] or res["error"]:
        logger.info(f"feishu.crawl_chats_once({reason}): chats={len(ids)} "
                    f"routed={sum(len(v) for v in routed.values())} "
                    f"added={res['added']}{'' if not res['error'] else ' err=' + res['error']}")
    else:
        logger.debug(f"feishu.crawl_chats_once({reason}): 无新增")
    return res


async def _crawl_once_unlocked(reason: str = "manual") -> dict:
    """增量抓取一轮：遍历全部已启用应用 → 各群拉新消息 → 入库。"""
    apps = _load_apps()
    if not apps:
        _last_status.update(at=datetime.now().isoformat(), ok=False, added=0,
                            error="未配置飞书应用", chats=0, apps=[])
        return dict(_last_status)

    app_results = []
    total_added = 0
    total_chats = 0
    any_ok = False
    errors = []
    live_by_app: dict[str, set[str]] = {}  # 本轮各应用实际拉到的群 id（仅含拉取成功的应用）
    for app in apps:
        r = await _crawl_one_app(app)
        app_results.append(r)
        total_added += r["added"]
        total_chats += r["chats"]
        if r["ok"]:
            any_ok = True
        if r["error"]:
            errors.append(f"{r['name']}: {r['error']}")
        if r.get("chats_fetched"):
            live_by_app[r["app_id"]] = set(r.get("chat_ids") or [])

    # 失效群清理：只清「归属应用本轮成功拉到群列表、且所有成功应用的列表里都没有」的群。
    # 任一应用拉取失败（token 过期/限流/网络）时其群一律保留——旧逻辑按成功应用的
    # 并集直接差减，单应用一次 transient 失败就连用户偏好整批误删（10-06 vv UAT 过期丢 29 群）。
    reconciled = None
    if live_by_app:
        try:
            reconciled = await _run(_reconcile_chats, live_by_app)
        except Exception as exc:
            logger.warning(f"feishu.reconcile_chats 失败: {exc}")

    ok = any_ok or total_added > 0
    _last_status.update(
        at=datetime.now().isoformat(), ok=ok, added=total_added,
        error="；".join(errors), chats=total_chats, apps=app_results,
        reconciled=reconciled,
    )
    logger.info(f"feishu.crawl_once({reason}): apps={len(apps)} chats={total_chats} "
                f"new={total_added} reconciled={reconciled}")
    return dict(_last_status)


async def crawl_loop() -> None:
    logger.info("feishu.crawl_loop: 启动（每 5 分钟增量抓取）")
    await asyncio.sleep(30)
    while True:
        try:
            apps = _load_apps()
            if any(a.get("enabled", True) and _has_auth(a) for a in apps):
                await crawl_once("scheduled")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(f"feishu.crawl_loop 出错: {exc}")
        # 每天 16:00 后自动生成当日四群汇总（昨天16:00→今天16:00），缺则补。
        try:
            await _maybe_auto_summary()
        except Exception as exc:
            logger.debug(f"feishu auto-summary skipped: {exc}")
        await asyncio.sleep(_CRAWL_INTERVAL)


# ── 图片/视频 OCR 回填（独立于抓取，每 10 分钟一批）─────────────────────────
# 抓取本身不做 OCR（保持「立即抓取」快）；OCR 由独立循环 + 手动端点异步回填。
# ocr_text 不进 upsert，由 feishu_set_ocr_text 一次性写入，重抓不冲掉。
_OCR_INTERVAL = 120          # 2 分钟一轮（本地 RapidOCR 快，缩短间隔加速回填）
_OCR_BATCH = 60              # 每轮最多挑多少条待识别消息（本地 OCR 无 API 成本，调大）
_ocr_running: bool = False   # 防重入（手动回填与循环共用同一标志）

# ── LLM 二段整理（去水印/复原对话，按群白名单开启）─────────────────────────
# 「分享」群消息多为带防盗水印的群聊截图：RapidOCR 能读但水印碎片与聊天内容
# 交织（2026-11-10 实测）。白名单群在写 ocr_text **之前**先过 LLM 整理（复用
# qq_group 的整理提示词——QQ 群模块 09-开发、11-09 已下线但代码保留，场景同源），
# 失败重试若干轮后回退原 OCR 文字。必须落库前完成——push/汇总均以 ocr_text
# 非空为终态，先写原始文字就没机会替换了。白名单 feishu:refine_chats
# （chat_id JSON 数组），缺省/"0"=关。
_REFINE_MAX_ATTEMPTS = 2            # LLM 整理重试上限（耗尽回退原 OCR 文字）
_REFINE_TIMEOUT = 60                # 单次整理 LLM 调用超时（ai_client 内部还会重试 3 次）
_REFINE_WALL_BUDGET = 180           # 单条整理墙钟预算：AI 全链路过载时每次调用串穿多
                                    # provider×3 重试可达 10 分钟，强制 3 分钟封顶
_REFINE_PER_ROUND = 3               # 每轮最多整理 N 条（LLM 慢时不拖死整轮 OCR）
_REFINE_BREAK_THRESHOLD = 3         # 连续失败 N 次 → 熔断（AI 服务过载时保推送流通）
_REFINE_BREAK_COOLDOWN = 900        # 熔断时长 15 分钟，期内白名单群直写原 OCR 文字
_refine_attempts: dict[str, int] = {}   # message_id -> 已失败次数（进程内存）
_refine_fail_streak = 0             # 连续整理失败计数（跨轮累计，成功清零）
_refine_open_until = 0.0            # 熔断截止时刻（monotonic）
_refine_chats_cache: tuple[float, frozenset] = (0.0, frozenset())


def _load_refine_chats() -> frozenset:
    """LLM 整理白名单群（60s 缓存）：feishu:refine_chats JSON 数组，缺省/"0"=关。"""
    global _refine_chats_cache
    now = time.monotonic()
    ts, cached = _refine_chats_cache
    if now - ts < 60:
        return cached
    raw = str(db_cache.app_config_get("feishu:refine_chats", "") or "").strip()
    chats: frozenset = frozenset()
    if raw and raw not in ("0", "off"):
        try:
            obj = json.loads(raw)
            if isinstance(obj, list):
                chats = frozenset(str(c).strip() for c in obj if str(c).strip())
        except Exception:
            chats = frozenset()
    _refine_chats_cache = (now, chats)
    return chats


async def _refine_ocr_text(raw: str) -> str:
    """一段 OCR 原文 → LLM 去水印/复原对话文本；空结果/解析失败返回 ''。

    提示词复用 qq_group._REFINE_SYSTEM（QQ 群截图同源场景，已实战校准）；
    ai_client.chat 走 GLM（disable_reasoning 关思考控延迟）。
    """
    from quantforge.api.routes.qq_group import (
        _REFINE_SYSTEM, _build_refine_user, _parse_refine_reply)
    reply = await ai_client.chat(_REFINE_SYSTEM, _build_refine_user([raw]),
                                 max_tokens=4096, caller="feishu_ocr",
                                 timeout=_REFINE_TIMEOUT, disable_reasoning=True)
    _, dialogs = _parse_refine_reply(reply, 1)
    return (dialogs[0] or "").strip() if dialogs else ""


def _first_authed_app() -> dict | None:
    """返回第一个 enabled 且已授权的应用（OCR 取 token 用），无则 None。"""
    for a in _load_apps():
        if a.get("enabled", True) and _has_auth(a):
            return a
    return None


async def _run_ocr_round(app: dict, limit: int = _OCR_BATCH,
                         chat_id: str | None = None) -> dict:
    """对一个应用跑一轮 OCR 回填：挑待识别消息 -> 下载识别 -> 写 ocr_text。

    返回 {processed, frames, skipped, error}。累计帧数达 _ocr.MAX_OCR_FRAMES_PER_RUN 即停。
    """
    global _ocr_running, _refine_fail_streak, _refine_open_until
    res: dict = {"processed": 0, "frames": 0, "skipped": 0, "error": ""}
    if _ocr_running:
        res["error"] = "已在跑"
        return res
    _ocr_running = True
    try:
        try:
            token = await _ensure_token(app)
        except HTTPException as exc:
            res["error"] = f"未授权: {exc.detail}"
            return res
        pending = await _run(db_cache.feishu_messages_without_ocr, limit, chat_id, app["id"])
        if not pending:
            return res
        frames_left = _ocr.MAX_OCR_FRAMES_PER_RUN
        refined_this_round = 0
        for m in pending:
            if frames_left <= 0:
                break
            try:
                text, used = await _ocr.ocr_message_media(token, m)
            except _fs.FeishuAuthError:
                # UAT 被别处作废：强制续期重试一次该消息，避免整轮空 skip 干等本地 expire。
                try:
                    token = await _ensure_token(app, force=True)
                    text, used = await _ocr.ocr_message_media(token, m)
                except Exception as exc:
                    logger.debug(f"feishu.ocr 消息 {m.get('message_id')} 重试仍失败: {exc}")
                    res["skipped"] += 1
                    continue
            except Exception as exc:
                logger.debug(f"feishu.ocr 消息 {m.get('message_id')} 失败: {exc}")
                res["skipped"] += 1
                continue
            if used <= 0:
                # 下载/抽帧失败(含消息撤回234040/无媒体): 标空格跳过, 避免无限重试占配额
                await _run(db_cache.feishu_set_ocr_text, m["message_id"], " ")
                res["skipped"] += 1
                continue
            res["frames"] += used
            frames_left -= used
            # 有文字写文字；已处理但无文字写单空格标记（避免反复挑活，前端/汇总按 strip 隐藏）
            payload = text.strip() or " "
            mid = str(m.get("message_id") or "")
            # 白名单群截图先过 LLM 去水印/复原对话（落库前完成，防 push 推出原始 OCR）
            if payload != " " and str(m.get("chat_id") or "") in _load_refine_chats():
                do_refine = True
                if time.monotonic() < _refine_open_until:
                    do_refine = False   # 熔断中：直写原 OCR，保推送流通
                elif refined_this_round >= _REFINE_PER_ROUND:
                    res["skipped"] += 1
                    continue   # 本轮整理额度用完：保持待处理，下轮再整理
                if do_refine:
                    refined = ""
                    try:
                        refined = await asyncio.wait_for(
                            _refine_ocr_text(payload), timeout=_REFINE_WALL_BUDGET)
                    except Exception as exc:
                        logger.debug(f"feishu.refine 消息 {mid} 失败: {exc}")
                    if refined:
                        _refine_fail_streak = 0
                        payload = refined
                        _refine_attempts.pop(mid, None)
                        refined_this_round += 1
                        res["refined"] = res.get("refined", 0) + 1
                    else:
                        _refine_fail_streak += 1
                        if _refine_fail_streak >= _REFINE_BREAK_THRESHOLD:
                            _refine_open_until = time.monotonic() + _REFINE_BREAK_COOLDOWN
                            logger.info(f"feishu.refine 连续失败 {_refine_fail_streak} 次，"
                                        f"熔断 {_REFINE_BREAK_COOLDOWN // 60} 分钟（白名单群暂直写原 OCR）")
                            # streak 不清零：熔断结束再失败可更快重开，成功时才归零
                        n = _refine_attempts.get(mid, 0) + 1
                        _refine_attempts[mid] = n
                        if n < _REFINE_MAX_ATTEMPTS:
                            res["skipped"] += 1
                            continue   # 不落库，下轮重试（重下载+重 OCR 开销可接受）
                        logger.info(f"feishu.refine 消息 {mid} 重试耗尽，回退原 OCR 文字")
                        _refine_attempts.pop(mid, None)
            await _run(db_cache.feishu_set_ocr_text, m["message_id"], payload)
            res["processed"] += 1
    except Exception as exc:
        res["error"] = str(exc)
        logger.warning(f"feishu._run_ocr_round 失败: {exc}")
    finally:
        _ocr_running = False
    # 空轮（无待识别/无产出）降 debug——push 快路径每分钟都会调，info 会刷日志
    if res["processed"] or res["skipped"] or res["error"]:
        logger.info(f"feishu.ocr_round({app.get('name')}): {res}")
    else:
        logger.debug(f"feishu.ocr_round({app.get('name')}): {res}")
    return res


async def _ocr_round_all(limit: int = _OCR_BATCH,
                         chat_id: str | None = None) -> list[dict]:
    """对所有已授权应用各跑一轮 OCR（按应用路由 token）。

    飞书图片资源仅对消息所属应用可见（错误码 234040「message invisible to the
    operator」），故须按 message.app_id 路由对应应用 token；否则跨应用下载全 400、
    被标空格永久跳过。顺序 await 各应用，_ocr_running 防重入在单应用级别生效。
    """
    out: list[dict] = []
    for app in _load_apps():
        if not app.get("enabled", True) or not _has_auth(app):
            continue
        r = await _run_ocr_round(app, limit, chat_id)
        r["app"] = app.get("name", app.get("id", ""))
        out.append(r)
    return out


async def ocr_chats_once(chat_ids: list[str], limit: int = 10) -> dict:
    """定向 OCR：只回填指定群的待识别媒体消息（push 快路径用）。

    按群路由所属应用（feishu_chats.app_id，跨应用下载会 234040）复用
    _run_ocr_round 的单群过滤；与全局 OCR 循环共用 _ocr_running 防重入——
    全局轮在跑时本轮直接跳过，由下一轮（60s）或全局循环（2min）补上。
    """
    ids = [str(c) for c in (chat_ids or []) if c]
    res: dict = {"processed": 0, "skipped": 0}
    if not ids:
        return res
    apps = {a["id"]: a for a in _load_apps()
            if a.get("enabled", True) and _has_creds(a) and _has_auth(a)}
    if not apps:
        return res
    chats_tbl = await _run(db_cache.feishu_list_chats)
    app_of = {str(c.get("chat_id") or ""): str(c.get("app_id") or "")
              for c in chats_tbl}
    for cid in ids:
        app = apps.get(app_of.get(cid, ""))
        if not app:
            continue
        r = await _run_ocr_round(app, limit, cid)
        res["processed"] += r.get("processed", 0)
        res["skipped"] += r.get("skipped", 0)
    return res


async def ocr_loop() -> None:
    """每 2 分钟按应用回填一批待 OCR 的媒体消息（每个已授权应用用自己的 token）。"""
    logger.info("feishu.ocr_loop: 启动（每 2 分钟按应用回填图片/视频文字）")
    await asyncio.sleep(120)   # 启动 2 分钟后再开始，错开抓取高峰
    while True:
        try:
            await _ocr_round_all()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(f"feishu.ocr_loop 出错: {exc}")
        await asyncio.sleep(_OCR_INTERVAL)


# ── 四群每日汇总 ───────────────────────────────────────────────────────────
# 窗口：昨天 16:00 → 今天 16:00（「刷新」时把结束点延到当前时刻）。每天存一份，
# day = 窗口结束日。AI 逐群提炼要点 + 综述。

_CUTOFF_HOUR = 16          # 4 点切日
_MAX_MSGS_PER_GROUP = 400  # 进 prompt 的每群消息上限（防 token 爆）
_MAX_CHARS_PER_GROUP = 8000
# AI 汇总输出 token 上限。16384 会拖慢生成且边界易截断、触发续写恶性循环；
# 6144 对 4 群「要点+综述」足够（中文 ≈3000 字），仍不够时由 _ai_complete_summary
# 检测「## 综述」缺失并续写兜底（续写只用 2048 小 token 补尾，最多 1 轮）。
_SUMMARY_MAX_TOKENS = 16384  # 贴近实际输出量(注释原说6144够用)；GLM max_tokens 上限 128000，勿设 131072(128K 误为 128KiB)
_SUMMARY_CONT_TOKENS = 2048      # 续写补尾的 token 上限（不再全量大调用）
_SUMMARY_CONT_MIN_LEN = 5500     # 启发式：输出超此长度才认定可能被 max_tokens 截断
_SUMMARY_COOLDOWN = 180          # 秒：同组合 3 分钟内重复刷新直接走缓存，不重跑 AI
_CUSTOM_SUMMARY_TTL = 5 * 86400   # 用户自选群汇总缓存保鲜期（仍可 get_stale 回看历史）

# 后台生成状态：防重入 + 前端轮询（复用 ai_picks 的 _RUNNING 模式）。按 (群指纹,时间指纹)
# 防同一组合重复触发；_summary_status 记最新一次结果供前端轮询判断完成。
_summary_running: dict[str, bool] = {}
_summary_status: dict = {"running": False, "generated_at": "", "day": "",
                         "error": "", "key": "", "msg_count": 0}
_summary_last: dict[str, dict] = {}   # key -> {msg_count, generated_at, ts}


def _parse_groups(groups: Optional[str]) -> Optional[list[str]]:
    """逗号分隔的 chat_id 串 → 列表；空/None → None（=用全局默认汇总范围）。"""
    if groups is None:
        return None
    ids = [g.strip() for g in groups.split(",") if g.strip()]
    return ids or None


def _groups_sig(chat_ids: list[str]) -> str:
    """一组群（与顺序无关）的稳定指纹，用于自选汇总缓存键。空列表代表「全部群」。"""
    s = ",".join(sorted({c for c in (chat_ids or []) if c}))
    return hashlib.md5(s.encode("utf-8")).hexdigest()[:12]


_DEFAULT_TIME_TOKEN = "<default>"   # 默认窗口的时间指纹占位


def _time_sig(start_iso: str, end_iso: str) -> str:
    """自定义时间窗口的稳定指纹（精确到分钟）。供自定义时间汇总缓存键使用。"""
    s = start_iso or _DEFAULT_TIME_TOKEN
    e = end_iso or _DEFAULT_TIME_TOKEN
    return hashlib.md5(f"{s}|{e}".encode("utf-8")).hexdigest()[:8]


def _custom_summary_key(day: str, chat_ids: list[str],
                        time_sig: Optional[str] = None) -> str:
    """自选汇总缓存键：day + 群指纹 [+ 时间指纹]。

    time_sig=None 时不加时间后缀，兼容旧自选群缓存（默认窗口 + 自选群）；
    自定义时间窗时传入 time_sig，使不同时间范围的汇总互不覆盖。
    """
    key = f"feishu:summary:{day}:{_groups_sig(chat_ids)}"
    return f"{key}:{time_sig}" if time_sig else key


def _store_custom_summary(day: str, ws: datetime, we: datetime,
                          summary: str, total: int, chat_ids: list[str],
                          time_sig: Optional[str] = None) -> dict:
    """把自选群/自定义时间窗的汇总存进通用缓存，返回记录。"""
    rec = {
        "day": day, "window_start": ws.isoformat(), "window_end": we.isoformat(),
        "summary": summary, "msg_count": int(total),
        "generated_at": datetime.now().isoformat(), "custom": True,
    }
    try:
        db_cache.set(_custom_summary_key(day, chat_ids, time_sig), rec,
                     _CUSTOM_SUMMARY_TTL, category="feishu_summary")
    except Exception as exc:
        logger.debug(f"feishu: 存自选汇总失败: {exc}")
    return rec


def _get_custom_summary(day: str, chat_ids: list[str],
                        time_sig: Optional[str] = None) -> Optional[dict]:
    """取自选群/自定义时间窗的历史汇总（忽略 TTL，便于回看往日）。"""
    return db_cache.get_stale(_custom_summary_key(day, chat_ids, time_sig))


def _summary_window(now: Optional[datetime] = None) -> tuple[datetime, datetime, str]:
    """返回 (window_start, window_end, day)。

    window_start = 昨天 16:00；window_end = min(今天16:00, now) 取「到现在」(now)；
    day = window_end 所在日。created_at 存的是本地时间，故全用本地 naive datetime。
    """
    now = now or datetime.now()
    today_cut = now.replace(hour=_CUTOFF_HOUR, minute=0, second=0, microsecond=0)
    window_start = today_cut - timedelta(days=1)
    window_end = now            # 刷新即「昨天4点→现在」
    day = window_end.strftime("%Y-%m-%d")
    return window_start, window_end, day


def _parse_window(start: Optional[str], end: Optional[str]) -> tuple[Optional[datetime], Optional[datetime]]:
    """解析前端传入的自定义时间（ISO 字符串 -> 本地 naive datetime）。

    返回 (ws, we)；都为 None 表示用默认窗口。带合法性校验：
    - 格式须为 YYYY-MM-DDTHH:MM（datetime.fromisoformat 可解析）；
    - ws < we；
    - ws 不早于 60 天前（防全表扫描）；
    - we 晚于当前时刻则截到当前。
    created_at 存的是本地 naive，故统一转 naive。
    """
    if not start and not end:
        return None, None
    now = datetime.now()

    def _parse(s: Optional[str]) -> Optional[datetime]:
        if not s:
            return None
        try:
            dt = datetime.fromisoformat(s)
        except Exception:
            raise HTTPException(status_code=400,
                                detail=f"时间格式无效：{s}（需 YYYY-MM-DDTHH:MM）")
        if dt.tzinfo is not None:
            dt = dt.replace(tzinfo=None)
        return dt

    we = _parse(end) or now
    ws = _parse(start) or (we - timedelta(days=1))
    if ws >= we:
        raise HTTPException(status_code=400, detail="起始时间须早于结束时间")
    if ws < now - timedelta(days=60):
        raise HTTPException(status_code=400, detail="起始时间不能早于 60 天前")
    if we > now:
        we = now
    return ws, we


def _collect_window_messages(
    chat_ids: Optional[list[str]] = None,
    ws: Optional[datetime] = None,
    we: Optional[datetime] = None,
    exclude_chat_ids: Optional[list[str]] = None,
) -> tuple[list[dict], datetime, datetime, str, int]:
    """收集选定群在窗口内的消息（套用每群标记过滤 + 跨群去重）。

    返回 (per_group, ws, we, day, total)；per_group=[{name, messages:[...]}, ...]。
    - chat_ids 显式给出（用户自选）时只汇总这些群；
    - 否则用全局偏好里勾「汇总」的群（未选任何群时默认全部）。
    - exclude_chat_ids：无条件排除的群（如首富群在每日汇总里单独成章，不并入本段）。
    - ws/we 都为 None 时用默认窗口（昨天16:00->现在）；否则用传入窗口。
    """
    if ws is None or we is None:
        ws, we, day = _summary_window()
    else:
        day = we.strftime("%Y-%m-%d")
    ws_iso, we_iso = ws.isoformat(), we.isoformat()
    excl = {c for c in (exclude_chat_ids or []) if c}
    if chat_ids is not None:
        sel = {c for c in chat_ids if c}
        groups = [g for g in _resolve_groups() if g["chat_id"] in sel]
    else:
        groups = [g for g in _resolve_groups() if g["in_summary"]]
    if excl:
        groups = [g for g in groups if g["chat_id"] not in excl]
    per_group: list[dict] = []
    total = 0
    seen: set[str] = set()   # 跨群去重：同源转发只在第一个群计一次
    for g in groups:
        msgs = db_cache.feishu_window_messages(
            g["chat_id"], ws_iso, we_iso,
            content_prefixes=_markers_to_prefixes(g["markers"]),
        )
        uniq: list[dict] = []
        for m in msgs:
            key = _norm_content(m.get("content_text", ""))
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            uniq.append(m)
        total += len(uniq)
        per_group.append({"name": g["name"], "messages": uniq})
    return per_group, ws, we, day, total


def _build_summary_prompt(per_group: list[dict], ws: datetime, we: datetime) -> tuple[str, str]:
    """构造 (system, user) prompt。user 含各群消息文本（按上限截断）。"""
    system = (
        "你是资深A股投研助理。下面是若干个股票交流群在指定时间窗内的聊天记录"
        "（每条格式为「发言人：内容」）。请为每个群分别提炼当日要点，再给一段总览。\n"
        "要求：\n"
        "1. 按群分小节（## 群名），每节用要点列出：讨论的主要个股/板块、核心观点与逻辑、"
        "明确的操作建议（买/卖/止盈止损/仓位）、整体情绪（看多/看空/分歧）。\n"
        "2. 个股尽量带上代码或便于识别的名称；剔除寒暄、表情、广告、防失联等噪声。\n"
        "3. 若同一观点/标的在多个群重复出现，合并表述、不要重复罗列。\n"
        "4. 最后用「## 综述」给出各群共识、分歧点与值得关注的标的（3-6条）。\n"
        "5. 用简体中文、Markdown 输出，简洁克制，不编造记录里没有的信息。"
    )
    lines = [
        f"时间窗：{ws.strftime('%Y-%m-%d %H:%M')} → {we.strftime('%Y-%m-%d %H:%M')}\n",
    ]
    for grp in per_group:
        msgs = grp["messages"]
        if not msgs:
            continue   # 窗口内无更新内容的群不送进 prompt，避免 AI 凑出「本群无消息」
        lines.append(f"\n===== 群：{grp['name']} =====")
        if len(msgs) > _MAX_MSGS_PER_GROUP:
            msgs = msgs[-_MAX_MSGS_PER_GROUP:]
        buf, used = [], 0
        for m in msgs:
            t = (m.get("content_text") or "").strip()
            if not t or m.get("msg_type") == "system":
                continue
            # 图片/视频里扒出的文字一并送进 prompt，让汇总覆盖截图中的标的/点位
            ocr = (m.get("ocr_text") or "").strip()
            if ocr:
                t = f"{t}\n[图字: {ocr[:200]}]"
            clock = (m.get("created_at") or "")[11:16]
            line = f"[{clock}] {t}"
            if used + len(line) > _MAX_CHARS_PER_GROUP:
                lines.append("……（更多消息略）")
                break
            buf.append(line)
            used += len(line)
        lines.extend(buf if buf else ["（无有效文本消息）"])
    return system, "\n".join(lines)


async def _ai_complete_summary(system: str, user: str) -> str:
    """调 AI 生成飞书群汇总；输出被 max_tokens 截断时续写补尾。

    截断判定：缺「## 综述」**且** 输出长度接近 max_tokens 上限（> _SUMMARY_CONT_MIN_LEN）
    才续写——避免模型只是换了综述标题写法（如「## 总览」）而误触发一次全量大调用。
    续写只用 _SUMMARY_CONT_TOKENS 小 token 补尾，最多 1 轮（不再恶性循环）。
    """
    summary = await ai_client.chat(
        system=system, user=user, max_tokens=_SUMMARY_MAX_TOKENS,
        caller="feishu_summary", timeout=600,
        disable_reasoning=True,
    )
    # 缺综述但输出很短 -> 模型只是没按格式收尾，不属截断，不续写。
    if "## 综述" in summary or len(summary) < _SUMMARY_CONT_MIN_LEN:
        return summary
    logger.warning(
        f"feishu.summary: 输出疑被截断(缺 ## 综述, len={len(summary)})，续写补尾")
    try:
        cont = await ai_client.chat(
            system=("继续未完成的飞书群每日汇总。请直接从截断处续写，"
                    "补全剩余群的要点与最后的「## 综述」总览，不要重复已写内容。"),
            user=f"已生成内容（被截断）：\n\n{summary}\n\n请续写剩余部分，并以 ## 综述 收尾。",
            max_tokens=_SUMMARY_CONT_TOKENS,
            caller="feishu_summary_cont", timeout=300,
            disable_reasoning=True,
        )
    except Exception as exc:
        logger.warning(f"feishu.summary: 续写失败(返回已截断内容): {exc}")
        return summary
    if cont.strip():
        summary = summary.rstrip() + "\n\n" + cont.lstrip()
    return summary


def _empty_window_hint(chat_ids: Optional[list[str]],
                       ws: datetime, we: datetime,
                       exclude: Optional[list[str]] = None) -> str:
    """空窗时给出可操作诊断：纳入汇总的群都没消息、但窗口内别的群有消息时点名。

    典型场景：用户早前勾选过一批汇总群，之后新进的活跃群默认不在勾选里
    （sel 非空时新群不计入），窗口查询恒 0 条，占位文案又看不出原因。
    exclude：调用方主动排除的群（如首富群），不算「漏纳入」，不点名。
    返回空串 = 无提示（窗口内确实全网无消息，或本来就是「全部群」模式）。
    """
    counts = db_cache.feishu_window_chat_counts(ws.isoformat(), we.isoformat())
    if not counts:
        return ""
    excl = {c for c in (exclude or []) if c}
    if chat_ids is not None:
        included = {c for c in chat_ids if c} - excl
    else:
        included = set((_load_prefs().get("summary") or [])) - excl
    if not included:
        return ""   # 从未勾选 = 全部群模式，有消息本应全纳入，total=0 另有原因
    missed = {cid: n for cid, n in counts.items()
               if cid not in included and cid not in excl}
    if not missed:
        return ""
    name_of = {str(c.get("chat_id") or ""): str(c.get("name") or "")
               for c in db_cache.feishu_list_chats()}
    top = sorted(missed.items(), key=lambda kv: -kv[1])[:5]
    names = "、".join(f"{name_of.get(cid) or cid}({n}条)" for cid, n in top)
    more = f" 等{len(missed)}个群" if len(missed) > 5 else ""
    return (f"注意：勾选的汇总群窗口内均无消息，但{names}{more}有消息未纳入。"
            "可到管理后台「群标签」勾选这些群（或清空勾选=汇总全部群）。")


async def generate_summary(
    chat_ids: Optional[list[str]] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    precrawled: bool = False,
    exclude_chat_ids: Optional[list[str]] = None,
) -> dict:
    """生成汇总并返回记录。

    - 默认窗口（start/end/chat_ids 都 None）：落库到 feishu_daily_summary
      （全局当日存档，16:00 自动补也走这条，向后兼容）。
    - 自选群或自定义时间：结果按 day+群指纹[+时间指纹] 存进通用缓存，
      不动全局当日表。chat_ids 为 None 时代表「全部群」（用空列表作群指纹）。
    - precrawled=True 表示调用方生成前已跑过一轮「立即抓取」（如每日汇总），
      空窗占位文案据此调整（不再提示用户去手动抓取）。
    - exclude_chat_ids：无条件排除的群（每日汇总把首富群拆出去单独成章用）。
    """
    ws, we = _parse_window(start, end)
    custom = (chat_ids is not None) or (ws is not None)
    per_group, ws, we, day, total = _collect_window_messages(
        chat_ids, ws, we, exclude_chat_ids=exclude_chat_ids)
    sig_ids = chat_ids or []
    tsig = _time_sig(start or "", end or "") if (start or end) else None
    if total == 0:
        try:
            hint = _empty_window_hint(chat_ids, ws, we, exclude=exclude_chat_ids)
        except Exception as exc:
            logger.debug(f"feishu._empty_window_hint 失败: {exc}")
            hint = ""
        if hint:
            logger.info(f"feishu.generate_summary: 空窗诊断 -> {hint}")
        if precrawled:
            summary = ("## 综述\n\n所选群在该时间窗内没有可汇总的消息"
                       "（生成前已自动拉取一轮最新群消息）。"
                       f"{hint}"
                       "可调整要汇总的群或时间窗后再试。")
        else:
            summary = ("## 综述\n\n所选群在该时间窗内暂无可汇总的消息。"
                       "可先点「立即抓取」拉取最新群消息，或调整要汇总的群后再试。"
                       f"{hint}")
        if custom:
            return _store_custom_summary(day, ws, we, summary, 0, sig_ids, tsig)
        await _run(db_cache.feishu_summary_upsert, day, ws.isoformat(),
                   we.isoformat(), summary, 0)
        return dict(db_cache.feishu_summary_get(day) or {})

    system, user = _build_summary_prompt(per_group, ws, we)
    try:
        summary = await _ai_complete_summary(system, user)
    except Exception as exc:
        logger.warning(f"feishu.generate_summary: AI 失败: {exc}")
        raise HTTPException(status_code=502, detail=f"汇总生成失败：{exc}")

    logger.info(f"feishu.generate_summary: day={day} groups={len(per_group)} "
                f"msgs={total} custom={custom}")
    if custom:
        return _store_custom_summary(day, ws, we, summary.strip(), total, sig_ids, tsig)
    await _run(db_cache.feishu_summary_upsert, day, ws.isoformat(),
               we.isoformat(), summary.strip(), total)
    return dict(db_cache.feishu_summary_get(day) or {})


def _summary_task_key(chat_ids: list[str], start: Optional[str],
                        end: Optional[str]) -> str:
    """后台任务的去重/防重入键：群指纹 + 时间指纹。"""
    g = _groups_sig(chat_ids)
    t = _time_sig(start or "", end or "") if (start or end) else "default"
    return f"{g}:{t}"


async def _generate_and_store(chat_ids: Optional[list[str]],
                              start: Optional[str], end: Optional[str]) -> None:
    """后台生成汇总并落库/缓存；维护 _summary_status 供前端轮询。

    生成路径与 generate_summary 完全一致，仅外层包了防重入与状态上报。
    """
    key = _summary_task_key(chat_ids or [], start, end)
    _summary_running[key] = True
    _summary_status.update(running=True, key=key, error="")
    try:
        rec = await generate_summary(chat_ids, start, end)
        gen_at = rec.get("generated_at") or datetime.now().isoformat()
        _summary_status.update(
            running=False, generated_at=gen_at, day=rec.get("day", ""),
            msg_count=rec.get("msg_count", 0), error="",
        )
        _summary_last[key] = {"msg_count": rec.get("msg_count", 0),
                              "generated_at": gen_at, "ts": time.time()}
    except Exception as exc:
        logger.warning(f"feishu._generate_and_store 失败: {exc}")
        _summary_status.update(running=False, error=str(exc))
    finally:
        _summary_running[key] = False


async def _maybe_auto_summary() -> None:
    """16:00 后若当日汇总缺失则自动补一份（每日存一份）。"""
    now = datetime.now()
    if now.hour < _CUTOFF_HOUR:
        return
    day = now.strftime("%Y-%m-%d")
    if db_cache.feishu_summary_get(day):
        return
    if not any(_has_auth(a) for a in _load_apps()):
        return
    await generate_summary()


# ── Schemas ───────────────────────────────────────────────────────────────

class FeishuConfig(BaseModel):
    app_id: Optional[str] = None
    app_secret: Optional[str] = None
    redirect_uri: Optional[str] = None
    enabled: Optional[bool] = None
    auth_mode: Optional[str] = None   # "tenant"=应用身份自动授权 / "user"=OAuth用户授权


class GroupPrefs(BaseModel):
    order: Optional[list[str]] = None                 # 标签显示顺序（chat_id 列表）
    summary: Optional[list[str]] = None               # 计入每日汇总的群（chat_id 列表）
    markers: Optional[dict[str, list[str]]] = None    # {chat_id: [前缀, ...]}
    pinned: Optional[list[str]] = None                # 置顶为快捷标签的群（chat_id 有序列表，跨设备持久）


class AppCreate(BaseModel):
    name: Optional[str] = None
    app_id: str
    app_secret: Optional[str] = None
    redirect_uri: Optional[str] = None
    auth_mode: Optional[str] = None    # "tenant"/"user"，缺省按 token 状态自动判断
    enabled: Optional[bool] = None


class AppUpdate(BaseModel):
    name: Optional[str] = None
    app_id: Optional[str] = None
    app_secret: Optional[str] = None   # None/空串表示不修改
    redirect_uri: Optional[str] = None
    auth_mode: Optional[str] = None
    enabled: Optional[bool] = None


def _app_public(app: dict) -> dict:
    """对外视图：含状态字段，但 app_secret 仅返回是否已设置。"""
    return {
        "id": app["id"],
        "name": app.get("name", ""),
        "app_id": app.get("app_id", ""),
        "app_secret_set": bool(app.get("app_secret")),
        "redirect_uri": app.get("redirect_uri", _DEFAULT_REDIRECT),
        "auth_mode": _auth_mode(app),
        "enabled": app.get("enabled", True),
        "authed": _has_auth(app),
        "creds_set": _has_creds(app),
        "uat_expired": False if _is_tenant_mode(app) else _uat_expired(app),
        "user_name": app.get("user_name", ""),
        "open_id": app.get("open_id", ""),
    }


# ── 端点 ──────────────────────────────────────────────────────────────────

@router.get("/auth-url")
def get_auth_url(app_id: str = Query("", description="本地应用 id，缺省取第一个可用应用"),
                 _user: dict = Depends(get_current_user)):
    """返回飞书 OAuth 授权链接，前端跳转用。state 携带本地 app id 供回调路由。"""
    app = _get_app(app_id) if app_id else None
    if app is None:
        apps = _load_apps()
        app = apps[0] if apps else None
    if app is None or not _has_creds(app):
        raise HTTPException(status_code=400, detail="未配置飞书应用凭据，无法授权")
    url = _fs.build_auth_url(app["app_id"], app.get("redirect_uri") or _DEFAULT_REDIRECT,
                             state=app["id"])
    return {"url": url, "app_id": app["id"], "name": app.get("name", "")}


@router.get("/callback", include_in_schema=False)
async def oauth_callback(code: str = Query(...), state: str = Query("")):
    """飞书 OAuth 回调：按 state 路由到对应应用，换 user_access_token 后跳回首页。"""
    # state 为本地 app id；旧值 "feishu_oauth"/空 回退到第一个应用
    app = _get_app(state) if state else None
    if app is None:
        apps = _load_apps()
        app = apps[0] if apps else None
    if app is None or not _has_creds(app):
        logger.warning(f"feishu: OAuth 回调找不到匹配应用 (state={state})")
        return RedirectResponse(url="/?feishu_auth=error")
    try:
        data = await _run(_fs.exchange_code, app["app_id"], app["app_secret"], code)
        _save_token(app, data)
        logger.info(f"feishu({app.get('name')}): OAuth 授权成功，用户 {data.get('name')} ({data.get('open_id')})")
    except Exception as exc:
        logger.warning(f"feishu({app.get('name')}): OAuth 回调失败: {exc}")
        return RedirectResponse(url="/?feishu_auth=error")
    return RedirectResponse(url="/?feishu_auth=ok")


@router.get("/chats")
async def list_chats(_user: dict = Depends(get_current_user)):
    """返回已缓存的群列表（上次抓取时刷新）。"""
    chats = db_cache.feishu_list_chats()
    return {"chats": chats, "total": len(chats)}


@router.get("/groups")
def list_groups(_user: dict = Depends(get_current_user)):
    """全部群标签：按用户自定义顺序返回 {chat_id,name,markers,in_summary,pinned}。

    顶层 ``pinned`` 为置顶群 chat_id 有序列表（服务端持久，跨设备一致），供前端渲染
    快捷标签条顺序；为空表示未置顶任何群（前端回退显示全部群）。
    """
    groups = _resolve_groups()
    ids = {g["chat_id"] for g in groups}
    prefs = _load_prefs()
    pinned = [c for c in (prefs.get("pinned") or []) if c in ids]
    return {"groups": groups, "pinned": pinned}


@router.put("/groups/prefs")
def set_group_prefs(p: GroupPrefs, _user: dict = Depends(get_current_user)):
    """保存群标签偏好（顺序 / 汇总选择 / 每群前缀过滤 / 置顶标签），返回最新群列表。"""
    prefs = _load_prefs()
    # 防丢：设置面板只展示当前群列表里的群；列表之外的群（暂未抓到/抓取失败）其既有
    # 偏好一律保留，避免一次保存把不可见群的勾选/置顶/排序/标记冲掉（10-06 事故加固）。
    current_ids = {c.get("chat_id", "") for c in db_cache.feishu_list_chats()}
    if p.order is not None:
        new_order = [c for c in p.order if c]
        seen_o = set(new_order)
        new_order += [c for c in (prefs.get("order") or [])
                      if c and c not in current_ids and c not in seen_o]
        prefs["order"] = new_order
    if p.summary is not None:
        new_summary = [c for c in p.summary if c]
        seen_s = set(new_summary)
        new_summary += [c for c in (prefs.get("summary") or [])
                        if c and c not in current_ids and c not in seen_s]
        prefs["summary"] = new_summary
    if p.pinned is not None:
        # 去空、去重保序
        seen: set[str] = set()
        pinned: list[str] = []
        for c in p.pinned:
            c = (c or "").strip()
            if c and c not in seen:
                seen.add(c)
                pinned.append(c)
        pinned += [c for c in (prefs.get("pinned") or [])
                   if c and c not in current_ids and c not in seen]
        prefs["pinned"] = pinned
    if p.markers is not None:
        clean: dict[str, list[str]] = {}
        for cid, ms in p.markers.items():
            ms2 = [m.strip() for m in (ms or []) if m and m.strip()]
            if ms2:
                clean[cid] = ms2
        for cid, ms in (prefs.get("markers") or {}).items():
            if cid and cid not in current_ids and cid not in clean:
                clean[cid] = ms
        prefs["markers"] = clean
    _save_prefs(prefs)
    return {"groups": _resolve_groups(), "pinned": prefs.get("pinned") or []}


@router.get("/messages")
def list_messages(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    search: Optional[str] = Query(None),
    chat_id: Optional[str] = Query(None),
    start: Optional[str] = Query(None, description="ISO 起始时间，含（如 2026-07-06T00:00:00）"),
    end: Optional[str] = Query(None, description="ISO 结束时间，含（如 2026-07-06T23:59:59）"),
    has_image: Optional[bool] = Query(None, description="true 只看带图消息"),
    has_video: Optional[bool] = Query(None, description="true 只看含视频的消息"),
    dedup: bool = Query(False),
    _user: dict = Depends(get_current_user),
):
    # 带标记的群：自动只看「正文以『标记：』开头」的机器人转发（可多标记）。
    prefixes = _markers_to_prefixes(_markers_for_chat(chat_id)) if chat_id else []
    # 看「全部群」并去重时：先拉全量匹配去重、再按页切片，否则跨页会漏看/重复，
    # 且 total 用去重后条数、分页器才准（修「拉到最下翻不了页」）。
    if dedup and not chat_id:
        _DEDUP_CAP = 20000  # 封顶避免极端量；命中时仅翻阅最近这些条
        _all, _raw_total = db_cache.feishu_query(
            search=search, chat_id=chat_id, content_prefixes=prefixes,
            start_iso=start, end_iso=end, has_image=has_image, has_video=has_video,
            page=1, page_size=_DEDUP_CAP,
        )
        if _raw_total > _DEDUP_CAP:
            logger.warning(f"feishu dedup cap hit: raw={_raw_total} > cap={_DEDUP_CAP}")
        _deduped = _dedup_messages(_all)
        total = len(_deduped)
        _off = (page - 1) * page_size
        msgs = _deduped[_off:_off + page_size]
    else:
        msgs, total = db_cache.feishu_query(
            search=search, chat_id=chat_id, content_prefixes=prefixes,
            start_iso=start, end_iso=end, has_image=has_image, has_video=has_video,
            page=page, page_size=page_size,
        )
    return {
        "messages": msgs,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.post("/refresh")
async def refresh(_user: dict = Depends(get_current_user)):
    res = await crawl_once("manual")
    # 抓完顺手触发一轮 OCR（按应用路由 token，fire-and-forget），让用户尽快看到新图文字
    asyncio.create_task(_ocr_round_all())
    return res


@router.post("/ocr-backfill")
async def ocr_backfill(
    chat_id: str = Query("", description="只回填该群，空=全部群"),
    limit: int = Query(20, ge=1, le=100, description="本轮每个应用最多处理多少条"),
    _user: dict = Depends(get_current_user),
):
    """手动触发一轮图片/视频文字回填（补历史消息），按应用路由 token，返回各应用结果。"""
    apps = [a for a in _load_apps() if a.get("enabled", True) and _has_auth(a)]
    if not apps:
        raise HTTPException(status_code=400, detail="无已授权的飞书应用，无法 OCR")
    res = await _ocr_round_all(limit, (chat_id or None))
    agg = {"processed": 0, "frames": 0, "skipped": 0}
    for r in res:
        agg["processed"] += r.get("processed", 0)
        agg["frames"] += r.get("frames", 0)
        agg["skipped"] += r.get("skipped", 0)
    return {**agg, "apps": res}


@router.get("/diagnose")
async def diagnose(app_id: str = Query("", description="本地应用 id，缺省取第一个应用"),
                   _user: dict = Depends(get_current_user)):
    """主动测试某应用的飞书鉴权链路，逐步返回成败与原始错误，便于精确定位「未授权/抓不到」。

    步骤：凭据 → token → 群列表 → 抽样拉消息。任一步失败即短路返回，前端据此
    给出「配凭据 / 重新授权 / 把机器人拉进群 / 检查 redirect_uri」等明确指引。
    """
    app = _get_app(app_id) if app_id else None
    if app is None:
        apps = _load_apps()
        app = apps[0] if apps else None
    if app is None:
        return {"ok": False, "auth_mode": "", "creds_set": False,
                "redirect_uri": "", "app_id": "", "name": "",
                "steps": [{"step": "creds", "ok": False, "msg": "未配置任何飞书应用"}]}
    name = app.get("name", "")
    redirect_uri = app.get("redirect_uri", "")
    mode = _auth_mode(app)
    steps: list[dict] = []

    # 1. 应用凭据（一切 token 通路的前提）
    if not _has_creds(app):
        steps.append({"step": "creds", "ok": False,
                      "msg": "应用凭据(App ID / App Secret)未配置——这是「未授权」的首要原因"})
        return {"ok": False, "auth_mode": mode, "creds_set": False,
                "redirect_uri": redirect_uri, "app_id": app["id"], "name": name, "steps": steps}
    steps.append({"step": "creds", "ok": True, "msg": "应用凭据已配置"})

    # 2. 取 token（tenant 模式换 TAT；user 模式取/续 UAT）
    try:
        token = await _ensure_token(app)
        steps.append({"step": "token", "ok": True,
                      "msg": f"{mode} 模式 token 获取成功"})
    except HTTPException as exc:
        steps.append({"step": "token", "ok": False, "msg": f"取 token 失败：{exc.detail}"})
        return {"ok": False, "auth_mode": mode, "creds_set": True,
                "redirect_uri": redirect_uri, "app_id": app["id"], "name": name, "steps": steps}
    except Exception as exc:
        steps.append({"step": "token", "ok": False, "msg": f"取 token 失败：{exc}"})
        return {"ok": False, "auth_mode": mode, "creds_set": True,
                "redirect_uri": redirect_uri, "app_id": app["id"], "name": name, "steps": steps}

    # 3. 群列表（tenant 模式只能看到机器人所在的群；user 模式看到用户全部群）
    try:
        chats = await _run(_fs.list_chats, token)
        if not chats:
            steps.append({"step": "chats", "ok": False,
                          "msg": ("应用身份模式下机器人不在任何群里——请把机器人拉进目标群；"
                                  if _is_tenant_mode(app) else "授权账号不在任何群里")})
        else:
            steps.append({"step": "chats", "ok": True,
                          "msg": f"可见 {len(chats)} 个群", "count": len(chats)})
    except _fs.FeishuAuthError as exc:
        steps.append({"step": "chats", "ok": False, "msg": f"鉴权失败：{exc}"})
        return {"ok": False, "auth_mode": mode, "creds_set": True,
                "redirect_uri": redirect_uri, "app_id": app["id"], "name": name, "steps": steps}
    except Exception as exc:
        steps.append({"step": "chats", "ok": False, "msg": f"拉群列表失败：{exc}"})
        return {"ok": False, "auth_mode": mode, "creds_set": True,
                "redirect_uri": redirect_uri, "app_id": app["id"], "name": name, "steps": steps}

    # 4. 抽样拉第一个群的消息，验证读消息权限
    if chats:
        try:
            msgs = await _run(_fs.fetch_messages, token, chats[0]["chat_id"], None, None, 5)
            steps.append({"step": "messages", "ok": True,
                          "msg": f"抽样拉取 {len(msgs)} 条消息成功", "count": len(msgs)})
        except _fs.FeishuAuthError as exc:
            steps.append({"step": "messages", "ok": False, "msg": f"读消息鉴权失败：{exc}"})
        except Exception as exc:
            steps.append({"step": "messages", "ok": False, "msg": f"读消息失败：{exc}"})

    ok = all(s.get("ok") for s in steps)
    return {"ok": ok, "auth_mode": mode, "creds_set": True,
            "redirect_uri": redirect_uri, "app_id": app["id"], "name": name, "steps": steps}


# ── 四群每日汇总端点 ───────────────────────────────────────────────────────

@router.get("/summary")
def get_summary(
    date: Optional[str] = Query(None),
    groups: Optional[str] = Query(None, description="逗号分隔 chat_id，传则取该自选群组合的汇总"),
    start: Optional[str] = Query(None, description="自定义起始时间 YYYY-MM-DDTHH:MM"),
    end: Optional[str] = Query(None, description="自定义结束时间，缺省=当前时刻"),
    _user: dict = Depends(get_current_user),
):
    """返回汇总。

    - 传 start/end：取该自定义时间窗的汇总缓存（自选群或全部群）；
    - 传 groups（无 start/end）：取该自选群组合的按日汇总缓存；
    - 都不传：取全局当日汇总（按 date，默认今天）。
    无则返回空 summary。
    """
    chat_ids = _parse_groups(groups)
    if start or end:
        ws, we = _parse_window(start, end)
        day = we.strftime("%Y-%m-%d")
        tsig = _time_sig(start or "", end or "")
        rec = _get_custom_summary(day, chat_ids or [], tsig)
        return rec or {"day": day, "summary": "", "msg_count": 0, "window_start": "",
                       "window_end": "", "generated_at": "", "custom": True}
    day = (date or datetime.now().strftime("%Y-%m-%d")).strip()
    if chat_ids is not None:
        rec = _get_custom_summary(day, chat_ids)
        return rec or {"day": day, "summary": "", "msg_count": 0, "window_start": "",
                       "window_end": "", "generated_at": "", "custom": True}
    rec = db_cache.feishu_summary_get(day)
    return rec or {"day": day, "summary": "", "msg_count": 0,
                   "window_start": "", "window_end": "", "generated_at": ""}


@router.get("/summary/list")
def list_summaries(_user: dict = Depends(get_current_user)):
    """汇总历史日期列表（新到旧）。"""
    return {"items": db_cache.feishu_summary_list()}


@router.post("/summary/refresh")
async def refresh_summary(
    background_tasks: BackgroundTasks,
    groups: Optional[str] = Query(None, description="逗号分隔 chat_id，传则只汇总这些自选群"),
    start: Optional[str] = Query(None, description="自定义起始时间 YYYY-MM-DDTHH:MM"),
    end: Optional[str] = Query(None, description="自定义结束时间，缺省=当前时刻"),
    _user: dict = Depends(get_current_user),
):
    """提交后台生成汇总（昨天16:00->现在）。立即返回，前端轮询 /summary/refresh/status。

    传 groups 时只汇总用户自选的群（结果按群组合单独缓存，不影响全局当日汇总）。
    抓取新鲜度由后台 30 分钟 crawl_loop 保证，此处不再同步抓取，避免双重等待。
    """
    chat_ids = _parse_groups(groups)
    key = _summary_task_key(chat_ids or [], start, end)
    if _summary_running.get(key):
        return {"status": "already_running", "message": "汇总正在生成中", "key": key}
    last = _summary_last.get(key)
    if last and (time.time() - last.get("ts", 0)) < _SUMMARY_COOLDOWN:
        return {"status": "fresh", "message": "汇总刚生成过，请稍后再刷新",
                "generated_at": last.get("generated_at"), "key": key}
    background_tasks.add_task(_generate_and_store, chat_ids, start, end)
    return {"status": "started", "message": "汇总已在后台生成，稍后自动刷新", "key": key}


@router.get("/summary/refresh/status")
def summary_refresh_status(
    key: Optional[str] = Query(None, description="refresh 返回的 key，传则只看该组合"),
    _user: dict = Depends(get_current_user),
):
    """前端轮询后台汇总生成进度。running=False 即可拉 /summary 取结果。"""
    out = dict(_summary_status)
    if key:
        out["running"] = _summary_running.get(key, False)
    return out


@router.get("/status")
def status(_user: dict = Depends(get_current_user)):
    apps = _load_apps()
    pub = [_app_public(a) for a in apps]
    enabled_any = any(a.get("enabled", True) for a in apps)
    authed_any = any(a.get("enabled", True) and _has_auth(a) for a in apps)
    primary = pub[0] if pub else {}
    return {
        "count": db_cache.feishu_message_count(),
        "last_fetch": db_cache.feishu_latest_fetch(),
        "ocr_pending": db_cache.feishu_ocr_pending_count(),
        "enabled": enabled_any,
        "authed": authed_any,
        "needs_config": (not apps) or (not any(_has_creds(a) for a in apps)),
        "apps": pub,
        "last_run": _last_status,
        "interval_seconds": _CRAWL_INTERVAL,
        # 兼容旧前端（FeishuView）顶层字段，取第一个应用作主应用视图
        "auth_mode": primary.get("auth_mode", ""),
        "uat_expired": primary.get("uat_expired", True),
        "user_name": primary.get("user_name", ""),
        "open_id": primary.get("open_id", ""),
        "creds_set": primary.get("creds_set", False),
        "redirect_uri": primary.get("redirect_uri", ""),
    }


@router.get("/config", deprecated=True)
def get_config(_user: dict = Depends(get_current_user)):
    """[已废弃] 返回第一个应用的配置视图，兼容旧前端。新前端请用 GET /apps。"""
    apps = _load_apps()
    app = apps[0] if apps else {}
    return {
        "app_id": app.get("app_id", ""),
        "app_secret_set": bool(app.get("app_secret")),
        "creds_set": _has_creds(app),
        "redirect_uri": app.get("redirect_uri", ""),
        "enabled": app.get("enabled", True),
        "auth_mode": _auth_mode(app),
        "authed": _has_auth(app),
        "uat_expired": False if _is_tenant_mode(app) else _uat_expired(app),
        "user_name": app.get("user_name", ""),
    }


@router.put("/config", deprecated=True)
def set_config(cfg: FeishuConfig, _user: dict = Depends(get_current_user)):
    """[已废弃] 更新第一个应用配置，兼容旧前端。新前端请用 PUT /apps/{id}。"""
    apps = _load_apps()
    if not apps:
        raise HTTPException(status_code=404, detail="未配置飞书应用，请用 /apps 新建")
    app = apps[0]
    if cfg.app_id is not None:
        app["app_id"] = cfg.app_id.strip()
    if cfg.app_secret is not None and cfg.app_secret.strip():
        app["app_secret"] = cfg.app_secret.strip()
    if cfg.redirect_uri is not None:
        app["redirect_uri"] = cfg.redirect_uri.strip()
    if cfg.enabled is not None:
        app["enabled"] = cfg.enabled
    if cfg.auth_mode is not None:
        mode = cfg.auth_mode.strip().lower()
        app["auth_mode"] = "user" if mode == "user" else "tenant"
    _persist_app(app)
    return get_config(_user)


# ── 多应用管理 ─────────────────────────────────────────────────────────────

@router.get("/apps")
def list_apps(_user: dict = Depends(get_current_user)):
    """全部飞书应用（不含 secret 明文）。"""
    return {"apps": [_app_public(a) for a in _load_apps()]}


@router.post("/apps")
def create_app(p: AppCreate, _user: dict = Depends(get_current_user)):
    """新建一个飞书应用。"""
    apps = _load_apps()
    app = {
        "id": _new_app_id(),
        "name": (p.name or "").strip() or p.app_id or "飞书应用",
        "app_id": p.app_id.strip(),
        "app_secret": (p.app_secret or "").strip(),
        "redirect_uri": (p.redirect_uri or "").strip() or _DEFAULT_REDIRECT,
        "auth_mode": (p.auth_mode or "").strip().lower(),
        "enabled": True if p.enabled is None else p.enabled,
        "uat": "", "rt": "", "uat_expire_at": "", "open_id": "", "user_name": "",
    }
    apps.append(app)
    _save_apps(apps)
    return _app_public(app)


@router.put("/apps/{app_id}")
def update_app(app_id: str, p: AppUpdate, _user: dict = Depends(get_current_user)):
    """更新应用配置（app_secret 留空表示不改）。"""
    app = _get_app(app_id)
    if app is None:
        raise HTTPException(status_code=404, detail="应用不存在")
    if p.name is not None:
        app["name"] = p.name.strip() or app.get("name", "")
    if p.app_id is not None:
        app["app_id"] = p.app_id.strip()
    if p.app_secret is not None and p.app_secret.strip():
        app["app_secret"] = p.app_secret.strip()
    if p.redirect_uri is not None:
        app["redirect_uri"] = p.redirect_uri.strip() or _DEFAULT_REDIRECT
    if p.auth_mode is not None:
        mode = p.auth_mode.strip().lower()
        app["auth_mode"] = "user" if mode == "user" else "tenant"
    if p.enabled is not None:
        app["enabled"] = p.enabled
    _persist_app(app)
    return _app_public(app)


@router.delete("/apps/{app_id}")
def delete_app(app_id: str, _user: dict = Depends(get_current_user)):
    """删除一个飞书应用（不删已抓取的消息）。"""
    apps = _load_apps()
    new_apps = [a for a in apps if a["id"] != app_id]
    if len(new_apps) == len(apps):
        raise HTTPException(status_code=404, detail="应用不存在")
    _save_apps(new_apps)
    return {"ok": True, "id": app_id}


@router.post("/apps/{app_id}/crawl")
async def crawl_app(app_id: str, _user: dict = Depends(get_current_user)):
    """立即抓取单个应用。"""
    app = _get_app(app_id)
    if app is None:
        raise HTTPException(status_code=404, detail="应用不存在")
    return await _crawl_one_app(app)
