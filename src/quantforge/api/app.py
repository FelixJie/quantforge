"""FastAPI application factory."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path


def _load_dotenv() -> None:
    """Load project-root .env into os.environ (best-effort, zero-dependency).

    python-dotenv 未安装，而 ai_client 等模块在 **import 时** 就读 os.getenv
    (如 ANTHROPIC_API_KEY → MiniMax key)。run_backend.bat 不会注入这些变量，
    所以必须在任何 quantforge 路由导入**之前**把 .env 灌进 os.environ，否则
    LLM key 为空 → MiniMax 报 "Authentication Fails"。已存在的环境变量不覆盖
    (真实 env 优先于 .env)。从本文件向上找 .env，兼容从任意 CWD 启动。
    """
    here = Path(__file__).resolve()
    for base in (Path.cwd(), *here.parents):
        f = base / ".env"
        if not f.exists():
            continue
        try:
            for raw in f.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = val
        except Exception:
            pass
        break


_load_dotenv()

# These imports must follow dotenv loading: route modules read env at import time.
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from quantforge.api.routes import (  # noqa: E402
    ai_picks, auth, backtest, capital_flow, market, news,
    research, screener, sector, signal_hub, strategy, strategy_editor, system,
)
from quantforge.api.routes import (  # noqa: E402
    llm_stats, notification, predictions, yaml_strategy, stock_analysis,
    watchlist, alert, stock_data, blog, fenchuan, chat, home, admin,
    stock_compare, morning, review, price_surge, feishu, quarterly, trend,
    android, daily_summary, factor_research, quant_pipeline, us_map,
    sector_leaders, national_team, sentiment_monitor, push, qq_group,
    add_signal, lianban, ai_replay, signal_push, market_overview, ai_materials,
    oversold, overheat, investment,
)


# ── 活跃埋点：路径 → 功能名归一化 ──────────────────────────────────────────────
# 按前缀把 API 路径映射成对运营有意义的「功能」名。顺序敏感：先匹配更具体的。
# 未命中的有 token 请求归「其他」，仍计入 DAU；不在此表也不影响活跃判定。
_FEATURE_RULES = [
    ("/api/investment",      "美股指挥中心"),
    ("/api/chat",            "AI对话"),
    ("/api/stock-analysis",  "个股分析"),
    ("/api/ai-picks",        "AI推荐"),
    ("/api/watchlist",       "自选股"),
    ("/api/research",        "研报精读"),
    ("/api/keyword",         "研报精读"),
    ("/api/screener",        "选股器"),
    ("/api/backtest",        "回测"),
    ("/api/strategy",        "策略"),
    ("/api/yaml",            "策略"),
    ("/api/sector",          "板块"),
    ("/api/capital-flow",    "资金流"),
    ("/api/market",          "行情"),
    ("/api/lianban",         "连板聚焦"),
    ("/api/stock-data",      "行情"),
    ("/api/predictions",     "预测"),
    ("/api/trend",           "趋势预测"),
    ("/api/national-team",   "国家队动向"),
    ("/api/signal",          "信号"),
    ("/api/notification",    "通知"),
    ("/api/alert",           "提醒"),
    ("/api/feishu",          "飞书"),
    ("/api/push",            "聚合推送"),
    ("/api/blog",            "博客"),
    ("/api/xingqiu",         "博客"),
    ("/api/home",            "首页"),
    ("/api/price-surge",     "涨价逻辑"),
    ("/api/ai-materials",    "AI物料价格"),
]

# 不计入活跃的路径前缀：后台自查/统计端点（admin、llm-stats）会被运营反复刷新，
# 计入会把管理员自己刷成「最活跃用户」并放大 DAU；鉴权/系统心跳同理排除。
_ACTIVITY_SKIP_PREFIXES = (
    "/api/admin", "/api/llm-stats", "/api/auth", "/api/system", "/api/cache",
)


def _classify_feature(path: str) -> str | None:
    if not path.startswith("/api/"):
        return None
    for prefix in _ACTIVITY_SKIP_PREFIXES:
        if path.startswith(prefix):
            return None
    for prefix, name in _FEATURE_RULES:
        if path.startswith(prefix):
            return name
    return "其他"


def _maybe_log_activity(request: Request) -> None:
    """从请求里解析登录账号 + 功能，写一条活跃记录。匿名/无关路径直接跳过。"""
    path = request.url.path
    feature = _classify_feature(path)
    if feature is None:
        return
    auth = request.headers.get("authorization") or ""
    if not auth.lower().startswith("bearer "):
        return  # 匿名请求不计活跃（活跃 = 已登录账号在用）
    token = auth[7:].strip()

    from jose import JWTError, jwt
    from quantforge.api.routes.auth import _SECRET_KEY, _ALGORITHM, _get_user_by_username
    try:
        payload = jwt.decode(token, _SECRET_KEY, algorithms=[_ALGORITHM])
        username = payload.get("sub")
    except JWTError:
        return
    if not username:
        return
    user = _get_user_by_username(username)
    user_id = user["id"] if user else ""

    from quantforge.data.storage import db_cache
    db_cache.log_activity(user_id, username, feature, request.method, path)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan: startup and shutdown hooks."""
    import asyncio

    # 调大默认线程池：to_thread 承载了 sqlite 读写 + 各数据源网络拉取，
    # 默认池(~CPU+4)在后台预热器与慢上游(如被限速的 reportapi，单请求可达
    # 上百秒)并发时极易被占满，导致连缓存命中的请求也排队 → 全站挂起。
    # 但 64 太大(2026-12-02 二次收紧 64→16)：to_thread 任务多含全量拉取
    # (numpy/pandas 中间态 + db_cache 每线程 sqlite 连接 2MB 页缓存)，线程数
    # 直接抬 RSS 基线与峰值，2.4G memory.high 下被内核限流抖死(11-25/12-02
    # 两次事故)。GIL 使纯 Python 段本就串行，16 并发足够，内存省 ~1 亿+。
    from concurrent.futures import ThreadPoolExecutor
    asyncio.get_running_loop().set_default_executor(
        ThreadPoolExecutor(max_workers=16, thread_name_prefix="qf-io"))

    # 后台任务开关：QF_NO_BG=1 全禁；QF_NO_<NAME>=1 单独禁（META/SNAPSHOT/KLINE/REPORT）
    # 用于隔离事件循环卡死源 + 让运维可按环境裁剪重型后台预热。
    import os
    import uuid

    from quantforge.data.storage import db_cache

    # Verify the durable order journal before any live/background strategy can run.
    # A broken ledger is a startup blocker: never guess whether an interrupted fill
    # happened and never resume trading against an inconsistent virtual portfolio.
    from quantforge.quant import paper as _paper
    from loguru import logger as _startup_logger

    recovery_report = await asyncio.to_thread(_paper.recover_order_ledger)
    app.state.quant_ledger_recovery = recovery_report
    if not recovery_report.get("ok"):
        _startup_logger.critical(
            f"Quant ledger recovery failed; refusing application startup: {recovery_report}"
        )
        raise RuntimeError("QuantForge order ledger recovery failed; trading startup blocked")

    def _bg_on(name: str) -> bool:
        if os.getenv("QF_NO_BG") == "1":
            return False
        return os.getenv(f"QF_NO_{name}") != "1"

    def _spawn_bg(delay, coro):
        """后台任务错峰启动(2026-09-11 修线上重启风暴):

        服务被 cgroup OOM 杀掉重启后各缓存全空,~30 个后台循环会在同一秒涌入、
        同时全量拉数据重建缓存(qf-io 线程池瞬间 35+ 线程并发外拉,RSS 峰值冲破
        MemoryMax 1500M),于是又被杀、再重启、再预热,自激成 8-15 分钟一循环的
        502 风暴——而稳态(RSS+冷页入 swap)本塞得下,曾连续跑 3 天。重活按分钟
        级错峰,让请求处理先稳住、冷页有时间沉入 swap 再放重活。

        错峰梯度(秒): 0=轻量/纯定时调度  60-180=抓取循环  300-600=全量灌库/
        流水线补跑  720-900=整站重型预热(板块汇总/个股详情)。
        """
        async def _deferred():
            try:
                if delay:
                    await asyncio.sleep(delay)
                    from loguru import logger
                    logger.info(
                        f"[bg-stagger] 错峰启动 {getattr(coro, '__qualname__', '?')}")
                await coro
            except asyncio.CancelledError:
                coro.close()  # 还没轮到启动就 shutdown:主动关闭,避免 never-awaited 警告
                raise
        return asyncio.create_task(_deferred())

    # ── Leader 选举：多 worker 部署(uvicorn --workers N)下，每个 worker 进程都会
    # 跑一遍 lifespan。若不加约束，每日 LLM 重活(产业链精读/晨报复盘/季报/涨价归档/
    # 荐股结算)会跑 N 遍 → token 成本翻倍，且归档/落库并发写竞态。这里用 SQLite 抢一把
    # 'background' 锁，只有抢到的 worker(leader)才启动下面那批后台任务；非 leader 仅
    # 低频轮询尝试接管(原 leader 进程死掉、锁过期即被接管，避免后台全停)。
    owner = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
    app.state.bg_owner = owner
    app.state.bg_started = False  # 守卫：保证那批后台任务全进程只启动一次
    is_leader = db_cache.try_acquire_leader("background", owner)

    def _start_background_tasks() -> None:
        """启动那一批后台/定时任务（仅 leader 调用一次，由 app.state.bg_started 守卫）。

        内部仍按各自的 _bg_on(...) / QF_ENABLE_* 单项开关决定是否真正起每一项——
        本函数只负责「是否由本 worker 来编排启动」这一层。
        """
        if app.state.bg_started:
            return
        app.state.bg_started = True
        _spawn_background_tasks()

    def _spawn_background_tasks() -> None:
        if _bg_on("META"):
            # warm up stock metadata cache in background (non-blocking)
            from quantforge.data.storage.stock_meta_cache import refresh as refresh_meta
            _spawn_bg(0, refresh_meta())

        if _bg_on("SNAPSHOT"):
            # background whole-market quote-snapshot refresher (keeps the stock_quote
            # table fresh so list/quote displays serve from SQL in <1s).
            from quantforge.data.feed import snapshot
            app.state.snapshot_task = _spawn_bg(60, snapshot.run_forever())

        if _bg_on("KLINE"):
            # background watchlist K-line prewarmer (pre-fetch daily K-lines for
            # watchlisted codes so the watchlist page draws mini-charts instantly).
            from quantforge.api.routes import market
            app.state.kline_warmer_task = _spawn_bg(
                120, market.watchlist_kline_warmer())

        # 全市场日 K 线预热（供 AI 荐股全市场扫描读缓存）。默认开，QF_NO_MARKET_KLINE=1 关。
        # 低速分批灌库，盘后跑、盘中不抢带宽；稳态每 6h 增量。
        if _bg_on("MARKET_KLINE"):
            from quantforge.api.routes import market
            # 全市场灌库最重,排 10min 让快照/自选先热
            app.state.market_kline_warmer_task = _spawn_bg(
                600, market.market_kline_warmer())

        # 个股详情预热：把「自选股 + 最近查询过的股」的 overview/technical/momentum/
        # fundamental 提前拉好落 SWR 缓存，让这些股的详情页首屏秒开（冷门股仍首访现拉，
        # 之后纳入下次预热）。默认开，QF_NO_DETAIL_WARM=1 关。低并发、盘中5min/盘后30min。
        if _bg_on("DETAIL_WARM"):
            from quantforge.api.routes import stock_analysis
            # 个股详情预热最重(overview/技术面/动量/基本面多路并发),压轴 15min
            app.state.detail_warmer_task = _spawn_bg(
                900, stock_analysis.stock_detail_warmer())

        # 机构研报预热：**默认关闭**（需显式 QF_ENABLE_REPORT=1 开启）。
        # 本环境东财 reportapi 被代理劫持，单请求可挂到上百秒，startup 定时预热会拖死
        # 事件循环 → 全站卡死。研报改为按需拉取（打开个股详情时 /research/summary 触发）。
        if os.getenv("QF_ENABLE_REPORT") == "1":
            from quantforge.api.routes import research
            app.state.report_warmer_task = _spawn_bg(
                900, research.watchlist_report_warmer())

        # 全市场研报全量/增量同步：开机库空补近一年全量，之后每天 18:30 增量。
        # **默认关闭**（需 QF_ENABLE_REPORT_SYNC=1）——东财 reportapi 在本环境间歇被劫持，
        # 须运维确认网络可达后再开；首灌约几分钟、走独立 to_thread 不阻塞事件循环。
        if os.getenv("QF_ENABLE_REPORT_SYNC") == "1":
            from quantforge.api.routes import research
            app.state.report_sync_task = _spawn_bg(
                600, research.report_sync_scheduler())

        # 每日定时产业链精读（默认开，QF_NO_RESEARCH_DAILY=1 关闭）：每天到起跑时刻
        # (QF_RESEARCH_START_HOUR，默认2点)后按关键词清单顺序「连跑」——前一个跑完立刻接力
        # 下一个，串行不并发；前端只读结果，不由用户点按钮触发重活。
        if _bg_on("RESEARCH_DAILY"):
            from quantforge.api.routes import research
            app.state.research_daily_task = _spawn_bg(
                0, research.daily_keyword_scheduler())

        # 手动触发的等待队列消化器：有空闲并发名额时自动取队首开跑（跑完接着补位）。
        # 与每日定时任务解耦——即使关掉定时重跑(QF_NO_RESEARCH_DAILY=1)，手动排队仍要能消化。
        if _bg_on("RESEARCH_QUEUE"):
            from quantforge.api.routes import research
            app.state.research_queue_task = _spawn_bg(
                0, research.research_queue_worker())

        # 知识星球博客抓取（机构荐股）：开机挂定时循环，整点每小时抓一轮增量落库。
        # 默认开（QF_NO_BLOG_CRAWL=1 关），与公众号同节奏——zsxq 间歇 1059 限流时
        # 整轮自动跳过仅记 warning，cookie 有效的整点即入库；走专属线程池不阻塞事件
        # 循环。手动触发仍可用 POST /api/xingqiu/refresh（单轮）/ /api/xingqiu/backfill。
        if _bg_on("BLOG_CRAWL"):
            from quantforge.api.routes import blog
            app.state.blog_crawl_task = _spawn_bg(90, blog.crawl_loop())

        # 公众号（纷传圈子）抓取：开机挂定时循环，每 5 分钟抓一轮增量落库。
        # 默认开（QF_NO_FENCHUAN_CRAWL=1 关）；登录态失效时轮次自动跳过，手动刷新仍可用
        # POST /api/fenchuan/refresh。走专属线程池不阻塞事件循环。
        if _bg_on("FENCHUAN_CRAWL"):
            from quantforge.api.routes import fenchuan
            app.state.fenchuan_crawl_task = _spawn_bg(120, fenchuan.crawl_loop())

        # 飞书群消息抓取：OAuth 授权后每 5 分钟增量拉取用户所在全部群的消息。
        # 未授权时跳过（不报错），可用 GET /api/feishu/auth-url 跳转授权。
        # 默认开（QF_NO_FEISHU_CRAWL=1 关）。
        if _bg_on("FEISHU_CRAWL"):
            app.state.feishu_crawl_task = _spawn_bg(60, feishu.crawl_loop())
            # 图片/视频文字提取（OCR）：每 10 分钟回填一批待识别媒体消息。
            app.state.feishu_ocr_task = _spawn_bg(180, feishu.ocr_loop())

        # 公众号→飞书群聚合转发：把飞书来源群（震哥62/A姆爷/🍊不糊涂/六野会…）
        # 与「Henry」(纷传圈子)的新增内容（图+OCR/正文）及时推送到指定飞书目标群，
        # 机器人 tenant token 发送，post 富文本文+图合一，标注来源。
        # 飞书消息用 pushed 列、Henry 帖用 max_id 水位去重。
        # 默认开（QF_NO_PUSH=1 关）。
        if _bg_on("PUSH"):
            app.state.push_task = _spawn_bg(0, push.push_loop())

        # 盘中分段汇总推送（默认开，QF_NO_DAILY_SUMMARY_PUSH=1 关）：交易日
        # 11:33/13:03/15:03 各生成一段三源汇总（9:00-11:30/11:30-13:00/13:00-15:00）
        # 并推送飞书目标群；复用 push 模块的目标群/发送应用配置，详见 daily_summary。
        if _bg_on("DAILY_SUMMARY_PUSH"):
            app.state.daily_summary_push_task = _spawn_bg(
                0, daily_summary.schedule_loop())

        # 当日信号每日推送（默认开，QF_NO_SIGNAL_PUSH=1 关）：交易日 09:26 推超短量价
        # 竞价突破（9:25 定格缓存）、15:05 推动能买点+补仓信号「今日触发」清单（先低速
        # 补一轮全市场日K增量再生成，详见 signal_push 模块注释）。
        if _bg_on("SIGNAL_PUSH"):
            app.state.signal_push_task = _spawn_bg(0, signal_push.schedule_loop())

        # QQ 群接入（NapCat/OneBot-11 webhook 入库）的后台收尾循环：含图消息
        # 下载原图（NT rkey 会过期，须尽快）+ RapidOCR 复原文字；LLM 二段整理
        # （去水印、复原对话、来源分类）。push 循环负责转发到飞书目标群。
        # 2026-09-24 六野会回归 QQ（旧群 1060879122 恢复）重建。
        # 默认开（QF_NO_QQ_GROUP=1 关）。
        if _bg_on("QQ_GROUP"):
            app.state.qq_ocr_task = _spawn_bg(0, qq_group.ocr_loop())
            app.state.qq_refine_task = _spawn_bg(0, qq_group.refine_loop())

        # 荐股预测每日自动结算（默认开，QF_NO_VERIFY_DAILY=1 关）：启动补一次 +
        # 每天 16:00 复算，路径扫描止盈/止损并定格，用户进验证页即最新。
        if _bg_on("VERIFY_DAILY"):
            from quantforge.api.routes import predictions as _predictions
            app.state.verify_daily_task = _spawn_bg(
                0, _predictions.daily_verify_scheduler())

        # 趋势预测每日自动结算：启动补一次 + 每天 16:30 复算到期窗口(晚于荐股 16:00
        # 避开并发),用户进「趋势预测·准确率」页即最新。默认开,QF_NO_TREND_VERIFY=1 关。
        if _bg_on("TREND_VERIFY"):
            app.state.trend_verify_task = _spawn_bg(
                0, trend.daily_trend_verify_scheduler())

        # 趋势预测每日定时生成:工作日 15:35(收盘后,错开 quant pipeline 15:30)自动
        # 构建+落库,不等用户访问触发。准确率页/历史回放数据稳定,用户访问命中缓存。
        # 默认开,QF_NO_TREND_FORECAST=1 关。
        if _bg_on("TREND_FORECAST"):
            app.state.trend_forecast_task = _spawn_bg(
                0, trend.daily_trend_forecast_scheduler())

        # 磁盘巡检（默认开，QF_NO_DISK_WATCH=1 关）：每 1h 查数据盘使用率，
        # >=85%/90% 告警并清 research_pdfs 漏网 PDF 残留。防「盘满→SQLite 全写
        # 失败→全站崩」重演（2026-09-08 事故根因，详见 disk_watch.py 模块注释）。
        if _bg_on("DISK_WATCH"):
            from quantforge.api import disk_watch
            app.state.disk_watch_task = _spawn_bg(0, disk_watch.run_forever())

        # 自选股/个股预警轮询：盘中每 60s 批量拉行情比对各用户的到价/涨跌幅规则，
        # 命中即写通知并推送已配置渠道。默认开（QF_NO_ALERT_POLL=1 关）；批量行情走
        # datasource(腾讯/iFinD，可过代理)，非交易时段自动空转跳过。
        if _bg_on("ALERT_POLL"):
            from quantforge.api.routes import alert as _alert
            app.state.alert_poll_task = _spawn_bg(0, _alert.alert_poll_loop(60))

        # 每日报告存档：晨报 8:00；复盘 0:00-22:00 每小时刷新（15:00/22:00 重生 AI 并落档），
        # 启动补当天缺失的。默认开（QF_NO_DAILY_REPORT=1 关）。
        if _bg_on("DAILY_REPORT"):
            from quantforge.api.routes import review as _review
            app.state.daily_report_task = _spawn_bg(
                120, _review.daily_snapshot_scheduler())

        # 超短量价盘前扫描：交易日 09:20–09:25 每 30s 滚动扫创业板/科创板的量价突破标的
        # （5日均量首次上穿60日均量+今日涨幅≥3%+近10日涨幅≤20%），结果落 AI 荐股 ultra 缓存。
        # 纯规则、不走 AI，开销小；默认开（QF_NO_ULTRA=1 关）。
        if _bg_on("ULTRA"):
            from quantforge.api.routes import ai_picks as _ai_picks
            app.state.ultra_scan_task = _spawn_bg(
                0, _ai_picks.ultra_scalp_scanner())

        # 补仓信号（全市场 A 股，AI 推荐 tab）：refresh_loop 只读本地 stock_kline +
        # stock_quote 快照全市场算信号写 KV 缓存（仅盘中 2min，午休/盘后/周末休眠到
        # 下一开盘，单轮 ~20s，不触网；盘后重算会锚回旧日期劣化晚间视图，故停）；
        # kline_warmer 覆盖不足时低速补灌全市场日 K（复用 market.prewarm_market_klines，
        # 达标后空转）。API 只读缓存毫秒级返回。默认开，QF_NO_ADD_SIGNAL=1 关。
        if _bg_on("ADD_SIGNAL"):
            from quantforge.api.routes import add_signal as _add_signal
            app.state.addsig_kline_task = _spawn_bg(
                60, _add_signal.kline_warmer())
            app.state.addsig_task = _spawn_bg(
                90, _add_signal.refresh_loop())

        # 季报分析定时生成：每日 10:00 重算「季报预增」(多源搜集预增线索+AI 逐个分析幅度/理由→推荐)
        # 与「净利润断层」(全市场净利同比>20% + 公告后首日高开≥3%收阳)，启动补跑当天缺失的。
        # 默认开，QF_NO_QUARTERLY=1 关。
        if _bg_on("QUARTERLY"):
            from quantforge.api.routes import quarterly as _quarterly
            app.state.quarterly_task = _spawn_bg(
                240, _quarterly.quarterly_scheduler())

        # 板块汇总预热：概念板块冷抓要逐个请求 ~373 个同花顺详情页(~30-75s)，缓存(20min)一过期
        # 就会让下一个用户撞整段冷抓。后台每 16min 重灌概念/行业汇总，使前台几乎永远命中缓存
        # (<0.1s)。默认开，QF_NO_SECTOR_WARM=1 关。
        if _bg_on("SECTOR_WARM"):
            from quantforge.api.routes import sector as _sector
            # 373 个板块详情页冷抓,重;压到 12min
            app.state.sector_warmer_task = _spawn_bg(
                720, _sector.sector_summary_warmer())

        # 申万一级行业分类预热：AI 荐股「动能买点」页行业筛选维度用申万口径(akshare 拉 31 个
        # 一级行业成分落库, 按周刷新)。push2/efinance 行业被代理劫持不可用故单独走 akshare。
        # 默认开, QF_NO_SW_INDUSTRY=1 关。
        if _bg_on("SW_INDUSTRY"):
            from quantforge.data.feed import sw_industry as _sw
            app.state.sw_industry_task = _spawn_bg(480, _sw.sw_industry_warmer())

        # 美股映射预热：每 30min 刷新板块 ETF 行情（GICS 大行业+主题）+ 预跑涨幅前
        # 3 板块与全部主题 ETF 的 A股映射 + 榜首 AI 传导解读，首访即热。默认开，
        # QF_NO_US_MAP_WARM=1 关。
        if _bg_on("US_MAP_WARM"):
            app.state.us_map_warmer_task = _spawn_bg(780, us_map.us_map_warmer())

        # 涨价逻辑每日归档：22:00 采集当日提价线索 + AI 归纳，落 price_surge:analysis:{date}，供
        # 「历史存档 / 时间脉络」每天有底。**默认改由 systemd timer(quantforge-price-surge.timer,
        # 每晚 22:00) 调 deploy/refresh_price_surge.sh → POST /api/price-surge/archive 同步归档**，
        # 避免进程内定时与 systemd 双触发、重复跑 AI 浪费 token。无 systemd 的环境(本地/单进程)可设
        # QF_PRICE_SURGE_DAILY=1 退回进程内 daily_archive_scheduler（仍按交易日/开盘前 1 日门控）。
        if os.getenv("QF_PRICE_SURGE_DAILY") == "1":
            app.state.price_surge_daily_task = _spawn_bg(
                300, price_surge.daily_archive_scheduler())

        # 每日量化决策流水线:收盘后(默认 15:30)自主跑「多源信号->融合排序->
        # 落库跟踪(自动结算测胜率)->日报」。复用 screener/momentum/trend/darkflow/
        # signal_hub/quarterly/price_surge 现有引擎,不重造轮子。启动补跑当天缺失的;
        # 跟踪预测落 predictions(pick_strategy="quant"),由 VERIFY_DAILY(16:00)统一结算。
        # 默认开,QF_NO_QUANT_PIPELINE=1 关;时刻/TopN/AI总评见 QF_QUANT_START_HOUR 等。
        if _bg_on("QUANT_PIPELINE"):
            from quantforge.quant import pipeline as _quant
            app.state.quant_pipeline_task = _spawn_bg(
                300, _quant.run_forever())

        # 实时决策 + 虚拟盘模拟:盘中每 60s 轮询快照价 -> 买卖信号 -> 模拟成交。
        # 默认开,QF_NO_QUANT_LIVE=1 关;资金/风险/轮询间隔见 QF_QUANT_PAPER_CAPITAL 等。
        if _bg_on("QUANT_LIVE"):
            from quantforge.quant import live as _quant_live
            app.state.quant_live_task = _spawn_bg(0, _quant_live.run_forever())

        # 舆情监测:每日 16:40 采散户/机构/自媒体三主体净情感快照(错开 trend 16:30)。
        # 默认开,QF_NO_SENTIMENT_MONITOR=1 关;AI 打分开关 QF_SENTIMENT_AI_SCORE。
        if _bg_on("SENTIMENT_MONITOR"):
            app.state.sentiment_monitor_task = _spawn_bg(
                0, sentiment_monitor.run_forever())

        # 连板聚焦每日归档: 工作日 15:10 拉涨停池落库+算晋级率(收盘后/quant
        # pipeline 15:30 前), 启动补当日缺失 + 历史不足 20 天回填近 60 自然日。
        # 默认开,QF_NO_LIANBAN=1 关。
        if _bg_on("LIANBAN"):
            app.state.lianban_archive_task = _spawn_bg(
                0, lianban.lianban_archive_scheduler())

        # 宽基ETF资金监测(国家队·块1):每日 23:10(上交所份额 23:00 更新后)+
        # 次日 08:30 双触发,拉沪深交易所官方 ETF 份额快照落库,差分算日频净流入。
        # SSE 水位为唯一日期锚(本地时钟慢 12.6h 也不受影响);空表自动回溯 60 日。
        # 默认开,QF_NO_ETF_SHARE=1 关。
        if _bg_on("ETF_SHARE"):
            from quantforge.analysis import etf_flow as _etf_flow
            app.state.etf_share_task = _spawn_bg(
                60, _etf_flow.run_forever())

        # AI物料/AI服务器价格追踪(默认开,QF_NO_AI_MATERIALS=1 关):交易日
        # 15:40 采算力链动量 / 18:40 采 DXI 存储现货指数 / 09:20 检查台厂月营收
        # (每月10日前披露);DXI 异动/营收超阈值事件推飞书汇总群(同 signal_push
        # 通道)。数据源口径详见 analysis/ai_materials 模块 docstring。
        if _bg_on("AI_MATERIALS"):
            from quantforge.analysis import ai_materials as _ai_materials
            app.state.ai_materials_task = _spawn_bg(
                180, _ai_materials.run_forever())

        # 大盘量能预聚合(仪表盘量能曲线,默认开,QF_NO_MKVOL_SCHED=1 关):盘中每半小时
        # +手动刷新记今日点;16:00 盘后写每日趋势正式快照;09:00/22:00/周末16:00 只刷新。
        # 看板读 market_vol_daily/intraday 表秒回,不再懒拉取(此前首看要等 ~15s)。
        if _bg_on("MKVOL"):
            from quantforge.api.routes.home import _mkvol_scheduler
            app.state.mkvol_sched_task = _spawn_bg(90, _mkvol_scheduler())

        # 端点预热器(默认开,QF_NO_ENDPOINT_WARMER=1 关):把首点慢的懒聚合端点
        # (market-overview 23s/oversold 12s/overheat 7s 等)定时 HTTP 自调预热,
        # 命中即续各端点自带缓存 → 页面任意时刻秒开。LLM 生成类不自动跑(成本)。
        if _bg_on("ENDPOINT_WARMER"):
            from quantforge.api.endpoint_warmer import run_forever as _ep_warmer
            app.state.ep_warmer_task = _spawn_bg(30, _ep_warmer())

        # 活跃日志裁剪：每天裁掉 90 天前的 activity_log，约束 DB 体积。
        async def _prune_activity_daily():
            from quantforge.data.storage import db_cache
            while True:
                try:
                    await asyncio.to_thread(db_cache.prune_activity, 90)
                except Exception:
                    pass
                await asyncio.sleep(86400)
        app.state.activity_prune_task = _spawn_bg(0, _prune_activity_daily())

    # ── Leader 心跳续约：leader 每 ~30s 刷新一次锁的 heartbeat，使锁不过期。
    # 若某次 refresh 返回 False(说明锁已被别的 worker 接管)，记一条日志即可——
    # 不强制重启已起任务，保持简单(进程仍在跑、任务继续，下次重启会重新选举)。
    async def _leader_heartbeat():
        from loguru import logger
        while True:
            await asyncio.sleep(30)
            try:
                ok = await asyncio.to_thread(db_cache.refresh_leader, "background", owner)
                if not ok:
                    logger.warning(f"[leader] 心跳失败：'background' 锁已被接管(owner={owner})")
            except Exception:
                pass

    # ── 非 leader 的接管轮询：每 ~60s 尝试抢锁；一旦原 leader 进程死掉、锁过期被本
    # worker 抢到，就启动那批后台任务并升级为 leader(_start_background_tasks 用
    # app.state.bg_started 守卫，绝不重复启动同一批任务)，随后转入心跳续约。
    async def _leader_takeover_poll():
        from loguru import logger
        while True:
            await asyncio.sleep(60)
            try:
                if await asyncio.to_thread(db_cache.try_acquire_leader, "background", owner):
                    logger.info(f"[leader] 接管 'background' 锁，启动后台任务(owner={owner})")
                    _start_background_tasks()
                    app.state.bg_heartbeat_task = asyncio.create_task(_leader_heartbeat())
                    break  # 已成为 leader，停止接管轮询
            except Exception:
                pass

    if is_leader:
        # 本 worker 抢到锁 → 作为 leader 启动后台任务 + 起心跳续约。
        _start_background_tasks()
        app.state.bg_heartbeat_task = asyncio.create_task(_leader_heartbeat())
        # 预热安卓 APK 下载缓存(仅 leader,避免多 worker 重复拉取 GitHub)
        app.state.apk_warm_task = asyncio.create_task(android.warm_if_needed())
    else:
        # 非 leader → 只起低频接管轮询，平时不跑任何重活。
        app.state.bg_takeover_task = asyncio.create_task(_leader_takeover_poll())

    yield

    # Shutdown: stop the snapshot refresher
    for attr in ("snapshot_task", "kline_warmer_task", "market_kline_warmer_task",
                 "detail_warmer_task", "report_warmer_task", "report_sync_task",
                 "blog_crawl_task", "fenchuan_crawl_task", "feishu_crawl_task",
                 "feishu_ocr_task", "push_task", "signal_push_task",
                 "research_daily_task", "verify_daily_task", "alert_poll_task",
                 "activity_prune_task", "daily_report_task", "ultra_scan_task",
                 "addsig_task", "addsig_kline_task",
                 "sector_warmer_task", "quarterly_task", "sw_industry_task",
                 "price_surge_daily_task", "research_queue_task",
                 "bg_heartbeat_task", "bg_takeover_task", "apk_warm_task",
                 "quant_pipeline_task", "quant_live_task", "disk_watch_task",
                 "lianban_archive_task"):
        task = getattr(app.state, attr, None)
        if task:
            task.cancel()

    # Shutdown: stop real-time stream and save paper state
    from quantforge.api.deps import get_portfolio_manager
    mgr = get_portfolio_manager()
    mgr.shutdown()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(
        title="QuantForge API",
        description="Quantitative trading system REST API",
        version="0.1.0",
        docs_url="/api/docs",
        redoc_url="/api/redoc",
        lifespan=lifespan,
    )

    # CORS — allow frontend dev server
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://localhost:3000", "*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 活跃埋点中间件：每个带 token 的 API 请求打一条点（user + 功能 + 时间），
    # 供管理后台出 DAU/功能热度/最近活跃/留存。匿名请求、静态资源、后台轮询类
    # 端点（自身 admin/活跃查询、心跳）一律跳过，避免污染或自我放大统计。
    @app.middleware("http")
    async def _activity_logger(request: Request, call_next):
        response = await call_next(request)
        try:
            _maybe_log_activity(request)
        except Exception:
            pass  # 埋点绝不能影响正常响应
        return response

    # Register routers
    app.include_router(auth.router, prefix="/api")
    app.include_router(investment.router, prefix="/api")
    app.include_router(ai_picks.router, prefix="/api")
    app.include_router(ai_replay.router, prefix="/api")
    app.include_router(system.router, prefix="/api")
    app.include_router(strategy.router, prefix="/api")
    app.include_router(backtest.router, prefix="/api")
    app.include_router(market.router, prefix="/api")
    app.include_router(strategy_editor.router, prefix="/api")
    app.include_router(screener.router, prefix="/api")
    app.include_router(sector.router, prefix="/api")
    app.include_router(news.router, prefix="/api")
    app.include_router(predictions.router, prefix="/api")
    app.include_router(notification.router, prefix="/api")
    app.include_router(yaml_strategy.router, prefix="/api")
    app.include_router(llm_stats.router, prefix="/api")
    app.include_router(stock_analysis.router, prefix="/api")
    app.include_router(stock_compare.router, prefix="/api")
    app.include_router(research.router, prefix="/api")
    app.include_router(capital_flow.router, prefix="/api")
    app.include_router(signal_hub.router, prefix="/api")
    app.include_router(watchlist.router, prefix="/api")
    app.include_router(alert.router, prefix="/api")
    app.include_router(stock_data.router, prefix="/api")
    app.include_router(blog.router, prefix="/api")
    app.include_router(fenchuan.router, prefix="/api")
    app.include_router(feishu.router, prefix="/api")
    app.include_router(push.router, prefix="/api")
    app.include_router(qq_group.router, prefix="/api")
    app.include_router(daily_summary.router, prefix="/api")
    app.include_router(chat.router, prefix="/api")
    app.include_router(home.router, prefix="/api")
    app.include_router(admin.router, prefix="/api")
    app.include_router(morning.router, prefix="/api")
    app.include_router(review.router, prefix="/api")
    app.include_router(price_surge.router, prefix="/api")
    app.include_router(quarterly.router, prefix="/api")
    app.include_router(quant_pipeline.router, prefix="/api")
    app.include_router(trend.router, prefix="/api")
    app.include_router(national_team.router, prefix="/api")
    app.include_router(sentiment_monitor.router, prefix="/api")
    app.include_router(android.router, prefix="/api")
    app.include_router(factor_research.router, prefix="/api")
    app.include_router(us_map.router, prefix="/api")
    app.include_router(sector_leaders.router, prefix="/api")
    app.include_router(add_signal.router, prefix="/api")
    app.include_router(signal_push.router, prefix="/api")
    app.include_router(lianban.router, prefix="/api")
    app.include_router(market_overview.router, prefix="/api")
    app.include_router(ai_materials.router, prefix="/api")
    app.include_router(oversold.router, prefix="/api")
    app.include_router(overheat.router, prefix="/api")

    # Serve built frontend — resolve relative to this file's location
    # app.py lives at: <project_root>/src/quantforge/api/app.py
    # web/dist lives at: <project_root>/web/dist  (3 levels up)
    _project_root = Path(__file__).parent.parent.parent.parent
    web_dist = _project_root / "web" / "dist"
    if web_dist.exists():
        # Serve static assets (JS/CSS/images)
        app.mount("/assets", StaticFiles(directory=str(web_dist / "assets")), name="assets")

        # SPA fallback: all non-API routes serve index.html for Vue Router
        from fastapi.responses import FileResponse

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa_fallback(full_path: str):
            index = web_dist / "index.html"
            return FileResponse(str(index))

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("quantforge.api.app:app", host="0.0.0.0", port=8000, reload=True)
