"""板块龙头股识别 -- 基本面龙头 × 市场量价龙头 双维度评分。

对每个板块在**板块内部**做横截面打分(复用拥挤度的分位合成模式),识别两类龙头:

  基本面龙头(板块核心资产 / 定盘星)
    - 市值体量 0.30   龙头要有定盘星的体量(权重股)
    - 净利规模 0.25   累计归母净利润,绝对赚钱能力
    - 净利同比 0.20   成长性,避开夕阳巨头
    - 营收同比 0.10   成长第二印证
    - 低估值 0.15     PE 越低越好(反向因子;亏损/缺失自动退出加权)

  市场量价龙头(资金焦点 / 人气王)
    - 60日动量 0.25   中期涨幅,龙头领涨
    - 20日动量 0.15   短期爆发力
    - 成交额占比 0.25 个股成交额/板块总成交额,资金聚集度(A股人气最直接指标)
    - 换手率 0.10     交易活跃度
    - 涨停次数 0.10   近60日触及涨停天数,情绪龙头(A股特色)
    - 板块超额 0.15   个股60日收益 − 板块等权收益,真强 vs 吃板块beta(欧奈尔RS)

缺因子自动按可用权重归一;双龙头为同一只 = 「共振」(基本面+资金双重认可)。

数据(全部本地,除业绩外不触网):
  - sector_constituents  板块归属(kind=sw_industry/industry/concept)
  - stock_quote          全市场实时快照(价格/成交额/换手/PE/市值)
  - stock_kline          近60日K(动量/涨停次数,涨跌幅自算--表内 change_pct 可能为空)
  - 东财业绩报表 RPT_LICO_FN_CPD(净利同比/营收同比/累计净利),按报告期缓存 12h

Endpoints:
  GET /api/sector-leaders?kind=sw|industry|concept   -> 全部板块双龙头榜
"""

from __future__ import annotations

import asyncio
import datetime as _dt

import numpy as np
import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from loguru import logger

from quantforge.data.storage import db_cache
from quantforge.analysis import jegap
from quantforge.api.routes.sector import _pctile_map, _safe_float

router = APIRouter(prefix="/sector-leaders", tags=["sector-leaders"])

_TTL_RESULT = 20 * 60          # 整榜缓存 20 分钟(盘中)
_TTL_PERF   = 12 * 3600        # 业绩数据缓存 12h(报告期数据低频)
_MIN_STOCKS = 6                # 成分股少于此数无横截面意义,跳过
_KLINE_LOOKBACK_DAYS = 200     # 自然日,覆盖 60 交易日 + 节假日余量

# kind(对外) -> sector_constituents.kind(DB)
_KIND_MAP = {
    "sw":       "sw_industry",   # 申万一级(31个,全市场覆盖,分类权威)
    "industry": "ths_industry",  # 同花顺行业(90个,与板块页/超跌页同一口径)
    "concept":  "concept",       # 概念(同花顺,数据源可用时)
}
_KIND_LABEL = {"sw": "申万一级", "industry": "同花顺行业", "concept": "同花顺概念"}


# ── 双维度因子定义 ─────────────────────────────────────────────────────────────

_FUND_WEIGHTS = {
    "size":     0.30,   # 市值体量
    "profit":   0.25,   # 净利规模
    "growth":   0.20,   # 净利同比
    "rev":      0.10,   # 营收同比
    "cheap":    0.15,   # 低估值(反向PE)
}
_VOL_WEIGHTS = {
    "mom60":    0.25,   # 60日动量
    "mom20":    0.15,   # 20日动量
    "share":    0.25,   # 成交额占比
    "turnover": 0.10,   # 换手率
    "limit":    0.10,   # 涨停次数
    "excess":   0.15,   # 板块超额收益
}
_FUND_LABEL = {
    "size": "市值体量", "profit": "净利规模", "growth": "净利增速",
    "rev": "营收增速", "cheap": "估值偏低",
}
_VOL_LABEL = {
    "mom60": "60日动量", "mom20": "20日动量", "share": "成交额占比",
    "turnover": "换手活跃", "limit": "涨停龙头", "excess": "跑赢板块",
}


# ── 数据准备 ───────────────────────────────────────────────────────────────────

