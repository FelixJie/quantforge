"""Public scans and private position reviews share market inputs, never user data."""

import sqlite3
import time
from collections import defaultdict

from .cn_data import BENCH, INDICES, cache, context, fetch_live, load_bars
from .cn_engine import assess, position
from .service import active, alert, external, report, snapshot
from .sessions import cn_session
from .store import digest, get, prefs, put, record_status

ORDER = ["条件满足", "次日关注", "等待确认", "等回调", "等企稳", "不追高", "风险过高", "暂停判断"]
RISK = ["评估退出", "评估减仓", "重新评估"]


def rank(c):
    return ORDER.index(c["action"]), len(c["conditions"]), -(c["score"] or 0), c["symbol"]


def read_context(cfg, ts, symbols):
    m = cn_session(ts)
    with cache() as conn:
        ctx = context(conn, cfg, ts)
        bars = {
            s: load_bars(conn, s, m["last"]) for s in set(ctx["pool"]) | set(symbols) | set(INDICES)
        }
    return m, ctx, bars


def indices(bars, market):
    out = []
    for s, name in INDICES.items():
        series = bars.get(s, [])
        if len(series) < 2 or series[-1]["datetime"] != market["last"]:
            continue
        price = series[-1]["close"]
        out.append(
            dict(
                symbol=s,
                name=name,
                price=price,
                date=series[-1]["datetime"],
                change=round((price / series[-2]["close"] - 1) * 100, 2),
                trail=[b["close"] for b in series[-25:]],
            )
        )
    return out


def scan_cn(db, cfg, ts, *, scheduled=False):
    holdings = active(db)
    users = {r[0][6:] for r in db.execute("SELECT key FROM state WHERE key LIKE 'prefs:%'")}
    users.update(h["user"] for h in holdings)
    held = defaultdict(list)
    private = {h["symbol"] for h in holdings}
    pending = {
        r[0]
        for r in db.execute(
            """SELECT DISTINCT symbol FROM signals s WHERE ts>? AND
            action IN ('条件满足','评估减仓','评估退出') AND NOT EXISTS
            (SELECT 1 FROM results r WHERE r.ref=s.id AND kind IN ('signal','exit') AND horizon=20)""",
            (ts - 60 * 86400,),
        )
    }
    try:
        m, ctx, bars = read_context(cfg, ts, private | pending)
    except (OSError, sqlite3.Error):
        record_status(db, "daily", ts, "failed", error="工作台行情库不可用")
        m = cn_session(ts)
        ctx = dict(pool=cfg.pool, stocks={}, mapped={})
        bars = {}
    else:
        n = sum(bool(bars[s] and bars[s][-1]["datetime"] == m["last"]) for s in ctx["pool"])
        record_status(
            db, "daily", ts, "ok" if n == len(ctx["pool"]) else "partial" if n else "failed", n
        )
    if "mapping" in cfg.sources:
        count = len(ctx["mapped"])
        record_status(db, "mapping", ts, "ok" if count else "partial", count)
    quotes = get(db, "quotes:live", {}) if "live" in cfg.sources else {}
    for code, series in bars.items():
        fingerprint = digest(series)
        if series and get(db, "hash:" + code) != fingerprint:
            put(db, "bars:" + code, series)
            put(db, "hash:" + code, fingerprint)
            put(db, "settled", None)
    pool = []
    for s in sorted(set(ctx["pool"]) | private):
        series = bars.get(s, [])
        c = assess(
            s,
            ctx["stocks"].get(s, {}),
            series,
            bars.get(BENCH, []),
            quotes.get(s),
            ctx["mapped"].get(s, []),
            cfg,
            m,
            ts,
        )
        if s in ctx["pool"]:
            if snapshot(db, "", c, ts, cfg, series):
                for uid in users:
                    alert(db, uid, c, ts)
            pool.append(c)
        for h in holdings:
            if h["symbol"] == s:
                uid = h["user"]
                pos = position(c, h, ts)
                if snapshot(db, uid, pos, ts, cfg, series):
                    alert(db, uid, pos, ts)
                held[uid].append(pos)
    pool.sort(key=rank)
    put(
        db,
        "board",
        dict(
            ts=ts, cards=pool, market=m, policy=digest(cfg.model_dump()), indices=indices(bars, m)
        ),
    )
    for uid in users:
        put(
            db,
            "positions:" + uid,
            sorted(held[uid], key=lambda p: RISK.index(p["action"]) if p["action"] in RISK else 3),
        )
    if scheduled:
        for uid in users | {""}:
            report(db, uid, m, ts, pool, held[uid])
        put(db, "heartbeat", ts)


def current_cn(db, uid, cfg, ts):
    m = cn_session(ts)
    board = get(db, "board", {})
    if (
        not board
        or board["policy"] != digest(cfg.model_dump())
        or board["market"] != m
        or not 0 <= ts - board["ts"] < 120
    ):
        scan_cn(db, cfg, ts)
        board = get(db, "board")
    held = get(db, "positions:" + uid, [])
    for c in board["cards"] + held:
        q = c["quote"]
        if q and q["live"] and not 0 <= ts - q["ts"] <= 120:
            q.update(live=False, usable=False)
            c.update(veto=["盘中报价超过两分钟，等待刷新"], action="待更新", plan=None)
            if "holding" in c:
                c.update(pnl=None, exposure=None, changes=c["veto"], exit_met=False)
    notices = [
        dict(r)
        for r in db.execute("SELECT * FROM notices WHERE user=? ORDER BY id DESC LIMIT 60", (uid,))
    ]
    return dict(
        **board,
        now=ts,
        positions=held,
        notices=notices,
        prefs=prefs(db, uid),
        worker=0 <= ts - get(db, "heartbeat", 0) < 150,
        threshold=cfg.threshold,
        external=external(uid),
        sources={k: get(db, "job:" + k, {}) for k in cfg.sources},
    )


def inspect_cn(db, cfg, symbol, ts):
    m = cn_session(ts)
    with cache() as conn:
        ctx = context(conn, cfg, ts)
        bars = {s: load_bars(conn, s, m["last"]) for s in (symbol, BENCH)}
    if symbol not in ctx["stocks"] and not bars[symbol]:
        return None
    # Do not reveal whether an out-of-pool code belongs to another account's holdings.
    quotes = {}
    if "live" in cfg.sources and m["phase"] == "盘中":
        if symbol in ctx["pool"]:
            quotes = get(db, "quotes:live", {})
        else:
            try:
                quotes = fetch_live([symbol])
            except Exception:
                quotes = {}
            ts = int(time.time())
            m = cn_session(ts)
    c = assess(
        symbol,
        ctx["stocks"].get(symbol, {}),
        bars[symbol],
        bars[BENCH],
        quotes.get(symbol),
        ctx["mapped"].get(symbol, []),
        cfg,
        m,
        ts,
    )
    return dict(c, bars=bars[symbol][-160:], strategy="临时查询 · 不计入信号验证")
