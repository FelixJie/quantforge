<template>
  <div class="am-view">
    <div class="qf-page-head">
      <div>
        <div class="qf-title">AI物料价格 <span class="qf-en">AI Materials</span></div>
        <p class="qf-desc">
          盯住 AI 算力产业链的上游温度：存储芯片现货价（每天更新）、台积电等台厂月营收（每月 10 日前公布，
          比财报快一个月）、A 股 34 只算力股的近期涨跌。
          核心回答一个问题——算力的「原材料」在涨价吗？资金正在炒哪个环节？
        </p>
      </div>
    </div>

    <!-- 工具栏 -->
    <div class="toolbar">
      <div class="view-tabs">
        <button v-for="w in windows" :key="w.v" :class="['view-tab', days === w.v ? 'active' : '']"
                @click="days = w.v">{{ w.label }}</button>
      </div>
      <div class="toolbar-right">
        <span v-if="statusLine" class="status-dot" :class="statusLine.cls">{{ statusLine.text }}</span>
        <button class="btn-ghost btn-sm" :disabled="refreshing" @click="manualRefresh">
          {{ refreshing ? '采集中…' : '立即采集' }}
        </button>
      </div>
    </div>

    <!-- 加载/空态 -->
    <div v-if="loading && !data" class="state-box">正在读取 AI 物料价格数据…</div>
    <div v-else-if="error" class="state-box err">{{ error }}</div>
    <div v-else-if="data?.pending" class="state-box">
      {{ data.message }} <span class="poll-hint">（自动刷新中…）</span>
    </div>
    <div v-else-if="!hasData" class="state-box">
      暂无数据；每个交易日 15:40 / 18:40 自动更新，也可点右上「立即采集」
    </div>

    <template v-if="hasData">
      <!-- 规则信号 -->
      <div class="ai-card">
        <span class="ai-tag">解读</span>
        <div class="ai-text">
          <div v-for="(s, i) in data.signals" :key="i" v-html="s"></div>
          <div v-if="!data.signals?.length" class="sig-empty">信号积累中——存储价格需要至少两天数据才能算出日涨跌，明后天开始出解读</div>
        </div>
      </div>

      <!-- 块1: 存储现货 DXI -->
      <div class="chart-card">
        <div class="cc-head">
          <span class="cc-title">存储芯片现货价（DXI）</span>
          <span class="cc-sub">全球内存/闪存现货综合价格指数，每天 18:00 更新；指数上行＝存储在涨价，是 AI 服务器、存储行情的先行信号</span>
          <span class="dxi-chips">
            <span class="chip">最新 <b class="num">{{ fmtDxi(data.dxi.latest?.value) }}</b></span>
            <span class="chip num" :class="pctCls(data.dxi.daily_pct)">
              今日 {{ fmtPct(data.dxi.daily_pct) }}</span>
            <span class="chip num" :class="pctCls(data.dxi.pct5_sum)">
              近5天 {{ fmtPct(data.dxi.pct5_sum) }}</span>
          </span>
        </div>
        <v-chart v-if="dxiOption" :option="dxiOption" class="chart dxi-chart" autoresize />
        <div v-else class="state-box">DXI 序列积累中（每天 18:40 自动采一行）</div>
      </div>

      <!-- 块2: A股算力链动量 -->
      <div class="chart-card">
        <div class="cc-head">
          <span class="cc-title">A股算力股 · 近20天涨跌趋势</span>
          <span class="cc-sub">34 只算力股的平均 20 天涨幅（橙线），及同期跑赢/跑输大盘的幅度（蓝线）；0 轴上方＝整体在走强，蓝线越高＝比大盘强得越多</span>
        </div>
        <v-chart v-if="chainTrendOption" :option="chainTrendOption" class="chart" autoresize />
        <div v-else class="state-box">链动量序列积累中</div>
      </div>

      <div class="chart-card">
        <div class="cc-head">
          <span class="cc-title">哪个环节最强</span>
          <span class="cc-sub">存储 / 服务器 / 光模块等 7 个环节，各自成分股平均 20 天涨幅（%），红涨绿跌——看资金在炒哪一段</span>
        </div>
        <v-chart v-if="chainBarOption" :option="chainBarOption" class="chart bar-chart" autoresize />
        <div v-else class="state-box">分组动量积累中</div>
      </div>

      <!-- 链内成员明细 -->
      <div class="chart-card">
        <div class="cc-head">
          <span class="cc-title">链内成分股（34 只）</span>
          <span class="cc-sub">点击任意行进个股详情；20日/60日涨幅＝近 20/60 个交易日累计涨跌，越大说明炒得越热</span>
        </div>
        <div class="chain-groups">
          <div v-for="cfg in groupOrder" :key="cfg.key" class="cg-block">
            <div class="cg-title" :class="pctCls(cfg.mom20)">
              <span class="cg-name">{{ cfg.label }}</span>
              <span class="cg-mom num">{{ fmtPct(cfg.mom20) }}</span>
            </div>
            <table class="stock-table">
              <thead>
                <tr><th>代码</th><th>名称</th><th class="num">现价</th><th class="num">今日</th>
                    <th class="num">20日涨幅</th><th class="num">60日涨幅</th></tr>
              </thead>
              <tbody>
                <tr v-for="s in cfg.stocks" :key="s.code" class="stock-row"
                    @click="goStock(s.code)">
                  <td class="mono">{{ s.code }}</td>
                  <td class="s-name">{{ s.name }}</td>
                  <td class="num">{{ s.close ?? '—' }}</td>
                  <td class="num" :class="pctCls(s.chg1)">{{ fmtPct(s.chg1) }}</td>
                  <td class="num" :class="pctCls(s.mom20)">{{ fmtPct(s.mom20) }}</td>
                  <td class="num" :class="pctCls(s.mom60)">{{ fmtPct(s.mom60) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <!-- 块3: 台厂月营收 -->
      <div class="chart-card">
        <div class="cc-head">
          <span class="cc-title">台厂月营收 · {{ data.tw_revenue.latest_ym || '—' }}</span>
          <span class="cc-sub">台积电、鸿海等 10 家台湾厂商（AI 服务器/存储的全球主产商）每月 10 日前公布营收；同比大涨＝海外算力需求升温，比财报季早一个多月看到</span>
        </div>
        <div class="cards-row">
          <div v-for="t in data.tw_revenue.tag_agg" :key="t.tag" class="tag-card"
               :class="pctCls(t.yoy_mean)">
            <div class="tc-label">{{ t.label }}</div>
            <div class="tc-yoy num">{{ fmtPct(t.yoy_mean) }}</div>
            <div class="tc-sub">较去年同期</div>
          </div>
        </div>
        <table class="stock-table rev-table">
          <thead>
            <tr><th>公司</th><th>环节</th><th class="num">当月营收(百万NT$)</th>
                <th class="num">较上月</th><th class="num">较去年同期</th><th>近6个月同比</th></tr>
          </thead>
          <tbody>
            <tr v-for="r in revLatestRows" :key="r.stock_no" class="rev-row">
              <td class="s-name">{{ r.name || r.stock_no }}</td>
              <td><span class="tag-pill">{{ tagLabel(r.tag) }}</span></td>
              <td class="num">{{ fmtMn(r.revenue_mn) }}</td>
              <td class="num" :class="pctCls(r.mom_pct)">{{ fmtPct(r.mom_pct) }}</td>
              <td class="num" :class="pctCls(r.yoy_pct)">{{ fmtPct(r.yoy_pct) }}</td>
              <td class="spark-cell">
                <span v-if="yoySpark(r.stock_no).length" class="spark"
                      :title="yoySpark(r.stock_no).map(v => fmtPct(v)).join(' / ')">
                  <i v-for="(v, i) in yoySpark(r.stock_no)" :key="i" class="spark-bar"
                     :style="{ height: sparkH(v, r.stock_no) }" :class="pctCls(v)"></i>
                </span>
                <span v-else class="text-dim">—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 口径说明 -->
      <details class="notes-box">
        <summary>数据来源与统计口径（细节党看这里）</summary>
        <div v-for="(n, i) in data.notes" :key="i" class="note-line">{{ n }}</div>
      </details>

      <div class="meta-bar">
        <span>更新于 {{ data.generated_at }}</span>
        <span class="dot">·</span>
        <span>存储价格已积累 {{ data.dxi.series?.length || 0 }} 天</span>
        <span class="dot">·</span>
        <span>台营收最新 {{ data.tw_revenue.latest_ym }}</span>
        <span class="dot">·</span>
        <span class="text-dim">每天自动更新：15:40 算力股 / 18:40 存储价格 / 09:20 月营收</span>
      </div>
    </template>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import axios from 'axios'
import VChart from '../charts'

// 浅色主题图表配色（与 TrendPredictionView 等页一致）
const CAXIS = '#8a94a6', CGRID = '#eef1f5', CLINE = '#233249'
const CUP = '#dc2626', CDOWN = '#16a34a'           // A股口径: 红涨绿跌
const CACCENT = '#2563eb', CAMBER = '#d97706', CCYAN = '#0891b2'
const TIP = { backgroundColor: '#101a2a', borderColor: CLINE,
              textStyle: { color: '#eaf0fc', fontSize: 11 } }

const router = useRouter()
const data = ref(null)
const status = ref(null)
const loading = ref(false)
const error = ref('')
const refreshing = ref(false)
const days = ref(120)

const windows = [
  { v: 30, label: '近30天' },
  { v: 60, label: '近60天' },
  { v: 120, label: '近120天' },
]

const TAG_LABELS = { foundry: '晶圆代工', server: 'AI服务器', power: '电源',
                     dram: 'DRAM', storage: '存储模组', osat: '封测' }
const GROUP_ORDER = ['storage', 'server', 'gpu', 'optical', 'pcb', 'power', 'copper']

function tagLabel(t) { return TAG_LABELS[t] || t || '—' }
function tagFromKey(k) {
  return (data.value?.tw_revenue?.tag_agg || []).find(t => t.tag === k)
}

const hasData = computed(() =>
  !data.value?.pending &&
  ((data.value?.dxi?.series?.length || 0) > 0 ||
   Object.keys(data.value?.chain?.groups || {}).length > 0 ||
   (data.value?.tw_revenue?.yms?.length || 0) > 0))

// 分组渲染顺序（label 来自后端 group_labels，stocks 来自最新日 note JSON）
const groupOrder = computed(() => {
  const labels = data.value?.chain?.group_labels || {}
  const groups = data.value?.chain?.groups || {}
  return GROUP_ORDER.filter(g => groups[g]).map(g => ({
    key: g, label: labels[g] || g, mom20: groups[g].mom20,
    stocks: (groups[g].stocks || []).slice().sort((a, b) => (b.mom20 ?? -999) - (a.mom20 ?? -999)),
  }))
})

const revLatestRows = computed(() => {
  const ym = data.value?.tw_revenue?.latest_ym
  if (!ym) return []
  const per = data.value?.tw_revenue?.per_stock || {}
  const labels = data.value?.tw_revenue?.labels || {}
  const order = Object.keys(labels)
  return order.map(no => (per[no] || []).find(r => r.ym === ym)).filter(Boolean)
})

function yoySpark(no) {
  const per = data.value?.tw_revenue?.per_stock || {}
  const rows = (per[no] || []).slice(0, 6).reverse()      // 旧→新
  return rows.map(r => r.yoy_pct).filter(v => v != null)
}
function sparkH(v, no) {
  const arr = yoySpark(no)
  const max = Math.max(...arr.map(Math.abs), 1)           // 行内自身序列归一
  return Math.max(3, Math.round(Math.abs(v) / max * 26)) + 'px'
}

// ── 状态条 ──
const statusLine = computed(() => {
  if (refreshing.value) return { text: '采集中', cls: 'busy' }
  const s = status.value?.module
  if (!s?.last_run) return null
  const ok = s.last_status === 'ok' || s.last_status === ''
  return { text: `${ok ? '最近采集' : '采集异常'} ${s.last_run.slice(5, 16)}`,
           cls: ok ? 'ok' : 'err' }
})

// ── 格式化 ──
function fmtDxi(v) { return v == null ? '—' : Number(v).toLocaleString('en-US') }
function fmtPct(v) { return v == null ? '—' : (v >= 0 ? '+' : '') + Number(v).toFixed(1) + '%' }
function fmtMn(v) { return v == null ? '—' : Number(v).toLocaleString('en-US') }
function pctCls(v) { return v == null ? 'flat' : v > 0 ? 'up' : v < 0 ? 'down' : 'flat' }
function goStock(code) { router.push(`/stock/${code}`) }

// ── 图表 ──
const dxiOption = computed(() => {
  const ser = (data.value?.dxi?.series || []).filter(p => p.value != null)
  const pct = data.value?.dxi?.pct_series || []
  if (ser.length < 2) return null
  const pctMap = Object.fromEntries(pct.map(p => [p.date, p.value]))
  return {
    backgroundColor: 'transparent',
    grid: { left: 64, right: 52, top: 28, bottom: 26 },
    tooltip: { trigger: 'axis', ...TIP },
    xAxis: {
      type: 'category', data: ser.map(p => p.date), boundaryGap: false,
      axisLabel: { fontSize: 9, color: CAXIS, formatter: v => (v || '').slice(5) },
      axisLine: { lineStyle: { color: CLINE } },
      axisTick: { show: false },
    },
    yAxis: [
      { type: 'value', scale: true, name: '价格指数', nameTextStyle: { fontSize: 9, color: CAXIS },
        axisLabel: { fontSize: 9, color: CAXIS,
                     formatter: v => v >= 1e6 ? (v / 1e4).toFixed(0) + '万' : v },
        splitLine: { lineStyle: { color: CGRID } } },
      { type: 'value', name: '每日涨跌%', position: 'right', nameTextStyle: { fontSize: 9, color: CAXIS },
        axisLabel: { fontSize: 9, color: CAXIS, formatter: v => (v > 0 ? '+' : '') + v + '%' },
        splitLine: { show: false } },
    ],
    series: [
      { name: '现货价指数', type: 'line', smooth: true, symbol: 'circle', symbolSize: 3,
        lineStyle: { width: 2, color: CACCENT }, itemStyle: { color: CACCENT },
        areaStyle: { color: {
          type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
          colorStops: [
            { offset: 0, color: 'rgba(37,99,235,0.10)' },
            { offset: 1, color: 'rgba(37,99,235,0)' },
          ],
        } },
        data: ser.map(p => p.value) },
      { name: '每日涨跌%', type: 'bar', yAxisIndex: 1, barWidth: '42%',
        data: ser.map(p => pctMap[p.date] ?? null),
        itemStyle: { color: p => (p && p.value >= 0) ? 'rgba(220,38,38,0.35)' : 'rgba(22,163,74,0.35)',
                     borderRadius: p => p && p.value >= 0 ? [2, 2, 0, 0] : [0, 0, 2, 2] } },
    ],
  }
})

const chainTrendOption = computed(() => {
  const all = data.value?.chain?.series?.all || []
  const ex = data.value?.chain?.excess_series || []
  if (all.length < 2) return null
  const exMap = Object.fromEntries(ex.map(p => [p.date, p.value]))
  const dates = all.map(p => p.date)
  return {
    backgroundColor: 'transparent',
    grid: { left: 44, right: 20, top: 30, bottom: 26 },
    tooltip: {
      trigger: 'axis', ...TIP,
      valueFormatter: v => (v == null ? '-' : (v >= 0 ? '+' : '') + Number(v).toFixed(1) + '%'),
    },
    legend: { top: 0, right: 0, textStyle: { fontSize: 10, color: '#b6c5dc' },
              itemWidth: 14, itemHeight: 8 },
    xAxis: {
      type: 'category', data: dates, boundaryGap: false,
      axisLabel: { fontSize: 9, color: CAXIS, formatter: v => (v || '').slice(5) },
      axisLine: { lineStyle: { color: CLINE } },
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value',
      axisLabel: { fontSize: 9, color: CAXIS, formatter: v => (v > 0 ? '+' : '') + v + '%' },
      splitLine: { lineStyle: { color: CGRID } },
    },
    series: [
      { name: '算力股平均20日涨幅', type: 'line', smooth: true, symbol: 'circle', symbolSize: 3,
        connectNulls: true, lineStyle: { width: 2, color: CAMBER },
        itemStyle: { color: CAMBER }, data: all.map(p => p.value),
        markLine: { symbol: 'none', silent: true, lineStyle: { type: 'dashed',
          color: 'rgba(138,148,166,0.5)', width: 1 }, label: { show: false },
          data: [{ yAxis: 0 }] } },
      { name: '跑赢大盘幅度', type: 'line', smooth: true, symbol: 'circle', symbolSize: 3,
        connectNulls: true, lineStyle: { width: 1.6, color: CCYAN },
        itemStyle: { color: CCYAN }, data: dates.map(d => exMap[d] ?? null) },
    ],
  }
})

const chainBarOption = computed(() => {
  const gs = groupOrder.value.filter(g => g.mom20 != null)
  if (!gs.length) return null
  const sorted = gs.slice().sort((a, b) => b.mom20 - a.mom20)
  return {
    backgroundColor: 'transparent',
    grid: { left: 90, right: 56, top: 16, bottom: 20 },
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, ...TIP },
    xAxis: {
      type: 'value',
      axisLabel: { fontSize: 9, color: CAXIS, formatter: v => (v > 0 ? '+' : '') + v + '%' },
      splitLine: { lineStyle: { color: CGRID } },
    },
    yAxis: {
      type: 'category', data: sorted.map(g => g.label).reverse(),
      axisLabel: { fontSize: 11, color: '#b6c5dc' },
      axisLine: { show: false }, axisTick: { show: false },
    },
    series: [{
      type: 'bar', barWidth: '52%',
      data: sorted.map(g => g.mom20).reverse(),
      label: { show: true, position: 'right', fontSize: 10,
        color: CAXIS, formatter: p => (p.value >= 0 ? '+' : '') + p.value.toFixed(1) + '%' },
      itemStyle: { borderRadius: 3,
        color: p => p.value >= 0 ? 'rgba(220,38,38,0.80)' : 'rgba(22,163,74,0.80)' },
      markLine: { symbol: 'none', silent: true, lineStyle: { type: 'dashed',
        color: 'rgba(138,148,166,0.45)', width: 1 }, label: { show: false },
        data: [{ xAxis: 0 }] },
    }],
  }
})

// ── 加载/刷新 ──
let pollTimer = null

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await axios.get('/api/ai-materials/overview', { params: { days: days.value } })
    data.value = res.data
    schedulePoll()
  } catch (e) {
    error.value = e.response?.data?.detail || 'AI物料数据获取失败'
  }
  loading.value = false
}

