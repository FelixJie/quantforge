"""超跌反弹 -- 板块×个股 双层回撤榜。

回答两个问题:
  1. 哪些板块整体从上面跌下来比较多?(板块本轮回撤 / 超跌股占比)
  2. 跌下来的票里,哪些已经出现反弹迹象?(反弹值 / 当日·5日转正)

口径(全部本地数据,不触网):
  - stock_kline  近 250 自然日收盘(覆盖 120 交易日回撤窗口)
  - stock_quote  实时快照(现价/当日涨跌幅;个股盘中回撤随实时价更新)
  - sector_constituents  板块归属(kind=sw_industry/ths_industry/concept,全站同花顺口径)

波段口径(2026-11-23 三改,用户定义「反弹记档制」):
  - 个股(阈值 5%):下跌中自低点回升即进入「反弹期」——本轮下跌波随即封存
    记档(波顶日期→波低日期 + 跌幅,不再随行情变化),另算反弹值
    (现价/波低 - 1);反弹期间出现一次自反弹高点回撤超过 5% 的下跌,
    才视为反弹结束,新一波从反弹高点重新起算。反弹失败创新低 = 回到
    原波顶的下跌中(波顶不变);反弹收复波顶 = 整波结束,从新高起算。
  - 板块(阈值 3%):市值加权合成序列跑同一状态机,回撤 >3% 才算反弹结束。
    基期 = 首个成分覆盖率 ≥60% 的交易日(老数据稀疏不可比,宁可从可用处起算;
    当前全市场连续日K自 2026-11-12 起)。
  - dd_leg    本轮回撤:下跌中 = 波顶→现价;反弹中 = 波顶→波低(封存,不变)。
  - days_leg  距波顶交易日数(下跌中算到现价,反弹中算到波低=本轮下跌时长)。
  - off_low   反弹值:现价/本轮波低 - 1(下跌中恒 ≈0)。
  - dd_left   反弹后距波顶:现价/本轮波顶 - 1(下跌中=dd_leg;反弹中=还差多少回本,
              用户 11-24 加:反弹后还-多少)。
  - dd120     距 120 交易日窗口最高收盘的回撤(对照列;与 dd_leg 差距大 =
              窗口内有过更早的波顶,本轮不是从窗口最高处跌下来的)。
  - ret5/ret20 近5/20日涨跌幅
  - bounce    创新低(下跌中) / 反弹中(回升<15%) / 已反弹(回升≥15%)
  - K线断档 >10 天(长假除外属缺数)重置波段状态:缺数据窗口的波段关系不可知。

Endpoints:
  GET /api/oversold?kind=sw|industry|concept&threshold=25  -> 板块超跌榜 + 全市场榜 + 回撤分布

板块源:sw=申万一级行业(akshare);industry=同花顺行业(thshy);concept=同花顺概念(gn)。
同花顺两路均由 sector.py 的 sector_summary_warmer 周期预热(指数快照 + 成分股分批补抓),
本地 node 兜底生成 v cookie(py_mini_racer 在 macOS 上 dylib 常挂)。
"""

from __future__ import annotations

import asyncio
import datetime as _dt

import numpy as np
import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from loguru import logger

from quantforge.data.storage import db_cache
from quantforge.api.routes.sector import _safe_float
from quantforge.api.routes.sector_leaders import _unit_multiplier

router = APIRouter(prefix="/oversold", tags=["oversold"])

_TTL_RESULT = 20 * 60          # 整榜缓存 20 分钟(盘中现价更新频率足够)
_KLINE_LOOKBACK_DAYS = 250    # 自然日,覆盖 120 交易日 + 节假日余量
_MIN_STOCKS = 5               # 板块成分少于此数无统计意义
_TOP_STOCKS_PER_BOARD = 20    # 板块展开最多带多少只(超跌股 ∪ 回撤前15)
_MARKET_TOP = 100             # 全市场超跌榜条数
_STOCK_REBOUND_END_PCT = 5.0  # 个股:反弹期间自反弹高点回撤超过此数 = 反弹结束(用户定)
_BOARD_REBOUND_END_PCT = 3.0  # 板块合成序列:同上,阈值 3%(用户定)
_GAP_RESET_DAYS = 10          # K线断档超过此天数:波段状态重置(数据缺窗,波段关系不可知)
_COVER_RATIO = 0.6            # 板块合成序列基期的成分覆盖率门槛

