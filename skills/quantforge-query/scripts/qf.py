#!/usr/bin/env python3
"""quantforge 数据查询 CLI — 供 hermes 等 AI agent 调用。

仅用标准库；行情/信号/复盘类数据免登录，自选股等用户数据需 QF_USERNAME/QF_PASSWORD。
用法: python3 qf.py <命令> [参数] [--full]
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = os.environ.get("QF_BASE_URL", "http://62.234.61.169").rstrip("/")
TOKEN_FILE = Path(os.environ.get("QF_TOKEN_FILE", str(Path.home() / ".hermes/.qf_token.json")))
MAX_OUT = 20000  # 默认输出上限(字符), 保护 agent 上下文


def _die(msg, code=1):
    print("错误: " + msg, file=sys.stderr)
    sys.exit(code)


def _http(method, path, params=None, form=None, token=None, timeout=45):
    url = BASE + path
    if params:
        clean = {k: v for k, v in params.items() if v is not None}
        if clean:
            url += "?" + urllib.parse.urlencode(clean)
    data = urllib.parse.urlencode(form).encode() if form else None
    req = urllib.request.Request(url, data=data, method=method)
    if form:
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        _die("HTTP %s %s %s" % (e.code, path, body))
    except urllib.error.URLError as e:
        _die("连接失败 %s (%s) — 检查 QF_BASE_URL/网络" % (e.reason, BASE))


def _login():
    user = os.environ.get("QF_USERNAME", "")
    pw = os.environ.get("QF_PASSWORD", "")
    if not user or not pw:
        _die("该命令需要登录: 设置 QF_USERNAME/QF_PASSWORD 后重试(仅自选股等用户数据需要; 行情/信号/复盘免登录)")
    d = _http("POST", "/api/auth/token", form={"username": user, "password": pw})
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(json.dumps({"token": d["access_token"], "ts": time.time()}))
    return d["access_token"]


def _token(force=False):
    if not force:
        try:
            d = json.loads(TOKEN_FILE.read_text())
            if time.time() - d.get("ts", 0) < 6 * 24 * 3600:  # 提前1天续期
                return d["token"]
        except Exception:
            pass
    return _login()


def _emit(data, full=False):
    out = json.dumps(data, ensure_ascii=False, indent=1, default=str)
    if not full and len(out) > MAX_OUT:
        out = out[:MAX_OUT] + "\n…[输出超 %d 字符已截断, 加 --full 看全量]" % MAX_OUT
    print(out)


def _get(path, params=None, auth=False, full=False):
    token = _token() if auth else None
    try:
        return _emit(_http("GET", path, params=params, token=token), full)
    except SystemExit:
        if auth:  # token 失效重试一次
            return _emit(_http("GET", path, params=params, token=_login()), full)
        raise


def _norm_code(code):
    """600519 → SH600519 风格由服务端处理; 这里仅去空白转大写。"""
    return code.strip().upper()


def main():
    args = sys.argv[1:]
    full = "--full" in args
    args = [a for a in args if a != "--full"]
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__.strip() + "\n\n命令列表:\n" + "\n".join("  " + l for l in COMMANDS))
        return
    cmd, rest = args[0], args[1:]

    def need(n, usage):
        if len(rest) < n:
            _die("用法: qf.py %s" % usage)

    if cmd == "login":
        _login()
        print("登录成功, token 已缓存到 " + str(TOKEN_FILE))
    elif cmd == "get":
        need(1, "get <api路径> [k=v ...]  例: get /api/market/kline/600519 count=60")
        params = {}
        for kv in rest[1:]:
            if "=" in kv:
                k, v = kv.split("=", 1)
                params[k] = v
        _get(rest[0], params or None, auth="--auth" in rest, full=full)
    elif cmd == "overview":
        _get("/api/market-overview", full=full)
    elif cmd == "overview-brief":
        _get("/api/market-overview/ai-brief", full=full)
    elif cmd == "quote":
        need(1, "quote <code> [code2 ...]  例: quote 600519 000858")
        for c in rest:
            _get("/api/market/quote/" + _norm_code(c), full=full)
    elif cmd == "kline":
        need(1, "kline <code> [period] [count]  period: day|week|month|m5|m15|m30|m60")
        period = rest[1] if len(rest) > 1 else "day"
        count = rest[2] if len(rest) > 2 else "120"
        _get("/api/market/kline/" + _norm_code(rest[0]), {"period": period, "count": count}, full=full)
    elif cmd == "minute":
        need(1, "minute <code>")
        _get("/api/market/minute/" + _norm_code(rest[0]), full=full)
    elif cmd == "indices":
        _get("/api/market/indices", full=full)
    elif cmd == "breadth":
        _get("/api/market/breadth", full=full)
    elif cmd == "movers":
        _get("/api/market/movers", full=full)
    elif cmd == "limit-pool":
        _get("/api/market/limit-pool", full=full)
    elif cmd == "turnover":
        _get("/api/market/turnover", full=full)
    elif cmd == "hsgt":
        _get("/api/market/hsgt", full=full)
    elif cmd == "all-stocks":
        _get("/api/market/all-stocks", full=full)
    elif cmd == "search":
        need(1, "search <关键词>")
        _get("/api/market/search-global/" + urllib.parse.quote(rest[0]), full=full)
    elif cmd == "datasource":
        _get("/api/market/datasource-status", full=full)
    elif cmd == "picks":
        strategy = rest[0] if rest else None
        _get("/api/ai-picks/daily", {"strategy": strategy}, full=full)
    elif cmd == "picks-status":
        _get("/api/ai-picks/status", full=full)
    elif cmd == "picks-history":
        _get("/api/ai-picks/history", full=full)
    elif cmd == "picks-date":
        need(1, "picks-date <YYYY-MM-DD>")
        _get("/api/ai-picks/history-date/" + rest[0], full=full)
    elif cmd == "signals-hot":
        _get("/api/signal/hot_stocks", full=full)
    elif cmd == "northbound":
        _get("/api/signal/northbound", full=full)
    elif cmd == "dragon-board":
        need(1, "dragon-board <code|all>")
        if rest[0].lower() == "all":
            _get("/api/signal/dragon_board_all", full=full)
        else:
            _get("/api/signal/dragon_board/" + _norm_code(rest[0]), full=full)
    elif cmd == "industry-rank":
        _get("/api/signal/industry_rank", full=full)
    elif cmd == "concepts":
        need(1, "concepts <code>")
        _get("/api/signal/concepts/" + _norm_code(rest[0]), full=full)
    elif cmd == "unlock":
        need(1, "unlock <code>")
        _get("/api/signal/unlock/" + _norm_code(rest[0]), full=full)
    elif cmd == "capital":
        need(1, "capital <code>  主力/融资/大宗/解禁四维汇总")
        _get("/api/capital/summary/" + _norm_code(rest[0]), full=full)
    elif cmd == "capital-main":
        need(1, "capital-main <code>")
        _get("/api/capital/mainforce/" + _norm_code(rest[0]), full=full)
    elif cmd == "capital-margin":
        need(1, "capital-margin <code>")
        _get("/api/capital/margin/" + _norm_code(rest[0]), full=full)
    elif cmd == "capital-funds120":
        need(1, "capital-funds120 <code>")
        _get("/api/capital/funds_120d/" + _norm_code(rest[0]), full=full)
    elif cmd == "predictions":
        _get("/api/predictions/", full=full)
    elif cmd == "winrate":
        _get("/api/predictions/recent-winrate", full=full)
    elif cmd == "strategy-winrate":
        _get("/api/predictions/strategy-winrate", full=full)
    elif cmd == "review":
        _get("/api/review/summary", {"date": rest[0] if rest else None}, full=full)
    elif cmd == "review-history":
        _get("/api/review/history", full=full)
    elif cmd == "watchlist":
        _get("/api/watchlist/", auth=True, full=full)
    else:
        _die("未知命令: %s (help 查看命令列表)" % cmd)


COMMANDS = [
    "overview                       大盘仪表盘(六维评分/指数/情绪)",
    "overview-brief                 大盘 AI 简报",
    "indices                        指数行情",
    "breadth / movers / limit-pool / turnover / hsgt   市场宽度/涨跌榜/涨跌停池/成交/沪深港通",
    "all-stocks                     全市场股票列表(大!默认截断)",
    "search <关键词>                全局搜索股票",
    "quote <code>...                实时行情",
    "kline <code> [period] [count]  K线(day/week/month/m5/m15/m30/m60)",
    "minute <code>                  分时",
    "picks [strategy]               AI荐股(今日最新时段)",
    "picks-status / picks-history / picks-date <d>  荐股状态/历史",
    "signals-hot / northbound       热股/北向资金",
    "dragon-board <code|all>        连板天梯",
    "industry-rank                  行业排名",
    "concepts <code> / unlock <code> 概念/解禁",
    "capital <code>                 资金四维汇总(主力/融资/大宗/解禁)",
    "capital-main/-margin/-funds120 <code>  分项",
    "predictions / winrate / strategy-winrate  预测与胜率",
    "review [date]                  每日复盘聚合",
    "review-history                 复盘历史",
    "watchlist                      自选股(需登录)",
    "get <path> [k=v] [--auth]      通用GET任意 /api 路径",
    "login                          登录并缓存token",
]

if __name__ == "__main__":
    main()
