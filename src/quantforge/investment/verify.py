"""Point-in-time forward verification, never rebuild a universe from today's winners."""

import json
from collections import defaultdict
from datetime import date, timedelta
from statistics import mean

from .cn_data import BENCH, CNPolicy
from .sessions import cn_following, day, following
from .store import dumps, get

WINDOWS = (1, 5, 20)


def verify(stock, bench, start, n, sign, cost, *, cn=False):
    dates = (cn_following if cn else following)(start, n)
    if len(dates) != n:
        return None
    series, base = [{r["datetime"]: r for r in data} for data in (stock, bench)]
    if any(d not in series or d not in base for d in dates):
        return None
    if cn and (
        series[dates[0]]["low"] == series[dates[0]]["high"]
        or any(not series[d].get("volume") for d in dates)
    ):
        return None
    entry = series[dates[0]]["open"]
    index = base[dates[0]]["open"]
    high = 1
    adverse = drawdown = 0
    prev = entry
    for d in dates:
        r = series[d]
        if abs(r["open"] / prev - 1) > 0.3 or abs(r["close"] / prev - 1) > 0.3:
            return None
        prev = r["close"]
        equity = 1 + sign * (r["close"] / entry - 1)
        worst = 1 + sign * (r["low" if sign == 1 else "high"] / entry - 1)
        adverse = min(adverse, worst - 1)
        drawdown = min(drawdown, worst / high - 1)
        high = max(high, equity)
    net = sign * (prev / entry - 1) * 100 - cost / 100
    benchmark = (base[dates[-1]]["close"] / index - 1) * 100
    return dict(
        entry=entry,
        exit=prev,
        start=dates[0],
        end=dates[-1],
        net=round(net, 3),
        direction=sign,
        benchmark=round(benchmark, 3),
        excess=round(net - sign * benchmark, 3),
        cost_bps=cost,
        adverse=round(adverse * 100, 3),
        drawdown=round(drawdown * 100, 3),
    )


def settle(db, cfg, ts, last):
    if not last:
        return
    series = {}

    def bars(symbol):
        if symbol not in series:
            series[symbol] = [b for b in get(db, "bars:" + symbol, []) if b["datetime"] <= last]
        return series[symbol]

    cn = isinstance(cfg, CNPolicy)
    benchmark = BENCH if cn else "SPY"
    if not bars(benchmark):
        return

    def save(kind, ref, symbol, attr, d, sign, cost):
        for n in WINDOWS:
            if db.execute(
                "SELECT 1 FROM results WHERE kind=? AND ref=? AND horizon=?", (kind, ref, n)
            ).fetchone():
                continue
            data = verify(bars(symbol), bars(benchmark), d, n, sign, cost, cn=cn)
            if data:
                db.execute(
                    "INSERT OR IGNORE INTO results VALUES(?,?,?,?,?,?,?)",
                    (kind, ref, n, symbol, attr, ts, dumps(data)),
                )

    for sig in db.execute(
        """SELECT * FROM signals WHERE id IN
        (SELECT min(id) FROM signals WHERE day<? AND ts>? AND user='' AND action='条件满足'
        GROUP BY symbol,day)""",
        (last, ts - 300 * 86400),
    ):
        obj = json.loads(sig["snapshot"])
        save("signal", sig["id"], sig["symbol"], sig["strategy"], sig["day"], 1, obj["cost_bps"])
    # A private exit is measured against remaining invested. Never mix it into public picks.
    for sig in db.execute(
        """SELECT * FROM signals WHERE id IN
        (SELECT min(id) FROM signals WHERE day<? AND ts>? AND user!=''
        AND action IN ('评估减仓','评估退出') GROUP BY user,symbol,day,action)""",
        (last, ts - 300 * 86400),
    ):
        obj = json.loads(sig["snapshot"])
        save("exit", sig["id"], sig["symbol"], sig["action"], sig["day"], -1, obj["cost_bps"])
    for row in db.execute(
        """SELECT * FROM evidence WHERE id IN
        (SELECT min(id) FROM evidence WHERE symbol!='MACRO' AND direction!=0 AND collected>?
        GROUP BY symbol,cluster)""",
        (ts - 300 * 86400,),
    ):
        facts = json.loads(row["facts"])
        if facts.get("promo") or facts.get("rumor"):
            continue
        attr = row["author"] if row["kind"] == "opinion" else row["source"]
        save(
            "opinion" if row["kind"] == "opinion" else "source",
            row["id"],
            row["symbol"],
            attr,
            day(max(row["analyzed"], row["collected"])),
            row["direction"],
            facts.get("cost_bps", 2 * (cfg.fee_bps + cfg.slip_bps)),
        )


