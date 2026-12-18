"""通用联网搜索 -- 直接抓必应(bing)搜索结果页,免费、无需 API key。

为 AI 对话「查询外网」开关提供 ChatGPT 式通用联网搜索:用用户问题搜全网,
把结果标题+摘要+链接拼进 system prompt,让模型基于真实网页内容作答
(政策/宏观/行业/个股均可搜)。

为什么是必应而非百度
====================
cn.bing.com 国内可直连、完全免费、无需 key;百度搜索结果页反爬严(频繁出
验证页),直接 requests 抓不稳。必应对低频抓取(对话场景,用户主动勾选才
触发)稳定可用。结果用 BeautifulSoup 解析(项目已依赖 bs4)。

结果块 HTML 结构(必应 SERP)
============================
  <li class="b_algo">
    <h2><a href="外部直链">标题</a></h2>
    <div class="b_caption"><p class="b_lineclamp2">摘要</p></div>
  </li>
结构可能随必应改版变化,解析做多选择器容错 + 异常兜底(chat 侧静默降级)。
"""

from __future__ import annotations

import threading
import time
from urllib.parse import quote, urlparse

import requests
from bs4 import BeautifulSoup
from loguru import logger

_BASE = "https://cn.bing.com/search"
_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
_TIMEOUT = 10.0

# 进程级 TTL 缓存:对话场景常连续问相似问题/刷新重发,缓存可降请求量 +
# 减轻必应反爬风险。query 语义短期内不变,5 分钟足够。
_CACHE: dict[str, tuple[float, list[dict]]] = {}
_CACHE_TTL = 300.0
_CACHE_LOCK = threading.Lock()
_CACHE_MAX = 200   # 条目上限,超出丢最旧的一半


class WebSearchError(Exception):
    """联网搜索失败(网络/HTTP/解析得 0 条)。调用方应静默降级。"""


def _parse(html: str) -> list[dict]:
    """bs4 解析必应 SERP -> [{title,url,snippet,site,date}]。

    date 必应 HTML 无独立字段,留空(摘要文本常自带「3 天前」等时效词,
    LLM 可理解)。snippet 取 b_caption 下的 p,回退 li 下首个 p。
    """
    soup = BeautifulSoup(html, "html.parser")
    out: list[dict] = []
    for li in soup.find_all("li", class_="b_algo"):
        h2 = li.find("h2")
        a = h2.find("a") if h2 else None
        if not a:
            continue
        title = a.get_text(strip=True)
        link = (a.get("href") or "").strip()
        if not title or not link:
            continue
        snip = ""
        cap = li.find(class_="b_caption")
        if cap:
            p = cap.find("p")
            if p:
                snip = p.get_text(" ", strip=True)
        if not snip:
            p = li.find("p")
            if p:
                snip = p.get_text(" ", strip=True)
        site = urlparse(link).netloc.replace("www.", "")
        out.append({"title": title, "url": link, "snippet": snip,
                    "site": site, "date": ""})
    return out


def search(query: str, count: int = 8, timeout: float | None = None) -> list[dict]:
    """用必应搜索 query,返回归一化结果列表(最多 count 条)。

    Args:
        query: 搜索词(支持自然语言)。
        count: 返回条数上限(必应单页最多 ~10 条)。
        timeout: 请求超时秒;None 用默认 10s。

    Returns:
        [{"title","url","snippet","site","date"}, ...]  按必应排序。

    Raises:
        WebSearchError: 空 query / 网络错 / HTTP 非 200 / 解析得 0 条
            (改版/验证页/被限流)。调用方 catch 后静默降级。
    """
    q = (query or "").strip()
    if not q:
        raise WebSearchError("empty query")

    # 缓存命中 -> 直接截断返回(省一次请求 + 降反爬风险)
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _CACHE.get(q)
        if hit and now - hit[0] < _CACHE_TTL:
            return hit[1][:count]

    url = f"{_BASE}?q={quote(q)}&count=10&setlang=zh-CN"
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": _UA, "Accept-Language": "zh-CN"},
            timeout=timeout or _TIMEOUT,
        )
    except requests.RequestException as e:
        raise WebSearchError(f"network error: {type(e).__name__}: {e}") from e

    if resp.status_code != 200:
        raise WebSearchError(f"http {resp.status_code}: {resp.text[:120]}")

    results = _parse(resp.text)
    if not results:
        # 多半是必应改版/出验证页/被限流 -- 抛错让 chat 降级,日志带 html 长度便于排查
        raise WebSearchError(f"no results parsed (html len={len(resp.text)})")

    with _CACHE_LOCK:
        _CACHE[q] = (now, results)
        if len(_CACHE) > _CACHE_MAX:
            stale = sorted(_CACHE.items(), key=lambda kv: kv[1][0])
            for k, _ in stale[: _CACHE_MAX // 2]:
                _CACHE.pop(k, None)

    logger.debug(f"web_search: {len(results)} results for {q!r}")
    return results[:count]
