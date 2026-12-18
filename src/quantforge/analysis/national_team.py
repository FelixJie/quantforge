"""国家队调仓指标（National Team Position Tracker）。

「国家队」= A 股维稳/长线国家队资金，四个成员：
  · 中央汇金资产管理有限责任公司（汇金资管，2024 起主要增持工具已转向宽基 ETF）
  · 中央汇金投资有限责任公司（汇金投资，银行母公司持股，常年不动，作背景参照）
  · 中国证券金融股份有限公司（证金）
  · 全国社保基金（各投资组合，HOLDER_TYPE 反查）

数据源：东方财富 datacenter 十大流通股东表 ``RPT_F10_EH_FREEHOLDERS``。
该表支持「按股东名称 / 股东类型 + 报告期」**反向全市场查询**（本模块的核心取数思路），
一条分页查询即可拿到某机构当期出现在全市场哪些股票的十大流通股东里，
字段含持股数 / 占流通比 / 持仓市值。LIKE 不被支持，故汇金/证金用精确全名等值匹配，
社保用 HOLDER_TYPE 等值匹配（覆盖「全国社保基金XXX组合」与「XX基金-社保基金XXXX组合」
两种命名）。

口径说明：
  · 只统计**十大流通股东**内可见的持仓，跌出十大的减仓/清仓仅能标记为「退出十大」，
    未必等于清仓（数据源固有局限，akshare 同源同限）。
  · 调仓方向自算：对 (成员组, 个股) 按期求和持股数后跨期比较——
    社保组合会轮换（一一六组合 <-> 一一八组合），必须组内聚合后再比，
    否则全是假「新进/退出」。东财自带的 HOLD_NUM_CHANGE 文本字段不做依赖。
  · 增减金额为估算：变动股数 × 最新期股价（HOLDER_MARKET_CAP/HOLD_NUM），
    新进=全额、退出=上期全额（偏保守口径）。

ETF 视角已独立为 ``analysis/etf_flow``（宽基 ETF 日频资金监测——交易所官方
份额快照差分，国家队动向的主战场），本模块只保留个股十大流通股东信号。
"""

from __future__ import annotations

import datetime as _dt
from concurrent.futures import ThreadPoolExecutor

from loguru import logger

# ── 常量 ───────────────────────────────────────────────────────────────────────

_BASE = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_HEADERS = {"User-Agent": "Mozilla/5.0",
            "Referer": "https://data.eastmoney.com/"}
_PAGE_SIZE = 500
_TIMEOUT = 12
_MAX_PAGES = 20          # 单期单组上限 1 万行（社保峰值约 800 行，远够）
_FETCH_CONCURRENCY = 6   # (组 × 期) 并发拉取
_DEFAULT_PERIODS = 8     # 默认回看 8 个报告期（2 年）

# 国家队成员组：key -> 展示名 + datacenter 过滤条件
#   name 精确等值 / type 为 HOLDER_TYPE 等值（社保组合族）
GROUPS: dict[str, dict] = {
    "huijin_asset": {
        "label": "汇金资管",
        "full": "中央汇金资产管理有限责任公司",
        "filter": 'HOLDER_NAME="中央汇金资产管理有限责任公司"',
    },
    "csf": {
        "label": "证金公司",
        "full": "中国证券金融股份有限公司",
        "filter": 'HOLDER_NAME="中国证券金融股份有限公司"',
    },
    "sssf": {
        "label": "社保基金",
        "full": "全国社保基金（各组合）",
        "filter": 'HOLDER_TYPE="全国社保基金"',
    },
    "huijin_parent": {
        "label": "汇金投资(银行母公司)",
        "full": "中央汇金投资有限责任公司",
        "filter": 'HOLDER_NAME="中央汇金投资有限责任公司"',
    },
}
# 汇金投资常年不动，只作背景参照，不参与全局「调仓温度」计分
_GROUP_ORDER = ["huijin_asset", "csf", "sssf", "huijin_parent"]


# ── 基础工具 ───────────────────────────────────────────────────────────────────

def _safe_float(v) -> float | None:
    try:
        f = float(v)
        if f != f or f in (float("inf"), float("-inf")):
            return None
        return f
    except Exception:
        return None


