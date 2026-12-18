"""
资金面/筹码 API (基于 a-stock-data 3.1)
- 融资融券明细
- 大宗交易
- 股东户数变化
- 分红送转历史
- 个股资金流向(分钟/120日,120日落库供主力行为识别复用)
- 主力行为识别:放量滞涨出货信号
"""

from __future__ import annotations

import asyncio
import requests
from fastapi import APIRouter

from quantforge.data.feed.em_mirror import EM_PUSH2_HOST

router = APIRouter(prefix="/capital", tags=["capital"])

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"

def _eastmoney_datacenter(report_name: str, columns: str = "ALL",
                          filter_str: str = "", page_size: int = 50,
                          sort_columns: str = "", sort_types: str = "-1") -> list[dict]:
    """东财数据中心统一查询"""
    params = {
        "reportName": report_name, "columns": columns,
        "filter": filter_str, "pageNumber": "1", "pageSize": str(page_size),
        "sortColumns": sort_columns, "sortTypes": sort_types,
        "source": "WEB", "client": "WEB",
    }
    try:
        r = requests.get(DATACENTER_URL, params=params, headers={"User-Agent": UA}, timeout=15)
        d = r.json()
        if d.get("result") and d["result"].get("data"):
            return d["result"]["data"]
    except Exception:
        pass
    return []

# --- 融资融券 ---
@router.get("/margin/{code}")
async def get_margin_trading(code: str, page_size: int = 50):
    """融资融券明细"""
    def fetch():
        return _eastmoney_datacenter(
            "RPTA_APP_MARGINTRADEDETAILS",
            filter_str=f"(SECURITY_CODE=\"{code}\")",
            sort_columns="TRADE_DATE",
            sort_types="-1",
            page_size=page_size,
        )
    data = await asyncio.to_thread(fetch)
    return {"code": code, "count": len(data), "data": data}

# --- 大宗交易 ---
@router.get("/block_trade/{code}")
async def get_block_trades(code: str, page_size: int = 50):
    """大宗交易 - 成交价/量/买卖方/溢价率"""
    def fetch():
        return _eastmoney_datacenter(
            "RPT_DAILYBLOCKTRADE",
            filter_str=f"(SECURITY_CODE=\"{code}\")",
            sort_columns="TRADE_DATE",
            sort_types="-1",
            page_size=page_size,
        )
    data = await asyncio.to_thread(fetch)
    return {"code": code, "count": len(data), "data": data}

# --- 股东户数 ---
@router.get("/holder_count/{code}")
async def get_holder_count(code: str, page_size: int = 20):
    """股东户数变化 - 季度更新"""
    def fetch():
        return _eastmoney_datacenter(
            "RPT_HOLDERNUM",
            filter_str=f"(SECURITY_CODE=\"{code}\")",
            sort_columns="END_DATE",
            sort_types="-1",
            page_size=page_size,
        )
    data = await asyncio.to_thread(fetch)
    return {"code": code, "count": len(data), "data": data}

# --- 分红送转 ---
@router.get("/dividend/{code}")
async def get_dividends(code: str, page_size: int = 30):
    """分红送转历史"""
    def fetch():
        return _eastmoney_datacenter(
            "RPT_SHAREBONUS_DET",
            filter_str=f"(SECURITY_CODE=\"{code}\")",
            sort_columns="NOTICE_DATE",
            sort_types="-1",
            page_size=page_size,
        )
    data = await asyncio.to_thread(fetch)
    return {"code": code, "count": len(data), "data": data}

# --- 个股资金流向 (分钟级 + 120日) ---
def _eastmoney_push2_funds(code: str) -> list[dict]:
    """东财 push2 分钟级资金流向 (主力/大单/中单/小单)；域名经 em_mirror 统一管理。

    走 fflow/kline/get（klt=1）——旧代码用 details/get，但该接口返回的是
    逐笔明细(data.details)，klines 恒空（2026-09-14 修正）。
    """
    url = f"https://{EM_PUSH2_HOST}/api/qt/stock/fflow/kline/get"
    params = {
        "fields1": "f1,f2,f3,f7",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65",
        "ut": "fa5fd1943c7b386f172d6893dbfba10b",
        "klt": "1",
        "lmt": "240",
        "secid": f"0.{code}" if code.startswith(("0", "3")) else f"1.{code}",
        "_": str(int(__import__("time").time() * 1000)),
    }
    try:
        r = requests.get(url, params=params, headers={"User-Agent": UA}, timeout=10)
        d = r.json()
        return d.get("data", {}).get("klines", [])
    except Exception:
        return []

