"""Fixed HTTPS destinations only. Provider data never chooses the request URL."""

import html
import json
import math
import os
import re
import sqlite3
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urlunsplit

import requests

from quantforge.data.feed.global_stock import parse_sina_us_kline

from .sessions import day
from .store import ROOT, digest

FEEDS = {
    "MACRO": "https://www.federalreserve.gov/feeds/press_all.xml",
    "AAPL": "https://www.apple.com/newsroom/rss-feed.rss",
    "AMD": "https://ir.amd.com/news-events/press-releases/rss",
}
BARS = (
    "https://stock.finance.sina.com.cn/usstock/api/jsonp.php/var/US_MinKService.getDailyK?symbol="
)
BULL = r"raises? (?:its )?(?:guidance|outlook)|beats?\b|record (?:revenue|profit)|upgrad(?:ed?|es)|bullish|outperform|超预期|看多|上调|扭亏|增持|盈利增长"
BEAR = r"cuts? (?:its )?(?:guidance|outlook)|miss(?:ed|es)?\b|downgrad(?:ed?|es)|bearish|underperform|bankruptcy|fraud|下调|看空|不及预期|亏损|减持|退市"
RUMOR = r"rumou?r|reportedly|unconfirmed|传闻|据传|未经证实"
PROMO = r"#ad\b|sponsored|paid partnership|广告|推广|商业合作"
COMPANIES = {
    "nvidia": "NVDA",
    "micron": "MU",
    "advanced micro devices": "AMD",
    "apple": "AAPL",
    "microsoft": "MSFT",
    "broadcom": "AVGO",
    "tesla": "TSLA",
    "amazon": "AMZN",
    "tsmc": "TSM",
    "intel": "INTC",
    "palantir": "PLTR",
    "qualcomm": "QCOM",
    "oracle": "ORCL",
}


def mentions(text, symbols):
    codes = set(re.findall(r"(?<!\w)\$?([A-Z]{2,6})(?!\w)", text))
    codes.update(re.findall(r"\$([A-Z])\b", text))
    codes.update(s for k, s in COMPANIES.items() if re.search(r"\b" + k + r"\b", text, re.I))
    return codes.intersection(symbols)


def request(url, headers=None, params=None):
    with requests.get(
        url, headers=headers, params=params, timeout=(4, 8), allow_redirects=False, stream=True
    ) as r:
        if r.status_code != 200:
            raise ValueError(f"HTTP {r.status_code}")
        buf = bytearray()
        for part in r.iter_content(65536):
            buf.extend(part)
            if len(buf) > 6000000:
                raise ValueError("response size")
        return bytes(buf)


def api(*args, **kwargs):
    return json.loads(request(*args, **kwargs))


def stamp(raw):
    if isinstance(raw, (int, float)):
        return int(raw)
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        dt = parsedate_to_datetime(raw)
    if not dt.tzinfo:
        raise ValueError("timezone required")
    return int(dt.timestamp())


def clean(s):
    return " ".join(re.sub(r"<[^>]*>", " ", html.unescape(str(s or ""))).split())


def safe_link(url):
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or "\\" in url
        or re.search(r"[\x00-\x20]", url)
    ):
        raise ValueError("invalid link")
    return urlunsplit(parts._replace(fragment=""))


def item(symbol, source, kind, url, title, body, published, author="", facts=None):
    title = clean(title)[:500]
    body = clean(body)[:12000]
    if not title:
        raise ValueError("title required")
    text = title + " " + body[:800]
    pos = bool(re.search(BULL, text, re.I))
    neg = bool(re.search(BEAR, text, re.I))
    direction = int(pos) - int(neg)
    details = dict(facts or {})
    details.update(
        rumor=bool(re.search(RUMOR, text, re.I)), promo=bool(re.search(PROMO, text, re.I))
    )
    if details["rumor"] or details["promo"]:
        direction = 0
    # Reposted URLs and normalized headlines are additional independent dedupe keys at aggregation.
    links = re.findall(r"https://(?!t\.co/)[\w./-]+", text)
    normalized = re.sub(r"^(?:rt @[\w.-]+:|转发[:：])\s*", "", title.lower())
    normalized = re.sub(r"https?://\S+|[^\w\u4e00-\u9fff]", "", normalized)
    return dict(
        symbol=symbol,
        source=source,
        kind=kind,
        url=safe_link(url),
        title=title,
        body=body,
        published=stamp(published),
        author=author,
        direction=direction,
        cluster=digest(links[0] if links else normalized),
        facts=details,
        model="rules-1",
    )


def feed(xml, symbol, source="official", author=""):
    if b"<!DOCTYPE" in xml.upper():
        raise ValueError("unsupported XML")
    root = ET.fromstring(xml)
    for el in root.iter():
        el.tag = el.tag.split("}")[-1]
    nodes = root.findall(".//item") + root.findall(".//entry")
    if not nodes:
        raise ValueError("no feed items")
    for el in nodes:

        def get(name):
            return el.findtext(name) or ""

        link = el.find("link")
        if link is None:
            continue
        url = link.get("href") or link.text or ""
        try:
            yield item(
                symbol,
                source,
                "opinion" if author else "official",
                url,
                get("title"),
                get("description") or get("summary") or get("content"),
                get("published") or get("pubDate") or get("updated"),
                author,
            )
        except (TypeError, ValueError, OverflowError):
            continue


def cache_quotes():
    with sqlite3.connect(f"file:{ROOT}/data/cache.db?mode=ro", uri=True) as db:
        row = db.execute(
            "SELECT payload,fetched_at FROM cache_entries WHERE key='us_map:stocks:v2'"
        ).fetchone()
    if not row:
        return {}
    return {
        q["etf"]: dict(
            price=q["close"],
            change=q["change_pct"],
            date=q["trade_date"],
            ts=None,
            source="工作台 · 美股映射",
            url="/us-map",
            fetched=row[1],
        )
        for group in json.loads(row[0])["leaders"]
        for q in group["us"]
        if valid(q.get("close")) and q.get("trade_date")
    }