def quarter_end_dates(n: int = _DEFAULT_PERIODS,
                      today: _dt.date | None = None) -> list[str]:
    """最近 n 个已到期（<= today）的季度末日期，升序。"""
    today = today or _dt.date.today()
    y, q = today.year, (today.month - 1) // 3 + 1   # 当前季度
    ends: list[str] = []
    while len(ends) < n:
        q -= 1
        if q == 0:
            y, q = y - 1, 4
        end = _dt.date(y, 3 * q, 30 if q in (2, 3) else 31)   # Q1=3-31 Q2=6-30 Q3=9-30 Q4=12-31
        if end <= today:
            ends.append(end.isoformat())
    ends.reverse()
    return ends


def period_label(end: str) -> str:
    """'2026-06-30' -> '2026中报'。"""
    y, m = int(end[:4]), int(end[5:7])
    return f"{y}{'一季报' if m == 3 else '中报' if m == 6 else '三季报' if m == 9 else '年报'}"


# ── 数据抓取（东财 datacenter 十大流通股东反查） ─────────────────────────────

def _fetch_pages(flt: str) -> list[dict]:
    """按 filter 分页拉取十大流通股东全部行（含重试，模式同 jegap）。"""
    import time
    import requests

    rows: list[dict] = []
    total_pages, page = 1, 1
    while page <= total_pages and page <= _MAX_PAGES:
        result = None
        for attempt in range(3):
            try:
                r = requests.get(
                    _BASE,
                    params={
                        "reportName": "RPT_F10_EH_FREEHOLDERS", "columns": "ALL",
                        "sortColumns": "HOLDER_MARKET_CAP", "sortTypes": "-1",
                        "pageSize": str(_PAGE_SIZE), "pageNumber": str(page),
                        "source": "DataCenter", "client": "WEB", "filter": flt,
                    },
                    headers=_HEADERS, timeout=_TIMEOUT,
                )
                result = (r.json() or {}).get("result") or {}
                break
            except Exception as e:
                logger.warning(
                    f"national_team: datacenter page {page} try{attempt + 1} failed: {e}")
                time.sleep(0.6)
        if result is None:
            break
        data = result.get("data") or []
        if not data:
            break
        rows.extend(data)
        total_pages = result.get("pages") or 1
        page += 1
    return rows


def _fetch_group_period(group_key: str, end: str) -> list[dict]:
    """一组一个报告期的全部十大流通股东行。"""
    return _fetch_pages(f"({GROUPS[group_key]['filter']})(END_DATE='{end}')")


# ── 聚合与调仓判定（纯函数，供单测） ────────────────────────────────────────────

def _agg_rows(rows: list[dict]) -> dict[str, dict]:
    """一个 (组, 期) 的原始行 -> {code: 汇总}。组内多持有人（社保多组合）求和。"""
    stocks: dict[str, dict] = {}
    for r in rows or []:
        code = str(r.get("SECURITY_CODE") or "").strip()
        if not code:
            continue
        hold = int(_safe_float(r.get("HOLD_NUM")) or 0)
        mcap = _safe_float(r.get("HOLDER_MARKET_CAP")) or 0.0
        s = stocks.setdefault(code, {
            "code": code,
            "name": r.get("SECURITY_NAME_ABBR") or code,
            "hold_num": 0, "mcap": 0.0, "ratio": 0.0,
            "rank_min": 99, "holders": [],
        })
        s["hold_num"] += hold
        s["mcap"] += mcap
        s["ratio"] += _safe_float(r.get("FREE_HOLDNUM_RATIO")) or 0.0
        rk = int(_safe_float(r.get("HOLDER_RANK")) or 99)
        s["rank_min"] = min(s["rank_min"], rk)
        hname = (r.get("HOLDER_NAME") or "").strip()
        if hname and hname not in s["holders"]:
            s["holders"].append(hname)
    return stocks


