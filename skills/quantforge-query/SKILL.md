---
name: quantforge-query
description: 查询 quantforge 个人量化平台的 A 股数据：实时行情、K线/分时、大盘仪表盘（六维评分+AI简报）、AI荐股、信号 hub（热股/北向/连板天梯/行业排名/概念/解禁）、资金流（主力/融资融券/大宗/120日资金）、预测记录与胜率、每日复盘聚合、自选股。当用户问行情、个股数据、大盘走势、荐股、买卖信号、资金面、复盘、历史胜率时使用。
---

# quantforge 数据查询

通过 quantforge 平台的 HTTP API 查询 A 股数据。脚本位于本技能 `scripts/qf.py`，仅依赖 Python 标准库。

## 配置

环境变量（可写入 `~/.hermes/.env`）：
- `QF_BASE_URL` — 平台地址，默认 `http://62.234.61.169`（生产）
- `QF_USERNAME` / `QF_PASSWORD` — 仅查**自选股**需要；行情/信号/复盘全部免登录

## 用法

```bash
python3 scripts/qf.py <命令> [参数] [--full]
```

输出为 JSON。超过 2 万字符自动截断（保护上下文），需要全量加 `--full`。

## 命令目录

### 大盘与市场
- `overview` — 大盘仪表盘：六维评分、指数、市场情绪（回答"今天大盘怎么样"）
- `overview-brief` — 大盘 AI 简报（自然语言点评）
- `indices` — 指数行情；`breadth` 涨跌家数；`movers` 涨跌榜；`limit-pool` 涨跌停池；`turnover` 成交；`hsgt` 沪深港通资金
- `all-stocks` — 全市场股票列表（很大，慎用 --full）
- `search <关键词>` — 按名称/代码搜股票

### 个股
- `quote 600519 [000858...]` — 实时行情（丰富指标，支持多股）
- `kline 600519 day 120` — K线；period 可选 day/week/month/m5/m15/m30/m60，count 默认 120
- `minute 600519` — 当日分时

### AI 荐股与信号
- `picks [strategy]` — 今日最新时段荐股（一天两次：午盘/收盘后）；strategy 省略用默认
- `picks-status` / `picks-history` / `picks-date 2026-11-21` — 状态/历史/指定日期
- `signals-hot` — 热股；`northbound` — 北向资金
- `dragon-board 600519`（或 `dragon-board all`）— 连板天梯/晋级情况
- `industry-rank` — 行业排名；`concepts <code>` 概念；`unlock <code>` 解禁

### 资金面
- `capital <code>` — 资金四维汇总（主力/融资融券/大宗交易/解禁）
- `capital-main 600519` — 主力明细；`capital-margin <code>` 融资；`capital-funds120 <code>` 120日资金

### 预测与复盘
- `predictions` — 预测记录；`winrate` — 近期胜率；`strategy-winrate` — 分策略胜率
- `review [2026-11-21]` — 每日复盘聚合（省略=今日，收盘视角）；`review-history` — 历史列表

### 用户数据（需登录）
- `watchlist` — 自选股列表

### 通用
- `get /api/<路径> [k=v ...]` — 调任意未列出的 GET 接口（带 `--auth` 附登录态）
- `login` — 手动登录缓存 token（~/.hermes/.qf_token.json，7 天有效自动续）

## 使用提示

- 回答"大盘/今天行情"类问题：先 `overview`（+`overview-brief` 要点评），再按需 `indices`/`breadth`
- 个股分析：`quote` 看现价 → `capital` 看资金 → `kline` 看趋势 → `concepts`/`dragon-board` 看题材
- 复盘问题用 `review`，历史某日用 `review <日期>`
- 代码格式：6 位数字（600519/000858/300750），无需交易所前缀
- 交易时段外查询 quote 返回最近收盘数据属正常
