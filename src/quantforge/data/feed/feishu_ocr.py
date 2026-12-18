"""飞书图片/视频文字提取（OCR）。

图片：base64 -> 视觉大模型逐字提取（复用 ``ai_client.chat(images=...)``）。
视频：ffmpeg 抽关键帧 -> 逐帧识别 -> 合并去重。

best-effort：任一步失败返回 ""，不抛出（OCR 是异步增强，失败只记日志、不影响抓取）。
"""

from __future__ import annotations

import asyncio
import base64
import difflib
import os
import re
import shutil
import subprocess
import tempfile
from typing import Optional

import requests
from loguru import logger

from quantforge.api import ai_client
from quantforge.data.feed import feishu as _fs


# ── 截图界面杂质清理（水印行/界面残渣行 + 多图重复内容）─────────────────────
# 「分享」截图自带 app 水印（如「同花顺10:08」）与界面元素（「Aa」字号按钮、
# 防伪乱码 55A74/5A 574 等），RapidOCR 照单全收；同一消息重发两张相同截图时
# 正文还会整段重复（2026-11-10 实测）。这里做确定性清理：水印/界面残渣行删除
# + 多图内容相同只留一份；更细的碎片交给白名单群的 LLM 整理（feishu.refine）。
_APP_WATERMARK_RE = re.compile(
    r"^(?:同花顺|东方财富|东财|新浪财经|新浪|雪球|淘股吧|微博|富途|富途牛牛|老虎证券|"
    r"通达信|大智慧|开盘啦|财联社|选股宝|韭研公社|抖音|快手)\s*\d{1,2}[:：]\d{2}$")
_UI_TOKENS = {"Aa", "aA", "AA"}   # 截图界面按钮文字（字号按钮等），整行精确匹配


def _is_chrome_line(s: str) -> bool:
    """一行 OCR 是否为截图界面杂质（app 水印/按钮/防伪乱码），可整行删除。"""
    if not s:
        return True
    if _APP_WATERMARK_RE.match(s) or s in _UI_TOKENS:
        return True
    # 字母数字混杂、无任何标点分隔的 5~8 字短行（55A74/5A 574/IC2503 类防伪码
    # 与界面乱码）→ 删。代价：HS300/A50 这类裸代码行会被误删——通常伴随行情
    # 数字同行出现，单独成行时基本是界面残渣，可接受。纯数字（股票代码）保留。
    t = re.sub(r"\s+", "", s)
    if 5 <= len(t) <= 8 and t.isalnum() and not re.search(r"[一-鿿]", t) \
            and re.search(r"[A-Za-z]", t) and re.search(r"\d", t):
        return True
    return False


def _strip_chrome(text: str) -> str:
    """按行删截图界面杂质，返回非空行连接的净文本。"""
    return "\n".join(ln for ln in (t.strip() for t in text.splitlines())
                     if not _is_chrome_line(ln))


_NORM_PUNCT_RE = re.compile(
    r"[\s，。、；：！？,.:;!?…—·～（）()「」『』【】\[\]\"'“”‘’]")

_SIMILAR_RATIO = 0.9   # 规范化后相似度阈值：超过视为同一内容的重发截图


def _dedup_similar(texts: list[str]) -> list[str]:
    """多图/多段 OCR 文字去重：规范化（去空白标点）后相同或相似度达阈值只留首份。

    重发的同一张截图各图 OCR 仅界面乱码行不同（55A74 vs 5A 574），正文完全
    一致，相似度远超阈值；长截图拆两张发的情况内容不同，不会误合并。
    """
    out: list[str] = []
    norms: list[str] = []
    for t in texts:
        k = _NORM_PUNCT_RE.sub("", t)
        if not k:                       # 清理后无实义内容的图直接丢弃
            continue
        if any(difflib.SequenceMatcher(None, k, p).ratio() >= _SIMILAR_RATIO
               for p in norms):
            continue
        out.append(t)
        norms.append(k)
    return out

