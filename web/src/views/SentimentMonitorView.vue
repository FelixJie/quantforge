<template>
  <div class="sm-view">
    <div class="qf-page-head">
      <div>
        <div class="qf-title">舆情监测 <span class="qf-en">Sentiment Radar</span></div>
        <p class="qf-desc">
          分主体净情感温度计：净情感 = 正面占比 − 负面占比。散户（股吧热帖）／机构（券商研报评级+调研纪要）／
          自媒体（股吧博主+公众号圈帖）三条情绪线分开看——谁在转暖、谁在转冷、有无情绪背离（如散户冷机构热）。
          每日 16:40 采集，窗口对比上一周期。
        </p>
      </div>
    </div>

    <!-- 工具栏 -->
    <div class="toolbar">
      <div class="view-tabs">
        <button v-for="o in objects" :key="o.key"
                :class="['view-tab', obj === o.key ? 'active' : '']"
                @click="switchObj(o.key)">{{ o.label }}</button>
      </div>
      <div class="toolbar-right">
        <select v-model="days" class="sort-select" title="对比窗口">
          <option :value="7">近7天 vs 前7天</option>
          <option :value="14">近14天 vs 前14天</option>
          <option :value="3">近3天 vs 前3天</option>
        </select>
        <button class="btn-ghost btn-sm" :disabled="loading" @click="load()">
          {{ loading ? '加载中…' : '刷新' }}
        </button>
      </div>
    </div>

    <!-- 加载/空态 -->
    <div v-if="loading && !data" class="state-box">正在读取舆情快照…</div>
    <div v-else-if="error" class="state-box err">{{ error }}</div>
    <div v-else-if="!data?.ok" class="state-box">
      {{ data?.reason || '暂无快照数据，等待每日 16:40 自动采集（或联系管理员手动触发）' }}
    </div>

    <template v-if="data?.ok">
      <!-- 三主体卡片 -->
      <div class="cards-row">
        <div v-for="s in SUBJECTS" :key="s.key" class="subj-card" :class="s.key">
          <div class="sc-head">
            <span class="sc-icon" v-html="s.icon"></span>
            <span class="sc-name">{{ data.current[s.key].label }}</span>
            <span class="sc-src" :title="s.tip">{{ s.src }}</span>
          </div>
          <div class="sc-main">
            <span class="sc-net" :class="netClass(data.current[s.key].net)">
              {{ fmtNet(data.current[s.key].net) }}
            </span>
            <div class="sc-delta">
              <template v-if="hasPrev">
                <span class="sc-prev">上期 {{ fmtNet(data.prev[s.key].net) }}</span>
                <span class="sc-chg" :class="deltaClass(data.delta[s.key])">
                  {{ fmtDelta(data.delta[s.key]) }}
                </span>
              </template>
              <span v-else class="sc-prev">历史积累中，暂无上期对比</span>
            </div>
          </div>
          <div class="sc-bar">
            <div class="seg pos" :style="{ width: segW(data.current[s.key], 'pos') }"></div>
            <div class="seg neu" :style="{ width: segW(data.current[s.key], 'neu') }"></div>
            <div class="seg neg" :style="{ width: segW(data.current[s.key], 'neg') }"></div>
          </div>
          <div class="sc-legend">
            <span><i class="dot pos"></i>正面 {{ data.current[s.key].pos }}</span>
            <span><i class="dot neu"></i>中性 {{ data.current[s.key].neu }}</span>
            <span><i class="dot neg"></i>负面 {{ data.current[s.key].neg }}</span>
            <span class="sc-samples">样本 {{ data.current[s.key].samples }}</span>
          </div>
        </div>
      </div>

      <!-- AI 解读 -->
      <div v-if="data.ai_view" class="ai-card">
        <span class="ai-tag">AI 解读</span>
        <span class="ai-text">{{ data.ai_view }}</span>
      </div>

      <!-- 趋势图 -->
      <div class="chart-card">
        <div class="cc-head">
          <span class="cc-title">{{ data.label }} · 三主体净情感走势</span>
          <span class="cc-sub">0 为中性基准，线上方偏多、下方偏空</span>
        </div>
        <v-chart v-if="chartOption" :option="chartOption" class="chart" autoresize />
        <div v-else class="state-box">暂无足够天数的历史快照</div>
      </div>

      <!-- 代表性样本 -->
        <!-- 情绪 × 大盘 -->
      <div class="chart-card">
        <div class="cc-head">
          <span class="cc-title">情绪 × 大盘</span>
          <span class="cc-sub">三主体净情感与指数涨跌逐日对照, AI 分析共振/背离/领先滞后</span>
          <select v-model="relIndex" class="sort-select rel-select" @change="loadRelation()">
            <option value="sse">上证指数</option>
            <option value="csi300">沪深300</option>
            <option value="chinext">创业板指</option>
          </select>
          <button class="btn-ghost btn-sm" :disabled="relLoading" @click="loadRelation(true)">
            {{ relLoading ? '分析中…' : '重新分析' }}
          </button>
        </div>
        <div v-if="relLoading && !rel?.ok" class="state-box">AI 正在对照分析情绪与大盘的关系…</div>
        <template v-else-if="rel?.ok">
          <v-chart v-if="relChartOption" :option="relChartOption" class="chart rel-chart" autoresize />
          <div class="ai-card rel-ai">
            <span class="ai-tag">AI 分析</span>
            <span class="ai-text">{{ rel.text }}</span>
          </div>
          <div class="rel-meta">
            基于 {{ rel.days }} 个交易日 · {{ rel.index_label }} · 生成于 {{ rel.generated_at }}{{ rel.cached ? '（缓存）' : '' }}
          </div>
        </template>
        <div v-else class="state-box">{{ rel?.reason || '暂无数据, 可稍后重试' }}</div>
      </div>

    <div class="samples-card">
        <div class="cc-head">
          <span class="cc-title">本期代表性言论（{{ data.label }}）</span>
          <span class="cc-sub">正面/负面各取 top3，直接感受情绪原声</span>
        </div>
        <div class="samples-grid">
          <div v-for="s in SUBJECTS" :key="s.key" class="sample-col">
            <div class="sample-col-title">{{ data.current[s.key].label }}</div>
            <template v-if="sampleTitles(s.key)">
              <div v-for="(t, i) in sampleTitles(s.key).pos" :key="'p'+i" class="sample-item pos">
                <span class="si-tag">正</span>{{ t }}
              </div>
              <div v-for="(t, i) in sampleTitles(s.key).neg" :key="'n'+i" class="sample-item neg">
                <span class="si-tag">负</span>{{ t }}
              </div>
            </template>
            <div v-else class="sample-empty">本期暂无样本</div>
          </div>
        </div>
      </div>

      <!-- 状态条 -->
      <div class="meta-bar">
        <span>数据截至 {{ data.anchor }}</span>
        <template v-if="status?.first_date">
          <span class="dot">·</span>
          <span>历史自 {{ status.first_date }}（{{ status.snapshot_days }} 天快照）</span>
        </template>
        <template v-if="status?.collect_at">
          <span class="dot">·</span>
          <span class="text-dim">每日 {{ status.collect_at }} 自动采集</span>
        </template>
        <template v-if="!hasPrev">
          <span class="dot">·</span>
          <span class="text-dim">上期对比需积累两倍窗口天数</span>
        </template>
      </div>
    </template>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, watch } from 'vue'