def valid(x):
    return isinstance(x, (float, int)) and math.isfinite(x) and 0 < x < 1e15


def daily(symbol, last):
    rows = parse_sina_us_kline(request(BARS + symbol).decode())
    data = {}
    for r in rows[-200:]:
        if not all(valid(r[k]) for k in ("open", "close", "high", "low", "volume")):
            continue
        if r["low"] > min(r["open"], r["close"]) or r["high"] < max(r["open"], r["close"]):
            continue
        if last and r["datetime"] <= last:
            data[r["datetime"]] = r
    if not data:
        raise ValueError("missing bars")
    return [data[k] for k in sorted(data)]


def snapshots(symbols):
    h = {
        "APCA-API-KEY-ID": os.environ["APCA_API_KEY_ID"],
        "APCA-API-SECRET-KEY": os.environ["APCA_API_SECRET_KEY"],
    }
    url = "https://data.alpaca.markets/v2/stocks/snapshots"
    payload = api(
        url, headers=h, params={"symbols": ",".join(symbols), "feed": os.getenv("ST3_FEED", "iex")}
    )
    out = {}
    for s, row in payload.items():
        trade = (row or {}).get("latestTrade") or {}
        prev = ((row or {}).get("prevDailyBar") or {}).get("c")
        if s not in symbols or not valid(trade.get("p")) or not valid(prev):
            continue
        t = stamp(trade["t"])
        out[s] = dict(
            price=trade["p"],
            change=round((trade["p"] / prev - 1) * 100, 2),
            date=day(t),
            ts=t,
            source="Alpaca · " + os.getenv("ST3_FEED", "iex").upper(),
            url=url + "?symbols=" + s,
        )
    if not out:
        raise ValueError("no quotes")
    return out


def finnhub(s, ts):
    headers = {"X-Finnhub-Token": os.environ["FINNHUB_API_KEY"]}
    url = "https://finnhub.io/api/v1/"
    for row in api(
        url + "company-news", headers, {"symbol": s, "from": day(ts - 7 * 86400), "to": day(ts)}
    )[:40]:
        try:
            yield item(
                s,
                "finnhub",
                "media",
                row["url"],
                row["headline"],
                row.get("summary"),
                row["datetime"],
                row.get("source", ""),
            )
        except (KeyError, ValueError):
            continue
    time.sleep(1.1)
    for r in api(url + "stock/earnings", headers, {"symbol": s, "limit": 1}):
        if r.get("actual") is None or r.get("estimate") is None:
            continue
        # Finnhub period is fiscal period-end, NOT publication date. Availability starts now.
        yield item(
            s,
            "finnhub",
            "earnings",
            "https://finnhub.io/stock/" + s,
            f"{s} · {r['period']} EPS {r['actual']} / 一致预期 {r['estimate']}",
            "首次采集时间，非财报披露时间",
            ts,
            facts=dict(actual=r["actual"], estimate=r["estimate"], period=r["period"]),
        )


def filings(s, cik):
    h = {"User-Agent": os.environ["SEC_USER_AGENT"]}
    recent = api(f"https://data.sec.gov/submissions/CIK{int(cik):010}.json", h)["filings"]["recent"]
    for i, form in enumerate(recent["form"][:30]):
        if form not in ("8-K", "10-K", "10-Q", "6-K", "20-F", "4"):
            continue
        accession = recent["accessionNumber"][i].replace("-", "")
        url = (
            f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession}/"
            + recent["primaryDocument"][i]
        )
        yield item(
            s,
            "sec",
            "official",
            url,
            f"{s} · {form} · {recent['filingDate'][i]}",
            recent["primaryDocDescription"][i],
            recent["acceptanceDateTime"][i],
            facts={"form": form},
        )


def opinions(a, symbols):
    handle = a.handle
    who = a.platform + ":" + handle
    if a.platform == "x":
        data = api(
            "https://api.x.com/2/tweets/search/recent",
            {"Authorization": "Bearer " + os.environ["X_BEARER_TOKEN"]},
            {
                "query": f"from:{handle} -is:retweet",
                "tweet.fields": "created_at",
                "max_results": 20,
            },
        )
        if "errors" in data:
            raise ValueError("provider")
        rows = [
            item(
                "",
                "x",
                "opinion",
                f"https://x.com/{handle}/status/{r['id']}",
                r["text"][:180],
                r["text"],
                r["created_at"],
                who,
            )
            for r in data.get("data", [])
        ]
    elif a.platform == "reddit":
        data = api(
            f"https://oauth.reddit.com/user/{handle}/submitted",
            {
                "Authorization": "Bearer " + os.environ["REDDIT_ACCESS_TOKEN"],
                "User-Agent": os.environ["REDDIT_USER_AGENT"],
            },
            {"limit": 25},
        )
        rows = [
            item(
                "",
                "reddit",
                "opinion",
                "https://www.reddit.com" + r["permalink"],
                r["title"],
                r["selftext"],
                r["created_utc"],
                who,
            )
            for entry in data["data"]["children"]
            if (r := entry["data"])
        ]
    else:
        rows = feed(
            request("https://www.youtube.com/feeds/videos.xml", params={"channel_id": handle}),
            "",
            "youtube",
            who,
        )
    for r in rows:
        for ticker in mentions(r["title"] + " " + r["body"], symbols):
            yield dict(r, symbol=ticker, facts=r["facts"].copy())
