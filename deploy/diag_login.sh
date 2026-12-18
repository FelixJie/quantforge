#!/usr/bin/env bash
# quantforge 登录失败一键诊断+修复(在服务器上执行)
# 用法: ssh -i ~/.ssh/lhj_tencent.pem root@62.234.61.169 'bash -s' < deploy/diag_login.sh
set -u

UNIT=quantforge
systemctl cat "$UNIT" >/dev/null 2>&1 || UNIT=$(systemctl list-unit-files --type=service --no-legend 2>/dev/null | awk '{print $1}' | grep -m1 '^quant')

echo "===== [1] 基础状态 ====="
date '+服务器时间: %F %T'
uptime
systemctl is-active "$UNIT" || true
systemctl show "$UNIT" -p MainPID,ActiveState,SubState,ExecMainStartTimestamp,NRestarts 2>/dev/null
echo "-- 端口监听:"
ss -ltn 2>/dev/null | awk '{print $4}' | grep -E ':(80|8000|6099)$' || echo "!! 无 80/8000/6099 监听"
echo "-- 内存:"
free -m | head -3
echo "-- 磁盘:"
df -h / | tail -1
echo "-- 用户库/JWT密钥:"
ls -la /opt/quantforge/data/users.json /opt/quantforge/data/.jwt_secret 2>&1

echo
echo "===== [2] 近 2 日错误日志(末 30 行) ====="
journalctl -u "$UNIT" --no-pager --since '2 days ago' -p warning 2>/dev/null | tail -30
journalctl -u "$UNIT" --no-pager -n 15 2>/dev/null | tail -15

echo
echo "===== [3] 修复动作 ====="
DISK=$(df --output=pcent / 2>/dev/null | tail -1 | tr -dc '0-9')
if [ "${DISK:-0}" -ge 95 ]; then
  echo "-- 磁盘 ${DISK}%: 清理 journal..."
  journalctl --vacuum-size=200M >/dev/null 2>&1 && echo "已清至 200M"
fi

if ! systemctl is-active --quiet nginx; then
  echo "-- nginx 未运行, 启动..."
  systemctl start nginx && echo "nginx 已启动"
fi

TOKEN_OK() { curl -s -o /dev/null -w '%{http_code}' --max-time 10 \
  -X POST http://127.0.0.1:8000/api/auth/token \
  -H 'Content-Type: application/x-www-form-urlencoded' -d 'username=__probe__&password=__probe__'; }

if ! systemctl is-active --quiet "$UNIT"; then
  echo "-- ${UNIT} 未运行, 启动..."
  systemctl start "$UNIT" && echo "已启动"
  sleep 8
elif ! ss -ltn 2>/dev/null | awk '{print $4}' | grep -q ':8000$'; then
  echo "-- 服务 active 但 8000 未监听, 重启..."
  systemctl restart "$UNIT" && echo "已重启"
  sleep 8
else
  CODE=$(TOKEN_OK)
  case "$CODE" in
    401|400|200) echo "-- 后端登录接口健康(探测返回 $CODE), 无需重启" ;;
    *) echo "-- 登录接口探测异常(返回 ${CODE:-无响应}), 重启以防假死..."
       systemctl restart "$UNIT" && echo "已重启"; sleep 8 ;;
  esac
fi

echo
echo "===== [4] 修复后自检 ====="
echo "-- 服务: $(systemctl is-active "$UNIT")"
sleep 3
CODE=$(TOKEN_OK)
case "$CODE" in
  401) echo "-- 8000 直连登录接口: HTTP 401 (健康, 错误凭据被正常拒绝)" ;;
  *)   echo "-- 8000 直连登录接口: HTTP ${CODE:-无响应} (异常!)" ;;
esac
CODE80=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 \
  -X POST http://127.0.0.1/api/auth/token \
  -H 'Content-Type: application/x-www-form-urlencoded' -d 'username=__probe__&password=__probe__')
echo "-- 经 nginx(80) 登录接口: HTTP ${CODE80:-无响应} (期望 401)"
CODEH=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 http://127.0.0.1/)
echo "-- 经 nginx(80) 首页: HTTP ${CODEH:-无响应}"

echo
echo "===== [5] 若仍异常, 追加日志末 40 行 ====="
if [ "${CODE80:-}" != "401" ]; then
  journalctl -u "$UNIT" --no-pager -n 40 | tail -40
  echo "!! 登录接口仍未恢复, 请把全部输出发回"
else
  echo "(已恢复)"
fi
