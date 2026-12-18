#!/usr/bin/env bash
#
# AI 荐股定时刷新 —— 由 systemd timer 在工作日 15:05（A 股收盘后 5 分钟）调用。
# 仅负责强制刷新 momentum 策略；后端按当前时间自动判定时段（midday / close）。
# 后端地址固定 127.0.0.1:8000（与 quantforge.service 的 uvicorn 监听一致）。
# 周末不跑（非交易日）。节假日暂不剔除（与 refresh_ai_picks.ps1 同口径）——
# 节假日跑也是无害空刷：后端无新行情数据，refresh 仅复算/补缺。
#
# Linux 版（CentOS + systemd）；Windows 计划任务用同目录 refresh_ai_picks.ps1。

BASE="http://127.0.0.1:8000"
LOG_DIR="$(cd "$(dirname "$0")/.." && pwd)/logs"
mkdir -p "$LOG_DIR" 2>/dev/null || true
LOG="$LOG_DIR/ai_picks_cron.log"

log() { printf '%s  %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" | tee -a "$LOG"; }

# 周末不跑（date +%u：6=周六 7=周日）
DOW=$(date +%u)
if [ "$DOW" = "6" ] || [ "$DOW" = "7" ]; then
  log "SKIP weekend"
  exit 0
fi

# 1) 健康探活：后端没起就记一笔退出，不报错（timer 不应因后端未起而刷屏失败）
if ! curl -fsS --max-time 10 "$BASE/api/system/health" >/dev/null 2>&1; then
  log "SKIP backend down"
  exit 0
fi

# 2) 强制刷新动能买点 momentum（pring 策略已下线，仅 momentum）
for strategy in momentum; do
  if resp=$(curl -fsS --max-time 30 -X POST \
      "$BASE/api/ai-picks/refresh?force=true&strategy=$strategy" 2>&1); then
    log "refresh[$strategy] -> $resp"
  else
    log "ERROR refresh[$strategy] failed: $resp"
  fi
done
