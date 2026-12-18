<template>
  <div class="overheat-panel">
    <!-- 工具栏 -->
    <div class="toolbar">
      <div class="view-tabs">
        <button :class="['view-tab', view === 'board' ? 'active' : '']" @click="view = 'board'">板块超涨</button>
        <button :class="['view-tab', view === 'market' ? 'active' : '']" @click="view = 'market'">全市场榜</button>
      </div>
      <div class="toolbar-right">
        <div class="view-tabs">
          <button v-for="k in KINDS" :key="k.key" :class="['view-tab', kind === k.key ? 'active' : '']"
                  @click="switchKind(k.key)">{{ k.label }}</button>
        </div>
        <select v-model="threshold" class="sort-select" title="超涨判定阈值(本轮涨幅)" @change="load(true)">
          <option v-for="t in [20, 25, 30, 35, 40]" :key="t" :value="t">超涨阈值 {{ t }}%</option>
        </select>
        <button class="btn-ghost btn-sm" :disabled="loading" @click="load(true)">
          {{ loading ? '计算中…' : '刷新' }}
        </button>
        <button class="btn-ghost btn-sm" @click="showDoc = !showDoc">
          {{ showDoc ? '收起说明' : '口径说明' }}
        </button>
      </div>
    </div>

    <!-- 口径说明(可折叠) -->
    <div v-if="showDoc" class="doc-card">
      <p class="doc-line"><b>本轮涨幅(超涨主口径)</b>:最近一波上涨「波低 → 波高」的涨幅,<b>记档制</b>——上涨中自波高回落即进入<b>回调期</b>:这波上涨随即封存(波低日期→波高日期+涨幅不再变),另算<b>回调值</b>(现价/波高-1,负值)与<b>回调后距低</b>(现价/波低-1,「还+X%」= 保住的涨幅;仍在上涨时显示 —);回调期间出现一次自回调低点反弹超过 <b>5%</b>(板块合成序列 <b>3%</b>)的上涨,才算回调结束、开启新一波(从回调低点起算)。回调失败创新高回原波低;跌破波低整波结束(涨幅归零)。「距120日低」= 现价距半年窗口最低收盘的涨幅,作对照。</p>
      <p class="doc-line"><b>板块层</b>:<b>本轮涨幅</b> = 市值加权合成序列上的波段(与板块指数同量级);中位/平均涨幅为板块内个股口径的分布统计。<b>「回调占比」</b>= 当日下跌的成分股比例——涨得多且回调占比升高,常是获利盘兑现的信号。点板块行展开个股。</p>
      <p class="doc-line"><b>数据</b>:本地日K + 实时快照,个股盘中随现价更新,板块波段以日K收盘为准。带 ⚠ 的个股 K 线陈旧(长期停牌/预热缺数),指标为保守估算,短窗指标已置空。K线断档超 10 天的区间不参与波段。所有表头均可点击排序(再点一次反向)。超涨 ≠ 必跌,需配合量能衰竭、板块轮动等信号确认;本页只提示「涨得多 + 开始回落」,不构成做空依据。</p>
    </div>

    <!-- 概览条 -->
    <div v-if="data" class="meta-bar">
      <span>{{ data.kind_label }} <b>{{ data.count }}</b> 个板块</span>
      <span class="dot">·</span>
      <span>参与 <b>{{ data.stock_count }}</b> 只</span>
      <span class="dot">·</span>
      <span>超涨(≥{{ data.threshold }}%) <b class="up">{{ data.overup_count }}</b> 只({{ Math.round(data.overup_ratio * 100) }}%)</span>
      <span class="dot">·</span>
      <span>全市场中位涨幅 <b class="up">{{ data.market_g_med }}%</b></span>
      <span class="dot">·</span><span class="text-dim">生成于 {{ (data.generated_at || '').replace('T', ' ') }}</span>
    </div>

    <!-- 加载/错误/空态 -->
    <div v-if="loading && !data" class="state-box">正在计算全市场涨幅…(首次约 1-3 秒)</div>
    <div v-else-if="errorMsg" class="state-box err">{{ errorMsg }}</div>
    <div v-else-if="data && !data.boards?.length" class="state-box">
      {{ data.reason || '暂无板块数据(成分股预热中,稍后刷新)' }}
    </div>

    <template v-if="data?.boards?.length">
      <!-- 涨幅分布直方图 -->
      <div class="hist-card">
        <div class="hist-title">全市场本轮涨幅分布(最近一波上涨:波低→波高,回调中封存)</div>
        <v-chart v-if="histOption" :option="histOption" autoresize class="hist-chart" />
      </div>

      <!-- 板块超涨视图 -->
      <div v-if="view === 'board'" class="boards-table-wrap">
        <table class="boards-table">
          <thead>
            <tr>
              <th v-for="c in BOARD_COLS" :key="c.key"
                  :class="['sortable', { 'ta-l': c.taL, active: bsort.key === c.key, 'hl-th': c.hl }]"
                  :title="'按「' + c.label + '」排序(再点一次反向)'"
                  @click="sortBoard(c.key)">
                {{ c.label }}<i class="arr">{{ arrow(bsort, c.key) }}</i>
              </th>
              <th class="ta-l">领涨个股(本轮涨幅)</th>
            </tr>
          </thead>
          <tbody>
            <template v-for="b in sortedBoards" :key="b.name">
              <tr class="board-row" @click="toggleBoard(b.name)">
                <td class="ta-l">
                  <span :class="['expand-arrow', expanded.has(b.name) ? 'open' : '']">▸</span>
                  <span class="board-name">{{ b.name }}</span>
                </td>
                <td class="num" :title="waveTip(b)">
                  <template v-if="b.wave">
                    <b class="up" :class="{ w7: b.wave.gain >= data.threshold + 10 }">{{ fmtPct(b.wave.gain) }}</b>
                    <span v-if="b.wave.status === 'pullback'" class="wave-badge">回调 {{ fmtPct(b.wave.pullback_pct) }}</span>
                    <span v-if="b.wave.status === 'pullback'" class="wave-badge left-badge">还{{ fmtSigned(b.wave.gain_left) }}</span>
                  </template>
                  <span v-else class="dim">{{ fmtPct(b.g_med) }}</span>
                </td>
                <td class="num up dim" :class="{ w7: b.g_med >= data.threshold + 10 }">{{ fmtPct(b.g_med) }}</td>
                <td class="num dim">{{ fmtPct(b.g_avg) }}</td>
                <td class="num"><b class="up">{{ b.overup_count }}</b><span class="dim">/{{ b.stock_count }} ({{ Math.round(b.overup_ratio * 100) }}%)</span></td>
                <td class="num" :class="b.deep_count ? 'up' : 'dim'">{{ b.deep_count }}</td>
                <td class="num" :class="chgCls(b.change_pct)">{{ fmtPct(b.change_pct) }}</td>
                <td class="num" :class="chgCls(b.ret5)">{{ fmtPct(b.ret5) }}</td>
                <td class="num" :class="(b.pullback_ratio || 0) >= 0.6 ? 'down' : 'dim'">{{ b.pullback_ratio != null ? Math.round(b.pullback_ratio * 100) + '%' : '—' }}</td>
                <td class="num dim">{{ fmtAmt(b.amount) }}</td>
                <td class="ta-l top-stocks">
                  <span v-for="t in b.top_stocks" :key="t.code" class="ts-chip"
                        :title="`${t.name} ${t.code} 本轮涨幅 ${t.g_leg}%`" @click.stop="goStock(t.code)">
                    {{ t.name }}<i :class="['ts-g', t.g_leg >= data.threshold + 10 ? 'deep' : '']">+{{ t.g_leg }}%</i>
                  </span>
                </td>
              </tr>
              <tr v-if="expanded.has(b.name)" class="expand-row">
                <td :colspan="11">
                  <div class="expand-inner">
                    <OverheatStockTable :stocks="b.stocks" />
                  </div>
                </td>
              </tr>
            </template>
          </tbody>
        </table>
      </div>

      <!-- 全市场榜视图 -->
      <div v-else class="market-view">
        <input v-model="marketFilter" class="market-filter" placeholder="筛选代码 / 名称 / 板块…" />
        <div class="boards-table-wrap">
          <table class="boards-table">
            <thead>
              <tr>
                <th class="ta-l">#</th>
                <th v-for="c in MKT_COLS" :key="c.key"
                    :class="['sortable', { 'ta-l': c.taL, active: msort.key === c.key, 'hl-th': c.hl }]"
                    :title="'按「' + c.label + '」排序(再点一次反向)'"
                    @click="sortMarket(c.key)">
                  {{ c.label }}<i class="arr">{{ arrow(msort, c.key) }}</i>
                </th>
                <th>状态</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(s, i) in marketFiltered" :key="s.code" class="stock-row" :class="{ stale: s.stale }"
                  :title="s.stale ? '该股K线数据陈旧,指标为保守估算' : ''" @click="goStock(s.code)">
                <td class="ta-l dim rank">{{ i + 1 }}</td>
                <td class="ta-l"><span class="s-name">{{ s.name }}</span><span class="s-code">{{ s.code }}</span></td>
                <td class="ta-l dim s-board">{{ s.board }}</td>
                <td class="num">{{ fmtNum(s.price) }}</td>
                <td class="num" :class="chgCls(s.change_pct)">{{ fmtPct(s.change_pct) }}</td>
                <td class="num up w7">{{ fmtPct(s.g_leg) }}</td>
                <td class="num dim">{{ fmtPct(s.g120) }}</td>
                <td class="num" :class="s.off_high >= -1 ? 'up' : 'down'">{{ s.off_high >= -1 ? '贴高 ' + Number(s.off_high).toFixed(1) + '%' : Number(s.off_high).toFixed(1) + '%' }}</td>
                <td class="num" :class="s.state === 'new_high' ? 'dim' : 'up'" :title="leftTip(s)">{{ leftTxt(s) }}</td>
                <td class="num dim">{{ s.days_leg != null ? s.days_leg + '日' : '—' }}</td>
                <td class="num" :class="chgCls(s.ret5)">{{ fmtPct(s.ret5) }}</td>
                <td class="num dim">{{ fmtAmt(s.amt5) }}</td>
                <td><span :class="['state-badge', 's-' + s.state]">{{ stateLabel(s.state) }}</span></td>
              </tr>
            </tbody>
          </table>
          <div v-if="!marketFiltered.length" class="state-box">无匹配个股</div>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import axios from 'axios'
