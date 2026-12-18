#!/bin/bash
# 抖动哨兵 v2(2026-09-11 两次整机冻结后落地,装在 /usr/local/bin + cron.d)
# 该内核 4.18 el8 无 PSI(/proc/pressure 不存在),改用 /proc/vmstat 换页速率检测。
# 背景:机器 2G 内存跑 ~3G 足迹的 uvicorn(RSS 1.3G + 冷页 1.7G 躺 swap),
# 风暴触发热页回迁 -> swap 抖死整机(SSH 进不去,只能控制台硬重启,停机 1h+)。
# 策略:swap 剩 <200M 且 5s 内换页 >1500 页/s(正常基线 ~25/s)时,
# 主动 restart quantforge —— 冷 swap 页随之清零,用 ~1 分钟服务重启换整机活着。
# systemd Restart=always 会自动拉起;5 分钟冷却防连环误杀。
STAMP=/run/qf-thrash-guard.stamp
[ -f "$STAMP" ] && [ $(( $(date +%s) - $(stat -c %Y "$STAMP") )) -lt 300 ] && exit 0

swap_free=$(awk "/SwapFree/ {print \$2}" /proc/meminfo)
[ "$swap_free" -ge 204800 ] && exit 0

p1=$(awk "/^pswpin /{print \$2}" /proc/vmstat); q1=$(awk "/^pswpout /{print \$2}" /proc/vmstat)
sleep 5
p2=$(awk "/^pswpin /{print \$2}" /proc/vmstat); q2=$(awk "/^pswpout /{print \$2}" /proc/vmstat)
rate=$(( (p2 - p1 + q2 - q1) / 5 ))

if [ "$rate" -gt 1500 ]; then
    touch "$STAMP"
    logger -t qf-thrash-guard "swap paging ${rate} pages/s swapfree=${swap_free}kB -> restart quantforge"
    systemctl restart quantforge
fi