# 单轮 OCR 累计帧数上限（图片算 1 帧，视频按实际帧数）。本地 RapidOCR ~2s/图、无 API
# 成本，调大加速历史回填（60 帧 ≈ 120s/轮）。
MAX_OCR_FRAMES_PER_RUN = 60
# 视频最多抽几个关键帧。
MAX_VIDEO_FRAMES = 3
# 公网视频直链下载大小上限（50MB），超限放弃防拖垮 OCR 循环。
_MAX_VIDEO_BYTES = 50 * 1024 * 1024

# 本地 OCR 引擎：RapidOCR（PaddleOCR 的 ONNX 轻量版）。
# 选本地而非视觉 LLM：①服务器无 GPU、内存 1.9G，跑不了本地视觉 LLM；
# ②视觉 LLM provider 全不可用（glm5.2 不支持图片输入 / agent·kimi3 订阅无效 /
#   minimax 配额上限），且无免费可用 key；③RapidOCR 免费、~450MB 内存、
#   CPU ~2s/图、中文质量好、不耗 API 配额、不联网。
_ocr_engine = None


def _get_ocr():
    """惰性加载 RapidOCR 单例（首次 OCR 时才占内存，避免启动即加载）。"""
    global _ocr_engine
    if _ocr_engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr_engine = RapidOCR()
    return _ocr_engine


def _ocr_bytes_sync(img_bytes: bytes) -> str:
    """同步 RapidOCR 识别图片字节 -> 文字（按行 ``\\n`` 连）。失败返回 ''。

    返回前先删截图界面杂质行（app 水印/「Aa」按钮/防伪乱码短行）。
    """
    try:
        eng = _get_ocr()
        result, _elapse = eng(img_bytes)
        if not result:
            return ""
        return _strip_chrome("\n".join(r[1] for r in result if r and len(r) > 1))
    except Exception as exc:
        logger.debug(f"feishu_ocr.image(rapidocr) 失败: {exc}")
        return ""


async def ocr_image_bytes(b64: str) -> str:
    """单张图片(base64) -> 文字。本地 RapidOCR 识别（免费、无需 LLM 配额）。失败返回 ''。"""
    try:
        img_bytes = base64.b64decode(b64)
    except Exception as exc:
        logger.debug(f"feishu_ocr.image b64解码失败: {exc}")
        return ""
    return await asyncio.to_thread(_ocr_bytes_sync, img_bytes)


