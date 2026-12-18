"""Synthetic fixtures are confined to temp ledgers. No outbound network."""

import sqlite3
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantforge.api.routes import investment as api
from quantforge.api.routes.auth import get_admin_user, get_current_user
from quantforge.investment.engine import assess, monitor
from quantforge.investment.evidence import distinct, extract, ingest, recent
from quantforge.investment.feeds import feed, item, safe_link
from quantforge.investment.service import current, scan
from quantforge.investment.sessions import ET, calendar, session
from quantforge.investment.store import Policy, backup, connect, put
from quantforge.investment.verify import settle, statistics, verify


def at(t):
    return int(datetime.fromisoformat(t).replace(tzinfo=ET).timestamp())


NOW = at("2026-12-18T11:30")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("ST3_CN_DB", str(tmp_path / "invest.db"))
    monkeypatch.delenv("ST3_NOTIFY_USER_ID", raising=False)
    monkeypatch.setenv("ST3_CACHE_DB", str(tmp_path / "cache.db"))


def data():
    cal = calendar()
    dates = cal.sessions_in_range("2026-11-01", "2026-12-17")
    return [
        dict(datetime=str(d.date()), open=100, close=100, low=97, high=101, volume=200000)
        for d in dates[:-1]
    ] + [dict(datetime="2026-12-17", open=100, close=101, low=99, high=102, volume=500000)]


def event(t=NOW - 100):
    return dict(
        item("NVDA", "official", "official", "https://example.org/news", "Record revenue", "", t),
        id=1,
        verified=True,
        verdict="positive",
        note="原文已核对",
        collected=t,
        analyzed=t,
    )


def evaluate(change=1, age=0, events=None, failed=None):
    cfg = Policy(pool=["NVDA"], threshold=65)
    quote = dict(
        price=101,
        change=change,
        date="2026-12-18",
        ts=NOW - age,
        source="Alpaca",
        url="https://example.org",
    )
    return assess(
        "NVDA",
        data(),
        {"NVDA": quote},
        [event()] if events is None else events,
        [],
        {},
        cfg,
        session(NOW),
        NOW,
        failed or [],
    )


def test_veto_is_stronger_than_score():
    card = evaluate()
    assert card["action"] == "条件满足" and card["plan"]["stop"] < 101
    for c in (
        evaluate(age=121),
        evaluate(age=-1),
        evaluate(events=[]),
        evaluate(failed=["official"]),
        evaluate(events=[dict(event(), verdict="critical", direction=-1)]),
    ):
        assert c["action"] != "条件满足" and c["veto"]
    assert evaluate(9)["action"] == "等待回调"


def test_calendar_dst_holiday_half_day():
    assert session(at("2026-12-25T10:00"))["phase"] == "休市"
    assert session(at("2026-11-27T13:02"))["phase"] == "盘后"
    assert session(at("2026-07-06T09:30"))["phase"] == "盘中"
    assert session(at("2026-03-09T09:29"))["phase"] == "盘前"


def test_author_reversal_cannot_exit():
    c = evaluate()
    h = dict(stop=93, cost=99, target=110, shares=10, opened=NOW - 3600, horizon=10)
    assert monitor(dict(c, reversals=["x:abc"]), h, NOW)["action"] == "重新评估"
    assert monitor(c, dict(h, stop=102), NOW)["action"] == "评估退出"
    assert monitor(c, dict(h, target=100), NOW)["action"] == "评估减仓"
    assert monitor(evaluate(age=900), dict(h, stop=102), NOW)["pnl"] is None
    assert monitor(c, dict(h, invalidated=NOW, reason="原假设失效"), NOW)["exit_met"]


def test_independence_and_instruction_safety():
    e = event()
    assert len(distinct([e, dict(e, url="https://example.org/b", author="another")])) == 1
    d, f = extract("actual statement", '{"direction":1,"reason":"actual","target":"$999"}')
    assert not f.get("target")
    with pytest.raises(ValueError):
        extract("buy", '{"direction":1,"reason":"invented"}')
    with pytest.raises(ValueError):
        safe_link("javascript:alert(1)")
    with pytest.raises(ValueError):
        safe_link("https://user@example.org/news")
    assert not list(
        feed(b"<rss><item><title>a</title><link>javascript:bad</link></item></rss>", "AAPL")
    )