@router.get("/funds_minute/{code}")
async def get_funds_minute(code: str):
    """个股资金流向 分钟级 - 主力/大单/中单/小单"""
    def fetch():
        return _eastmoney_push2_funds(code)
    data = await asyncio.to_thread(fetch)
    return {"code": code, "count": len(data), "data": data}

def _eastmoney_push2his_funds_120(code: str) -> list[dict]:
    """东财 push2his 120日资金流向"""
    url = f"https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get"
    params = {
        "lmt": "120",
        "klt": "101",
        "secid": f"0.{code}" if code.startswith(("0", "3")) else f"1.{code}",
        "fields1": "f1,f2,f3,f7",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65",
        "_": str(int(__import__("time").time() * 1000)),
    }
    try:
        r = requests.get(url, params=params, headers={"User-Agent": UA}, timeout=10)
        d = r.json()
        return d.get("data", {}).get("klines", [])
    except Exception:
        return []


def _parse_funds_120d_klines(klines: list[str]) -> list[dict]:
    """解析东财 push2his 120日资金流 klines(逗号分隔字符串)为结构化行。

    字段顺序(实测 fields2=f51..f65)::

        f51 日期, f52 主力净流入, f53 小单净流入, f54 中单净流入,
        f55 大单净流入, f56 超大单净流入, f57 主力净流入占比(%), ...
        (主力 = 超大单 + 大单,见 f52)
    """
    rows: list[dict] = []
    for k in klines or []:
        p = k.split(",")
        if len(p) < 7:
            continue
        try:
            rows.append({
                "date": str(p[0])[:10],
                "main_net": float(p[1]),     # 主力净流入(元)
                "small_net": float(p[2]),    # 小单净流入(元)
                "mid_net": float(p[3]),      # 中单净流入(元)
                "big_net": float(p[4]),      # 大单净流入(元)
                "main_pct": float(p[6]),     # 主力净流入占比(%)
            })
        except (ValueError, IndexError):
            continue
    return rows


def fetch_and_store_funds_120d(code: str) -> list[dict]:
    """拉取东财120日资金流 -> 解析 -> 落库(stock_capital_flow) -> 返回行。

    落库后供主力行为识别做序列分析复用,避免每次实时拉取。
    """
    klines = _eastmoney_push2his_funds_120(code)
    rows = _parse_funds_120d_klines(klines)
    if rows:
        from quantforge.data.storage import db_cache
        db_cache.capital_flow_upsert(code, rows)
    return rows


@router.get("/funds_120d/{code}")
async def get_funds_120d(code: str, force: bool = False):
    """个股资金流向 120日 - 主力/大单/中单/小单日级净流入。

    优先读本地库(``stock_capital_flow``);库为空或 ``force=True`` 时拉取东财
    并落库。历史日不变,首次拉取后后续读库即时返回。
    """
    from quantforge.data.storage import db_cache

    def load_or_fetch():
        if not force:
            rows = db_cache.capital_flow_load(code, limit=120)
            if rows:
                return rows
        return fetch_and_store_funds_120d(code)

    data = await asyncio.to_thread(load_or_fetch)
    return {"code": code, "count": len(data), "data": data}

# --- 综合资金面汇总 ---
@router.get("/summary/{code}")
async def get_capital_summary(code: str):
    """资金面/筹码综合汇总"""
    margin = await get_margin_trading(code, page_size=30)
    block_trade = await get_block_trades(code, page_size=10)
    holder = await get_holder_count(code, page_size=10)
    dividend = await get_dividends(code, page_size=10)
    funds = await get_funds_120d(code)

    return {
        "code": code,
        "margin": margin["data"],
        "block_trade": block_trade["data"],
        "holder_count": holder["data"],
        "dividend": dividend["data"],
        "funds_120d": funds["data"],
    }


