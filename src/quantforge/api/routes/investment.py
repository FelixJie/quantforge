"""Stock Trade AI: all private operations bind to JWT user ID, never a caller-supplied ID."""

import json
import sqlite3
import time
from sqlite3 import IntegrityError
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import Field

from quantforge.api.routes.auth import get_admin_user, get_current_user
from quantforge.investment.cn_data import (
    SOURCES,
    CNHolding,
    CNPolicy,
    Code,
    cache,
    cn_policy,
    lookup,
)
from quantforge.investment.cn_service import current_cn, inspect_cn, scan_cn
from quantforge.investment.service import external, scan
from quantforge.investment.sessions import cn_day
from quantforge.investment.store import (
    Input,
    Subscription,
    audit,
    connect,
    dumps,
    get,
    policy,
    prefs,
    put,
    ready,
)
from quantforge.investment.verify import statistics


def private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(prefix="/investment", tags=["investment"], dependencies=[Depends(private)])


@router.get("/board")
def board(user: dict = Depends(get_current_user)):
    with connect() as db:
        uid = user["id"]
        if get(db, "prefs:" + uid) is None:
            put(db, "prefs:" + uid, Subscription().model_dump())
        return current_cn(db, uid, cn_policy(db), int(time.time()))


@router.get("/search")
def search(q: str = Query(min_length=1, max_length=24), user: dict = Depends(get_current_user)):
    try:
        with cache() as conn:
            return lookup(conn, q.strip())
    except sqlite3.Error:
        raise HTTPException(503, "工作台行情库不可用") from None


@router.get("/inspect/{symbol}")
def inspect_stock(symbol: Code, user: dict = Depends(get_current_user)):
    try:
        with connect() as db:
            c = inspect_cn(db, cn_policy(db), symbol, int(time.time()))
    except sqlite3.Error:
        raise HTTPException(503, "工作台行情库不可用") from None
    if not c:
        raise HTTPException(404, "没有该股票的行情")
    return c


@router.get("/bars/{symbol}")
def chart(symbol: Code, user: dict = Depends(get_current_user)):
    with connect() as db:
        if (
            not any(c["symbol"] == symbol for c in get(db, "board", {}).get("cards", []))
            and not db.execute(
                "SELECT 1 FROM holdings WHERE user=? AND symbol=? AND closed IS NULL",
                (user["id"], symbol),
            ).fetchone()
        ):
            raise HTTPException(404, "标的不在股票池")
        return get(db, "bars:" + symbol, [])[-160:]


@router.get("/history")
def history(horizon: int = 5, user: dict = Depends(get_current_user)):
    if horizon not in (1, 5, 20):
        raise HTTPException(422, "验证周期无效")
    with connect() as db:
        uid = user["id"]
        signals = [
            dict(r)
            for r in db.execute(
                """SELECT id,symbol,action,ts,strategy,user!='' AS personal FROM signals
            WHERE user IN ('',?) ORDER BY id DESC LIMIT 150""",
                (uid,),
            )
        ]
        reports = [
            dict(r, data=json.loads(r["data"]))
            for r in db.execute(
                """SELECT * FROM reports WHERE user=? OR
            (user='' AND NOT EXISTS(SELECT 1 FROM reports r WHERE r.user=? AND r.day=reports.day AND r.phase=reports.phase))
            ORDER BY id DESC LIMIT 30""",
                (uid, uid),
            )
        ]
        closed = [
            dict(r, data=json.loads(r["data"]))
            for r in db.execute(
                "SELECT * FROM holdings WHERE user=? AND closed IS NOT NULL ORDER BY closed DESC LIMIT 50",
                (uid,),
            )
        ]
        return dict(stats=statistics(db, horizon), signals=signals, reports=reports, closed=closed)


@router.get("/signals/{ref}")
def signal(ref: int, user: dict = Depends(get_current_user)):
    with connect() as db:
        row = db.execute(
            "SELECT snapshot FROM signals WHERE id=? AND user IN ('',?)", (ref, user["id"])
        ).fetchone()
        if not row:
            raise HTTPException(404, "记录不存在")
        record = json.loads(row[0])
        for r in record["references"]:
            r["body"] = db.execute("SELECT body FROM evidence WHERE id=?", (r["id"],)).fetchone()[0]
        record["id"] = ref
        record["results"] = [
            dict(horizon=r["horizon"], **json.loads(r["data"]))
            for r in db.execute(
                "SELECT * FROM results WHERE kind IN ('signal','exit') AND ref=? ORDER BY horizon",
                (ref,),
            )
        ]
        return record


