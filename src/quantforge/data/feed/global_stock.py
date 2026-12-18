"""global-stock-data 数据源接入:新浪美股行情 + 美股日 K(腾讯主源的双源兜底)。

来自 simonlin1212/global-stock-data(零鉴权美股/港股数据工具集)。原 skill
12 层中,Yahoo chart 与东财 push2 在大陆(本地 + 生产服务器 2026-08-26 双端
实测)均不可达,故只 vendor 实测可用的新浪系两层:

- 美股批量实时行情(hq.sinajs.cn list=gb_xxx):美股/美指($dji)/美股 ETF
  同一接口,一次请求批量返回,GBK 报文,时间戳为北京时间(转美东取交易日)。
- 美股日 K(US_MinKService.getDailyK):返回 1984 年起的全量历史(JSONP),
  取尾部 count 根;**不复权**,仅作腾讯 usfqkline 挂掉时的兜底。

解析器均为纯函数(报文进、结构出),网络函数薄封装,单测不联网
(同 us_sectors.parse_tencent_quotes 模式)。
"""

from __future__ import annotations

import json
import re
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def _http_get(url: str, decode: str = "utf-8") -> str:
    req = urllib.request.Request(url, headers={
        "User-Agent": _UA, "Referer": "https://finance.sina.com.cn/"})
    with urllib.request.urlopen(req, timeout=12) as resp:
        return resp.read().decode(decode, "replace")


def _beijing_to_et_date(ts: str) -> str:
    """新浪北京时间戳(如 2026-08-26 09:39:51)转美东日期。

    涨跌幅对应的美股交易日 = 最后成交的美东日期。北京时间 09:39 =
    美东前一日晚 21:39(盘后),北京时间凌晨 04:20 = 美东前一日 16:20(刚
    收盘),两者都落在同一美东交易日。周末时间戳停在周五,与腾讯行为一致。
    """
    try:
        dt = datetime.strptime(ts.strip(), "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=ZoneInfo("Asia/Shanghai"))
        return dt.astimezone(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
    except ValueError:
        return ""


def parse_sina_us_quotes(text: str) -> dict[str, dict]:
    """解析新浪 gb_ 批量行情报文(GBK 解码后)。纯函数,供单测。

    关键字段下标:0=名称 1=现价 2=涨跌幅% 3=北京时间戳 26=昨收
    (现价-涨跌额=昨收,实测自洽)。美股/美指($dji)/ETF 报文同构。
    输出与 us_sectors.parse_tencent_quotes 同构(etf 字段即代码),可直接
    互换兜底。缺失的代码新浪直接不返回该行,解析自然跳过。
    """
    out: dict[str, dict] = {}
    for m in re.finditer(r'hq_str_gb_([A-Za-z0-9._$]+)="([^"]*)"', text):
        ticker, payload = m.group(1), m.group(2)
        fields = payload.split(",")
        if len(fields) < 27:
            continue
        try:
            close = float(fields[1])
            prev = float(fields[26])
        except (ValueError, IndexError):
            continue
        try:
            change_pct = float(fields[2])
        except ValueError:
            change_pct = round((close - prev) / prev * 100, 2) if prev else 0.0
        key = ticker.upper()
        out[key] = {
            "etf": key,               # 复用 parse_tencent_quotes 的字段名
            "name": fields[0],
            "close": close,
            "prev_close": prev,
            "change_pct": change_pct,
            "trade_date": _beijing_to_et_date(fields[3]),
        }
    return out


def us_quotes_sina(tickers: list[str]) -> dict[str, dict]:
    """新浪 gb_ 批量拉美股行情(美股/美指 $xxx/ETF 同接口)。

    返回 {TICKER: quote},quote 结构与 us_sectors.parse_tencent_quotes
    输出同构。整批一次请求(65 只龙头约 600 字符 URL,hq.sinajs.cn 批量
    能力远大于此);任一代码无数据时该行缺失,调用方按需兜底。
    """
    tickers = [str(t).strip().upper() for t in tickers if t and str(t).strip()]
    if not tickers:
        return {}
    url = "https://hq.sinajs.cn/list=" + ",".join(f"gb_{t.lower()}" for t in tickers)
    return parse_sina_us_quotes(_http_get(url, decode="gbk"))


def parse_sina_us_kline(text: str) -> list[dict]:
    """解析新浪美股日K JSONP 报文(var([{...},...]);)。纯函数,供单测。

    行字段 d/o/h/l/c/v = 日期/开/高/低/收/量(股)。返回结构与
    market.py _tencent_kline 同构(datetime/open/close/high/low/volume)。
    无数据时新浪返回 var(null);,正则不命中返回空表。
    """
    m = re.search(r"\((\[.+\])\)", text, re.S)
    if not m:
        return []
    try:
        rows = json.loads(m.group(1))
    except json.JSONDecodeError:
        return []
    out: list[dict] = []
    for r in rows or []:
        try:
            out.append({
                "datetime": r["d"],
                "open": float(r["o"]), "close": float(r["c"]),
                "high": float(r["h"]), "low": float(r["l"]),
                "volume": float(r["v"]),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return out


def us_kline_sina(ticker: str, count: int = 320) -> list[dict]:
    """新浪美股日 K(腾讯 usfqkline 挂掉时的兜底)。

    接口返回 1984 年起全量历史(num 参数实测被忽略),本地取尾部 count 根。
    ⚠️ **不复权**原始价:拆分日(如 AAPL 2020-08 四拆一)与腾讯 qfq 序列
    混存会在拼接处跳空;仅作兜底,常态走腾讯前复权。指数($dji 等)该接口
    无数据,返回空表(指数K线维持腾讯单源现状)。
    """
    t = str(ticker).strip().upper()
    if not t or t.startswith("$"):
        return []
    url = ("https://stock.finance.sina.com.cn/usstock/api/jsonp.php/var/"
           f"US_MinKService.getDailyK?symbol={t}")
    rows = parse_sina_us_kline(_http_get(url))
    return rows[-count:] if count > 0 else rows