async function loadStatus() {
  try {
    const res = await axios.get('/api/ai-materials/status')
    status.value = res.data
  } catch { /* 状态条 best-effort */ }
}

function schedulePoll() {
  if (pollTimer) { clearTimeout(pollTimer); pollTimer = null }
  if (data.value?.pending) {
    pollTimer = setTimeout(async () => {
      try {
        const res = await axios.get('/api/ai-materials/overview', { params: { days: days.value } })
        data.value = res.data
        schedulePoll()
      } catch { schedulePoll() }
    }, 6000)
  }
}

async function manualRefresh() {
  refreshing.value = true
  try {
    await axios.post('/api/ai-materials/refresh')
    // 轮询状态直到采集结束再重载
    for (let i = 0; i < 40; i++) {
      await new Promise(r => setTimeout(r, 5000))
      try {
        const st = await axios.get('/api/ai-materials/status')
        if (!st.data?.running) break
      } catch { break }
    }
    await Promise.all([load(), loadStatus()])
  } catch (e) {
    error.value = e.response?.data?.detail || '采集触发失败'
  }
  refreshing.value = false
}

onMounted(async () => {
  await Promise.all([load(), loadStatus()])
})
onUnmounted(() => { if (pollTimer) clearTimeout(pollTimer) })
watch(days, () => load())
</script>