import VChart from '../charts'
import OverheatStockTable from './OverheatStockTable.vue'

const router = useRouter()

const KINDS = [
  { key: 'sw', label: '申万一级' },
  { key: 'industry', label: '同花顺行业' },
  { key: 'concept', label: '同花顺概念' },
]
// 涨幅分布直方图配色:≤0(下跌)绿、超涨侧由浅到深的红色系
const HIST_COLORS = ['#16a34a', '#e6f7ec', '#fecaca', '#fca5a5', '#f87171',
  '#ef4444', '#dc2626', '#b91c1c', '#991b1b', '#7f1d1d', '#450a0a']

const view = ref('board')
const kind = ref('sw')
const threshold = ref(25)
const marketFilter = ref('')
const loading = ref(false)
const errorMsg = ref('')
const data = ref(null)
const showDoc = ref(false)
const expanded = reactive(new Set())
const _cache = {}

// ── 表头点击排序 ──────────────────────────────────────────────
// dir=1 升序在前(回落类=跌最多在前),dir=-1 降序在前(涨幅/占比/金额类=最大在前);空值恒垫底
const BOARD_COLS = [
  { key: 'name', label: '板块', taL: true },
  { key: 'wave', label: '本轮涨幅', hl: true, dir: -1 },
  { key: 'g_med', label: '中位涨幅', dir: -1 },
  { key: 'g_avg', label: '平均涨幅', dir: -1 },
  { key: 'overup_ratio', label: '超涨股(占比)', dir: -1 },
  { key: 'deep_count', label: '深度超涨', dir: -1 },
  { key: 'change_pct', label: '当日' },
  { key: 'ret5', label: '5日' },
  { key: 'pullback_ratio', label: '回调占比', dir: -1 },
  { key: 'amount', label: '5日均额', dir: -1 },
]
const MKT_COLS = [
  { key: 'name', label: '个股', taL: true },
  { key: 'board', label: '板块', taL: true },
  { key: 'price', label: '现价' },
  { key: 'change_pct', label: '当日' },
  { key: 'g_leg', label: '本轮涨幅', hl: true, dir: -1 },
  { key: 'g120', label: '距120日低', dir: -1 },
  { key: 'off_high', label: '距波高回落' },
  { key: 'gain_left', label: '回调后距低', dir: -1 },
  { key: 'days_leg', label: '本轮天数', dir: -1 },
  { key: 'ret5', label: '5日' },
  { key: 'amt5', label: '5日均额', dir: -1 },
]
const bsort = ref({ key: 'wave', dir: -1 })    // 板块:涨幅最猛在前
const msort = ref({ key: 'g_leg', dir: -1 })   // 个股:涨幅最猛在前

