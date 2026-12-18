"""「大跌抄底」(dip) 策略纯函数单元测试。

覆盖 _scan_dip 的筛选规则（超跌/接飞刀/缩量/止跌形态）与 _dip_entry 的四态
入场状态机，不联网、不读库。bars 为升序日 K（最后一根=最新）。
"""

import datetime as _dt

from quantforge.api.routes.ai_picks import _scan_dip, _dip_entry, _dip_summary


def _bars(closes, vols, opens, highs, lows):
    """由 OHLCV 序列构造升序日 K。"""
    d0 = _dt.date(2026, 9, 1)
    return [
        {
            "date": (d0 + _dt.timedelta(days=i)).isoformat(),
            "open": opens[i], "high": highs[i], "low": lows[i],
            "close": closes[i], "volume": vols[i],
        }
        for i in range(len(closes))
    ]


def _row(price=9.0, market_cap=5e9, name="测试股", code="000001"):
    return {"code": code, "name": name, "price": price,
            "change_pct": 0.5, "pe": 10.0, "pb": 1.0,
            "turnover_rate": 1.0, "market_cap": market_cap}


def _dip_bars(vol_last=300.0, vol_base=1000.0, close_last=None,
              open_last=None, low_last=None):
    """构造「前高 15 → 9 日阴跌(日均约 -3.2%) → 末根反弹整形」的超跌形态。

    前 20 根横盘 15.0 构成高位，随后 9 根阴跌到 ~11.2，末根默认为：
    小幅高开、缩量收小阴但带长下影、收盘站在近10日最低收盘上方（不创新低）。
    末根收盘/开盘/最低/量可覆盖。
    """
    closes = [15.0] * 20
    for _ in range(9):
        closes.append(round(closes[-1] * 0.968, 2))   # 阴跌但单日 > -5%，非连续暴跌
    closes.append(close_last if close_last is not None else round(closes[-1] * 0.998 + 0.06, 2))
    n = len(closes)
    vols = [vol_base] * (n - 1) + [vol_last]
    opens = [round(c * 1.002, 2) for c in closes]
    if open_last is not None:
        opens[-1] = open_last
    highs = [round(max(o, c) * 1.005, 2) for o, c in zip(opens, closes)]
    lows = [round(min(o, c) * 0.995, 2) for o, c in zip(opens, closes)]
    if low_last is not None:
        lows[-1] = low_last
    else:   # 默认长下影：最低明显低于实体
        lows[-1] = round(min(opens[-1], closes[-1]) * 0.965, 2)
    return _bars(closes, vols, opens, highs, lows)


# ── _scan_dip ────────────────────────────────────────────────────────────────

def test_dip_candidate_with_hammer():
    """超跌+缩量长下影 → 候选，drawdown 落在 [-45,-20]，stab_ok=True。"""
    bars = _dip_bars()
    c = _scan_dip(_row(price=bars[-1]["close"]), bars)
    assert c is not None, "夹具应构成合格的超跌企稳候选"
    d = c["_dip"]
    assert -45.0 <= d["drawdown"] <= -20.0
    assert d["stab_ok"] is True
    assert d["vol_shrink"] is True
    assert d["stab_type"] == "长下影"
    assert d["new_low"] is False


def test_dip_rejects_falling_knife():
    """放量阴线创10日新低 = 接飞刀，剔除。"""
    # 末根：放量(2000 > 5日均量×1.2) + 收阴(开11.1收10.8) + 收盘创近10日新低
    bars = _dip_bars(vol_last=2000.0, close_last=10.8, open_last=11.1,
                     low_last=10.75)
    assert _scan_dip(_row(price=10.8), bars) is None


def test_dip_watch_when_not_shrunk():
    """超跌但量能未萎缩 → 候选进「等待企稳」档（stab_ok=False）。"""
    bars = _dip_bars(vol_last=1200.0)                   # > 5日均量×0.75
    c = _scan_dip(_row(price=bars[-1]["close"]), bars)
    assert c is not None
    assert c["_dip"]["stab_ok"] is False
    assert c["_dip"]["vol_shrink"] is False


def test_dip_not_oversold_rejected():
    """回撤不足 20% → 非候选。"""
    closes = [11.0] * 29 + [10.0]                       # 回撤仅 ~9%
    bars = _bars(closes, [1000.0] * 30,
                 [c * 1.002 for c in closes],
                 [c * 1.007 for c in closes],
                 [c * 0.995 for c in closes])
    assert _scan_dip(_row(price=10.0), bars) is None


def test_dip_rejects_st_and_north():
    """ST / 北交所直接排除。"""
    bars = _dip_bars()
    assert _scan_dip(_row(), bars) is not None          # 基线：普通票有票
    assert _scan_dip(_row(name="ST测试"), bars) is None
    assert _scan_dip(_row(code="830001"), bars) is None


def test_dip_rejects_small_cap():
    """市值 <20 亿剔除（超跌无承接）。"""
    bars = _dip_bars()
    assert _scan_dip(_row(market_cap=1e8), bars) is None


# ── _dip_entry ───────────────────────────────────────────────────────────────

def _entry_cand(price, stab_ok=True, new_low=False, vol_shrink=True,
                drawdown=-25.0, trigger=10.0, low_close=9.0):
    return {"price": price,
            "_dip": {"drawdown": drawdown, "trigger_price": trigger,
                     "low_close": low_close, "low_5": 8.8,
                     "vol_ratio5": 0.6, "vol_shrink": vol_shrink,
                     "stab_type": "长下影" if stab_ok else None,
                     "stab_ok": stab_ok, "new_low": new_low}}


def test_entry_ready():
    e = _dip_entry(_entry_cand(price=10.2))
    assert e["state"] == "ready" and e["ready"] is True
    assert e["color_state"] == "buy"


def test_entry_near():
    e = _dip_entry(_entry_cand(price=9.5))
    assert e["state"] == "near" and e["ready"] is False
    assert e["color_state"] == "hold"


def test_entry_watch_not_shrunk():
    e = _dip_entry(_entry_cand(price=9.5, stab_ok=False, vol_shrink=False))
    assert e["state"] == "watch"
    assert "量能未萎缩" in e["note"]


def test_entry_failed_new_low():
    e = _dip_entry(_entry_cand(price=8.9, stab_ok=False, vol_shrink=False,
                               new_low=True))
    assert e["state"] == "failed"
    assert e["color_state"] == "sell"


# ── _dip_summary ─────────────────────────────────────────────────────────────

def test_summary_empty():
    summary, op = _dip_summary([])
    assert "暂无" in summary and "不接飞刀" in op


def test_summary_with_picks():
    picks = [
        {"entry_ready": True, "entry_state": "ready"},
        {"entry_ready": False, "entry_state": "near"},
        {"entry_ready": False, "entry_state": "watch"},
    ]
    summary, op = _dip_summary(picks)
    assert "3 只" in summary and "1 只【入场点已到】" in summary
    assert "轻仓" in op