def _limit_threshold(code: str) -> float:
    """涨停判定阈值:创业板/科创板 20cm,其余主板 10cm(北交所已在入口剔除)。"""
    return 19.8 if code[:3] in ("300", "301", "688", "689") else 9.8


def _perf_map_sync() -> dict[str, dict]:
    """全市场业绩映射 {code: {growth, rev_yoy, netprofit}},东财 datacenter。

    报告期用 ``jegap.latest_report_period``(已过披露截止日的最近一期,数据完整
    优先);按报告期缓存 12h。抓取失败返回空 dict -- 基本面评分自动降级为
    市值+PE(权重归一),不影响量价侧。"""
    period = jegap.latest_report_period()
    ck = f"sector_leaders:perf:{period}"
    cached = db_cache.get(ck, _TTL_PERF)
    if cached and cached.get("perf"):
        return cached["perf"]
    try:
        rows = jegap._fetch_pages(
            "RPT_LICO_FN_CPD", period,
            "SECURITY_CODE,SJLTZ,YSTZ,PARENT_NETPROFIT",
            "NOTICE_DATE",
        )
    except Exception as e:
        logger.warning(f"sector-leaders perf fetch failed: {e}")
        return {}
    perf: dict[str, dict] = {}
    for row in rows:
        code = str(row.get("SECURITY_CODE") or "").strip().zfill(6)
        if not code or code in perf:
            continue
        netprofit = _safe_float(row.get("PARENT_NETPROFIT"))
        if netprofit is None and row.get("PARENT_NETPROFIT") is not None:
            continue  # 有值但解析失败
        perf[code] = {
            "growth":   _safe_float(row.get("SJLTZ")),
            "rev_yoy":  _safe_float(row.get("YSTZ")),
            "netprofit": netprofit,
        }
    if perf:
        db_cache.set(ck, {"perf": perf}, _TTL_PERF, category="sector")
        logger.info(f"sector-leaders perf loaded: {len(perf)} stocks ({period})")
    return perf


def _unit_multiplier(q: dict | None, vol_median: float | None) -> float:
    """判定 stock_kline.volume 的单位(手->×100 / 股->×1),归一到股口径。

    本地 K 线由两个源混灌:腾讯 fqkline(volume=手)与新浪兜底(volume=股),
    且预热器盘中增量补数时源会切换,**同一股票不同时段的单位都可能不同**,
    故按每股近5日 volume 中位数逐股判定。双锚,任一锚证伪「手」即判「股」:
      1. 手口径隐含日成交额 = price×vol×100 > 500亿(A股单股单日极值之上) -> 荒谬;
      2. 手口径隐含日换手率 = vol×100/总股本 > 50%(仅上市首日级别) -> 荒谬。
    反向(超低换手冷门股的股口径被默认成手)只会低估成交额,且发生在低占比
    区间,对「高占比=龙头」的横截面分位几乎无影响,宁漏勿错。
    总股本 = market_cap/price(实时快照,全覆盖)。"""
    if not q or vol_median is None or vol_median <= 0:
        return 100.0
    price = _safe_float(q.get("price"))
    mcap = _safe_float(q.get("market_cap"))
    if not price or not mcap:
        return 100.0
    total_shares = mcap / price                     # 总股本(股)
    if price * vol_median * 100.0 > 5e10:           # 手口径下日成交额 >500亿
        return 1.0
    if vol_median * 100.0 > total_shares * 0.5:     # 手口径下日换手 >50%
        return 1.0
    return 100.0