def _ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def extract_video_frames(video_bytes: bytes,
                         max_frames: int = MAX_VIDEO_FRAMES) -> list[bytes]:
    """用 ffmpeg 从视频抽最多 max_frames 个关键帧（缩放到宽 1280），返回 jpg 字节列表。

    ffmpeg 缺失或失败返回 []。用临时目录，结束后清理。
    """
    if not video_bytes or not _ffmpeg_available():
        return []
    tmpdir = tempfile.mkdtemp(prefix="fs_ocr_")
    in_path = os.path.join(tmpdir, "in.mp4")
    out_pat = os.path.join(tmpdir, "f_%03d.jpg")
    frames: list[bytes] = []
    try:
        with open(in_path, "wb") as f:
            f.write(video_bytes)
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-i", in_path,
            "-vf", "select=eq(pict_type\\,I),scale=1280:-2",
            "-frames:v", str(max_frames),
            "-vsync", "vfr",
            out_pat,
        ]
        subprocess.run(cmd, timeout=90, check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        for name in sorted(os.listdir(tmpdir)):
            if not name.startswith("f_") or not name.endswith(".jpg"):
                continue
            with open(os.path.join(tmpdir, name), "rb") as f:
                b = f.read()
            if b:
                frames.append(b)
    except Exception as exc:
        logger.debug(f"feishu_ocr.extract_frames 失败: {exc}")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return frames


async def ocr_video(token: str, message_id: str, file_key: str) -> tuple[str, int]:
    """下载视频 -> 抽帧 -> 逐帧识别 -> 合并。返回 (文字, 帧数)。失败返回 ('', 0)。"""
    try:
        video_bytes = await asyncio.to_thread(
            _fs.download_message_resource, token, message_id, file_key, "video")
    except Exception as exc:
        logger.debug(f"feishu_ocr.video 下载失败 ({message_id}): {exc}")
        return "", 0
    frames = extract_video_frames(video_bytes)
    if not frames:
        return "", 0
    parts: list[str] = []
    for fb in frames:
        b64 = base64.b64encode(fb).decode()
        text = await ocr_image_bytes(b64)
        if text:
            parts.append(text)
    # 去重完全相同的帧文字（关键帧间常有静止画面重复）
    uniq: list[str] = []
    for p in parts:
        if p not in uniq:
            uniq.append(p)
    return " | ".join(uniq), len(frames)


def _download_video_url(url: str) -> bytes:
    """同步流式下载公网视频直链；超时/超限/HTTP 错误返回 b''。"""
    total = 0
    chunks: list[bytes] = []
    with requests.get(url, timeout=60, stream=True) as r:
        r.raise_for_status()
        for chunk in r.iter_content(chunk_size=64 * 1024):
            if not chunk:
                continue
            total += len(chunk)
            if total > _MAX_VIDEO_BYTES:
                logger.debug(f"feishu_ocr.video_url 超大小上限放弃 ({url}): {total}B")
                return b""
            chunks.append(chunk)
    return b"".join(chunks)


async def ocr_video_url(url: str) -> tuple[str, int]:
    """下载公网视频直链(.mp4 等)-> 抽帧 -> 逐帧识别 -> 合并。返回 (文字, 帧数)。

    失败返回 ('', 0)。与 ocr_video 区别：视频来自公网 URL（第三方同步群的链接
    卡片），无需飞书 token，用 requests 直接下。
    """
    try:
        video_bytes = await asyncio.to_thread(_download_video_url, url)
    except Exception as exc:
        logger.debug(f"feishu_ocr.video_url 下载失败 ({url}): {exc}")
        return "", 0
    if not video_bytes:
        return "", 0
    frames = extract_video_frames(video_bytes)
    if not frames:
        return "", 0
    parts: list[str] = []
    for fb in frames:
        b64 = base64.b64encode(fb).decode()
        text = await ocr_image_bytes(b64)
        if text:
            parts.append(text)
    uniq: list[str] = []
    for p in parts:
        if p not in uniq:
            uniq.append(p)
    return " | ".join(uniq), len(frames)


async def ocr_message_media(token: str, msg: dict) -> tuple[str, int]:
    """识别一条消息内全部媒体的文字。返回 (合并文字, 消耗帧数)。

    msg 需含 message_id / msg_type / content_raw。无媒体或全失败返回 ('', 0)。
    图片间用 ``\\n`` 连，视频帧间用 `` | `` 连。
    """
    media = _fs.extract_media_keys(msg.get("msg_type", ""), msg.get("content_raw", ""))
    image_keys = media.get("images") or []
    video = media.get("video")
    video_urls = media.get("video_urls") or []
    if not image_keys and not video and not video_urls:
        return "", 0

    texts: list[str] = []
    frames_used = 0
    mid = msg.get("message_id", "")
    for k in image_keys:
        try:
            img_bytes = await asyncio.to_thread(
                _fs.download_message_resource, token, mid, k, "image")
        except Exception as exc:
            logger.debug(f"feishu_ocr.image 下载失败 ({k}): {exc}")
            continue
        b64 = base64.b64encode(img_bytes).decode()
        text = await ocr_image_bytes(b64)
        frames_used += 1
        if text:
            texts.append(text)
    if video and video.get("file_key"):
        vtext, vframes = await ocr_video(token, msg.get("message_id", ""), video["file_key"])
        frames_used += vframes
        if vtext:
            texts.append(vtext)
    for url in video_urls:
        vtext, vframes = await ocr_video_url(url)
        frames_used += vframes
        if vtext:
            texts.append(vtext)
    # 重发同一张截图（多图内容相同）只留一份，防 push/汇总出现整段重复
    texts = _dedup_similar(texts)
    return "\n".join(t for t in texts if t), frames_used


def message_has_media(msg: dict) -> bool:
    """消息是否含可 OCR 的媒体（图片/视频/视频链接卡片）。用于挑活/计数。"""
    media = _fs.extract_media_keys(msg.get("msg_type", ""), msg.get("content_raw", ""))
    return bool(media.get("images") or media.get("video") or media.get("video_urls"))
