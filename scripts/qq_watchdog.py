#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""QQ 掉线看门狗(/etc/cron.d/qq-watchdog 每 2 分钟):三信号探测+自动重启推码+读风暴哨兵。

cron 位置教训(2026-09-30):本脚本 cron 条目曾放 root crontab,被整体覆盖丢失,
停摆 8 天无人知(期间 10-08 QQ 掉线裸奔)。故固定在 /etc/cron.d/ 独立文件,
deploy/运维脚本操作 root crontab 时不会波及。排查「看门狗没跑」先查该文件。

读风暴哨兵(2026-10-08 事故:NTQQ 进程树单 pid 350GB/5s 读爆整机 load17)
=========================================================================
RSS 哨兵(500m 硬顶)和 swap 抖动哨兵(qf-thrash-guard)都抓不住这种形态:
内存不涨、swap 不动,纯 IO/CPU 抽风。每轮巡检开头先查:
1. docker stats BlockIO 累积读速率 > 200MB/s(基线 ~1.5MB/s,事故 70GB/s)→ 风暴
2. napcat CPU > 300% 且整机 load1 > 8,连续 2 轮 → 风暴(覆盖 page-cache 读,
   缓存命中不走块设备层,BlockIO 看不见,只能靠 CPU+load 识别)
判风暴 → 保护性 docker restart(冷却 10 分钟)→ 走掉线告警链推码/自愈。
注意:抖动时 docker CLI 超时≠失败(daemon 后台会完成),超时本轮跳过即可。

探测信号(2026-09-30 实测教训:get_login_info 会「假在线」,单靠它必漏报)
====================================================================
1. api:get_login_info 失败 → 离线(覆盖 restart 后未登录)
2. 日志:近 90 分钟有「账号状态变更为离线」+ DB 断流 > 90 分钟 → 离线
   (风控静默失效早期 NapCat 反复打离线日志)
3. DB 断流(终极判据):账号自报在线但群消息断流——
   - 断流 > 3 小时:推「疑似断流」提醒(不重启,防群安静误伤在线会话)
   - 断流 > 48 小时 + 过恢复宽限:按掉线处理(重启+推码)
     (阈值 12h→48h 的教训见 STALE_FORCE_SECS 注释:10-08 误杀过健康会话)
   (登录成功**不打**「在线」日志,所以恢复判定靠 api + 新消息流入)

恢复流程
========
判真掉线(连续 FAIL_THRESHOLD 次,防抖)→ ``docker restart napcat``
(NTQQ 掉线后不会自动恢复,restart 才弹新登录码,即原人工恢复姿势的自动化)
→ 取容器内二维码 → 飞书单聊私发刘华杰(手机 QQ 扫一扫→相册选码→确认登录)
→ 掉线持续期间每 30 分钟重推新码;恢复在线推「已恢复」。

告警只走私聊:hj(果爸程序员,push:send_app 指定的发送应用)单聊私发刘华杰
(带码+WebUI 入口)。不推群(2026-10-14 用户要求,原首富群兜底已撤)。

用法
====
    qq_watchdog.py           正常巡检(cron)
    qq_watchdog.py --test    只推一条测试告警验证通道,不动状态、不重启容器
