"""「公众号」新增内容 → 飞书目标群自动转发（push）。

Henry 纷传新帖 + 飞书来源群（震哥62 / A姆爷 / 🍊不糊涂 / 六野会…）的新增
消息，及时推送到指定飞书目标群，消息标注来源（彩色 emoji +【群名】，post
富文本标题）；说话人以「名字：」进正文首行（六野会等【名字】行 + 震哥62
裸名字行）；正文与图片合并为一条 post（img 独占段落，超长正文拆多条续条）。
**邻近去重**：转投 bot 常把同一条上游消息秒级连投多遍（不同 message_id、
内容一字不差），推送前查已推同款（``feishu_msg_has_pushed_twin``），命中即
跳过并标记，防目标群收到成对转发。

- 「Henry」(/fenchuan)：纷传圈子快照 ``fenchuan:cache``（快照超 90 秒未更新
  时本循环主动触发 ``fenchuan.crawl_once`` 加速），标注 🟣【Henry】。
- QQ 来源群（2026-09-24 六野会回归 QQ 恢复）：``qq_group_messages`` 表按
  ``qq:groups`` 过滤（NapCat webhook 入库，详见 :mod:`qq_group`），标注 🔴；
  含图消息等 OCR+LLM 整理终态再推（本地截图直传，不走飞书爬取链）。
- 飞书来源群：``feishu_messages`` 表按 chat_id 过滤。飞书侧无 webhook，靠
  快路径保证及时性——每轮先定向增量抓取（``feishu.crawl_chats_once``）+
  定向 OCR 回填（``feishu.ocr_chats_once``）再捞可推消息，同轮即推，新消息
  端到端 ~1 分钟。含媒体须等 OCR 回填完才推；图片经「来源应用 token 下载 →
  降采样 → 发送应用上传 image_key」转投；视频不发本体只发 OCR 文字。
- 第二目标群（2026-11-10 新增）：``push:extra_sources`` 来源子集 →
  ``push:extra_target``（首富欣哥群只收 震哥62/A姆爷/🍊不糊涂/六边形分享
  四群）。主通道全量不变；第二通道独立水位列 ``pushed_extra``（存量标已推
  =不推历史）、独立邻近去重/重试/放弃，一侧故障不阻塞另一侧。

发送走飞书机器人（``POST /im/v1/messages``，tenant_access_token；权限
``im:message:send_as_bot`` + ``im:resource``）：发送应用取 ``push:send_app``
（空=第一个 enabled 且凭据齐全的应用），机器人须已被拉进目标群（否则
230002）。读取 token 与发送 token 完全独立——一个应用可同时承担「用户
OAuth 读」+「机器人发」。

水位与去重：Henry 帖用 ``push:fenchuan_max_id``（首启初始化为快照当前最大
id，不推历史）；飞书消息用 ``pushed`` 列（claim → 推 → mark，重试上限 3 次
后放弃）。**目标群永不作为来源群**（配置清洗 + 加载兜底双层过滤）——防机器
人自己发的推送被爬回来再转发的死循环。

端点::

    GET  /api/push/status   状态（开关/目标群/来源群/水位/统计/最近转发）
    PUT  /api/push/config   更新配置（admin；即时生效）
    POST /api/push/test     发测试消息到目标群（admin）

后台循环 ``push_loop``（60s 一轮）由 app.py 在 leader worker 上启动
（``QF_NO_PUSH=1`` 关）。历史：本模块由 qq_push.py 演化而来（2026-09-20
六野会迁飞书、目标群换飞书机器人、QQ/NapCat 链路整体退役）；2026-09-23
六野会改回 QQ 群（旧 QQ 群解散、外部转投断流），**镜像守望**自动识别并
接入新镜像飞书群（见 ``_watch_mirror_group``），系统消息不入推。
"""

from __future__ import annotations

import asyncio
import functools
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Optional

import requests
from fastapi import APIRouter, Depends, HTTPException
from loguru import logger
from pydantic import BaseModel

from quantforge.api.routes import fenchuan, feishu
from quantforge.api.routes.auth import get_admin_user, get_current_user
from quantforge.data.feed import feishu as _fs
from quantforge.data.storage import db_cache

router = APIRouter(prefix="/push", tags=["push"])

# ── 配置键（app_config）────────────────────────────────────────────────────
_CFG_ENABLED = "push:enabled"            # "1"/"0" 总开关
_CFG_TARGET = "push:target_chat"         # 目标飞书群 chat_id（oc_ 开头）
_CFG_TARGET_SUMMARY = "push:target_chat_summary"  # 总结群 chat_id（每日汇总/AI当日信号；空=跟随主目标群）
_CFG_EXTRA_TARGET = "push:extra_target"  # 第二目标群 chat_id（如「首富欣哥」；空=第二通道关）
_CFG_EXTRA_SOURCES = "push:extra_sources"  # 第二通道来源群 JSON [{chat_id,name,emoji}]（空=关）
_CFG_EXTRA_SUMMARY_MIRROR = "push:extra_summary_mirror"  # "1"=汇总/AI信号(summary=True)同步镜像推第二目标群
_CFG_SEND_APP = "push:send_app"          # 发送应用本地 id（空=自动选第一个）
_CFG_SOURCE_CHATS = "push:source_chats"  # 飞书来源群 JSON [{chat_id,name,emoji}]
_CFG_FC_MAX = "push:fenchuan_max_id"     # Henry 帖水位（tz_id 数字）
_CFG_LOG = "push:log"                    # 最近 50 条转发记录 JSON
_CFG_COUNT_HENRY = "push:count_henry"    # 累计转发 Henry 帖数
_CFG_COUNT_FS = "push:count_feishu"      # 累计转发飞书消息数
_CFG_COUNT_QQ = "push:count_qq"          # 累计转发 QQ 群消息数
_CFG_COUNT_EXTRA = "push:count_extra"    # 累计第二通道转发数（首富欣哥等）
_CFG_WATCH = "push:mirror_watch"         # 镜像守望 JSON {speakers,name,emoji,until}
_CFG_FILTER_SUFFIXES = "push:filter_suffixes"  # 兜底转发后缀 JSON（缺省关；"0"=关）

# 兜底转发（可选）：来源群之外的飞书群，正文/OCR 以配置后缀结尾的消息也转发
# 到目标群。默认关——按内容过滤范围大易误转（2026-11-09 实测误转已回退），
# 需要时显式配 push:filter_suffixes=["分享",…] 开启，置 "0" 关闭。
_DEFAULT_FILTER_SUFFIXES: list[str] = []

# QQ 来源配置复用 qq_group 的键（qq:enabled/qq:groups/qq:seen_groups）——单一
# 事实源，管理页改一处两边生效。
_QQ_CFG_ENABLED = "qq:enabled"
_QQ_CFG_GROUPS = "qq:groups"
_QQ_CFG_SEEN = "qq:seen_groups"

# 旧 qq_push:* 键一次性迁移（新键非空则跳过，拷贝后清空旧键防重复）。
# fenchuan 水位必须迁移保连续——首启 watermark=0 虽只初始化不推历史，但会
# 引入部署窗口内「已推过但 id ≤ 新初始化水位」的边界歧义。
_LEGACY_MAP = {
    "qq_push:enabled": _CFG_ENABLED,
    "qq_push:feishu_chats": _CFG_SOURCE_CHATS,
    "qq_push:fenchuan_max_id": _CFG_FC_MAX,
    "qq_push:count_henry": _CFG_COUNT_HENRY,
    "qq_push:count_feishu": _CFG_COUNT_FS,
    "qq_push:log": _CFG_LOG,
}

_PUSH_INTERVAL = 60        # 一轮间隔（秒）
_FS_CLAIM = 5              # 单轮捞取飞书消息数（含图下载+上传较重，小批走）
_FS_OCR_FAST = 6           # 快路径单群单轮 OCR 上限（新消息同轮回填完即推）
_QQ_CLAIM = 5              # 单轮捞取 QQ 群消息数（含图读盘+上传，小批走）
_MAX_ATTEMPTS = 3          # 单条重试上限（内存计；耗尽放弃防死循环阻塞）
_STALE_REFRESH = 90        # fenchuan 快照超 90 秒未更新则主动触发抓取（新帖 ~1 分钟级）
_TEXT_SEG = 4000           # 单条 post 正文上限（字符）——30KB content 限制下留足余量
_MAX_IMGS_PER_MSG = 10     # 单条消息图片数上限（image_key 仅 ~40B，防病态消息）
_COLLAPSE_CHARS = 120      # 卡片正文超此长度折叠进「展开查看全文」面板（点开再看）
_COLLAPSE_LINES = 6        # 或超此行数折叠（短行多的消息展开也占一屏）
_IMG_MAX_EDGE = 1400       # 转发图最长边像素上限（降采样）
_IMG_RAW_LIMIT = 512 * 1024  # 超过此字节数才做降采样+JPEG 重压，小图原样保留
_LOG_KEEP = 50             # 转发日志保留条数