<style scoped>
.am-view { padding: 18px 22px; display: flex; flex-direction: column; gap: 14px; max-width: 1400px; margin: 0 auto; }
.page-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.page-h2 { font-size: 18px; font-weight: 700; color: var(--text-1); margin: 0; }
.page-sub { font-size: 12.5px; color: var(--text-3); margin: 4px 0 0; line-height: 1.6; max-width: 920px; }

.toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.view-tabs { display: flex; gap: 4px; flex-wrap: wrap; background: var(--bg-surface);
  border: 1px solid var(--border); border-radius: 9px; padding: 3px; }
.view-tab { padding: 4px 12px; font-size: 12px; border: none; border-radius: 6px;
  background: transparent; color: var(--text-2); cursor: pointer; transition: all .15s; }
.view-tab:hover { color: var(--text-1); background: var(--bg-hover); }
.view-tab.active { background: var(--accent); color: #fff; font-weight: 600;
  box-shadow: 0 1px 3px rgba(37,99,235,0.30); }
.toolbar-right { display: flex; gap: 10px; align-items: center; }
.btn-sm { padding: 4px 10px; font-size: 12px; }
.status-dot { font-size: 11px; padding: 3px 8px; border-radius: 6px; font-variant-numeric: tabular-nums; }
.status-dot.ok { color: var(--success); background: rgba(22,163,74,0.08); }
.status-dot.err { color: var(--danger); background: rgba(220,38,38,0.08); }
.status-dot.busy { color: var(--warning); background: rgba(217,119,6,0.10); }
.poll-hint { font-size: 11px; color: var(--text-3); }