def summarize(rows):
    if not rows:
        return {"n": 0, "credibility": None}
    wins = [x["net"] for x in rows if x["net"] > 0]
    losses = [-x["net"] for x in rows if x["net"] < 0]
    hit = len(wins) / len(rows)

    def avg(k):
        return round(mean(r[k] for r in rows), 2)

    cred = 50 + (hit - 0.5) * 60 + max(-15, min(15, avg("excess") * 2)) + max(-15, avg("adverse"))
    return dict(
        n=len(rows),
        hit=round(hit * 100, 1),
        net=avg("net"),
        excess=avg("excess"),
        benchmark=avg("benchmark"),
        cost=avg("cost_bps"),
        adverse=avg("adverse"),
        drawdown=min(x["drawdown"] for x in rows),
        ratio=round(mean(wins) / mean(losses), 2) if wins and losses else None,
        credibility=round(cred) if len(rows) >= 20 else None,
    )


def statistics(db, horizon=5):
    groups = defaultdict(list)
    curve = []
    for r in db.execute(
        "SELECT * FROM results WHERE horizon=? AND kind!='exit' ORDER BY settled,ref", (horizon,)
    ):
        rec = json.loads(r["data"])
        groups[(r["kind"], r["attribution"])].append(rec)
        if r["kind"] == "signal":
            curve.append(dict(rec, symbol=r["symbol"], id=r["ref"]))
    total = db.execute(
        "SELECT count(*) FROM (SELECT 1 FROM signals WHERE user='' AND action='条件满足' GROUP BY symbol,day)"
    ).fetchone()[0]
    return dict(
        horizon=horizon,
        total=total,
        summary=summarize(curve),
        curve=sorted(curve, key=lambda v: v["end"])[-100:],
        groups=[dict(kind=k, name=a, **summarize(rr)) for (k, a), rr in groups.items()],
    )


def period_reviews(db, market, ts):
    """On the last exchange session of a week/month, archive only matured observations."""
    if market["phase"] != "盘后" or ts < market["hours"][1] + 900:
        return
    end = date.fromisoformat(market["day"])
    dates = (cn_following if market.get("exchange") == "XSHG" else following)(market["day"], 1)
    if not dates:
        return
    next_day = date.fromisoformat(dates[0])
    periods = []
    if end.isocalendar()[:2] != next_day.isocalendar()[:2]:
        periods.append(("每周归因", end - timedelta(days=end.weekday())))
    if next_day.month != end.month:
        periods.append(("月度验证", end.replace(day=1)))
    for phase, start in periods:
        if db.execute(
            "SELECT 1 FROM reports WHERE user='' AND day=? AND phase=?", (market["day"], phase)
        ).fetchone():
            continue
        groups = defaultdict(list)
        for row in db.execute(
            """SELECT kind,attribution,data FROM results
                WHERE settled<=? AND horizon=5 AND kind!='exit'""",
            (ts,),
        ):
            result = json.loads(row["data"])
            if start.isoformat() <= result["end"] <= market["day"]:
                groups[(row["kind"], row["attribution"])].append(result)
        attribution = []
        for (kind, name), rows in groups.items():
            metrics = summarize(rows)
            if metrics["n"] < 20:
                note = "样本不足，继续观察，不据此调整权重。"
            elif metrics["excess"] <= 0:
                note = "扣费后未跑赢方向基准，需在独立样本中检查信号时点与费用。"
            else:
                note = "样本内超额为正，先做样本外和模拟验证，不自动调参。"
            attribution.append(dict(kind=kind, name=name, metrics=metrics, note=note))
        data = dict(
            title="五日样本归因" if attribution else "暂无到期样本",
            start=start.isoformat(),
            attribution=attribution,
        )
        db.execute(
            "INSERT OR IGNORE INTO reports(user,day,phase,ts,data) VALUES('',?,?,?,?)",
            (market["day"], phase, ts, dumps(data)),
        )
