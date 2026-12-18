#!/usr/bin/env bash
#
# QuantForge deployment — robust CentOS 8/9 version.
# Fallback chain for Python 3.12: Remi repo -> direct RPM download -> source build.
#
set -euo pipefail

APP_NAME="quantforge"
INSTALL_DIR="/opt/quantforge"
SERVICE_USER="nginx"
BACKEND_PORT=8000
PY_TARGET="3.12"
LOG_PREFIX="[quantforge-deploy]"

info() { echo "$LOG_PREFIX -- $*" >&2; }
ok()   { echo "$LOG_PREFIX OK $*" >&2; }
warn() { echo "$LOG_PREFIX !! $*" >&2; }
die()  { echo "$LOG_PREFIX FAIL $*" >&2; exit 1; }

# -------- pick package manager --------
if command -v dnf >/dev/null 2>&1; then
    PKG=dnf
elif command -v yum >/dev/null 2>&1; then
    PKG=yum
else
    die "no dnf/yum found"
fi
info "package manager: $PKG"

# -------- 1. build toolchain (for Python source build fallback) --------
info "(1/8) installing build toolchain and base packages ..."
$PKG install -y --setopt=install_weak_deps=False \
    curl ca-certificates git wget tar gzip make gcc gcc-c++ \
    openssl-devel bzip2-devel libffi-devel zlib-devel xz-devel \
    readline-devel sqlite-devel ncurses-devel gdbm-devel \
    uuid-devel libuuid-devel tk-devel xz-libs \
    >/dev/null 2>&1 || warn "some build deps not installed"
$PKG install -y nginx >/dev/null 2>&1 || true
ok "build toolchain ready"

# -------- 2. install python 3.12 --------
info "(2/8) installing python $PY_TARGET ..."

install_python_from_remi() {
    info "  method A: remi repo"
    OS_VER=$(rpm -E %{rhel} 2>/dev/null)
    [ -z "$OS_VER" ] || [ "$OS_VER" = "%{rhel}" ] && OS_VER=8
    $PKG install -y https://rpms.remirepo.net/enterprise/remi-release-"$OS_VER".rpm >/dev/null 2>&1 || return 1
    $PKG makecache >/dev/null 2>&1 || true
    $PKG install -y --enablerepo=remi python3.12 python3.12-pip python3.12-devel >/dev/null 2>&1 || return 1
    command -v python3.12 >/dev/null 2>&1 && echo "python3.12" && return 0
    return 1
}

install_python_from_source() {
    info "  method B: build from source (takes ~5 minutes on 1 vCPU)"
    local VER="3.12.7"
    local URL="https://www.python.org/ftp/python/$VER/Python-$VER.tgz"
    local SRC="/tmp/Python-$VER"
    rm -rf "$SRC"
    mkdir -p "$SRC"
    info "    downloading $URL ..."
    curl -fsSL "$URL" -o /tmp/Python-"$VER".tgz || { warn "download failed"; return 1; }
    info "    extracting ..."
    tar -xzf /tmp/Python-"$VER".tgz -C /tmp
    cd "$SRC"
    info "    configuring (optimizations disabled to speed up) ..."
    ./configure --prefix=/usr/local --enable-shared --with-system-ffi --with-ensurepip=install --without-ensurepip=no >/tmp/py-configure.log 2>&1 \
        || ./configure --prefix=/usr/local --enable-shared --with-system-ffi >/tmp/py-configure.log 2>&1 \
        || { warn "configure failed"; tail -n 30 /tmp/py-configure.log; return 1; }
    info "    building with -j$(nproc) ..."
    make -j"$(nproc)" >/tmp/py-make.log 2>&1 || { warn "make failed"; tail -n 40 /tmp/py-make.log; return 1; }
    info "    installing ..."
    make altinstall >/tmp/py-install.log 2>&1 || { warn "make install failed"; tail -n 40 /tmp/py-install.log; return 1; }
    ldconfig
    # binary is /usr/local/bin/python3.12
    if [ -x /usr/local/bin/python3.12 ]; then
        echo "/usr/local/bin/python3.12"
        return 0
    fi
    return 1
}

PY_BIN=""
# try system-installed python3.12 first
if command -v python3.12 >/dev/null 2>&1; then
    PY_BIN=python3.12
fi
# otherwise try remi
if [ -z "$PY_BIN" ]; then
    result=$(install_python_from_remi) || true
    [ -n "$result" ] && PY_BIN="$result"
