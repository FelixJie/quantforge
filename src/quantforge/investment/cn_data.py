"""Read domestic market data without modifying the original quote/watchlist database."""

import json
import math
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from statistics import mean, median
from typing import Annotated

from pydantic import Field, StringConstraints, model_validator

from .feeds import valid
from .sessions import CN, cn_session, session
from .store import ROOT, Holding, Input, get

PATTERN = r"^(?:60[0135]|688|00[0123]|30[01])[0-9]{3}$"
Code = Annotated[str, StringConstraints(strip_whitespace=True, pattern=PATTERN)]
BENCH = "SH000001"
INDICES = {"SH000001": "上证指数", "SZ399001": "深证成指", "SZ399006": "创业板指"}
SOURCES = {
    "daily": "工作台 · 沪深日线",
    "live": "腾讯 · 带时间戳报价",
    "mapping": "产业链 · 外盘映射",
}
WEIGHTS = dict(trend=30, volume=20, relative=20, location=20, strength=10)


class CNPolicy(Input):
    pool: list[Code] = Field(
        default_factory=lambda: (
            "300308 300502 601138 002463 000977 688256 002371 688981 603986 002475 "
            "300750 002594 300274 600900 601899 600547 600519 000858 600036 601318 "
            "600030 600276 300760 000333 601166 600031 601088 601857 600406 002230"
        ).split(),
        min_length=1,
        max_length=60,
    )
    active_count: int = Field(20, ge=0, le=60)
    sources: list[str] = Field(default_factory=lambda: list(SOURCES))
    weights: dict[str, int] = Field(default_factory=lambda: WEIGHTS.copy())
    threshold: int = Field(70, ge=50, le=95)
    max_gain: float = Field(5, ge=1, le=9)
    max_risk: float = Field(8, ge=2, le=15)
    min_volume_ratio: float = Field(1.05, ge=1, le=3)
    fee_bps: float = Field(5, ge=0, le=100)
    slip_bps: float = Field(5, ge=0, le=200)

    @model_validator(mode="after")
    def check(self):
        if (
            set(self.weights) != set(WEIGHTS)
            or sum(self.weights.values()) != 100
            or min(self.weights.values()) < 0
        ):
            raise ValueError("五项非负权重之和必须为 100")
        if len(self.pool) != len(set(self.pool)):
            raise ValueError("股票池代码重复")
        if (
            "daily" not in self.sources
            or set(self.sources) - SOURCES.keys()
            or len(self.sources) != len(set(self.sources))
        ):
            raise ValueError("必须启用日线，不能重复或填写未知来源")
        return self


class CNHolding(Holding):
    symbol: Code
    shares: int = Field(gt=0, le=10**10)
    bought_today: bool = False


def cn_policy(db):
    return CNPolicy.model_validate(get(db, "policy", {}))


def cache():
    path = Path(os.getenv("ST3_CACHE_DB", ROOT / "data/cache.db"))
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
    conn.row_factory = sqlite3.Row
    return closing(conn)


def load_bars(conn, symbol, last):
    if not last:
        return []
    rows = conn.execute(
        """SELECT date AS datetime,open,close,low,high,volume FROM stock_kline
           WHERE period='day' AND code=? AND date<=? ORDER BY date DESC LIMIT 260""",
        (symbol, last),
    )
    return [
        dict(r)
        for r in rows
        if all(valid(r[k]) for k in ("open", "close", "high", "low", "volume"))
        and r["low"] <= min(r["open"], r["close"]) <= max(r["open"], r["close"]) <= r["high"]
    ][::-1]


def lookup(conn, query):
    rows = conn.execute(
        """SELECT code,name FROM stock_meta WHERE instr(code,?) OR instr(name,?)
           ORDER BY code=? DESC, name=? DESC, code""",
        (query, query, query, query),
    )
    return [dict(r) for r in rows if re.fullmatch(PATTERN, r["code"])][:15]


