<template>
  <div class="bt-view">

    <!-- ── Config card ─────────────────────────────────────────────────── -->
    <div class="cfg-card card">
      <div class="cfg-grid">

        <!-- Strategy -->
        <div class="cfg-col">
          <div class="cfg-label">策略</div>
          <select class="select-base" v-model="form.strategy">
            <option disabled value="">请选择可回测策略</option>
            <option v-for="s in strategies" :key="s.name" :value="s.name">
              {{ s.display_name || s.name }}
            </option>
          </select>
          <div v-if="selectedStrategy" class="strategy-meta">
            <span :class="['badge', catBadge(selectedStrategy.category)]">{{ selectedStrategy.category_label }}</span>
            <span class="meta-txt">{{ selectedStrategy.execution_display || selectedStrategy.suitable }}</span>
          </div>
        </div>

        <!-- Symbol search -->
        <div class="cfg-col cfg-col-wide" ref="pickerRef">
          <div class="cfg-label">股票标的</div>
          <div class="sym-box" @click="focusInput">
            <span v-for="sym in symbolList" :key="sym" class="sym-tag">
              <b>{{ sym }}</b>
              <span v-if="nameMap[sym]" class="sym-name">{{ nameMap[sym] }}</span>
              <button class="tag-x" @click.stop="removeSymbol(sym)">×</button>
            </span>
            <input
              ref="symInput"
              class="sym-input"
              v-model="symQ"
              placeholder="输入代码或名称搜索…"
              @input="onInput"
              @focus="showDrop = true"
              @keydown.enter.prevent="pickFirst"
              @keydown.escape="closeDrop"
            />
          </div>
          <!-- dropdown -->
          <div v-if="showDrop && (dropItems.length || (!symQ.trim() && (recentItems.length || watchItems.length)))" class="sym-drop">
            <!-- Recent AI picks (when no query) -->
            <template v-if="!symQ.trim() && recentItems.length">
              <div class="drop-section-label">
                <span>最近AI推荐</span>
                <span class="drop-action" @mousedown.prevent="addAllRecent">全部加入</span>
              </div>
              <div
                v-for="item in recentItems" :key="item.code + item.date"
                :class="['drop-row', isPicked(item.code) && 'picked']"
                @mousedown.prevent="pickItem(item)"
              >
                <span class="dr-code">{{ item.code }}</span>
                <span class="dr-name">{{ item.name }}</span>
                <span class="dr-date">{{ item.date }}</span>
                <span class="dr-tag ai-tag">AI精选</span>
              </div>
            </template>
            <!-- My watchlist (when no query, logged in) -->
            <template v-if="!symQ.trim() && watchItems.length">
              <div class="drop-section-label">
                <span>我的自选 ({{ watchItems.length }})</span>
                <span class="drop-action" @mousedown.prevent="addAllWatch">全部加入</span>
              </div>
              <div
                v-for="item in watchItems" :key="'wl' + item.code"
                :class="['drop-row', isPicked(item.code) && 'picked']"
                @mousedown.prevent="pickItem(item)"
              >
                <span class="dr-code">{{ item.code }}</span>
                <span class="dr-name">{{ item.name }}</span>
                <span v-if="item.hasData" class="dr-tag">本地</span>
                <span class="dr-mkt">{{ item.mkt }}</span>
              </div>
            </template>
            <!-- Search results (when typing) -->
            <template v-if="symQ.trim()">
              <div
                v-for="item in dropItems" :key="item.code"
                class="drop-row"
                @mousedown.prevent="pickItem(item)"
              >
                <span class="dr-code">{{ item.code }}</span>
                <span class="dr-name">{{ item.name }}</span>
                <span v-if="item.hasData" class="dr-tag">本地</span>
                <span class="dr-mkt">{{ item.mkt }}</span>
              </div>
            </template>
          </div>
        </div>

        <!-- Date range -->
        <div class="cfg-col">
          <div class="cfg-label">时间区间</div>
          <div class="preset-row">
            <button v-for="p in presets" :key="p.l"
              :class="['pre-chip', activePreset===p.l && 'active']"
              @click="applyPreset(p)">{{ p.l }}</button>
          </div>
          <div class="date-row">
            <input type="date" class="input date-in" v-model="form.start" @change="activePreset=''" />
            <span class="date-dash">—</span>
            <input type="date" class="input date-in" v-model="form.end" @change="activePreset=''" />
          </div>
        </div>

        <!-- Capital -->
        <div class="cfg-col">
          <div class="cfg-label">初始资金</div>
          <div class="cap-row">
            <input type="number" class="input" v-model.number="form.capital" style="flex:1;min-width:0" />
            <span class="cap-unit">元</span>
          </div>
          <label class="risk-toggle">
            <input type="checkbox" v-model="form.enable_risk" />
            <span>启用风控</span>
          </label>
        </div>

        <!-- Run -->
        <div class="cfg-col cfg-run">
          <button class="btn-primary run-btn" @click="run" :disabled="running || !selectedStrategy || !symbolList.length">
            <span v-if="running" class="spinner spinner-sm"></span>
            <svg v-else width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>
            {{ running ? '运行中…' : '运行回测' }}
          </button>
          <div v-if="job" class="job-meta">
            <span :class="['badge', stBadge(job.status)]">{{ stLabel(job.status) }}</span>
          </div>
        </div>

      </div>
    </div>

    <div v-if="strategyNote" role="status" class="text-2">{{ strategyNote }}</div>
    <div v-if="symbolList.length > 1 || route.query.symbol || route.query.symbols" class="text-2">
      对选定股票逐只独立回测，每只使用相同的初始资金。结果仅反映所选交易策略在这些股票上的历史表现，未还原历史选股过程。
    </div>
    <div v-if="runs.length" class="batch card">
      <div class="batch-title">
        <b>{{ snapshot.label }} · {{ snapshot.start }} 至 {{ snapshot.end }}</b>
        <span>已结束 {{ runs.filter(r => ['done','error'].includes(r.status)).length }} / {{ runs.length }}</span>
        <button v-if="running && runs.length > 1" class="btn-ghost" @click="stop">停止后续回测</button>
      </div>
      <template v-if="runs.length > 1">
        <div class="batch-row text-3"><span>股票</span><span>总收益</span><span>最大回撤</span><span>成交</span><span>状态</span></div>
        <button v-for="(row,index) in runs" :key="row.symbol" class="batch-row" :aria-pressed="index===selected" @click="selected=index">
          <span>{{ row.symbol }} {{ nameMap[row.symbol] }}</span>
          <span :class="row.summary?.total_return > 0 ? 'pos' : row.summary?.total_return < 0 ? 'neg' : ''">{{ pct(row.summary?.total_return) }}</span>
          <span>{{ pct(row.summary?.max_drawdown) }}</span>
          <span>{{ row.trade_count ?? '—' }}</span>
          <span>{{ stLabel(row.status) }}</span>
        </button>
      </template>
    </div>
    <!-- ── Results ────────────────────────────────────────────────────── -->

    <!-- Empty -->
    <div v-if="!job && !running" class="empty-card card">
      <svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
      <p>选择策略和股票，点击运行回测</p>
      <p class="empty-sub">支持全部内置策略，缺少数据时自动下载</p>
    </div>

    <template v-if="job">

      <!-- Metrics -->
      <div v-if="job.summary" class="metrics-row">
        <div class="mc" v-for="m in metrics" :key="m.label">
          <div class="mc-val" :class="m.cls">{{ m.value }}</div>
          <div class="mc-lbl">{{ m.label }}</div>
        </div>
      </div>

      <!-- K-line + signals -->
      <div v-if="klineOpt" class="card chart-wrap">
        <div class="chart-hd">
          <span class="chart-title">{{ job.symbol }} · K线 + 交易信号</span>
          <div class="chart-legend">
            <span class="leg"><i class="leg-dot" style="background:#dc2626"></i>开仓买入</span>
            <span class="leg"><i class="leg-dot" style="background:#16a34a"></i>平仓卖出</span>
          </div>
        </div>
        <v-chart :option="klineOpt" autoresize class="kline-chart" />
      </div>

      <!-- Equity -->
      <div v-if="equityOpt" class="card chart-wrap">
        <div class="chart-hd">
          <span class="chart-title">净值曲线</span>
          <span class="chart-sub">初始 ¥{{ snapshot.capital.toLocaleString() }}</span>
        </div>
        <v-chart :option="equityOpt" autoresize style="height:180px" />
      </div>

      <!-- Loading -->
      <div v-if="isRunning" class="card info-row">
        <span class="spinner"></span>
        <span class="text-2">{{ job.symbol }} · {{ stLabel(job.status) }}…</span>
      </div>

      <!-- Report -->
      <div v-if="job.status==='done' && job.has_report" class="card info-row">
        <a :href="`/api/backtest/report/${job.job_id}`" target="_blank" rel="noopener" class="report-link">
          查看完整回测报告（含月度热力图）→
        </a>
      </div>

      <!-- Error -->
      <div v-if="job.status==='error'" class="err-box">
        <div class="err-msg">{{ job.error }}</div>

      </div>

    </template>
  </div>