def test_ingest_idempotent_audit_snapshot_and_backup(tmp_path):
    t = int(datetime.now().timestamp())
    cfg = Policy(pool=["NVDA"])
    with connect() as db:
        assert ingest(db, [event(t - 100), event(t + 1)], t, cfg) == 1
        assert ingest(db, [event(t - 100)], t, cfg) == 0
        assert len(recent(db, cfg, t + 1)) == 1
        scan(db, cfg, t + 1)
        scan(db, cfg, t + 2)
        assert db.execute("SELECT count(*) FROM signals").fetchone()[0] == 1
        for table in ("signals", "evidence"):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute("DELETE FROM " + table)
        board = current(db, "a", cfg, t + 300)
        assert not board["valid"] and board["cards"][0]["action"] == "待更新"
    backup(tmp_path / "copy.db")
    with sqlite3.connect(tmp_path / "copy.db") as db:
        assert db.execute("SELECT count(*) FROM signals").fetchone()[0] == 1


def test_verification_next_open_after_holiday_and_costs():
    stock = [
        dict(datetime=d, open=100, close=v, high=110, low=95)
        for d, v in [("2026-12-24", 10), ("2026-12-28", 104), ("2026-12-29", 108)]
    ]
    result = verify(stock, stock, "2026-12-24", 1, 1, 14)
    assert result["start"] == "2026-12-28" and result["net"] == 3.86
    assert result["adverse"] == -5 and result["excess"] == -0.14
    assert verify(stock[2:], stock, "2026-12-24", 1, 1, 14) is None
    with connect() as db:
        put(db, "bars:SPY", stock)
        settle(db, Policy(), NOW, "2026-12-17")
        assert statistics(db)["summary"] == {"n": 0, "credibility": None}


def test_api_isolation_and_constraints():
    app = FastAPI()
    app.include_router(api.router)
    c = TestClient(app)
    assert c.get("/investment/board").status_code == 401
    uid = {"id": "owner", "username": "st3-test"}
    app.dependency_overrides[get_current_user] = lambda: uid
    app.dependency_overrides[get_admin_user] = lambda: uid
    p = dict(
        symbol="000001",
        shares=2,
        cost=100,
        stop=90,
        target=115,
        thesis="增长验证",
        invalidation="指引下调",
    )
    assert c.post("/investment/holdings", json=dict(p, symbol="NVDA")).status_code == 422
    assert c.post("/investment/holdings", json=dict(p, stop=101)).status_code == 422
    assert c.post("/investment/holdings", json=dict(p, user="other")).status_code == 422
    assert c.post("/investment/holdings", json=p).status_code == 200
    assert c.post("/investment/holdings", json=p).status_code == 409
    board = c.get("/investment/board").json()
    sig = board["positions"][0]["id"]
    assert (
        c.post(
            "/investment/holdings/1", json={"action": "invalidate", "reason": "公司下调指引"}
        ).status_code
        == 200
    )
    assert c.get("/investment/board").json()["notices"][0]["severity"] == "risk"
    uid["id"] = "other"
    assert c.get("/investment/board").json()["positions"] == []
    assert c.get(f"/investment/signals/{sig}").status_code == 404
    assert (
        c.post("/investment/holdings/1", json={"action": "close", "reason": "误操作"}).status_code
        == 404
    )
    assert c.put("/investment/subscription", json={"telegram": True}).status_code == 403
    assert c.put("/investment/config", json={"weights": {"event": 100}}).status_code == 422
    assert "api_key" not in c.get("/investment/config").text
    uid["id"] = "owner"
    assert (
        c.post("/investment/holdings/1", json={"action": "close", "reason": "已经退出"}).status_code
        == 200
    )
    assert c.get("/investment/history").json()["closed"][0]["symbol"] == "000001"


