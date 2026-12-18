"""Notification settings and test endpoints.

Endpoints:
  GET  /api/notification/settings   → get current settings
  PUT  /api/notification/settings   → update settings
  POST /api/notification/test       → send a test notification to all configured channels
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from quantforge.api.routes.auth import get_admin_user
from pydantic import BaseModel
from typing import Any

from quantforge.notification.manager import load_settings, save_settings, NotificationManager

router = APIRouter(prefix="/notification", tags=["notification"], dependencies=[Depends(get_admin_user)])

_SECRETS = {"telegram": "bot_token", "email": "smtp_password",
            "wecom": "webhook_url", "feishu": "webhook_url"}


class SettingsUpdate(BaseModel):
    settings: dict[str, Any]


@router.get("/settings")
async def get_settings():
    """Get current notification settings (passwords masked)."""
    cfg = load_settings()
    # Mask sensitive fields
    masked = dict(cfg)
    ch = dict(masked.get("channels", {}))
    for name, field in _SECRETS.items():
        if ch.get(name, {}).get(field):
            ch[name] = {**ch[name], field: "••••••••"}
    masked["channels"] = ch
    return masked


@router.put("/settings")
async def update_settings(req: SettingsUpdate):
    """Update notification settings.

    Note: omitting smtp_password keeps the existing password.
    """
    existing = load_settings()
    new_cfg = req.settings

    for name, field in _SECRETS.items():
        channel = new_cfg.get("channels", {}).get(name)
        if channel is not None and channel.get(field, "") in ("", "••••••••"):
            channel[field] = existing.get("channels", {}).get(name, {}).get(field, "")

    save_settings(new_cfg)
    return {"status": "ok", "message": "通知设置已保存"}


@router.post("/test")
async def test_notification():
    """Send a test notification to all configured channels."""
    mgr = NotificationManager.from_settings()
    if not mgr._notifiers:
        return {"status": "skipped", "message": "没有已启用的通知渠道，请先配置"}

    results = await mgr.notify(
        title="QuantForge 测试通知",
        body="这是一条测试消息，说明你的通知渠道配置正确。\n\n来自 QuantForge 量化交易系统",
    )
    return {
        "status": "done",
        "results": [
            {"channel": r.channel, "success": r.success, "message": r.message}
            for r in results
        ],
    }
