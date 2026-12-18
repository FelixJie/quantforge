"""AI 物料 / AI 服务器价格趋势追踪（AI Materials Price Tracker）。

追踪 AI 算力产业链的**上游实物价格信号**，为 A 股算力链判断提供基本面锚。
实物价格没有统一免费源，按可拿到的口径分三层拼装（数据源 2026-11-23 逐一实测）：

  1) 存储现货景气（日频）—— DRAMeXchange 首页免登录可见的 DXI 指数
     （DRAM 现货综合指数，18:00 GMT+8 更新）。抓 homepage 正则解析，
     无历史回溯能力（首页只挂最新值），序列自部署日起累积。
  2) AI 服务器出货景气（月频）—— 台交所上市公司「月营收」（每月 10 日前披露，
     全市场最快的基本面月频数据）。走 FinMind ``TaiwanStockMonthRevenue``
     （匿名可用，免费档限速足够 10 只/月）。名单覆盖：
     台积电(全局) / 鸿海·广达·纬创·英业达(AI服务器) / 台达电(AI电源) /
     南亚科(DRAM) / 威刚·群联(存储模组) / 日月光(封测)。
  3) A 股算力链影子指标（日频）—— 自建「算力物料链」成分名单（存储/服务器/
     光模块/PCB/电源散热/铜连接/国产算力芯片 7 组 ~30 只），腾讯前复权日 K 现算
     等权 20/60 日动量 + 对上证指数的相对强度。落库的是动量序列（跨日可比），
     单日截面明细存 note JSON 供前端展开。

拿不到的（付费墙）：DRAMeXchange 精确合约价明细、HBM 各代单价、GPU 渠道
成交价——用 DXI + 台厂月营收 + 链内动量三个影子口径替代。

落库（data/storage/db_cache.DDL）：
  ai_material_price  date+series 主键；series ∈ DXI / DXI_PCT / CHAIN:<g> /
                     CHAIN_EXCESS20，note 存快照 JSON 或来源日期。
  tw_monthly_revenue stock_no+ym 主键，营收百万新台币 + 自算 MoM/YoY。

调度（analysis 模块惯例 run_forever）：交易日 15:40 采链内动量、18:40 采 DXI
（18:00 更新后）、每日 09:20 检查月营收新月份（10 日后才有新数）。DXI 日变动
≥1.5% / 5 日累计 ≥4% / 台厂月营收 YoY≥30% 触发事件，推送飞书（复用 push 模块
send_markdown_to_target，走汇总群通道，与 signal_push 同路）。默认开，
QF_NO_AI_MATERIALS=1 关。
"""

from __future__ import annotations

import datetime as _dt
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor

from loguru import logger

_STATE: dict = {"last_run": "", "last_status": "", "last_error": "", "running": False}

# ── A 股算力物料链成分名单（自建，参照美股映射/国家队做法；改名/换股只动这里） ────

CHAIN_GROUPS: dict[str, dict] = {
    "storage": {"label": "存储/HBM", "stocks": [
        ("300475", "香农芯创"), ("002409", "雅克科技"), ("301308", "江波龙"),
        ("688525", "佰维存储"), ("001309", "德明利"), ("000021", "深科技"),
        ("603986", "兆易创新"), ("688008", "澜起科技"),
    ]},
    "server": {"label": "服务器/整机", "stocks": [
        ("601138", "工业富联"), ("000977", "浪潮信息"), ("603019", "中科曙光"),
        ("000938", "紫光股份"), ("000034", "神州数码"), ("002261", "拓维信息"),
        ("603296", "华勤技术"),
    ]},
    "gpu": {"label": "国产算力芯片", "stocks": [
        ("688041", "海光信息"), ("688256", "寒武纪"),
    ]},
    "optical": {"label": "光模块/连接", "stocks": [
        ("300308", "中际旭创"), ("300502", "新易盛"), ("300394", "天孚通信"),
        ("002281", "光迅科技"), ("688800", "瑞可达"),
    ]},
    "pcb": {"label": "PCB/CCL", "stocks": [
        ("002463", "沪电股份"), ("600183", "生益科技"), ("300476", "胜宏科技"),
        ("002916", "深南电路"),
    ]},
    "power": {"label": "电源/散热", "stocks": [
        ("002851", "麦格米特"), ("300870", "欧陆通"), ("002837", "英维克"),
        ("300499", "高澜股份"), ("301018", "申菱环境"),
    ]},
    "copper": {"label": "铜连接", "stocks": [
        ("002130", "沃尔核材"), ("300563", "神宇股份"), ("600577", "精达股份"),
    ]},
}