def context(conn, cfg, ts):
    # The DB's updated_at records the poll, not the trade. Never treat it as a live quote.
    stocks = {}
    for r in conn.execute("""SELECT q.code,q.name,q.price,q.turnover,q.change_pct,q.updated_at,
              s.board FROM stock_quote q LEFT JOIN sector_constituents s
              ON s.code=q.code AND s.kind='sw_industry'
              WHERE q.price>0 ORDER BY q.turnover DESC"""):
        if re.fullmatch(PATTERN, r["code"]):
            stocks[r["code"]] = dict(r)
    last = cn_session(ts)["last"]
    movers = [
        s
        for s, r in stocks.items()
        if last
        and (r["updated_at"] or "")[:10] >= last
        and valid(r["turnover"])
        and not risky(r["name"])
    ]
    mapped = {}
    if "mapping" in cfg.sources:
        try:
            row = conn.execute(
                "SELECT payload,fetched_at FROM cache_entries WHERE key='us_map:stocks:v2'"
            ).fetchone()
            if row:
                mapped = mappings(json.loads(row[0]), row[1], ts)
        except (sqlite3.Error, ValueError, TypeError, AttributeError, KeyError, OverflowError):
            pass  # A broken secondary source must not block domestic data.
    return dict(
        stocks=stocks,
        pool=list(dict.fromkeys(cfg.pool + movers[: cfg.active_count])),
        mapped=mapped,
    )


def risky(name):
    return not name or bool(re.search(r"ST|退|^[NC]|^XD|^XR|^DR", name.upper()))


def mappings(payload, fetched, ts):
    dt = datetime.fromisoformat(fetched)
    when = int((dt if dt.tzinfo else dt.replace(tzinfo=CN)).timestamp())
    if not 0 <= ts - when < 4 * 86400:
        return {}
    us = session(ts)
    expected = us["day"] if us["phase"] == "盘中" else us["last"]
    if not expected or (payload.get("is_live") and us["phase"] != "盘中"):
        return {}
    by_stock = {}
    for group in payload["leaders"]:
        changes = [
            q["change_pct"]
            for q in group["us"]
            if q.get("trade_date") == expected
            and isinstance(q.get("change_pct"), (int, float))
            and math.isfinite(q["change_pct"])
        ]
        if not changes:
            continue
        for item in group["a_stocks"]:
            link = dict(
                name=group["name"],
                theme=group["group"],
                reason=item["reason"],
                change=round(mean(changes), 2),
                date=expected,
                fetched=when,
                intraday=bool(payload.get("is_live") or us["phase"] == "盘中"),
            )
            by_stock.setdefault(item["code"], []).append(link)
    return by_stock


def fetch_live(symbols):
    from quantforge.data.feed.mootdx_feed import _tencent_quote

    out = {}
    for i in range(0, len(symbols), 70):
        for code, r in _tencent_quote(symbols[i : i + 70], https_only=True).items():
            try:
                dt = datetime.strptime(r["quote_time"], "%Y%m%d%H%M%S").replace(tzinfo=CN)
                if not all(
                    valid(r[k])
                    for k in ("price", "last_close", "open", "amount_wan", "low", "high")
                ):
                    continue
                if not r["low"] <= r["price"] <= r["high"] or not all(
                    valid(r[k]) for k in ("limit_up", "limit_down")
                ):
                    continue
                out[code] = dict(
                    price=r["price"],
                    date=dt.date().isoformat(),
                    ts=int(dt.timestamp()),
                    change=round((r["price"] / r["last_close"] - 1) * 100, 2),
                    prev=r["last_close"],
                    limit_up=r["limit_up"],
                    limit_down=r["limit_down"],
                    name=r["name"],
                )
            except (KeyError, ValueError, TypeError):
                continue
    return out


def quote(code, bars, live, market, ts):
    url = "/stock/" + code
    if (
        live
        and market["phase"] == "盘中"
        and 0 <= ts - live["ts"] <= 120
        and live["date"] == market["day"]
        and cn_session(live["ts"])["phase"] == "盘中"
    ):
        return dict(live, source="腾讯 · 盘中行情", live=True, usable=True, url=url)
    if not bars:
        return None
    b = bars[-1]
    return dict(
        price=b["close"],
        date=b["datetime"],
        source="工作台 · 日线收盘",
        url=url,
        change=round((b["close"] / bars[-2]["close"] - 1) * 100, 2) if len(bars) > 1 else None,
        ts=None,
        live=False,
        usable=b["datetime"] == market["last"] and market["phase"] in ("盘后", "盘前", "休市"),
    )


def volume_consistent(bars):
    # The original cache mixes Tencent lots and Sina shares. A 100x jump is not a breakout.
    volumes = [r["volume"] for r in bars]
    typical = median(volumes)
    return all(typical / 20 <= v <= typical * 20 for v in volumes)