@router.post("/holdings")
def add(h: CNHolding, user: dict = Depends(get_current_user)):
    with connect() as db:
        ts = int(time.time())
        uid = user["id"]
        db.execute("BEGIN IMMEDIATE")
        if (
            db.execute(
                "SELECT count(*) FROM holdings WHERE user=? AND closed IS NULL", (uid,)
            ).fetchone()[0]
            >= 50
        ):
            raise HTTPException(400, "持仓数量上限为 50")
        try:
            ref = db.execute(
                "INSERT INTO holdings(user,symbol,opened,data) VALUES(?,?,?,?)",
                (uid, h.symbol, ts, dumps(h.model_dump())),
            ).lastrowid
        except IntegrityError:
            raise HTTPException(409, "已跟踪该股票")
        audit(db, uid, "holding.open", ref)
        scan_cn(db, cn_policy(db), ts)
        put(db, "refresh", True)
        return {"id": ref}


class Change(Input):
    action: Literal["invalidate", "close"]
    reason: str = Field(min_length=2, max_length=400)


@router.post("/holdings/{ref}")
def change(ref: int, body: Change, user: dict = Depends(get_current_user)):
    uid = user["id"]
    ts = int(time.time())
    with connect() as db:
        sql = (
            "UPDATE holdings SET invalidated=?,reason=? WHERE id=? AND user=? AND closed IS NULL AND invalidated IS NULL"
            if body.action == "invalidate"
            else "UPDATE holdings SET closed=? WHERE id=? AND user=? AND closed IS NULL"
        )
        args = (ts, body.reason, ref, uid) if body.action == "invalidate" else (ts, ref, uid)
        if not db.execute(sql, args).rowcount:
            raise HTTPException(404, "无可更新的持仓")
        audit(db, uid, "holding." + body.action, dict(ref=ref, reason=body.reason))
        scan_cn(db, cn_policy(db), ts)
        return {"id": ref}


@router.put("/subscription")
def subscription(body: Subscription, user: dict = Depends(get_current_user)):
    uid = user["id"]
    if (body.email or body.telegram) and not external(uid):
        raise HTTPException(403, "需服务端绑定个人通道")
    with connect() as db:
        put(db, "prefs:" + uid, body.model_dump())
        audit(db, uid, "subscription", body.model_dump())
        return prefs(db, uid)


@router.post("/read")
def read(user: dict = Depends(get_current_user)):
    with connect() as db:
        db.execute("UPDATE notices SET seen=1 WHERE user=?", (user["id"],))
        return {"ok": True}


@router.get("/config")
def configuration(user: dict = Depends(get_admin_user)):
    with connect() as db:
        return dict(
            config=cn_policy(db),
            sources={
                k: dict(label=v, ready=ready(k), state=get(db, "job:" + k))
                for k, v in SOURCES.items()
            },
            worker=get(db, "job:worker"),
            usage=dict(
                db.execute(
                    """SELECT count(*) AS calls,coalesce(sum(tokens),0) AS tokens,
            count(CASE WHEN status='failed' THEN 1 END) AS failures FROM usage WHERE day=?""",
                    (cn_day(time.time()),),
                ).fetchone()
            ),
            delivery=dict(db.execute("SELECT status,count(*) FROM deliveries GROUP BY status")),
            audit=[
                dict(r) for r in db.execute("SELECT ts,event FROM audit ORDER BY id DESC LIMIT 30")
            ],
        )


@router.put("/config")
def configure(body: CNPolicy, user: dict = Depends(get_admin_user)):
    with connect() as db:
        put(db, "policy", body.model_dump())
        audit(db, user["id"], "policy", body.model_dump())
        put(db, "refresh", True)
        put(db, "dirty", True)
        return body


@router.post("/refresh")
def refresh(user: dict = Depends(get_admin_user)):
    with connect() as db:
        ts = int(time.time())
        if ts - get(db, "last_request", 0) < 60:
            raise HTTPException(429, "一分钟内已请求采集")
        put(db, "last_request", ts)
        put(db, "refresh", True)
        audit(db, user["id"], "refresh", ts)
        return {"queued": True}


class Review(Input):
    verdict: Literal["positive", "negative", "critical", "neutral", "reject"]
    note: str = Field(min_length=4, max_length=300)


@router.post("/evidence/{ref}/review")
def review(ref: int, body: Review, user: dict = Depends(get_admin_user)):
    with connect() as db:
        ts = int(time.time())
        if not db.execute(
            "SELECT 1 FROM evidence WHERE id=? AND kind='official'", (ref,)
        ).fetchone():
            raise HTTPException(400, "仅可核实官方来源")
        db.execute(
            "INSERT INTO reviews(evidence_id,user,ts,verdict,note) VALUES(?,?,?,?,?)",
            (ref, user["id"], ts, body.verdict, body.note),
        )
        audit(db, user["id"], "review", ref)
        put(db, "dirty", True)
        scan(db, policy(db), ts, scheduled=False)
        return {"ok": True}
