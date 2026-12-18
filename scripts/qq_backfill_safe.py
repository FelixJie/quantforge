#!/usr/bin/env python
"""安全补拉:先数第一页未入库唯一消息,按精确条数调 backfill(一页插完即停,防翻页死循环)。"""
import json
import urllib.request
import sqlite3
import sys

sys.path.insert(0, "/opt/quantforge/src")
TOKEN = "6b36716ad9f369a974b6250bf60e747a"
NAPCAT = "http://127.0.0.1:3000/"
API = "http://127.0.0.1:8000"


def call(action, params):
    req = urllib.request.Request(
        NAPCAT + action,
        data=json.dumps(params).encode(),
        headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"},
    )
    return json.load(urllib.request.urlopen(req, timeout=8))


# 1) 第一页去重统计未入库条数
d = call("get_group_msg_history", {"group_id": 1060879122, "message_seq": 0, "count": 20})
msgs = (d.get("data") or {}).get("messages") or []
db = sqlite3.connect("/opt/quantforge/data/cache.db")
have = {r[0] for r in db.execute("SELECT message_id FROM qq_group_messages")}
uniq = {}
for m in msgs:
    uniq[str(m.get("message_id"))] = m
missing = [mid for mid in uniq if mid not in have]
print(f"第一页 {len(msgs)} 条 / 去重 {len(uniq)} 条 / 未入库 {len(missing)} 条")
if not missing:
    print("无缺口,退出")
    sys.exit(0)

# 2) 签 admin JWT(免密路径,同服务器本地)
import os
with open("/opt/quantforge/.env") as f:
    for line in f:
        if line.startswith("QF_JWT_SECRET="):
            os.environ["QF_JWT_SECRET"] = line.split("=", 1)[1].strip()
from quantforge.api.routes import auth
jwt = auth._create_access_token({"sub": "liuhuajie"})

# 3) 调 backfill:count=未入库精确数 → 第一页全插入后 inserted==want 即停
body = json.dumps({"group_id": 1060879122, "count": len(missing), "page_size": 20}).encode()
req = urllib.request.Request(
    API + "/api/qq/backfill", data=body,
    headers={"Authorization": "Bearer " + jwt, "Content-Type": "application/json"})
resp = json.load(urllib.request.urlopen(req, timeout=120))
print("backfill 结果:", resp)

# 4) 复核入库情况
db2 = sqlite3.connect("/opt/quantforge/data/cache.db")
for mid in missing:
    row = db2.execute(
        "SELECT sender, ocr_status, pushed, datetime(ts,'unixepoch','+8 hours') "
        "FROM qq_group_messages WHERE message_id=?", (mid,)).fetchone()
    print(f"  {mid}: sender={row[0]} ocr={row[1]} pushed={row[2]} time={row[3]}" if row else f"  {mid}: 未入库!")