def _kline_metrics_sync(codes: list[str], quotes: dict[str, dict]) -> dict[str, dict]:
    """近 60 交易日的量价历史指标:ret20 / ret60 / limit_days(涨停次数)/ amt5(近5日均额)。

    全向量化(不做逐股 python 循环);涨跌幅自算 -- stock_kline.change_pct 可能为空。
    成交额 = close × volume(统一股口径,volume 单位混杂见 _unit_multiplier)--
    stock_quote.turnover 在本环境为空(腾讯源 amount_wan 缺失),故量价侧统一用
    近5日均额:数据全覆盖且比单日脉冲平滑。上市不足窗口的新股对应指标缺失。"""
    if not codes:
        return {}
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
        return {}
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce")
    df = df.dropna(subset=["close", "volume"]).sort_values(["code", "date"])
    if df.empty:
        return {}

    # 每股自最新往前数的序号:0=最新K线
    df["rev_idx"] = df.groupby("code").cumcount(ascending=False)
    grouped = df.groupby("code")["close"]

    last = grouped.last()
    n = grouped.size()

    # volume 单位归一(手/股混杂 -> 股),锚=手口径隐含换手率(见 _unit_multiplier)
    vol_med5 = df[df["rev_idx"] <= 4].groupby("code")["volume"].median()
    mult = {str(c): _unit_multiplier(quotes.get(str(c)),
                                     float(vol_med5.get(c))
                                     if vol_med5.get(c) is not None else None)
            for c in last.index}
    df["vol_shares"] = df["volume"] * df["code"].map(lambda c: mult.get(str(c), 100.0))

    # 第 21/61 根(自尾向前)存在 => 可算 20/60 日收益
    c21 = df[df["rev_idx"] == 20].set_index("code")["close"]
    c61 = df[df["rev_idx"] == 60].set_index("code")["close"]
    ret20 = ((last / c21 - 1.0) * 100).where(n >= 21)
    ret60 = ((last / c61 - 1.0) * 100).where(n >= 61)

    # 涨停次数:近60根的日涨幅 >= 阈值(按代码 20cm/10cm)
    chg = df.groupby("code")["close"].pct_change() * 100.0
    th = df["code"].map(lambda c: _limit_threshold(str(c)))
    is_limit = (chg >= th) & (df["rev_idx"] <= 59)
    limit_days = df[is_limit].groupby("code").size()

    # 近5日均成交额(元,已归一股口径)
    df["amount"] = df["close"] * df["vol_shares"]
    amt5 = df[df["rev_idx"] <= 4].groupby("code")["amount"].mean().where(n >= 5)

    out: dict[str, dict] = {}
    for code in last.index:
        code = str(code)
        out[code] = {
            "ret20":  round(float(ret20[code]), 2) if code in ret20.index and pd.notna(ret20[code]) else None,
            "ret60":  round(float(ret60[code]), 2) if code in ret60.index and pd.notna(ret60[code]) else None,
            "limit_days": int(limit_days.get(code, 0)),
            "amt5":   round(float(amt5[code]), 2) if code in amt5.index and pd.notna(amt5[code]) else None,
        }
    return out


def _quotes_sync(codes: list[str]) -> dict[str, dict]:
    """全市场实时快照 quote_get_many(分批安全)。"""
    out: dict[str, dict] = {}
    for i in range(0, len(codes), 500):
        out.update(db_cache.quote_get_many(codes[i:i + 500]))
    return out


# ── 评分与组装 ─────────────────────────────────────────────────────────────────

def _reason(pctiles: dict[str, float | None], labels: dict[str, str]) -> str:
    """归因一句话:取分位最高的前2个因子 --「市值体量·板块前3%｜净利增速·板块前8%」。"""
    valid = [(f, p) for f, p in pctiles.items() if p is not None]
    if not valid:
        return ""
    valid.sort(key=lambda x: x[1], reverse=True)
    parts = []
    for f, p in valid[:2]:
        top = max(1, round(100 - p))
        parts.append(f"{labels[f]}·板块前{top}%")
    return "｜".join(parts)


def _score_stocks(stocks: list[dict], weights: dict[str, float],
                  labels: dict[str, str], factor_fn) -> list[dict]:
    """板块内横截面分位合成评分。``factor_fn(stock) -> {factor: raw|None}``。

    缺因子按可用权重归一(同拥挤度);返回按评分降序,每只附 factors/contrib/reason。"""
    raws = [factor_fn(s) for s in stocks]
    pct_by_factor: dict[str, dict[int, float]] = {}
    for f in weights:
        pct_by_factor[f] = _pctile_map([(i, r.get(f)) for i, r in enumerate(raws)])

    scored = []
    for i, s in enumerate(stocks):
        num = den = 0.0
        factors: dict[str, float | None] = {}
        contrib: dict[str, float | None] = {}
        for f, w in weights.items():
            p = pct_by_factor[f].get(i)
            factors[f] = p
            if p is not None:
                num += w * p
                den += w
        score = round(num / den, 1) if den else 50.0
        for f, w in weights.items():
            p = factors[f]
            contrib[f] = round(w * p / den, 1) if (p is not None and den) else None
        scored.append({
            **s,
            "score":   score,
            "factors": factors,
            "contrib": contrib,
            "reason":  _reason(factors, labels),
        })
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored


def _fund_raw(s: dict) -> dict:
    """基本面因子原始值(cheap 为反向PE:PE 越低值越高)。"""
    pe = s.get("pe")
    cheap = -pe if (pe is not None and pe > 0) else None
    return {
        "size":   s.get("market_cap"),
        "profit": s.get("netprofit"),
        "growth": s.get("growth"),
        "rev":    s.get("rev_yoy"),
        "cheap":  cheap,
    }


def _vol_raw(s: dict) -> dict:
    """量价因子原始值(share/excess 由调用方预先注入个股 dict)。"""
    return {
        "mom60":    s.get("ret60"),
        "mom20":    s.get("ret20"),
        "share":    s.get("amount_share"),
        "turnover": s.get("turnover_rate"),
        "limit":    s.get("limit_days"),
        "excess":   s.get("excess_ret"),
    }


def _leader_payload(top: dict) -> dict:
    """Top1 龙头的对外结构(关键值 + 归因 + 梯队)。"""
    return {
        "code":          top["code"],
        "name":          top["name"],
        "score":         top["score"],
        "price":         top.get("price"),
        "change_pct":    top.get("change_pct"),
        "reason":        top.get("reason"),
        "factors":       top.get("factors"),
        "contrib":       top.get("contrib"),
        # 关键值(基本面侧)
        "market_cap":    top.get("market_cap"),
        "pe":            top.get("pe"),
        "growth":        top.get("growth"),
        "rev_yoy":       top.get("rev_yoy"),
        # 关键值(量价侧)
        "ret20":         top.get("ret20"),
        "ret60":         top.get("ret60"),
        "amount_share":  top.get("amount_share"),
        "amt5":          top.get("amt5"),
        "turnover_rate": top.get("turnover_rate"),
        "limit_days":    top.get("limit_days"),
        "excess_ret":    top.get("excess_ret"),
    }