def classify_moves(prev: dict[str, dict], cur: dict[str, dict]) -> dict[str, dict]:
    """跨期调仓判定：对每个 code 输出 change / 股数变动 / 金额变动(估)。

    change: new 新进 / add 增持 / reduce 减持 / exit 退出十大 / hold 不变。
    金额口径：变动股数 × 当期股价（cur.mcap/cur.hold_num；exit 用上期价）。
    """
    out: dict[str, dict] = {}
    for code, c in cur.items():
        price = (c["mcap"] / c["hold_num"]) if c["hold_num"] > 0 else 0.0
        p = prev.get(code)
        if p is None:
            out[code] = {**c, "change": "new", "chg_shares": c["hold_num"],
                         "chg_mcap": c["mcap"], "price": price}
        else:
            d = c["hold_num"] - p["hold_num"]
            chg = d * price
            out[code] = {**c, "change": ("add" if d > 0 else "reduce" if d < 0 else "hold"),
                         "chg_shares": d, "chg_mcap": chg, "price": price}
    for code, p in prev.items():
        if code in cur:
            continue
        pprice = (p["mcap"] / p["hold_num"]) if p["hold_num"] > 0 else 0.0
        out[code] = {**p, "change": "exit", "chg_shares": -p["hold_num"],
                     "chg_mcap": -p["mcap"], "price": pprice}
    return out


def _summarize(moves: dict[str, dict]) -> dict:
    """一组（或全局）一期的调仓汇总。"""
    cnt = {"new": 0, "add": 0, "reduce": 0, "exit": 0, "hold": 0}
    mcap = 0.0            # 当期合计持仓市值（元）
    inflow = 0.0          # 增持口径净流入（元，估算）
    holding = 0           # 当期现身个股数
    for m in moves.values():
        cnt[m["change"]] += 1
        if m["change"] != "exit":
            holding += 1
            mcap += m["mcap"]
        chg = m["chg_mcap"]
        if m["change"] in ("new", "add"):
            inflow += chg
        elif m["change"] in ("reduce", "exit"):
            inflow += chg   # exit 的 chg_mcap 已为负
    return {"stocks": holding, "mcap": mcap, "counts": cnt, "net_inflow": inflow}


def _top_moves(moves: dict[str, dict], kinds: tuple[str, ...],
               limit: int = 50) -> list[dict]:
    """某几类调仓的明细榜（按 |金额| 降序）。"""
    items = [m for m in moves.values() if m["change"] in kinds]
    items.sort(key=lambda m: abs(m["chg_mcap"]), reverse=True)
    return items[:limit]


# ── 主构建 ─────────────────────────────────────────────────────────────────────