function _defDir(cols, k) { const c = cols.find(x => x.key === k); return c?.dir ?? 1 }
function sortBoard(k) {
  bsort.value = bsort.value.key === k ? { key: k, dir: -bsort.value.dir } : { key: k, dir: _defDir(BOARD_COLS, k) }
}
function sortMarket(k) {
  msort.value = msort.value.key === k ? { key: k, dir: -msort.value.dir } : { key: k, dir: _defDir(MKT_COLS, k) }
}
function arrow(st, k) { return st.key === k ? (st.dir === 1 ? '▲' : '▼') : '' }

function _cmp(va, vb, dir) {
  if (va == null && vb == null) return 0
  if (va == null) return 1                     // 空值恒垫底
  if (vb == null) return -1
  if (typeof va === 'string' || typeof vb === 'string') return String(va).localeCompare(String(vb)) * dir
  return (va - vb) * dir
}
function bGet(b, k) { return k === 'wave' ? (b.wave?.gain != null ? b.wave.gain : b.g_med) : b[k] }
function sGet(s, k) { return k === 'gain_left' && s.state === 'new_high' ? null : s[k] }

const sortedBoards = computed(() => {
  const bs = [...(data.value?.boards || [])]
  const { key, dir } = bsort.value
  return bs.sort((a, b) => _cmp(bGet(a, key), bGet(b, key), dir))
})