fi
# otherwise build from source
if [ -z "$PY_BIN" ]; then
    result=$(install_python_from_source) || true
    [ -n "$result" ] && PY_BIN="$result"
fi
# last resort: system python3 if >= 3.8
if [ -z "$PY_BIN" ]; then
    if command -v python3 >/dev/null 2>&1; then
        minor=$("$PY_BIN" -c 'import sys;print(sys.version_info.minor)' 2>/dev/null || echo 0)
        if [ "$minor" -ge 8 ]; then
            warn "falling back to system python3"
            PY_BIN=python3
        fi
    fi
fi

if [ -z "$PY_BIN" ]; then
    die "could not install python 3.12+ — see logs above"
fi
PY_VERSION=$("$PY_BIN" --version 2>&1)
ok "python ready: $PY_VERSION ($PY_BIN)"

# -------- 3. Node.js 20 --------
info "(3/8) installing Node.js 20 ..."
if ! command -v node >/dev/null 2>&1 || [ "$(node -v | tr -d 'v' | cut -d. -f1)" -lt 20 ]; then
    curl -fsSL https://rpm.nodesource.com/setup_20.x | bash - >/dev/null 2>&1 || true
    $PKG install -y nodejs >/dev/null 2>&1 || true
fi
ok "node: $(node -v 2>&1)  npm: $(npm -v 2>&1)"

# -------- 4. Nginx --------
info "(4/8) starting Nginx ..."
systemctl enable --now nginx >/dev/null 2>&1 || true
if [ -f /etc/nginx/conf.d/welcome.conf ]; then
    mv /etc/nginx/conf.d/welcome.conf /etc/nginx/conf.d/welcome.conf.disabled
fi
ok "nginx: $(nginx -v 2>&1)"

# -------- 5. firewall + SELinux --------
info "(5/8) firewall + selinux ..."
if command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld; then
    firewall-cmd --permanent --add-service=http  >/dev/null 2>&1 || true
    firewall-cmd --permanent --add-service=https >/dev/null 2>&1 || true
    firewall-cmd --reload >/dev/null 2>&1 || true
    ok "firewalld: http/https open"
fi
if command -v getenforce >/dev/null 2>&1 && [ "$(getenforce)" = "Enforcing" ]; then
    setsebool -P httpd_can_network_connect 1   >/dev/null 2>&1 || true
    setsebool -P httpd_can_network_relay   1   >/dev/null 2>&1 || true
    ok "selinux: httpd_can_network_connect=1"
fi

# -------- 6. prepare install dir --------
info "(6/8) preparing $INSTALL_DIR ..."
mkdir -p "$INSTALL_DIR/data" "$INSTALL_DIR/data/parquet" "$INSTALL_DIR/data/cache" "$INSTALL_DIR/logs"
chown -R "$SERVICE_USER":"$SERVICE_USER" "$INSTALL_DIR"
# selinux context for nginx-served static files
if command -v semanage >/dev/null 2>&1; then
    semanage fcontext -a -t httpd_sys_content_t "$INSTALL_DIR/web/dist(/.*)?" 2>/dev/null || true
    [ -d "$INSTALL_DIR/web/dist" ] && restorecon -R "$INSTALL_DIR/web/dist" 2>/dev/null || true
fi
ok "install dir ready"

# -------- 7. venv + python deps --------
info "(7/8) python virtualenv & dependencies ..."
VENV="$INSTALL_DIR/.venv"
rm -rf "$VENV"
"$PY_BIN" -m venv "$VENV" || "$PY_BIN" -m venv --without-pip "$VENV" || {
    # CentOS 8 python36 can lack venv module — try ensurepip / manual bootstrap
    "$PY_BIN" -m ensurepip --upgrade 2>/dev/null || true
    "$PY_BIN" -m pip install --user virtualenv 2>/dev/null || true
    "$PY_BIN" -m virtualenv "$VENV" 2>/dev/null || die "venv creation failed"
}
"$VENV/bin/pip" install --upgrade pip setuptools wheel >/tmp/pip-upgrade.log 2>&1 \
    || warn "pip upgrade failed (continuing)"
