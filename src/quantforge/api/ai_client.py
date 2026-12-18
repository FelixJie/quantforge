"""Unified AI client — supports OpenAI-compatible and Anthropic protocols.

Configure via (priority order):
  1. data/cache/llm_config.json  — runtime config saved via /api/llm-stats/config
  2. Environment variables: ARK_API_KEY, ARK_BASE_URL, AI_MODEL
  3. Hardcoded defaults

LLM cost tracking is stored in data/cache/llm_costs.json.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import datetime as _dt
from pathlib import Path

from loguru import logger

# ── Built-in provider presets ───────────────────────────────────────────────────
# Selectable via config "provider" field. The default preset is used when no
# provider/override is configured.
_PRESETS: dict[str, dict] = {
    # ── 火山方舟 agentplan 单计划(2026-12-08 起回退链简化为两跳)──
    # 只保留 glm5.3f(flash 主力) + kimi3(kimi-k3 兜底)；glm5.3(满血)/glm5.2*/
    # glm5.3-coding/dsv4f 均已删(git 可找回)。codingplan 订阅失效(InvalidSubscription)。
    #
    # ── 思考参数注意(2026-10-09 实测)──
    # ⚠ glm-5.3 / glm-5.2 / kimi-k3 思考**都关不掉**：plan 与 coding 两端点传
    #   thinking.type=disabled 均 400 InvalidParameter。因此所有预设统一走 "omit"：
    #   disable_reasoning 时不发 thinking 参数，并放大 max_tokens(+16384)给思考留
    #   余量，防思考烧满预算致正文空。
    "glm5.3f": {
        "label":    "GLM-5.3-Flash (火山方舟·agentplan)",
        # flash 快档主力(2026-11-27 起，线上 runtime config provider=glm5.3f)：
        # plan/v3 端点，appkey 走 ARK_GLM_API_KEY。实测(11-27)：模型可用(服务端
        # 回报名 glm-5-3-flash-260828)、同 glm-5.3 是推理模型(reasoning_content 先
        # 吐思考，思考量不小)，thinking.type=disabled 同样 400 InvalidParameter
        # → 与 glm-5.3 一致走 omit。速度/成本优于满血 glm-5.3，质量略低，
        # 满血 glm5.3 预设已删(2026-12-08)；同日回退链简化为 flash → kimi-k3 两跳。
        "base_url": "https://ark.cn-beijing.volces.com/api/plan/v3",
        "api_key":  os.getenv("ARK_GLM_API_KEY", ""),
        "model":    "glm-5.3-flash",
        "reasoning": True,
        "disable_thinking": "omit",
    },
    # （glm5.3-coding/glm5.2/glm5.2-coding 预设已删：2026-12-08 用户指示回退链简化为
    #   flash→kimi 两跳；codingplan 订阅失效(InvalidSubscription)复活无期。git 可找回。）
    "kimi3": {
        "label":    "Kimi K3 (火山方舟·agentplan)",
        # Kimi K3 走智能方舟计划 plan/v3 端点(coding plan 不支持 kimi-k3)，
        # appkey 用 ARK_GLM_API_KEY。
        "base_url": "https://ark.cn-beijing.volces.com/api/plan/v3",
        "api_key":  os.getenv("ARK_GLM_API_KEY", ""),
        "model":    "kimi-k3",
        # 推理模型(同 glm5.2)：流式先吐 reasoning_content(思考过程)，思考占 max_tokens 预算。
        # AI对话主链路保留思考并前端展示；内部 JSON 调用(选股解析/追问建议)用
        # chat(..., disable_reasoning=True) 关掉，避免思考吃光小预算致正文为空。
        "reasoning": True,
        # kimi-k3 关不掉思考：thinking.type=disabled 直接 400 InvalidParameter
        # (实测 2026-10-09，飞书汇总 disable_reasoning=True 调用报
        # "thinking.type disabled is not supported by this model")。
        # 同 glm-5.3 走 omit：不发 thinking 参数，并放大 max_tokens 留思考余量。
        "disable_thinking": "omit",
    },
    # （dsv4f/DeepSeek-V4-Flash 预设已删：2026-12-08 用户指示全站统一 glm-5.3-flash，
    #   OCR/MAP 快档改走 glm5.3f。历史注记：它曾是 plan/v3 唯一接受
    #   thinking.type=disabled 的模型(关思考 3.3s 级 vs 推理模型 288.7s)；flash
    #   思考关不掉走 omit，慢化由 refine 墙钟 180s/熔断护栏兜底。恢复可从 git 找回。）
}
# GLM-5.3-Flash(agentplan 端点) 是默认主力 provider(2026-11-27 线上先行，
# 2026-12-08 全站统一 flash、满血 glm5.3 预设删除)。config(llm_config.json
# provider) 仍可覆盖；这里改硬编码默认避免 config 丢失时误用已移除的预设。
_DEFAULT_PRESET = "glm5.3f"

_DEFAULT_BASE_URL = _PRESETS[_DEFAULT_PRESET]["base_url"]
_DEFAULT_API_KEY  = _PRESETS[_DEFAULT_PRESET]["api_key"]
_DEFAULT_MODEL    = _PRESETS[_DEFAULT_PRESET]["model"]

# 过载(529/overloaded)退避重试：方舟端点高峰会临时 529，重试大概率能成，
# 避免立刻跌到回退链下一个备用预设。仅对过载类错误生效。
_OVERLOAD_RETRIES = 3
_OVERLOAD_BACKOFF = [2, 5, 10]   # 秒；第 N 次重试前等待

# 「耐心重试」档（后台长任务专用，patient=True 才启用）：碰到 429（方舟 Token Plan
# 限流，额度够时只是 TPM/RPM 触顶，等一会就恢复）等过载类错误**不放弃**——开始每 5 分钟
# 重试一次，30 分钟后改每半小时一次，扛过限流窗口让流程不断。短任务(chat UI)不开此档。
# 总上限 ~6.5h(6×5min + 12×30min)，仍不行才真正失败回退。可经 env 覆盖间隔/次数。
_PATIENT_SHORT = int(os.getenv("QF_PATIENT_SHORT_SEC") or 300)    # 前段间隔(默认5分钟)
_PATIENT_LONG = int(os.getenv("QF_PATIENT_LONG_SEC") or 1800)     # 后段间隔(默认半小时)
_PATIENT_SHORT_N = int(os.getenv("QF_PATIENT_SHORT_N") or 6)      # 前段重试次数(默认6=覆盖30分钟)
_PATIENT_LONG_N = int(os.getenv("QF_PATIENT_LONG_N") or 12)       # 后段重试次数(默认12=覆盖6小时)
_PATIENT_BACKOFF = [_PATIENT_SHORT] * _PATIENT_SHORT_N + [_PATIENT_LONG] * _PATIENT_LONG_N


async def _interruptible_sleep(total: float, cancel_cb=None, on_tick=None,
                               chunk: float = 20.0) -> None:
    """分块睡 ``total`` 秒：每 ``chunk`` 秒查一次 ``cancel_cb``（返回 True 则抛
    CancelledError 干净中断），并调 ``on_tick``（心跳，刷新任务进度防僵尸 TTL 误杀）。

    用于「耐心重试」的长等待（可达半小时）：不能用一个裸 sleep——否则取消要干等、且
    长于僵尸阈值会被判死。分块 + 回调两个问题一并解决。
    """
    import asyncio
    slept = 0.0
    while slept < total:
        if cancel_cb and cancel_cb():
            raise asyncio.CancelledError()
        dt = min(chunk, total - slept)
        await asyncio.sleep(dt)
        slept += dt
        if on_tick:
            try:
                on_tick()
            except Exception:
                pass
    if cancel_cb and cancel_cb():
        raise asyncio.CancelledError()


def _is_overloaded(e: Exception) -> bool:
    """判定是否为临时性服务端错误(值得对同一 provider 退避重试)。

    方舟端点高峰会轮流抛 529 过载 / 500(内含 520) / 502 / 503 / 429 限流——
    都是瞬时的，重试大概率能成，避免立刻跌到回退链下一个备用预设。
    **不含** 402 欠费 / 401 鉴权 / 400 参数 这类重试也没用的硬错误。
    """
    s = f"{type(e).__name__} {e}".lower()
    # quotaexceeded = 方舟计划**月额度耗尽**(429 AccountQuotaExceeded，要等下月重置)。
    # 与 TPM/RPM 瞬时限流不同，重试无意义：不重试，直接跌到回退链下一个 provider
    # (如 agentplan 额度耗尽 -> 同 model 的 -coding 兜底)，否则每次调用都白等
    # 2/5/10s(patient 档更是白等 5 分钟起步)。
    if any(code in s for code in ("402", "401", "400", "insufficient", "invalid api",
                                  "quotaexceeded")):
        return False
    return (
        "529" in s or "overloaded" in s
        or "429" in s or "rate limit" in s or "too many requests" in s
        or "500" in s or "502" in s or "503" in s or "520" in s
        or "internalservererror" in s or "api_error" in s
        or "timeout" in s or "timed out" in s
    )

_COST_FILE   = Path("data/cache/llm_costs.json")
_CONFIG_FILE = Path("data/cache/llm_config.json")


def get_presets() -> list[dict]:
    """Return selectable provider presets (api_key masked) for the UI."""
    out = []
    for name, p in _PRESETS.items():
        key = p["api_key"]
        out.append({
            "id":       name,
            "label":    p["label"],
            "base_url": p["base_url"],
            "model":    p["model"],
            "api_key":  key[:8] + "****" + key[-4:] if len(key) > 12 else "****",
        })
    return out


def _load_config() -> dict:
    """Load runtime config from JSON file (written by /api/llm-stats/config PUT)."""
    if _CONFIG_FILE.exists():
        try:
            return json.loads(_CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_config(cfg: dict) -> None:
    """Persist config to JSON file."""
    try:
        _CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        _CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass

# Approximate cost per 1K tokens in USD (adjust as needed)
_COST_PER_1K_INPUT  = 0.001
_COST_PER_1K_OUTPUT = 0.002


def _effective() -> dict:
    """Resolve the effective {provider, base_url, api_key, model}.

    Resolution order:
      1. If config selects a known provider preset → use that preset wholesale.
      2. Otherwise (custom/legacy) → per-field config, then env, then default preset.
    """
    cfg = _load_config()
    provider = cfg.get("provider")
    if provider and provider in _PRESETS:
        p = _PRESETS[provider]
        return {"provider": provider, "base_url": p["base_url"],
                "api_key": p["api_key"], "model": p["model"],
                "reasoning": p.get("reasoning", False)}
    return {
        "provider": provider or "custom",
        "base_url": cfg.get("base_url") or os.getenv("ARK_BASE_URL") or _DEFAULT_BASE_URL,
        "api_key":  cfg.get("api_key")  or os.getenv("ARK_API_KEY")  or _DEFAULT_API_KEY,
        "model":    cfg.get("model")    or os.getenv("AI_MODEL")     or _DEFAULT_MODEL,
        "reasoning": False,
    }


def _fallback_chain(lead: str | None = None) -> list[dict]:
    """Ordered providers to try: the effective one first, then the rest.

    "Mutual" fallback — whichever provider is configured leads, the others back
    it up. If the lead call fails (402/timeout/network/empty reply), chat() moves
    to the next entry. Returns list of {provider, base_url, api_key, model}.

    ``lead`` — optional preset name (e.g. "glm5.2") to force as the leading
    provider for this call only, regardless of global config. The other presets
    still follow as fallbacks. Unknown name falls back to the effective provider.
    """
    if lead and lead in _PRESETS:
        p = _PRESETS[lead]
        eff = {"provider": lead, "base_url": p["base_url"],
               "api_key": p["api_key"], "model": p["model"],
               "reasoning": p.get("reasoning", False),
               "disable_thinking": p.get("disable_thinking")}
    else:
        eff = _effective()
    chain = [eff]
    seen_keys = {(eff["base_url"], eff["model"], eff["api_key"])}
    for name, p in _PRESETS.items():
        # 按 (base_url, model, api_key) 三元组去重：让同 model 不同 appkey 的 -coding
        # 兜底预设也能进链(agentplan 失败 -> 同 model 换 codingplan key 再试)。
        key = (p["base_url"], p["model"], p.get("api_key") or "")
        if key in seen_keys:
            continue
        # 跳过没有 api_key 的预设——空 key 进链只会每次抛鉴权错误的噪声日志；
        # 配上 key 后它会自动重新作为兜底加入。
        if not (p.get("api_key") or "").strip():
            continue
        seen_keys.add(key)
        chain.append({"provider": name, "base_url": p["base_url"],
                      "api_key": p["api_key"], "model": p["model"],
                      "reasoning": p.get("reasoning", False),
                      "disable_thinking": p.get("disable_thinking")})
    return chain


def get_base_url() -> str:
    return _effective()["base_url"]


def get_api_key() -> str:
    return _effective()["api_key"]


def get_model() -> str:
    return _effective()["model"]


def get_config() -> dict:
    """Return current effective config (for display, api_key masked)."""
    eff = _effective()
    key = eff["api_key"]
    return {
        "provider": eff["provider"],
        "base_url": eff["base_url"],
        "api_key":  key[:8] + "****" + key[-4:] if len(key) > 12 else "****",
        "api_key_raw": key,
        "model":    eff["model"],
        "presets":  get_presets(),
    }


def _is_anthropic() -> bool:
    """Check if current base_url uses Anthropic protocol."""
    url = get_base_url()
    return url.endswith("/anthropic") or "anthropic" in url.lower()


def _is_anthropic_url(url: str) -> bool:
    return url.endswith("/anthropic") or "anthropic" in url.lower()


# 单次 LLM 请求超时（秒）。SDK 默认可达 10 分钟，慢/卡住的请求会一直占住
# 一个线程池线程；产业链全量精读会并发上百次 LLM 调用，无超时会把线程池占满
# → 整个后端无响应。给一个偏紧的上限，超时即报错触发回退/丢弃单篇。
_LLM_TIMEOUT = float(os.getenv("QF_LLM_TIMEOUT") or 90)


def _build_client_for(prov: dict, timeout: float | None = None):
    """Build a client for an explicit provider dict ({base_url, api_key, ...}).

    ``timeout`` overrides the default per-request timeout for a single call —
    used by slow/large single-shot jobs (e.g. ai_picks) that legitimately need
    longer than the tight bulk-concurrency default.
    """
    to = timeout or _LLM_TIMEOUT
    if _is_anthropic_url(prov["base_url"]):
        from anthropic import Anthropic
        return Anthropic(api_key=prov["api_key"], base_url=prov["base_url"],
                         timeout=to, max_retries=0)
    else:
        from openai import OpenAI
        return OpenAI(api_key=prov["api_key"], base_url=prov["base_url"],
                      timeout=to, max_retries=0)


def build_client():
    """Return a configured client based on the protocol (effective provider)."""
    return _build_client_for(_effective())


# ── Cost tracking ──────────────────────────────────────────────────────────────

def _load_costs() -> dict:
    if _COST_FILE.exists():
        try:
            return json.loads(_COST_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"total_input_tokens": 0, "total_output_tokens": 0, "total_cost_usd": 0.0, "calls": []}


def _save_costs(data: dict) -> None:
    try:
        _COST_FILE.parent.mkdir(parents=True, exist_ok=True)
        _COST_FILE.write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
    except Exception:
        pass


def _record_cost(caller: str, model: str, input_tokens: int, output_tokens: int,
                 user: str | None = None) -> None:
    cost_usd = (input_tokens / 1000) * _COST_PER_1K_INPUT + (output_tokens / 1000) * _COST_PER_1K_OUTPUT
    data = _load_costs()
    data["total_input_tokens"]  = data.get("total_input_tokens", 0) + input_tokens
    data["total_output_tokens"] = data.get("total_output_tokens", 0) + output_tokens
    data["total_cost_usd"]      = round(data.get("total_cost_usd", 0.0) + cost_usd, 6)
    entry = {
        "ts":            _dt.datetime.now().isoformat(timespec="seconds"),
        "caller":        caller,
        "user":          user or "",       # 归属账号(用户名)；后台/系统任务为空
        "model":         model,
        "input_tokens":  input_tokens,
        "output_tokens": output_tokens,
        "cost_usd":      round(cost_usd, 6),
    }
    calls: list = data.setdefault("calls", [])
    calls.append(entry)
    # Keep only last 500 call records to bound file size
    if len(calls) > 500:
        data["calls"] = calls[-500:]
    _save_costs(data)


def get_llm_stats() -> dict:
    """Return aggregated LLM usage statistics."""
    data = _load_costs()
    calls = data.get("calls", [])

    def _agg(key_fn, default_key):
        out: dict[str, dict] = {}
        for c in calls:
            key = key_fn(c) or default_key
            if key not in out:
                out[key] = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
            out[key]["calls"] += 1
            out[key]["input_tokens"]  += c.get("input_tokens", 0)
            out[key]["output_tokens"] += c.get("output_tokens", 0)
            out[key]["cost_usd"]      = round(out[key]["cost_usd"] + c.get("cost_usd", 0.0), 6)
        return out

    # 日次趋势：用每条记录 ts 的日期前缀聚合，供后台画成本/调用 sparkline。
    daily: dict[str, dict] = {}
    for c in calls:
        day = (c.get("ts") or "")[:10]
        if not day:
            continue
        d = daily.setdefault(day, {"calls": 0, "cost_usd": 0.0,
                                   "input_tokens": 0, "output_tokens": 0})
        d["calls"]         += 1
        d["cost_usd"]       = round(d["cost_usd"] + c.get("cost_usd", 0.0), 6)
        d["input_tokens"]  += c.get("input_tokens", 0)
        d["output_tokens"] += c.get("output_tokens", 0)
    daily_series = [{"day": k, **v} for k, v in sorted(daily.items())]

    return {
        "total_calls":         len(calls),
        "total_input_tokens":  data.get("total_input_tokens", 0),
        "total_output_tokens": data.get("total_output_tokens", 0),
        "total_cost_usd":      data.get("total_cost_usd", 0.0),
        "by_caller":           _agg(lambda c: c.get("caller"), "unknown"),
        "by_user":             _agg(lambda c: c.get("user"), "系统/后台"),
        "by_model":            _agg(lambda c: c.get("model"), "unknown"),
        "daily_series":        daily_series,
        "recent_calls":        calls[-20:],
    }


# ── 模型质量分级（MAP 阶段缓存复用判定）─────────────────────────────────────────
# 缓存里记录了抽取时所用模型；本轮要复用时，只要缓存模型质量 ≥ 目标即可复用，
# 不降级重跑。等级数字越大越好。有序列表(子串→分)便于以后扩展新模型；命中
# 第一个即返回。子串匹配大小写不敏感，能覆盖带后缀的名字(如 "...-v2")。
_MODEL_TIERS: list[tuple[str, int]] = [
    # flash 设 115(高于 glm-5.2/kimi 的 110)：MAP 缓存命中条件是 cached_tier >=
    # want_tier，同分不会重抽。注意子串匹配按序命中，("glm-5.3-flash", 115)
    # 必须排在 ("glm", 110) 之前。满血 glm-5.3 预设已删(2026-12-08)，("glm-5.3",
    # 120) 行随之移除——旧缓存行存的是数字 tier(120>=115)仍可复用，不受影响。
    ("glm-5.3-flash",  115),  # flash 快档：高于 5.2/kimi(110)，
                       # kimi 时代旧缓存(110)会重抽，满血 5.3 时代(120)可复用
    ("kimi",      110),   # kimi-k3 推理模型，与 glm5.2 同档(逐篇精读高质量)
    ("glm",       110),   # glm-5.2 推理模型，逐篇精读质量优于 minimax/deepseek，设最高档(>opus历史100)
    ("deepseek",  60),
    ("minimax",   50),
]


def model_tier(model: str) -> int:
    """返回模型质量等级(数字越大越好)；无命中或空名 → 10。"""
    s = (model or "").lower()
    for sub, tier in _MODEL_TIERS:
        if sub in s:
            return tier
    return 10


def provider_to_model(provider: str | None) -> str:
    """给定 provider 名，返回它实际会使用的 model 名(供上层算 want_tier)。

    - 已知预设名 → 该预设的 model
    - 其它(None/custom/未知) → 全局 effective model
    """
    if provider and provider in _PRESETS:
        return _PRESETS[provider]["model"]
    return get_model()


# ── 按调用点(caller)配置 provider ──────────────────────────────────────────────
# 已知 AI 调用点目录：供后台「按调用点配置模型」逐项展示。
#   default  该 caller 的模块默认 provider(未在后台单独覆盖时使用)；""=跟随全局
#   group_field  归属的语义化配置字段(map_provider/reduce_provider/chat_provider)，
#                作为「组默认」--配一次即对该组所有 caller 生效，caller_providers 可单点覆盖
#   group    前端分组展示用
# 新增 AI 调用点只需在此登记一行，chat() 会自动按 caller 解析 provider，无需改调用处。
CALLER_CATALOG: list[dict] = [
    # ── 晨报 / 复盘（默认跟随全局 provider）──
    {"caller": "morning_analysis",    "label": "晨报·盘前分析",  "group": "晨报/复盘"},
    {"caller": "morning_review",      "label": "晨报·盘中复盘",  "group": "晨报/复盘"},
    {"caller": "morning_overview",    "label": "晨报·全天概览",  "group": "晨报/复盘"},
    {"caller": "morning_overnight",   "label": "晨报·隔夜外盘",  "group": "晨报/复盘"},
    {"caller": "morning_overnight_fb","label": "晨报·隔夜快报",  "group": "晨报/复盘"},
    {"caller": "morning_brief",       "label": "晨报·晨会简报",  "group": "晨报/复盘"},
    {"caller": "review_brief",        "label": "复盘·简报",     "group": "晨报/复盘"},
    {"caller": "review_clues",        "label": "复盘·线索",     "group": "晨报/复盘"},
    {"caller": "home_review",         "label": "首页·复盘摘要",  "group": "晨报/复盘"},
    {"caller": "overview_brief",      "label": "大盘·AI解读",   "group": "晨报/复盘"},
    # ── 产业链（MAP/REDUCE 组默认空=跟随全局；可在组默认或单点单独配）──
    {"caller": "industry_map",       "label": "产业链·MAP抽取",   "group": "产业链", "group_field": "map_provider",
     # MAP =量大、逐篇抽取的结构化 JSON 任务，预算仅 8192：推理模型思考烧预算且慢
     # (旧 dsv4f 关思考快档 3.3s 级，2026-12-08 用户指示全站统一 glm-5.3-flash 后撤，
     # 慢化由 refine 墙钟/熔断护栏兜底)；后台 map_provider/caller_providers 仍可覆盖。
     "default": "glm5.3f"},
    {"caller": "industry_research",  "label": "产业链·REDUCE合成","group": "产业链",    "group_field": "reduce_provider"},
    {"caller": "industry_seed",      "label": "产业链·种子标的",  "group": "产业链",    "group_field": "reduce_provider"},
    {"caller": "industry_segstock",  "label": "产业链·细分标的",  "group": "产业链",    "group_field": "reduce_provider"},
    {"caller": "industry_instlogic", "label": "产业链·机构逻辑",  "group": "产业链",    "group_field": "reduce_provider"},
    {"caller": "industry_decision",  "label": "产业链·决策建议",  "group": "产业链",    "group_field": "reduce_provider"},
    # ── 选股 / 个股（默认跟随全局）──
    {"caller": "ai_picks",          "label": "AI选股",        "group": "选股/个股"},
    {"caller": "stock_thesis",      "label": "个股·投资逻辑",  "group": "选股/个股"},
    {"caller": "stock_analysis",    "label": "个股·分析",     "group": "选股/个股"},
    {"caller": "stock_profile",     "label": "个股·画像",     "group": "选股/个股"},
    {"caller": "stock_onepager",    "label": "个股·一页纸",    "group": "选股/个股"},
    {"caller": "stock_suggestion",  "label": "个股·建议",     "group": "选股/个股"},
    # ── 新闻 / 资讯 ──
    {"caller": "news_ai",           "label": "新闻·摘要",     "group": "新闻/资讯"},
    {"caller": "news_sentiment_ai", "label": "新闻·情感",     "group": "新闻/资讯"},
    {"caller": "cls_summary_ai",    "label": "财联社·摘要",    "group": "新闻/资讯"},
    {"caller": "feishu_summary",    "label": "飞书·摘要",     "group": "新闻/资讯"},
    {"caller": "feishu_summary_cont","label": "飞书·续写",    "group": "新闻/资讯"},
    {"caller": "qq_ocr",            "label": "QQ群·截图整理",  "group": "新闻/资讯",
     "default": "glm5.3f"},
    {"caller": "feishu_ocr",        "label": "飞书·截图整理",  "group": "新闻/资讯",
     "default": "glm5.3f"},
    # ── 季报 ──
    {"caller": "quarterly_concept_logic","label": "季报·概念逻辑","group": "季报"},
    {"caller": "quarterly_preincrease", "label": "季报·预增分析","group": "季报"},
    {"caller": "quarterly_preloss",     "label": "季报·预减分析","group": "季报"},
    # ── 策略 ──
    {"caller": "yaml_generate",     "label": "YAML·生成",     "group": "策略"},
    {"caller": "yaml_strategy",     "label": "YAML·策略分析",  "group": "策略"},
    {"caller": "strategy_editor",   "label": "策略编辑器",     "group": "策略"},
    # ── 对话（chat_provider 组：空=跟随全局）──
    {"caller": "chat",              "label": "AI对话",        "group": "对话/其它", "group_field": "chat_provider"},
    {"caller": "chat_screen",       "label": "对话·股票筛选",  "group": "对话/其它", "group_field": "chat_provider"},
    {"caller": "chat_suggest",      "label": "对话·追问建议",  "group": "对话/其它", "group_field": "chat_provider"},
    # ── 其它（原硬编码默认）──
    {"caller": "crowding_insight",   "label": "板块·拥挤洞察",  "group": "对话/其它"},
    {"caller": "price_surge_analysis","label": "异动·分析",    "group": "对话/其它"},
    {"caller": "wl_ai_diagnose",     "label": "自选·诊断",     "group": "对话/其它"},
    {"caller": "wl_ai_group",        "label": "自选·分组",     "group": "对话/其它"},
    {"caller": "blog_title",         "label": "博客·标题",     "group": "对话/其它"},
]

_CALLER_INFO: dict[str, dict] = {c["caller"]: c for c in CALLER_CATALOG}


def _resolve_caller_provider(caller: str) -> str:
    """解析某调用点应使用的 provider(预设名)，供 chat() 在未显式传 provider 时自动取值。

    per-caller 单点覆盖优先：caller_providers[caller] -> 组默认(map/reduce/chat_provider)
    -> catalog 模块默认 -> 全局 -> 默认预设。

    兼容：env QF_RESEARCH_MAP_PROVIDER / 旧 research_provider 字段仍作回退。
    """
    cfg = _load_config()
    cp = cfg.get("caller_providers") or {}
    v = (cp.get(caller) or "").strip()
    if v:
        return v
    info = _CALLER_INFO.get(caller)
    if info:
        gf = info.get("group_field")
        if gf:
            gv = (cfg.get(gf) or "").strip()
            if gv:
                return gv
        # env / 旧字段向后兼容
        if caller == "industry_map":
            ev = (os.getenv("QF_RESEARCH_MAP_PROVIDER") or "").strip()
            if ev:
                return ev
        if caller in ("industry_research", "industry_seed",
                      "industry_segstock", "industry_instlogic", "industry_decision"):
            rv = (cfg.get("research_provider") or "").strip()
            if rv:
                return rv
        d = (info.get("default") or "").strip()
        if d:
            return d
    return (cfg.get("provider") or "").strip() or _DEFAULT_PRESET


def get_caller_catalog() -> list[dict]:
    """返回调用点目录 + 每项当前生效 provider，供后台展示。per-caller 单点覆盖优先。"""
    cfg = _load_config()
    cp = cfg.get("caller_providers") or {}
    out = []
    for c in CALLER_CATALOG:
        out.append({**c, "current": _resolve_caller_provider(c["caller"]),
                    "overridden": bool((cp.get(c["caller"]) or "").strip())})
    return out


def get_map_provider() -> str:
    """产业链 MAP(逐篇抽取) 专用 provider；等价于 industry_map 调用点的解析结果。"""
    return _resolve_caller_provider("industry_map")


def get_reduce_provider() -> str:
    """产业链 REDUCE(汇总合成) 专用 provider；等价于 industry_research 调用点的解析结果。"""
    return _resolve_caller_provider("industry_research")


def get_chat_provider() -> str | None:
    """AI对话专用 provider：仅当后台显式配置(caller_providers['chat'] 或 chat_provider)
    时返回，否则 None=用全局链（chat() 内部会再按 caller 解析一次，结果一致）。"""
    cfg = _load_config()
    cp = cfg.get("caller_providers") or {}
    v = (cp.get("chat") or cfg.get("chat_provider") or "").strip()
    return v or None


def is_reasoning_provider(provider: str | None) -> bool:
    """该 provider 是否推理模型（流式先吐 reasoning_content、思考占 max_tokens 预算）。
    供 chat 路由决定是否放大输出预算。未知/None/custom -> False。"""
    if not provider:
        return False
    return bool(_PRESETS.get(provider, {}).get("reasoning"))


# ── Chat interface ─────────────────────────────────────────────────────────────

async def chat(
    system: str,
    user: str,
    max_tokens: int = 1024,
    caller: str = "unknown",
    images: list[str] | None = None,
    account: str | None = None,
    timeout: float | None = None,
    provider: str | None = None,
    patient: bool = False,
    cancel_cb=None,
    on_wait=None,
    disable_reasoning: bool = False,
) -> str:
    """Send a chat message and return the assistant reply text.

    Args:
        system: System prompt.
        user: User message.
        max_tokens: Max response tokens.
        caller: Label for cost tracking (e.g. 'ai_picks', 'yaml_strategy').
        images: Optional list of base64-encoded images for Vision LLM calls.
        account: Username to attribute token usage to (admin console). None for
            background/system tasks.
        timeout: Per-request timeout override (seconds). Defaults to the tight
            bulk-safe limit; pass a larger value for slow single-shot jobs.
        provider: Optional preset name (e.g. "glm5.2") to lead the call with,
            ignoring global config for this call only. Other presets still back
            it up as fallbacks. Unknown/unavailable names fall back to the
            effective global provider.
        patient: 开启「耐心重试」档——过载/429 限流时按 _PATIENT_BACKOFF 长等待重试
            （每 5 分钟→每半小时，~6.5h 上限），让后台长任务(MAP/REDUCE)扛过限流不中断。
            短任务勿开（会把请求阻塞很久）。
        cancel_cb: 返回 True 表示用户已请求取消；耐心等待期间每 ~20s 探一次，命中即抛
            CancelledError 干净退出（避免长睡眠期间无法中断）。
        on_wait: 每个等待分片回调一次（心跳），用于刷新任务 updated_at，防长等待被僵尸
            TTL 误判清理。
        disable_reasoning: 推理模型专用--传 True 时对该 provider 关掉思考
            (glm-5.2 plan 端点发 thinking=disabled；glm-5.3 及 coding 端点关不掉，
            走 omit 放大 max_tokens 留余量)。给内部 JSON 生成调用(选股解析/追问建议)
            用：这类调用 max_tokens 很小，思考会吃光预算致正文为空。非推理 provider 忽略。
    """
    # 未显式指定 provider 时，按 caller 自动解析（后台「按调用点配置」单点覆盖
    # -> 组默认 -> 模块默认 -> 全局）。这样所有调用点无需传 provider 即可被后台独立配置。
    if not provider:
        provider = _resolve_caller_provider(caller)
    chain = _fallback_chain(provider)
    last_err: Exception | None = None

    for idx, prov in enumerate(chain):
        client = _build_client_for(prov, timeout)
        model = prov["model"]
        is_anthropic = _is_anthropic_url(prov["base_url"])

        def _call():
            if is_anthropic:
                if images:
                    # Anthropic 协议的图文消息：图片块在前、文本块在后。
                    a_content: list = [
                        {"type": "image", "source": {
                            "type": "base64", "media_type": "image/jpeg", "data": b}}
                        for b in images
                    ]
                    a_content.append({"type": "text", "text": user})
                else:
                    a_content = user
                return client.messages.create(
                    model=model,
                    max_tokens=max_tokens,
                    system=system,
                    messages=[{"role": "user", "content": a_content}],
                )
            if images:
                content = [{"type": "text", "text": user}]
                for img_b64 in images:
                    content.append({
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"},
                    })
            else:
                content = user
            # 推理模型 + 内部 JSON 调用：关掉思考，避免思考吃光小 max_tokens 预算致正文空。
            # 仅对 reasoning 预设传 thinking 参数，避免给非推理 provider(未来若接入)
            # 塞未知字段触发 400。
            # 注意:eff_max_tokens 必须在 kwargs 构造之前赋值,否则读先于写 ->
            # UnboundLocalError(cannot access local variable 'eff_max_tokens')。
            eff_max_tokens = max_tokens
            kwargs = {
                "model": model,
                "max_tokens": eff_max_tokens,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user",   "content": content},
                ],
            }
            if disable_reasoning and prov.get("reasoning"):
                if prov.get("disable_thinking") == "omit":
                    # coding 端点关不掉思考 -> 不发 thinking 参数，并放大 max_tokens
                    # 给思考留余量(+16384，上限 128000=GLM 硬顶)，防思考烧满致正文空。
                    eff_max_tokens = min(128000, max_tokens + 16384)
                    kwargs["max_tokens"] = eff_max_tokens
                else:
                    kwargs["extra_body"] = {"thinking": {"type": "disabled"}}
            return client.chat.completions.create(**kwargs)

        try:
            # 过载(529/overloaded)是临时的 → 对**同一 provider** 退避重试，
            # 不立刻跌到下一个(可能欠费的)备用号。仅过载类错误重试，其它直接回退。
            # patient=True 走「耐心重试」长档（每 5 分钟→每半小时，扛过 429 限流，流程不断）。
            backoff = _PATIENT_BACKOFF if patient else _OVERLOAD_BACKOFF
            max_retries = len(backoff) if patient else _OVERLOAD_RETRIES
            resp = None
            for attempt in range(max_retries + 1):
                try:
                    resp = await asyncio.to_thread(_call)
                    break
                except Exception as inner:
                    if attempt < max_retries and _is_overloaded(inner):
                        wait = backoff[min(attempt, len(backoff) - 1)]
                        logger.warning(
                            f"ai chat: provider '{prov.get('provider')}' overloaded/limited "
                            f"({type(inner).__name__}), {'patient ' if patient else ''}"
                            f"retry {attempt + 1}/{max_retries} in {wait}s (caller={caller})"
                        )
                        await _interruptible_sleep(wait, cancel_cb, on_wait)
                        continue
                    raise

            if is_anthropic:
                # 仅取 text 块；带思考的模型会先返回 thinking 块，
                # 它没有 text 内容，需跳过，否则正文会被漏掉/拼成空。
                text = ""
                for block in resp.content:
                    if getattr(block, "type", None) == "text":
                        text += getattr(block, "text", "") or ""
                    elif getattr(block, "type", None) is None and getattr(block, "text", None):
                        text += block.text   # 兼容无 type 字段的旧响应
                input_tokens = resp.usage.input_tokens
                output_tokens = resp.usage.output_tokens
            else:
                text = resp.choices[0].message.content or ""
                usage = getattr(resp, "usage", None)
                input_tokens = getattr(usage, "prompt_tokens", 0)
                output_tokens = getattr(usage, "completion_tokens", 0)

            # 空回复也视为失败，触发回退（如某模型思考占满 token 返回空正文）
            if not text.strip():
                fr = getattr(resp.choices[0], "finish_reason", None) if not is_anthropic else None
                logger.warning(
                    f"ai chat: empty reply from {prov.get('provider')} ({model}): "
                    f"finish={fr} in={input_tokens} out={output_tokens} "
                    f"caller={caller} max_tokens={max_tokens}")
                raise RuntimeError("empty reply from model")

            _record_cost(caller=caller, model=model,
                         input_tokens=input_tokens, output_tokens=output_tokens,
                         user=account)
            if idx > 0:
                logger.warning(f"ai chat: fell back to '{prov['provider']}' ({model}) for caller={caller}")
            return text

        except Exception as e:
            last_err = e
            logger.warning(
                f"ai chat: provider '{prov.get('provider')}' ({model}) failed "
                f"({type(e).__name__}: {str(e)[:120]}); "
                + ("trying next…" if idx + 1 < len(chain) else "no more fallbacks")
            )
            continue

    # 全部 provider 失败
    raise last_err if last_err else RuntimeError("all AI providers failed")


# ── Streaming chat (multi-turn) ──────────────────────────────────────────────────

def _stream_chain(messages: list[dict], system: str, max_tokens: int, caller: str,
                  account: str | None = None, lead: str | None = None):
    """Blocking generator: yield typed deltas {"type":"content"|"reasoning","delta":str},
    trying the fallback chain. 推理模型(GLM-5.2)先吐 reasoning(思考)再吐 content(正文)。

    `messages` is the multi-turn history [{role: user|assistant, content: str}, ...]
    WITHOUT the system message (passed separately). Falls back to the next provider
    only if the current one fails *before* emitting any token; a mid-stream failure
    just ends (partial text already sent — can't cleanly switch providers).
    """
    chain = _fallback_chain(lead)
    last_err: Exception | None = None

    for idx, prov in enumerate(chain):
        client = _build_client_for(prov)
        model = prov["model"]
        is_anthropic = _is_anthropic_url(prov["base_url"])

        # 过载退避重试：只要还**没吐出任何 token**，过载类错误就对同一 provider
        # 退避重试(对齐非流式 chat() 的策略)，避免高峰首 token 失败就
        # 立刻跌到回退链下一个备用预设。一旦已 emit，则不能干净重来(会重复)，直接 raise。
        for attempt in range(_OVERLOAD_RETRIES + 1):
            emitted = False
            in_tok = out_tok = 0
            try:
                if is_anthropic:
                    with client.messages.stream(
                        model=model, max_tokens=max_tokens,
                        system=system, messages=messages,
                    ) as stream:
                        for text in stream.text_stream:
                            if text:
                                emitted = True
                                yield {"type": "content", "delta": text}
                        final = stream.get_final_message()
                        in_tok = final.usage.input_tokens
                        out_tok = final.usage.output_tokens
                else:
                    resp = client.chat.completions.create(
                        model=model, max_tokens=max_tokens, stream=True,
                        stream_options={"include_usage": True},
                        messages=[{"role": "system", "content": system}, *messages],
                    )
                    for chunk in resp:
                        if chunk.choices:
                            d = chunk.choices[0].delta
                            # 推理模型(GLM-5.2)先吐 reasoning_content(思考)，再吐 content(正文)
                            r = getattr(d, "reasoning_content", None)
                            if r is None:
                                r = (getattr(d, "model_extra", None) or {}).get("reasoning_content")
                            if r:
                                emitted = True
                                yield {"type": "reasoning", "delta": r}
                            c = d.content
                            if c:
                                emitted = True
                                yield {"type": "content", "delta": c}
                        usage = getattr(chunk, "usage", None)
                        if usage:
                            in_tok = getattr(usage, "prompt_tokens", 0) or in_tok
                            out_tok = getattr(usage, "completion_tokens", 0) or out_tok

                _record_cost(caller=caller, model=model,
                             input_tokens=in_tok, output_tokens=out_tok,
                             user=account)
                if idx > 0:
                    logger.warning(f"ai chat_stream: fell back to '{prov['provider']}' ({model}) for caller={caller}")
                return

            except Exception as e:
                last_err = e
                if emitted:
                    # 已流出部分内容 —— 无法干净回退/重试
                    raise
                # 首 token 前的过载错：退避重试同一 provider
                if attempt < _OVERLOAD_RETRIES and _is_overloaded(e):
                    wait = _OVERLOAD_BACKOFF[min(attempt, len(_OVERLOAD_BACKOFF) - 1)]
                    logger.warning(
                        f"ai chat_stream: provider '{prov.get('provider')}' overloaded "
                        f"({type(e).__name__}), retry {attempt + 1}/{_OVERLOAD_RETRIES} in {wait}s"
                    )
                    time.sleep(wait)
                    continue
                # 非过载错或重试用尽 → 跳出重试循环，回退到下一个 provider
                logger.warning(
                    f"ai chat_stream: provider '{prov.get('provider')}' ({model}) failed "
                    f"({type(e).__name__}: {str(e)[:120]}); "
                    + ("trying next…" if idx + 1 < len(chain) else "no more fallbacks")
                )
                break

    raise last_err if last_err else RuntimeError("all AI providers failed")


class _StreamErr:
    __slots__ = ("exc",)

    def __init__(self, exc: Exception):
        self.exc = exc


async def chat_stream(
    messages: list[dict],
    system: str,
    max_tokens: int = 2048,
    caller: str = "chat",
    account: str | None = None,
    provider: str | None = None,
):
    """Async generator yielding typed deltas for a multi-turn conversation.

    Yields dicts {"type": "content"|"reasoning", "delta": str} (见 _stream_chain)。
    推理模型会先 yield 一批 reasoning(思考过程) 再 yield content(正文)。

    Bridges the blocking SDK stream onto the event loop via a queue so the
    FastAPI handler can `async for` over deltas without blocking the loop.

    ``account`` attributes token usage to a username for the admin console.
    ``provider`` optional preset name to lead the stream (e.g. "glm5.2" for chat).
    """
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    _DONE = object()

    def _produce():
        try:
            for delta in _stream_chain(messages, system, max_tokens, caller, account,
                                       lead=provider):
                loop.call_soon_threadsafe(queue.put_nowait, delta)
        except Exception as e:  # noqa: BLE001
            loop.call_soon_threadsafe(queue.put_nowait, _StreamErr(e))
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, _DONE)

    loop.run_in_executor(None, _produce)

    while True:
        item = await queue.get()
        if item is _DONE:
            break
        if isinstance(item, _StreamErr):
            raise item.exc
        yield item