# ── 台厂月营收名单（FinMind data_id；tag 用于服务器/存储侧景气聚合） ──────────────

TW_STOCKS: list[tuple[str, str, str]] = [
    ("2330", "台积电", "foundry"),
    ("2317", "鸿海", "server"),
    ("2382", "广达", "server"),
    ("3231", "纬创", "server"),
    ("2356", "英业达", "server"),
    ("2308", "台达电", "power"),
    ("2408", "南亚科", "dram"),
    ("3260", "威刚", "storage"),
    ("8299", "群联", "storage"),
    ("3711", "日月光投控", "osat"),
]
_TAG_LABELS = {"foundry": "晶圆代工", "server": "AI服务器", "power": "电源",
               "dram": "DRAM", "storage": "存储模组", "osat": "封测"}

# ── 事件阈值 ────────────────────────────────────────────────────────────────────

_DXI_DAY_PCT_EVENT = 1.5     # DXI 单日 |pct| 阈值 %
_DXI_5D_EVENT = 4.0          # DXI 5 日累计 |sum| 阈值 %
_REV_YOY_EVENT = 30.0        # 台厂月营收 YoY 阈值 %
_REV_MOM_EVENT = 15.0        # 台厂月营收 MoM 阈值 %
_KLINE_FETCH_CONCURRENCY = 6
_KLINE_COUNT = 90


# ── 1) DXI 抓取与解析（纯解析函数供单测） ───────────────────────────────────────

def parse_dxi_html(html: str) -> dict | None:
    """DRAMeXchange 首页 -> {value, change, pct, src_date}。

    首页 DXI 块形如：
      <span id=...DxiD1_lbl_idxs_date" class="date">Nov.20, 18:00 (GMT+8)</span>
      ... href="/Market/DXI">1146663.00<img ...>-274.32 (-0.02 %)</a>
    （值与涨跌位于注释块内，正则对注释/DOM 一视同仁）
    """
    if not html:
        return None
    m = re.search(r'href="/Market/DXI">\s*([\d,]+(?:\.\d+)?)', html)
    if not m:
        return None
    try:
        value = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    seg = html[m.end():m.end() + 300]
    chg = pct = None
    pm = re.search(r'\(([-+]?\d+(?:\.\d+)?)\s*%\)', seg)
    if pm:
        try:
            pct = float(pm.group(1))
        except ValueError:
            pct = None
    cm = re.search(r'>\s*([-+]?\d+(?:\.\d+)?)\s*\(', seg)
    if cm:
        try:
            chg = float(cm.group(1))
        except ValueError:
            chg = None
    dm = re.search(r'DxiD1_lbl_idxs_date" class="date">([^<]+)<', html)
    src_date = dm.group(1).strip() if dm else ""
    return {"value": value, "change": chg, "pct": pct, "src_date": src_date}


def fetch_dxi(timeout: int = 15) -> dict | None:
    """抓 DRAMeXchange 首页解析 DXI（网络失败/结构变更返回 None）。"""
    try:
        import requests
        r = requests.get("https://www.dramexchange.com/", timeout=timeout,
                         headers={"User-Agent": "Mozilla/5.0"})
        return parse_dxi_html(r.text or "")
    except Exception as e:
        logger.warning(f"ai_materials: fetch_dxi failed: {e}")
        return None


# ── 2) 台厂月营收（FinMind） ─────────────────────────────────────────────────────

_FINMIND_BASE = "https://api.finmindtrade.com/api/v4/data"


def rev_records_from_rows(no: str, rows: list[dict]) -> list[dict]:
    """FinMind 月营收原始行 -> 归一记录（新月份在前），MoM/YoY 自算。

    MoM 仅在相邻自然月连续时计算（缺口月份不算，防停发月误判）；
    YoY 对上年同月，查不到则 None。
    """
    if not rows:
        return []
    # (year, month) -> revenue
    rev: dict[tuple[int, int], float] = {}
    for r in rows:
        try:
            y, m = int(r["revenue_year"]), int(r["revenue_month"])
            v = float(r["revenue"])
        except (KeyError, TypeError, ValueError):
            continue
        if v > 0:
            rev[(y, m)] = v
    out = []
    for (y, m), v in sorted(rev.items(), reverse=True):
        rec = {"stock_no": no, "ym": f"{y}-{m:02d}",
               "revenue_mn": round(v / 1e6, 1), "mom_pct": None, "yoy_pct": None}
        pm = (y, m - 1) if m > 1 else (y - 1, 12)
        if pm in rev and (y * 12 + m) - (pm[0] * 12 + pm[1]) == 1 and rev[pm]:
            rec["mom_pct"] = round((v / rev[pm] - 1) * 100, 1)
        if rev.get((y - 1, m)):
            rec["yoy_pct"] = round((v / rev[(y - 1, m)] - 1) * 100, 1)
        out.append(rec)
    return out