info "  installing quantforge[api] + uvicorn ..."
# 2026-11-11: fastapi 必须 pin —— >=0.15x 移除 Query() 的 **extra 透传，代码里的
# Query("今日", enum=[...]) 直接 TypeError 崩掉整个 app import（新 venv 实测）。
# 钉到与本地开发环境一致的组合。
"$VENV/bin/pip" install "uvicorn==0.54.0" "fastapi==0.135.2" "pydantic==2.12.5" "starlette==0.46.2"
"$VENV/bin/pip" install -e "$INSTALL_DIR[api]"
# idna 3.18 在部分镜像源下 uts46data 模块损坏，导致 EmailStr 校验崩溃 → 登录 500
"$VENV/bin/pip" install --force-reinstall idna >/dev/null 2>&1 || true
# rapidocr-onnxruntime deps pull in opencv-python (non-headless) whose cv2 needs
# libGL.so.1 (absent on headless servers), shadowing opencv-python-headless ->
# feishu image OCR breaks. Remove it and force-reinstall headless. Declaring only
# headless in pyproject is NOT enough (pitfall 3b, recurred 2026-08-26).
"$VENV/bin/pip" uninstall -y opencv-python >/dev/null 2>&1 || true
"$VENV/bin/pip" install --force-reinstall --no-deps opencv-python-headless \
    -i https://mirrors.cloud.tencent.com/pypi/simple/ >/dev/null 2>&1 \
    || warn "opencv-python-headless reinstall failed - feishu image OCR may break"
ok "python deps installed"

# 知识星球扫码授权（机构荐股）依赖 Playwright + chromium。公众号(纷传)走纯 HTTP 不需要。
# 关键坑：浏览器二进制必须装到【固定共享路径】，不能随执行用户的 HOME 走 —— 否则 root
# 部署时装进 /root/.cache，而服务以 nginx(HOME=/var/lib/nginx) 身份跑会找不到 chromium，
# 报 "Executable doesn't exist at .../.cache/ms-playwright/..."。故固定
# PLAYWRIGHT_BROWSERS_PATH 并 chown 给服务用户；service 里也设了同名环境变量。
PLAYWRIGHT_BROWSERS_PATH="/opt/ms-playwright"
info "  installing playwright chromium -> $PLAYWRIGHT_BROWSERS_PATH ..."
PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright PLAYWRIGHT_BROWSERS_PATH="$PLAYWRIGHT_BROWSERS_PATH" "$VENV/bin/playwright" install chromium 2>&1 | tail -n 10 \
    || warn "playwright chromium install failed — 机构荐股扫码将不可用（可手动: PLAYWRIGHT_BROWSERS_PATH=$PLAYWRIGHT_BROWSERS_PATH $VENV/bin/playwright install chromium）"
if [ "$(id -u)" = "0" ]; then
    "$VENV/bin/playwright" install-deps chromium >/dev/null 2>&1 \
        || warn "playwright install-deps failed — chromium 可能因缺系统库起不来"
    # 服务以 $SERVICE_USER 跑，浏览器目录必须归它可读可执行
    chown -R "$SERVICE_USER":"$SERVICE_USER" "$PLAYWRIGHT_BROWSERS_PATH" 2>/dev/null || true
    chmod -R a+rX "$PLAYWRIGHT_BROWSERS_PATH" 2>/dev/null || true
fi
ok "playwright + chromium installed at $PLAYWRIGHT_BROWSERS_PATH"

# 飞书群图片/视频文字提取(OCR)依赖 ffmpeg 抽视频关键帧。图片 OCR 不依赖它。
# 缺失时视频文字提取静默跳过,不影响图片识别与抓取主链路。
# CentOS 8 EOL: yum/rpmfusion 装的 ffmpeg 依赖 libSDL2(在已停用的 PowerTools),常装不上;
# 改用 imageio-ffmpeg 的 wheel 自带静态 ffmpeg 二进制(走国内 pip 源,快且无需系统依赖)。
FFBIN=/usr/local/bin/ffmpeg
if [ -x "$FFBIN" ]; then
    ok "ffmpeg already installed ($("$FFBIN" -version 2>/dev/null | head -n1))"