# kind(对外) -> sector_constituents.kind(DB)。行业/概念均用同花顺源
# (sector_warmer 预热:概念 kind=concept,行业 kind=ths_industry;板块未预热的不上榜)。
_KIND_MAP = {
    "sw":       "sw_industry",
    "industry": "ths_industry",
    "concept":  "concept",
}
_KIND_LABEL = {"sw": "申万一级", "industry": "同花顺行业", "concept": "同花顺概念"}

# 回撤分布直方图分桶(%),超跌侧分桶细、浅跌区分桶粗
_DD_BINS = [-100, -50, -40, -35, -30, -25, -20, -15, -10, -5, 0, 1]
_DD_BIN_LABELS = ["≤-50", "-50~-40", "-40~-35", "-35~-30", "-30~-25",
                  "-25~-20", "-20~-15", "-15~-10", "-10~-5", "-5~0", "≥0"]

_BOUNCE_LABEL = {
    "new_low":  "创新低",
    "bottom":   "底部盘整",
    "bouncing": "反弹中",
    "bounced":  "已反弹",
}


# ── 波段状态机(用户口径) ────────────────────────────────────────────────────────

def _scan_wave(dates: list[str], closes: np.ndarray, thr_pct: float) -> dict:
    """波段状态机:追踪「本轮回撤」的波顶/波低与反弹期。

    falling(下跌中):创新高推进波顶 / 创新低下移波低 / 自波低回升 → 反弹期。
    rebounding(反弹期):本轮下跌波封存(top/low 冻结);反弹新高推进 rtop;
      收复波顶 → 整波结束,从新高重新起算;创新低 → 反弹失败,回原波顶下跌;
      自反弹高点回撤超 thr_pct% → 反弹结束,新一波从反弹高点起算。
    断档 > _GAP_RESET_DAYS(数据缺窗)→ 状态重置,从该根重新起算。

    返回 {status, top_i, top_v, low_i, low_v, rtop_i, rtop_v},索引相对传入序列。"""
    n = len(closes)
    st = {"status": "falling", "top_i": 0, "top_v": float(closes[0]),
          "low_i": 0, "low_v": float(closes[0]), "rtop_i": 0, "rtop_v": float(closes[0])}
    thr = 1.0 - thr_pct / 100.0
    for i in range(1, n):
        p = float(closes[i])
        try:
            gap = (_dt.date.fromisoformat(dates[i]) - _dt.date.fromisoformat(dates[i - 1])).days
        except (ValueError, TypeError):
            gap = 0
        if gap > _GAP_RESET_DAYS:                 # 数据缺窗:波段关系不可知,重置
            st.update(status="falling", top_i=i, top_v=p, low_i=i, low_v=p, rtop_i=i, rtop_v=p)
            continue
        if st["status"] == "falling":
            if p > st["top_v"]:                   # 创新高:波顶推进(升段)
                st.update(top_i=i, top_v=p, low_i=i, low_v=p)
            elif p < st["low_v"]:                 # 创新低:波低下移(跌段延续)
                st.update(low_i=i, low_v=p)
            elif p > st["low_v"]:                 # 自波低回升:反弹期开始,下跌波封存
                st.update(status="rebounding", rtop_i=i, rtop_v=p)
        else:                                     # rebounding:top/low 冻结
            if p > st["rtop_v"]:                  # 反弹新高
                st.update(rtop_i=i, rtop_v=p)
                if p > st["top_v"]:               # 收复波顶:整波结束,从新高重新起算
                    st.update(status="falling", top_i=i, top_v=p, low_i=i, low_v=p)
            elif p < st["low_v"]:                 # 反弹失败创新低:回原波顶的下跌中
                st.update(status="falling", low_i=i, low_v=p)
            elif p < st["rtop_v"] * thr:          # 反弹期间回撤超阈值:反弹结束
                st.update(status="falling", top_i=st["rtop_i"], top_v=st["rtop_v"],
                          low_i=i, low_v=p)
    return st