# --- 主力行为识别(出货 + 承接)---
@router.get("/mainforce/{code}")
async def get_mainforce(code: str):
    """主力行为识别 - 出货(放量滞涨)+ 承接(回调缩量有托)双信号。

    读日K(本地 ``stock_kline``)+ 日级资金流(本地 ``stock_capital_flow``,
    空则拉取东财并落库)-> 调 ``analysis.mainforce`` 输出
    ``{discharge: {...}, support: {...}}``,各含
    ``detected/level/score/reasons/msg/metrics``。
    """
    from quantforge.data.storage import db_cache
    from quantforge.analysis.mainforce import (
        detect_discharge, detect_support, MainForceConfig, SupportConfig,
        detect_accumulation, detect_control, AccumulationConfig, ControlConfig,
        compose_intent,
    )

    def compute():
        bars = db_cache.kline_load(code, period="day", limit=120)
        _empty = {"detected": False, "level": "低", "score": 0,
                  "reasons": [], "msg": "无日K数据,请先预热K线", "metrics": {}}
        if not bars:
            return {"discharge": _empty, "support": _empty, "accumulation": _empty, "control": _empty,
                    "intent": {"score": 0, "label": "➖ 主力观望", "msg": "无日K数据,无法判断主力意图", "breakdown": {}}}
        cf = db_cache.capital_flow_load(code, limit=120)
        if not cf:
            cf = fetch_and_store_funds_120d(code) or []
        mf = {
            "discharge": detect_discharge(bars, MainForceConfig(), capital_flow=cf),
            "support": detect_support(bars, SupportConfig(), capital_flow=cf),
            "accumulation": detect_accumulation(bars, AccumulationConfig(), capital_flow=cf),
            "control": detect_control(bars, ControlConfig(), capital_flow=cf),
        }
        mf["intent"] = compose_intent(mf)
        return mf

    result = await asyncio.to_thread(compute)
    return {"code": code, "mainforce": result}


# --- 暗盘资金(逐笔拆单重建,当日深度)---
def _is_market_open() -> bool:
    """粗略判断是否盘中(周一-周五 09:25-15:00),用于暗盘实时标注与缓存 TTL。"""
    import datetime as _dt
    now = _dt.datetime.now()
    if now.weekday() >= 5:
        return False
    t = now.hour * 60 + now.minute
    return 9 * 60 + 25 <= t <= 15 * 60


def _compute_darkflow(code: str) -> dict:
    """拉当日逐笔 -> detect_darkflow(含 flow4 四维)-> 返回 {code, darkflow, meta}。

    纯计算+IO,不含缓存;缓存由 _darkflow_cached / 端点处理。realtime/today 自洽计算。
    逐笔拉取失败时抛出,由调用方降级。
    """
    import datetime as _dt
    from quantforge.data.storage import db_cache
    from quantforge.data.feed.mootdx_feed import fetch_day_ticks
    from quantforge.analysis.darkflow import detect_darkflow, DarkFlowConfig

    today_str = _dt.datetime.now().strftime("%Y%m%d")
    realtime = _is_market_open()
    res = fetch_day_ticks(code)  # 可能 raise DataError
    ticks = res["ticks"]
    truncated = res["truncated"]
    # 成交额由逐笔自洽重建(dark_net 同源,比例一致);东财 main_net 取当日库值做一致性校验
    amount = sum(t["price"] * t["vol"] * 100 for t in ticks) or None
    em_main = None
    try:
        cf = db_cache.capital_flow_load(code, limit=120)
        if cf and str(cf[-1].get("date", ""))[:10].replace("-", "") == today_str:
            em_main = cf[-1].get("main_net")
    except Exception:
        pass
    df = detect_darkflow(
        ticks, DarkFlowConfig(),
        context={"amount": amount, "main_net_eastmoney": em_main,
                 "realtime": realtime, "truncated": truncated},
    )
    return {"code": code, "darkflow": df,
            "meta": {"tick_count": len(ticks), "truncated": truncated,
                     "realtime": realtime, "today": today_str, "amount": amount,
                     "consistency": df.get("metrics", {}).get("consistency")}}