import axios from 'axios'
import VChart from '../charts'

// 主体图标（内联 svg，与全局 icons 同风格）
const ICONS = {
  retail: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>`,
  institution: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 21h18"/><path d="M5 21V7l7-4 7 4v14"/><path d="M9 21v-6h6v6"/></svg>`,
  media: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 11a9 9 0 0 1 9 9"/><path d="M4 4a16 16 0 0 1 16 16"/><circle cx="5" cy="19" r="1"/></svg>`,
}

const objects = ref([{ key: 'market', label: '大盘' }])
const obj = ref('market')
const days = ref(7)
const data = ref(null)
const status = ref(null)
const loading = ref(false)
const error = ref('')

const SUBJECTS = [
  { key: 'retail', src: '股吧热帖', icon: ICONS.retail,
    tip: '东财股吧板块人气股当日热帖（纯散户帖，AI 批量情感打分）' },
  { key: 'institution', src: '研报+调研', icon: ICONS.institution,
    tip: '券商研报评级（买入/增持=正面，卖出=负面）+ 知识星球机构调研纪要' },
  { key: 'media', src: '博主+公众号', icon: ICONS.media,
    tip: '股吧自媒体博主帖 + 纷传公众号圈帖子（AI 批量情感打分）' },
]

const hasPrev = computed(() =>
  data.value?.ok && Object.values(data.value.prev || {}).some(s => (s.samples || 0) > 0))