else
    info "  installing ffmpeg (static via imageio-ffmpeg wheel) for feishu video OCR ..."
    rm -rf /tmp/ffdl && mkdir -p /tmp/ffdl
    if "$VENV/bin/pip" download imageio-ffmpeg -d /tmp/ffdl --no-deps \
           -i https://mirrors.cloud.tencent.com/pypi/simple/ >/dev/null 2>&1 \
       && unzip -o /tmp/ffdl/imageio_ffmpeg-*.whl "imageio_ffmpeg/binaries/*" -d /tmp/ffdl >/dev/null 2>&1; then
        FFSRC=$(ls /tmp/ffdl/imageio_ffmpeg/binaries/ffmpeg-* 2>/dev/null | head -n1)
        if [ -n "$FFSRC" ]; then
            install -m 0755 "$FFSRC" "$FFBIN"
            ok "ffmpeg installed: $("$FFBIN" -version 2>/dev/null | head -n1)"
        else
            warn "ffmpeg binary not found in wheel - feishu video OCR unavailable (image OCR unaffected)"
        fi
    else
        warn "ffmpeg install failed (pip download) - feishu video OCR unavailable (image OCR unaffected)"
    fi
    rm -rf /tmp/ffdl
fi
# 服务进程 PATH 只含 $VENV/bin(见 quantforge.service 的 Environment=PATH=),/usr/local/bin 不在其中,
# shutil.which("ffmpeg") 找不到。建软链进 venv bin 让服务可见(无需 restart,shutil.which 实时查 PATH)。
if [ -x "$FFBIN" ] && [ ! -e "$VENV/bin/ffmpeg" ]; then
    ln -s "$FFBIN" "$VENV/bin/ffmpeg"
    ok "symlinked ffmpeg into $VENV/bin (service PATH only includes venv bin)"
fi

# efinance 在运行时会往自身包目录写 data/ 缓存；服务以 $SERVICE_USER 身份跑，
# 而包是 root(pip) 装的 → 否则会 [Errno 13] Permission denied，导致 overview/基本面 503。
EF_DIR=$("$VENV/bin/python" -c 'import os,efinance;print(os.path.dirname(efinance.__file__))' 2>/dev/null || true)
if [ -n "$EF_DIR" ] && [ -d "$EF_DIR" ]; then
    mkdir -p "$EF_DIR/data"
    chown -R "$SERVICE_USER":"$SERVICE_USER" "$EF_DIR/data" "$EF_DIR/config" 2>/dev/null || true
    chmod -R u+rwX "$EF_DIR/data" "$EF_DIR/config" 2>/dev/null || true
    ok "efinance cache dir writable by $SERVICE_USER"
fi

# Baidu BCC 内部 DNS(106.12.199.x) 对 push2.eastmoney.com 返回全球死节点
# 43.144.251.121(DNS 毒化,2026-09-14 定位;公共 DNS 答案才是好的,同 reportapi
# 劫持先例)。efinance/自研代码统一走 apex push2 域名,由 /etc/hosts 钉扎 +
# 守卫 cron 自动换 IP(mootdx BESTIP 自愈同套路)。注意:数字镜像域(1.push2 等)
# 曾短暂可用但 CDN 节点对镜像 SNI 拒连,勿使用。
mkdir -p /etc/quantforge-ops
cat > /etc/quantforge-ops/push2_hosts_guard.sh << 'GUARD_EOF'
#!/bin/bash
# push2.eastmoney.com /etc/hosts 钉扎守卫:探测当前钉扎 IP,死了就用
# 多个公共 DNS 的候选逐一验证,换上第一个通的。
HOST=push2.eastmoney.com
URL_PATH="/api/qt/ulist.np/get?fltt=2&secids=1.600519&fields=f12"
probe() { curl -s -m 5 -o /dev/null --resolve $HOST:443:$1 "https://$HOST$URL_PATH"; }
PIN=$(awk -v h="$HOST" '$2==h {print $1; exit}' /etc/hosts)
if [ -n "$PIN" ] && [ "$(probe $PIN)" = "200" ]; then exit 0; fi
for dns in 223.5.5.5 119.29.29.29 114.114.114.114; do
  for ip in $(nslookup $HOST $dns 2>/dev/null | awk '/^Address/ && !/(#|:)/ {print $NF}'); do
    [ "$ip" = "$PIN" ] && continue
    [ "$(probe $ip)" = "200" ] || continue
    sed -i "/[[:space:]]$HOST$/d" /etc/hosts
    echo "$ip $HOST # push2-hosts-guard $(date +%F_%T)" >> /etc/hosts
    logger -t push2-hosts-guard "pinned $HOST -> $ip (was ${PIN:-none}) via $dns"
    exit 0
  done
