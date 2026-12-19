"""Offline checks for screening, sentiment and trade verification."""

import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pandas as pd
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from quantforge.api.routes import backtest, market_overview as market, news, screener, strategy
from quantforge.backtest.analyzer import _compute_round_trips
from quantforge.backtest.engine import BacktestEngine
from quantforge.core.constants import Direction, Exchange, Interval
from quantforge.screener import cache, universe
from quantforge.screener.engine import ScreenerConfig, run_screener


def test_backtest_http_daily_marks_and_closed_balance(tmp_path, monkeypatch):
    app = FastAPI()
    app.include_router(backtest.router)
    engine = BacktestEngine(str(tmp_path))
    app.dependency_overrides[backtest.get_backtest_engine] = lambda: engine
    monkeypatch.setattr(backtest, "_jobs", {})
    monkeypatch.setattr(backtest, "_reports", {})
    client = TestClient(app)
    for code, exchange, end_price in [("600000", Exchange.SSE, 12), ("000001", Exchange.SZSE, 8)]:
        prices = [10.] * 30 + [11.] * 10 + [15.] * 15 + [end_price] * 10
        bars = pd.DataFrame({key: prices for key in ("open", "high", "low", "close")})
        bars["datetime"] = pd.bdate_range("2025-01-01", periods=len(prices))
        bars["volume"] = 1000000.
        engine._data_manager._store.save(bars, code, exchange, Interval.DAILY)
        response = client.post("/backtest/run", json={
            "strategy": "strategies.examples.dual_ma_strategy.DualMAStrategy",
            "symbols": [code], "start": "2025-01-01", "end": "2025-05-31",
            "enable_risk": False,
        })
        job_id = response.json()["job_id"]
        job = client.get(f"/backtest/{job_id}").json()
        assert job["status"] == "done", job.get("error")
        buy, sell = job["trades"]
        assert buy["symbol"] == sell["symbol"] == code
        qty = buy["volume"]
        # No trade on day 41. Equity still changes by the close-to-close move.
        curve = job["equity_curve"]
        assert curve[40]["equity"] - curve[39]["equity"] == pytest.approx(4 * qty)
        pnl = qty * (sell["price"] * (1 - .0006) - buy["price"] * (1 + .0001))
        assert job["summary"]["final_equity"] == pytest.approx(1_000_000 + pnl)
        assert job["round_trips"][0]["pnl"] == pytest.approx(pnl)
        assert curve[-1]["equity"] == job["summary"]["final_equity"]
        assert job["has_report"] and client.get(f"/backtest/report/{job_id}").is_success
        if pnl > 0:
            assert job["metrics"]["profit_factor"] is None  # infinite ratio cannot be JSON


def test_partial_fills_prorate_commission_per_symbol():
    def fill(symbol, direction, price, qty):
        return SimpleNamespace(symbol=symbol, direction=direction, price=price, volume=qty,
                               commission=6, datetime=datetime(2025, 1, 2))
    matches = _compute_round_trips([
        fill("600000", Direction.LONG, 10, 300),
        fill("000001", Direction.LONG, 20, 100),
        fill("600000", Direction.SHORT, 11, 100),
        fill("000001", Direction.SHORT, 21, 100),
        fill("600000", Direction.SHORT, 9, 200),
    ])
    assert [r["pnl"] for r in matches] == pytest.approx([92, 88, -210])


@pytest.mark.asyncio
async def test_screener_only_uses_requested_factors():
    quotes = pd.DataFrame({
        "code": [f"{n:06d}" for n in range(1, 7)], "price": 10,
        "pe": [10, 12, 14, 16, 18, 20], "change_pct": [1, 2, 3, 4, 5, 6],
    })
    result = await run_screener(ScreenerConfig(factor_weights={"value": 1}), quotes)
    assert result["factors_used"] == ["value"]
    assert result["stocks"][0]["code"] == "000001"
    assert result["stocks"][0]["factor_value"] > 0
    assert "factor_momentum" not in result["stocks"][0]


