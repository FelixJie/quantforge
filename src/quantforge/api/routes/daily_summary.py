"""每日汇总（三源 AI 拼接）API。

时间窗：昨天 16:00 -> 现在（复用飞书窗口）。三部分各自 AI 总结后拼接成一份，
按生成时间点存档（daily_summary 表，每次一份不覆盖），可按时间点回看历史。

拼接结构（大模块 ## 中文序号 / 小模块 ### 阿拉伯序号，层级拉开）：
    ## 一、首富群要点   —— 转发聚合群，按消息首行【博主名】分组，逐博主提炼
    ## 二、飞书群要点   —— 其余飞书群按群分节（首富群已排除，不重复）
    ## 三、机构荐股要点 —— 知识星球/研报类要点
公众号源已于 2026-11-10 移除（不再抓取、不再拼接）；daily_summary.fenchuan_count
列复用为首富群消息数。

端点::
    POST /api/daily-summary/refresh         后台生成（BackgroundTasks）
    GET  /api/daily-summary                 取最新或 ?id= 指定时间点
    GET  /api/daily-summary/list            历史时间点列表
    GET  /api/daily-summary/refresh/status  轮询生成状态

定时分段推送（schedule_loop，app.py 以 QF_NO_DAILY_SUMMARY_PUSH=1 可关）：
交易日 11:33 / 13:03 / 15:03 各生成一段三源汇总（9:00-11:30 / 11:30-13:00 /
13:00-15:00，段末 +3 分钟等抓取落库），经 push 模块发到飞书目标群。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from loguru import logger

from quantforge.api import ai_client
from quantforge.api.routes import feishu as _fs
from quantforge.api.routes import blog as _bl
from quantforge.api.routes import push
from quantforge.api.routes.auth import get_current_user
from quantforge.data.storage import db_cache

router = APIRouter(prefix="/daily-summary", tags=["daily-summary"])

# 后台生成状态（复用 ai_picks 的 _RUNNING + 轮询模式；progress 0-100 供前端进度条）
_status: dict = {"running": False, "generated_at": "", "id": None, "error": "",
                 "progress": 0, "stage": ""}
_running: bool = False

# ── 跨 worker 共享状态（落盘 JSON）────────────────────────────
# uvicorn 多 worker 下 _status/_running 是各进程独立的内存变量：POST /refresh 打到
# worker A 启动后台任务，前端轮询 /refresh/status 打到 worker B 时看到的是干净
# 状态 -> running=false 秒回，前端 8 秒就收工去拉旧记录（实测 2026-08-19 踩）。
# 状态每次变更落盘，status 端点优先读文件；running 但长时间无心跳视为僵尸中断。
_STATUS_FILE = Path("data/daily_summary_status.json")
_STALE_SEC = 25 * 60   # 心跳超时：飞书源最坏 900s 无进度更新，留余量


def _persist_status() -> None:
    try:
        _STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _STATUS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({**_status, "updated_at": time.time()}, ensure_ascii=False))
        os.replace(tmp, _STATUS_FILE)
    except Exception:
        pass  # 落盘失败不致命：退化为原来的进程内存行为


def _read_shared_status() -> dict:
    try:
        raw = json.loads(_STATUS_FILE.read_text())
    except Exception:
        return dict(_status)
    if raw.get("running") and time.time() - float(raw.get("updated_at") or 0) > _STALE_SEC:
        raw["running"] = False
        if not raw.get("error"):
            raw["error"] = "生成任务疑似中断（超时无心跳），请重试"
    raw.pop("updated_at", None)
    return raw


def _set_status(**kw) -> None:
    """更新内存状态并落盘（跨 worker 可见）。"""
    _status.update(**kw)
    _persist_status()


_MAX_POSTS = 100          # 每源进 prompt 的文章上限
_SRC_MAX_TOKENS = 8192  # 单源 AI 要点输出上限（prompt 文本才6000字，8192足够；GLM上限128000，勿设131072）
_SRC_MAX_CHARS = 6000     # 单源 prompt 文本上限（防 token 爆）
_PRECRAWL_TIMEOUT = 120   # 单源「立即抓取」超时（秒）；超时/失败不阻塞汇总，退回库内已有数据


async def _precrawl_sources() -> list[str]:
    """生成前先对各源跑一轮「立即抓取」，让汇总吃到最新消息（增量抓取，通常秒级）。

    汇总只读本地库——不先抓的话，吃到的是上次定时抓取的旧缓存，窗口内 0 条时
    对应段落就只剩「暂无可汇总的消息」占位文案。首富群同属飞书群消息，飞书
    crawl_once 一并覆盖。各源并行；任一源失败/超时只记日志并返回源名，不阻塞
    后续生成（库里有什么用什么）。
    """
    async def _one(name: str, coro) -> Optional[str]:
        try:
            res = await asyncio.wait_for(coro, timeout=_PRECRAWL_TIMEOUT)
            logger.info(f"daily_summary.precrawl({name}): added={ (res or {}).get('added') }")
            return None
        except Exception as exc:
            logger.warning(f"daily_summary.precrawl({name}) 失败: {exc}")
            return name

    fails = await asyncio.gather(
        _one("飞书群", _fs.crawl_once("daily_summary")),   # 含首富群
        _one("机构荐股", _bl.crawl_once("daily_summary")),
    )
    return [f for f in fails if f]


async def _run(fn, *args):
    """同步 db/缓存函数 -> 异步（线程池）。"""
    return await asyncio.to_thread(fn, *args)


async def _ai_source_summary(posts: list[dict], ws: str, we: str,
                             source_name: str, caller: str) -> str:
    """把一批文章喂 AI 提炼要点。posts 为空返回占位。

    输入为 blog 文章字段（ai_title/content_text）。
    """
    if not posts:
        return f"（该时间窗内暂无{source_name}内容）"
    lines = [f"时间窗：{ws} -> {we}\n", f"以下为{source_name}在窗口内的文章标题与摘要：\n"]
    used = 0
    for p in posts:
        title = (p.get("ai_title") or p.get("title") or "").strip()
        body = (p.get("content_text") or p.get("text") or "").strip()[:300]
        line = f"- {title}" + (f"：{body}" if body else "")
        if used + len(line) > _SRC_MAX_CHARS:
            lines.append("- ……（更多略）")
            break
        lines.append(line)
        used += len(line)
    system = (
        f"你是资深A股投研助理。下面是{source_name}在指定时间窗内的文章标题与摘要。"
        "请提炼要点：讨论的主要个股/板块（尽量带代码或名称）、核心观点与逻辑、"
        "明确的操作建议（买/卖/止盈止损/仓位）、整体情绪。"
        "用简体中文 Markdown 分条输出，简洁克制，不编造记录里没有的信息。"
    )
    try:
        return await ai_client.chat(
            system=system, user="\n".join(lines),
            max_tokens=_SRC_MAX_TOKENS, caller=caller, timeout=600,
            disable_reasoning=True,
        )
    except Exception as exc:
        logger.warning(f"daily_summary.{caller} AI 失败: {exc}")
        return f"（{source_name}要点生成失败：{exc}）"


# ── 首富群（转发聚合群）单独成章 ──────────────────────────────────────────
# 首富群是转发机器人把多位投资博主打包转发的聚合群：sender 全是同一 bot，
# 博主身份只能从消息首行「emoji【博主名】转发时间」取。群按名字匹配（防群重建
# 后 chat_id 变化），匹配不到退回硬编码快照（2026-11-10 线上）。
_SHOUFU_FALLBACK_CHAT_ID = "oc_9809fc1b6abc7f6c403bec6d28c8a9c2"
_SHOUFU_HEAD = re.compile(r"^[^【\n]*【([^【】]+)】")
_SF_PER_BLOGGER_MSGS = 80      # 每博主进 prompt 的消息上限
_SF_PER_BLOGGER_CHARS = 2400   # 每博主文本字符上限（防个别刷屏博主吃光预算）
_SF_MAX_CHARS = 16000          # 全段 prompt 文本总上限


def _shoufu_chat_id() -> str:
    """按群名找「首富群」chat_id；找不到（如群被重建改名）退回硬编码快照。"""
    try:
        for c in db_cache.feishu_list_chats():
            if "首富" in str(c.get("name") or ""):
                return str(c.get("chat_id") or "")
    except Exception as exc:
        logger.debug(f"daily_summary._shoufu_chat_id 匹配失败: {exc}")
    return _SHOUFU_FALLBACK_CHAT_ID


def _shoufu_posts_by_blogger(ws_iso: str, we_iso: str) -> list[dict]:
    """首富群窗口内消息按博主分组（消息首行「【博主名】」）。

    返回 [{name, messages:[feishu_messages 行]}]，按消息数降序；
    首行解析不出的消息归入「其他」，不丢内容。
    """
    msgs = db_cache.feishu_window_messages(_shoufu_chat_id(), ws_iso, we_iso)
    groups: dict[str, list[dict]] = {}
    for m in msgs:
        if m.get("msg_type") == "system":
            continue
        text = (m.get("content_text") or "").strip()
        if not text:
            continue
        m2 = _SHOUFU_HEAD.match(text.split("\n", 1)[0])
        name = m2.group(1).strip() if m2 else "其他"
        groups.setdefault(name, []).append({**m, "content_text": text})
    out = [{"name": k, "messages": v} for k, v in groups.items()]
    out.sort(key=lambda g: -len(g["messages"]))
    return out


async def _ai_shoufu_summary(blogger_groups: list[dict], ws: str, we: str,
                             caller: str) -> str:
    """首富群按博主分别提炼要点：单次 AI 调用，输出「### 博主名」小节。"""
    if not blogger_groups:
        return "（该时间窗内暂无首富群内容）"
    lines = [f"时间窗：{ws} -> {we}\n", "以下为首富群在窗口内的消息（按博主分组）：\n"]
    used = 0
    for g in blogger_groups:
        if used >= _SF_MAX_CHARS:
            lines.append("\n===== 其余博主消息略（文本预算已满） =====")
            break
        lines.append(f"\n===== 博主：{g['name']}（{len(g['messages'])}条） =====")
        gused, gm = 0, 0
        for m in g["messages"]:
            if gm >= _SF_PER_BLOGGER_MSGS or gused >= _SF_PER_BLOGGER_CHARS:
                lines.append("……（该博主更多消息略）")
                break
            t = (m.get("content_text") or "").strip()
            nl = t.find("\n")
            t = t[nl + 1:].strip() if nl >= 0 else t   # 剥掉首行转发头「【博主名】时间」
            if not t:
                continue
            ocr = (m.get("ocr_text") or "").strip()
            if ocr:
                t = f"{t}\n[图字: {ocr[:200]}]"
            clock = (m.get("created_at") or "")[11:16]
            line = f"[{clock}] {t}"
            lines.append(line)
            gused += len(line)
            used += len(line)
            gm += 1
    system = (
        "你是资深A股投研助理。「首富群」是转发机器人把多位投资博主打包转发的聚合群，"
        "每条消息首行是「【博主名】转发时间」。下面按博主分组给出指定时间窗内的消息。\n"
        "请按博主分别提炼要点，要求：\n"
        "1. 每位有实质内容的博主一个小节，标题格式「### 博主名」（不要自己加编号）；\n"
        "2. 每节用要点列出：讨论的主要个股/板块（尽量带代码）、核心观点与逻辑、"
        "明确的操作建议（买/卖/止盈止损/仓位）、情绪倾向；\n"
        "3. 剔除转发界面噪声（群成员名单、禁言通知、拼团/会员广告、表情刷屏、群友闲聊），"
        "只保留博主本人的观点；[图字: ...] 是截图文字，一并参考；\n"
        "4. 无实质内容的博主整节跳过，不要输出空小节；\n"
        "5. 用简体中文 Markdown，简洁克制，不编造记录里没有的信息。"
    )
    try:
        return await ai_client.chat(
            system=system, user="\n".join(lines),
            max_tokens=_SRC_MAX_TOKENS, caller=caller, timeout=600,
            disable_reasoning=True,
        )
    except Exception as exc:
        logger.warning(f"daily_summary.{caller} AI 失败: {exc}")
        return f"（首富群要点生成失败：{exc}）"


