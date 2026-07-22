"""安卓 APK 站内下载:后端代理 GitHub Releases 最新包并本地缓存。

用户在 QuantForge 网站点「下载安卓 App」-> GET /api/android/quantforge.apk
后端命中本地缓存(<= TTL)秒回;缓存过期则先发旧版、后台静默拉新版;无缓存才同步等。
GitHub 不可达时回退旧缓存,避免国内网络抖动导致下载失败。
用户全程只接触 QuantForge 域名,不碰 GitHub。

- GET  /api/android/quantforge.apk  下载最新 APK
- POST /api/android/refresh         强制刷新缓存(CI 发新版后调用,立即让站点出最新包)
- GET  /api/android/version         当前缓存版本(tag / size / fetched_at)
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import requests
from fastapi import APIRouter, BackgroundTasks, Request, Response
from fastapi.responses import FileResponse

from quantforge.data.feed.executor import run_external

logger = logging.getLogger(__name__)
router = APIRouter(tags=["android"])

_REPO = "FelixJie/quantforge"
_ASSET_NAME = "quantforge.apk"
_API_LATEST = f"https://api.github.com/repos/{_REPO}/releases/latest"
APK_MEDIA = "application/vnd.android.package-archive"

# 沿用 data/ 缓存目录约定(与 db_cache 一致)
_CACHE_DIR = Path("data")
_APK_PATH = _CACHE_DIR / "quantforge.apk"
_META_PATH = _CACHE_DIR / "quantforge.apk.meta.json"

_TTL = 6 * 3600          # 缓存新鲜期 6h;过期后下次请求触发后台刷新
_REFRESH_GUARD = 30      # 后台刷新防刷:30s 内最多一次
_FETCH_TIMEOUT = 15      # GitHub API 元信息超时(小 JSON,给短点)
_DOWNLOAD_TIMEOUT = 90   # asset 下载超时(约 4.6MB,国内线路留余量)
_RETRIES = 3             # 拉取重试次数(应对国内到 GitHub 偶发 RemoteDisconnected)
_RETRY_SLEEP = 1.5       # 重试间隔
_REFRESH_HARD_TIMEOUT = 300  # run_external 硬超时(后台刷新,不阻塞用户,给足国内到 GitHub 的余量)

# 单进程刷新护栏(多 worker 各自一份,有限重复可接受)
_last_refresh_at = 0.0


def _read_meta() -> dict:
    try:
        return json.loads(_META_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_meta(tag: str, name: str, size: int) -> None:
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _META_PATH.write_text(
        json.dumps({"tag": tag, "name": name, "size": size, "fetched_at": time.time()}),
        encoding="utf-8",
    )


def _fetch_latest_sync() -> tuple[bytes, str, str]:
    """同步:GitHub 最新 release -> 下 asset -> (bytes, tag, name)。带重试应对国内网络抖动。"""
    headers = {"Accept": "application/vnd.github+json"}
    last_err: Exception | None = None
    for attempt in range(_RETRIES):
        try:
            r = requests.get(_API_LATEST, timeout=_FETCH_TIMEOUT, headers=headers)
            r.raise_for_status()
            info = r.json()
            tag = info.get("tag_name") or "latest"
            asset = next((a for a in info.get("assets", []) if a.get("name") == _ASSET_NAME), None)
            if not asset:
                raise RuntimeError(f"release {tag} 里找不到 asset {_ASSET_NAME}")
            d = requests.get(asset.get("browser_download_url", ""), timeout=_DOWNLOAD_TIMEOUT)
            d.raise_for_status()
            return d.content, tag, asset.get("name", _ASSET_NAME)
        except Exception as e:
            last_err = e
            if attempt < _RETRIES - 1:
                time.sleep(_RETRY_SLEEP)
    assert last_err is not None
    raise last_err


async def _do_refresh() -> None:
    """拉最新并落盘(同步/后台两条路径复用)。tmp + replace 原子替换,避免半截文件被下载。"""
    content, tag, name = await run_external(_fetch_latest_sync, timeout=_REFRESH_HARD_TIMEOUT)
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _APK_PATH.with_suffix(".apk.tmp")
    tmp.write_bytes(content)
    tmp.replace(_APK_PATH)
    _write_meta(tag, name, len(content))


def _apk_response() -> FileResponse:
    return FileResponse(_APK_PATH, media_type=APK_MEDIA, filename=_ASSET_NAME)


def _cache_fresh() -> bool:
    meta = _read_meta()
    if not _APK_PATH.exists() or not meta:
        return False
    if (time.time() - meta.get("fetched_at", 0)) >= _TTL:
        return False
    return meta.get("size") == _APK_PATH.stat().st_size


async def _refresh_safe() -> None:
    try:
        await _do_refresh()
    except Exception as e:
        logger.warning(f"APK 后台刷新失败(旧缓存仍可用): {e}")


def _try_acquire_refresh_slot() -> bool:
    """护栏:距上次刷新超过 _REFRESH_GUARD 才允许再刷,防并发请求刷爆 GitHub。"""
    global _last_refresh_at
    if time.time() - _last_refresh_at > _REFRESH_GUARD:
        _last_refresh_at = time.time()
        return True
    return False


async def warm_if_needed() -> None:
    """启动预热(仅 leader 调用):新鲜缓存则跳过,否则拉一次。失败不抛,首请求会再触发。"""
    if _cache_fresh():
        return
    try:
        await _do_refresh()
        logger.info("APK 下载缓存预热完成")
    except Exception as e:
        logger.warning(f"APK 缓存预热失败(不影响启动): {e}")


@router.api_route("/android/quantforge.apk", methods=["GET", "HEAD"])
async def download_android_apk(request: Request, background: BackgroundTasks):
    # 有缓存(无论新旧):直接发本地文件,秒回、不碰 GitHub;过期则后台静默拉新版
    if _APK_PATH.exists():
        if not _cache_fresh() and _try_acquire_refresh_slot():
            background.add_task(_refresh_safe)
        if request.method == "HEAD":
            # HEAD 只回头部(大小/类型/附件名),不传 body
            return Response(headers={
                "content-type": APK_MEDIA,
                "content-disposition": f'attachment; filename="{_ASSET_NAME}"',
                "content-length": str(_APK_PATH.stat().st_size),
            })
        return _apk_response()
    # 无缓存(仅首次部署冷启动):后台预热 + 提示稍后重试;预热完成后即可正常下载
    if _try_acquire_refresh_slot():
        background.add_task(_refresh_safe)
    return Response(
        status_code=503,
        content="正在准备安装包,请几秒后重试",
        media_type="text/plain",
    )


@router.post("/android/refresh")
async def refresh_android_apk():
    """强制刷新缓存。CI 发新版后调用,立即让站点出最新包。"""
    try:
        await _do_refresh()
    except Exception as e:
        return {"ok": False, "error": str(e)}
    m = _read_meta()
    return {"ok": True, "tag": m.get("tag"), "name": m.get("name"), "size": m.get("size")}


@router.get("/android/version")
async def android_version():
    m = _read_meta()
    return {
        "tag": m.get("tag"),
        "name": m.get("name"),
        "size": m.get("size"),
        "fetched_at": m.get("fetched_at"),
        "cached": _APK_PATH.exists(),
    }