@pytest.mark.asyncio
async def test_summary_uses_one_snapshot_and_preserves_cache_on_failure(monkeypatch, tmp_path):
    from quantforge.screener import engine
    from quantforge.strategy.yaml_registry import registry

    monkeypatch.setattr(cache, "_CACHE_FILE", tmp_path / "summary.json")
    snapshot = pd.DataFrame({"code": ["600000"]})
    fetch = AsyncMock(return_value=snapshot)
    monkeypatch.setattr(universe, "fetch_universe", fetch)
    monkeypatch.setattr(registry, "get_screener_config", lambda name: name)
    monkeypatch.setattr(registry, "as_screener_strategy", lambda name: {})

    async def screen(config, universe):
        assert universe is snapshot
        return {"stocks": [{"code": "600000", "name": "测试", "price": 10}]}

    monkeypatch.setattr(engine, "run_screener", screen)
    await cache.run_all(["alpha", "beta"])
    fetch.assert_awaited_once()
    compact = screener.get_summary(compact=True)
    assert set(compact["results"]) == {"yaml_alpha", "yaml_beta"}
    assert "price" not in compact["results"]["yaml_alpha"]["stocks"][0]
    fetch.return_value = pd.DataFrame()
    assert (await cache.run_all(["alpha"]))["errors"]
    assert screener.get_summary(compact=True) == compact


@pytest.mark.asyncio
async def test_backtest_strategy_bindings():
    entries = {s["name"]: s for s in await strategy.list_strategies()}
    for entry in entries.values():
        if entry["source"] == "yaml" and entry["has_backtest"]:
            target = entries[entry["execution_class"]]
            assert set(entry["execution_params"]) <= set(target["parameters"])
    assert entries["yaml_big_order_tracking"]["execution_params"]["bb_std"] == 1.5


def test_missing_market_data_is_not_neutral():
    assert market._score_emotion({}, None, None)["score"] is None
    assert market._score_volume({"ratio": None})["score"] is None
    assert market._score_money(None, None)["score"] is None
    assert market._score_narrative({})["score"] is None
    assert market._score_trend([{"final_score": 0}])["score"] == 0
    subs = {"a": {"score": 0, "weight": .25}, "b": {"score": None, "weight": .5}}
    assert market._composite(subs) == (None, 25)
    subs["c"] = {"score": 80, "weight": .25}
    assert market._composite(subs) == (40, 50)


@pytest.mark.asyncio
async def test_old_cls_cache_is_identified(monkeypatch, tmp_path):
    monkeypatch.setattr(news, "_CACHE_DIR", tmp_path)
    old = {"items": [{"title": "旧电报"}], "updated_at": "2024-01-01T10:00:00"}
    (tmp_path / "cls_red_40.json").write_text(json.dumps(old))
    monkeypatch.setattr(news, "_fetch_cls_telegraph", lambda *_: [])
    assert await news.get_cls_telegraph(40, "red", "") == {**old, "stale": True}
    assert not (await news.get_cls_telegraph(40, "", ""))["items"]
    assert news._ts_to_datetime(1704067200) == ("2024-01-01", "08:00")


@pytest.mark.asyncio
async def test_cls_outage_not_mistaken_for_empty_feed(monkeypatch, tmp_path):
    monkeypatch.setattr(news, "_CACHE_DIR", tmp_path)
    monkeypatch.setattr(news, "_fetch_cls_telegraph", lambda *_: None)
    with pytest.raises(HTTPException) as exc:
        await news.get_cls_telegraph(40, "red", "")
    assert exc.value.status_code == 503


def test_cls_priority_filter_ignores_ads_and_ordinary_news(monkeypatch):
    rows = [{"id": i, "level": level, "content": "测试", "is_ad": i == 3}
            for i, level in enumerate(["A", "C", "B", "A"])]
    response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"data": {"roll_data": rows}})
    monkeypatch.setattr(news.requests, "get", lambda *a, **kw: response)
    monkeypatch.setattr(news, "_augment_stocks", lambda stocks, _: stocks)
    assert [i["id"] for i in news._fetch_cls_telegraph("red")] == ["cls_0", "cls_2"]