# ── 标题层级/编号 ─────────────────────────────────────────────────────────
def _demote_h2(text: str) -> str:
    """段内 AI 输出的「## xxx」降级为「### xxx」，避免与大模块标题同级混淆。"""
    return re.sub(r"^## (?!#)", "### ", text or "", flags=re.M)


def _renumber_subheads(text: str) -> str:
    """每个大模块（## ）内，把 ### 小节标题统一重排为「### 1. xxx」。

    AI 自带编号（1./1、）先剥掉再统一编号，保证编号连续；层级区分：
    大模块中文序号（一、二、三），小模块阿拉伯序号（1. 2. 3.）。
    """
    if not text:
        return text
    out: list[str] = []
    n = 0
    for line in text.splitlines():
        if re.match(r"^## (?!#)", line):
            n = 0
            out.append(line)
            continue
        m = re.match(r"^###\s+(?:\d+\s*[.、．]\s*)?(.*)$", line)
        if m:
            title = m.group(1).strip()
            if title:
                n += 1
                out.append(f"### {n}. {title}")
                continue
        out.append(line)
    return "\n".join(out)


async def _generate_and_store(ws_iso: Optional[str] = None,
                              we_iso: Optional[str] = None) -> None:
    """后台：三源（首富群/飞书群/机构荐股）各自 AI 总结 -> 拼接 -> 按生成时间点存档。

    ws_iso/we_iso 均给则用自定义窗口；否则回退默认「昨日16点->现在」。
    拼接结构：大模块「## 一、/二、/三、」中文序号；段内小节先降级为 ###，
    再统一重排成「### 1. xxx」阿拉伯序号，两层标题区分度更高。
    """
    global _running
    _running = True
    _set_status(running=True, error="", progress=5, stage="任务已启动", id=None)
    crawl_fails: list[str] = []
    try:
        if not (ws_iso and we_iso):
            ws, we, _day = _fs._summary_window()
            ws_iso, we_iso = ws.isoformat(), we.isoformat()

        # 生成前先各源「立即抓取」一轮：汇总只读本地库，不先抓可能吃到的是上次
        # 定时抓取的旧缓存（窗口 0 条时段落只剩占位文案）。增量抓取通常秒级。
        # 首富群同属飞书群消息，飞书 crawl_once 一并覆盖。
        _set_status(progress=8, stage="正在抓取最新消息（飞书群/机构荐股）…")
        crawl_fails = await _precrawl_sources()
        if crawl_fails:
            _set_status(progress=10,
                        stage=f"{'、'.join(crawl_fails)}抓取失败，改用已有数据继续生成…")
        else:
            _set_status(progress=10, stage="抓取完成，三源并行生成中…")

        # 三源并行：首富群/飞书群/机构荐股各自 AI 总结，互不阻塞。飞书大输入慢
        # (生成分钟级)，并行后整体耗时 = max(三源) 而非 sum。
        # _track 包一层：每完成一源就推进 progress/stage 供前端进度条展示。
        _done_srcs: list[str] = []

        async def _track(name: str, coro):
            try:
                return await coro
            finally:
                _done_srcs.append(name)
                _set_status(
                    progress=10 + len(_done_srcs) * 28,
                    stage=f"三源并行生成中（{len(_done_srcs)}/3 完成：{'、'.join(_done_srcs)}）",
                )

        sf_chat = _shoufu_chat_id()

        async def _shoufu() -> tuple[str, int]:
            try:
                groups = await _run(_shoufu_posts_by_blogger, ws_iso, we_iso)
                total = sum(len(g["messages"]) for g in groups)
                txt = await _ai_shoufu_summary(groups, ws_iso, we_iso, "daily_shoufu")
                return txt, total
            except Exception as exc:
                return f"（首富群要点生成失败：{exc}）", 0

        async def _feishu() -> tuple[str, int]:
            try:
                rec = await asyncio.wait_for(
                    _fs.generate_summary(start=ws_iso, end=we_iso, precrawled=True,
                                         exclude_chat_ids=[sf_chat]),
                    timeout=900)
                return (rec.get("summary") or "").strip(), int(rec.get("msg_count") or 0)
            except asyncio.TimeoutError:
                return "（飞书要点生成超时：群消息多、AI 生成耗时较长，可稍后单独点「飞书总结」刷新获取）", 0
            except Exception as exc:
                return f"（飞书要点生成失败：{exc}）", 0

        async def _blog() -> tuple[str, int]:
            try:
                posts = await _run(db_cache.blog_posts_by_window, ws_iso, we_iso, _MAX_POSTS)
                txt = await _ai_source_summary(posts, ws_iso, we_iso, "机构荐股", "daily_blog")
                return txt, len(posts)
            except Exception as exc:
                return f"（机构荐股要点生成失败：{exc}）", 0

        (shoufu_text, sc), (feishu_text, fc), (blog_text, bc) = await asyncio.gather(
            _track("首富群", _shoufu()),
            _track("飞书群", _feishu()),
            _track("机构荐股", _blog()))

        _set_status(progress=95, stage="拼接三源并存档")
        # 飞书段 AI 输出的「## 群名/## 综述」降为 ###，与大模块标题拉开层级；
        # 各章内 ### 小节统一重排「### 1. xxx」（大模块中文序号/小模块阿拉伯序号）。
        shoufu_text = _renumber_subheads(shoufu_text)
        feishu_text = _renumber_subheads(_demote_h2(feishu_text))
        blog_text = _renumber_subheads(blog_text)
        summary = (f"## 一、首富群要点\n\n{shoufu_text}\n\n"
                   f"## 二、飞书群要点\n\n{feishu_text}\n\n"
                   f"## 三、机构荐股要点\n\n{blog_text}")
        # fenchuan_count 列复用为首富群消息数（第三源计数，免改表）
        rid = await _run(db_cache.daily_summary_insert, ws_iso, we_iso,
                         summary, fc, bc, sc)
        # 部分源失败时正文里只有占位错误文案，整体 status 却是"成功"-> 前端进度条
        # 正常消失、错误被埋进正文看不出。把失败源汇总进 status.error，前端红字提示
        # （存档照常，已成功的源仍可看）。
        _failures = [t for t in (shoufu_text, feishu_text, blog_text)
                     if ("要点生成失败" in t) or ("生成超时" in t)]
        # 抓取阶段失败的源也透出来：正文用的是该源旧数据，用户应知情（数据可能滞后）
        if crawl_fails:
            _failures.append(f"{'、'.join(crawl_fails)}抓取失败，该源汇总基于已有数据")
        _set_status(running=False, generated_at=datetime.now().isoformat(),
                       id=rid, error="；".join(f.strip("（）") for f in _failures),
                       progress=100, stage="完成")
        logger.info(f"daily_summary: 生成完成 id={rid} shoufu={sc} feishu={fc} blog={bc}"
                    + (f" 部分源失败: {'；'.join(_failures)}" if _failures else ""))
    except Exception as exc:
        logger.warning(f"daily_summary._generate_and_store 失败: {exc}")
        _set_status(running=False, error=str(exc))
    finally:
        _running = False