</template>

<script setup>
import VChart from '../charts'
import { ref, computed, onMounted, onUnmounted, nextTick } from 'vue'
import { backtestRequest, querySymbols, runOne } from '../utils/backtest'
import { cnDate } from '../utils/research'
import { useRoute } from 'vue-router'
import axios from 'axios'
import { useWatchlistStore } from '../stores/watchlist'
import { useDialog } from '../composables/useDialog'
const { alert } = useDialog()

const route = useRoute()
const wlStore = useWatchlistStore()

// ── State ─────────────────────────────────────────────────────────────────────
const strategies  = ref([])
const running     = ref(false)
const strategyNote = ref('')
const runs = ref([])
const selected = ref(0)
const snapshot = ref(null)
const job = computed(() => runs.value[selected.value])
let controller
const activePreset = ref('1Y')


const symbolList = ref(querySymbols(route.query))
const symQ        = ref('')
const nameMap     = ref({})
const localSyms   = ref(new Set())
const recentItems = ref([])   // recent AI-recommended stocks
const watchItems = computed(() =>        // 我的自选快捷填入（复用 watchlist store）
  wlStore.watchlist.map(s => ({
    code: s.code, name: s.name || s.code,
    hasData: localSyms.value.has(s.code),
    mkt: inferMkt(s.code),
  }))
)
const showDrop    = ref(false)
const symInput    = ref(null)
const pickerRef   = ref(null)