.state-box { padding: 26px; text-align: center; font-size: 13px; color: var(--text-3);
  border: 1px dashed var(--border-light); border-radius: 12px; background: var(--bg-surface); }
.state-box.err { color: var(--danger); border-color: rgba(220,38,38,0.35); }

/* ── 信号卡 ── */
.ai-card { display: flex; gap: 10px; align-items: flex-start; border: 1px solid rgba(37,99,235,0.22);
  background: var(--accent-dim); border-radius: 12px; padding: 12px 14px; }
.ai-tag { flex-shrink: 0; font-size: 11px; font-weight: 700; color: var(--accent);
  border: 1px solid rgba(37,99,235,0.30); background: var(--bg-surface);
  border-radius: 6px; padding: 2px 7px; }
.ai-text { font-size: 12.5px; color: var(--text-2); line-height: 1.8; }

/* ── 图表卡 ── */
.chart-card { border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px;
  background: var(--bg-surface); box-shadow: var(--shadow-card); }
.cc-head { display: flex; align-items: baseline; gap: 10px; margin-bottom: 10px; flex-wrap: wrap; }
.cc-title { font-size: 13.5px; font-weight: 700; color: var(--text-1); display: inline-flex;
  align-items: center; gap: 7px; }
.cc-title::before { content: ''; width: 3px; height: 12px; border-radius: 2px; flex-shrink: 0;
  background: linear-gradient(180deg, var(--accent), var(--cyan)); }