def _darkflow_cached(code: str, refresh: bool = False) -> dict:
    """返回缓存的 darkflow 结果 {code, darkflow, meta};失败降级(不抛)。

    缓存盘中 120s、盘后当日不变(按日期分 key);失败回退 stale 旧值或降级空结果。
    供 /darkflow 与 /flow4 共用,避免重复逐笔拉取。
    """
    import datetime as _dt
    from quantforge.data.storage import db_cache

    today_str = _dt.datetime.now().strftime("%Y%m%d")
    realtime = _is_market_open()
    ttl = 120 if realtime else 86400
    cache_key = f"darkflow:{code}:{today_str}:v2"

    if not refresh:
        cached = db_cache.get(cache_key, ttl)
        if cached is not None:
            return {**cached, "_cached": True}

    try:
        result = _compute_darkflow(code)
    except Exception as exc:
        stale = db_cache.get_stale(cache_key)
        if stale is not None:
            return {**stale, "_stale": True, "_error": str(exc)}
        return {"code": code, "darkflow": {
            "detected": False, "level": "低", "score": 0, "reasons": [],
            "msg": f"逐笔拉取失败:{exc}", "metrics": {}, "flow4": None,
            "top_windows": []}, "meta": {"error": str(exc)}}

    db_cache.set(cache_key, result, ttl, "darkflow")
    return result


@router.get("/darkflow/{code}")
async def get_darkflow(code: str, refresh: bool = False):
    """个股暗盘资金 - 通达信逐笔拆单重建(当日深度)。

    拉当日逐笔 -> 滑窗检测主力拆单 -> 输出暗盘净额/窗口数/最强时段/方向 +
    flow4 四维(暗盘/明盘 流入流出绝对值),与日级 /mainforce 互补。

    约束:仅当日(历史逐笔无主动方向,不可回测);单股按需(翻页 3-15s,不能全市场扫);
    缓存盘中 120s、盘后当日不变(按日期分 key)。
    """
    return await asyncio.to_thread(_darkflow_cached, code, refresh)


@router.get("/flow4/{code}")
async def get_flow4(code: str, refresh: bool = False):
    """资金四象限 - 当日暗盘/明盘 流入流出(逐笔重建)+ 历史明盘净额 120 日趋势。

    复用 _darkflow_cached 拿当日 4 维(flow4),叠加 stock_capital_flow 120 日主力净额
    序列做趋势。逐笔失败时 flow4=null 但 history 仍返回。
    """
    import datetime as _dt
    from quantforge.data.storage import db_cache

    def build():
        today_str = _dt.datetime.now().strftime("%Y%m%d")
        realtime = _is_market_open()
        ttl = 120 if realtime else 86400
        cache_key = f"flow4:{code}:{today_str}:v2"

        if not refresh:
            cached = db_cache.get(cache_key, ttl)
            if cached is not None:
                return {**cached, "_cached": True}

        # 当日4维(复用 darkflow 缓存,失败降级 flow4=None)
        df_res = _darkflow_cached(code, refresh)
        df = df_res.get("darkflow", {}) or {}
        meta = dict(df_res.get("meta", {}) or {})
        if "_error" in df_res:
            meta["error"] = df_res["_error"]

        # 历史120日主力净额(读库,空则拉东财落库)
        history: list[dict] = []
        try:
            cf = db_cache.capital_flow_load(code, limit=120)
            if not cf:
                cf = fetch_and_store_funds_120d(code) or []
            history = [{
                "date": r.get("date"), "main_net": r.get("main_net"),
                "main_pct": r.get("main_pct"),
            } for r in cf]
        except Exception:
            pass

        result = {
            "code": code,
            "flow4": df.get("flow4"),
            "darkflow_summary": {
                "detected": df.get("detected"), "level": df.get("level"),
                "score": df.get("score"), "msg": df.get("msg"),
                "top_windows": df.get("top_windows", []),
            },
            "history": history,
            "meta": meta,
        }
        db_cache.set(cache_key, result, ttl, "flow4")
        return result

    return await asyncio.to_thread(build)