"""
from __future__ import annotations

import datetime as dt
import fcntl
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, "/opt/quantforge/src")
from quantforge.data.feed import feishu as fs  # noqa: E402

STATE_PATH = Path("/opt/quantforge/data/qq_watchdog.json")
QR_TMP = Path("/tmp/qq_watchdog_qr.png")
WEBUI_CFG = Path("/opt/napcat/config/webui.json")
NAPCAT_API = "http://127.0.0.1:3000"
DB_PATH = "/opt/quantforge/data/cache.db"

# 告警通道(仅私聊,2026-10-14 起不再推群):
# hj 应用(「果爸程序员」,即 push:send_app 指定的发送应用)单聊私发刘华杰
# —— hj 维度 open_id(其本人给 hj 授权过 UAT=hj 对其有可用性,2026-09-29 实测可发)
# 私聊失败则抛异常由调用方记日志,last_alert_ts 不置位 → 下轮 cron 自动重试
# (原首富群纯文字兜底已按用户要求撤除,二维码是登录凭证本就只进私聊)
LIU_OPEN_ID = "ou_37f3b5cc9cacbe2c4b2332e203ba351b"  # 刘华杰,hj 应用维度

FAIL_THRESHOLD = 3          # 连续失败 N 次判掉线(*/2 cron ≈ 6 分钟,防抖)
RESTART_WAIT_SECS = 50      # restart 后等 NapCat 起来生成二维码
REALERT_SECS = 1800         # 掉线持续期间重推间隔(30 分钟,登录码会过期换新)
LOG_OFFLINE_WINDOW = "90m"  # NapCat 离线日志观察窗
LOG_OFFLINE_DB_SECS = 90 * 60   # 日志有离线时,DB 断流超过该时长才判离线
STALE_REMIND_SECS = 3 * 3600    # 断流 > 3h:疑似断流提醒(不重启)
STALE_REALERT_SECS = 4 * 3600   # 疑似断流提醒重发间隔
STALE_FORCE_SECS = 48 * 3600    # 断流 > 48h:按掉线处理(重启+推码)
# 48h 的教训(2026-10-08):原 12h 阈值在「全部 41 个群合法安静 9 天」时误杀——
# 恢复通知发出同轮就把刚扫码救回的健康会话又 restart 踢掉(重启必掉线须重扫,
# 误杀代价=一次人工扫码)。静默踢号有 3h 起的疑似提醒兜底,48h 强制线只兜
# 「提醒全被忽略」的底。恢复后 2h 内不强制(给消息流入留时间)。
STALE_FORCE_GRACE = 2 * 3600

# 读风暴哨兵阈值(2026-10-08 事故标定:基线读 ~1.5MB/s,事故 70GB/s,CPU 打满 load17)
STORM_IO_BPS = 200 * 1024 * 1024   # BlockIO 读速率阈值(余量:事故 350 倍/基线 1%)
STORM_CPU_PCT = 300.0              # napcat 容器 CPU%(多核合计)阈值
STORM_LOAD1 = 8.0                  # 整机 load1 阈值(须与 CPU 同时超,防误伤)
STORM_CPU_HITS = 2                 # CPU+load 连续 N 轮超限才判风暴(*/2 cron ≈ 4 分钟)
STORM_COOLDOWN = 600               # 风暴重启冷却(防连环 restart)
LOCK_PATH = Path("/tmp/qq_watchdog.lock")


def log(msg: str) -> None:
    print(f"{dt.datetime.now():%m-%d %H:%M:%S} {msg}", flush=True)


def cfg(key: str) -> str:
    db = sqlite3.connect(DB_PATH)
    row = db.execute("SELECT value FROM app_config WHERE key=?", (key,)).fetchone()
    db.close()
    return row[0] if row else ""


def _last_qq_msg_ts() -> float:
    """DB 里最后一条 QQ 群消息的 unix 秒(webhook 上报即入库,断流即停更)。"""
    try:
        db = sqlite3.connect(DB_PATH)
        row = db.execute("SELECT MAX(ts) FROM qq_group_messages").fetchone()
        db.close()
        return float(row[0] or 0)
    except Exception:
        return 0.0


def probe_state() -> dict:
    """三信号探测:api / NapCat 离线日志 / DB 消息流。

    静默失效态(get_login_info 假在线,2026-09-30 实测)只能靠
    近期离线日志或 DB 断流识别;api 失败覆盖 restart 后未登录。
    """
    try:
        r = requests.post(f"{NAPCAT_API}/get_login_info",
                          headers={"Authorization": "Bearer " + cfg("qq:webhook_secret")},
                          json={}, timeout=4)
        d = r.json()
        api_ok = d.get("retcode") == 0 and bool((d.get("data") or {}).get("user_id"))
    except Exception:
        api_ok = False
    log_offline = False
    try:
        r = subprocess.run(["docker", "logs", "napcat", "--since", LOG_OFFLINE_WINDOW],
                           capture_output=True, timeout=15)
        tail = (r.stdout + b"\n" + r.stderr).decode(errors="replace")
        log_offline = any("账号状态变更为离线" in ln for ln in tail.splitlines())
    except Exception:
        pass
    return {"api_ok": api_ok, "log_offline": log_offline,
            "last_msg_ts": _last_qq_msg_ts()}


def load_state() -> dict:
    try:
        st = json.loads(STATE_PATH.read_text())
    except Exception:
        st = {}
    st.setdefault("last_ok_ts", 0.0)
    st.setdefault("fail_count", 0)
    st.setdefault("restarted", False)
    st.setdefault("offline_since", 0.0)
    st.setdefault("last_alert_ts", 0.0)
    st.setdefault("last_stale_alert_ts", 0.0)
    return st


def save_state(st: dict) -> None:
    STATE_PATH.write_text(json.dumps(st, ensure_ascii=False))


def acquire_lock() -> int:
    """防重入:restart 路径 sleep 50s 可能跨过 cron 周期;fd 随进程退出自动释放。"""
    fd = os.open(str(LOCK_PATH), os.O_CREAT | os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log("上一轮仍在运行,本轮退出")
        sys.exit(0)
    return fd


def _to_bytes(s: str) -> float:
    """docker stats 体积串(38.4GB / 1.02MB / 123kB / 456B)→ 字节数。"""
    num, unit = "", ""
    for ch in s.strip():
        if ch.isdigit() or ch == ".":
            num += ch
        elif ch.isalpha():
            unit += ch
    units = {"B": 1, "KB": 1024, "KIB": 1024, "MB": 1024 ** 2, "MIB": 1024 ** 2,
             "GB": 1024 ** 3, "GIB": 1024 ** 3, "TB": 1024 ** 4, "TIB": 1024 ** 4}
    try:
        return float(num) * units.get(unit.upper(), 1)
    except ValueError:
        return 0.0


def storm_check(st: dict) -> bool:
    """读风暴哨兵(每轮最先跑,保整机优先于保 QQ)。返回 True=本轮已处理完。

    双信号:BlockIO 读速率(真实磁盘风暴,单轮即判);CPU+load 连击
    (page-cache 读风暴不走块设备层,只能靠 CPU+load,防抖两轮)。
    判风暴 → 冷却外则保护性 restart 并接入掉线告警链(session 有效会
    quick login 自愈,在线分支推「已恢复」;失效则推码等人扫)。
    """
    now = time.time()
    try:
        r = subprocess.run(["docker", "stats", "napcat", "--no-stream", "--format",
                            "{{.CPUPerc}} {{.BlockIO}}"],
                           capture_output=True, timeout=15)
        out = r.stdout.decode().strip()
        cpu_s, bio = out.split(" ", 1)          # "0.41%" | "38.4GB / 1.02MB"
        read_s = bio.split("/")[0].strip()
        cpu = float(cpu_s.rstrip("%"))
        read_b = _to_bytes(read_s)
    except Exception:
        return False                            # docker CLI 抖动超时≠失败,跳过本轮
    try:
        load1 = os.getloadavg()[0]
    except OSError:
        load1 = 0.0

    prev = st.get("bio") or {}
    st["bio"] = {"ts": now, "read": read_b}
    storm = ""
    if prev and now > prev.get("ts", 0) and read_b >= prev.get("read", 0):
        rate = (read_b - prev["read"]) / (now - prev["ts"])
        if rate > STORM_IO_BPS:
            storm = f"块设备读 {rate / 1024 ** 2:.0f}MB/s"
    hits = st.get("cpu_hits", 0) + 1 if (cpu > STORM_CPU_PCT and load1 > STORM_LOAD1) else 0
    st["cpu_hits"] = hits
    if not storm and hits >= STORM_CPU_HITS:
        storm = f"CPU {cpu:.0f}% + load1 {load1:.1f} 连续 {hits} 轮"
    if not storm:
        return False

    if now - st.get("storm_restart_ts", 0) < STORM_COOLDOWN:
        log(f"风暴仍在({storm})但处于重启冷却,本轮跳过")
        return True
    st["storm_restart_ts"] = now
    log(f"检测到读风暴({storm}),保护性重启 napcat 保整机")
    # 复用掉线恢复流:restarted=False 让 handle_offline 执行 restart+推码
    st["fail_count"] = FAIL_THRESHOLD
    st["offline_since"] = now
    st["restarted"] = False
    st["alert_reason"] = "storm"
    handle_offline(st)
    save_state(st)
    return True


def webui_url(with_token: bool) -> str:
    """WebUI 入口。token 只随私聊消息携带(防扩散),现仅私聊在用。"""
    url = "http://106.12.146.52/webui"
    if with_token:
        try:
            tok = json.loads(WEBUI_CFG.read_text()).get("token")
            if tok:
                url += f"?token={tok}"
        except Exception:
            pass
    return url


def grab_qr() -> bool:
    """取容器内当前登录二维码 → QR_TMP。无码(未进登录流程)返回 False。"""
    QR_TMP.unlink(missing_ok=True)
    r = subprocess.run(["docker", "cp", "napcat:/app/napcat/cache/qrcode.png", str(QR_TMP)],
                       capture_output=True, timeout=30)
    return r.returncode == 0 and QR_TMP.exists() and QR_TMP.stat().st_size > 0


def send_app() -> dict:
    """发送应用:遵循 push:send_app 命中优先(与 push 链路同款选择逻辑)。"""
    apps = [a for a in json.loads(cfg("feishu:apps") or "[]")
            if a.get("enabled", True) and a.get("app_id") and a.get("app_secret")]
    want = cfg("push:send_app")
    for a in apps:
        if a.get("id") == want:
            return a
    if not apps:
        raise RuntimeError("feishu:apps 无可用发送应用")
    return apps[0]


def _try_upload(tat: str, qr_path: Path | None) -> str | None:
    """码图上传(应用维度,失败降级纯文字)。"""
    if not (qr_path and qr_path.exists()):
        return None
    try:
        return fs.upload_image(tat, qr_path.read_bytes(), "qq_qr.png", "image/png")
    except Exception as exc:
        log(f"二维码上传失败(降级纯文字): {exc}")
        return None


def _post_content(title: str, lines: list, img_key: str | None) -> dict:
    rows = [[{"tag": "text", "text": title}]]
    for ln in lines:
        rows.append([{"tag": "text", "text": ln}])
    if img_key:
        rows.append([{"tag": "img", "image_key": img_key}])
    return {"zh_cn": {"title": title, "content": rows}}


def push_feishu(title: str, lines: list, qr_path: Path | None) -> str:
    """告警只私聊推送:hj 单聊私发刘华杰(带码+WebUI 入口),不推群。

    二维码是登录凭证,只进私聊。私聊失败向上抛异常(调用方捕获记日志),
    last_alert_ts 不置位 → 下轮 cron 自动重试,无群兜底(2026-10-14 撤)。
    """
    app = send_app()
    tat = fs.get_tenant_access_token(app["app_id"], app["app_secret"])
    dm_lines = list(lines) + ["电脑备用入口:" + webui_url(True)]
    img = _try_upload(tat, qr_path)

    # 单聊私发(带码 + WebUI 入口,仅本人可见)
    if img:
        fs.send_message(tat, LIU_OPEN_ID, "post",
                        _post_content(title, dm_lines, img),
                        receive_id_type="open_id")
    else:
        fs.send_message(tat, LIU_OPEN_ID, "text",
                        {"text": title + "\n" + "\n".join(dm_lines)},
                        receive_id_type="open_id")
    return "私聊"


def _alert(st: dict, container_note: str) -> None:
    """掉线告警:取当前码推送,记 last_alert_ts。alert_reason=storm 时换风暴话术。"""
    qr = grab_qr()
    if st.get("alert_reason") == "storm":
        title = "🌪️ NapCat 读风暴,已保护性重启"
        lines = [
            f"于 {dt.datetime.now():%m-%d %H:%M} 检测到 NapCat 进程树 IO/CPU 风暴"
            "(10-08 同款),已保护性重启容器保整机。",
            "若登录 session 仍有效会自动恢复、无需扫码(扫码提示失效即属此况);"
            "否则按下图重扫:",
        ]
    else:
        title = "⚠️ QQ 掉线告警(六野会断流)"
        lines = [
            f"掉线确认于 {dt.datetime.now():%m-%d %H:%M}"
            f"(连续探测失败 {st['fail_count']} 次),六野会消息断流。",
            "NapCat 容器" + container_note + "。手机恢复方法:",
            "QQ → 右上角 + → 扫一扫 → 右下角相册 → 选二维码 → 确认登录。",
        ]
    if not qr:
        lines.append("本轮未取到二维码:下轮告警会重推新码,或用备用入口登录。")
    ch = push_feishu(title, lines, QR_TMP if qr else None)
    st["last_alert_ts"] = time.time()
    log(f"掉线告警已推(通道={ch}, 二维码={'有' if qr else '无'}, {container_note})")


def handle_offline(st: dict) -> None:
    """掉线恢复流程:首次自动 restart 容器并推码;之后每 30 分钟重推新码。"""
    try:
        if not st.get("restarted"):
            r = subprocess.run(["docker", "restart", "napcat"],
                               capture_output=True, timeout=120)
            st["restarted"] = True
            if r.returncode == 0:
                time.sleep(RESTART_WAIT_SECS)
                _alert(st, "已自动重启,等待扫码登录")
            else:
                _alert(st, "自动重启失败:" + r.stderr.decode(errors="replace")[:120])
        elif time.time() - st.get("last_alert_ts", 0) >= REALERT_SECS:
            _alert(st, "已重启过,仍在登录流程中")
        else:
            wait = (REALERT_SECS - (time.time() - st.get("last_alert_ts", 0))) / 60
            log(f"仍离线(距上次告警不足重推间隔,约 {max(wait, 0):.0f} 分钟后重推)")
    except Exception as exc:
        log(f"告警流程异常: {exc}")


def main() -> None:
    _lock_fd = acquire_lock()  # noqa: F841 保持引用,进程退出才释放
    if "--test" in sys.argv:
        ps = probe_state()
        qr = grab_qr()
        gap_h = (time.time() - ps["last_msg_ts"]) / 3600 if ps["last_msg_ts"] else -1
        ch = push_feishu("【测试】QQ 掉线告警链路",
                         ["watchdog 测试消息,验证推送通道,无需处理。",
                          f"api={'OK' if ps['api_ok'] else 'FAIL'};"
                          f"近90m离线日志={'有' if ps['log_offline'] else '无'};"
                          f"DB断流={gap_h:.1f}h;"
                          f"二维码{'已附上(仅演示)' if qr else '暂无(在线态无码)'}。"],
                         QR_TMP if qr else None)
        log(f"测试告警已推(通道={ch}, 二维码={'有' if qr else '无'})")
        return

    st = load_state()
    if storm_check(st):   # 读风暴哨兵:保整机优先,本轮已处理(或风暴冷却中)
        return
    ps = probe_state()
    now = time.time()
    # 判离线:api 失败(覆盖未登录);或 近期离线日志+DB 断流(覆盖静默失效早期)
    offline = (not ps["api_ok"]) or (
        ps["log_offline"] and now - ps["last_msg_ts"] > LOG_OFFLINE_DB_SECS)
    stale_gap = (now - ps["last_msg_ts"]) if ps["last_msg_ts"] else 0.0

    if offline:
        st["fail_count"] = st.get("fail_count", 0) + 1
        if st["fail_count"] >= FAIL_THRESHOLD:
            if not st.get("offline_since"):
                st["offline_since"] = now
            handle_offline(st)
        save_state(st)
        return

    # —— 在线分支 ——
    was_offline = st.get("offline_since", 0) > 0
    off_since = st.get("offline_since", 0)
    alerted = st.get("last_alert_ts", 0) > 0
    st.update(fail_count=0, restarted=False, last_ok_ts=now, offline_since=0)
    st.pop("alert_reason", None)
    if was_offline:
        st["last_recover_ts"] = now   # 断流强制重启的 2h 宽限锚点
    if was_offline and alerted:
        try:
            mins = (now - off_since) / 60
            ch = push_feishu("✅ QQ 已恢复在线",
                             [f"掉线时长约 {mins:.0f} 分钟,六野会群消息同步已恢复。",
                              "如察觉有缺口,管理页可补拉(记得分批小 count)。"],
                             None)
            log(f"恢复通知已推(通道={ch})")
        except Exception as exc:
            log(f"恢复通知推送失败: {exc}")
        st["last_alert_ts"] = 0

    # 深度静默态:api 假在线、离线日志已停,只剩 DB 断流能暴露(2026-09-30 实测形态)
    if stale_gap > STALE_REMIND_SECS:
        in_grace = now - st.get("last_recover_ts", 0) < STALE_FORCE_GRACE
        if stale_gap > STALE_FORCE_SECS and not st.get("restarted") and not in_grace:
            log(f"DB 断流 {stale_gap / 3600:.1f}h 超过 "
                f"{STALE_FORCE_SECS // 3600}h,按掉线处理(重启+推码)")
            st["offline_since"] = now
            handle_offline(st)
            save_state(st)
            return
        if now - st.get("last_stale_alert_ts", 0) >= STALE_REALERT_SECS:
            try:
                ch = push_feishu("❓ QQ 疑似断流(账号自报在线但无新消息)",
                                 [f"最近一条群消息距今 {stale_gap / 3600:.1f} 小时"
                                  "(api 假在线,风控静默失效形态)。",
                                  "若群里确实安静可忽略;若断流属实,回我一声即远程重启推码;",
                                  f"断流满 {STALE_FORCE_SECS // 3600} 小时也会自动重启推码。"],
                                 None)
                st["last_stale_alert_ts"] = now
                log(f"疑似断流提醒已推(通道={ch}, 断流 {stale_gap / 3600:.1f}h)")
            except Exception as exc:
                log(f"断流提醒推送失败: {exc}")
    save_state(st)


if __name__ == "__main__":
    main()
