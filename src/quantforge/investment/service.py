"""Scan results, personal alerts, and reports. Only public-pool results are shared."""

import json
import os
from collections import defaultdict

from .engine import STRATEGY, assess, monitor
from .evidence import distinct, recent
from .sessions import cn_day, day, session
from .store import digest, dumps, get, prefs, put, ready
from .verify import statistics


def external(uid):
    return bool(uid and uid == os.getenv("ST3_NOTIFY_USER_ID"))


def alert(db, user, card, ts):
    sub = prefs(db, user)
    held = "holding" in card
    if held and (not sub.risks or card["action"] not in ("重新评估", "评估退出", "评估减仓")):
        return
    if not held and (not sub.opportunities or card["action"] != "条件满足"):
        return
    topic = f"{card['symbol']}-{card['action']}"
    if db.execute(
        "SELECT 1 FROM notices WHERE user=? AND topic=? AND ts>?",
        (user, topic, ts - 60 * sub.cooldown),
    ).fetchone():
        return
    message = (
        f"{card['symbol']} · {card['action']} · " + (card["changes"] if held else card["why"])[0]
    )
    if card.get("market") == "CN":
        message = card["name"] + " " + message
        if card.get("locked"):
            message += " · 今日买入部分受 T+1 限制"
    notice = db.execute(
        "INSERT INTO notices(user,ts,signal,topic,severity,message) VALUES(?,?,?,?,?,?)",
        (user, ts, card["id"], topic, "risk" if held else "opportunity", message),
    ).lastrowid
    for channel in ("telegram", "email"):
        if external(user) and getattr(sub, channel):
            db.execute(
                "INSERT INTO deliveries(notice,channel,due) VALUES(?,?,?)", (notice, channel, ts)
            )


