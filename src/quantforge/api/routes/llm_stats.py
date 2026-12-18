"""LLM configuration and cost tracking endpoints.

Endpoints:
  GET    /api/llm-stats/          → aggregated usage and cost statistics
  DELETE /api/llm-stats/          → reset cost history
  GET    /api/llm-stats/config    → get current AI API config (key masked)
  PUT    /api/llm-stats/config    → save AI API config to JSON file
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from quantforge.api.routes.auth import get_admin_user
from pydantic import BaseModel

from quantforge.api.ai_client import get_llm_stats, get_config, save_config, _COST_FILE

router = APIRouter(prefix="/llm-stats", tags=["llm-stats"])


class ConfigRequest(BaseModel):
    provider: str = ""
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    # 产业链 MAP(逐篇抽取) 专用 provider。None=未传保留，""=显式清空回全局默认(glm5.3f)，
    # 其它=设置。独立于全局 provider。
    map_provider: str | None = None
    # 产业链 REDUCE(汇总合成) 专用 provider。语义同 map_provider：None=未传保留，
    # ""=显式清空回全局/调用点默认，其它=设置。独立于全局 provider。
    reduce_provider: str | None = None
    # AI对话专用 provider（如 "glm5.2"）。None=未传保留，""=显式清空(回全局链)，
    # 其它=设置。正交于全局 provider，仅影响 /api/chat。
    chat_provider: str | None = None
    # 按 caller(调用点)单点覆盖：{caller: provider}。None=未传保留原值；
    # dict=合并(空值删除该项)。优先级高于 map/reduce/chat_provider 与全局。
    caller_providers: dict[str, str] | None = None


@router.get("/")
async def get_stats():
    """Return aggregated LLM usage and estimated cost statistics."""
    return get_llm_stats()


@router.delete("/", dependencies=[Depends(get_admin_user)])
async def reset_stats():
    """Reset LLM cost history."""
    stats = get_llm_stats()
    if _COST_FILE.exists():
        _COST_FILE.write_text(
            '{"total_input_tokens":0,"total_output_tokens":0,"total_cost_usd":0.0,"calls":[]}',
            encoding="utf-8",
        )
    return {
        "status": "reset",
        "archived": {
            "total_calls":        stats["total_calls"],
            "total_cost_usd":     stats["total_cost_usd"],
            "total_input_tokens": stats["total_input_tokens"],
        },
    }


@router.get("/config", dependencies=[Depends(get_admin_user)])
async def get_llm_config():
    """Return current AI API configuration (api_key is masked).

    组默认字段(map/reduce/chat_provider)返回**原始配置值**(空=跟随默认/全局),
    供前端 select 正确回显“跟随”状态；运行时解析仍由 get_map_provider() /
    get_reduce_provider() / get_chat_provider() 在调用处完成，与本接口无关。
    """
    cfg = get_config()
    from quantforge.api.ai_client import get_caller_catalog, _load_config
    raw = _load_config()
    return {
        "provider": cfg["provider"],
        "base_url": cfg["base_url"],
        "api_key":  cfg["api_key"],   # masked
        "model":    cfg["model"],
        "presets":  cfg["presets"],
        "map_provider":    (raw.get("map_provider") or ""),
        "reduce_provider": (raw.get("reduce_provider") or ""),
        "chat_provider":   (raw.get("chat_provider") or ""),
        "caller_catalog":  get_caller_catalog(),
        "caller_providers": (raw.get("caller_providers") or {}),
    }


@router.put("/config", dependencies=[Depends(get_admin_user)])
async def update_llm_config(req: ConfigRequest):
    """Save AI API configuration. Empty fields keep existing values.

    Selecting a known provider preset switches to it wholesale (clears any
    per-field overrides). Use provider="custom" to edit base_url/api_key/model.
    """
    from quantforge.api.ai_client import _load_config, _PRESETS
    existing = _load_config()
    # map_provider / reduce_provider 与全局 provider 正交，跨预设切换保留。
    # None=未传(保留原值)，""=显式清空(回默认)，其它=设置。
    for _field, _req_val in (("map_provider", req.map_provider),
                             ("reduce_provider", req.reduce_provider)):
        if _req_val is not None:
            v = _req_val.strip()
            if v:
                existing[_field] = v
            else:
                existing.pop(_field, None)
    # chat_provider 同理：与全局 provider 正交，跨预设切换保留。仅影响 /api/chat。
    if req.chat_provider is not None:
        cp = req.chat_provider.strip()
        if cp:
            existing["chat_provider"] = cp
        else:
            existing.pop("chat_provider", None)
    # caller_providers：按调用点单点覆盖。None=未传保留；dict=合并(空值删该项)。
    if req.caller_providers is not None:
        cpc = dict(existing.get("caller_providers") or {})
        for k, v in req.caller_providers.items():
            ks = (k or "").strip()
            vs = (v or "").strip()
            if not ks:
                continue
            if vs:
                cpc[ks] = vs
            else:
                cpc.pop(ks, None)
        existing["caller_providers"] = cpc
    provider = req.provider.strip()
    if provider and provider in _PRESETS:
        # Switch to a built-in preset; drop chat overrides but keep map/reduce_provider.
        existing["provider"] = provider
        for k in ("base_url", "api_key", "model"):
            existing.pop(k, None)
        return _saved(existing)
    if provider:
        existing["provider"] = provider  # e.g. "custom"
    if req.base_url.strip():
        existing["base_url"] = req.base_url.strip()
    if req.api_key.strip() and not req.api_key.strip().endswith("****"):
        existing["api_key"] = req.api_key.strip()
    if req.model.strip():
        existing["model"] = req.model.strip()
    return _saved(existing)


def _saved(cfg: dict) -> dict:
    save_config(cfg)
    from quantforge.api.ai_client import get_config
    eff = get_config()
    return {"status": "saved", "provider": eff["provider"],
            "model": eff["model"], "base_url": eff["base_url"]}