const marketFiltered = computed(() => {
  let ms = [...(data.value?.market_stocks || [])]
  const f = marketFilter.value.trim().toLowerCase()
  if (f) ms = ms.filter(s => s.code.includes(f) || (s.name || '').toLowerCase().includes(f) || (s.board || '').includes(f))
  const { key, dir } = msort.value
  return ms.sort((a, b) => _cmp(sGet(a, key), sGet(b, key), dir))
})

const histOption = computed(() => {
  const h = data.value?.histogram
  if (!h?.length) return null
  return {
    grid: { left: 34, right: 8, top: 20, bottom: 22 },
    tooltip: {
      trigger: 'axis',
      formatter: p => `本轮涨幅 ${p[0].name}%:${p[0].value} 只`,
    },
    xAxis: {
      type: 'category', data: h.map(x => x.label),
      axisLabel: { fontSize: 10, color: '#64748b' },
      axisLine: { lineStyle: { color: '#cbd5e1' } },
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value',
      axisLabel: { fontSize: 10, color: '#64748b' },
      splitLine: { lineStyle: { color: 'rgba(100,116,139,0.15)' } },
    },
    series: [{
      type: 'bar', barMaxWidth: 24,
      data: h.map((x, i) => ({
        value: x.count,
        itemStyle: { color: HIST_COLORS[i], borderRadius: [3, 3, 0, 0] },
      })),
      label: { show: true, position: 'top', fontSize: 9.5, color: '#64748b' },
    }],
  }
})

function toggleBoard(name) {
  if (expanded.has(name)) expanded.delete(name)
  else expanded.add(name)
}