def test_worker_retry_redacts_errors_and_blocks_stale_quotes(monkeypatch):
    from quantforge.investment import worker
    from quantforge.investment.store import get

    calls = []

    def failing():
        calls.append(1)
        raise RuntimeError("token=secret-value")

    monkeypatch.setattr(worker.feeds, "cache_quotes", failing)
    with connect() as db:
        put(db, "policy", Policy(pool=["AAPL"], sources=["cache"]).model_dump())
    worker.collect(fast=True)
    worker.collect(fast=True)
    with connect() as db:
        state = get(db, "job:cache")
        assert state["status"] == "failed" and "secret-value" not in str(state)
        assert len(calls) == 1 and get(db, "fetch:cache:stocks")["failures"] == 1


def test_review_keeps_prior_signal_and_respects_cooldown(monkeypatch):
    import time

    from quantforge.investment.service import alert
    from quantforge.investment.store import get, record_status

    monkeypatch.setattr(time, "time", lambda: NOW)
    cfg = Policy(pool=["NVDA"], sources=["daily", "official", "alpaca"], threshold=65)
    monkeypatch.setenv("APCA_API_KEY_ID", "test")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "test")
    with connect() as db:
        put(db, "policy", cfg.model_dump())
        put(db, "prefs:one", {})
        put(db, "bars:NVDA", data())
        put(
            db,
            "quotes:alpaca",
            {
                "NVDA": dict(
                    price=101,
                    change=1,
                    date="2026-12-18",
                    ts=NOW,
                    source="Alpaca",
                    url="https://example.org",
                )
            },
        )
        ingest(db, [event()], NOW, cfg)
        for name in cfg.sources:
            record_status(db, name, NOW, "ok")
        scan(db, cfg, NOW)
        original = get(db, "board")["cards"][0]
        assert original["action"] != "条件满足"
    api.review(1, api.Review(verdict="positive", note="已核实公告"), {"id": "one"})
    with connect() as db:
        card = get(db, "board")["cards"][0]
        assert card["action"] == "条件满足" and card["id"] != original["id"]
        alert(db, "one", card, NOW + 30)
        assert db.execute("SELECT count(*) FROM notices").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 0
        assert current(db, "one", cfg, NOW + 121)["cards"][0]["action"] == "待更新"
    assert api.signal(original["id"], {"id": "one"})["references"][0]["verdict"] is None
    api.review(1, api.Review(verdict="critical", note="证据更正核实"), {"id": "one"})
    with connect() as db:
        assert get(db, "board")["cards"][0]["action"] != "条件满足"
        assert db.execute("SELECT count(*) FROM reviews").fetchone()[0] == 2


def test_settle_all_windows_no_duplicate_or_missing_day():
    from quantforge.investment.service import snapshot
    from quantforge.investment.sessions import following
    from quantforge.investment.store import get

    dates = following("2026-12-18", 20)
    bars = [dict(datetime=d, open=100, high=103, low=97, close=101, volume=300000) for d in dates]
    with connect() as db:
        cfg = Policy()
        snapshot(db, "", evaluate(), NOW, cfg, data())
        put(db, "bars:NVDA", bars)
        put(db, "bars:SPY", bars)
        settle(db, cfg, NOW + 40 * 86400, dates[4])
        assert statistics(db, 5)["summary"]["n"] == 1
        assert statistics(db, 20)["summary"]["n"] == 0
        for _ in range(2):
            settle(db, cfg, NOW + 40 * 86400, dates[-1])
        assert db.execute("SELECT count(*) FROM results").fetchone()[0] == 3
        assert statistics(db, 20)["curve"][0]["cost_bps"] == 14
        assert verify(get(db, "bars:NVDA")[1:], bars, "2026-12-18", 20, 1, 14) is None