# ── 盘中分段定时推送 ─────────────────────────────────────────────────────
# 交易日把 9:00-15:00 拆三段（早盘/午盘/尾盘），段末自动生成三源汇总并推送到
# 飞书总结群（复用 push 模块配置：push:target_chat_summary，未配置回落主目标群）。
_SLOT_FIRE_DELAY_MIN = 3      # 段末延迟（分钟）：等抓取循环把段末消息落库再生成
_SLOT_CATCHUP_MAX_MIN = 90    # 错过触发点（重启/停机）最多补跑窗口；超出跳过防深夜连发
_PUSH_LOG_KEY = "daily_summary:push_log"   # 已处理段标记 JSON（防重启重发）
_SCHEDULE_SLOTS = [           # (段名, 起 HH:MM, 止 HH:MM)
    ("早盘", "09:00", "11:30"),
    ("午盘", "11:30", "13:00"),
    ("尾盘", "13:00", "15:00"),
]


def _slot_fire_time(now: datetime, end_hm: str) -> datetime:
    """该段今天的触发时刻 = 段末 + _SLOT_FIRE_DELAY_MIN 分钟。"""
    h, m = map(int, end_hm.split(":"))
    return now.replace(hour=h, minute=m, second=0, microsecond=0) + \
        timedelta(minutes=_SLOT_FIRE_DELAY_MIN)


