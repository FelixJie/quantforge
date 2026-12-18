"""Isolated A-share terminal checks. No network, accounts or shared market database."""

import sqlite3
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantforge.api.routes import investment as api
from quantforge.investment import worker
from quantforge.investment.cn_data import BENCH, CNPolicy, mappings
from quantforge.investment.cn_engine import assess, position
from quantforge.investment.sessions import CN, cn_calendar, cn_following, cn_session
from quantforge.investment.store import connect, get, put
from quantforge.investment.verify import verify


def at(stamp):
    return int(datetime.fromisoformat(stamp).replace(tzinfo=CN).timestamp())


NOW = at("2026-12-18T10:30")
CODE = "000001"


def bars():
    dates = cn_calendar().sessions_in_range("2026-10-01", "2026-12-17")[-21:]
    rows = [
        dict(datetime=str(d.date()), open=100, close=100, high=101, low=98, volume=200000)
        for d in dates
    ]
    rows[-1].update(close=101, high=102, volume=400000)
    return rows


def quote(ts=NOW):
    return dict(
        name="测试股份",
        date="2026-12-18",
        ts=ts,
        price=101.5,
        change=0.5,
        prev=101,
        limit_up=111.1,
        limit_down=90.9,
    )


def card(ts=NOW, live=None, series=None, links=None, **opts):
    cfg = CNPolicy(pool=[CODE], threshold=60, **opts)
    return assess(
        CODE,
        {"name": "测试股份", "board": "银行", "turnover": 1e8},
        series or bars(),
        bars(),
        live or quote(),
        links or [],
        cfg,
        cn_session(ts),
        ts,
    )


@pytest.mark.parametrize(
    ("clock", "phase"),
    [
        ("09:14", "盘前"),
        ("09:15", "开盘竞价"),
        ("09:25", "开盘前"),
        ("09:30", "盘中"),
        ("11:30", "午间休市"),
        ("12:59", "午间休市"),
        ("13:00", "盘中"),
        ("14:57", "收盘竞价"),
        ("15:00", "盘后"),
    ],
)
def test_market_hours(clock, phase):
    assert cn_session(at("2026-12-18T" + clock))["phase"] == phase


def test_calendar_holiday_and_last_completed_bar():
    assert cn_session(NOW)["last"] == "2026-12-17"
    assert cn_session(at("2026-12-18T15:01"))["last"] == "2026-12-18"
    assert cn_session(at("2026-10-06T11:00"))["phase"] == "休市"
    assert cn_following("2026-09-30", 1) == ["2026-10-08"]
    assert cn_following("2026-12-18", 1) == ["2026-12-21"]


def test_guarded_entry_and_exit():
    c = card()
    assert c["action"] == "条件满足" and c["market"] == "CN"
    p = c["plan"]
    assert p["stop"] < p["low"] < p["high"] < p["targets"][0] < p["targets"][1]
    assert card(live=dict(quote(), price=102))["plan"] == p
    assert card(live=dict(quote(), price=106.5, change=5.45))["action"] == "不追高"
    assert card(live=dict(quote(), price=104, change=2.97))["action"] == "等回调"
    assert card(max_risk=2)["action"] == "风险过高"
    for q in (
        quote(NOW + 1),
        quote(NOW - 121),
        dict(quote(), name="*ST测试"),
        dict(quote(), limit_up=101.5),
        dict(quote(), prev=98),
    ):
        blocked = card(live=q)
        assert blocked["veto"] and blocked["plan"] is None and blocked["action"] == "暂停判断"
    assert card(at("2026-12-18T09:00"))["action"] == "次日关注"
    assert card(at("2026-12-18T11:45"))["action"] == "暂停判断"
    mixed = bars()
    mixed[-1]["volume"] *= 100
    assert card(series=mixed)["plan"] is None
    assert card(series=bars()[:-1])["plan"] is None
    h = dict(stop=102, cost=104, target=110, shares=100, horizon=5, opened=NOW, bought_today=True)
    pos = position(c, h, NOW)
    assert pos["exit_met"] and pos["locked"] and "T+1" in str(pos["changes"])
    assert position(card(live=quote(NOW - 130)), h, NOW)["pnl"] is None
    assert position(c, dict(h, stop=94, cost=96, target=100), NOW)["action"] == "评估减仓"