def test_feed_cross_mentions_and_spoofed_evidence(monkeypatch):
    from quantforge.investment import worker

    xml = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
    <published>2026-12-16T12:00:00Z</published>
    <title>Micron and Apple</title><link href="https://example.org/story"/>
    <summary>Record revenue</summary></entry></feed>"""
    monkeypatch.setattr(worker.feeds, "request", lambda url: xml)
    a, b = worker.official("https://example.org", "AAPL", ["AAPL", "MU"])
    assert a["kind"] == "official" and b["kind"] == "mention" and b["symbol"] == "MU"
    assert b["direction"] == 0 and b["facts"]["issuer"] == "AAPL"
    assert not list(feed(xml.replace(b"2026-12-16T12:00:00Z", b"not a date"), "AAPL"))
    with pytest.raises(ValueError):
        list(feed(b"<!DOCTYPE foo><rss/>", "AAPL"))


def test_reports_and_source_stats_are_idempotent():
    with connect() as db:
        cfg = Policy(pool=["AAPL"], sources=[])
        for hour in ("08:35", "11:15", "16:20"):
            ts = at("2026-12-18T" + hour)
            scan(db, cfg, ts)
            scan(db, cfg, ts + 125)
        assert db.execute("SELECT count(*) FROM reports").fetchone()[0] == 3


def test_global_channel_requires_admin_and_masks_secrets(monkeypatch):
    from quantforge.api.routes import llm_stats, notification

    app = FastAPI()
    app.include_router(notification.router)
    app.include_router(llm_stats.router)
    app.include_router(api.router)
    monkeypatch.setattr(
        notification,
        "load_settings",
        lambda: {
            "channels": {
                "telegram": {"bot_token": "sensitive"},
                "email": {"smtp_password": "sensitive"},
                "wecom": {"webhook_url": "sensitive"},
            }
        },
    )
    c = TestClient(app)
    for url in ("/notification/settings", "/llm-stats/config", "/investment/config"):
        assert c.get(url).status_code == 401
    app.dependency_overrides[get_current_user] = lambda: {"username": "tester", "id": "nonadmin"}
    for url in ("/notification/settings", "/llm-stats/config", "/investment/config"):
        assert c.get(url).status_code == 403
    app.dependency_overrides[get_admin_user] = lambda: {"username": "root", "id": "test-admin"}
    r = c.get("/notification/settings")
    assert r.status_code == 200 and "sensitive" not in r.text


def test_exit_verification_is_private_and_period_reviews_do_not_double_count():
    from quantforge.investment.service import snapshot
    from quantforge.investment.sessions import following
    from quantforge.investment.verify import period_reviews

    dates = following("2026-12-18", 20)
    bars = [dict(datetime=d, open=100, high=103, low=97, close=98, volume=300000) for d in dates]
    with connect() as db:
        cfg = Policy()
        c = dict(evaluate(), action="评估退出", holding={"id": 1}, references=[])
        snapshot(db, "user1", c, NOW, cfg, data())
        put(db, "bars:NVDA", bars)
        put(db, "bars:SPY", bars)
        ts = at("2026-12-31T17:00")
        settle(db, cfg, ts, "2026-12-31")
        db.commit()
        assert api.signal(c["id"], {"id": "user1"})["results"][0]["net"] == 1.86
        assert not statistics(db)["groups"]
        period_reviews(db, session(ts), ts)
        period_reviews(db, session(ts), ts + 20)
        assert db.execute("SELECT count(*) FROM reports WHERE phase='月度验证'").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM reports WHERE phase='每周归因'").fetchone()[0] == 1


def test_market_mood_deduplicates_cross_ticker_mentions():
    from quantforge.investment.service import summary

    common = dict(cluster="same-story", url="https://example.org/doc")
    a = dict(sector="A", sentiment_events=[dict(common, kind="mention", direction=0)])
    b = dict(sector="B", sentiment_events=[dict(common, kind="official", direction=1)])
    s = summary([a, b])
    assert s["market"]["count"] == 1 and s["market"]["score"] == 100
    assert s["sectors"]["A"]["score"] == 50