def _load_push_log() -> set[str]:
    raw = str(db_cache.app_config_get(_PUSH_LOG_KEY, "") or "")
    try:
        obj = json.loads(raw)
        return {str(x) for x in obj} if isinstance(obj, list) else set()
    except Exception:
        return set()


def _save_push_log(marks: set[str]) -> None:
    keep = sorted(marks)[-30:]   # 只留最近 30 段，防键无限膨胀
    db_cache.app_config_set(_PUSH_LOG_KEY, json.dumps(keep, ensure_ascii=False))


async def _run_slot(name: str, start_hm: str, end_hm: str) -> None:
    """生成一段三源汇总并推送飞书目标群。

    复用 _generate_and_store（含三源预抓取 + 存档 + 状态落盘）；推送前等
    手动刷新跑完（防两波 AI 并发）；三源全空窗口不推送（省一条噪声消息）。
    """
    day = datetime.now().strftime("%Y-%m-%d")
    ws = datetime.fromisoformat(f"{day}T{start_hm}:00")
    we = datetime.fromisoformat(f"{day}T{end_hm}:00")
    title = f"📊 每日汇总｜{name} {start_hm}-{end_hm}"
    while _running or _read_shared_status().get("running"):
        await asyncio.sleep(20)   # 手动/上一段生成还在跑：让路后再开始
    await _generate_and_store(ws.isoformat(), we.isoformat())
    rid = _status.get("id")
    rec = await _run(db_cache.daily_summary_get, rid) if rid else None
    if not rec or not (rec.get("summary") or "").strip():
        push._append_log("每日汇总", f"{name} 段生成失败，未推送", False)
        logger.warning(f"daily_summary.schedule_loop: {title} 生成失败（无存档），未推送")
        return
    if not any(int(rec.get(k) or 0) for k in ("feishu_count", "blog_count", "fenchuan_count")):
        logger.info(f"daily_summary.schedule_loop: {title} 窗口内三源均无内容，不推送")
        return
    try:
        await push.send_markdown_to_target(title, rec["summary"], summary=True)
        push._append_log("每日汇总", f"{name} {start_hm}-{end_hm} 已推送", True)
        logger.info(f"daily_summary.schedule_loop: {title} 已推送 (id={rid})")
    except Exception as exc:
        push._append_log("每日汇总", f"{name} 推送失败: {exc}", False)
        logger.warning(f"daily_summary.schedule_loop: {title} 推送失败: {exc}")