_TAG_HENRY = "Henry"
_EMOJI_HENRY = "🟣"        # Henry → 紫

# 飞书默认转发来源（用户点名的三个人；「振哥62」实际群名「震哥62」）。六野会
# 迁飞书后经管理页勾选加入（读号 OAuth 后从群列表按名定位 chat_id）。
_DEFAULT_SRC_CHATS = [
    {"chat_id": "oc_4ae59d97b4847b60cf1c7f3a23a95c8d", "name": "震哥62", "emoji": "🟠"},
    {"chat_id": "oc_7f1c9b7bd45791a08e15eba6b23b807b", "name": "A姆爷", "emoji": "🔵"},
    {"chat_id": "oc_2e427263ee028301aa0063f4ecf069e8", "name": "🍊不糊涂", "emoji": "🟡"},
]
# 旧配置 JSON 不带 emoji 时按群名回退的默认色。
_DEFAULT_CHAT_EMOJI = {"震哥62": "🟠", "A姆爷": "🔵", "🍊不糊涂": "🟡"}
# QQ 来源群标注色（六野会沿用其镜像群时代的 🔴）。
_QQ_EMOJI = "🔴"
_QQ_DEFAULT_NAME = "QQ群"                # seen 注册表里还没名字时的兜底
_QQ_IMG_DIR = Path("data/qq_images")     # qq_group.ocr_loop 落盘的截图目录
# 当前生效的来源群（每轮 round 开始时刷新；_chat_name_of 读，避免每条消息查配置）。
_SRC_CHAT_NAMES = [dict(c) for c in _DEFAULT_SRC_CHATS]
# 第二通道来源群（extra round 刷新；群名/emoji 兜底查询用，同 _SRC_CHAT_NAMES）。
_EXTRA_CHAT_NAMES: list[dict] = []

# Henry 帖图直链下载（自 qq_group 迁入）：魔数校验防把错误页当图片。
_UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}
_IMG_MAX_BYTES = 20 * 1024 * 1024

# 专属线程池：飞书发送/图片下载上传挡在事件循环外（仿 feishu 路由）。
_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="qfpush")
_round_running = False                      # 防重入（轮内超间隔时跳过下一轮）
_push_attempts: dict[str, int] = {}         # key -> 已失败次数（进程内存）
_warned: dict[str, bool] = {}               # 门禁一次性告警（配置修复后复位）


async def _run(fn, *args, **kwargs):
    return await asyncio.get_event_loop().run_in_executor(
        _EXECUTOR, functools.partial(fn, *args, **kwargs))


# ── 配置读写（同步小函数，跑线程池；db_cache 调用绝不上事件循环）─────────────

def _migrate_legacy_cfg() -> None:
    """qq_push:* 旧键 → push:* 新键（新键非空跳过；拷贝后清空旧键）。幂等。"""
    for old, new in _LEGACY_MAP.items():
        oval = str(db_cache.app_config_get(old, "") or "").strip()
        if not oval:
            continue
        if not str(db_cache.app_config_get(new, "") or "").strip():
            db_cache.app_config_set(new, str(db_cache.app_config_get(old)))
        db_cache.app_config_set(old, "")
        logger.info(f"push: 旧配置 {old} 已迁移到 {new}")


def _is_enabled() -> bool:
    return (db_cache.app_config_get(_CFG_ENABLED, "1") or "1") == "1"


def _get_target_chat() -> str:
    return str(db_cache.app_config_get(_CFG_TARGET, "") or "").strip()


def _get_summary_target_chat() -> str:
    """总结/AI信号推送的目标群：``push:target_chat_summary`` 未配置时回落主目标群。"""
    return (str(db_cache.app_config_get(_CFG_TARGET_SUMMARY, "") or "").strip()
            or _get_target_chat())


def _get_extra_target_chat() -> str:
    """第二转发通道目标群（``push:extra_target``；空/未配置=通道关）。"""
    return str(db_cache.app_config_get(_CFG_EXTRA_TARGET, "") or "").strip()


def _extra_summary_mirror_on() -> bool:
    """汇总/AI信号是否镜像推第二目标群（``push:extra_summary_mirror`` == "1"）。"""
    return (str(db_cache.app_config_get(_CFG_EXTRA_SUMMARY_MIRROR, "") or "")
            .strip() == "1")


def _load_extra_source_chats() -> list[dict]:
    """第二通道来源群配置（``push:extra_sources``；空/坏 JSON=通道关）。

    【防回环】主目标群与第二目标群都剔除——两边的群都可能是全量爬虫入库的，
    任何目标群一律不得作为来源群（与 _load_source_chats 同规）。
    """
    raw = str(db_cache.app_config_get(_CFG_EXTRA_SOURCES, "") or "").strip()
    chats: list[dict] = []
    if raw:
        try:
            obj = json.loads(raw)
            if isinstance(obj, list):
                chats = [{"chat_id": str(c.get("chat_id") or ""),
                          "name": str(c.get("name") or ""),
                          "emoji": str(c.get("emoji") or "")}
                         for c in obj if isinstance(c, dict)]
                chats = [c for c in chats if c["chat_id"]]
        except Exception:
            chats = []
    if not chats:
        return []
    for tgt in (_get_extra_target_chat(), _get_target_chat()):
        chats = _clean_source_chats(chats, tgt)
    return chats


def _chat_name_of_id(chat_id: str) -> str:
    """chat_id → 群名（feishu_chats 缓存查不到返回空串）。"""
    if not chat_id:
        return ""
    for c in db_cache.feishu_list_chats():
        if str(c.get("chat_id") or "") == chat_id:
            return c.get("name") or ""
    return ""


def _get_send_app() -> Optional[dict]:
    """发送应用：push:send_app 命中优先；否则第一个 enabled 且凭据齐全的应用。

    发送用 tenant token（只依赖 app_id/secret），与该应用的读取授权模式无关
    ——user OAuth 的应用照样能当机器人发。
    """
    want = str(db_cache.app_config_get(_CFG_SEND_APP, "") or "").strip()
    apps = [a for a in feishu._load_apps()
            if a.get("enabled", True) and feishu._has_creds(a)]
    for a in apps:
        if a["id"] == want:
            return a
    return apps[0] if apps else None


def _get_fc_max() -> int:
    raw = str(db_cache.app_config_get(_CFG_FC_MAX, "") or "").strip()
    try:
        return int(raw) if raw else 0
    except ValueError:
        return 0


def _set_fc_max(v: int) -> None:
    db_cache.app_config_set(_CFG_FC_MAX, str(int(v)))


def _bump_count(key: str) -> None:
    raw = str(db_cache.app_config_get(key, "0") or "0")
    try:
        v = int(raw) + 1
    except ValueError:
        v = 1
    db_cache.app_config_set(key, str(v))


def _load_log() -> list[dict]:
    raw = db_cache.app_config_get(_CFG_LOG, "") or ""
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, list) else []
    except Exception:
        return []


def _append_log(source: str, summary: str, ok: bool, ch: str = "") -> None:
    """滚动记录最近 _LOG_KEEP 条转发（状态页展示）。``ch``=通道标记（extra=第二通道）。"""
    logs = _load_log()
    entry = {"ts": int(time.time()), "source": source,
             "summary": (summary or "")[:80], "ok": bool(ok)}
    if ch:
        entry["ch"] = ch
    logs.insert(0, entry)
    db_cache.app_config_set(_CFG_LOG, json.dumps(logs[:_LOG_KEEP], ensure_ascii=False))


def _parse_json_list(raw) -> list:
    if isinstance(raw, list):
        return raw
    try:
        obj = json.loads(str(raw or "[]"))
        return obj if isinstance(obj, list) else []
    except Exception:
        return []


def _idnum(p: dict) -> int:
    try:
        return int(str(p.get("id") or "0"))
    except (TypeError, ValueError):
        return 0


def _clean_source_chats(chats, target: str) -> list[dict]:
    """来源群配置清洗：去空/去重/剔除目标群（防回环第 1 层）。纯函数。"""
    out: list[dict] = []
    seen: set[str] = set()
    tgt = str(target or "").strip()
    for c in chats or []:
        if not isinstance(c, dict):
            continue
        cid = str(c.get("chat_id") or "").strip()
        if not cid or cid in seen or cid == tgt:
            continue
        seen.add(cid)
        out.append({"chat_id": cid,
                    "name": str(c.get("name") or "").strip(),
                    "emoji": str(c.get("emoji") or "").strip()})
    return out