def fetch_tw_revenue(no: str, months: int = 40) -> list[dict]:
    """单只台股近 N 月月营收原始行（FinMind 匿名；失败返回 []）。"""
    start = (_dt.date.today() - _dt.timedelta(days=int(months * 31))).isoformat()
    url = (f"{_FINMIND_BASE}?dataset=TaiwanStockMonthRevenue&data_id={no}"
           f"&start_date={start}&token=")
    try:
        import requests
        r = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        data = r.json() or {}
        if str(data.get("status")) not in ("200", "success") and data.get("msg") != "success":
            logger.warning(f"ai_materials: finmind {no} status={data.get('msg')}")
            return []
        return data.get("data") or []
    except Exception as e:
        logger.warning(f"ai_materials: finmind {no} failed: {e}")
        return []


# ── 3) A 股链内动量（腾讯前复权日 K，模式同 market._tencent_kline 双域名） ────────

def _tx_kline(code: str, count: int = _KLINE_COUNT, sym: str | None = None) -> list[dict]:
    """A 股前复权日 K（腾讯，双域名轮试；失败回新浪；均空返回 []）。

    sym 可显式指定腾讯代码（指数场景必须：sh000001 是上证指数，
    而 sz000001 是平安银行——自动前缀无法区分，见 chain_snapshot）。
    """
    sym = sym or f"{'sh' if code.startswith(('6', '5', '9')) else 'sz'}{code}"
    path = f"/appstock/app/fqkline/get?param={sym},day,,,{int(count)},qfq"
    import urllib.request as _urlreq
    # proxy.finance.qq.com 是第三通道（2026-11-25 web. 整池 501 时实测可用）
    for host in ("web.ifzq.gtimg.cn", "ifzq.gtimg.cn", "proxy.finance.qq.com/ifzqgtimg"):
        try:
            req = _urlreq.Request(
                f"https://{host}{path}",
                headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"})
            raw = _urlreq.urlopen(req, timeout=12).read().decode("utf-8", "replace")
            node = (json.loads(raw).get("data") or {}).get(sym) or {}
            rows = node.get("qfqday") or node.get("day") or []
            out = []
            for r in rows:
                if len(r) < 6:
                    continue
                try:
                    out.append({"date": r[0], "close": float(r[2])})
                except (TypeError, ValueError):
                    continue
            if out:
                return out
        except Exception:
            continue
    # 新浪兜底
    try:
        import urllib.request as _urlreq
        url = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
               f"CN_MarketData.getKLineData?symbol={sym}&scale=240&ma=no&datalen={int(count)}")
        req = _urlreq.Request(url, headers={"User-Agent": "Mozilla/5.0",
                                            "Referer": "https://finance.sina.com.cn/"})
        raw = _urlreq.urlopen(req, timeout=12).read().decode("utf-8", "replace")
        rows = json.loads(raw)
        return [{"date": r["day"][:10], "close": float(r["close"])}
                for r in rows if isinstance(r, dict) and r.get("close")]
    except Exception:
        return []


def mom_pct(closes: list[float], n: int) -> float | None:
    """n 日动量（最新收盘 vs n 根之前收盘，%）。数据不足返回 None。"""
    if len(closes) < n + 1 or n <= 0:
        return None
    base = closes[-(n + 1)]
    if not base:
        return None
    return round((closes[-1] / base - 1) * 100, 2)


def stock_momentum(bars: list[dict]) -> dict:
    """单只 K 线 -> {date, close, mom20, mom60, chg1}。"""
    closes = [b["close"] for b in bars]
    chg1 = None
    if len(closes) >= 2 and closes[-2]:
        chg1 = round((closes[-1] / closes[-2] - 1) * 100, 2)
    return {"date": bars[-1]["date"] if bars else None,
            "close": closes[-1] if closes else None,
            "mom20": mom_pct(closes, 20), "mom60": mom_pct(closes, 60),
            "chg1": chg1}


def _mean(vals: list[float | None]) -> float | None:
    xs = [v for v in vals if v is not None]
    return round(sum(xs) / len(xs), 2) if xs else None