function waveTip(b) {
  const w = b.wave
  if (!w) return `板块合成序列不可用,显示中位涨幅 ${b.g_med}%`
  const st = w.status === 'pullback'
    ? `回调中 ${Number(w.pullback_pct).toFixed(2)}%(自 ${w.high_date} 波高),距波低还剩 ${w.gain_left}% 涨幅`
    : '上涨中(贴波高)'
  return `本轮: ${w.low_date} 波低 → ${w.high_date} 波高,涨幅 ${w.gain}%;${st}(合成序列基期 ${w.base_date})`
}

// 回调后距低:仍在上涨(new_high)显示 —,回调中显示「还+X%」(保住的涨幅)
function leftTxt(s) { return s.state === 'new_high' ? '—' : '还' + fmtSigned(s.gain_left) }
function leftTip(s) {
  return s.state === 'new_high'
    ? '仍在上涨,尚未回调(利润见「本轮涨幅」列)'
    : `回调后距本轮波低还剩 ${s.gain_left}% 涨幅(保住的利润)`
}

function chgCls(v) { return v == null ? '' : v > 0 ? 'up' : v < 0 ? 'down' : '' }
function fmtPct(v) { return v == null ? '—' : (v > 0 ? '+' : '') + Number(v).toFixed(2) + '%' }
function fmtSigned(v) { return v == null ? '—' : (v > 0 ? '+' : '') + Number(v).toFixed(2) + '%' }
function fmtNum(v) { return v == null ? '—' : Number(v).toFixed(2) }
function fmtAmt(v) {
  if (v == null) return '—'
  return v >= 1e8 ? (v / 1e8).toFixed(1) + '亿' : (v / 1e4).toFixed(0) + '万'
}
function stateLabel(s) {
  return { new_high: '创新高', pulling: '回调中', pulled: '已回落' }[s] || '—'
}
function goStock(code) { if (code) window.open(router.resolve(`/stock/${code}`).href, '_blank') }

async function load(force = false) {
  const ck = `${kind.value}:${threshold.value}`
  if (!force && _cache[ck]) { data.value = _cache[ck]; return }
  loading.value = true
  errorMsg.value = ''
  try {
    const res = await axios.get('/api/overheat', { params: { kind: kind.value, threshold: threshold.value, refresh: force } })
    data.value = res.data
    if (res.data?.boards?.length) _cache[ck] = res.data
    expanded.clear()
  } catch (e) {
    errorMsg.value = e.response?.data?.detail || '超涨数据获取失败'
    data.value = null
  }
  loading.value = false
}

function switchKind(k) {
  if (kind.value === k) return
  kind.value = k
  load()
}

onMounted(() => { load() })
</script>

<style scoped>
.overheat-panel { display: flex; flex-direction: column; gap: 12px; }

.toolbar { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.view-tabs { display: flex; align-items: center; gap: 3px; background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-md); padding: 3px; }
.view-tab { padding: 6px 13px; border-radius: calc(var(--radius-md) - 2px); background: transparent; border: none; color: var(--text-3); font-size: 13px; cursor: pointer; transition: all 0.15s; }
.view-tab:hover { color: var(--text-1); }
.view-tab.active { background: var(--bg-elevated); color: var(--text-1); box-shadow: 0 1px 3px rgba(15,23,42,0.12); }
.toolbar-right { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.sort-select { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-sm); color: var(--text-2); font-size: 12.5px; padding: 5px 8px; cursor: pointer; }
.btn-sm { padding: 5px 12px; font-size: 12px; }
.btn-ghost { background: transparent; border: 1px solid var(--border); border-radius: var(--radius-sm); color: var(--text-2); cursor: pointer; }
.btn-ghost:disabled { opacity: 0.5; cursor: wait; }

.doc-card { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-md); padding: 12px 16px; display: flex; flex-direction: column; gap: 8px; }
.doc-line { margin: 0; font-size: 12px; color: var(--text-2); line-height: 1.75; }
.doc-line b { color: var(--text-1); }

.meta-bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 12.5px; color: var(--text-2); }
.meta-bar .dot { color: var(--text-3); opacity: 0.6; }
.text-dim { color: var(--text-3); }
.up { color: var(--up); }
.down { color: var(--down); }

.state-box { padding: 40px 16px; text-align: center; color: var(--text-3); font-size: 13px; background: var(--bg-surface); border: 1px dashed var(--border); border-radius: var(--radius-md); }
.state-box.err { color: var(--up); border-color: rgba(220,38,38,0.35); }

