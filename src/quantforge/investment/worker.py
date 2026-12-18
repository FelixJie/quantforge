"""Single independent stock research worker. No order submission or browser dependency."""

import argparse
import asyncio
import os
import time
from pathlib import Path

from . import feeds
from .cn_data import cn_policy, fetch_live
from .cn_service import scan_cn
from .evidence import ingest
from .service import active, external
from .sessions import cn_session, session
from .store import ROOT, backup, connect, get, path, policy, prefs, put, ready, record_status
from .verify import period_reviews, settle


def load_env():
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            k, _, v = line.partition("=")
            if k.strip().isidentifier():
                os.environ.setdefault(k.strip(), v.strip().strip("'\""))


def official(url, symbol, symbols):
    records = list(feeds.feed(feeds.request(url), symbol))
    if not records:
        raise ValueError("No valid dated items")
    for row in records:
        yield row
        if symbol == "MACRO":
            continue
        # A mention by another issuer cannot become a verified company filing.
        for other in feeds.mentions(row["title"], symbols) - {symbol}:
            yield dict(
                row,
                symbol=other,
                kind="mention",
                direction=0,
                facts=dict(row["facts"], issuer=symbol),
            )


def jobs(cfg, symbols, ts, market):
    for name in cfg.sources:
        if name == "cache":
            yield name, "stocks", 300, feeds.cache_quotes
        if name == "daily" and market["last"]:
            # A delisted or removed candidate must not silently disappear from validation.
            # Keep requesting its bars for pending windows without re-adding it to the pool.
            with connect() as db:
                pending = [
                    r[0]
                    for r in db.execute(
                        """SELECT DISTINCT symbol FROM signals s WHERE ts>? AND
                       action IN ('条件满足','评估减仓','评估退出') AND NOT EXISTS
                       (SELECT 1 FROM results r WHERE r.kind IN ('signal','exit')
                        AND r.ref=s.id AND horizon=20)""",
                        (ts - 45 * 86400,),
                    )
                ]
            for s in dict.fromkeys([*symbols, "SPY", *pending]):
                yield name, s, 3600, lambda s=s: feeds.daily(s, market["last"])
        if name == "official":
            for s, url in feeds.FEEDS.items():
                if s in symbols or s == "MACRO":
                    yield (
                        name,
                        s,
                        cfg.refresh_minutes * 60,
                        lambda s=s, url=url: list(official(url, s, symbols)),
                    )
        if name == "alpaca" and market["phase"] in ("盘前", "盘中", "盘后"):
            yield name, "snapshot", 60, lambda: feeds.snapshots(symbols)
        if name == "finnhub":
            for s in symbols:
                yield name, s, cfg.refresh_minutes * 60, lambda s=s: list(feeds.finnhub(s, ts))
        if name == "sec" and ready("sec"):
            yield (
                name,
                "ciks",
                86400,
                lambda: {
                    r["ticker"]: r["cik_str"]
                    for r in feeds.api(
                        "https://www.sec.gov/files/company_tickers.json",
                        {"User-Agent": os.environ["SEC_USER_AGENT"]},
                    ).values()
                },
            )
            with connect() as db:
                ciks = get(db, "ciks", {})
            for s in symbols:
                if s in ciks:
                    yield (
                        name,
                        s,
                        cfg.refresh_minutes * 60,
                        lambda s=s: list(feeds.filings(s, ciks[s])),
                    )
        for a in sorted(cfg.authors, key=lambda a: -a.priority):
            if name == a.platform:
                yield (
                    name,
                    a.handle,
                    max(300, cfg.refresh_minutes * 60 // a.priority),
                    lambda a=a: list(feeds.opinions(a, symbols)),
                )


def collect(fast=False, force=False):
    ts = int(time.time())
    m = session(ts)
    with connect() as db:
        cfg = policy(db)
        symbols = list(dict.fromkeys([h["symbol"] for h in active(db)] + cfg.pool))
        for source in cfg.sources:
            if not ready(source):
                record_status(db, source, ts, "missing", error="未配置服务端凭证")
    counts = {}
    for name, k, interval, func in jobs(cfg, symbols, ts, m):
        if (name in ("cache", "alpaca")) != fast or not ready(name):
            continue
        key = "fetch:" + name + ":" + k
        with connect() as db:
            old = get(db, key, {})
            if old.get("until", 0) > ts and (not force or ts - old.get("ts", 0) < 60):
                if not (name == "daily" and old.get("last") != m["last"] and old.get("ok")):
                    continue
        if name not in ("cache", "alpaca"):
            time.sleep(1.1 if name == "finnhub" else 0.3)
        now = int(time.time())
        status = "ok"
        error = ""
        count = 0
        try:
            data = func()
            with connect() as db:
                if name in ("cache", "alpaca"):
                    if not data:
                        raise ValueError("empty")
                    put(db, "quotes:" + name, data)
                    count = len(data)
                elif name == "daily":
                    put(db, "bars:" + k, data)
                    if data[-1]["datetime"] == m["last"]:
                        put(db, "settled", None)
                    count = len(data)
                    if data[-1]["datetime"] != m["last"]:
                        status = "partial"
                elif k == "ciks":
                    put(db, "ciks", data)
                else:
                    count = ingest(db, data, int(time.time()), cfg)
                    if count:
                        put(db, "dirty", True)
        except Exception as exc:
            status = "failed"
            error = type(exc).__name__
        failures = 0 if status == "ok" else old.get("failures", 0) + 1
        backoff = min(1800, 60 * 2 ** min(5, failures - 1)) if failures else interval
        with connect() as db:
            put(
                db,
                key,
                dict(
                    ts=now, until=now + backoff, failures=failures, ok=not failures, last=m["last"]
                ),
            )
            counts[name] = counts.get(name, 0) + count
            states = [
                get(db, "fetch:" + name + ":" + sub, {})
                for sub in (
                    symbols + ["SPY"]
                    if name == "daily"
                    else list(feeds.FEEDS)
                    if name == "official"
                    else [a.handle for a in cfg.authors if a.platform == name]
                    if name in ("x", "reddit", "youtube")
                    else symbols
                    if name in ("finnhub", "sec")
                    else [k]
                )
            ]
            if any(r.get("failures") for r in states) and status == "ok":
                status = "partial"
            record_status(db, name, now, status, counts[name], error)
            if status != "ok" or name == "daily":
                put(db, "dirty", True)


async def dispatch():
    from quantforge.notification.email_sender import EmailNotifier
    from quantforge.notification.telegram import TelegramNotifier

    ts = int(time.time())
    with connect() as db:
        rows = list(
            db.execute(
                """SELECT d.*,n.user,n.topic,n.ts FROM deliveries d JOIN notices n ON d.notice=n.id
                           WHERE d.status='pending' AND d.due<=? LIMIT 8""",
                (ts,),
            )
        )
    for r in rows:
        channel = r["channel"]
        with connect() as db:
            enabled = external(r["user"]) and getattr(prefs(db, r["user"]), channel)
        status = "cancelled"
        if enabled and ts - r["ts"] < 1800:
            notifier = TelegramNotifier() if channel == "telegram" else EmailNotifier()
            result = await notifier.send(
                "Stock Trade AI · 研究提醒",
                r["topic"] + "。请登录指挥中心复核最新数据，需人工确认。",
            )
            status = "sent" if result.success else ("pending" if r["attempts"] < 3 else "failed")
        with connect() as db:
            db.execute(
                "UPDATE deliveries SET attempts=attempts+1,status=?,due=? WHERE channel=? AND notice=?",
                (status, ts + 60 * 2 ** r["attempts"], channel, r["notice"]),
            )


def tick():
    ts = int(time.time())
    market = cn_session(ts)
    with connect() as db:
        cfg = cn_policy(db)
        pool = [c["symbol"] for c in get(db, "board", {}).get("cards", [])]
        symbols = sorted(set(pool + cfg.pool + [h["symbol"] for h in active(db)]))
    # Do not wait on a remote quote while holding the ledger write lock.
    quotes = {}
    if "live" in cfg.sources and market["phase"] == "盘中":
        try:
            quotes = fetch_live(symbols)
        except Exception:
            quotes = {}
    ts = int(time.time())
    m = cn_session(ts)
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        cfg = cn_policy(db)
        put(db, "quotes:live", quotes)
        if "live" in cfg.sources:
            n = sum(0 <= ts - q["ts"] <= 120 for q in quotes.values())
            status = (
                "idle"
                if m["phase"] != "盘中"
                else "ok"
                if n == len(symbols)
                else "partial"
                if n
                else "failed"
            )
            record_status(db, "live", ts, status, n)
        scan_cn(db, cfg, ts, scheduled=True)
        if m["last"] and get(db, "settled") != m["last"]:
            settle(db, cfg, ts, m["last"])
            put(db, "settled", m["last"])
        period_reviews(db, m, ts)
        put(db, "dirty", False)
        record_status(db, "worker", ts, "ok", len(symbols))
    asyncio.run(dispatch())


def loop():
    last = 0
    while True:
        try:
            with connect() as db:
                force = get(db, "refresh", False) or get(db, "dirty", False)
                if force:
                    put(db, "refresh", False)
            if time.monotonic() - last >= 60 or force or not last:
                tick()
                last = time.monotonic()
        except Exception as exc:
            print("worker:", type(exc).__name__, flush=True)
        time.sleep(5)


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--once", action="store_true")
    args.add_argument("--backup", type=Path)
    opts = args.parse_args()
    load_env()
    if opts.backup:
        backup(opts.backup)
        return
    with connect():
        pass
    import fcntl

    with path().with_suffix(".db.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if opts.once:
            tick()
        else:
            loop()


if __name__ == "__main__":
    main()