.cc-sub { font-size: 11px; color: var(--text-3); }
.chart { height: 280px; width: 100%; }
.dxi-chart { height: 300px; }
.bar-chart { height: 240px; }

.dxi-chips { display: flex; gap: 8px; margin-left: auto; flex-wrap: wrap; }
.chip { font-size: 11.5px; color: var(--text-3); border: 1px solid var(--border);
  border-radius: 8px; padding: 3px 9px; background: var(--bg-surface);
  font-variant-numeric: tabular-nums; }
.chip b { color: var(--text-1); font-weight: 700; font-family: var(--font-num); }
.chip.up b, .chip.up { color: var(--up); }
.chip.down b, .chip.down { color: var(--down); }
.chip.flat { color: var(--text-3); }

/* ── 链内成员 ── */
.chain-groups { display: flex; flex-direction: column; gap: 12px; }
.cg-block { border: 1px solid var(--border); border-radius: 10px; overflow: hidden;
  background: var(--bg-surface); transition: border-color .15s; }
.cg-block:hover { border-color: var(--border-light); }
.cg-title { display: flex; align-items: center; justify-content: space-between; gap: 8px;
  font-size: 12.5px; font-weight: 700; color: var(--text-2); padding: 7px 12px;
  background: var(--bg-hover); border-bottom: 1px solid var(--border); }