def snapshot(db, uid, c, ts, cfg, bars):
    cn = c["market"] == "CN"
    d = cn_day(ts) if cn else day(ts)
    c["cost_bps"] = 2 * (cfg.fee_bps + cfg.slip_bps)
    c["strategy"] = ("CN-pullback-1" if cn else STRATEGY) + "/" + digest(cfg.model_dump())
    c["data_version"] = digest([c["bar_hash"], c["references"], c["quote"]])
    key = [
        d,
        c["strategy"],
        c["action"],
        c["veto"],
        c["conditions"],
        c["bar_hash"],
        c["data_version"] if c["action"] == "条件满足" else None,
        c.get("changes"),
        c.get("locked"),
        c.get("holding", {}).get("id"),
        [r["id"] for r in c["references"]],
        [(r["verdict"], r["note"]) for r in c["references"]],
    ]
    fp = digest(key)
    prev = db.execute(
        "SELECT id,fingerprint FROM signals WHERE user=? AND symbol=? ORDER BY id DESC LIMIT 1",
        (uid, c["symbol"]),
    ).fetchone()
    if prev and prev["fingerprint"] == fp:
        c["id"] = prev["id"]
        return False
    c["id"] = db.execute(
        """INSERT INTO signals(user,symbol,ts,day,fingerprint,action,strategy,
        data_version,model,snapshot) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (
            uid,
            c["symbol"],
            ts,
            d,
            fp,
            c["action"],
            c["strategy"],
            c["data_version"],
            dumps(c["model"]),
            dumps(dict(c, bars=bars[-40:], parameters=cfg.model_dump(exclude={"authors", "pool"}))),
        ),
    ).lastrowid
    # Archive changed entry prices without reposting a standing signal every minute.
    return not (
        prev
        and c["action"] == "条件满足"
        and db.execute(
            "SELECT 1 FROM signals WHERE id=? AND day=? AND action='条件满足'", (prev["id"], d)
        ).fetchone()
    )


def active(db):
    return [
        dict(
            json.loads(r["data"]),
            id=r["id"],
            user=r["user"],
            opened=r["opened"],
            invalidated=r["invalidated"],
            reason=r["reason"],
        )
        for r in db.execute("SELECT * FROM holdings WHERE closed IS NULL")
    ]


def summary(cards):
    grouped = defaultdict(list)
    for c in cards:
        grouped[c["sector"]].append(c)

    def combine(rows):
        seen = set()
        directions = []
        all_events = [e for r in rows for e in r["sentiment_events"]]
        for event in sorted(all_events, key=lambda e: e["kind"] != "official"):
            keys = {event["cluster"], event["url"]}
            if seen.isdisjoint(keys):
                directions.append(event["direction"])
            seen.update(keys)
        totals = dict(
            positive=directions.count(1),
            neutral=directions.count(0),
            negative=directions.count(-1),
            count=len(directions),
        )
        n = totals["count"]
        return dict(
            **totals,
            score=round(50 + 50 * (totals["positive"] - totals["negative"]) / n) if n else None,
        )

    return dict(market=combine(cards), sectors={k: combine(v) for k, v in grouped.items()})


def report(db, uid, market, ts, cards, held):
    phase = market["phase"]
    if phase not in ("盘前", "盘中", "盘后"):
        return
    if market.get("exchange")=="XSHG" and phase=="盘前" and ts < market["hours"][0]-90*60:
        return
    if phase == "盘后" and ts < market["hours"][1] + 600:
        return
    if db.execute(
        "SELECT 1 FROM reports WHERE user=? AND day=? AND phase=?", (uid, market["day"], phase)
    ).fetchone():
        return
    shortlist = [
        dict(
            symbol=c["symbol"],
            name=c.get("name"),
            action=c["action"],
            score=c["score"],
            id=c["id"],
            why=c["why"],
            plan=c["plan"],
            veto=c["veto"],
        )
        for c in cards[:10]
    ]
    events = {r["id"]: r for c in cards for r in c["references"] if ts - r["published"] < 86400}
    data = dict(
        title="存在满足研究条件的标的"
        if any(c["action"] == "条件满足" for c in cards)
        else "次日关注 · 等盘中确认"
        if any(c["action"] == "次日关注" for c in cards)
        else "暂无满足条件的标的",
        picks=shortlist,
        counts={
            a: sum(c["action"] == a for c in cards) for a in sorted({c["action"] for c in cards})
        },
        risks=[
            dict(
                symbol=c["symbol"],
                name=c.get("name"),
                action=c["action"],
                changes=c["changes"],
                id=c["id"],
            )
            for c in held
        ],
        mood=summary(cards)["market"],
        events=sorted(events.values(), key=lambda r: -r["published"])[:15],
        performance=statistics(db, 1)["summary"] if phase == "盘后" else None,
    )
    db.execute(
        "INSERT OR IGNORE INTO reports(user,day,phase,ts,data) VALUES(?,?,?,?,?)",
        (uid, market["day"], phase, ts, dumps(data)),
    )


def scan(db, cfg, ts, *, scheduled=True):
    market = session(ts)
    positions = active(db)
    users = {r[0][6:] for r in db.execute("SELECT key FROM state WHERE key LIKE 'prefs:%'")}
    users.update(h["user"] for h in positions)
    symbols = set(cfg.pool) | {h["symbol"] for h in positions}
    quotes = get(db, "quotes:cache", {}) if "cache" in cfg.sources else {}
    if "alpaca" in cfg.sources:
        quotes.update(get(db, "quotes:alpaca", {}))
    failed = []
    for source in cfg.sources:
        state = get(db, "job:" + source, {})
        ttl = {"daily": 7200, "cache": 660, "alpaca": 120}.get(
            source, cfg.refresh_minutes * 120 + 180
        )
        if (
            not ready(source)
            or state.get("status") != "ok"
            or ts - (state.get("success") or 0) > ttl
        ):
            failed.append(source)
    cred = {r["name"]: r["credibility"] for r in statistics(db)["groups"] if r["kind"] == "opinion"}
    macro = distinct([r for r in recent(db, cfg, ts, "MACRO") if r["published"] >= ts - 7 * 86400])
    pool = []
    held = defaultdict(list)
    for s in sorted(symbols):
        bars = get(db, "bars:" + s, []) if "daily" in cfg.sources else []
        events = recent(db, cfg, ts, s)
        c = assess(s, bars, quotes, events, macro, cred, cfg, market, ts, failed)
        if s in cfg.pool:
            if snapshot(db, "", c, ts, cfg, bars):
                for uid in users:
                    alert(db, uid, c, ts)
            pool.append(c)
        for h in positions:
            if h["symbol"] != s:
                continue
            uid = h["user"]
            pos = monitor(c, h, ts)
            if snapshot(db, uid, pos, ts, cfg, bars):
                alert(db, uid, pos, ts)
            held[uid].append(pos)
    pool.sort(
        key=lambda c: (
            c["action"] != "条件满足",
            -(c["score"] or 0),
            -(c["coverage"] or 0),
            c["symbol"],
        )
    )
    put(
        db, "board", dict(cards=pool, ts=ts, summary=summary(pool), policy=digest(cfg.model_dump()))
    )
    for uid in users:
        put(db, "positions:" + uid, held[uid])
    if scheduled:
        for uid in users | {""}:
            report(db, uid, market, ts, pool, held[uid])
        put(db, "heartbeat", ts)


def current(db, uid, cfg, ts):
    m = session(ts)
    board = get(db, "board", dict(cards=[], ts=None, summary=summary([])))
    valid = bool(
        board["ts"]
        and 0 <= ts - board["ts"] < 180
        and 0 <= ts - get(db, "heartbeat", 0) < 180
        and board.get("policy") == digest(cfg.model_dump())
    )
    board["cards"] = [c for c in board["cards"] if c["symbol"] in cfg.pool]
    held_ids = {
        r[0] for r in db.execute("SELECT id FROM holdings WHERE user=? AND closed IS NULL", (uid,))
    }
    held = [c for c in get(db, "positions:" + uid, []) if c["holding"]["id"] in held_ids]
    for c in board["cards"] + held:
        q = c["quote"]
        if (
            not valid
            or (q and q["live"] and (m["phase"] != "盘中" or ts - q["ts"] > 120))
            or (
                q
                and not q["live"]
                and q["usable"]
                and (m["phase"] == "盘中" or q["date"] != m["last"])
            )
        ):
            if q:
                q.update(live=False, usable=False)
            c["veto"] = ["等待调度器更新，历史状态已失效"]
            c["action"] = "待更新"
            if "holding" in c:
                c.update(pnl=None, exposure=None, changes=c["veto"], exit_met=False)
    notices = [
        dict(r)
        for r in db.execute("SELECT * FROM notices WHERE user=? ORDER BY id DESC LIMIT 60", (uid,))
    ]
    stories = {}
    for r in recent(db, cfg, ts):
        if r["symbol"] not in cfg.pool and r["symbol"] != "MACRO":
            continue
        previous = stories.get(r["url"])
        symbols = list(dict.fromkeys([r["symbol"], *(previous["symbols"] if previous else [])]))
        if previous and previous["kind"] == "official":
            previous["symbols"] = symbols
        else:
            stories[r["url"]] = dict(r, symbols=symbols)
    feed = list(stories.values())
    profiles = []
    for author in cfg.authors:
        name = author.platform + ":" + author.handle
        rows = db.execute(
            """SELECT symbol,published,direction,id,title,url FROM evidence WHERE author=?
            AND kind='opinion' AND analyzed<=? ORDER BY published DESC LIMIT 80""",
            (name, ts),
        )
        profiles.append(
            dict(
                name=name,
                focus=author.focus,
                conflict=author.conflict,
                enabled=author.platform in cfg.sources,
                posts=[dict(r) for r in rows if r["symbol"] in cfg.pool],
            )
        )
    return dict(
        **board,
        market=m,
        now=ts,
        valid=valid,
        positions=held,
        feed=feed,
        profiles=profiles,
        notices=notices,
        sources={k: get(db, "job:" + k, {}) for k in cfg.sources},
        prefs=prefs(db, uid),
        external=external(uid),
    )