def build_overview(periods: int = _DEFAULT_PERIODS) -> dict:
    """拉取近 n 期国家队全部持仓，算调仓指标。同步阻塞（秒~分钟级），路由层放后台。"""
    ends = quarter_end_dates(periods)

    # 1) 并发拉全 (组, 期)
    jobs = [(g, e) for e in ends for g in _GROUP_ORDER]
    with ThreadPoolExecutor(_FETCH_CONCURRENCY) as pool:
        results = list(pool.map(lambda t: (t, _fetch_group_period(*t)), jobs))
    raw: dict[tuple[str, str], list[dict]] = {k: v for k, v in results}
    for (g, e), rows in results:
        logger.info(f"national_team: {GROUPS[g]['label']} {e} rows={len(rows)}")

    # 丢弃完全无数据的期（理论上仅可能出现在未来期，防御性处理）
    ends = [e for e in ends if any(raw.get((g, e)) for g in _GROUP_ORDER)]
    if not ends:
        raise RuntimeError("国家队持仓数据拉取失败（datacenter 不可达或返回为空）")

    # 2) 逐组逐期聚合
    agg: dict[str, dict[str, dict[str, dict]]] = {}
    for g in _GROUP_ORDER:
        agg[g] = {e: _agg_rows(raw.get((g, e))) for e in ends}

    # 3) 跨期调仓判定 + 组级趋势
    latest = ends[-1]
    group_summary: dict[str, dict] = {}
    group_moves: dict[str, dict[str, dict]] = {}
    for g in _GROUP_ORDER:
        trend, per_period_moves = [], {}
        for i, e in enumerate(ends):
            moves = classify_moves(agg[g].get(ends[i - 1], {}) if i else {}, agg[g][e])
            per_period_moves[e] = moves
            s = _summarize(moves)
            trend.append({"period": e, "label": period_label(e), "baseline": i == 0,
                          "stocks": s["stocks"], "mcap_yi": round(s["mcap"] / 1e8, 2),
                          "new": 0 if i == 0 else s["counts"]["new"],
                          "add": 0 if i == 0 else s["counts"]["add"],
                          "reduce": 0 if i == 0 else s["counts"]["reduce"],
                          "exit": 0 if i == 0 else s["counts"]["exit"],
                          "net_inflow_yi": 0.0 if i == 0 else round(s["net_inflow"] / 1e8, 2)})
        group_moves[g] = per_period_moves
        s = _summarize(per_period_moves[latest])
        group_summary[g] = {
            "label": GROUPS[g]["label"], "full": GROUPS[g]["full"], **trend[-1],
            "counts": s["counts"], "mcap_yi": round(s["mcap"] / 1e8, 2),
            "top_new": _row_view(_top_moves(per_period_moves[latest], ("new",), 5)),
            "top_add": _row_view(_top_moves(per_period_moves[latest], ("add",), 5)),
            "top_reduce": _row_view(_top_moves(per_period_moves[latest], ("reduce",), 5)),
        }

    # 4) 全局（跨组个股去重 union）趋势与最新期汇总
    union_trend = []
    for i, e in enumerate(ends):
        prev_union = {}
        if i:
            for g in _GROUP_ORDER:
                for code, s in agg[g].get(ends[i - 1], {}).items():
                    t = prev_union.setdefault(code, {"hold_num": 0, "mcap": 0.0})
                    t["hold_num"] += s["hold_num"]; t["mcap"] += s["mcap"]
        cur_union = {}
        for g in _GROUP_ORDER:
            for code, s in agg[g][e].items():
                t = cur_union.setdefault(code, {"hold_num": 0, "mcap": 0.0})
                t["hold_num"] += s["hold_num"]; t["mcap"] += s["mcap"]
        moves = classify_moves(prev_union, cur_union)
        s = _summarize(moves)
        union_trend.append({"period": e, "label": period_label(e), "baseline": i == 0,
                            "stocks": s["stocks"], "mcap_yi": round(s["mcap"] / 1e8, 2),
                            "new": 0 if i == 0 else s["counts"]["new"],
                            "add": 0 if i == 0 else s["counts"]["add"],
                            "reduce": 0 if i == 0 else s["counts"]["reduce"],
                            "exit": 0 if i == 0 else s["counts"]["exit"],
                            "net_inflow_yi": 0.0 if i == 0 else round(s["net_inflow"] / 1e8, 2)})

    # 5) 最新期全局调仓明细（新进/增持/减持/退出 四榜——精简版不再输出逐股
    #    完整持仓明细与分组切换，日频国家队动向看 etf_flow）
    latest_union_moves = classify_moves(
        {c: t for g in _GROUP_ORDER for c, t in agg[g].get(ends[-2], {}).items()}
        if len(ends) > 1 else {},
        {c: t for g in _GROUP_ORDER for c, t in agg[g][latest].items()},
    )

    moves_out = {
        "new": _row_view(_top_moves(latest_union_moves, ("new",))),
        "add": _row_view(_top_moves(latest_union_moves, ("add",))),
        "reduce": _row_view(_top_moves(latest_union_moves, ("reduce",))),
        "exit": _row_view(_top_moves(latest_union_moves, ("exit",))),
    }

    payload = {
        "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "latest_period": latest, "latest_label": period_label(latest),
        "prev_period": ends[-2] if len(ends) > 1 else None,
        "periods": ends,
        "global": {"trend": union_trend, **_union_latest_block(group_moves, latest)},
        "moves": moves_out,
        "signals": _build_signals(union_trend, group_summary, moves_out),
        "notes": [
            "口径：仅统计十大流通股东内可见持仓；「退出」= 跌出十大流通股东，未必清仓。",
            "增减金额为估算（变动股数 × 当期股价）；新进按全额、退出按上期全额计。",
            "社保组合存在轮换（组合号变更），组内聚合后比较，避免误判新进/退出。",
            "汇金近年主要增持工具为宽基 ETF——日频动向请看「宽基ETF资金」页签。",
        ],
    }
    return payload