def _load_source_chats() -> list[dict]:
    """来源群配置 [{chat_id, name, emoji}]；空/坏 JSON 回退默认三人。

    【防回环第 2 层】无论配置怎么写，目标群一律剔除（claim 只捞来源群是
    第 3 层——目标群消息即使被全量爬虫存进表也永远不会被捞起）。
    """
    raw = str(db_cache.app_config_get(_CFG_SOURCE_CHATS, "") or "").strip()
    chats: list[dict] = []
    if raw:
        try:
            obj = json.loads(raw)
            if isinstance(obj, list) and obj:
                chats = [{"chat_id": str(c.get("chat_id") or ""),
                          "name": str(c.get("name") or ""),
                          "emoji": str(c.get("emoji") or "")}
                         for c in obj if isinstance(c, dict)]
                chats = [c for c in chats if c["chat_id"]]
        except Exception:
            chats = []
    if not chats:
        chats = [dict(c) for c in _DEFAULT_SRC_CHATS]
    return _clean_source_chats(chats, _get_target_chat())


def _load_filter_suffixes() -> list[str]:
    """兜底转发后缀：缺省（键不存在）=关；JSON 数组=自定义后缀开启；"0"/"off"=关。"""
    raw = str(db_cache.app_config_get(_CFG_FILTER_SUFFIXES, "") or "").strip()
    if raw in ("0", "false", "off"):
        return []
    if raw:
        try:
            obj = json.loads(raw)
        except Exception:
            return list(_DEFAULT_FILTER_SUFFIXES)
        if isinstance(obj, list):
            return [str(s).strip() for s in obj if str(s).strip()]
    return list(_DEFAULT_FILTER_SUFFIXES)


# ── QQ 群来源（NapCat webhook 入库 → 此处转发；2026-09-24 六野会回归 QQ 恢复）──

def _qq_enabled() -> bool:
    """QQ 来源开关 = qq:enabled（与 qq_group 共用；关接入同时关转发）。"""
    return (db_cache.app_config_get(_QQ_CFG_ENABLED, "1") or "1") == "1"


def _qq_groups() -> list[int]:
    raw = str(db_cache.app_config_get(_QQ_CFG_GROUPS, "") or "").strip()
    try:
        obj = json.loads(raw) if raw else []
    except Exception:
        return []
    out: list[int] = []
    for g in obj if isinstance(obj, list) else []:
        try:
            v = int(g)
        except (TypeError, ValueError):
            continue
        if v > 0 and v not in out:
            out.append(v)
    return out


def _qq_seen_groups() -> dict:
    raw = str(db_cache.app_config_get(_QQ_CFG_SEEN, "") or "").strip()
    try:
        d = json.loads(raw) if raw else {}
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _read_qq_image(fname: str) -> bytes:
    """读 qq_group.ocr_loop 落盘的本地截图（文件名白名单防穿越）。"""
    if not fname or not re.match(r"^[A-Za-z0-9_.\-]{1,120}$", fname) or ".." in fname:
        return b""
    try:
        p = _QQ_IMG_DIR / fname
        if p.is_file() and p.resolve().parent == _QQ_IMG_DIR.resolve():
            return p.read_bytes()
    except Exception:
        pass
    return b""


def _build_qq_text(row: dict, name: str) -> str:
    """一条 QQ 群消息 → 待发正文（🔴【群名】+时间；说话人以「名字：」进正文首行）。

    截图消息的正文常为空——OCR/LLM 整理文字（ocr_texts，refine 后为去水印
    对话实录）拼在后面；纯文字消息就是「名字：正文」。
    """
    ts = int(row.get("ts") or 0)
    when = time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else ""
    head = f"{_QQ_EMOJI}【{name or _QQ_DEFAULT_NAME}】{when}".rstrip()
    sender = str(row.get("sender") or "").strip()
    body = str(row.get("text") or "").strip()
    parts = [head]
    line = f"{sender}：{body}" if body else (f"{sender}：" if sender else "")
    if line:
        parts.append(line)
    ocr = "\n\n".join(t for t in _parse_json_list(row.get("ocr_texts"))
                      if isinstance(t, str) and t.strip())
    if ocr:
        parts.append(ocr)
    return "\n".join(parts)


async def _push_qq_message(row: dict, seen: dict, tat: str) -> bool:
    """推一条 QQ 群消息：post（说话人+正文+整理文字）+ 本地截图转投。成功 True。

    图片读 ocr_loop 已落盘的本地文件（NT 原始 URL 的 rkey 早已过期，不能重下），
    读不到的跳图不跳消息。
    """
    gid = str(row.get("group_id") or "")
    ent = seen.get(gid) if isinstance(seen.get(gid), dict) else {}
    name = str(ent.get("name") or "") or _QQ_DEFAULT_NAME
    title, body = _split_head(_build_qq_text(row, name))
    keys: list[str] = []
    for fname in _parse_json_list(row.get("images")):
        data = await _run(_read_qq_image, str(fname or ""))
        if not data:
            continue
        ik = await _upload_image_safe(tat, data)
        if ik:
            keys.append(ik)
    await _send_post(tat, title, body, keys)
    return True


async def _push_qq_round() -> dict:
    """捞一批 QQ 群可推消息逐条转发（claim → 推 → mark，失败重试上限 3）。

    可推条件在 ``db_cache.qq_msg_claim_push``（纯文字直接推；含图等 OCR+LLM
    整理到终态再推）。QQ 的 OneBot message_id 全局唯一且 webhook 不重放，
    无邻近去重需求（那是飞书转投 bot 的毛病）。
    """
    if not _qq_enabled():
        return {"skipped": "disabled"}
    groups = _qq_groups()
    if not groups:
        return {"claimed": 0}
    rows = await _run(db_cache.qq_msg_claim_push, groups, _QQ_CLAIM)
    if not rows:
        return {"claimed": 0}
    seen = await _run(_qq_seen_groups)

    _, tat = await _send_token()
    done = skipped = 0
    for row in rows:
        mid = str(row.get("message_id") or "")
        try:
            await _push_qq_message(row, seen, tat)
        except Exception as exc:
            n = _push_attempts.get(mid, 0) + 1
            _push_attempts[mid] = n
            logger.warning(f"push: QQ消息 {mid} 转发失败({n}/{_MAX_ATTEMPTS}): {exc}")
            if n >= _MAX_ATTEMPTS:
                db_cache.qq_msg_mark_pushed(mid, 3)
                _push_attempts.pop(mid, None)
                _append_log("QQ", f"放弃: {str(row.get('text') or '')[:40]}", False)
                skipped += 1
            continue
        _push_attempts.pop(mid, None)
        db_cache.qq_msg_mark_pushed(mid, 1)
        _bump_count(_CFG_COUNT_QQ)
        _append_log("QQ", str(row.get("text") or "")[:40]
                    or str(row.get("sender") or "")[:40], True)
        done += 1
    return {"claimed": len(rows), "done": done, "skipped": skipped}


# ── 图片处理（同步，跑 _EXECUTOR）──────────────────────────────────────────

def _downscale(data: bytes) -> bytes:
    """大图降采样+JPEG 重压（> _IMG_RAW_LIMIT 才处理），返回 bytes。

    群截图常有 2-4MB 的 PNG，原样上传会抬高内存峰值与飞书上传耗时
    （2026-09-14 NapCat 冻结教训的飞书版护栏）。小图原样保留。
    PIL 不可用（本地测试环境）时退回原样。
    """
    try:
        if data and len(data) > _IMG_RAW_LIMIT:
            import io as _io
            from PIL import Image
            im = Image.open(_io.BytesIO(data))
            w, h = im.size
            if max(w, h) > _IMG_MAX_EDGE:
                scale = _IMG_MAX_EDGE / float(max(w, h))
                im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))))
            im = im.convert("RGB")
            buf = _io.BytesIO()
            im.save(buf, "JPEG", quality=82)
            return buf.getvalue()
    except Exception:
        pass
    return data


def _img_mime(data: bytes) -> tuple[str, str]:
    """图片 bytes → (filename, mime)。按魔数识别 PNG/GIF，其余按 JPEG。"""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image.png", "image/png"
    if data[:4] == b"GIF8":
        return "image.gif", "image/gif"
    return "image.jpg", "image/jpeg"