function netClass(net) { return net > 0.05 ? 'up' : net < -0.05 ? 'down' : 'flat' }
function deltaClass(d) { return d > 0.05 ? 'up' : d < -0.05 ? 'down' : 'flat' }
function fmtNet(v) { return (v >= 0 ? '+' : '') + Number(v).toFixed(1) + '%' }
function fmtDelta(d) {
  const sign = d > 0 ? '↑' : d < 0 ? '↓' : '→'
  return `${sign}${Math.abs(d).toFixed(1)}pct`
}
function segW(s, k) {
  const total = (s.pos || 0) + (s.neg || 0) + (s.neu || 0)
  return (total ? (s[k] / total) * 100 : 0) + '%'
}
function sampleTitles(key) { return (data.value?.samples || {})[key] }

const chartOption = computed(() => {
  const series = data.value?.series || []
  if (series.length < 2) return null
  const names = { retail: '散户', institution: '机构', media: '自媒体' }
  const colors = { retail: '#38bdf8', institution: '#f59e0b', media: '#a78bfa' }
  return {
    backgroundColor: 'transparent',
    grid: { left: 44, right: 16, top: 30, bottom: 26 },
    tooltip: {
      trigger: 'axis',
      valueFormatter: v => (v == null ? '-' : (v >= 0 ? '+' : '') + v.toFixed(1) + '%'),
    },
    legend: { top: 0, right: 0, textStyle: { fontSize: 10 }, itemWidth: 14, itemHeight: 8,
              data: Object.values(names) },
    xAxis: {
      type: 'category', data: series.map(p => p.date), boundaryGap: false,
      axisLabel: { fontSize: 9, color: '#94a3b8', formatter: v => (v || '').slice(5) },
      axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
    },
    yAxis: {
      type: 'value', name: '净情感%',
      nameTextStyle: { fontSize: 9, color: '#94a3b8' },
      axisLabel: { fontSize: 9, color: '#94a3b8',
                   formatter: v => (v > 0 ? '+' : '') + v + '%' },
      splitLine: { lineStyle: { color: 'rgba(148,163,184,0.12)' } },
    },
    series: Object.keys(names).map(k => ({
      name: names[k], type: 'line', smooth: true, symbol: 'circle', symbolSize: 4,
      connectNulls: true,
      lineStyle: { width: 1.6, color: colors[k] },
      itemStyle: { color: colors[k] },
      data: series.map(p => (p[k] == null ? null : p[k])),
      markLine: k === 'retail' ? {
        symbol: 'none', silent: true,
        lineStyle: { type: 'dashed', color: 'rgba(148,163,184,0.5)', width: 1 },
        label: { show: false },
        data: [{ yAxis: 0 }],
      } : undefined,
    })),
  }
})

async function loadObjects() {
  try {
    const res = await axios.get('/api/sentiment-monitor/objects')
    if (res.data?.objects?.length) objects.value = res.data.objects
  } catch { /* 用默认大盘 */ }
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await axios.get('/api/sentiment-monitor/overview',
      { params: { object: obj.value, days: days.value } })
    data.value = res.data
    if (res.data?.ok) {
      const h = await axios.get('/api/sentiment-monitor/history',
        { params: { object: obj.value, days: 90 } })
      data.value.series = h.data?.series || []
    }
  } catch (e) {
    error.value = e.response?.data?.detail || '舆情数据获取失败'
  }
  loading.value = false
}

async function loadStatus() {
  try {
    const res = await axios.get('/api/sentiment-monitor/status')
    status.value = res.data
  } catch { /* 状态条 best-effort */ }
}

// ── 情绪 × 大盘 AI 关系分析 ──
const relIndex = ref('sse')
const rel = ref(null)
const relLoading = ref(false)
let relSeq = 0

async function loadRelation(force = false) {
  const seq = ++relSeq
  relLoading.value = true
  try {
    const res = await axios.get('/api/sentiment-monitor/ai-relation',
      { params: { index: relIndex.value, days: 25, refresh: force ? 1 : 0 } })
    if (seq === relSeq) rel.value = res.data
  } catch (e) {
    if (seq === relSeq) rel.value = { ok: false, reason: e.response?.data?.detail || 'AI 分析获取失败' }
  }
  relLoading.value = false
}