const form = ref({ strategy: '', start: '', end: '', capital: 1000000, enable_risk: false })

const presets = [
  { l: '1M', m: 1 }, { l: '3M', m: 3 }, { l: '6M', m: 6 },
  { l: '1Y', m: 12 }, { l: '2Y', m: 24 }, { l: '3Y', m: 36 },
]

// ── Dropdown ──────────────────────────────────────────────────────────────────
function inferMkt(c) {
  if (c.startsWith('6')) return 'SSE'
  if (c.startsWith('0') || c.startsWith('3')) return 'SZSE'
  if (c.startsWith('8') || c.startsWith('4')) return 'BSE'
  return ''
}

const dropItems = computed(() => {
  const q = symQ.value.trim().toLowerCase()
  if (!q) return []
  const out = []
  for (const [code, name] of Object.entries(nameMap.value)) {
    if (code.startsWith(q) || name.toLowerCase().includes(q)) {
      out.push({ code, name, hasData: localSyms.value.has(code), mkt: inferMkt(code) })
      if (out.length >= 10) break
    }
  }
  return out
})

function onInput() { showDrop.value = true }
function closeDrop() { showDrop.value = false; symQ.value = '' }
function focusInput() { nextTick(() => symInput.value?.focus()) }

function pickItem(item) {
  if (!symbolList.value.includes(item.code)) symbolList.value.push(item.code)
  symQ.value = ''; showDrop.value = false
  nextTick(() => symInput.value?.focus())
}

const isPicked = (code) => symbolList.value.includes(code)

function addAllRecent() {
  for (const it of recentItems.value)
    if (!symbolList.value.includes(it.code)) symbolList.value.push(it.code)
  symQ.value = ''; showDrop.value = false
  nextTick(() => symInput.value?.focus())
}

function addAllWatch() {
  for (const it of watchItems.value)
    if (!symbolList.value.includes(it.code)) symbolList.value.push(it.code)
  symQ.value = ''; showDrop.value = false
  nextTick(() => symInput.value?.focus())
}

function pickFirst() {
  const q = symQ.value.trim()
  if (!q) return
  if (/^\d+$/.test(q)) { pickItem({ code: q, name: nameMap.value[q] || q }); return }
  if (dropItems.value.length) pickItem(dropItems.value[0])
}

function removeSymbol(s) { symbolList.value = symbolList.value.filter(x => x !== s) }