.cg-title.up { color: var(--up); }
.cg-title.down { color: var(--down); }
.cg-title.flat .cg-mom { color: var(--text-3); }
.cg-name { display: inline-flex; align-items: center; gap: 7px; }
.cg-name::before { content: ''; width: 6px; height: 6px; border-radius: 50%;
  background: currentColor; opacity: .55; }
.cg-mom { font-size: 12.5px; font-weight: 700; font-family: var(--font-num);
  font-variant-numeric: tabular-nums; }
.stock-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.stock-table th { text-align: left; font-size: 10.5px; color: var(--text-3); font-weight: 600;
  padding: 6px 10px; border-bottom: 1px solid var(--border); }
.stock-table th.num { text-align: right; }
.stock-table td { padding: 6px 10px; border-bottom: 1px solid #f1f4f9; color: var(--text-2); }
.stock-table tbody tr:last-child td { border-bottom: none; }
.stock-table td.num { text-align: right; font-variant-numeric: tabular-nums; }
.stock-row { cursor: pointer; transition: background .12s; }
.stock-row:hover { background: var(--accent-dim); }
.mono { font-size: 11px; color: var(--text-3); }
.s-name { color: var(--text-1); font-weight: 500; }
.up { color: var(--up); }
.down { color: var(--down); }
.flat { color: var(--text-3); }

/* ── 台营收 ── */
.cards-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 10px; margin-bottom: 12px; }
.tag-card { position: relative; overflow: hidden; border: 1px solid var(--border); border-radius: 10px;
  padding: 10px 12px 9px; background: var(--bg-surface); text-align: center;
  transition: border-color .15s, box-shadow .15s; }