# ── 个股回撤指标 ────────────────────────────────────────────────────────────────

def _load_kline_df(codes: list[str]) -> pd.DataFrame:
    """近 250 自然日的日K(code,date,close,volume),按 code+date 排序。"""
    since = (_dt.date.today() - _dt.timedelta(days=_KLINE_LOOKBACK_DAYS)).isoformat()
    conn = db_cache._conn()
    frames: list = []
    for i in range(0, len(codes), 900):          # SQLite 参数上限分批
        ch = codes[i:i + 900]
        qm = ",".join("?" * len(ch))
        frames.append(pd.read_sql_query(
            f"SELECT code, date, close, volume FROM stock_kline "
            f"WHERE period='day' AND date >= ? AND code IN ({qm})",
            conn, params=[since] + ch,
        ))
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    if df.empty:
        return df
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce")
    return df.dropna(subset=["close", "volume"]).sort_values(["code", "date"])


def _dd_metrics_sync(codes: list[str], quotes: dict[str, dict], df: pd.DataFrame) -> dict[str, dict]:
    """近 120 交易日的回撤指标:dd_leg/days_leg/dd120/off_low/dd_left/ret5/ret20/amt5 + 波段记档。

    现价优先实时 quote(个股盘中随价更新,断档 >10 天的陈旧股不并入)。"""
    if not codes or df.empty:
        return {}
    df = df[df["code"].isin(codes)]
    if df.empty:
        return {}

    # 每股自最新往前数的序号:0=最新K线
    df["rev_idx"] = df.groupby("code").cumcount(ascending=False)
    n_full = df.groupby("code")["close"].size()
    last_close = df.groupby("code")["close"].last()
    last_date = df.groupby("code")["date"].max()

    # volume 单位归一(手/股混灌,复用 sector_leaders 的双锚判定)
    vol_med5 = df[df["rev_idx"] <= 4].groupby("code")["volume"].median()
    mult = {str(c): _unit_multiplier(quotes.get(str(c)),
                                     float(vol_med5.get(c))
                                     if vol_med5.get(c) is not None else None)
            for c in last_close.index}
    df["amount"] = df["close"] * df["volume"] * df["code"].map(lambda c: mult.get(str(c), 100.0))
    amt5 = df[df["rev_idx"] <= 4].groupby("code")["amount"].mean().where(n_full >= 5)

    # 120 日窗口:最高/最低收盘(对照口径)
    w = df[df["rev_idx"] < 120]
    g = w.groupby("code")["close"]
    n120 = g.size()
    high120 = g.max()
    low120 = g.min()

    # 近 5/20 日涨跌幅
    c5 = df[df["rev_idx"] == 5].set_index("code")["close"]
    c20 = df[df["rev_idx"] == 20].set_index("code")["close"]
    ret5 = ((last_close / c5 - 1.0) * 100).where(n_full >= 6)
    ret20 = ((last_close / c20 - 1.0) * 100).where(n_full >= 21)

    # 波段扫描:逐股跑状态机。实时价并入为最后一根(仅当距最新K线 ≤10 天,
    # 陈旧股不并入——缺数据窗口的波段关系不可知,回撤保留为保守下界)。
    today_iso = _dt.date.today().isoformat()
    leg_res: dict[str, tuple[dict, list[str], int]] = {}
    for code_g, gdf in w.groupby("code", sort=True):
        code_s = str(code_g)
        dates = [str(d) for d in gdf["date"].tolist()]
        arr = gdf["close"].to_numpy(dtype=float)
        qg = quotes.get(code_s) or {}
        p_live = _safe_float(qg.get("price"))
        if p_live and arr[-1]:
            try:
                fresh = (_dt.date.fromisoformat(today_iso)
                         - _dt.date.fromisoformat(dates[-1])).days <= _GAP_RESET_DAYS
            except ValueError:
                fresh = False
            if fresh and abs(p_live - arr[-1]) / arr[-1] > 0.002:
                arr = np.append(arr, p_live)
                dates = dates + [today_iso]
        leg_res[code_s] = (_scan_wave(dates, arr, _STOCK_REBOUND_END_PCT), dates, len(arr))

    out: dict[str, dict] = {}
    # 陈旧判定锚:相对全市场最新K线日期(不用本地时钟——本地时钟已知有偏差)
    market_latest = str(df["date"].max())
    try:
        _ml = _dt.date.fromisoformat(market_latest)
    except ValueError:
        _ml = None
    for code in last_close.index:
        code = str(code)
        q = quotes.get(code) or {}
        price = _safe_float(q.get("price")) or float(last_close[code])
        # 窗口不足 60 根的新股不参与(谈不上超跌)
        if code not in n120.index or int(n120[code]) < 60:
            continue
        high120v = float(high120[code])
        low120v = float(low120[code])
        # K线陈旧(长期停牌/预热缺数)时现价并入窗口高低点:
        #   现价跌破陈旧窗口最低 -> off_low 恒 ≥0 且「创新低」语义正确;
        #   现价涨破陈旧窗口最高 -> 回撤从现价起算(dd=0,不再误判超跌)。
        # 缺失时段的真实高低点未知,此为保守下界(回撤可能被低估,宁漏勿错)。
        if price > high120v:
            high120v = price
        if price < low120v:
            low120v = price
        dd120 = (price / high120v - 1.0) * 100.0
        # 波段记档(状态机已把实时价并入序列;全部显式 float,防 np.float64 毒化缓存)
        st, dates, n_arr = leg_res[code]
        if st["status"] == "rebounding":
            dd_leg = (st["low_v"] / st["top_v"] - 1.0) * 100.0      # 封存:波顶→波低
            days_leg = st["low_i"] - st["top_i"]
            rebound_days = n_arr - 1 - st["low_i"]
        else:
            dd_leg = (price / st["top_v"] - 1.0) * 100.0            # 下跌中:波顶→现价
            days_leg = n_arr - 1 - st["top_i"]
            rebound_days = 0
        off_low = (price / st["low_v"] - 1.0) * 100.0               # 反弹值(下跌中恒≈0)
        dd_left = (price / st["top_v"] - 1.0) * 100.0               # 反弹后距波顶(下跌中=dd_leg)
        chg = _safe_float(q.get("change_pct"))
        r5 = round(float(ret5[code]), 2) if code in ret5.index and pd.notna(ret5[code]) else None
        r20 = round(float(ret20[code]), 2) if code in ret20.index and pd.notna(ret20[code]) else None
        amt = round(float(amt5[code]), 2) if code in amt5.index and pd.notna(amt5[code]) else None
        # 陈旧股:短窗指标(5/20日/均额)基于旧K线,置空不可信;回撤保留(保守下界)
        stale = False
        try:
            lag_days = (_ml - _dt.date.fromisoformat(str(last_date[code]))).days if _ml else 0
            stale = lag_days > 7
        except (ValueError, TypeError):
            pass
        if stale:
            r5 = r20 = amt = None
        # 反弹状态:下跌中=创新低;反弹期按回升幅度分 反弹中/已反弹
        if st["status"] == "falling":
            bounce = "new_low"
        elif off_low >= 15.0:
            bounce = "bounced"
        else:
            bounce = "bouncing"
        out[code] = {
            "price": round(price, 3),
            "dd_leg": round(dd_leg, 2),
            "days_leg": int(days_leg),
            "dd120": round(dd120, 2),
            "off_low": round(off_low, 2),
            "dd_left": round(dd_left, 2),
            "rebound_days": int(rebound_days),
            "wave_top_date": dates[st["top_i"]],
            "wave_low_date": dates[st["low_i"]],
            "ret5": r5,
            "ret20": r20,
            "amt5": amt,
            "bounce": bounce,
            "stale": stale,
        }
    return out