function onDocClick(e) {
  if (!pickerRef.value?.contains(e.target)) showDrop.value = false
}

// ── Form ──────────────────────────────────────────────────────────────────────
function applyPreset(p) {
  const end = new Date(), start = new Date()
  start.setMonth(start.getMonth() - p.m)
  form.value.start = cnDate(start)
  form.value.end   = cnDate(end)
  activePreset.value = p.l
}

const selectedStrategy = computed(() => strategies.value.find(s => s.name === form.value.strategy))
const isRunning = computed(() => ['queued', 'running', 'downloading'].includes(job.value?.status))

// ── Metrics ───────────────────────────────────────────────────────────────────
const pct = v => v != null ? (v * 100).toFixed(2) + '%' : '—'
const metrics = computed(() => {
  const s = job.value?.summary
  if (!s) return []
  return [
    { label: '总收益率', value: pct(s.total_return),  cls: s.total_return >= 0 ? 'pos' : 'neg' },
    { label: '最大回撤', value: pct(s.max_drawdown),  cls: 'neg' },
    { label: '夏普比率', value: s.sharpe_ratio?.toFixed(2) ?? '-', cls: '' },
    { label: '胜率',     value: job.value.round_trips?.length ? pct(s.win_rate) : '—',      cls: '' },
    { label: '交易次数', value: job.value.trade_count ?? '-', cls: '' },
    { label: '最终净值', value: '¥' + Math.round(s.final_equity || 0).toLocaleString(), cls: '' },
    { label: '均持天数', value: s.avg_hold_days ? s.avg_hold_days + 'd' : '-', cls: '' },
    { label: '最长持仓', value: s.max_hold_days ? s.max_hold_days + 'd' : '-', cls: '' },
    { label: '最佳单笔', value: job.value.round_trips?.length && s.best_trade_pct != null ? (s.best_trade_pct>0?'+':'') + s.best_trade_pct.toFixed(2)+'%' : '-', cls: s.best_trade_pct > 0 ? 'pos' : '' },
    { label: '最差单笔', value: job.value.round_trips?.length && s.worst_trade_pct != null ? s.worst_trade_pct.toFixed(2)+'%' : '-', cls: s.worst_trade_pct < 0 ? 'neg' : '' },
  ]
})