.tag-card:hover { border-color: var(--border-light);
  box-shadow: 0 2px 8px rgba(23,32,54,0.06); }
.tag-card::before { content: ''; position: absolute; inset: 0 0 auto 0; height: 3px; }
.tag-card.up::before { background: linear-gradient(90deg, rgba(220,38,38,0.65), rgba(220,38,38,0.15)); }
.tag-card.down::before { background: linear-gradient(90deg, rgba(22,163,74,0.65), rgba(22,163,74,0.15)); }
.tag-card.flat::before { background: var(--border); }
.tc-label { font-size: 11.5px; color: var(--text-3); }
.tc-yoy { font-size: 20px; font-weight: 700; margin: 3px 0 1px; color: var(--text-1);
  font-family: var(--font-num); font-variant-numeric: tabular-nums; }
.tag-card.up .tc-yoy { color: var(--up); }
.tag-card.down .tc-yoy { color: var(--down); }
.tag-card.flat .tc-yoy { color: var(--text-2); }
.tc-sub { font-size: 10px; color: var(--text-3); }
.rev-table { margin-top: 4px; }
.rev-row { transition: background .12s; }
.rev-row:hover { background: var(--bg-hover); }
.tag-pill { font-size: 10.5px; border: 1px solid var(--border); border-radius: 6px;
  padding: 1px 7px; color: var(--text-3); background: var(--bg-hover); }
.spark-cell { white-space: nowrap; }
.spark { display: inline-flex; align-items: flex-end; gap: 3px; height: 28px; }
.spark-bar { display: inline-block; width: 7px; border-radius: 2px 2px 0 0; min-height: 3px; }
.spark-bar.up { background: rgba(220,38,38,0.55); }
.spark-bar.down { background: rgba(22,163,74,0.55); }
.text-dim { opacity: 0.6; }

/* ── 口径/状态 ── */
.notes-box { border: 1px solid var(--border); border-radius: 12px; padding: 10px 14px;
  font-size: 11.5px; color: var(--text-3); background: var(--bg-surface);
  box-shadow: var(--shadow-card); }
.notes-box summary { cursor: pointer; color: var(--text-2); font-weight: 600; }
.note-line { margin-top: 6px; line-height: 1.7; }
.meta-bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  font-size: 11.5px; color: var(--text-3); font-variant-numeric: tabular-nums; }
.meta-bar .dot { opacity: 0.5; }

@media (max-width: 768px) {
  .am-view { padding: 12px; }
  .chart, .dxi-chart { height: 230px; }
  .bar-chart { height: 200px; }
}
</style>