def test_mapping_is_explanatory_only():
    payload = {
        "leaders": [
            dict(
                group="电子",
                name="海外公司",
                us=[dict(trade_date="2026-12-17", change_pct=18)],
                a_stocks=[dict(code=CODE, reason="供应链")],
            )
        ]
    }
    links = mappings(payload, "2026-12-18T08:00", NOW)[CODE]
    assert links[0]["reason"] == "供应链"
    assert mappings(payload, "2026-12-18T10:31", NOW) == {}
    assert mappings(payload, "2026-12-11T10:31", NOW) == {}
    c = card(links=links)
    assert c["score"] == card()["score"] and c["plan"] == card()["plan"]
    assert card(live=quote(NOW - 121), links=links)["action"] == "暂停判断"


def test_domestic_verification():
    r = dict(bars()[0], datetime="2026-10-08", close=101)
    result = verify([r], [r], "2026-09-30", 1, 1, 20, cn=True)
    assert result["start"] == "2026-10-08" and result["net"] == 0.8
    assert verify([dict(r, low=101)], [r], "2026-09-30", 1, 1, 20, cn=True) is None


def test_api_and_worker(tmp_path, monkeypatch):
    cache = tmp_path / "quotes.db"
    monkeypatch.setenv("ST3_CN_DB", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("ST3_CACHE_DB", str(cache))
    monkeypatch.delenv("ST3_NOTIFY_USER_ID", raising=False)
    monkeypatch.setattr(worker.time, "time", lambda: NOW)
    monkeypatch.setattr(worker, "fetch_live", lambda symbols: {CODE: quote()})
    with sqlite3.connect(cache) as conn:
        conn.executescript("""
            CREATE TABLE stock_kline(code,period,date,open,close,high,low,volume);
            CREATE TABLE stock_quote(code,name,price,turnover,change_pct,updated_at);
            CREATE TABLE stock_meta(code,name);
            CREATE TABLE sector_constituents(code,kind,board);
            CREATE TABLE cache_entries(key,payload,fetched_at);
            INSERT INTO stock_meta VALUES('000001','测试股份'),('AAPL','苹果');
            INSERT INTO stock_quote VALUES('000001','测试股份',101.5,100000000,0.5,'2026-12-18T10:30');
            INSERT INTO sector_constituents VALUES('000001','sw_industry','银行');
        """)
        for s in (CODE, BENCH):
            conn.executemany(
                "INSERT INTO stock_kline VALUES(:code,'day',:datetime,:open,:close,:high,:low,:volume)",
                [dict(b, code=s) for b in bars()],
            )
    app = FastAPI()
    app.include_router(api.router)
    cli = TestClient(app)
    assert cli.get("/investment/search?q=000001").status_code == 401
    user = dict(id="owner")
    app.dependency_overrides[api.get_current_user] = lambda: user
    app.dependency_overrides[api.get_admin_user] = lambda: user
    assert cli.put("/investment/config", json={"pool": ["AAPL"]}).status_code == 422
    assert cli.put("/investment/config", json={"pool": [CODE], "threshold": 60}).status_code == 200
    with connect() as db:
        put(db, "prefs:owner", {})
    worker.tick()
    b = cli.get("/investment/board").json()
    assert b["worker"] and b["market"]["phase"] == "盘中"
    assert b["cards"][0]["action"] == "条件满足" and len(b["notices"]) == 1
    assert b["indices"][0]["name"] == "上证指数"
    assert cli.get("/investment/search?q=测试").json()[0]["code"] == CODE
    assert cli.get("/investment/inspect/000001").json()["name"] == "测试股份"
    assert cli.get("/investment/bars/AAPL").status_code == 422
    assert len(cli.get("/investment/bars/000001").json()) == 21
    assert cli.get("/investment/history").json()["reports"][0]["data"]["counts"] == {"条件满足": 1}
    with connect() as db:
        assert get(db, "bars:SPY") is None
        assert get(db, "bars:" + BENCH)
    monkeypatch.setattr(worker.time, "time", lambda: NOW + 121)
    stale = cli.get("/investment/board").json()["cards"][0]
    assert stale["action"] != "条件满足" and stale["plan"] is None