def _union_latest_block(group_moves: dict, latest: str) -> dict:
    """最新期全局汇总卡数据。"""
    all_moves: dict[str, dict] = {}
    for g in _GROUP_ORDER:
        for code, m in group_moves[g][latest].items():
            if code in all_moves:
                t = all_moves[code]
                t["mcap"] += m["mcap"]; t["chg_mcap"] += m["chg_mcap"]
                if m["change"] in ("new", "add") and t["change"] not in ("new", "add"):
                    t["change"] = m["change"]
                elif m["change"] == "new":
                    t["change"] = "new"
            else:
                all_moves[code] = dict(m)
    s = _summarize(all_moves)
    return {"counts": s["counts"], "stocks": s["stocks"],
            "mcap_yi": round(s["mcap"] / 1e8, 2),
            "net_inflow_yi": round(s["net_inflow"] / 1e8, 2)}


def _row_view(items: list[dict]) -> list[dict]:
    """明细行瘦身输出。"""
    out = []
    for m in items:
        out.append({
            "code": m["code"], "name": m["name"], "change": m["change"],
            "hold_num": m["hold_num"], "ratio": round(m["ratio"], 3),
            "mcap_yi": round(m["mcap"] / 1e8, 2), "chg_shares": m["chg_shares"],
            "chg_mcap_yi": round(m["chg_mcap"] / 1e8, 2),
            "holders": m.get("holders", [])[:2],
        })
    return out


def _build_signals(union_trend: list[dict], group_summary: dict,
                   moves: dict) -> list[str]:
    """规则化文字解读（不走 AI，模式同 jegap）。"""
    if not union_trend:
        return []
    cur = union_trend[-1]
    sig: list[str] = []
    net = cur.get("net_inflow_yi") or 0.0
    if net > 0:
        sig.append(f"{cur['label']}国家队整体处于<b>净增持</b>周期：估算净流入约 "
                   f"<b>{net:.1f} 亿</b>（新进 {cur['new']} 只 + 增持 {cur['add']} 只 "
                   f"vs 减持 {cur['reduce']} 只 + 退出十大 {cur['exit']} 只）。")
    elif net < 0:
        sig.append(f"{cur['label']}国家队整体处于<b>净减持</b>周期：估算净流出约 "
                   f"<b>{abs(net):.1f} 亿</b>（新进 {cur['new']} 只 + 增持 {cur['add']} 只 "
                   f"vs 减持 {cur['reduce']} 只 + 退出十大 {cur['exit']} 只）。")
    else:
        sig.append(f"{cur['label']}国家队调仓基本均衡，无明显方向。")

    # 各成员一句话
    for g in ("huijin_asset", "csf", "sssf"):
        s = group_summary.get(g) or {}
        if not s:
            continue
        verb = "净增持" if (s.get("net_inflow_yi") or 0) > 0 else (
            "净减持" if (s.get("net_inflow_yi") or 0) < 0 else "持仓持平")
        sig.append(f"{s['label']}：现身 {s['stocks']} 只 / 持仓约 {s['mcap_yi']:.0f} 亿，"
                   f"本期{verb}（{s.get('net_inflow_yi') or 0:.1f} 亿）。")

    # 最大单笔新进/增持
    if moves.get("new"):
        t = moves["new"][0]
        sig.append(f"最大单笔新进：<b>{t['name']}({t['code']})</b>，约 {t['mcap_yi']:.1f} 亿。")
    if moves.get("add"):
        t = moves["add"][0]
        sig.append(f"最大单笔增持：<b>{t['name']}({t['code']})</b>，约 +{t['chg_mcap_yi']:.1f} 亿。")

    # 汇金资管个股持仓萎缩提示（ETF 工具化时代背景）
    hj = group_summary.get("huijin_asset") or {}
    if hj and (hj.get("stocks") or 0) <= 30:
        sig.append("汇金资管个股十大流通股东持仓已高度收缩——近年汇金主要增持工具为"
                   "<b>宽基 ETF</b>，判断国家队动向请切到「宽基ETF资金」页签看日频数据。")
    return sig