done
exit 0
GUARD_EOF
chmod +x /etc/quantforge-ops/push2_hosts_guard.sh
bash /etc/quantforge-ops/push2_hosts_guard.sh || true
( crontab -l 2>/dev/null | grep -v push2_hosts_guard; \
  echo "3,13,23,33,43,53 * * * * /etc/quantforge-ops/push2_hosts_guard.sh >/dev/null 2>&1" ) | crontab -
ok "push2 hosts guard installed (/etc/hosts pin + cron)"

# -------- 8. frontend --------
# 2026-09-17: 服务器禁 npm build —— 1.9G 内存 + node 在 quantforge cgroup 之外,
# npm build 叠加常驻负载直接整机冻结(09-11/09-17 两次,症状 ping通/sshd死/无HTTP,
# 唯一恢复=BCC 控制台硬重启)。前端一律本地 npm run build 后 rsync dist 过来。
info "(8/8) frontend: expecting prebuilt dist from rsync ..."
if [ -f "$INSTALL_DIR/web/dist/index.html" ]; then
    ok "frontend dist present ($(ls "$INSTALL_DIR/web/dist/assets" 2>/dev/null | wc -l) assets) - skip server build"
else
    warn "web/dist/index.html 缺失 —— 在本地 build 后 rsync,切勿在服务器跑 npm build"
fi

# -------- post: env file, systemd, nginx --------
info "post-install: .env + systemd + nginx ..."
ENV_FILE="$INSTALL_DIR/.env"
if [ ! -f "$ENV_FILE" ]; then
    cp "$INSTALL_DIR/.env.example" "$ENV_FILE"
fi
# 固定 JWT 密钥（代码读的是 QF_JWT_SECRET）。缺失或为空则生成一次并写死，
# 否则每次启动随机密钥 + 多 worker 各不相同 → token 频繁失效、一直让登录。
if ! grep -qE '^QF_JWT_SECRET=.+' "$ENV_FILE"; then
    SECRET=$("$VENV/bin/python" -c 'import secrets;print(secrets.token_hex(32))')
    # 删掉可能存在的空行 QF_JWT_SECRET=，再追加带值的
    sed -i '/^QF_JWT_SECRET=$/d' "$ENV_FILE"
    { echo ""; echo "QF_JWT_SECRET=$SECRET"; } >> "$ENV_FILE"
fi
chown "$SERVICE_USER":"$SERVICE_USER" "$ENV_FILE"
chmod 600 "$ENV_FILE"

# install systemd unit
UNIT_FILE="/etc/systemd/system/quantforge.service"
sed -e "s|User=www-data|User=$SERVICE_USER|" \
    -e "s|Group=www-data|Group=$SERVICE_USER|" \
    -e "s|/opt/quantforge|$INSTALL_DIR|g" \
    "$INSTALL_DIR/deploy/quantforge.service" > "$UNIT_FILE"
# cgroup 限额按机器内存自适应:单元文件里的 1350/1500 是 2G BCC 机定稿值,
# 3G+ 内存机器(腾讯轻量 4G)按 RAM 比例放大,2G 机器保持原值不动。
TOTAL_MB=$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo)
if [ "${TOTAL_MB:-0}" -ge 3000 ]; then
    HIGH_MB=$(( TOTAL_MB * 62 / 100 ))
    MAX_MB=$(( TOTAL_MB * 75 / 100 ))
    sed -i -e "s/^MemoryHigh=.*/MemoryHigh=${HIGH_MB}M/" \
           -e "s/^MemoryMax=.*/MemoryMax=${MAX_MB}M/" \
           -e "s/^MemorySwapMax=.*/MemorySwapMax=1024M/" "$UNIT_FILE"
    info "cgroup limits scaled to RAM(${TOTAL_MB}MB): High=${HIGH_MB}M Max=${MAX_MB}M SwapMax=1024M"
fi
systemctl daemon-reload
systemctl enable --now quantforge.service || systemctl restart quantforge.service
sleep 3
if systemctl is-active --quiet quantforge.service; then
    ok "quantforge.service is running"
else
    warn "service did not start — showing journal:"
    journalctl -u quantforge.service -n 40 --no-pager || true
fi

# nginx site
NGINX_CONF="/etc/nginx/conf.d/quantforge.conf"
sed -e "s|/opt/quantforge|$INSTALL_DIR|g" "$INSTALL_DIR/deploy/nginx.conf" > "$NGINX_CONF"
nginx -t >/dev/null 2>&1 && systemctl reload nginx || { warn "nginx config failed — showing:"; nginx -t; }
ok "nginx reloaded"