// ── K-line chart ──────────────────────────────────────────────────────────────
const klineOpt = computed(() => {
  const bars = job.value?.bars
  if (!bars?.length) return null

  const dates   = bars.map(b => b.date)
  const candles = bars.map(b => [b.open, b.close, b.low, b.high])
  const volumes = bars.map(b => ({
    value: b.volume,
    itemStyle: { color: b.close >= b.open ? '#ef444488' : '#22c55e88' },
  }))

  // Trade markers from round trips
  const markData = []
  for (const rt of (job.value?.round_trips || [])) {
    const bi = dates.indexOf(rt.entry_date)
    const si = dates.indexOf(rt.exit_date)
    if (bi >= 0 && bars[bi]) {
      markData.push({
        coord: [bi, bars[bi].low],
        symbol: 'triangle', symbolSize: 14, symbolRotate: 0,
        itemStyle: { color: '#dc2626' },
        label: {
          show: true, position: 'bottom', lineHeight: 14,
          formatter: `开多\n${rt.entry_price}`,
          color: '#dc2626', fontSize: 9, fontWeight: 700,
        },
      })
    }
    if (si >= 0 && bars[si]) {
      const sign = rt.pnl_pct >= 0 ? '+' : ''
      const clr  = rt.pnl_pct >= 0 ? '#dc2626' : '#16a34a'
      markData.push({
        coord: [si, bars[si].high],
        symbol: 'triangle', symbolSize: 14, symbolRotate: 180,
        itemStyle: { color: clr },
        label: {
          show: true, position: 'top', lineHeight: 14,
          formatter: `平多\n${sign}${rt.pnl_pct}%`,
          color: clr, fontSize: 9, fontWeight: 700,
        },
      })
    }
  }

  const n = dates.length
  const startVal = Math.max(0, n - 120)
  return {
    backgroundColor: 'transparent', animation: false,
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'cross', crossStyle: { color: '#34465f' } },
      backgroundColor: '#101a2a', borderColor: '#34465f',
      textStyle: { color: '#eaf0fc', fontSize: 12 },
      formatter: params => {
        const k = params.find(p => p.seriesName === 'K')
        const v = params.find(p => p.seriesName === 'Vol')
        if (!k) return ''
        const [o, c, lo, h] = k.data
        const chg = ((c - o) / o * 100).toFixed(2)
        const col = c >= o ? '#dc2626' : '#16a34a'
        return `<b>${k.name}</b><br/>
          开 ${o} &nbsp; 收 <span style="color:${col};font-weight:700">${c}</span><br/>
          高 ${h} &nbsp; 低 ${lo}<br/>
          涨跌 <span style="color:${col}">${chg >= 0 ? '+' : ''}${chg}%</span>
          &nbsp; 量 ${v ? (v.data.value/1e4).toFixed(0)+'万' : '-'}`
      },
    },
    axisPointer: { link: [{ xAxisIndex: 'all' }] },
    dataZoom: [
      { type: 'inside', xAxisIndex: [0,1], startValue: startVal, endValue: n - 1 },
      { type: 'slider', xAxisIndex: [0,1], height: 20, bottom: 2,
        startValue: startVal, endValue: n - 1,
        borderColor: 'transparent', fillerColor: 'rgba(59,130,246,0.15)',
        handleStyle: { color: '#2563eb' }, textStyle: { color: '#64748b' } },
    ],
    grid: [
      { top: 16, left: 68, right: 16, bottom: 92 },
      { top: '76%', left: 68, right: 16, bottom: 32 },
    ],
    xAxis: [
      { type: 'category', data: dates, gridIndex: 0, boundaryGap: true,
        axisLine: { lineStyle: { color: '#233249' } }, axisLabel: { show: false } },
      { type: 'category', data: dates, gridIndex: 1, boundaryGap: true,
        axisLine: { lineStyle: { color: '#233249' } },
        axisLabel: { color: '#64748b', fontSize: 10,
          interval: Math.max(0, Math.floor(n / 6) - 1) } },
    ],
    yAxis: [
      { type: 'value', scale: true, gridIndex: 0,
        splitLine: { lineStyle: { color: '#233249', type: 'dashed' } },
        axisLabel: { color: '#94a3b8', fontSize: 10 }, axisLine: { show: false } },
      { type: 'value', gridIndex: 1, splitNumber: 2, splitLine: { show: false },
        axisLabel: { color: '#64748b', fontSize: 9,
          formatter: v => v >= 1e8 ? (v/1e8).toFixed(0)+'亿' : v >= 1e4 ? (v/1e4).toFixed(0)+'万' : v } },
    ],
    series: [
      {
        name: 'K', type: 'candlestick', xAxisIndex: 0, yAxisIndex: 0,
        data: candles,
        itemStyle: { color: '#dc2626', color0: '#16a34a', borderColor: '#dc2626', borderColor0: '#16a34a' },
        markPoint: { data: markData },
      },
      {
        name: 'Vol', type: 'bar', xAxisIndex: 1, yAxisIndex: 1,
        data: volumes, barMaxWidth: 8,
      },
    ],
  }
})

// ── Equity ────────────────────────────────────────────────────────────────────
const equityOpt = computed(() => {
  const ec = job.value?.equity_curve
  if (!ec?.length) return null
  const initial = snapshot.value.capital
  const last = ec[ec.length - 1]?.equity ?? initial
  const isPos = last >= initial
  return {
    backgroundColor: 'transparent', animation: false,
    tooltip: { trigger: 'axis', formatter: p => `${p[0].name}<br/>¥${p[0].value?.toLocaleString()}` },
    grid: { left: 72, right: 16, top: 10, bottom: 28 },
    xAxis: { type: 'category', data: ec.map(d => d.date), axisLabel: { color: '#cbd5e1', fontSize: 10 }, axisLine: { lineStyle: { color: '#233249' } } },
    yAxis: { type: 'value', axisLabel: { color: '#cbd5e1', fontSize: 10, formatter: v => '¥'+(v/1e4).toFixed(0)+'w' }, splitLine: { lineStyle: { color: '#f5f7fa' } } },
    series: [{
      type: 'line', data: ec.map(d => d.equity), smooth: true, symbol: 'none',
      lineStyle: { color: isPos ? '#2563eb' : '#dc2626', width: 2 },
      areaStyle: { color: { type: 'linear', x:0, y:0, x2:0, y2:1, colorStops: [
        { offset: 0, color: isPos ? 'rgba(59,130,246,0.2)' : 'rgba(248,113,113,0.2)' },
        { offset: 1, color: 'rgba(0,0,0,0)' },
      ]}},
    }],
  }
})

