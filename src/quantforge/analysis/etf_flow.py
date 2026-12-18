"""宽基 ETF 资金监测（国家队模块·块1核心）。

国家队动向的主战场已从个股十大流通股东转移到宽基 ETF（汇金 2024 起的增持
工具），本模块用「日频份额差分」跟踪这一动向：

数据源（均免费、交易所官方口径，2026-09-17 实测）：
  · 上交所  query.sse.com.cn（akshare ``fund_etf_scale_sse(date)``）
    —— T 日 23:00 更新，**支持回溯任意交易日**（非交易日返回空表），单位份。
  · 深交所  fund.szse.cn（akshare ``fund_etf_scale_szse()``）
    —— T 日盘后即更，仅当前快照无历史；按「基金类别==ETF」剔除混入的
    LOF/不动产基金；自带净值与基金管理人。

口径：当日净流入 = (当日份额 − 前一交易日份额) × 当日收盘价（申赎口径，
与证券之星/新浪财经等媒体同款；**不是**成交额口径的主力资金流）。

关键设计：
  · **SSE 水位是唯一日期锚**——本地时钟有慢 12.6h 的历史（生产时钟准），
    任何日期判断不信任 ``date.today()``，以「SSE 接口对某日返回非空」作为
    该日为有效交易日且数据已发布的判据。SSE 空 → 当日不写任何数据（含深市）。
  · 全市场快照全量落库（~1958 只/日），宽基分类放在 etf_meta 维度层——
    分类规则调整/新宽基指数发布时重刷 meta 即全量生效，无需重抓历史。
  · 净流入不落库，读取层由相邻两日份额差推导（回填乱序无关、口径可复算）。
  · 份额折算（拆分）检测：单日份额变动 >30% 且基金规模（份额×收盘）基本
    守恒 → 该日净流入置空并打 split_flag（真折算除权日价格反向同幅调整、
    规模不变；价格平稳+规模跳变是真实巨额申购，不得误杀）。
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor

from loguru import logger

from quantforge.data.storage import db_cache

# ── 宽基指数与匹配规则 ─────────────────────────────────────────────────────────

# 展示顺序（同时是 classify_index 的匹配顺序——长别名必须排在前：
# 「中证A500」⊃「中证A50」，顺序错了 A50 组会吞掉所有 A500）。
# 别名含裸词（A500/A50/A100）：天天基金全称名录里 A 系简称不带「中证」前缀
# （如「A500ETF华泰柏瑞」）。分类一律用天天全称（交易所简称是短风格，
# 上交所把 510300 叫「300ETF」，匹配不到「沪深300」）。
BROAD_INDEXES: dict[str, dict] = {
    "csi300":  {"label": "沪深300",  "aliases": ("沪深300",)},
    "sse50":   {"label": "上证50",   "aliases": ("上证50",)},
    "csi500":  {"label": "中证500",  "aliases": ("中证500",)},
    "csi1000": {"label": "中证1000", "aliases": ("中证1000",)},
    "csi2000": {"label": "中证2000", "aliases": ("中证2000",)},
    "a500":    {"label": "中证A500", "aliases": ("中证A500", "A500")},
    "a50":     {"label": "中证A50",  "aliases": ("中证A50", "A50")},
    "a100":    {"label": "中证A100", "aliases": ("中证A100", "A100")},
    "csi800":  {"label": "中证800",  "aliases": ("中证800",)},
    "sse180":  {"label": "上证180",  "aliases": ("上证180",)},
    "szse100": {"label": "深证100",  "aliases": ("深证100",)},
    "chinext": {"label": "创业板",   "aliases": ("创业板",)},
    "star50":  {"label": "科创50",   "aliases": ("科创50", "科创板50")},
    "star100": {"label": "科创100",  "aliases": ("科创100", "科创板100")},
    "bse50":   {"label": "北证50",   "aliases": ("北证50",)},
    "dc50":    {"label": "双创",     "aliases": ("双创",)},
}
INDEX_ORDER: list[str] = list(BROAD_INDEXES)

# 策略/SmartBeta 修饰词——命中即不是纯宽基（实测剔除「沪深300价值」「中证
# 800增强」「创业板综增强」等 29 只）。「50AH」单独列：上证50AH 不含这些词。
# LOF/定开：深市列表按基金类别已滤，此处双保险（SSE 侧混入 + 名称防御）。
STRATEGY_WORDS: tuple[str, ...] = (
    "增强", "量化", "质量", "成长", "价值", "低波", "红利", "等权", "龙头",
    "优选", "精选", "平衡", "动量", "治理", "ESG", "央企", "国企", "AH",
    "LOF", "定开", "增", "现金流",
)

# 行业/主题/跨境/商品/债券/货币词——防「创业板人工智能」「创业板软件」这类
# 「宽基词 + 行业主题」命名被误入（宽基词命中后再过这道筛）。
THEME_WORDS: tuple[str, ...] = (
    "人工智能", "机器人", "芯片", "半导体", "军工", "医药", "医疗", "生物",
    "创新药", "中药", "消费", "食品", "饮料", "白酒", "家电", "汽车", "光伏",
    "锂电", "电池", "新能", "低碳", "碳中和", "环保", "通信", "传媒", "游戏",
    "旅游", "航空", "机场", "港口", "物流", "证券", "银行", "保险", "地产",
    "房地产", "建材", "钢铁", "煤炭", "有色", "稀土", "化工", "农业", "养殖",
    "畜牧", "黄金", "豆粕", "白银", "原油", "石油", "油气", "国债", "债券",
    "转债", "信用", "货币", "添益", "日利", "港股", "恒生", "香港", "纳斯",
    "纳指", "标普", "美国", "日经", "德国", "法国", "印度", "沙特", "亚太",
    "海外", "QDII", "东南亚", "软件", "算力", "科技", "大盘", "计算机",
    "信息", "数据", "智能", "装备", "制造", "互联网", "物联网", "金融科技",
    "AI",
)

# 汇金历史上主要增持的宽基工具（2024-2025 增持主力，来自原 national_team
# 模块的 ETF_BASKET；口径 = 基金定期报告前十大持有人现身名单，静态子集）——
# 前端标「汇金」角标用。注意：净流入统计不筛此名单，全部宽基均计入。
HUIJIN_BASKET_CODES: set[str] = {
    "510300", "510050", "510500", "159915", "512100", "588000",
    "159919", "510180", "563360", "159338",
}

# 宽基指数代码（净流入图的 K 线参考）。market 1=沪 0=深/北；中证A100 是
# 000903（000901 是小康指数），中证A50/2000/双创50 为中证公司 93/94 段代码。
# 现行数据源链：新浪日K（13 组，INDEX_SINA_SYMBOLS）→ 中证指数官网
# index-perf（全组兜底，indexCode 取本表 code 段）。东财 push2his 与腾讯
# ifzq 于 2026-10-12 实测在生产 IP 上被 WAF 掐（Connection aborted / 501
# 挑战页），故不再作为在线源；本表保留供源链切换。创业板组以创业板指为准。
INDEX_SECIDS: dict[str, str] = {
    "csi300": "1.000300", "sse50": "1.000016", "csi500": "1.000905",
    "csi1000": "1.000852", "csi2000": "1.932000", "a500": "1.000510",
    "a50": "1.930050", "a100": "1.000903", "csi800": "1.000906",
    "sse180": "1.000010", "szse100": "0.399330", "chinext": "0.399006",
    "star50": "1.000688", "star100": "1.000698", "bse50": "0.899050",
    "dc50": "1.931643",
}

# 新浪指数日K符号（93/94 段中证代码新浪不载 -> a50/csi2000/dc50 直接走中证官网）。
INDEX_SINA_SYMBOLS: dict[str, str] = {
    "csi300": "sh000300", "sse50": "sh000016", "csi500": "sh000905",
    "csi1000": "sh000852", "a500": "sh000510", "a100": "sh000903",
    "csi800": "sh000906", "sse180": "sh000010", "szse100": "sz399330",
    "chinext": "sz399006", "star50": "sh000688", "star100": "sh000698",
    "bse50": "bj899050",
}

# 份额量纲自检：单只 ETF 份额合理区间（亿份）。中位数落界外 → 整批拒绝
# 落库（防 akshare 版本变更改变单位，比如万份/份口径对调）。
# 实测全市场 SSE 中位数 ~2.5 亿份、清盘线 2 亿份，下界 0.01 留足余量；
# 万份污染会把中位数缩 1e4 倍（~2.5e-4），稳落在界外被拦截。
_SHARE_MIN_YI, _SHARE_MAX_YI = 1e-2, 1e4

_KLINE_COUNT = 70          # 历史收盘价回填窗口（自然日覆盖 ~47 个交易日）
_QUOTE_BATCH = 50          # 腾讯批量行情每批代码数
_FETCH_RETRIES = 3
_STATE: dict = {
    "running": False, "last_run": "", "last_status": "", "last_error": "",
    "last_sse_date": "", "last_szse_date": "",
}


# ── 纯函数（供单测，不打网络） ────────────────────────────────────────────────

def classify_index(name: str) -> str | None:
    """ETF 简称 -> 宽基指数 key；非宽基（策略/主题/跨境/商品/债券）-> None。"""
    if not name:
        return None
    for w in STRATEGY_WORDS:
        if w in name:
            return None
    for w in THEME_WORDS:
        if w in name:
            return None
    for key in INDEX_ORDER:                       # 顺序即优先级（A500 先于 A50）
        for alias in BROAD_INDEXES[key]["aliases"]:
            if alias in name:
                return key
    return None


def _safe_float(v) -> float | None:
    try:
        f = float(v)
        if f != f or f in (float("inf"), float("-inf")):
            return None
        return f
    except Exception:
        return None


def _check_share_scale(shares_yi: list[float], source: str) -> None:
    """量纲自检：份额中位数必须落在合理区间，否则整批拒绝。"""
    if not shares_yi:
        raise ValueError(f"etf_flow: {source} 归一后无有效份额行")
    vals = sorted(shares_yi)
    mid = vals[len(vals) // 2]
    if not (_SHARE_MIN_YI <= mid <= _SHARE_MAX_YI):
        raise ValueError(
            f"etf_flow: {source} 份额中位数 {mid} 亿份超出 [{_SHARE_MIN_YI}, "
            f"{_SHARE_MAX_YI}]，疑似单位变更，整批拒绝落库")


def normalize_sse_rows(df) -> list[dict]:
    """akshare SSE 表 -> [{code, name, share_yi}]（源单位份 → 亿份）。"""
    cols = {"基金代码", "基金简称", "基金份额"}
    missing = cols - set(df.columns)
    if missing:
        raise ValueError(f"etf_flow: SSE 列缺失 {sorted(missing)}（akshare 改版？）")
    rows: list[dict] = []
    for _, r in df.iterrows():
        code = str(r["基金代码"]).strip()
        share = _safe_float(r["基金份额"])
        if not code or share is None:
            continue
        rows.append({"code": code, "name": str(r["基金简称"]).strip(),
                     "share_yi": share / 1e8})
    _check_share_scale([r["share_yi"] for r in rows], "SSE")
    return rows


def normalize_szse_rows(df) -> list[dict]:
    """akshare SZSE 表 -> [{code, name, share_yi, nav, issuer, listed}]。

    按「基金类别==ETF」剔除混入的 LOF / 不动产基金（实测 1049 -> 736 只）。
    """
    cols = {"基金代码", "基金简称", "基金类别", "基金份额", "净值"}
    missing = cols - set(df.columns)
    if missing:
        raise ValueError(f"etf_flow: SZSE 列缺失 {sorted(missing)}（akshare 改版？）")
    rows: list[dict] = []
    for _, r in df.iterrows():
        if str(r.get("基金类别") or "").strip() != "ETF":
            continue                             # LOF / 不动产基金
        code = str(r["基金代码"]).strip()
        share = _safe_float(r["基金份额"])
        if not code or share is None:
            continue
        rows.append({
            "code": code, "name": str(r["基金简称"]).strip(),
            "share_yi": share / 1e8,
            "nav": _safe_float(r.get("净值")),
            "issuer": str(r.get("基金管理人") or "").strip() or None,
            "listed": str(r.get("上市日期") or "").strip() or None,
        })
    _check_share_scale([r["share_yi"] for r in rows], "SZSE")
    return rows


def detect_split(cur: dict, prev: dict) -> bool:
    """疑似份额折算：单日份额变动 >30% 且基金规模（份额×收盘）基本守恒。

    真折算（拆分/合并）除权日价格与份额反向同幅调整，规模不变；巨额申赎
    （国家队式扫货）份额暴增但价格平稳，规模同步跳变。旧版以「价格平稳」
    为判据恰好判反——除权日不复权价格必然跳变、价格平稳恰恰是真实申购，
    曾把 510310 2026-10-15 约 +188 亿的真实申购置空（财联社口径 188.03 亿，
    30/30 个历史 >30% 份额变动事件全部为真实申赎、无一真折算）。
    无价格佐证时保守按折算处理。
    """
    cs, ps = cur.get("share_yi"), prev.get("share_yi")
    if cs is None or ps is None or ps <= 0:
        return False
    chg_ratio = abs(cs - ps) / ps
    if chg_ratio <= 0.30:
        return False
    cc, pc = cur.get("close"), prev.get("close")
    if cc is None or pc is None or pc <= 0:
        return True                              # 无价格佐证时保守按折算处理
    scale_chg = (cs * cc) / (ps * pc) - 1        # 规模守恒→折算；规模跳变→真申赎
    return abs(scale_chg) < 0.10


def compute_daily_flows(bars: list[dict]) -> list[dict]:
    """单只 ETF 升序日序列 -> 逐日净流入（亿）。

    输入: [{date, share_yi, close}]（date 升序）。
    输出: 原 bar + net_in_yi / chg_share_yi / split_flag。
    首日或前日无份额基线 -> net_in_yi=None；折算日 net_in_yi=None + flag。
    """
    out: list[dict] = []
    prev: dict | None = None
    for b in bars:
        net = chg = None
        split = False
        if prev is not None and b.get("share_yi") is not None \
                and prev.get("share_yi") is not None and b.get("close") is not None:
            chg = b["share_yi"] - prev["share_yi"]
            split = detect_split(b, prev)
            net = None if split else round(chg * b["close"], 4)
        out.append({**b, "net_in_yi": net, "chg_share_yi": chg, "split_flag": split})
        prev = b
    return out


def consecutive_days(flows: list[dict]) -> int:
    """尾部连续同向天数：连续净申购为正、连续净赎回为负；0=无方向。

    尾部 net_in_yi=None（新上市/折算/缺基线）的日子跳过，从最后一个有效值
    起算；净流入恰为 0 视为无申赎，打断连续。
    """
    sign = 0
    days = 0
    for f in reversed(flows):
        v = f.get("net_in_yi")
        if v is None:
            if days == 0:
                continue                         # 尾部无数据日跳过
            break
        if v == 0:
            break
        s = 1 if v > 0 else -1
        if days == 0:
            sign, days = s, 1
        elif s == sign:
            days += 1
        else:
            break
    return days * sign


# ── 数据抓取（同步，to_thread 内执行） ────────────────────────────────────────

def _retry_get(url: str, params: dict | None = None, headers: dict | None = None,
               timeout: int = 15) -> object | None:
    import requests
    for attempt in range(_FETCH_RETRIES):
        try:
            r = requests.get(url, params=params, headers=headers or
                             {"User-Agent": "Mozilla/5.0"}, timeout=timeout)
            return r
        except Exception as e:
            logger.warning(f"etf_flow: GET {url.split('?')[0]} try{attempt+1} failed: {e}")
            time.sleep(0.6)
    return None


def fetch_sse_share(date: str) -> list[dict] | None:
    """某交易日上交所全量 ETF 份额。返回 None=该日数据未发布/非交易日。"""
    import akshare as ak
    try:
        df = ak.fund_etf_scale_sse(date=date.replace("-", ""))
    except Exception as e:
        # 空表时 akshare 会在列选择处 KeyError——视为「该日无数据」而非错误
        if isinstance(e, KeyError):
            return None
        logger.warning(f"etf_flow: fund_etf_scale_sse({date}) failed: {e}")
        return None
    if df is None or df.empty:
        return None
    return normalize_sse_rows(df)


def fetch_szse_snapshot() -> list[dict] | None:
    """深交所当前快照（T 日盘后即当日数据；历史无法回溯）。

    vendor 自 akshare 1.18.94 fund_etf_scale_szse：线上 pandas 3.0 的
    read_excel 不再接受裸 bytes（akshare 传 r.content 直接 TypeError），
    这里包 BytesIO；接口/列名与 akshare 保持一致，便于对照升级。
    """
    import io
    import pandas as pd
    import requests
    try:
        r = requests.get(
            "https://fund.szse.cn/api/report/ShowReport",
            params={"SHOWTYPE": "xlsx", "CATALOGID": "1000_lf", "TABKEY": "tab1",
                    "random": "0.07610353191740105"},
            headers={"Referer": "https://fund.szse.cn/marketdata/fundslist/index.html",
                     "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                                   "Chrome/88.0.4324.150 Safari/537.36"},
            timeout=15)
        r.raise_for_status()
        df = pd.read_excel(io.BytesIO(r.content), engine="openpyxl",
                           dtype={"基金代码": str})
        df = df.rename(columns={"当前规模(份)": "基金份额"})
        df["上市日期"] = pd.to_datetime(df["上市日期"], errors="coerce").dt.date
        for col in ("基金份额", "净值"):
            df[col] = pd.to_numeric(
                df[col].astype(str).str.replace(",", "", regex=False),
                errors="coerce")
    except Exception as e:
        logger.warning(f"etf_flow: SZSE 快照拉取失败: {e}")
        return None
    if df is None or df.empty:
        return None
    return normalize_szse_rows(df)


def _tencent_symbol(code: str) -> str:
    # ETF 专用前缀：5/6 开头沪市（510300/588000/511880），1 开头深市（159915）。
    # 注意不能复用 market._qq_prefixed——那里只认 6/9 映射沪，510300 会错拼成
    # sz510300。
    return ("sh" if code.startswith(("5", "6")) else "sz") + code


def _etf_kline(code: str, count: int = _KLINE_COUNT) -> dict[str, float]:
    """腾讯不复权日 K -> {date: close}。双域名依次尝试（边缘节点会单独拉黑）。

    接口为 fqkline/get，param 末段留空 = 不复权（`qfq` 为前复权；带空段才返回
    原始 `day` 键）。当日 K 线盘后即出，可回填当日收盘价。
    """
    sym = _tencent_symbol(code)
    # proxy.finance.qq.com 是第三通道（2026-11-25 web. 整池 501 时实测可用）
    for host in ("https://web.ifzq.gtimg.cn", "https://ifzq.gtimg.cn",
                 "https://proxy.finance.qq.com/ifzqgtimg"):
        r = _retry_get(
            f"{host}/appstock/app/fqkline/get",
            params={"param": f"{sym},day,,,{count},"},
            timeout=12)
        if r is None:
            continue
        try:
            data = (r.json() or {}).get("data") or {}
            days = (data.get(sym) or {}).get("day") or []
            out = {}
            for row in days:
                if len(row) >= 3:
                    out[str(row[0])] = float(row[2])
            if out:
                return out
        except Exception as e:
            logger.debug(f"etf_flow: kline {host} {code} parse failed: {e}")
    return {}


def _sina_row_to_bar(row: dict) -> dict | None:
    """新浪日K行 {'day','open','high','low','close'}(字符串值) -> bar（纯函数）。"""
    try:
        o, h, l, c = (float(row["open"]), float(row["high"]),
                      float(row["low"]), float(row["close"]))
    except (KeyError, TypeError, ValueError):
        return None
    d = str(row.get("day") or "")
    return {"date": d, "open": o, "close": c, "high": h, "low": l} if d else None


def _csindex_row_to_bar(row: dict) -> dict | None:
    """中证官网 perf 行 {'tradeDate':'20260901','open',...} -> bar（纯函数）。"""
    d = str(row.get("tradeDate") or "")
    if len(d) != 8:
        return None
    try:
        return {"date": f"{d[:4]}-{d[4:6]}-{d[6:8]}",
                "open": float(row["open"]), "close": float(row["close"]),
                "high": float(row["high"]), "low": float(row["low"])}
    except (KeyError, TypeError, ValueError):
        return None


def fetch_index_kline(index_key: str, count: int = 120) -> dict:
    """宽基指数日 K（不复权），双源回退链。

    源1 新浪 CN_MarketDataService.getKLineData（13 组直连，93/94 段不载）；
    源2 中证指数官网 index-perf（全组官方 OHLC 兜底，北证50 亦在）。
    东财 push2his/腾讯 ifzq 2026-10-12 起在生产 IP 被 WAF 掐，已弃用。
    读层另有 30 分钟 KV 缓存，单用户切组的请求频率远够。
    """
    if index_key not in INDEX_SECIDS:
        raise KeyError(f"未知宽基指数: {index_key}")
    label = BROAD_INDEXES[index_key]["label"]

    sym = INDEX_SINA_SYMBOLS.get(index_key)
    if sym:
        r = _retry_get(
            "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData",
            params={"symbol": sym, "scale": "240", "ma": "no", "datalen": str(count)},
            timeout=12)
        if r is not None:
            try:
                rows = r.json()
                bars = [b for b in map(_sina_row_to_bar, rows or []) if b][-count:]
                if bars:
                    return {"index_key": index_key, "label": label, "name": label,
                            "bars": bars, "source": "sina"}
            except ValueError as e:
                logger.warning(f"etf_flow: sina kline {index_key} 非JSON响应: {e}")

    try:
        return _kline_from_csindex(index_key, count)
    except Exception as e:
        logger.warning(f"etf_flow: csindex kline {index_key} failed: {e}")
    raise RuntimeError(f"指数K线拉取失败: {label}")


def _kline_from_csindex(index_key: str, count: int) -> dict:
    """中证指数官网 index-perf 日K（官方 OHLC；全 16 组含北证50 均可查）。"""
    import requests
    code = INDEX_SECIDS[index_key].split(".", 1)[1]
    label = BROAD_INDEXES[index_key]["label"]
    end = _dt.date.today()
    start = end - _dt.timedelta(days=int(count * 1.8) + 30)   # 交易日≈自然日×0.7，留余量
    r = requests.get(
        "https://www.csindex.com.cn/csindex-home/perf/index-perf",
        params={"indexCode": code, "startDate": start.strftime("%Y%m%d"),
                "endDate": end.strftime("%Y%m%d")},
        headers={"User-Agent": "Mozilla/5.0",
                 "Referer": "https://www.csindex.com.cn/"},
        timeout=12)
    r.raise_for_status()
    data = (r.json() or {}).get("data") or []
    bars = [b for b in map(_csindex_row_to_bar, data) if b][-count:]
    if not bars:
        raise RuntimeError(f"csindex 无数据: {code}")
    return {"index_key": index_key, "label": label,
            "name": str(data[-1].get("indexNameCn") or label),
            "bars": bars, "source": "csindex"}


def fetch_tencent_closes(codes: list[str]) -> dict[str, dict]:
    """腾讯批量行情 -> {code: {close, pct, amount_yi}}。收盘后 close 即收盘价。"""
    out: dict[str, dict] = {}
    for i in range(0, len(codes), _QUOTE_BATCH):
        batch = codes[i:i + _QUOTE_BATCH]
        r = _retry_get("https://qt.gtimg.cn/q=" +
                       ",".join(_tencent_symbol(c) for c in batch), timeout=10)
        if r is None:
            continue
        try:
            for line in r.text.split(";"):
                m = re.search(r'v_\w{2}(\d{6})="([^"]*)"', line)
                if not m:
                    continue
                f = m.group(2).split("~")
                if len(f) < 38 or float(f[3] or 0) <= 0:
                    continue
                out[m.group(1)] = {
                    "close": _safe_float(f[3]),
                    "pct": _safe_float(f[32]),
                    "amount_yi": (_safe_float(f[37]) or 0.0) / 1e4,  # 万元 -> 亿
                }
        except Exception as e:
            logger.warning(f"etf_flow: tencent quote batch failed: {e}")
    return out


def fetch_holdings(code: str) -> dict:
    """东财 F10 基金季报前十大持仓（自解析；akshare fund_portfolio_hold_em
    1.18.48 已坏——demjson 解析东财返回失败）。取最新季度，topline=10。"""
    year = _dt.date.today().year
    r = _retry_get(
        "https://fundf10.eastmoney.com/FundArchivesDatas.aspx",
        params={"type": "jjcc", "code": code, "topline": "10", "year": str(year), "month": ""},
        headers={"User-Agent": "Mozilla/5.0",
                 "Referer": f"https://fundf10.eastmoney.com/ccmx_{code}.html"},
        timeout=15)
    if r is None:
        raise RuntimeError("F10 接口不可达")
    text = r.text

    m = re.search(r"(\d{4}年\d季度股票投资明细)", text)
    quarter = m.group(1) if m else ""
    m = re.search(r"截止至：.*?(\d{4}-\d{2}-\d{2})", text)
    as_of = m.group(1) if m else ""
    if not quarter:
        raise RuntimeError("F10 返回无持仓表（新基金未披露？）")

    rows: list[dict] = []
    # 列按内容模式识别（不同基金列数略有差异）：
    #   代码=首个 6 位数字列；名称=其后一列；占净值比=唯一 % 结尾列；
    #   最新价/持仓市值(万元)=% 列之后的两个数字列。实测无持股数列，
    #   市值/比例自洽（336,416万 × 3.55% ≈ 948 亿净资产）。
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", text, re.S):
        tds = [re.sub(r"<[^>]+>", "", td).strip().replace(",", "")
               for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        ci = next((i for i, t in enumerate(tds) if re.fullmatch(r"\d{6}", t)), None)
        if ci is None or ci + 1 >= len(tds) or not tds[ci + 1]:
            continue
        wi = next((i for i, t in enumerate(tds) if t.endswith("%")), None)
        if wi is None or wi + 2 >= len(tds):
            continue
        rows.append({
            "code": tds[ci], "name": tds[ci + 1],
            "weight": _safe_float(tds[wi].rstrip("%")),
            "price": _safe_float(tds[wi + 1]),
            "mcap_yi": round((_safe_float(tds[wi + 2]) or 0) / 1e4, 2),  # 万元 -> 亿
        })
        if len(rows) >= 10:
            break
    return {"code": code, "quarter": quarter, "as_of": as_of, "rows": rows}


# ── 落库 ───────────────────────────────────────────────────────────────────────

def _now_iso() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


def upsert_share_rows(date: str, exchange: str, rows: list[dict]) -> int:
    """一批快照行 upsert（ON CONFLICT(date,code) DO UPDATE，幂等可重放）。"""
    if not rows:
        return 0
    now = _now_iso()
    with db_cache._write_lock:
        conn = db_cache._conn()
        conn.executemany(
            """
            INSERT INTO etf_share_daily(date, code, exchange, name, share_yi, nav, updated_at)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(date, code) DO UPDATE SET
                name = excluded.name,
                share_yi = excluded.share_yi,
                nav = COALESCE(excluded.nav, etf_share_daily.nav),
                updated_at = excluded.updated_at
            """,
            [(date, r["code"], exchange, r.get("name"), r.get("share_yi"),
              r.get("nav"), now) for r in rows])
        conn.commit()
    return len(rows)


def update_closes(code: str, closes: dict[str, float]) -> int:
    """用 K 线/行情的 {date: close} 回填收盘价（只补 NULL，不覆盖已有值）。"""
    if not closes:
        return 0
    with db_cache._write_lock:
        conn = db_cache._conn()
        cur = conn.executemany(
            "UPDATE etf_share_daily SET close=? WHERE code=? AND date=? AND close IS NULL",
            [(c, code, d) for d, c in closes.items()])
        conn.commit()
        return cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0


def _szse_snapshot_is_stale(rows: list[dict]) -> bool:
    """深市快照与库内最近 SZ 日 (code, share, nav) 抽样全等 → 快照未翻新。

    防止把昨日快照记到今日名下（深交所文件盘后才翻新，08:30 兜底触发时
    可能拿到的还是昨日数据）。
    """
    try:
        conn = db_cache._conn()
        row = conn.execute(
            "SELECT MAX(date) AS d FROM etf_share_daily WHERE exchange='SZ'").fetchone()
        last = row["d"] if row else None
        if not last:
            return False                          # 库里没有 SZ 历史，无从比较
        sample = {r["code"]: (r.get("share_yi"), r.get("nav"))
                  for r in rows[:80]}
        same = diff = 0
        for code, (share, nav) in sample.items():
            old = conn.execute(
                "SELECT share_yi, nav FROM etf_share_daily WHERE date=? AND code=?",
                (last, code)).fetchone()
            if old is None:
                continue
            if abs((old["share_yi"] or 0) - (share or 0)) < 1e-6 and \
                    (old["nav"] is None or nav is None or
                     abs(old["nav"] - nav) < 1e-6):
                same += 1
            else:
                diff += 1
        return same > 0 and diff == 0             # 抽样全部一致=旧快照
    except Exception as e:
        logger.debug(f"etf_flow: stale check failed: {e}")
        return False


def fetch_fund_names() -> dict[str, str]:
    """天天基金全量名录 -> {code: 全称简称}（24h KV 缓存）。

    交易所简称是短风格（上交所把 510300 叫「300ETF」），分类与展示必须用
    天天全称（「沪深300ETF华泰柏瑞」）。名录含全市场基金（含场外），
    只取库内出现过的代码做交集。
    """
    cached = db_cache.get("etf_fund_names", ttl_seconds=86400)
    if cached:
        return cached
    import akshare as ak
    df = ak.fund_name_em()
    names = {str(r["基金代码"]).strip(): str(r["基金简称"]).strip()
             for _, r in df.iterrows()}
    db_cache.set("etf_fund_names", names, 86400, category="etf_flow")
    return names


def refresh_etf_meta(szse_rows: list[dict] | None = None) -> int:
    """用最新快照日 + 天天全称名录刷新 etf_meta，全量重算宽基分类。"""
    try:
        conn = db_cache._conn()
        row = conn.execute(
            "SELECT MAX(date) AS d FROM etf_share_daily").fetchone()
        latest = row["d"] if row else None
        if not latest:
            return 0
        rows = conn.execute(
            "SELECT code, name, exchange FROM etf_share_daily WHERE date=?",
            (latest,)).fetchall()
    except Exception as e:
        logger.warning(f"etf_flow: refresh_etf_meta read failed: {e}")
        return 0
    try:
        full_names = fetch_fund_names()
    except Exception as e:
        logger.warning(f"etf_flow: fund_name_em failed（用交易所简称兜底）: {e}")
        full_names = {}
    sz_info = {r["code"]: r for r in (szse_rows or [])}
    now = _now_iso()
    out_rows = []
    for r in rows:
        name = full_names.get(r["code"]) or (r["name"] or "")
        out_rows.append((
            r["code"], name, r["exchange"],
            (sz_info.get(r["code"]) or {}).get("issuer"),
            (sz_info.get(r["code"]) or {}).get("listed"),
            classify_index(name), now))
    with db_cache._write_lock:
        conn = db_cache._conn()
        conn.executemany(
            """
            INSERT INTO etf_meta(code, name, exchange, issuer, listed, index_key, updated_at)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code) DO UPDATE SET
                name = excluded.name,
                exchange = excluded.exchange,
                issuer = COALESCE(excluded.issuer, etf_meta.issuer),
                listed = COALESCE(excluded.listed, etf_meta.listed),
                index_key = excluded.index_key,
                updated_at = excluded.updated_at
            """,
            out_rows)
        conn.commit()
    return len(rows)


# ── 聚合 payload（纯读库，读层现算 <200ms） ───────────────────────────────────

def _db_dates(limit: int) -> list[str]:
    """库内最近 limit 个交易日（降序）。"""
    rows = db_cache._conn().execute(
        "SELECT DISTINCT date FROM etf_share_daily ORDER BY date DESC LIMIT ?",
        (limit + 15,)).fetchall()                 # 多取 15 日做前日基线缓冲
    return [r["date"] for r in rows]


def _load_etf_bars(code: str, since: str) -> list[dict]:
    rows = db_cache._conn().execute(
        "SELECT date, share_yi, close FROM etf_share_daily "
        "WHERE code=? AND date>=? ORDER BY date", (code, since)).fetchall()
    return [{"date": r["date"], "share_yi": r["share_yi"], "close": r["close"]}
            for r in rows]


def _sum_series(dates: list[str], per_etf: dict[str, dict[str, float]]) -> list[dict]:
    """多只 ETF 的 {code: {date: net}} 按日求和 -> [{date, net_in_yi}]。"""
    out = []
    for d in dates:
        total = 0.0
        for nets in per_etf.values():
            v = nets.get(d)
            if v is not None:
                total += v
        out.append({"date": d, "net_in_yi": round(total, 2)})
    return out


def _tail_sum(series: list[dict], n: int) -> float:
    vals = [s["net_in_yi"] for s in series[-n:]]
    return round(sum(v for v in vals if v is not None), 2)


def _etf_view(code: str, meta: dict, flows: list[dict], dates: list[str]) -> dict:
    """单只 ETF 的输出行。"""
    last = flows[-1] if flows else {}
    prev = flows[-2] if len(flows) > 1 else {}
    chg_pct = None
    if last.get("share_yi") and prev.get("share_yi"):
        chg_pct = round((last["share_yi"] / prev["share_yi"] - 1) * 100, 2)
    price_pct = None
    if last.get("close") and prev.get("close"):
        price_pct = round((last["close"] / prev["close"] - 1) * 100, 2)
    series = [{"date": f["date"], "net_in_yi": f["net_in_yi"]}
              for f in flows if f["date"] in set(dates)]
    return {
        "code": code, "name": meta.get("name") or "", "exchange": meta.get("exchange"),
        "issuer": meta.get("issuer"), "huijin": code in HUIJIN_BASKET_CODES,
        "share_yi": round(last.get("share_yi") or 0, 2),
        "close": last.get("close"),
        "price_pct": price_pct,
        "scale_yi": round((last.get("share_yi") or 0) * (last.get("close") or 0), 1)
        if last.get("close") else None,
        "chg_share_pct": chg_pct,
        "net_in_yi": last.get("net_in_yi"),
        "split_flag": last.get("split_flag") or False,
        "net_in_5d_yi": _tail_sum(series, 5),
        "streak_days": consecutive_days(flows),
        "series": series,
    }


def load_window(days: int = 20) -> dict:
    """读库现算宽基 ETF 资金监测 payload（同步阻塞，毫秒级）。"""
    days = max(5, min(days, 60))
    all_dates = _db_dates(days)
    if not all_dates:
        return {"ready": False,
                "message": "ETF 份额数据尚未采集（每日 23:10 自动采集，或点刷新触发）"}
    window_dates = all_dates[:days]               # 降序=最新在前
    since = all_dates[-1]                         # 最旧（含缓冲基线）
    dset = set(window_dates)
    latest_date = window_dates[0]

    metas = db_cache._conn().execute(
        "SELECT code, name, exchange, issuer, index_key FROM etf_meta").fetchall()

    broad: dict[str, list[dict]] = {}
    all_flows: dict[str, dict[str, float]] = {}
    market_nets: dict[str, dict[str, float]] = {}
    for m in metas:
        bars = _load_etf_bars(m["code"], since)
        if not bars:
            continue
        flows = compute_daily_flows(bars)
        nets = {f["date"]: f["net_in_yi"] for f in flows if f["net_in_yi"] is not None}
        market_nets[m["code"]] = nets
        if m["index_key"]:
            broad.setdefault(m["index_key"], []).append(
                _etf_view(m["code"], dict(m), flows, sorted(dset)))

    sorted_dates = sorted(dset)                   # 升序出序列
    groups = []
    total_nets: dict[str, dict[str, float]] = {}
    for key in INDEX_ORDER:
        etfs = broad.get(key) or []
        if not etfs:
            continue
        etfs.sort(key=lambda e: e["scale_yi"] or 0, reverse=True)
        nets = {c: market_nets[c] for c in
                (e["code"] for e in etfs if e["code"] in market_nets)}
        series = _sum_series(sorted_dates, nets)
        for c, n in nets.items():
            total_nets[c] = n
        last_share = sum(e["share_yi"] for e in etfs)
        last_scale = sum(e["scale_yi"] or 0 for e in etfs)
        groups.append({
            "key": key, "label": BROAD_INDEXES[key]["label"], "etf_count": len(etfs),
            "share_yi": round(last_share, 1), "scale_yi": round(last_scale, 1),
            "net_in_yi": series[-1]["net_in_yi"] if series else None,
            "net_in_5d_yi": _tail_sum(series, 5),
            "net_in_nd_yi": _tail_sum(series, len(series)),
            "streak_days": consecutive_days(series),
            "series": series, "etfs": etfs,
        })

    total_series = _sum_series(sorted_dates, total_nets)
    market_series = _sum_series(sorted_dates, market_nets)
    total = {
        "etf_count": len(total_nets),
        "share_yi": round(sum(e["share_yi"] for g in groups for e in g["etfs"]), 1),
        "scale_yi": round(sum(e["scale_yi"] or 0 for g in groups for e in g["etfs"]), 1),
        "net_in_yi": total_series[-1]["net_in_yi"] if total_series else None,
        "net_in_5d_yi": _tail_sum(total_series, 5),
        "net_in_nd_yi": _tail_sum(total_series, len(total_series)),
        "streak_days": consecutive_days(total_series),
        "series": total_series,
    }
    market_all = {
        "etf_count": len(market_nets),
        "net_in_yi": market_series[-1]["net_in_yi"] if market_series else None,
        "net_in_5d_yi": _tail_sum(market_series, 5),
        "series": market_series,
    }
    streak_groups = sum(1 for g in groups if (g["streak_days"] or 0) > 0)

    return {
        "ready": True, "generated_at": _now_iso(),
        "latest_date": latest_date,
        "prev_date": window_dates[1] if len(window_dates) > 1 else None,
        "days": days,
        "total": total, "market_all": market_all,
        "streak_groups": streak_groups,
        "groups": groups,
        "notes": [
            "净流入 = 当日份额较前一交易日变动 × 当日收盘价（申赎口径，非成交额口径）。",
            "上交所数据 T 日 23:00 后更新，深交所为盘后快照；深市 ETF 历史自本功能上线日起累积。",
            "份额单日变动 >30% 且基金规模（份额×收盘）基本守恒的，判为份额折算（拆分），"
            "该日净流入已置空并标记；规模同步跳变的是真实巨额申赎，正常计入。",
            "净流入统计口径为全部宽基 ETF（16 组全量求和），不筛「汇金」；表中「汇金」角标 = "
            "汇金 2024-2025 历史增持主力篮子（据基金定期报告前十大持有人披露，静态名单仅供参考）。",
        ],
    }


# ── 采集与调度 ─────────────────────────────────────────────────────────────────

def _local_today() -> str:
    return _dt.date.today().isoformat()


def _db_has_sh(date: str) -> bool:
    row = db_cache._conn().execute(
        "SELECT 1 AS x FROM etf_share_daily WHERE date=? AND exchange='SH' LIMIT 1",
        (date,)).fetchone()
    return row is not None


def _db_max_sh_date() -> str | None:
    row = db_cache._conn().execute(
        "SELECT MAX(date) AS d FROM etf_share_daily WHERE exchange='SH'").fetchone()
    return row["d"] if row else None


def _db_has_sh_sz(date: str) -> bool:
    row = db_cache._conn().execute(
        "SELECT 1 AS x FROM etf_share_daily WHERE date=? AND exchange='SZ' LIMIT 1",
        (date,)).fetchone()
    return row is not None


def _backfill_closes(codes_limit: int | None = None) -> None:
    """回填收盘价：当日全量走腾讯批量行情（快），历史 NULL 行走 K 线（慢，
    只对宽基做）。codes_limit 限制单轮 K 线回填的 ETF 数，防首轮卡调度。"""
    max_date = _db_max_sh_date()
    if not max_date:
        return
    # 1) 当日全市场：批量行情拿收盘价（收盘后 close 即收盘价）
    rows = db_cache._conn().execute(
        "SELECT DISTINCT code FROM etf_share_daily WHERE date=?", (max_date,)).fetchall()
    codes = [r["code"] for r in rows]
    quotes = fetch_tencent_closes(codes)
    touched = 0
    for code, q in quotes.items():
        touched += update_closes(code, {max_date: q["close"]})
    # 2) 近 12 个自然日 close 仍 NULL 的宽基：逐只 K 线回填（停机补漏场景）
    need = db_cache._conn().execute(
        """
        SELECT DISTINCT d.code AS code FROM etf_share_daily d
        JOIN etf_meta m ON m.code = d.code
        WHERE d.close IS NULL AND m.index_key IS NOT NULL
          AND d.date >= date(?, '-12 day')
        """, (max_date,)).fetchall()
    codes = [r["code"] for r in need][:codes_limit]
    if codes:
        with ThreadPoolExecutor(5) as pool:
            results = list(pool.map(lambda c: (c, _etf_kline(c)), codes))
        for c, k in results:
            update_closes(c, k)
    logger.info(f"etf_flow: close 回填 当日行情 {touched} 行 / K线补漏 {len(codes)} 只")


async def collect_once() -> dict:
    """单次采集：SSE 水位锚定 → 双所落库 → 收盘价回填 → meta 刷新。幂等。"""
    if _STATE["running"]:
        return {"status": "already_running"}
    _STATE["running"] = True
    try:
        return await asyncio.to_thread(_collect_once_sync)
    finally:
        _STATE["running"] = False


def _align_szse_snapshot(max_sh: str) -> bool:
    """把当前深市快照对齐到 max_sh 水位日（collect 早退路径共用）。

    适用场景：backfill 后首跑只写 SH；昨夜 23:10 的 SZ 拉取失败/被跳过，
    次日 08:30 兜底触发时 SSE 当日未发布走 sse_not_ready 早退——两种情况
    都到不了主循环的 SZ 分支。快照反映最近一个交易日的盘后份额，仅当
    水位日足够新（≤3 自然日）且该日无 SZ 行、快照未陈旧时才落库 + 刷 meta；
    幂等（每水位日只写一次），盘后翻新的快照留给当晚 23:10 正常路径。
    """
    if not max_sh or _db_has_sh_sz(max_sh):
        return False
    try:
        if (_dt.date.today() - _dt.date.fromisoformat(max_sh)).days > 3:
            return False                          # 停机多日，快照含多日变动无法归因
    except ValueError:
        return False
    szse_rows = fetch_szse_snapshot()
    if not szse_rows or _szse_snapshot_is_stale(szse_rows):
        return False
    upsert_share_rows(max_sh, "SZ", szse_rows)
    _STATE["last_szse_date"] = max_sh
    logger.info(f"etf_flow: SZSE 快照对齐 {max_sh}（{len(szse_rows)} 行）")
    refresh_etf_meta(szse_rows)
    return True


def _collect_once_sync() -> dict:
    today = _dt.date.today()
    # 回看 10 自然日找漏日（跳过周末）；SSE 空=未发布/接口挂 → 当日放弃
    candidates: list[str] = []
    for i in range(10):
        d = today - _dt.timedelta(days=i)
        if d.weekday() >= 5:
            continue
        ds = d.isoformat()
        if not _db_has_sh(ds):
            candidates.append(ds)
    if not candidates:
        # 沪市水位已齐：补深市对齐（可能缺）后直接收尾
        max_sh = _db_max_sh_date() or ""
        wrote_sz = _align_szse_snapshot(max_sh)
        _STATE.update(last_run=_now_iso(), last_status="ok",
                      last_error="", last_sse_date=max_sh)
        _backfill_closes(codes_limit=60)
        return {"status": "up_to_date", "szse": wrote_sz}

    wrote_sz = False
    szse_rows: list[dict] | None = None
    for d in candidates:                          # 最新在前
        rows = fetch_sse_share(d)
        if rows is None:
            if d == today.isoformat():
                # 当日 SSE 未发布（23:00 前）——08:30 兜底触发每天都走这里；
                # 深市快照此刻仍是昨日盘后数据，正好对齐到昨日水位
                wrote = _align_szse_snapshot(_db_max_sh_date() or "")
                _backfill_closes(codes_limit=60)   # 顺手补 close 缺口（60 只/轮）
                _STATE.update(last_run=_now_iso(), last_status="sse_not_ready",
                              last_error="", last_sse_date=_db_max_sh_date() or "")
                return {"status": "sse_not_ready", "date": d, "szse": wrote}
            continue                             # 更早的空=非交易日（法定假日）
        upsert_share_rows(d, "SH", rows)
        _STATE["last_sse_date"] = d
        logger.info(f"etf_flow: SSE {d} 落库 {len(rows)} 行")

        # 深市：只跟最新水位日对齐，且快照未翻新（陈旧）时跳过
        if d == (_db_max_sh_date() or "") and not _db_has_sh_sz(d):
            szse_rows = szse_rows or fetch_szse_snapshot()
            if szse_rows and not _szse_snapshot_is_stale(szse_rows):
                upsert_share_rows(d, "SZ", szse_rows)
                _STATE["last_szse_date"] = d
                wrote_sz = True
                logger.info(f"etf_flow: SZSE 快照记为 {d}（{len(szse_rows)} 行）")
        break                                     # 每轮只补最新一个缺日

    refresh_etf_meta(szse_rows)
    _backfill_closes(codes_limit=60)
    _STATE.update(last_run=_now_iso(), last_status="ok", last_error="")
    return {"status": "ok", "sse_date": _STATE["last_sse_date"],
            "szse": wrote_sz}


async def backfill_sse(max_trading_days: int = 60) -> dict:
    """首次建库/长期停机后回溯沪市历史（深市快照是今日的，不能记到历史日名下）。"""
    return await asyncio.to_thread(_backfill_sse_sync, max_trading_days)


def _backfill_sse_sync(max_trading_days: int = 60) -> dict:
    today = _dt.date.today()
    done = 0
    for i in range(100):                          # 100 自然日 ≈ 68 个交易日
        if done >= max_trading_days:
            break
        d = today - _dt.timedelta(days=i)
        if d.weekday() >= 5:
            continue
        ds = d.isoformat()
        if _db_has_sh(ds):
            continue
        rows = fetch_sse_share(ds)
        if rows is None:
            continue
        upsert_share_rows(ds, "SH", rows)
        done += 1
        time.sleep(0.3)                           # 对交易所接口客气一点
    logger.info(f"etf_flow: SSE 历史回溯 {done} 个交易日")
    # 先刷 meta 再回填收盘价——close 回填的 need 查询按 meta.index_key 筛宽基，
    # meta 为空时 JOIN 出 0 只（09-18 线上踩过：60 天历史 close 全空）
    refresh_etf_meta()
    _backfill_closes(codes_limit=None)
    return {"backfilled": done}


async def run_forever() -> None:
    """每日 23:10（SSE 23:00 更新后）+ 次日 08:30 双触发采集；启动补跑。"""
    if os.getenv("QF_NO_ETF_SHARE", "") == "1":
        return
    await asyncio.sleep(60)
    try:
        n = db_cache._conn().execute(
            "SELECT COUNT(*) AS c FROM etf_share_daily").fetchone()["c"]
        max_d = _db_max_sh_date()
        stale_days = (( _dt.date.fromisoformat(max_d) - _dt.date.today()).days
                      if max_d else 999)
        if not n or abs(stale_days) > 10:
            await backfill_sse(60)
    except Exception as e:
        logger.warning(f"etf_flow: backfill gate failed: {e}")

    await collect_once()

    while True:
        now = _dt.datetime.now()
        points = []
        for offset in (0, 1):                     # 今日 23:10 + 明日 08:30
            base = now + _dt.timedelta(days=offset)
            points.append(base.replace(hour=23, minute=10, second=0, microsecond=0))
            points.append(base.replace(hour=8, minute=30, second=0, microsecond=0))
        nxt = min(p for p in points if p > now)
        await asyncio.sleep(max(60, (nxt - now).total_seconds()))
        try:
            res = await collect_once()
            if res.get("status") == "sse_not_ready":
                logger.info("etf_flow: SSE 当日未发布，等下个触发点重试")
        except Exception as e:
            _STATE["last_status"] = "error"
            _STATE["last_error"] = f"{type(e).__name__}: {e}"
            logger.warning(f"etf_flow: collect failed: {e}")


def status() -> dict:
    try:
        row = db_cache._conn().execute(
            "SELECT COUNT(*) AS c, MAX(date) AS d FROM etf_share_daily").fetchone()
        row_count, max_date = row["c"], row["d"]
        broad = db_cache._conn().execute(
            "SELECT COUNT(*) AS c FROM etf_meta WHERE index_key IS NOT NULL"
        ).fetchone()["c"]
    except Exception:
        row_count, max_date, broad = 0, None, 0
    return {**_STATE, "row_count": row_count, "max_date": max_date,
            "broad_count": broad}