const relChartOption = computed(() => {
  const series = rel.value?.series || []
  if (series.length < 2) return null
  const names = { retail: '散户', institution: '机构', media: '自媒体' }
  const colors = { retail: '#38bdf8', institution: '#f59e0b', media: '#a78bfa' }
  return {
    backgroundColor: 'transparent',
    grid: { left: 44, right: 48, top: 30, bottom: 26 },
    tooltip: {
      trigger: 'axis',
      valueFormatter: v => (v == null ? '-' : (v >= 0 ? '+' : '') + v.toFixed(1) + '%'),
    },
    legend: { top: 0, right: 0, textStyle: { fontSize: 10 }, itemWidth: 14, itemHeight: 8,
              data: [...Object.values(names), '指数涨跌'] },
    xAxis: {
      type: 'category', data: series.map(p => p.date), boundaryGap: false,
      axisLabel: { fontSize: 9, color: '#94a3b8', formatter: v => (v || '').slice(5) },
      axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
    },
    yAxis: [
      { type: 'value', name: '净情感%', nameTextStyle: { fontSize: 9, color: '#94a3b8' },
        axisLabel: { fontSize: 9, color: '#94a3b8', formatter: v => (v > 0 ? '+' : '') + v + '%' },
        splitLine: { lineStyle: { color: 'rgba(148,163,184,0.12)' } } },
      { type: 'value', name: '涨跌%', position: 'right', nameTextStyle: { fontSize: 9, color: '#94a3b8' },
        axisLabel: { fontSize: 9, color: '#94a3b8', formatter: v => (v > 0 ? '+' : '') + v + '%' },
        splitLine: { show: false } },
    ],
    series: [
      ...Object.keys(names).map(k => ({
        name: names[k], type: 'line', smooth: true, symbol: 'circle', symbolSize: 4,
        connectNulls: true,
        lineStyle: { width: 1.6, color: colors[k] },
        itemStyle: { color: colors[k] },
        data: series.map(p => (p[k] == null ? null : p[k])),
      })),
      { name: '指数涨跌', type: 'bar', yAxisIndex: 1, barWidth: '42%',
        data: series.map(p => p.index_pct),
        itemStyle: { color: p => (p && p.value >= 0) ? 'rgba(248,113,113,0.40)' : 'rgba(52,211,153,0.40)' } },
    ],
  }
})

function switchObj(k) { obj.value = k }

onMounted(async () => {
  await loadObjects()
  await Promise.all([load(), loadStatus(), loadRelation()])
})
watch(days, () => load())
</script>

<style scoped>
.sm-view { padding: 18px 22px; display: flex; flex-direction: column; gap: 14px; max-width: 1400px; margin: 0 auto; }
.page-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.page-h2 { font-size: 18px; font-weight: 700; color: var(--text-1); margin: 0; }
.page-sub { font-size: 12.5px; color: var(--text-3); margin: 4px 0 0; line-height: 1.6; max-width: 880px; }

.toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.view-tabs { display: flex; gap: 4px; flex-wrap: wrap; }
.view-tab { padding: 5px 12px; font-size: 12px; border: 1px solid var(--border-1); border-radius: 8px;
  background: transparent; color: var(--text-2); cursor: pointer; transition: all .15s; }