def chain_snapshot() -> dict:
    """并发拉全链 K 线，算组内等权动量 + 全链 + 对上证超额。

    返回 {groups: {key: {label, mom20, mom60, stocks: [stock_momentum+code+name]}},
          all_mom20, excess20, stale: [拉不到K线的 code]}
    """
    jobs: list[tuple[str, str, str]] = []          # (group, code, name)
    for g, cfg in CHAIN_GROUPS.items():
        for code, name in cfg["stocks"]:
            jobs.append((g, code, name))
    with ThreadPoolExecutor(_KLINE_FETCH_CONCURRENCY) as pool:
        bars_map = dict(zip([j[1] for j in jobs],
                            pool.map(lambda j: _tx_kline(j[1]), jobs)))
    # 上证指数（超额基准；sh 前缀必须显式给，自动前缀会错判成平安银行）
    try:
        sh_bars = _tx_kline("000001", count=_KLINE_COUNT, sym="sh000001")
    except Exception:
        sh_bars = []
    sh_mom20 = stock_momentum(sh_bars)["mom20"] if sh_bars else None

    groups: dict[str, dict] = {}
    all_mom20: list[float | None] = []
    stale: list[str] = []
    for g, cfg in CHAIN_GROUPS.items():
        stocks = []
        for code, name in cfg["stocks"]:
            bars = bars_map.get(code) or []
            if len(bars) < 21:
                stale.append(code)
            m = stock_momentum(bars)
            stocks.append({"code": code, "name": name, **m})
            all_mom20.append(m["mom20"])
        stocks_g = [s["mom20"] for s in stocks]
        groups[g] = {"label": cfg["label"], "mom20": _mean(stocks_g),
                     "mom60": _mean([s["mom60"] for s in stocks]),
                     "stocks": stocks}
    all_m = _mean(all_mom20)
    excess = (round(all_m - sh_mom20, 2)
              if all_m is not None and sh_mom20 is not None else None)
    return {"groups": groups, "all_mom20": all_m, "excess20": excess,
            "sh_mom20": sh_mom20, "stale": stale}


# ── 落库 ────────────────────────────────────────────────────────────────────────

def _upsert_price(date: str, series: str, value: float | None,
                  note: str | None = None) -> None:
    from quantforge.data.storage import db_cache
    db_cache._conn().execute(
        """INSERT OR REPLACE INTO ai_material_price (date, series, value, note, updated_at)
           VALUES (?, ?, ?, ?, ?)""",
        (date, series, value, note, _now_iso()))


def _now_iso() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


def collect_dxi() -> dict:
    """DXI 当日一行（幂等：同日重跑覆盖）。周末指数不更新则跳过。"""
    if _dt.date.today().weekday() >= 5:
        return {"status": "weekend_skip"}
    d = fetch_dxi()
    if not d:
        _STATE.update(last_status="dxi_error", last_error="dxi parse failed")
        return {"status": "error", "detail": "DXI 抓取失败"}
    today = _dt.date.today().isoformat()
    note = json.dumps({"src_date": d["src_date"], "change": d["change"],
                       "pct": d["pct"]}, ensure_ascii=False)
    _upsert_price(today, "DXI", d["value"], note)
    if d["pct"] is not None:
        _upsert_price(today, "DXI_PCT", d["pct"], d["src_date"])
    logger.info(f"ai_materials: DXI {today} = {d['value']} ({d['pct']}%)")
    return {"status": "ok", "date": today, "value": d["value"], "pct": d["pct"]}


