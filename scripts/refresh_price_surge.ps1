# 涨价逻辑归档 —— Windows 计划任务调用，亦可手动跑一次：
#   powershell -ExecutionPolicy Bypass -File scripts\refresh_price_surge.ps1
#
# 同步触发后端 POST /api/price-surge/archive：采集当日提价线索 → AI 归纳 → 落当日存档
# (price_surge:analysis:{today})。后端地址固定 127.0.0.1:8000。
# 与 refresh_ai_picks.ps1 对称；不同处：涨价归档每晚固定跑(不限交易日)，AI 耗时较长故超时 300s。

$ErrorActionPreference = 'Stop'
$base = 'http://127.0.0.1:8000'
$logDir = Join-Path $PSScriptRoot '..\data\logs'
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Force $logDir | Out-Null }
$log = Join-Path $logDir 'price_surge_cron.log'

function Write-Log($msg) {
    $line = "{0}  {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg
    Add-Content -Path $log -Value $line -Encoding utf8
}

# 1) 健康探活：后端没起就记一笔退出，不报错
try {
    Invoke-RestMethod -Uri "$base/api/system/health" -TimeoutSec 10 | Out-Null
} catch {
    Write-Log "SKIP backend down: $($_.Exception.Message)"
    return
}

# 2) 同步归档当日涨价分析（AI 归纳可能耗时 1-4 分钟，给足超时）
try {
    $r = Invoke-RestMethod -Method Post -Uri "$base/api/price-surge/archive" -TimeoutSec 300
    Write-Log "archive -> status=$($r.status) themes=$($r.theme_count) date=$($r.date)"
} catch {
    Write-Log "ERROR archive failed: $($_.Exception.Message)"
}
