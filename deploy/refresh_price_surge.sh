#!/usr/bin/env bash
#
# 涨价逻辑定时归档 —— 由 systemd timer 每晚 22:00 调用，亦可手动跑一次：
#   ./deploy/refresh_price_surge.sh
#
# 同步触发后端 POST /api/price-surge/archive：采集当日提价线索 → AI 归纳 → 落
# price_surge:analysis:{today}(db_cache, 保留 366 天, 供「历史存档 / 时间脉络」回看)。
# 后端地址固定 127.0.0.1:8000(与 quantforge.service 的 uvicorn 监听一致)。
#
# 每晚固定跑(含周末/节假日)——非交易日也有线索沉淀, 归档无害; AI 归纳可能耗时 1-4 分钟,
# 故 curl 给足 300s 超时。若想仅交易日跑, 可在此处加 `date +%u` 周末判断(参考 refresh_ai_picks.sh)。
#
# Linux 版(CentOS + systemd); Windows 计划任务用 scripts/refresh_price_surge.ps1。

BASE="http://127.0.0.1:8000"
LOG_DIR="$(cd "$(dirname "$0")/.." && pwd)/logs"
mkdir -p "$LOG_DIR" 2>/dev/null || true
LOG="$LOG_DIR/price_surge_cron.log"

log() { printf '%s  %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" | tee -a "$LOG"; }

# 1) 健康探活：后端没起就记一笔退出，不报错（timer 不应因后端未起而刷屏失败）
if ! curl -fsS --max-time 10 "$BASE/api/system/health" >/dev/null 2>&1; then
  log "SKIP backend down"
  exit 0
fi

# 2) 同步归档当日涨价分析（status=ok 即已写入 price_surge:analysis:{today}）
if resp=$(curl -fsS --max-time 300 -X POST "$BASE/api/price-surge/archive" 2>&1); then
  log "archive -> $resp"
else
  log "ERROR archive failed: $resp"
fi