// ── Helpers ───────────────────────────────────────────────────────────────────
function catBadge(c) {
  return { trend_following:'badge-blue', mean_reversion:'badge-green', adaptive:'badge-purple', ml:'badge-amber' }[c] || 'badge-gray'
}
function stBadge(s) {
  return { done:'badge-green', running:'badge-blue', error:'badge-red', queued:'badge-amber' }[s] || 'badge-gray'
}
function stLabel(s) {
  return { done:'完成', running:'运行中', error:'失败', queued:'排队', downloading:'下载数据', stopped:'已停止' }[s] || s
}

// ── Actions ───────────────────────────────────────────────────────────────────
function stop() {
  controller?.abort()
  for (const row of runs.value) {
    if (!['done', 'error'].includes(row.status)) row.status = 'stopped'
  }
}

async function run() {
  if (running.value || !symbolList.value.length || !selectedStrategy.value) return
  const config = { ...form.value }
  if (!config.start || !config.end || config.start >= config.end || !(config.capital > 0)) {
    await alert('请选择有效的起止日期和正数初始资金')
    return
  }
  const strategy = selectedStrategy.value
  snapshot.value = { ...config, label: strategy.display_name || strategy.name }
  selected.value = 0
  runs.value = symbolList.value.map(symbol => ({ symbol, status: 'queued' }))
  controller = new AbortController()
  const { signal } = controller
  running.value = true
  try {
    for (const row of runs.value) {
      if (signal.aborted) break
      const request = backtestRequest(config, strategy, row.symbol)
      try {
        const result = await runOne(axios, request, signal, update => Object.assign(row, update))
        if (!signal.aborted) Object.assign(row, result)
      } catch (e) {
        if (signal.aborted) break
        row.status = 'error'
        row.error = e.response?.data?.detail || e.message
      }
    }
  } finally {
    running.value = false
  }
}

onMounted(async () => {
  applyPreset({ l: '1Y', m: 12 })
  document.addEventListener('click', onDocClick)

  try {
    const { data } = await axios.get('/api/strategy/')
    strategies.value = data.filter(s => s.has_backtest && s.module_path && !s.error)
    const key = route.query.strategy
    const match = strategies.value.find(s => s.name === key || s.module_path === key)
    if (key && !match) strategyNote.value = '原策略没有可用的回测实现，请另选交易策略。'
    form.value.strategy = (key ? match : strategies.value[0])?.name || ''
    if (!strategies.value.length) strategyNote.value = '暂无可回测的交易策略。'
  } catch {
    strategyNote.value = '策略加载失败，请刷新后重试。'
  }

  try { nameMap.value = (await axios.get('/api/market/meta/names')).data.names || {} } catch {}
  try { localSyms.value = new Set((await axios.get('/api/market/symbols')).data.symbols || []) } catch {}

  // Load recent AI-recommended stocks for quick picker
  try {
    const today30 = new Date(); today30.setDate(today30.getDate() - 30)
    const from = today30.toISOString().slice(0, 10)
    const pr = await axios.get('/api/predictions/', { params: { limit: 30, date_from: from } })
    const seen = new Set()
    recentItems.value = (pr.data.predictions || [])
      .filter(p => { if (seen.has(p.code)) return false; seen.add(p.code); return true })
      .slice(0, 15)
      .map(p => ({ code: p.code, name: p.name || p.code, date: p.date, hasData: localSyms.value.has(p.code) }))
  } catch {}
})

onUnmounted(() => {
  stop()
  document.removeEventListener('click', onDocClick)
})
</script>