/* 直方图 */
.hist-card { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-md); padding: 10px 14px 4px; }
.hist-title { font-size: 12px; font-weight: 600; color: var(--text-3); margin-bottom: 2px; }
.hist-chart { height: 128px; width: 100%; }

/* 板块表 */
.boards-table-wrap { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-md); overflow: hidden; }
.boards-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.boards-table th { padding: 8px 10px; font-size: 11px; font-weight: 600; color: var(--text-3); white-space: nowrap; text-align: right; border-bottom: 1px solid var(--border); background: var(--bg-elevated); }
.boards-table th.ta-l { text-align: left; }
.boards-table th.hl-th { color: var(--up); }
.boards-table td { padding: 7px 10px; text-align: right; border-bottom: 1px solid var(--border); white-space: nowrap; font-variant-numeric: tabular-nums; }
.boards-table td.ta-l { text-align: left; }
.ta-l { text-align: left; }
.num { font-variant-numeric: tabular-nums; }
.dim { color: var(--text-3); }
.w7 { font-weight: 700; }
.board-row { cursor: pointer; transition: background 0.12s; }
.board-row:hover { background: var(--bg-elevated); }
.expand-arrow { display: inline-block; width: 16px; color: var(--text-3); transition: transform 0.15s; }
.expand-arrow.open { transform: rotate(90deg); }
.board-name { font-weight: 700; color: var(--text-1); font-size: 13px; }
.expand-row td { padding: 0; border-bottom: 1px solid var(--border); background: var(--bg-elevated); }
.expand-inner { padding: 8px 12px 10px 30px; }

/* 领涨个股 chips */
.top-stocks { max-width: 380px; }
.ts-chip { display: inline-flex; align-items: baseline; gap: 3px; font-size: 11.5px; color: var(--text-1); background: var(--bg-elevated); border-radius: 4px; padding: 2px 7px; margin: 1px 4px 1px 0; cursor: pointer; }
.ts-chip:hover { text-decoration: underline; }
.ts-g { font-style: normal; font-size: 10.5px; color: var(--text-3); font-variant-numeric: tabular-nums; }
.ts-g.deep { color: var(--up); font-weight: 600; }

/* 板块本轮涨幅列的回调小徽标 */
.wave-badge { font-size: 10px; font-weight: 600; color: var(--down); background: rgba(22, 163, 74, 0.10); border-radius: 999px; padding: 1px 6px; margin-left: 4px; white-space: nowrap; }
.wave-badge.left-badge { color: var(--text-3); background: var(--bg-elevated); }

/* 可排序表头 */
th.sortable { cursor: pointer; user-select: none; }
th.sortable:hover { color: var(--text-2); }
th.sortable.active { color: var(--accent); }
th .arr { display: inline-block; width: 11px; font-style: normal; font-size: 8.5px; opacity: 0.85; }

/* 全市场榜 */
.market-view { display: flex; flex-direction: column; gap: 8px; }
.market-filter { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-sm); color: var(--text-1); font-size: 12.5px; padding: 6px 10px; width: 240px; outline: none; }
.market-filter:focus { border-color: var(--accent); }
.stock-row { cursor: pointer; }
.stock-row:hover { background: var(--bg-elevated); }
.rank { font-size: 11px; width: 30px; }
.s-name { font-weight: 600; color: var(--text-1); margin-right: 6px; }
.s-code { font-size: 11px; color: var(--text-3); }
.s-board { font-size: 11.5px; }
tbody tr.stale .s-name, tbody tr.stale .num { opacity: 0.6; }

.state-badge { font-size: 10.5px; font-weight: 600; border-radius: 999px; padding: 2px 8px; white-space: nowrap; }
.s-new_high { color: var(--up); background: rgba(220, 38, 38, 0.10); }
.s-pulling { color: var(--down); background: rgba(22, 163, 74, 0.10); }
.s-pulled { color: var(--text-2); background: var(--bg-elevated); }

@media (max-width: 900px) {
  .toolbar { flex-direction: column; align-items: flex-start; }
}
</style>