.view-tab:hover { border-color: var(--accent-1, #3b82f6); color: var(--text-1); }
.view-tab.active { background: var(--accent-1, #3b82f6); border-color: var(--accent-1, #3b82f6); color: #fff; }
.toolbar-right { display: flex; gap: 8px; align-items: center; }
.sort-select { padding: 5px 8px; font-size: 12px; border: 1px solid var(--border-1); border-radius: 8px;
  background: var(--bg-2, var(--text-1)); color: var(--text-2); }

.state-box { padding: 26px; text-align: center; font-size: 13px; color: var(--text-3);
  border: 1px dashed var(--border-1); border-radius: 12px; }
.state-box.err { color: #f87171; border-color: rgba(248,113,113,0.4); }

/* ── 三主体卡片 ── */
.cards-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px; }
.subj-card { border: 1px solid var(--border-1); border-radius: 12px; padding: 14px 16px;
  background: var(--bg-1, #0f172a); display: flex; flex-direction: column; gap: 10px;
  position: relative; overflow: hidden; }
.subj-card::before { content: ''; position: absolute; inset: 0 auto 0 0; width: 3px; }
.subj-card.retail::before { background: #38bdf8; }
.subj-card.institution::before { background: #f59e0b; }
.subj-card.media::before { background: #a78bfa; }
.sc-head { display: flex; align-items: center; gap: 7px; }
.sc-icon { display: inline-flex; color: var(--text-3); }
.subj-card.retail .sc-icon { color: #38bdf8; }
.subj-card.institution .sc-icon { color: #f59e0b; }
.subj-card.media .sc-icon { color: #a78bfa; }
.sc-name { font-size: 13.5px; font-weight: 700; color: var(--text-1); }
.sc-src { font-size: 11px; color: var(--text-3); cursor: help; border-bottom: 1px dotted var(--text-3); }
.sc-main { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
.sc-net { font-size: 30px; font-weight: 800; letter-spacing: -0.5px; }
.sc-net.up { color: #f87171; }
.sc-net.down { color: #34d399; }
.sc-net.flat { color: var(--text-3); }
.sc-delta { display: flex; flex-direction: column; align-items: flex-end; gap: 2px; }
.sc-prev { font-size: 11px; color: var(--text-3); }
.sc-chg { font-size: 13px; font-weight: 700; }
.sc-chg.up { color: #f87171; }
.sc-chg.down { color: #34d399; }
.sc-chg.flat { color: var(--text-3); }
.sc-bar { display: flex; height: 8px; border-radius: 4px; overflow: hidden; background: var(--bg-2, var(--text-1)); }
.seg.pos { background: #f87171; }
.seg.neu { background: var(--text-2); }
.seg.neg { background: #34d399; }
.sc-legend { display: flex; gap: 10px; font-size: 11px; color: var(--text-3); flex-wrap: wrap; }
.sc-legend .dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 3px; }
.dot.pos { background: #f87171; }
.dot.neu { background: var(--text-2); }
.dot.neg { background: #34d399; }
.sc-samples { margin-left: auto; color: var(--text-3); }

/* ── AI 解读 ── */
.ai-card { display: flex; gap: 10px; align-items: flex-start; border: 1px solid rgba(59,130,246,0.25);
  background: rgba(59,130,246,0.06); border-radius: 12px; padding: 12px 14px; }
.ai-tag { flex-shrink: 0; font-size: 11px; font-weight: 700; color: #60a5fa;
  border: 1px solid rgba(96,165,250,0.4); border-radius: 6px; padding: 2px 7px; }
.ai-text { font-size: 12.5px; color: var(--text-2); line-height: 1.7; }

/* ── 图表/样本卡 ── */
.chart-card, .samples-card { border: 1px solid var(--border-1); border-radius: 12px;
  padding: 14px 16px; background: var(--bg-1, #0f172a); }
.cc-head { display: flex; align-items: baseline; gap: 10px; margin-bottom: 10px; flex-wrap: wrap; }
.cc-title { font-size: 13.5px; font-weight: 700; color: var(--text-1); }
.cc-sub { font-size: 11px; color: var(--text-3); }
.chart { height: 300px; width: 100%; }

.samples-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px; }
.sample-col-title { font-size: 12.5px; font-weight: 700; color: var(--text-2); margin-bottom: 8px; }
.sample-item { display: flex; gap: 7px; font-size: 12px; line-height: 1.5; padding: 6px 8px;
  border-radius: 8px; margin-bottom: 5px; color: var(--text-2); }
.sample-item.pos { background: rgba(248,113,113,0.07); }
.sample-item.neg { background: rgba(52,211,153,0.07); }
.si-tag { flex-shrink: 0; font-size: 10px; font-weight: 700; width: 16px; height: 16px;
  border-radius: 4px; display: inline-flex; align-items: center; justify-content: center; margin-top: 1px; }
.sample-item.pos .si-tag { color: #f87171; background: rgba(248,113,113,0.15); }
.sample-item.neg .si-tag { color: #34d399; background: rgba(52,211,153,0.15); }
.sample-empty { font-size: 12px; color: var(--text-3); padding: 8px; }

/* ── 状态条 ── */
/* ── 情绪×大盘 ── */
.rel-select { margin-left: auto; }
.rel-chart { height: 280px; }
.rel-ai { margin-top: 10px; }
.rel-meta { font-size: 11px; color: var(--text-3); margin-top: 8px; }

.meta-bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  font-size: 11.5px; color: var(--text-3); }
.meta-bar .dot { opacity: 0.5; }
.text-dim { opacity: 0.75; }

@media (max-width: 768px) {
  .sm-view { padding: 12px; }
  .sc-net { font-size: 24px; }
  .chart { height: 240px; }
}
</style>