def _composite_series(df: pd.DataFrame, codes: list[str], quotes: dict[str, dict]):
    """板块市值加权合成序列 -> (dates, levels, base_date) | None。

    基期 = 首个「成分覆盖率 ≥ _COVER_RATIO」的交易日:之前的日K稀疏不可比,
    宁可从可用处起算(当前全市场连续日K自 2026-11-12 起)。
    序列值 = Σ cap_i·(close_i(t)/close_i(base)) / Σ cap_i,按当日有数据的成分归一
    (市值缺失时该板块退化为等权)。板块级以日K收盘为准,不并入盘中实时价。
    中间日期同样按覆盖率过滤:稀疏期的「少数股拼盘」水位不可比,丢弃
    (丢弃后与后续密集日之间形成断档,由状态机的断档重置兜底)。
    超跌反弹(_board_wave)与超涨下跌(overheat)共用。"""
    if not codes or df.empty:
        return None
    sub = df[df["code"].isin(codes)]
    if sub.empty:
        return None
    n_b = len(codes)
    cnt = sub.groupby("date")["code"].nunique().sort_index()
    need = max(3, int(round(n_b * _COVER_RATIO)))
    dense = cnt[cnt >= need]
    if not len(dense):                            # 覆盖率不达标:退而取覆盖最高的一天
        dense = cnt[cnt >= cnt.max()]
    if not len(dense):
        return None
    base = str(dense.index[0])
    keep_n = max(3, int(round(int(cnt[base]) * 0.8)))
    caps = {c: (_safe_float((quotes.get(c) or {}).get("market_cap")) or 0.0) for c in codes}
    bsel = sub[sub["date"] == base]
    base_px = dict(zip(bsel["code"].astype(str), bsel["close"].astype(float)))

    dates: list[str] = []
    levels: list[float] = []
    for d, gdf in sub[sub["date"] >= base].groupby("date", sort=True):
        num = den = 0.0
        sum_eq = 0.0
        n_eq = 0
        for code, close in zip(gdf["code"].astype(str), gdf["close"].astype(float)):
            b = base_px.get(code)
            if not b:
                continue
            rel = close / b
            wgt = caps.get(code) or 0.0
            num += wgt * rel
            den += wgt
            sum_eq += rel
            n_eq += 1
        if n_eq < keep_n:
            continue
        dates.append(str(d))
        levels.append(num / den if den > 0 else sum_eq / n_eq)
    if len(dates) < 5:
        return None
    return dates, levels, base