# -------- 抖动哨兵:swap 风暴保整机(2026-09-11 两次整机冻结后) --------
# 2G 机器跑 ~3G 足迹的 uvicorn,风暴时热页回迁会 swap 抖死整机。
# 每分钟检测换页速率,超阈值主动 restart quantforge 清空冷 swap 页;
# 另加每日 04:37 预防性重启,开盘前把泄漏涨上去的内存/swap 清零。
info "post-install: thrash guard (swap-storm watchdog + nightly flush) ..."
install -m 0755 "$INSTALL_DIR/deploy/qf-thrash-guard.sh" /usr/local/bin/qf-thrash-guard.sh
rm -f /usr/local/bin/qf-napcat-qr-sync.sh   # 旧脚本清理:QQ/napcat 链路 2026-11-12 已全量下线(容器/镜像/登录态已删,docker 已停用)
cat > /etc/cron.d/qf-thrash-guard <<'CRON'
* * * * * root /usr/local/bin/qf-thrash-guard.sh
37 4 * * * root systemctl restart quantforge
CRON
ok "thrash guard installed (swap-storm watchdog every minute + 04:37 nightly flush)"

# -------- ai-picks 收盘定时刷新 (systemd timer, 工作日 15:05) --------
info "post-install: ai-picks refresh timer (Mon-Fri 15:05) ..."
chmod +x "$INSTALL_DIR/deploy/refresh_ai_picks.sh"
AI_SERVICE="/etc/systemd/system/quantforge-ai-picks.service"
AI_TIMER="/etc/systemd/system/quantforge-ai-picks.timer"
sed -e "s|User=www-data|User=$SERVICE_USER|" \
    -e "s|Group=www-data|Group=$SERVICE_USER|" \
    -e "s|/opt/quantforge|$INSTALL_DIR|g" \
    "$INSTALL_DIR/deploy/quantforge-ai-picks.service" > "$AI_SERVICE"
cp "$INSTALL_DIR/deploy/quantforge-ai-picks.timer" "$AI_TIMER"
systemctl daemon-reload
systemctl enable --now quantforge-ai-picks.timer >/dev/null 2>&1 || true
ok "ai-picks timer enabled: $(systemctl list-timers quantforge-ai-picks.timer --no-pager 2>/dev/null | awk 'NR==2{print $1,$2,$3,$4,$5,$6,$7}' || echo 'installed')"

# -------- price-surge 每日归档 (systemd timer, 每晚 22:00) --------
info "post-install: price-surge archive timer (daily 22:00) ..."
chmod +x "$INSTALL_DIR/deploy/refresh_price_surge.sh"
PS_SERVICE="/etc/systemd/system/quantforge-price-surge.service"
PS_TIMER="/etc/systemd/system/quantforge-price-surge.timer"
sed -e "s|User=www-data|User=$SERVICE_USER|" \
    -e "s|Group=www-data|Group=$SERVICE_USER|" \
    -e "s|/opt/quantforge|$INSTALL_DIR|g" \
    "$INSTALL_DIR/deploy/quantforge-price-surge.service" > "$PS_SERVICE"
cp "$INSTALL_DIR/deploy/quantforge-price-surge.timer" "$PS_TIMER"
systemctl daemon-reload
systemctl enable --now quantforge-price-surge.timer >/dev/null 2>&1 || true
ok "price-surge timer enabled: $(systemctl list-timers quantforge-price-surge.timer --no-pager 2>/dev/null | awk 'NR==2{print $1,$2,$3,$4,$5,$6,$7}' || echo 'installed')"

# -------- summary --------
PUBLIC_IP=$(curl -s ifconfig.me 2>/dev/null || hostname -I | awk '{print $1}')
echo
echo "=================================================================="
echo " QuantForge deployment complete."
echo "=================================================================="
echo "  install dir   : $INSTALL_DIR"
echo "  python        : $PY_VERSION ($PY_BIN)"
echo "  backend       : http://127.0.0.1:$BACKEND_PORT  (systemd: quantforge.service)"
echo "  public url    : http://$PUBLIC_IP"
echo "  logs          : journalctl -u quantforge.service -f"
echo
echo "  verify: curl http://127.0.0.1:8000/api/system/health"
echo "          curl -o /dev/null -w '%{http_code}\\n' http://127.0.0.1/"
echo "=================================================================="