def _download_henry_image(url: str) -> bytes:
    """纷传图直链 → 图片 bytes（网络错误重试 1 次；超限/魔数不符返回 b''）。

    魔数校验很关键：过期直链返回的可能是 HTML 错误页（200），不校验会把
    错误页当图片上传给飞书。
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
            logger.debug(f"push: 图片魔数不符: {url[:96]}")
            return b""
        except Exception as exc:
            if attempt == 1:
                logger.debug(f"push: 图片下载失败: {exc}")
    return b""


def _download_feishu_image(token: str, message_id: str, file_key: str) -> Optional[bytes]:
    """飞书消息内图片 → bytes（按消息所属应用路由的 token 下载）。失败返回 None。"""
    try:
        data = _fs.download_message_resource(token, str(message_id), str(file_key), "image")
        return data or None
    except Exception:
        return None


# ── post 富文本构建（纯函数）───────────────────────────────────────────────

def _split_text(text: str) -> list[str]:
    """超长正文按 _TEXT_SEG 分段（不丢内容，段数不限）。"""
    text = (text or "").strip()
    if not text:
        return []
    return [text[i:i + _TEXT_SEG] for i in range(0, len(text), _TEXT_SEG)] or [text]


def _split_head(text: str) -> tuple[str, str]:
    """首行 → (title, body)。无换行时 body 为空（整条当标题）。"""
    text = (text or "").strip()
    if not text:
        return "", ""
    if "\n" in text:
        head, _, rest = text.partition("\n")
        return head.strip(), rest.strip()
    return text, ""


def _build_post_content(title: str, text: str, image_keys: list[str]) -> list[dict]:
    """标题+正文+图片 → 一或多个 post content dict（每条一个独立消息）。

    - 正文按 _split_text 分段：第 1 条 = title + 首段 + 全部图；后续条
      title 加「(续)」只带文字。
    - 每行文字一个段落（text 元素）；**img 必须独占段落**（飞书硬性要求）。
    - 图片封顶 _MAX_IMGS_PER_MSG，超出由调用方记日志。
    """
    keys = [k for k in (image_keys or []) if k][:_MAX_IMGS_PER_MSG]
    segs = _split_text(text) or [None]       # 无正文也要一条（title+图）
    out: list[dict] = []
    for i, seg in enumerate(segs):
        paras: list[list[dict]] = []
        if seg:
            for line in seg.split("\n"):
                if line.strip():
                    paras.append([{"tag": "text", "text": line}])
        if i == 0:
            for k in keys:
                paras.append([{"tag": "img", "image_key": k}])
        out.append({"zh_cn": {"title": title if i == 0 else f"{title}(续)",
                              "content": paras}})
    return out


# ── 卡片 2.0 构建（转发消息用：长文折叠，图片平铺）─────────────────────────

def _collapse_panel(text: str) -> dict:
    """正文 → 折叠面板组件（默认收起，点「展开查看全文」再读）。"""
    return {
        "tag": "collapsible_panel",
        "expanded": False,
        "border": {"color": "grey", "corner_radius": "5px"},
        "background_style": "default",
        "padding": "8px 12px",
        "vertical_spacing": "8px",
        "header": {
            "title": {"tag": "plain_text", "content": "展开查看全文"},
            "background_style": "default",
            "vertical_align": "center",
            "text_align": "left",
            "text_size": "normal-14",
            "icon": {"tag": "standard_icon", "token": "down-small_icon",
                     "color": "grey"},
            "icon_position": "follow",
        },
        "elements": [{"tag": "markdown", "content": text}],
    }


def _text_card_element(text: str) -> dict:
    """正文 → 卡片正文组件：长文（>120 字或 >5 行）折叠，短文直排。"""
    if len(text) > _COLLAPSE_CHARS or text.count("\n") + 1 > _COLLAPSE_LINES:
        return _collapse_panel(text)
    return {"tag": "markdown", "content": text}


def _build_card_content(title: str, text: str, image_keys: list[str]) -> list[dict]:
    """标题+正文+图片 → 一或多个 卡片2.0 content dict（分段规则同 post 构建）。

    - 卡片头 = 标题；正文长则折叠进 collapsible_panel，短则平铺 markdown；
      图片平铺在正文后（不折叠）。img 在卡片 2.0 中独占元素，无「独占段落」约束。
    - 供 _send_post 每段取 [0]（调用方已按 _TEXT_SEG 切段）。
    """
    keys = [k for k in (image_keys or []) if k][:_MAX_IMGS_PER_MSG]
    segs = _split_text(text) or [None]       # 无正文也要一条（title+图）
    out: list[dict] = []
    for i, seg in enumerate(segs):
        elements: list[dict] = []
        if seg:
            elements.append(_text_card_element(seg))
        if i == 0:
            for k in keys:
                elements.append({"tag": "img", "img_key": k,
                                 "alt": {"tag": "plain_text", "content": ""}})
        out.append({
            "schema": "2.0",
            "header": {"title": {"tag": "plain_text",
                                 "content": title if i == 0 else f"{title}(续)"}},
            "body": {"elements": elements},
        })
    return out


# 说话人前缀行：六边形野人等转发群形如「【泡面加肉（大金融是渣男）】\n正文」，
# 首富群形如「【六边形野人】09-21 14:02\n正文」（名字后跟转发时间，一并剥掉）。
_SPEAKER_LINE = re.compile(r"^【([^【】]*)】\s*(?:\d{1,2}-\d{1,2}\s+\d{1,2}:\d{2})?\s*$")

# 震哥62 群裸说话人行：转投 bot（sender 全为同一 app）的消息第一行是不带【】的
# 说话人（Zz/3/三块广告牌…），后跟正文。白名单来自 2026-09-22 该群首行词频统计
# （高频且确认是人的）；新面孔靠「≤4 字且无标点」兜底。仅对震哥62 chat 启用，
# 防其他群正文短行被误当说话人。
_ZG62_CHAT_ID = "oc_4ae59d97b4847b60cf1c7f3a23a95c8d"
_ZG62_SPEAKERS = {
    "Zz", "3", "三块广告牌", "上上签", "仗剑走天涯", "锋刃", "龙王", "飞",
    "Allan 胡钦品", "熙宇全屋定制（思思）", "暖阳", "张斌", "💨 大 才", "AIoT",
}
_ZG62_SPEAKER_PUNCT = set("，。！？；：、…—·,!?;:`'\"()（）[]【】@# ")


def _is_zg62_speaker_line(line: str) -> bool:
    """震哥62 消息首行是否为说话人（白名单命中，或 ≤4 字无标点短名兜底）。"""
    ln = (line or "").strip()
    if not ln or ln in ("`----`", "----"):
        return False
    if ln.startswith(("回复", "http", "@")):
        return False
    if ln in _ZG62_SPEAKERS:
        return True
    return len(ln) <= 4 and not any(c in _ZG62_SPEAKER_PUNCT for c in ln)


def _clean_feishu_body(text: str, bare_speaker: bool = False) -> tuple[str, str]:
    """剥转发卡片的头部噪音，返回 (正文, 说话人)。

    - 前导「自定义机器人」行照旧剥掉（A姆爷群卡片正文形如
      ``自定义机器人\\n【姆爷的投资之路】\\n\\n正文``）。
    - 单独【名字】行（可带 ``09-21 14:02`` 转发时间尾缀）→ 说话人，由调用方
      以「名字：」拼进正文首行；原先直接丢弃，导致「【泡面加肉（大金融是渣男）】」
      这类说话人在目标群里完全看不到。
    - ``bare_speaker``（震哥62 群）：【】规则不匹配时再看首行是否为裸说话人
      （``Zz\\n正文``），与六野会同样以「名字：」进正文首行。
    - 震哥62群正文常以 ``3：``/``3:`` 前缀开头（有时整条只有前缀，正文在视频里）。
    """
    lines = [ln.strip() for ln in str(text or "").split("\n")]
    i = 0
    if i < len(lines) and lines[i] == "自定义机器人":
        i += 1
    speaker = ""
    if i < len(lines):
        m = _SPEAKER_LINE.match(lines[i] or "")
        if m:
            speaker = m.group(1).strip()
            i += 1
    if not speaker and bare_speaker and i < len(lines) \
            and _is_zg62_speaker_line(lines[i]):
        speaker = lines[i]
        i += 1
    body = "\n".join(ln for ln in lines[i:] if ln).strip()
    return re.sub(r"^3[:：]\s*", "", body).strip(), speaker


def _speaker_same_origin(name: str, speaker: str) -> bool:
    """说话人是否与群名同源（A姆爷群卡片标题【姆爷的投资之路】、A天赢居【天赢居】）：
    同源不当说话人标注，免得「A姆爷」群里每条正文都顶一个冗余标题。"""
    name = (name or "").strip()
    speaker = (speaker or "").strip()
    if not speaker or not name:
        return False
    if speaker in name or name in speaker:
        return True
    core = re.sub(r"^[A-Za-z0-9]+", "", name)          # A姆爷 → 姆爷
    return bool(core and (core in speaker or speaker in core))


def _build_feishu_text(row: dict, name: str) -> str:
    """一条飞书消息 → 待发正文（emoji+【群名】+时间；说话人以「名字：」进正文首行）。"""
    created = str(row.get("created_at") or "")
    when = created[5:16].replace("T", " ") if len(created) >= 16 else created[:16]
    emoji = _chat_emoji_of(row.get("chat_id"))
    body, speaker = _clean_feishu_body(
        row.get("content_text"),
        bare_speaker=str(row.get("chat_id") or "") == _ZG62_CHAT_ID)
    head = f"{emoji}【{name or '飞书'}】{when}".rstrip()

    ocr = str(row.get("ocr_text") or "").strip()
    has_ocr = bool(ocr) and ocr != " "
    # 真说话人（与群名不同源）以「名字：」拼进内容首行：正文在则拼正文；
    # 正文空（视频/图片消息）则拼 OCR；两者皆空也保留名字（纯图无字消息）。
    if speaker and not _speaker_same_origin(name, speaker):
        if body:
            body = f"{speaker}：{body}"
        elif has_ocr:
            ocr = f"{speaker}：{ocr}"
        else:
            body = f"{speaker}："
    parts = [head]
    if body:
        parts.append(body)
    if has_ocr:
        parts.append(ocr)
    return "\n".join(parts)


def _build_henry_text(p: dict) -> str:
    head = f"{_EMOJI_HENRY}【{_TAG_HENRY}】{str(p.get('time') or '').strip()}".rstrip()
    title = str(p.get("title") or "").strip()
    body = str(p.get("text") or "").strip()
    parts = [head]
    if title:
        parts.append(title)
    if body:
        parts.append(body)
    return "\n".join(parts)


def _chat_name_of(chat_id) -> str:
    cid = str(chat_id or "")
    for c in _SRC_CHAT_NAMES + _EXTRA_CHAT_NAMES:
        if c.get("chat_id") == cid:
            return c.get("name") or ""
    return cid


def _chat_emoji_of(chat_id) -> str:
    """来源群的彩色标注 emoji。配置带 emoji 优先；旧配置按群名查默认色；
    查不到返回 ''（不加标注，如直调 _build_feishu_text 的日志/测试路径）。
    主/第二通道来源名单都查（第二通道消息的标注同样按群配色）。"""
    cid = str(chat_id or "")
    for c in _SRC_CHAT_NAMES + _EXTRA_CHAT_NAMES:
        if c.get("chat_id") == cid:
            return (str(c.get("emoji") or "")
                    or _DEFAULT_CHAT_EMOJI.get(str(c.get("name") or ""), ""))
    return ""


def _row_display_name(row: dict) -> str:
    """消息来源显示名：来源群配置名优先；非来源群（兜底后缀转发路）用消息
    自带 chat_name（爬虫入库时快照），都没有才退回 chat_id。"""
    cid = str(row.get("chat_id") or "")
    configured = _chat_name_of(cid)
    if configured and configured != cid:
        return configured
    return str(row.get("chat_name") or "") or cid


# ── 飞书发送（机器人 tenant token）────────────────────────────────────────

async def _send_token() -> tuple[dict, str]:
    """(发送应用, tenant_access_token)。无可用应用抛 RuntimeError。"""
    app = _get_send_app()
    if app is None:
        raise RuntimeError("未配置发送应用（feishu:apps 需有 enabled 且凭据齐全的应用）")
    tat = await _run(_fs.get_tenant_access_token, app["app_id"], app["app_secret"])
    return app, tat


async def _upload_image_safe(tat: str, data: bytes) -> Optional[str]:
    """图片 bytes → 降采样 → 上传 → image_key。任何失败只告警跳图（不跳消息）。"""
    if not data:
        return None
    try:
        data = _downscale(data)
        fname, mime = _img_mime(data)
        return await _run(_fs.upload_image, tat, data, fname, mime)
    except Exception as exc:
        logger.warning(f"push: 图片上传飞书失败(跳过该图): {exc}")
        return None


async def _send_post(tat: str, title: str, body: str, image_keys: list[str],
                     target: str = "") -> None:
    """一条来源消息 → 目标飞书群：文+图合并 interactive 卡片；无正文无图降级纯 text。

    ``target`` 为空回落主目标群（第二通道传 push:extra_target）。
    卡片 2.0：长正文折叠进「展开查看全文」面板（图片不折叠），目标群只占
    标题一行高；卡片发送失败回退 post 富文本（旧客户端/组件异常兜底）。
    任一条发送失败即抛（整体算一次失败，由外层 _push_attempts 计数重试）。
    """
    target = (target or "").strip() or _get_target_chat()
    if not target:
        raise RuntimeError("未配置目标飞书群（push:target_chat）")
    if len(image_keys or []) > _MAX_IMGS_PER_MSG:
        logger.warning(f"push: 图片数 {len(image_keys)} 超上限 "
                       f"{_MAX_IMGS_PER_MSG}，超出部分丢弃")
    if not (body or image_keys):
        await _run(_fs.send_message, tat, target, "text", {"text": title})
        return
    keys_all = [k for k in (image_keys or []) if k][:_MAX_IMGS_PER_MSG]
    for i, seg in enumerate(_split_text(body) or [None]):
        seg_title = title if i == 0 else f"{title}(续)"
        seg_keys = keys_all if i == 0 else []
        card = _build_card_content(seg_title, seg or "", seg_keys)[0]
        try:
            await _run(_fs.send_message, tat, target, "interactive", card)
        except Exception as exc:
            logger.warning(f"push: 卡片发送失败，回退 post 富文本: {exc}")
            for content in _build_post_content(seg_title, seg or "", seg_keys):
                await _run(_fs.send_message, tat, target, "post", content)


# ── markdown 卡片推送（供每日汇总等模块复用）──────────────────────────────

_MD_CHUNK = 3500           # 单卡片 lark_md 字符预算（im 消息 30KB 上限，中文×3B 留足余量）


def _md_to_lark(md_text: str) -> str:
    """AI markdown → 卡片 lark_md（纯函数）。

    lark_md 不支持 # 标题与列表语法：标题行转 **粗体**，"- " 列表转 "• "，
    分隔线转 "——"；粗体/链接等内联语法原样保留。
    """
    out: list[str] = []
    for line in (md_text or "").split("\n"):
        s = line.strip()
        m = re.match(r"^#{1,6}\s+(.*)$", s)
        if m:
            out.append(f"**{m.group(1).strip()}**")
        elif s in ("---", "***", "___"):
            out.append("——")
        elif s.startswith("- "):
            out.append(f"• {s[2:]}")
        else:
            out.append(line)
    return "\n".join(out)


def _split_md_chunks(md_text: str, budget: int = _MD_CHUNK) -> list[str]:
    """超长 markdown 按行边界切成 ≤budget 字符的多段（不丢内容，纯函数）。"""
    chunks: list[str] = []
    cur: list[str] = []
    used = 0
    for line in (md_text or "").split("\n"):
        if cur and used + len(line) + 1 > budget:
            chunks.append("\n".join(cur))
            cur, used = [], 0
        cur.append(line)
        used += len(line) + 1
    if cur:
        chunks.append("\n".join(cur))
    return chunks


async def send_markdown_to_target(title: str, md_text: str, *,
                                  summary: bool = False) -> None:
    """markdown 文本 → interactive 卡片发到目标飞书群（每日汇总等复用）。

    summary=True 发「总结群」（``push:target_chat_summary``，未配置回落主目标群）
    —— 每日汇总 / AI 当日信号走这个通道。超长按行边界拆「(续)」卡片；
    无目标群/发送应用抛 RuntimeError。

    summary=True 且 ``push:extra_summary_mirror``=="1" 时，同样内容**镜像**推
    第二目标群（``push:extra_target``，2026-11-11 首富欣哥群要求同步收到汇总
    /AI信号）。镜像失败只告警不连坐——主通道已发出即算成功；extra 目标与
    summary 目标相同则跳过（防同群双发）。
    """
    target = _get_summary_target_chat() if summary else _get_target_chat()
    if not target:
        raise RuntimeError("未配置目标飞书群（push:target_chat）")
    _, tat = await _send_token()
    chunks = _split_md_chunks(_md_to_lark(md_text)) or [""]

    async def _send_cards(dest: str) -> None:
        for i, chunk in enumerate(chunks):
            card = {
                "config": {"wide_screen_mode": True},
                "header": {"template": "blue",
                           "title": {"tag": "plain_text",
                                     "content": title if i == 0 else f"{title}(续)"}},
                "elements": [{"tag": "div",
                              "text": {"tag": "lark_md", "content": chunk}}],
            }
            await _run(_fs.send_message, tat, dest, "interactive", card)

    await _send_cards(target)
    if summary and _extra_summary_mirror_on():
        ext = _get_extra_target_chat()
        if ext and ext != target:
            try:
                await _send_cards(ext)
            except Exception as exc:
                logger.warning(f"push: 汇总镜像到第二目标群失败(主推送不受影响): {exc}")


# ── Henry 帖转发（纷传圈子 tab）────────────────────────────────────────────

async def _push_henry_post(p: dict, tat: str) -> bool:
    """推一篇 Henry 帖（标题+正文+图片上传）。成功返回 True。"""
    title, body = _split_head(_build_henry_text(p))
    keys: list[str] = []
    for it in (p.get("images") or []):
        if not isinstance(it, dict):
            continue
        url = str(it.get("full") or "").strip()
        if not url:
            continue
        data = await _run(_download_henry_image, url)
        if not data:
            continue
        key = await _upload_image_safe(tat, data)
        if key:
            keys.append(key)
    await _send_post(tat, title, body, keys)
    return True


async def _push_fenchuan_round() -> dict:
    """快照里 id > 水位的 Henry 新帖按 id 升序逐篇推；首启初始化水位不推历史。

    快照超 _STALE_REFRESH 未更新时 fire-and-forget 触发 fenchuan 抓一轮
    （内部 _refresh_lock 防重入，不改其整点节奏），把新帖延迟压到分钟级。
    """
    snap = fenchuan._load_cache() or {}
    posts = snap.get("posts") or []
    if not posts:
        # fenchuan 未启用/未抓到过：不初始化水位，等有数据再说
        return {"claimed": 0}

    watermark = _get_fc_max()
    if watermark <= 0:
        cur = max([_idnum(p) for p in posts] + [int(snap.get("max_id") or 0)])
        _set_fc_max(cur)
        logger.info(f"push: Henry 帖水位初始化为 {cur}（不推历史）")
        return {"claimed": 0, "watermark": cur}

    _, tat = await _send_token()
    fresh = sorted((p for p in posts if _idnum(p) > watermark), key=_idnum)
    done = skipped = 0
    for p in fresh:
        pid = _idnum(p)
        key = f"fc:{pid}"
        try:
            await _push_henry_post(p, tat)
        except Exception as exc:
            n = _push_attempts.get(key, 0) + 1
            _push_attempts[key] = n
            logger.warning(f"push: Henry 帖 {pid} 转发失败({n}/{_MAX_ATTEMPTS}): {exc}")
            if n >= _MAX_ATTEMPTS:
                # 放弃该帖：水位照推（不能让一篇死帖永远堵住后面的新帖）
                _set_fc_max(pid)
                _push_attempts.pop(key, None)
                _append_log(_TAG_HENRY, f"放弃: {str(p.get('title') or p.get('text') or '')[:40]}", False)
                skipped += 1
            break   # 失败即止（大概率飞书发送挂了），下轮重来
        _push_attempts.pop(key, None)
        _set_fc_max(pid)
        _bump_count(_CFG_COUNT_HENRY)
        _append_log(_TAG_HENRY, _build_henry_text(p).split("\n", 1)[-1][:40], True)
        done += 1

    # 快照陈旧 → 主动加速抓取（fire-and-forget，异常自吞防 never-retrieved）
    # fenchuan 已下线（enabled=0）时不再触发，避免每轮空抓刷告警（2026-11-25）
    if (time.time() - float(snap.get("updated_at") or 0) > _STALE_REFRESH
            and fenchuan._is_enabled()):
        asyncio.create_task(_refresh_fenchuan())
    return {"claimed": len(fresh), "done": done, "skipped": skipped,
            "watermark": _get_fc_max()}


async def _refresh_fenchuan() -> None:
    try:
        await fenchuan.crawl_once("push")
    except Exception as exc:
        logger.debug(f"push: 触发 fenchuan 抓取失败: {exc}")


# ── 飞书来源群转发（震哥62 / A姆爷 / 🍊不糊涂 / 六野会…）────────────────────

# 六野会镜像守望（2026-09-23）：QQ 群消息由外部转投 bot（cli_c08abc…，非我方
# 应用）镜像成飞书群；旧 QQ 群「六野会yuan」当日解散后镜像断流，群成员迁新
# QQ 群，转投 bot 会把新群镜像到**新飞书群**。用六野会独有说话人签名识别
# （【泡面加肉 / 【全能的野人，2026-09-23 验证全网仅该群命中），命中即自动
# 加入来源群，头牌沿用 🔴【六边形野人】保持目标群观感连续。until 过期自动
# 失效，防远期说话人串群误认。
_SYNC_BOT_ID = "cli_c08abc1da138d00f"
_WATCH_WINDOW_DAYS = 3               # 只看近 N 天消息
_DEFAULT_WATCH = {"speakers": ["【泡面加肉", "【全能的野人"],
                  "name": "六边形野人", "emoji": "🔴", "until": "2026-10-07"}


def _load_watch() -> Optional[dict]:
    """镜像守望配置：键缺省=六野会默认值；无签名/已过期=关（返回 None）。"""
    raw = str(db_cache.app_config_get(_CFG_WATCH, "") or "").strip()
    try:
        obj = json.loads(raw) if raw else dict(_DEFAULT_WATCH)
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    sps = [str(s) for s in (obj.get("speakers") or []) if s]
    if not sps:
        return None
    until = str(obj.get("until") or "").strip()
    if until and datetime.now().date().isoformat() > until:
        return None
    return {"speakers": sps, "until": until,
            "name": str(obj.get("name") or "").strip(),
            "emoji": str(obj.get("emoji") or "").strip()}


def _watch_mirror_group() -> None:
    """镜像守望：检测到六野会新镜像飞书群即自动加入来源群（幂等，已在不动）。"""
    watch = _load_watch()
    if not watch:
        return
    chats = _load_source_chats()
    target = _get_target_chat()
    known = {c["chat_id"] for c in chats}
    if target:
        known.add(target)
    hit = db_cache.feishu_find_mirror_chat(
        _SYNC_BOT_ID, watch["speakers"], sorted(known), _WATCH_WINDOW_DAYS)
    if not hit:
        logger.debug("push: 镜像守望未命中（新镜像群未出现/未流入）")
        return
    if hit in known:
        return
    chats.append({"chat_id": hit, "name": watch["name"], "emoji": watch["emoji"]})
    db_cache.app_config_set(
        _CFG_SOURCE_CHATS,
        json.dumps(_clean_source_chats(chats, target), ensure_ascii=False))
    logger.info(f"push: 镜像守望命中，{watch['name'] or '新镜像群'} {hit} 已自动加入来源群")
    _append_log(watch["name"] or "镜像守望", f"新镜像群已自动接入 {hit}", True)


def _watch_payload() -> dict:
    """状态页展示用：守望是否在岗（armed）+ 到期日。"""
    w = _load_watch()
    return {"armed": bool(w), "name": (w or {}).get("name", ""),
            "until": (w or {}).get("until", "")}


async def _ensure_fs_tokens(app_ids: list[str]) -> dict[str, str]:
    """对涉及的每个飞书应用拿可用 UAT（图片资源仅对消息所属应用可见）。

    返回 {app_id: token}；拿不到的应用不进字典（该应用的消息本轮跳过）。
    """
    out: dict[str, str] = {}
    for aid in app_ids:
        app = feishu._get_app(aid)
        if not app or not feishu._has_auth(app):
            continue
        try:
            out[aid] = await feishu._ensure_valid_uat(app)
        except Exception as exc:
            logger.debug(f"push: 飞书应用 {aid} 取 token 失败: {exc}")
    return out


def _has_media(r: dict) -> bool:
    m = _fs.extract_media_keys(str(r.get("msg_type") or ""),
                               str(r.get("content_raw") or ""))
    return bool(m.get("images") or m.get("video") or m.get("video_urls"))


async def _push_feishu_message(row: dict, src_token: str, tat: str,
                               name: str = "", target: str = "") -> bool:
    """推一条飞书消息：post（卡片正文+OCR 文字）+ 图片转投。视频不发本体。成功 True。

    ``target`` 为空发主目标群（第二通道传 push:extra_target）。
    图片两段 token：下载用消息所属应用的 UAT（跨应用 234040），上传用发送
    应用的 tenant token。
    """
    name = name or _chat_name_of(row.get("chat_id"))
    title, body = _split_head(_build_feishu_text(row, name))
    keys: list[str] = []
    media = _fs.extract_media_keys(str(row.get("msg_type") or ""),
                                   str(row.get("content_raw") or ""))
    for key in (media.get("images") or []):
        data = await _run(_download_feishu_image, src_token,
                          str(row.get("message_id") or ""), str(key))
        if not data:
            continue
        ik = await _upload_image_safe(tat, data)
        if ik:
            keys.append(ik)
    await _send_post(tat, title, body, keys, target=target)
    return True


async def _push_feishu_round() -> dict:
    """捞一批来源飞书群的可推消息逐条转发（claim → 推 → mark，失败重试上限 3）。

    快路径：捞之前先对来源群定向增量抓取 + 定向 OCR 回填——飞书侧没有
    webhook，靠 60s 轮询把新消息端到端压到 ~1 分钟（含图视频同轮 OCR 完即推）。
    抓取/OCR 失败只告警不阻塞，照常转发表里已有的可推消息。
    含媒体消息等 OCR 回填到终态（ocr_text != ''）才推——在途的不捞，下轮再看。
    """
    global _SRC_CHAT_NAMES
    await _run(_watch_mirror_group)      # 镜像守望：换群后自动接新镜像飞书群
    _SRC_CHAT_NAMES = _load_source_chats()
    chats = _SRC_CHAT_NAMES
    if not chats:
        return {"claimed": 0}
    chat_ids = [c["chat_id"] for c in chats]
    # 快路径：定向抓新 + 定向 OCR（同轮即推）
    try:
        crawled = await feishu.crawl_chats_once(chat_ids, reason="push")
        await feishu.ocr_chats_once(chat_ids, limit=_FS_OCR_FAST)
        if crawled.get("added"):
            logger.info(f"push: 飞书快抓新增 {crawled['added']} 条")
    except Exception as exc:
        logger.warning(f"push: 飞书快抓/OCR 失败(不阻塞转发): {exc}")
    rows = await _run(db_cache.feishu_msg_claim_push, chat_ids, _FS_CLAIM)
    r = await _push_feishu_rows(rows)
    return {"claimed": len(rows), **r}


async def _push_feishu_filtered_round() -> dict:
    """兜底转发（可选，默认关）：来源群之外的飞书群，正文/OCR 以配置后缀
    结尾的消息 → 目标群。

    与来源群全量转发互补：来源群一条不漏，其余群只挑后缀命中的（典型：网盘
    资源「…的分享」）。排除目标群防回环；未配 push:filter_suffixes 或置 "0"
    整路关闭。含媒体等 OCR 回填到终态才推，同来源群规则。
    """
    global _SRC_CHAT_NAMES
    sfx = _load_filter_suffixes()
    if not sfx:
        return {"claimed": 0}
    if not _SRC_CHAT_NAMES:
        _SRC_CHAT_NAMES = _load_source_chats()
    exclude = [c["chat_id"] for c in _SRC_CHAT_NAMES]
    target = _get_target_chat()
    if target and target not in exclude:
        exclude.append(target)
    rows = await _run(db_cache.feishu_msg_claim_push_filtered, exclude, sfx, _FS_CLAIM)
    r = await _push_feishu_rows(rows)
    return {"claimed": len(rows), **r}


async def _push_feishu_extra_round() -> dict:
    """第二目标群转发（可选）：``push:extra_sources`` 来源子集 → ``push:extra_target``。

    2026-11-10 需求：首富欣哥群只收 震哥62/A姆爷/🍊不糊涂/六边形分享 四群，
    主通道（首富群）仍全量 8 群不变。两通道完全独立——独立水位列 pushed_extra、
    独立邻近去重、独立重试/放弃与累计计数，一侧发不出去不阻塞另一侧。
    未配 extra_target 或 extra_sources（空/坏 JSON）整路关闭。
    """
    global _EXTRA_CHAT_NAMES
    target = _get_extra_target_chat()
    chats = _load_extra_source_chats()
    if not target or not chats:
        return {"claimed": 0}
    _EXTRA_CHAT_NAMES = chats
    chat_ids = [c["chat_id"] for c in chats]
    # 快路径同主通道：定向抓新 + 定向 OCR（新消息同轮 OCR 完即推；与主通道
    # 重复的群多为空跑，增量抓取/OCR 幂等开销可忽略）
    try:
        crawled = await feishu.crawl_chats_once(chat_ids, reason="push_extra")
        await feishu.ocr_chats_once(chat_ids, limit=_FS_OCR_FAST)
        if crawled.get("added"):
            logger.info(f"push: 第二通道快抓新增 {crawled['added']} 条")
    except Exception as exc:
        logger.warning(f"push: 第二通道快抓/OCR 失败(不阻塞转发): {exc}")
    rows = await _run(db_cache.feishu_msg_claim_push, chat_ids, _FS_CLAIM,
                      flag_col="pushed_extra")
    r = await _push_feishu_rows(rows, target=target, flag_col="pushed_extra",
                                count_key=_CFG_COUNT_EXTRA, attempt_prefix="x:",
                                ch="extra")
    return {"claimed": len(rows), **r}


async def _push_feishu_rows(rows: list[dict], *, target: str = "",
                            flag_col: str = "pushed",
                            count_key: str = _CFG_COUNT_FS,
                            attempt_prefix: str = "", ch: str = "") -> dict:
    """推一批已领取的飞书消息（主通道全量路/兜底后缀路/第二通道共用）。

    邻近去重（同款已推跳过）、按消息所属应用路由图片下载 token、失败重试
    计数与放弃标记、转发日志。返回 {done, skipped}。

    ``target``：目标群（空=主目标群）；``flag_col``：水位列（pushed/pushed_extra，
    去重/标记都按这条通道独立判定）；``attempt_prefix``：内存重试计数键前缀
    （两通道同一 message_id 共用 dict，前缀防串）；``count_key``：累计计数键；
    ``ch``：转发日志通道标记（extra=第二通道，主通道空串不带该字段）。
    """
    done = skipped = 0
    if not rows:
        return {"done": done, "skipped": skipped}

    _, tat = await _send_token()

    # 按消息所属应用路由下载 token（跨应用下载会 234040）；含媒体消息才需要
    need_media = [r for r in rows if _has_media(r)]
    app_ids = sorted({str(r.get("app_id") or "") for r in need_media} - {""})
    tokens = await _ensure_fs_tokens(app_ids) if app_ids else {}

    for row in rows:
        mid = str(row.get("message_id") or "")
        akey = f"{attempt_prefix}{mid}"
        name = _row_display_name(row)
        # 含媒体但拿不到所属应用 token（未授权/失效）：跳过留待下轮，不计失败
        if _has_media(row) and str(row.get("app_id") or "") not in tokens:
            logger.debug(f"push: 飞书消息 {mid} 无可用 token，留待下轮")
            continue
        # 邻近去重：同步 bot（震哥62 等转投群）会把同一条上游消息在秒级内连投
        # 多遍——不同 message_id、内容一字不差。本通道已推过同款（同群/同发送者/
        # 同正文、时间差 <5s 且水位列=1）即跳过本条并直接标记已推，防目标群
        # 收到成对转发；查 DB 而非内存，跨轮次/跨重启有效。
        if await _run(db_cache.feishu_msg_has_pushed_twin,
                      str(row.get("chat_id") or ""), str(row.get("sender_id") or ""),
                      str(row.get("sender_type") or ""),
                      str(row.get("content_text") or ""),
                      str(row.get("created_at") or ""), mid,
                      flag_col=flag_col):
            db_cache.feishu_msg_mark_pushed(mid, 1, flag_col=flag_col)
            _append_log(name,
                        f"重复跳过: {str(row.get('content_text') or '')[:36]}", True, ch)
            logger.info(f"push: 飞书消息 {mid} 为邻近重复（同款已推），跳过")
            continue
        try:
            await _push_feishu_message(row, tokens.get(str(row.get("app_id") or ""), ""),
                                       tat, name, target=target)
        except Exception as exc:
            n = _push_attempts.get(akey, 0) + 1
            _push_attempts[akey] = n
            logger.warning(f"push: 飞书消息 {mid} 转发失败({n}/{_MAX_ATTEMPTS}): {exc}")
            if n >= _MAX_ATTEMPTS:
                db_cache.feishu_msg_mark_pushed(mid, 3, flag_col=flag_col)
                _push_attempts.pop(akey, None)
                _append_log(name,
                            f"放弃: {str(row.get('content_text') or '')[:40]}", False, ch)
                skipped += 1
            continue
        _push_attempts.pop(akey, None)
        db_cache.feishu_msg_mark_pushed(mid, 1, flag_col=flag_col)
        _bump_count(count_key)
        _append_log(name, _build_feishu_text(row, "").split("\n", 1)[-1][:40], True, ch)
        done += 1
    return {"done": done, "skipped": skipped}


# ── 主循环 ─────────────────────────────────────────────────────────────────

def _warn_once(key: str, msg: str) -> None:
    if key not in _warned:
        _warned[key] = True
        logger.warning(f"push: {msg}")


async def _push_round() -> dict:
    """一轮：门禁（目标群/发送应用）→ Henry 新帖 → 飞书来源群 → 兜底后缀 → QQ 来源群。

    未配置目标群或无发送应用时整轮跳过（一次性告警，配置修复后复位）——
    替代原 NapCat 在线探测门禁。
    """
    await _run(_migrate_legacy_cfg)
    target = _get_target_chat()
    if not target:
        _warn_once("no_target", "未配置目标飞书群（push:target_chat），本轮跳过")
        return {"skipped": "no_target"}
    if _get_send_app() is None:
        _warn_once("no_send_app",
                   "无可用发送应用（feishu:apps 需有 enabled 且凭据齐全的应用），本轮跳过")
        return {"skipped": "no_send_app"}
    _warned.pop("no_target", None)
    _warned.pop("no_send_app", None)
    r1 = await _push_fenchuan_round()
    r2 = await _push_feishu_round()
    r2b = await _push_feishu_filtered_round()
    r2c = await _push_feishu_extra_round()
    r3 = await _push_qq_round()
    return {"fenchuan": r1, "feishu": r2, "feishu_filter": r2b,
            "feishu_extra": r2c, "qq": r3}


async def push_loop() -> None:
    """常驻转发循环（仅 leader worker）：Henry + 飞书来源群新增 → 目标飞书群。"""
    await _run(_migrate_legacy_cfg)
    logger.info(f"push.push_loop: 启动（{_PUSH_INTERVAL}s 一轮 → 主 "
                f"{_get_target_chat() or '未配置'} / 第二通道 "
                f"{_get_extra_target_chat() or '未配置'}）")
    await asyncio.sleep(35)   # 错开 feishu crawl/ocr 冷启动
    global _round_running
    while True:
        try:
            if _is_enabled() and not _round_running:
                _round_running = True
                try:
                    await _push_round()
                finally:
                    _round_running = False
        except asyncio.CancelledError:
            logger.info("push.push_loop: cancelled")
            raise
        except Exception as exc:
            logger.warning(f"push.push_loop 轮次出错: {exc}")
        await asyncio.sleep(_PUSH_INTERVAL)


# ── 管理端点 ───────────────────────────────────────────────────────────────

def _config_payload() -> dict:
    _migrate_legacy_cfg()
    chats = _load_source_chats()
    target = _get_target_chat()
    target_name = _chat_name_of_id(target)
    sum_raw = str(db_cache.app_config_get(_CFG_TARGET_SUMMARY, "") or "").strip()
    ext_raw = _get_extra_target_chat()
    ext_sources = _load_extra_source_chats()
    app = _get_send_app()
    return {
        "enabled": _is_enabled(),
        "target_chat": target,
        "target_name": target_name,
        "target_chat_summary": sum_raw,
        "target_name_summary": _chat_name_of_id(sum_raw),
        "send_app": ({"id": app["id"],
                      "name": app.get("name") or app.get("app_id") or ""}
                     if app else None),
        "extra": {
            "target_chat": ext_raw,
            "target_name": _chat_name_of_id(ext_raw),
            "sources": ext_sources,
            "summary_mirror": _extra_summary_mirror_on(),
            "pending": (db_cache.feishu_msg_pending_push_count(
                [c["chat_id"] for c in ext_sources], flag_col="pushed_extra")
                if ext_raw and ext_sources else 0),
            "count": int(str(db_cache.app_config_get(_CFG_COUNT_EXTRA, "0") or "0") or 0),
        },
        "source_chats": chats,
        "mirror_watch": _watch_payload(),
        "fenchuan_max_id": _get_fc_max(),
        "count_henry": int(str(db_cache.app_config_get(_CFG_COUNT_HENRY, "0") or "0") or 0),
        "count_feishu": int(str(db_cache.app_config_get(_CFG_COUNT_FS, "0") or "0") or 0),
        "count_qq": int(str(db_cache.app_config_get(_CFG_COUNT_QQ, "0") or "0") or 0),
        "log": _load_log(),
        "pending_feishu": (db_cache.feishu_msg_pending_push_count(
            [c["chat_id"] for c in chats]) if chats else 0),
        "filter_suffixes": _load_filter_suffixes(),
        "pending_filtered": (db_cache.feishu_msg_pending_push_filtered_count(
            [c["chat_id"] for c in chats] + ([target] if target else []),
            _load_filter_suffixes())
            if _load_filter_suffixes() else 0),
        "qq": {
            "enabled": _qq_enabled(),
            "groups": _qq_groups(),
            "pending": (db_cache.qq_msg_pending_push_count(_qq_groups())
                        if _qq_groups() else 0),
        },
    }


@router.get("/status")
def push_status(_user: dict = Depends(get_current_user)):
    """转发状态：开关/目标群/来源群/Henry 水位/累计/最近转发/待推数。"""
    return _config_payload()


class PushConfig(BaseModel):
    enabled: Optional[bool] = None
    target_chat: Optional[str] = None
    target_chat_summary: Optional[str] = None
    extra_target: Optional[str] = None
    extra_sources: Optional[list[dict]] = None
    extra_summary_mirror: Optional[bool] = None
    send_app: Optional[str] = None
    source_chats: Optional[list[dict]] = None
    filter_suffixes: Optional[list[str]] = None


@router.get("/config")
def get_config(_admin: dict = Depends(get_admin_user)):
    return _config_payload()


@router.put("/config")
def set_config(cfg: PushConfig, _admin: dict = Depends(get_admin_user)):
    """增量更新：None 字段不动。即时生效（循环每轮现读配置）。

    source_chats 清洗时会以「本次传入的 target_chat（无则库里现值）」剔除
    目标群——目标群不可同时作为来源群（防回环）。
    """
    _migrate_legacy_cfg()
    if cfg.enabled is not None:
        db_cache.app_config_set(_CFG_ENABLED, "1" if cfg.enabled else "0")
    if cfg.target_chat is not None:
        db_cache.app_config_set(_CFG_TARGET, cfg.target_chat.strip())
    if cfg.target_chat_summary is not None:
        db_cache.app_config_set(_CFG_TARGET_SUMMARY, cfg.target_chat_summary.strip())
    if cfg.extra_target is not None:
        db_cache.app_config_set(_CFG_EXTRA_TARGET, cfg.extra_target.strip())
    if cfg.extra_sources is not None:
        # 第二通道防回环：第二目标群与主目标群都剔除（本批传入的 extra_target
        # 优先，其次库里现值）。
        ext = (cfg.extra_target if cfg.extra_target is not None
               else _get_extra_target_chat()) or ""
        cleaned = _clean_source_chats(_clean_source_chats(cfg.extra_sources, ext),
                                      (cfg.target_chat if cfg.target_chat is not None
                                       else _get_target_chat()) or "")
        db_cache.app_config_set(
            _CFG_EXTRA_SOURCES, json.dumps(cleaned, ensure_ascii=False))
    if cfg.extra_summary_mirror is not None:
        db_cache.app_config_set(
            _CFG_EXTRA_SUMMARY_MIRROR,
            "1" if cfg.extra_summary_mirror else "0")
    if cfg.send_app is not None:
        db_cache.app_config_set(_CFG_SEND_APP, cfg.send_app.strip())
    if cfg.source_chats is not None:
        target = (cfg.target_chat if cfg.target_chat is not None
                  else _get_target_chat()) or ""
        cleaned = _clean_source_chats(cfg.source_chats, target)
        db_cache.app_config_set(
            _CFG_SOURCE_CHATS, json.dumps(cleaned, ensure_ascii=False))
    if cfg.filter_suffixes is not None:
        # 空数组=关闭兜底转发（存 "0"）；非空存 JSON，循环每轮现读。
        sfx = [str(s).strip() for s in cfg.filter_suffixes if str(s).strip()]
        db_cache.app_config_set(
            _CFG_FILTER_SUFFIXES,
            "0" if not sfx else json.dumps(sfx, ensure_ascii=False))
    return _config_payload()


@router.post("/test")
async def send_test(_admin: dict = Depends(get_admin_user), summary: bool = False,
                    extra: bool = False):
    """给目标群发一条测试消息，验证 机器人→飞书群 链路。

    summary=True 测总结群；extra=True 测第二通道（push:extra_target）。
    """
    target = (_get_extra_target_chat() if extra
              else _get_summary_target_chat() if summary
              else _get_target_chat())
    if not target:
        key = (_CFG_EXTRA_TARGET if extra
               else _CFG_TARGET_SUMMARY if summary else _CFG_TARGET)
        raise HTTPException(status_code=400, detail=f"未配置目标飞书群（{key}）")
    try:
        app, tat = await _send_token()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"取发送 token 失败: {exc}")
    text = (f"【测试】第二通道推送链路正常 {time.strftime('%Y-%m-%d %H:%M:%S')}"
            if extra else
            f"【测试】总结群推送链路正常 {time.strftime('%Y-%m-%d %H:%M:%S')}"
            if summary else
            f"【测试】聚合推送通道正常 {time.strftime('%Y-%m-%d %H:%M:%S')}")
    try:
        await _run(_fs.send_message, tat, target, "text", {"text": text})
        return {"ok": True, "target_chat": target, "summary": summary,
                "extra": extra,
                "send_app": app.get("name") or app.get("app_id") or ""}
    except Exception as exc:
        msg = str(exc)
        if "230002" in msg:
            msg += "（机器人不在目标群：把机器人拉进目标飞书群后重试）"
        elif "230006" in msg:
            msg += "（应用未开启机器人能力或权限未发布版本）"
        raise HTTPException(status_code=502, detail=f"发送失败: {msg}")