def collect_tw_revenue() -> dict:
    """月营收：每日触发，FinMind 有新月份（每月 10 日披露）才落新行，幂等。

    返回 new_rows = 本轮**新**落库的行——事件推送只认它，否则 YoY≥30 的
    老数据会在每个触发点重复推（首轮建库 5 条全超阈值，不防重会连推一个月）。
    """
    from quantforge.data.storage import db_cache
    try:
        have = {r["stock_no"]: r["max_ym"] for r in db_cache._conn().execute(
            "SELECT stock_no, MAX(ym) AS max_ym FROM tw_monthly_revenue GROUP BY stock_no"
        ).fetchall()}
    except Exception:
        have = {}
    wrote, failed = 0, 0
    new_rows: list[dict] = []
    for no, name, tag in TW_STOCKS:
        rows = fetch_tw_revenue(no)
        recs = rev_records_from_rows(no, rows)
        if not recs:
            failed += 1
            continue
        for rec in recs[:6]:                      # 只落最近 6 个月（补缺口足够）
            if have.get(no) and rec["ym"] <= have[no]:
                continue
            db_cache._conn().execute(
                """INSERT OR REPLACE INTO tw_monthly_revenue
                   (stock_no, ym, name, tag, revenue_mn, mom_pct, yoy_pct, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (no, rec["ym"], name, tag, rec["revenue_mn"],
                 rec["mom_pct"], rec["yoy_pct"], _now_iso()))
            wrote += 1
            new_rows.append({"stock_no": no, "name": name, "tag": tag, **rec})
        time.sleep(0.4)                           # 免费档限速，客气一点
    logger.info(f"ai_materials: tw_revenue 落库 {wrote} 行（failed {failed}）")
    return {"status": "ok", "wrote": wrote, "failed": failed, "new_rows": new_rows}


def collect_chain() -> dict:
    """链内动量当日一行（幂等）。note 存逐股快照 JSON。"""
    if _dt.date.today().weekday() >= 5:
        return {"status": "weekend_skip"}
    snap = chain_snapshot()
    today = _dt.date.today().isoformat()
    note = json.dumps({g: [s for s in cfg["stocks"]] for g, cfg in snap["groups"].items()},
                      ensure_ascii=False, default=str)
    _upsert_price(today, "CHAIN:all", snap["all_mom20"], note)
    if snap["excess20"] is not None:
        _upsert_price(today, "CHAIN_EXCESS20", snap["excess20"], note[:200])
    for g, cfg in snap["groups"].items():
        gnote = json.dumps(cfg["stocks"], ensure_ascii=False, default=str)
        _upsert_price(today, f"CHAIN:{g}", cfg["mom20"], gnote)
    _STATE["last_chain_stale"] = snap["stale"]
    logger.info(f"ai_materials: chain {today} all_mom20={snap['all_mom20']} "
                f"excess20={snap['excess20']} stale={snap['stale']}")
    return {"status": "ok", "date": today, "all_mom20": snap["all_mom20"],
            "excess20": snap["excess20"], "stale": snap["stale"]}


async def collect_once() -> dict:
    """一轮完整采集（DXI + 链内动量 + 月营收检查）。异步入口供路由/循环调用。"""
    import asyncio
    if _STATE["running"]:
        return {"status": "already_running"}
    _STATE["running"] = True
    try:
        dxi = await asyncio.to_thread(collect_dxi)
        chain = await asyncio.to_thread(collect_chain)
        rev = await asyncio.to_thread(collect_tw_revenue)
        _STATE.update(last_run=_now_iso(), last_status="ok", last_error="")
        return {"status": "ok", "dxi": dxi, "chain": chain, "revenue": rev}
    except Exception as e:
        _STATE.update(last_run=_now_iso(), last_status="error",
                      last_error=f"{type(e).__name__}: {e}")
        logger.warning(f"ai_materials: collect_once failed: {e}")
        return {"status": "error", "detail": str(e)}
    finally:
        _STATE["running"] = False


# ── 读取层 ──────────────────────────────────────────────────────────────────────

def _load_series(days: int) -> dict[str, list[dict]]:
    """series -> 按日期升序的 [{date, value, note}]。"""
    from quantforge.data.storage import db_cache
    since = (_dt.date.today() - _dt.timedelta(days=days)).isoformat()
    rows = db_cache._conn().execute(
        "SELECT date, series, value, note FROM ai_material_price "
        "WHERE date >= ? ORDER BY date ASC", (since,)).fetchall()
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r["series"], []).append(
            {"date": r["date"], "value": r["value"], "note": r["note"]})
    return out


def _load_tw_revenue() -> list[dict]:
    from quantforge.data.storage import db_cache
    rows = db_cache._conn().execute(
        """SELECT stock_no, ym, name, tag, revenue_mn, mom_pct, yoy_pct
           FROM tw_monthly_revenue ORDER BY ym DESC, stock_no ASC""").fetchall()
    return [dict(r) for r in rows]


def load_overview(days: int = 120) -> dict:
    """API 总览 payload（纯读库，毫秒级）。空库由路由层触发首采。"""
    series = _load_series(days)
    rev = _load_tw_revenue()

    dxi_series = [{"date": r["date"], "value": r["value"]} for r in series.get("DXI", [])]
    pct_series = [{"date": r["date"], "value": r["value"]} for r in series.get("DXI_PCT", [])]
    latest_dxi = series.get("DXI", [])[-1] if series.get("DXI") else None
    latest_pct = pct_series[-1]["value"] if pct_series else None
    pct5 = [r["value"] for r in pct_series[-5:] if r["value"] is not None]

    chain_series = {}
    group_latest: dict[str, dict] = {}
    for key, rows in series.items():
        if key.startswith("CHAIN:"):
            g = key.split(":", 1)[1]
            chain_series[g] = [{"date": r["date"], "value": r["value"]} for r in rows]
            if rows and g != "all":               # 'all' 是趋势序列,不是分组卡片
                note = rows[-1]["note"]
                try:
                    stocks = json.loads(note) if note else []
                except Exception:
                    stocks = []
                group_latest[g] = {"mom20": rows[-1]["value"], "stocks": stocks,
                                   "date": rows[-1]["date"]}
    excess_series = [{"date": r["date"], "value": r["value"]}
                     for r in series.get("CHAIN_EXCESS20", [])]

    # 台营收：最新月 + 每只近 6 月序列 + tag 聚合
    rev_ym = sorted({r["ym"] for r in rev}, reverse=True)
    latest_ym = rev_ym[0] if rev_ym else None
    per_stock: dict[str, list[dict]] = {}
    for r in rev:
        per_stock.setdefault(r["stock_no"], []).append(r)
    tag_yoy: dict[str, list[float]] = {}
    for no, name, tag in TW_STOCKS:
        cur = next((x for x in per_stock.get(no, []) if x["ym"] == latest_ym), None)
        if cur and cur.get("yoy_pct") is not None:
            tag_yoy.setdefault(tag, []).append(cur["yoy_pct"])
    tag_agg = [{"tag": t, "label": _TAG_LABELS.get(t, t),
                "yoy_mean": _mean([v for v in vs]) if vs else None}
               for t, vs in tag_yoy.items()]

    payload = {
        "generated_at": _now_iso(),
        "dxi": {"latest": latest_dxi, "daily_pct": latest_pct,
                "pct5_sum": round(sum(pct5), 2) if pct5 else None,
                "series": dxi_series, "pct_series": pct_series},
        "chain": {"groups": group_latest, "series": chain_series,
                  "excess_series": excess_series,
                  "group_labels": {k: v["label"] for k, v in CHAIN_GROUPS.items()}},
        "tw_revenue": {"latest_ym": latest_ym, "yms": rev_ym[:12],
                       "per_stock": per_stock, "tag_agg": tag_agg,
                       "labels": {"2330": "台积电", "2317": "鸿海", "2382": "广达",
                                  "3231": "纬创", "2356": "英业达", "2308": "台达电",
                                  "2408": "南亚科", "3260": "威刚", "8299": "群联",
                                  "3711": "日月光投控"}},
        "signals": _build_signals(latest_pct, pct5, group_latest, tag_agg, latest_ym),
        "notes": [
            "DXI=DRAMeXchange 存储现货综合指数（首页日更，18:00 GMT+8）；序列自上线日起累积，无历史回溯。",
            "台厂月营收每月 10 日前披露（FinMind 口径，百万新台币），MoM/YoY 自算；是全市场最快的基本面月频。",
            "链内动量为 A 股算力物料链等权 20 日动量（腾讯前复权日 K 现算），CHAIN_EXCESS20=链动量−上证指数动量。",
            "成分名单/台厂名单在 analysis/ai_materials.py 顶部常量，改名单即生效。",
        ],
    }
    return payload


def top_chain_members(topn: int = 10) -> list[dict]:
    """链上行时返回链内 20 日动量前 N 成员（供 quant signal_hub 的提及信号）。

    读最新一日 CHAIN:<g> 行的 note JSON（逐股动量快照）。门控：CHAIN:all
    最新值 > 0（链整体 20 日等权动量上行）——链下行时不给流水线投票，
    避免「上游跌、链内相对强」的弱票混进候选池。
    """
    from quantforge.data.storage import db_cache
    row = db_cache._conn().execute(
        "SELECT date, value FROM ai_material_price WHERE series='CHAIN:all' "
        "ORDER BY date DESC LIMIT 1").fetchone()
    if not row or row["value"] is None or row["value"] <= 0:
        return []
    members: list[dict] = []
    rows = db_cache._conn().execute(
        "SELECT series, note FROM ai_material_price WHERE date=? "
        "AND series LIKE 'CHAIN:%' AND series != 'CHAIN:all'",
        (row["date"],)).fetchall()
    for r in rows:
        try:
            stocks = json.loads(r["note"]) if r["note"] else []
        except Exception:
            continue
        for s in stocks:
            if isinstance(s, dict) and s.get("mom20") is not None:
                members.append({**s, "group": r["series"].split(":", 1)[1]})
    members.sort(key=lambda s: s["mom20"], reverse=True)
    return members[:max(1, topn)]


def _build_signals(dxi_pct: float | None, pct5: list, group_latest: dict,
                   tag_agg: list[dict], latest_ym: str | None) -> list[str]:
    """规则化文字解读（不走 AI）。"""
    sig: list[str] = []
    if dxi_pct is not None:
        d = "在涨价" if dxi_pct > 0 else "在回落"
        sig.append(f"存储芯片现货指数（DXI）最新一日 <b>{dxi_pct:+.2f}%</b>（{d}），"
                   f"近 5 天累计 {(sum(pct5) if pct5 else 0):+.2f}%。")
    ranked = sorted(
        [(k, v.get("mom20")) for k, v in group_latest.items()
         if v.get("mom20") is not None],
        key=lambda x: x[1], reverse=True)
    if ranked:
        best, worst = ranked[0], ranked[-1]
        labels = {k: v["label"] for k, v in CHAIN_GROUPS.items()}
        sig.append(f"A股算力股近 20 天：<b>{labels.get(best[0], best[0])} "
                   f"{best[1]:+.1f}%</b> 涨得最凶，{labels.get(worst[0], worst[0])} "
                   f"{worst[1]:+.1f}% 最弱。")
    if latest_ym:
        for t in tag_agg:
            if t.get("yoy_mean") is not None:
                lab = _TAG_LABELS.get(t['tag'], t['tag'])
                mood = "海外算力需求升温" if t['yoy_mean'] > 0 else "海外算力需求走弱"
                sig.append(f"台厂{lab} {latest_ym[5:]} 月营收较去年同期 "
                           f"<b>{t['yoy_mean']:+.1f}%</b>（{mood}）。")
    return sig


# ── 事件检测 + 飞书推送 ──────────────────────────────────────────────────────────

def detect_events(new_rev_rows: list[dict] | None = None) -> list[str]:
    """DXI 日变动/5日累计事件（读库） + 台厂月营收超阈值事件（仅本轮新落库行）。

    new_rev_rows=None 时只检测 DXI 类事件——营收事件若按「库里最新月」判定，
    YoY≥30 的老行会在每个触发点重复推，故必须由 collect_tw_revenue 把本轮
    新落库的行传进来。
    """
    from quantforge.data.storage import db_cache
    events: list[str] = []
    rows = db_cache._conn().execute(
        "SELECT date, value FROM ai_material_price WHERE series='DXI_PCT' "
        "ORDER BY date DESC LIMIT 5").fetchall()
    pcts = [(r["date"], r["value"]) for r in rows if r["value"] is not None]
    if pcts and abs(pcts[0][1]) >= _DXI_DAY_PCT_EVENT:
        events.append(f"存储现货 DXI 单日 <b>{pcts[0][1]:+.2f}%</b>"
                      f"（{pcts[0][0]}），异动超过 {_DXI_DAY_PCT_EVENT}% 阈值。")
    vals5 = [v for _, v in pcts[:5]]
    if len(vals5) >= 5 and abs(sum(vals5)) >= _DXI_5D_EVENT:
        events.append(f"存储现货 DXI <b>5 日累计 {sum(vals5):+.2f}%</b>，"
                      "涨幅/跌幅异动，关注存储链（模组/HBM/主控）节奏。")
    for r in new_rev_rows or []:
        if ((r.get("yoy_pct") or -999) >= _REV_YOY_EVENT
                or (r.get("mom_pct") or -999) >= _REV_MOM_EVENT):
            events.append(
                f"台厂 <b>{r.get('name') or r['stock_no']}</b> {r['ym']} 月营收 "
                f"YoY {r.get('yoy_pct'):+.1f}% / MoM {r.get('mom_pct'):+.1f}%"
                f"（{_TAG_LABELS.get(r.get('tag'), '')}），景气确认。")
    return events[:8]


async def push_events_if_any(new_rev_rows: list[dict] | None = None) -> int:
    """事件推送（走汇总群通道，同 signal_push）；无事件不推。返回推送条数。"""
    events = detect_events(new_rev_rows)
    if not events:
        return 0
    try:
        from quantforge.api.routes import push as _push
        if not (_push._get_summary_target_chat() and _push._get_send_app()):
            return 0
        md = "\n".join(f"· {e}" for e in events)
        await _push.send_markdown_to_target(
            f"AI物料价格信号 {_dt.date.today().isoformat()}", md, summary=True)
        _push._append_log("AI物料", f"{len(events)} 条价格事件", True)
        logger.info(f"ai_materials: 推送 {len(events)} 条价格事件")
        return len(events)
    except Exception as e:
        logger.warning(f"ai_materials: push_events failed: {e}")
        return 0


# ── 调度 ────────────────────────────────────────────────────────────────────────

def _missing_today(series: str) -> bool:
    from quantforge.data.storage import db_cache
    today = _dt.date.today().isoformat()
    row = db_cache._conn().execute(
        "SELECT 1 AS x FROM ai_material_price WHERE date=? AND series=? LIMIT 1",
        (today, series)).fetchone()
    return row is None


async def run_forever() -> None:
    """交易日 15:40 链内动量 / 18:40 DXI / 09:20 月营收检查；启动补当日缺口。

    与 etf_flow.run_forever 同款骨架：先补当天缺的，再按下一个触发点睡。
    DXI 每日只更新一次（18:00 GMT+8），错过 18:40 触发点当日就没有了——
    因此 15:40 的链采集轮顺带检查 DXI 是否已有（无则采一次兜底）。
    """
    import asyncio
    import os
    if os.getenv("QF_NO_AI_MATERIALS", "") == "1":
        return
    await asyncio.sleep(90)

    async def _maybe(series: str, fn) -> None:
        """当日该序列还没有行时补采一次（幂等，同日重跑覆盖）。"""
        def _job():
            return fn() if _missing_today(series) else {"status": "up_to_date"}
        try:
            await asyncio.to_thread(_job)
        except Exception as e:
            logger.warning(f"ai_materials: {series} startup collect failed: {e}")

    # 启动补当日缺口（周末自动 skip）
    if _dt.date.today().weekday() < 5:
        await _maybe("CHAIN:all", collect_chain)
        await _maybe("DXI", collect_dxi)
        await asyncio.to_thread(collect_tw_revenue)

    def _next_trigger(now: _dt.datetime) -> tuple[_dt.datetime, str]:
        points: list[tuple[_dt.datetime, str]] = []
        for off in (0, 1):
            base = now + _dt.timedelta(days=off)
            points.append((base.replace(hour=9, minute=20, second=0, microsecond=0), "revenue"))
            points.append((base.replace(hour=15, minute=40, second=0, microsecond=0), "chain"))
            points.append((base.replace(hour=18, minute=40, second=0, microsecond=0), "dxi"))
        return min((p for p in points if p[0] > now), key=lambda x: x[0])

    while True:
        now = _dt.datetime.now()
        nxt, kind = _next_trigger(now)
        await asyncio.sleep(max(60, (nxt - now).total_seconds()))
        try:
            if _dt.datetime.now().weekday() >= 5:
                continue                          # 周末全跳过
            if kind == "dxi":
                await asyncio.to_thread(collect_dxi)
                # DXI 采集后做事件检测推送（只 DXI 类事件；营收事件只认新落库行）
                await push_events_if_any()
            elif kind == "chain":
                await asyncio.to_thread(collect_chain)
            else:
                wrote = await asyncio.to_thread(collect_tw_revenue)
                if wrote.get("new_rows"):
                    await push_events_if_any(wrote["new_rows"])  # 新月份 → 景气事件
        except Exception as e:
            _STATE["last_error"] = f"{type(e).__name__}: {e}"
            logger.warning(f"ai_materials: trigger {kind} failed: {e}")


def status() -> dict:
    from quantforge.data.storage import db_cache
    try:
        row = db_cache._conn().execute(
            "SELECT COUNT(*) AS c, MAX(date) AS d FROM ai_material_price").fetchone()
        rev_row = db_cache._conn().execute(
            "SELECT COUNT(*) AS c, MAX(ym) AS m FROM tw_monthly_revenue").fetchone()
        series_cnt = db_cache._conn().execute(
            "SELECT COUNT(DISTINCT series) AS c FROM ai_material_price").fetchone()
    except Exception:
        row, rev_row, series_cnt = {"c": 0, "d": None}, {"c": 0, "m": None}, {"c": 0}
    return {**_STATE, "price_rows": row["c"], "price_max_date": row["d"],
            "series_count": series_cnt["c"],
            "rev_rows": rev_row["c"], "rev_max_ym": rev_row["m"]}