def _board_wave(df: pd.DataFrame, codes: list[str], quotes: dict[str, dict]) -> dict | None:
    """板块合成序列(市值加权)+ 波段状态机(3% 切反弹)。"""
    ser = _composite_series(df, codes, quotes)
    if not ser:
        return None
    dates, levels, base = ser
    st = _scan_wave(dates, np.asarray(levels, dtype=float), _BOARD_REBOUND_END_PCT)
    last = float(levels[-1])
    if st["status"] == "rebounding":
        wave_dd = (st["low_v"] / st["top_v"] - 1.0) * 100.0      # 封存:波顶→波低
        rebound_pct = (last / st["low_v"] - 1.0) * 100.0
    else:
        wave_dd = (last / st["top_v"] - 1.0) * 100.0             # 下跌中:波顶→现价
        rebound_pct = (last / st["low_v"] - 1.0) * 100.0         # ≈0
    dd_left = (last / st["top_v"] - 1.0) * 100.0                 # 反弹后距波顶(下跌中=wave_dd)
    return {
        "status": st["status"],
        "dd": round(float(wave_dd), 2),
        "rebound_pct": round(float(rebound_pct), 2),
        "dd_left": round(float(dd_left), 2),
        "top_date": dates[st["top_i"]],
        "low_date": dates[st["low_i"]],
        "base_date": base,
    }