<style scoped>
.batch {padding:14px;overflow-x:auto}
.batch-title {display:flex;flex-wrap:wrap;align-items:center;gap:8px 20px;margin-bottom:6px}
.batch-row {display:grid;grid-template-columns:2fr 1fr 1fr .7fr 1fr;gap:10px;width:100%;min-width:440px;padding:8px;text-align:right;font-size:13px}
.batch-row span:first-child {text-align:left}
button.batch-row {background:none;color:var(--text-1);border:none;border-top:1px solid var(--border);min-height:44px;cursor:pointer}
button.batch-row:hover,button.batch-row[aria-pressed=true] {background:var(--accent-dim)}
.batch-row .pos {color:#dc2626}
.batch-row .neg {color:#15803d}
.bt-view { padding: 20px; display: flex; flex-direction: column; gap: 14px; }

/* Config card */
.cfg-card { padding: 18px 20px 14px; }
.cfg-grid {
  display: grid;
  grid-template-columns: 180px 1fr 230px 160px auto;
  gap: 20px;
  align-items: start;
}
.cfg-col { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.cfg-col-wide { min-width: 0; }
.cfg-label { font-size: 11px; font-weight: 700; color: var(--text-3); text-transform: uppercase; letter-spacing: 0.05em; }

/* Strategy */
.strategy-meta { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; margin-top: 2px; }
.meta-txt { font-size: 11px; color: var(--text-3); line-height: 1.3; }

/* Symbol picker */
.sym-box {
  display: flex; flex-wrap: wrap; gap: 5px; align-items: center;
  border: 1px solid var(--border); border-radius: var(--radius-md);
  background: var(--bg-elevated); padding: 5px 10px; min-height: 38px;
  cursor: text; transition: border-color 0.15s; position: relative;
}
.sym-box:focus-within { border-color: var(--accent); }
.sym-tag {
  display: inline-flex; align-items: center; gap: 3px;
  background: var(--accent-dim); color: var(--accent);
  border-radius: 5px; padding: 2px 6px; font-size: 12px;
}
.sym-name { font-size: 11px; opacity: 0.75; }
.tag-x { background: none; border: none; color: inherit; cursor: pointer; padding: 0 0 0 2px; font-size: 14px; opacity: 0.55; line-height: 1; }
.tag-x:hover { opacity: 1; }
.sym-input { border: none; outline: none; background: transparent; color: var(--text-1); font-size: 13px; min-width: 140px; flex: 1; }
.sym-input::placeholder { color: var(--text-3); }

/* Dropdown */
.sym-drop {
  position: absolute; top: calc(100% + 4px); left: 0; right: 0; z-index: 50;
  background: var(--bg-card); border: 1px solid var(--border);
  border-radius: var(--radius-md); box-shadow: 0 8px 28px rgba(15,23,42,0.12);
  max-height: 260px; overflow-y: auto;
}
.drop-row {
  display: flex; align-items: center; gap: 8px;
  padding: 8px 12px; cursor: pointer; border-bottom: 1px solid var(--border);
  transition: background 0.1s;
}
.drop-row:last-child { border-bottom: none; }
.drop-row:hover { background: var(--bg-hover); }
.dr-code { font-family: var(--font-mono); font-size: 13px; font-weight: 700; color: var(--accent); min-width: 52px; }
.dr-name { flex: 1; font-size: 13px; color: var(--text-1); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dr-tag { font-size: 10px; background: #16a34a22; color: var(--success); padding: 1px 5px; border-radius: 3px; white-space: nowrap; }
.dr-mkt  { font-size: 10px; color: var(--text-3); font-family: var(--font-mono); }
.dr-date { font-size: 10px; color: var(--text-3); font-family: var(--font-mono); margin-left: auto; margin-right: 4px; }
.ai-tag  { background: #4338ca22; color: #6366f1; }
.drop-section-label {
  display: flex; justify-content: space-between; align-items: center;
  padding: 6px 12px 4px;
  font-size: 10px; font-weight: 700; color: var(--text-3);
  text-transform: uppercase; letter-spacing: 0.05em;
  border-bottom: 1px solid var(--border);
  background: var(--bg-elevated);
}
.drop-action {
  font-size: 11px; font-weight: 600; color: var(--accent);
  text-transform: none; letter-spacing: 0; cursor: pointer;
}
.drop-action:hover { text-decoration: underline; }
.drop-row.picked { opacity: 0.4; }
.drop-row.picked:hover { background: transparent; }

/* Date */
.preset-row { display: flex; gap: 4px; flex-wrap: wrap; }
.pre-chip {
  background: var(--bg-elevated); border: 1px solid var(--border);
  color: var(--text-3); border-radius: 20px; padding: 2px 8px;
  font-size: 11px; cursor: pointer; transition: all 0.12s;
}
.pre-chip.active { background: var(--accent-dim); border-color: var(--accent); color: var(--accent); }
.pre-chip:hover:not(.active) { color: var(--text-1); }
.date-row { display: flex; align-items: center; gap: 4px; }
.date-in { flex: 1; padding: 5px 6px; font-size: 12px; min-width: 0; }
.date-dash { color: var(--text-3); flex-shrink: 0; }

/* Capital */
.cap-row { display: flex; align-items: center; gap: 6px; }
.cap-unit { font-size: 12px; color: var(--text-3); flex-shrink: 0; }
.risk-toggle { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--text-2); cursor: pointer; margin-top: 6px; }

/* Run */
.cfg-run { padding-top: 18px; gap: 8px; }
.run-btn { width: 120px; justify-content: center; gap: 5px; padding: 9px 0; font-size: 13px; }
.job-meta { display: flex; align-items: center; gap: 6px; }

/* Empty */
.empty-card {
  display: flex; flex-direction: column; align-items: center; gap: 10px;
  padding: 64px; text-align: center; color: var(--text-2);
}
.empty-card svg { opacity: 0.25; margin-bottom: 4px; }
.empty-sub { font-size: 12px; color: var(--text-3); }

/* Metrics row */
.metrics-row {
  display: grid; grid-template-columns: repeat(10, 1fr); gap: 8px;
}
.mc { background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius-md); padding: 12px 10px; }
.mc-val { font-size: 17px; font-weight: 700; font-family: var(--font-mono); color: var(--text-1); }
.mc-lbl { font-size: 10px; color: var(--text-3); margin-top: 3px; white-space: nowrap; }

/* Chart */
.chart-wrap { overflow: hidden; }
.kline-chart { height: 500px; }
.chart-hd { display: flex; align-items: center; justify-content: space-between; padding: 12px 16px 4px; }
.chart-title { font-size: 13px; font-weight: 600; color: var(--text-1); }
.chart-sub { font-size: 11px; color: var(--text-3); }
.chart-legend { display: flex; gap: 12px; }
.leg { display: flex; align-items: center; gap: 5px; font-size: 11px; color: var(--text-3); }
.leg-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; }

/* Info/error */
.info-row { display: flex; align-items: center; gap: 10px; padding: 14px 16px; }
.err-box { background: #fef2f2; border: 1px solid #7f1d1d; border-radius: var(--radius-md); padding: 14px 16px; }
.err-msg { font-size: 13px; color: var(--danger); }
.dl-msg { font-size: 12px; color: var(--text-2); margin-top: 6px; display: flex; align-items: center; gap: 6px; }
.report-link { color: var(--accent); font-size: 13px; text-decoration: none; }
.report-link:hover { text-decoration: underline; }

.pos { color: var(--success); }
.neg { color: var(--danger); }

@media (max-width: 1200px) {
  .cfg-grid { grid-template-columns: 170px 1fr 210px; }
  .cfg-col:nth-child(4), .cfg-col:nth-child(5) { grid-column: auto; }
  .metrics-row { grid-template-columns: repeat(5, 1fr); }
}
@media (max-width: 768px) {
  .batch {padding:14px;overflow-x:auto}
.batch-title {display:flex;flex-wrap:wrap;align-items:center;gap:8px 20px;margin-bottom:6px}
.batch-row {display:grid;grid-template-columns:2fr 1fr 1fr .7fr 1fr;gap:10px;width:100%;min-width:440px;padding:8px;text-align:right;font-size:13px}
.batch-row span:first-child {text-align:left}
button.batch-row {background:none;color:var(--text-1);border:none;border-top:1px solid var(--border);min-height:44px;cursor:pointer}
button.batch-row:hover,button.batch-row[aria-pressed=true] {background:var(--accent-dim)}
.batch-row .pos {color:#dc2626}
.batch-row .neg {color:#15803d}
.bt-view { padding: 12px; }
  .cfg-grid { grid-template-columns: 1fr 1fr; }
  .cfg-col:nth-child(1), .cfg-col:nth-child(2) { grid-column: 1 / -1; }
  .metrics-row { grid-template-columns: repeat(3, 1fr); }
  .empty-card { padding: 32px 16px; }
  .kline-chart { height: 360px; }
}
@media (max-width: 480px) {
  .cfg-grid { grid-template-columns: 1fr; }
  .metrics-row { grid-template-columns: repeat(2, 1fr); }
  .run-btn { width: 100%; }
}
</style>
