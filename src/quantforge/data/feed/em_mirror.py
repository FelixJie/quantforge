"""东财 push2 域名统一出口。

线上 BCC 的真实根因(2026-09-14 定位)：Baidu 内部 DNS(106.12.199.x)对
push2.eastmoney.com 返回全球死节点 43.144.251.121（DNS 毒化，同 reportapi
劫持先例），公共 DNS(223.5.5.5 等)的答案才是好的。处置：
  - 服务器 /etc/hosts 钉 push2.eastmoney.com → 公共 DNS 好答案
  - root cron /etc/quantforge-ops/push2_hosts_guard.sh 每 10 分钟探测，
    钉扎 IP 死了自动换（mootdx BESTIP 自愈同套路）
  - 本文件提供集中常量，紧急时可 QF_EM_PUSH2_HOST 环境变量切换域名
注意：数字镜像域(1.push2 等)曾短暂可用但 CDN 节点对镜像 SNI 拒连，勿默认使用。
"""

import os

EM_PUSH2_HOST = os.getenv("QF_EM_PUSH2_HOST", "push2.eastmoney.com")