_last_slot_warn = 0.0   # 未配置目标群的告警节流（每小时最多一次）


async def _schedule_tick(now: datetime) -> None:
    """schedule_loop 的单次检查体（独立出来便于单测）。

    仅周一~五跑（不含法定节假日；节假日三源通常无内容，空窗自动不推送）。
    触发记录落 app_config（_PUSH_LOG_KEY）：重启不重发；停机错过触发点在
    _SLOT_CATCHUP_MAX_MIN 内补跑一次，超出标记跳过。未配置目标群/发送应用时
    不标记不推送，配置修好后下个 tick 自动补推当前段。
    """
    global _last_slot_warn
    if now.weekday() >= 5:
        return
    done = _load_push_log()
    for name, start_hm, end_hm in _SCHEDULE_SLOTS:
        mark = f"{now.strftime('%Y-%m-%d')}|{name}"
        if mark in done:
            continue
        fire = _slot_fire_time(now, end_hm)
        if now < fire:
            continue
        if now - fire > timedelta(minutes=_SLOT_CATCHUP_MAX_MIN):
            done.add(mark)   # 过期段：标记跳过，不再每 tick 重查
            _save_push_log(done)
            logger.info(f"daily_summary.schedule_loop: {mark} "
                        f"错过触发点超 {_SLOT_CATCHUP_MAX_MIN} 分钟，跳过")
            continue
        if not push._get_summary_target_chat() or push._get_send_app() is None:
            if time.time() - _last_slot_warn > 3600:
                _last_slot_warn = time.time()
                logger.warning("daily_summary.schedule_loop: 未配置 "
                               "push:target_chat(_summary) / 发送应用，分段汇总暂不推送")
            continue   # 不标记：配置好后下个 tick 补推
        await _run_slot(name, start_hm, end_hm)
        done.add(mark)
        _save_push_log(done)


