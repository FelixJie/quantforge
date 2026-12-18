<template>
  <div class="llm-wrap">
    <!-- Header -->
    <div class="llm-header">
      <div class="page-badge">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M12 8v4l3 3"/></svg>
        LLM 配置
      </div>
      <button class="btn-reset" @click="resetStats" v-if="auth.isAdmin && !configOnly && stats.total_calls > 0">清空记录</button>
    </div>

    <!-- API 配置 -->
    <div v-if="auth.isAdmin" class="section-card config-section">
      <div class="section-title">API 配置</div>
      <div class="config-form">
        <div class="cfg-row">
          <label class="cfg-label">模型</label>
          <select class="input cfg-input cfg-select" v-model="cfgForm.provider" @change="onProviderChange">
            <option v-for="p in presets" :key="p.id" :value="p.id">{{ p.label }}（{{ p.model }}）</option>
            <option value="custom">自定义…</option>
          </select>
        </div>
        <div class="cfg-row">
          <label class="cfg-label">Base URL</label>
          <input class="input cfg-input" v-model="cfgForm.base_url" :disabled="!isCustom" placeholder="https://ark.cn-beijing.volces.com/api/coding/v3" />
        </div>
        <div class="cfg-row">
          <label class="cfg-label">API Key</label>
          <input class="input cfg-input" v-model="cfgForm.api_key" :disabled="!isCustom" type="password" placeholder="输入新的 API Key（留空保持不变）" autocomplete="new-password" />
        </div>
        <div class="cfg-row">
          <label class="cfg-label">Model</label>
          <input class="input cfg-input" v-model="cfgForm.model" :disabled="!isCustom" placeholder="Doubao-Seed-2.0-Code" />
        </div>
        <div class="cfg-row">
          <label class="cfg-label"></label>
          <span class="cfg-hint text-3">全局模型为所有调用点的最终回退；下方可按组 / 按调用点单独覆盖。</span>
        </div>

        <!-- 按调用点配置：每组一个「组默认」+ 每个调用点可单独覆盖 -->
        <details class="caller-cfg" open>
          <summary class="caller-cfg-summary">
            <span>按调用点配置</span>
            <span class="caller-cfg-count text-3">{{ overriddenCount }}/{{ callerCatalog.length }} 已自定义</span>
          </summary>
          <div class="caller-cfg-hint text-3">
            每组可设「组默认」（跟随全局 / 模块默认，或单独配）；每个调用点选「跟随」回退到组默认 / 全局，选具体模型则仅该点生效。
          </div>
          <div v-for="g in callerGroups" :key="g.key" class="caller-group">
            <div class="caller-group-head">
              <span class="caller-group-title">{{ g.name }}</span>
              <div class="group-default" v-if="g.groupField">
                <span class="group-default-lbl">组默认</span>
                <select class="input cfg-select group-default-select" v-model="groupDefaults[g.groupField]">
                  <option value="">{{ groupDefaultLabel() }}</option>
                  <option v-for="p in presets" :key="p.id" :value="p.id">{{ p.label }}（{{ p.model }}）</option>
                </select>
              </div>
            </div>
            <div class="caller-grid">
              <div v-for="c in g.items" :key="c.caller" class="caller-item">
                <label class="caller-label">
                  {{ c.label }}
                  <span v-if="callerProviders[c.caller]" class="caller-dot" title="已单独配置">●</span>
                </label>
                <select class="input cfg-select caller-select" v-model="callerProviders[c.caller]">
                  <option value="">{{ callerFollowLabel(g) }}</option>
                  <option v-for="p in presets" :key="p.id" :value="p.id">{{ p.label }}（{{ p.model }}）</option>
                </select>
              </div>
            </div>
          </div>
        </details>

        <div class="cfg-actions">
          <span class="cfg-hint text-3" v-if="cfgStatus">{{ cfgStatus }}</span>
          <span class="cfg-current text-3" v-if="cfgCurrent.model">
            当前: {{ cfgCurrent.model }} · {{ cfgCurrent.api_key }}
          </span>
          <button class="btn-primary btn-sm" @click="saveConfig" :disabled="cfgSaving">
            <span v-if="cfgSaving" class="spinner spinner-sm"></span>
            <span v-else>保存配置</span>
          </button>
        </div>
      </div>
    </div>

    <!-- 用量统计（configOnly 时隐藏：用量已并入「Token 用量」tab）-->
    <div v-if="!configOnly && stats.total_calls >= 0" class="llm-body">
      <div class="summary-row">
        <div class="sum-card">
          <div class="sum-val">{{ stats.total_calls }}</div>
          <div class="sum-lbl">总调用次数</div>
        </div>
        <div class="sum-card">
          <div class="sum-val">{{ fmtNum(stats.total_input_tokens) }}</div>
          <div class="sum-lbl">输入 Token</div>
        </div>
        <div class="sum-card">
          <div class="sum-val">{{ fmtNum(stats.total_output_tokens) }}</div>
          <div class="sum-lbl">输出 Token</div>
        </div>
        <div class="sum-card accent">
          <div class="sum-val">$ {{ stats.total_cost_usd?.toFixed(4) }}</div>
          <div class="sum-lbl">预估费用 (USD)</div>
        </div>
      </div>

      <!-- Per-caller breakdown -->
      <div class="section-card" v-if="Object.keys(stats.by_caller || {}).length">
        <div class="section-title">按调用方统计</div>
        <table class="data-table">
          <thead>
            <tr><th>调用方</th><th>次数</th><th>输入 Token</th><th>输出 Token</th><th>费用 (USD)</th></tr>
          </thead>
          <tbody>
            <tr v-for="(v, caller) in stats.by_caller" :key="caller">
              <td><span class="caller-badge">{{ caller }}</span></td>
              <td>{{ v.calls }}</td>
              <td>{{ fmtNum(v.input_tokens) }}</td>
              <td>{{ fmtNum(v.output_tokens) }}</td>
              <td class="cost-cell">$ {{ v.cost_usd?.toFixed(4) }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- Recent calls -->
      <div class="section-card" v-if="stats.recent_calls?.length">
        <div class="section-title">最近 {{ stats.recent_calls.length }} 次调用</div>
        <table class="data-table">
          <thead>
            <tr><th>时间</th><th>调用方</th><th>模型</th><th>输入</th><th>输出</th><th>费用</th></tr>
          </thead>
          <tbody>
            <tr v-for="c in [...stats.recent_calls].reverse()" :key="c.ts + c.caller">
              <td class="td-ts">{{ c.ts?.slice(11) }}</td>
              <td><span class="caller-badge sm">{{ c.caller }}</span></td>
              <td class="td-model">{{ c.model?.slice(0, 24) }}</td>
              <td>{{ c.input_tokens }}</td>
              <td>{{ c.output_tokens }}</td>
              <td class="cost-cell">$ {{ c.cost_usd?.toFixed(4) }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="stats.total_calls === 0" class="empty-state">
        <p>暂无 LLM 调用记录</p>
        <p class="empty-sub">运行 AI 选股或 YAML 策略分析后会自动记录</p>
      </div>
    </div>
    <div v-else-if="!configOnly" class="loading-msg">加载中...</div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import axios from 'axios'
import { useDialog } from '../composables/useDialog'
import { useAuthStore } from '../stores/auth'
const auth = useAuthStore()
const { confirm } = useDialog()

// configOnly：仅显示 API 配置（用量统计已并入管理后台「Token 用量」tab，避免重复）
const props = defineProps({ configOnly: { type: Boolean, default: false } })

const stats = ref({})
const cfgCurrent = ref({})
const presets = ref([])
const cfgForm = ref({ provider: 'custom', base_url: '', api_key: '', model: '' })
const cfgSaving = ref(false)
const cfgStatus = ref('')

// 按调用点配置：caller_catalog（后端目录）+ caller_providers（用户覆盖值）
const callerCatalog = ref([])
const callerProviders = ref({})
// 组默认：map_provider / reduce_provider / chat_provider（空=跟随默认/全局）
const groupDefaults = ref({ map_provider: '', reduce_provider: '', chat_provider: '' })

const isCustom = computed(() => cfgForm.value.provider === 'custom')

// group_field -> 中文名
const GF_LABELS = { map_provider: '产业链·MAP', reduce_provider: '产业链·REDUCE', chat_provider: '对话' }

// 按 group_field(有组默认) / group(无组默认) 分组；有组默认的组排前
const callerGroups = computed(() => {
  const withGf = {}, withoutGf = {}
  for (const c of callerCatalog.value) {
    if (c.group_field) (withGf[c.group_field] = withGf[c.group_field] || []).push(c)
    else (withoutGf[c.group] = withoutGf[c.group] || []).push(c)
  }
  const groups = []
  for (const [gf, items] of Object.entries(withGf)) {
    groups.push({ key: gf, name: GF_LABELS[gf] || gf, groupField: gf, items })
  }
  for (const [g, items] of Object.entries(withoutGf)) {
    groups.push({ key: 'g:' + g, name: g, groupField: null, items })
  }
  return groups
})
const overriddenCount = computed(() =>
  callerCatalog.value.filter(c => (callerProviders.value[c.caller] || '').trim()).length
)
function presetLabel(id) {
  const p = presets.value.find(x => x.id === id)
  return p ? p.label : (id || '全局')
}
function globalPresetLabel() {
  return presetLabel(cfgForm.value.provider) || cfgCurrent.value.model || '全局'
}
// 组默认 select 的「跟随」选项文案：所有组默认空=跟随全局（统一语义）
function groupDefaultLabel() {
  return '跟随全局（' + globalPresetLabel() + '）'
}
// 调用点 select 的「跟随」选项文案：有组默认->跟随组默认，否则跟随全局
function callerFollowLabel(g) {
  if (g.groupField) return '跟随组默认'
  return '跟随全局（' + globalPresetLabel() + '）'
}

async function load() {
  const res = await axios.get('/api/llm-stats/')
  stats.value = res.data
}

async function loadConfig() {
  try {
    const res = await axios.get('/api/llm-stats/config')
    cfgCurrent.value = res.data
    presets.value = res.data.presets || []
    cfgForm.value.provider = res.data.provider || 'custom'
    cfgForm.value.base_url = res.data.base_url || ''
    cfgForm.value.model = res.data.model || ''
    // 组默认（原始配置值，空=跟随默认/全局）
    groupDefaults.value = {
      map_provider: res.data.map_provider || '',
      reduce_provider: res.data.reduce_provider || '',
      chat_provider: res.data.chat_provider || '',
    }
    // 按调用点配置：初始化每个 caller 为已存覆盖值或空(=跟随)
    const cp = res.data.caller_providers || {}
    const init = {}
    for (const c of (res.data.caller_catalog || [])) {
      init[c.caller] = cp[c.caller] || ''
    }
    callerProviders.value = init
    callerCatalog.value = res.data.caller_catalog || []
    // Don't pre-fill api_key (it's masked)
  } catch {}
}

function onProviderChange() {
  const p = presets.value.find(x => x.id === cfgForm.value.provider)
  if (p) {
    // Reflect the chosen preset's values; fields stay read-only.
    cfgForm.value.base_url = p.base_url
    cfgForm.value.model = p.model
    cfgForm.value.api_key = ''
  }
}

async function saveConfig() {
  cfgSaving.value = true
  cfgStatus.value = ''
  try {
    await axios.put('/api/llm-stats/config', {
      provider: cfgForm.value.provider,
      base_url: cfgForm.value.base_url,
      api_key:  cfgForm.value.api_key,
      model:    cfgForm.value.model,
      map_provider:    groupDefaults.value.map_provider,
      reduce_provider: groupDefaults.value.reduce_provider,
      chat_provider:     groupDefaults.value.chat_provider,
      caller_providers:  callerProviders.value,
    })
    cfgStatus.value = '保存成功 ✓'
    cfgForm.value.api_key = ''
    await loadConfig()
  } catch (e) {
    cfgStatus.value = '保存失败: ' + (e.response?.data?.detail || e.message)
  }
  cfgSaving.value = false
}

async function resetStats() {
  if (!await confirm('确定要清空 LLM 调用记录吗？')) return
  await axios.delete('/api/llm-stats/')
  await load()
}

function fmtNum(n) {
  if (n == null) return '-'
  if (n >= 1000000) return (n / 1000000).toFixed(1) + 'M'
  if (n >= 1000) return (n / 1000).toFixed(1) + 'K'
  return String(n)
}

// configOnly 时不拉用量统计（已并入 Token tab），只加载 API 配置
onMounted(() => Promise.all([props.configOnly ? Promise.resolve() : load(), auth.isAdmin && loadConfig()]))
</script>

<style scoped>
.llm-wrap { padding: 20px; display: flex; flex-direction: column; gap: 16px; }
.llm-header { display: flex; align-items: center; justify-content: space-between; }
.page-badge { display: inline-flex; align-items: center; gap: 6px; background: var(--accent-dim); color: var(--accent); padding: 5px 12px; border-radius: 20px; font-size: 13px; font-weight: 600; }
.btn-reset { background: var(--bg-surface); border: 1px solid var(--border); color: var(--text-2); border-radius: var(--radius-sm); padding: 5px 12px; font-size: 12px; cursor: pointer; }

/* Config section */
.config-section { padding: 16px; }
.config-form { display: flex; flex-direction: column; gap: 12px; margin-top: 12px; }
.cfg-row { display: flex; align-items: center; gap: 12px; }
.cfg-label { width: 80px; font-size: 12px; color: var(--text-2); font-weight: 600; flex-shrink: 0; }
.cfg-input { flex: 1; max-width: 480px; }
.cfg-select { cursor: pointer; }
.cfg-input:disabled { opacity: 0.55; cursor: not-allowed; }
.cfg-actions { display: flex; align-items: center; gap: 12px; padding-left: 92px; }
.cfg-hint { font-size: 12px; }
.cfg-current { font-size: 11px; flex: 1; }
.btn-sm { padding: 5px 14px; font-size: 12px; }

/* 按调用点配置 */
.caller-cfg { margin-top: 4px; border: 1px solid var(--border); border-radius: var(--radius-sm); }
.caller-cfg-summary { display: flex; align-items: center; justify-content: space-between; cursor: pointer; padding: 10px 12px; font-size: 13px; font-weight: 600; color: var(--text-1); list-style: none; }
.caller-cfg-summary::-webkit-details-marker { display: none; }
.caller-cfg-count { font-size: 11px; font-weight: 400; }
.caller-cfg-hint { padding: 0 12px 8px; font-size: 11px; }
.caller-group { padding: 0 12px 10px; }
.caller-group-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin: 10px 0 8px; padding-bottom: 4px; border-bottom: 1px solid var(--border); }
.caller-group-title { font-size: 11px; font-weight: 700; color: var(--text-3); text-transform: uppercase; letter-spacing: 0.04em; }
.group-default { display: flex; align-items: center; gap: 6px; }
.group-default-lbl { font-size: 11px; color: var(--text-3); }
.group-default-select { min-width: 200px; font-size: 12px; }
.caller-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px 16px; }
.caller-item { display: flex; flex-direction: column; gap: 3px; }
.caller-label { font-size: 12px; color: var(--text-2); display: flex; align-items: center; gap: 4px; }
.caller-dot { color: var(--accent); font-size: 8px; }
.caller-select { width: 100%; font-size: 12px; }