def _quotes_sync(codes: list[str]) -> dict[str, dict]:
    """全市场实时快照 quote_get_many(分批安全)。"""
    out: dict[str, dict] = {}
    for i in range(0, len(codes), 500):
        out.update(db_cache.quote_get_many(codes[i:i + 500]))
    return out


# ── 主计算 ─────────────────────────────────────────────────────────────────────

def _compute_sync(kind: str, threshold: float) -> dict:
    """主计算:板块归属 + 实时快照 + 日K回撤 -> 板块超跌榜 + 全市场榜。纯同步(线程池跑)。"""
    db_kind = _KIND_MAP[kind]

    # 1) 板块归属:一次 SQL 拿全部成分
    try:
        rows = db_cache._conn().execute(
            "SELECT board, code, name FROM sector_constituents WHERE kind=?",
            (db_kind,),
        ).fetchall()
    except Exception as e:
        logger.warning(f"oversold constituents load failed: {e}")
        rows = []
    if not rows:
        return {"kind": kind, "kind_label": _KIND_LABEL.get(kind, kind),
                "threshold": threshold, "count": 0, "boards": [],
                "reason": "板块成分股数据未就绪(预热器尚未灌库)"}

    board_of: dict[str, str] = {}
    name_of: dict[str, str] = {}
    groups: dict[str, list[str]] = {}
    for r in rows:
        board = (r["board"] or "").strip()
        code = str(r["code"] or "").strip().zfill(6)
        if not board or not code:
            continue
        groups.setdefault(board, []).append(code)
        if code not in board_of:          # 一股多板取第一个(个股标注用)
            board_of[code] = board
            name_of[code] = (r["name"] or "").strip()

    all_codes = list(board_of.keys())
    quotes = _quotes_sync(all_codes)
    df = _load_kline_df(all_codes)
    metrics = _dd_metrics_sync(all_codes, quotes, df)

    # 2) 逐板块聚合
    out_boards: list[dict] = []
    all_stocks: list[dict] = []
    for board, codes in groups.items():
        stocks: list[dict] = []
        for code in codes:
            m = metrics.get(code)
            if not m:
                continue
            q = quotes.get(code) or {}
            name = (q.get("name") or name_of.get(code) or "").strip()
            if not name or "ST" in name.upper() or "退" in name:
                continue
            if code[0] in "489":          # 北交所/B股/老三板,流动性规则特殊
                continue
            stocks.append({
                "code": code,
                "name": name,
                "board": board,
                "price": m["price"],
                "change_pct": _safe_float(q.get("change_pct")),
                **m,
            })
        if len(stocks) < _MIN_STOCKS:
            continue

        dds = [s["dd_leg"] for s in stocks]
        chgs = [s["change_pct"] for s in stocks if s["change_pct"] is not None]
        r5s = [s["ret5"] for s in stocks if s["ret5"] is not None]
        oversold = [s for s in stocks if s["dd_leg"] <= -threshold]
        deep = [s for s in oversold if s["dd_leg"] <= -(threshold + 10)]

        # 板块展开列表:本轮回撤最深15 ∪ 全部超跌股,按回撤降序(跌最狠在前),封顶
        pick_map: dict[str, dict] = {s["code"]: s for s in sorted(stocks, key=lambda x: x["dd_leg"])[:15]}
        for s in oversold:
            pick_map[s["code"]] = s
        picks = sorted(pick_map.values(), key=lambda x: x["dd_leg"])[:_TOP_STOCKS_PER_BOARD]
        for s in picks:
            s["is_oversold"] = s["dd_leg"] <= -threshold

        out_boards.append({
            "name": board,
            "stock_count": len(stocks),
            "wave": _board_wave(df, [s["code"] for s in stocks], quotes),
            "dd_med": round(float(np.median(dds)), 2),
            "dd_avg": round(float(np.mean(dds)), 2),
            "oversold_count": len(oversold),
            "oversold_ratio": round(len(oversold) / len(stocks), 3) if stocks else 0.0,
            "deep_count": len(deep),
            "change_pct": round(sum(chgs) / len(chgs), 2) if chgs else None,
            "ret5": round(sum(r5s) / len(r5s), 2) if r5s else None,
            "bounce_ratio": round(sum(1 for c in chgs if c > 0) / len(chgs), 3) if chgs else None,
            "amount": round(sum(s["amt5"] or 0 for s in stocks), 2),
            "top_stocks": [{"code": s["code"], "name": s["name"], "dd_leg": s["dd_leg"],
                            "bounce": s["bounce"]}
                           for s in picks[:5]],
            "stocks": picks,
        })
        all_stocks.extend(stocks)

    # 板块排序:本轮回撤(合成序列)最深在前,无 wave 的退回中位回撤
    def _wave_key(b: dict) -> float:
        wv = b.get("wave")
        return float(wv["dd"]) if wv else float(b["dd_med"])

    out_boards.sort(key=_wave_key)                      # 中位回撤最深在前
    out_boards.sort(key=lambda b: b["oversold_count"] == 0)  # 无超跌股的板块垫底(稳定排序不破坏上序)

    # 3) 全市场超跌榜 + 分布直方图(一股多板只在全市场口径计一次)
    market_sorted = sorted(all_stocks, key=lambda x: x["dd_leg"])
    seen: set[str] = set()
    market_stocks: list[dict] = []
    dds_unique: list[float] = []
    for s in market_sorted:
        if s["code"] in seen:
            continue
        seen.add(s["code"])
        dds_unique.append(s["dd_leg"])
        if len(market_stocks) < _MARKET_TOP:
            market_stocks.append({**s, "is_oversold": s["dd_leg"] <= -threshold})
    hist, _ = np.histogram(dds_unique, bins=_DD_BINS)
    histogram = [{"label": l, "count": int(c)} for l, c in zip(_DD_BIN_LABELS, hist)]

    oversold_total = sum(1 for d in dds_unique if d <= -threshold)
    return {
        "kind": kind,
        "kind_label": _KIND_LABEL.get(kind, kind),
        "threshold": threshold,
        "count": len(out_boards),
        "stock_count": len(dds_unique),
        "oversold_count": oversold_total,
        "oversold_ratio": round(oversold_total / len(dds_unique), 3) if dds_unique else 0.0,
        "market_dd_med": round(float(np.median(dds_unique)), 2) if dds_unique else None,
        "histogram": histogram,
        "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "boards": out_boards,
        "market_stocks": market_stocks,
    }


# ── 端点 ───────────────────────────────────────────────────────────────────────

@router.get("")
async def get_oversold(
    kind: str = Query("sw", enum=list(_KIND_MAP),
                      description="sw=申万一级 / industry=行业板块 / concept=概念板块"),
    threshold: float = Query(25, ge=15, le=50, description="超跌判定阈值(本轮回撤%)+"),
    refresh: bool = Query(False, description="强制重算(忽略缓存)"),
):
    """板块超跌榜 + 全市场超跌股榜:本轮回撤排板块,回撤排个股,附反弹记档。

    结果缓存 20 分钟;板块展开列表随主榜一并返回(超跌股 ∪ 回撤前15,前端零请求展开)。"""
    ck = f"oversold:v3:{kind}:{threshold:g}"
    if not refresh:
        cached = db_cache.get(ck, _TTL_RESULT)
        if cached:
            return cached
    try:
        result = await asyncio.to_thread(_compute_sync, kind, threshold)
    except Exception as e:
        logger.warning(f"oversold compute failed ({kind}): {e}")
        raise HTTPException(status_code=503, detail=f"超跌榜计算失败: {e}")
    if result.get("stock_count"):
        db_cache.set(ck, result, _TTL_RESULT, category="sector")
    return result