async def schedule_loop() -> None:
    """盘中分段汇总推送循环：每 30s 醒一次，到点（段末+3min）触发 _run_slot。"""
    fire_desc = "、".join(f"{e}+{_SLOT_FIRE_DELAY_MIN}min" for _, _, e in _SCHEDULE_SLOTS)
    logger.info(f"daily_summary.schedule_loop: 盘中分段汇总推送已启动（触发点 {fire_desc}）")
    while True:
        try:
            await _schedule_tick(datetime.now())
        except Exception as exc:
            logger.warning(f"daily_summary.schedule_loop 轮次异常: {exc}")
        await asyncio.sleep(30)


@router.post("/refresh")
async def refresh(background_tasks: BackgroundTasks,
                  start: Optional[str] = Query(None, description="自定义起始 YYYY-MM-DDTHH:MM"),
                  end: Optional[str] = Query(None, description="自定义结束 YYYY-MM-DDTHH:MM"),
                  _user: dict = Depends(get_current_user)):
    """提交后台生成三源汇总。立即返回，前端轮询 /refresh/status。

    不传 start/end 用默认窗口（昨日16点->现在）；传则复用飞书 _parse_window
    校验（非法格式/跨度>60天/起点>=终点 会 400）。
    """
    global _running
    # 跨 worker：别的进程在跑（本进程内存看不到）也要拒绝重复提交
    if _running or _read_shared_status().get("running"):
        return {"status": "already_running", "message": "汇总正在生成中"}
    ws, we = _fs._parse_window(start, end)        # None/None=默认；非法抛 400
    args = (ws.isoformat(), we.isoformat()) if (ws and we) else ()
    # 提交即置 running：BackgroundTasks 在响应后才启动，若不先置位，
    # 前端首次轮询会看到 running=False 而提前收工。
    _running = True
    _set_status(running=True, error="", progress=0, stage="任务已提交，等待后台启动", id=None)
    background_tasks.add_task(_generate_and_store, *args)
    return {"status": "started", "message": "三源汇总已在后台生成，完成后自动刷新"}


@router.get("/refresh/status")
def refresh_status(_user: dict = Depends(get_current_user)):
    """前端轮询生成进度。running=False 即可拉 / 取结果。

    读落盘的共享状态：多 worker 下 POST 与轮询可能打到不同进程，内存状态不互通。
    """
    return _read_shared_status()


@router.get("/list")
def list_summaries(_user: dict = Depends(get_current_user)):
    """历史时间点列表（新到旧，不含正文）。"""
    return {"items": db_cache.daily_summary_list()}


@router.get("")
def get_summary(id: Optional[int] = Query(None, description="指定时间点 id，缺省=最新"),
                _user: dict = Depends(get_current_user)):
    """取最新或指定时间点的汇总。"""
    rec = db_cache.daily_summary_get(id) if id is not None else db_cache.daily_summary_latest()
    return rec or {
        "id": None, "summary": "", "generated_at": "",
        "window_start": "", "window_end": "",
        "feishu_count": 0, "blog_count": 0, "fenchuan_count": 0,
    }