.llm-body { display: flex; flex-direction: column; gap: 16px; }

.summary-row { display: flex; gap: 12px; flex-wrap: wrap; }
.sum-card { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-md); padding: 16px 22px; min-width: 130px; }
.sum-card.accent .sum-val { color: var(--accent); }
.sum-val { font-size: 24px; font-weight: 700; color: var(--text-1); }
.sum-lbl { font-size: 11px; color: var(--text-3); margin-top: 3px; }

.section-card { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-md); padding: 16px; }
.section-title { font-size: 11px; font-weight: 700; color: var(--text-3); text-transform: uppercase; letter-spacing: 0.05em; margin-bottom: 12px; }

.data-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.data-table th { color: var(--text-3); font-weight: 600; text-align: left; padding: 6px 10px; border-bottom: 1px solid var(--border); font-size: 11px; }
.data-table td { padding: 8px 10px; border-bottom: 1px solid var(--border); color: var(--text-1); }
.data-table tr:last-child td { border-bottom: none; }
.caller-badge { background: var(--accent-dim); color: var(--accent); padding: 2px 8px; border-radius: 10px; font-size: 12px; font-weight: 600; }
.caller-badge.sm { font-size: 11px; padding: 1px 6px; }
.cost-cell { font-weight: 600; color: var(--accent); }
.td-ts { font-size: 12px; color: var(--text-3); font-family: var(--font-mono); }
.td-model { font-size: 11px; color: var(--text-2); }

.empty-state { padding: 48px; text-align: center; color: var(--text-2); }
.empty-sub { font-size: 12px; color: var(--text-3); margin-top: 6px; }
.loading-msg { padding: 40px; text-align: center; color: var(--text-3); }

@media (max-width: 768px) {
  .llm-wrap { padding: 12px; gap: 12px; }
  .llm-header { flex-wrap: wrap; gap: 10px; }
  .section-card { padding: 12px; overflow-x: auto; -webkit-overflow-scrolling: touch; }
  .section-card .data-table { min-width: 460px; }

  /* 配置表单：纵向堆叠，输入框撑满 */
  .cfg-row { flex-direction: column; align-items: stretch; gap: 4px; }
  .cfg-label { width: auto; }
  .cfg-actions { padding-left: 0; flex-wrap: wrap; }
  .cfg-input { max-width: none; min-width: 0; }
  .caller-group-head { flex-wrap: wrap; }
  .group-default-select { min-width: 0; flex: 1; }
  .caller-grid { grid-template-columns: 1fr; }
}
</style>