def _compute_leaders_sync(kind: str) -> dict:
    """主计算:板块归属 + 行情 + 业绩 + 日K -> 每板块双龙头。纯同步(线程池跑)。"""
    db_kind = _KIND_MAP[kind]

    # 1) 板块归属:一次 SQL 拿全部成分(code->board)
    try:
        rows = db_cache._conn().execute(
            "SELECT board, code, name FROM sector_constituents WHERE kind=?",
            (db_kind,),
        ).fetchall()
    except Exception as e:
        logger.warning(f"sector-leaders constituents load failed: {e}")
        rows = []
    if not rows:
        return {"kind": kind, "kind_label": _KIND_LABEL.get(kind, kind),
                "count": 0, "boards": [],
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
        if code not in board_of:          # 一股多板取第一个
            board_of[code] = board
            name_of[code] = (r["name"] or "").strip()

    all_codes = list(board_of.keys())
    quotes = _quotes_sync(all_codes)
    perf = _perf_map_sync()
    kline = _kline_metrics_sync(all_codes, quotes)

    perf_hit = sum(1 for c in all_codes if c in perf)
    perf_coverage = round(perf_hit / len(all_codes), 3) if all_codes else 0.0

    # 2) 逐板块组装个股 + 横截面评分
    out_boards: list[dict] = []
    for board, codes in groups.items():
        stocks: list[dict] = []
        for code in codes:
            q = quotes.get(code) or {}
            name = (q.get("name") or name_of.get(code) or "").strip()
            if not name or "ST" in name.upper() or "退" in name:
                continue
            if code[0] in "489":          # 北交所/B股/老三板,流动性规则特殊
                continue
            pf = perf.get(code) or {}
            kl = kline.get(code) or {}
            stocks.append({
                "code": code,
                "name": name,
                "price":         _safe_float(q.get("price")),
                "change_pct":    _safe_float(q.get("change_pct")),
                "market_cap":    _safe_float(q.get("market_cap")),
                "pe":            _safe_float(q.get("pe")),
                "turnover":      _safe_float(q.get("turnover")),
                "turnover_rate": _safe_float(q.get("turnover_rate")),
                # 业绩(缺失为 None)
                "growth":        pf.get("growth"),
                "rev_yoy":       pf.get("rev_yoy"),
                "netprofit":     pf.get("netprofit"),
                # 日K指标
                "ret20":         kl.get("ret20"),
                "ret60":         kl.get("ret60"),
                "limit_days":    kl.get("limit_days"),
                "amt5":          kl.get("amt5"),
            })
        if len(stocks) < _MIN_STOCKS:
            continue

        # 板块级统计(自算,不依赖 sector_boards -- 申万/概念无板块行情)。
        # 成交额用近5日均额合计(quote.turnover 本环境为空)
        chgs = [s["change_pct"] for s in stocks if s["change_pct"] is not None]
        total_amount = sum(s["amt5"] or 0 for s in stocks)
        ret60s = [s["ret60"] for s in stocks if s["ret60"] is not None]
        avg_ret60 = sum(ret60s) / len(ret60s) if ret60s else None

        # 量价的板块相对因子:近5日成交额占比 / 60日超额收益
        for s in stocks:
            s["amount_share"] = (
                round(s["amt5"] / total_amount * 100, 2)
                if (s["amt5"] and total_amount) else None
            )
            s["excess_ret"] = (
                round(s["ret60"] - avg_ret60, 2)
                if (s["ret60"] is not None and avg_ret60 is not None) else None
            )

        fund = _score_stocks(stocks, _FUND_WEIGHTS, _FUND_LABEL, _fund_raw)
        vol = _score_stocks(stocks, _VOL_WEIGHTS, _VOL_LABEL, _vol_raw)
        if not fund or not vol:
            continue

        out_boards.append({
            "name":        board,
            "change_pct":  round(sum(chgs) / len(chgs), 2) if chgs else None,
            "amount":      round(total_amount, 2) if total_amount else None,
            "up_count":    sum(1 for c in chgs if c > 0),
            "down_count":  sum(1 for c in chgs if c < 0),
            "stock_count": len(stocks),
            "fundamental": _leader_payload(fund[0]),
            "volume":      _leader_payload(vol[0]),
            "fund_ladder": [{"code": x["code"], "name": x["name"], "score": x["score"]}
                            for x in fund[:3]],
            "vol_ladder":  [{"code": x["code"], "name": x["name"], "score": x["score"]}
                            for x in vol[:3]],
            "resonance":   fund[0]["code"] == vol[0]["code"],
        })

    # 板块按成交额(市场热度)降序
    out_boards.sort(key=lambda b: b.get("amount") or 0, reverse=True)

    resonance = [b["name"] for b in out_boards if b["resonance"]]
    return {
        "kind":          kind,
        "kind_label":    _KIND_LABEL.get(kind, kind),
        "count":         len(out_boards),
        "perf_period":   jegap.latest_report_period(),
        "perf_coverage": perf_coverage,
        "generated_at":  _dt.datetime.now().isoformat(timespec="seconds"),
        "summary": {
            "resonance_count": len(resonance),
            "resonance_boards": resonance[:10],
            # 全市场量价龙头评分最高的前5板块(人气焦点)
            "hottest": [
                {"name": b["name"], "score": b["volume"]["score"]}
                for b in sorted(out_boards, key=lambda x: x["volume"]["score"], reverse=True)[:5]
            ],
        },
        "boards": out_boards,
    }


# ── 端点 ───────────────────────────────────────────────────────────────────────

@router.get("")
async def get_sector_leaders(
    kind: str = Query("sw", enum=list(_KIND_MAP),
                      description="sw=申万一级(全市场) / industry=新浪行业 / concept=概念"),
    refresh: bool = Query(False, description="强制重算(忽略缓存)"),
):
    """全部板块的双龙头榜:基本面龙头(核心资产)× 市场量价龙头(资金焦点)。

    每板块输出双维度的 Top1(评分/关键值/归因)+ 前3梯队;双龙头同一只时
    ``resonance=true``。结果缓存 20 分钟;成分股/业绩未就绪时返回空列表与原因。"""
    ck = f"sector_leaders:{kind}"
    if not refresh:
        cached = db_cache.get(ck, _TTL_RESULT)
        if cached:
            return cached
    try:
        result = await asyncio.to_thread(_compute_leaders_sync, kind)
    except Exception as e:
        logger.warning(f"sector-leaders compute failed ({kind}): {e}")
        raise HTTPException(status_code=503, detail=f"龙头股计算失败: {e}")
    if result.get("count"):
        db_cache.set(ck, result, _TTL_RESULT, category="sector")
    return result
