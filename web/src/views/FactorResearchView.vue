<template>
  <div class="fr-view">

    <!-- ── 配置卡 ─────────────────────────────────────────────────── -->
    <div class="card cfg-card">
      <div class="cfg-head">
        <h2>因子研究 <span class="qf-en">Factor Lab</span></h2>
        <span class="hint">选几个指标, 全市场算一遍, 看哪个真能预测涨跌</span>
      </div>

      <div class="cfg-grid">
        <div class="cfg-col cfg-col-wide">
          <div class="cfg-label">
            选指标 <span class="cnt">{{ form.factors.length }}/{{ availableFactors.length }}</span>
            <button class="link-btn" @click="selectAll">全选</button>
            <button class="link-btn" @click="form.factors = []">清空</button>
          </div>
          <div class="factor-chips">
            <button v-for="f in availableFactors" :key="f.name"
              :class="['chip', { on: form.factors.includes(f.name) }]"
              :title="f.description"
              @click="toggleFactor(f.name)">
              {{ label(f.name).cn }}
            </button>
          </div>
        </div>

        <div class="cfg-col">
          <div class="cfg-label">研究范围</div>
          <select v-model="form.universe" class="sel">
            <option value="all">全市场(约5200只)</option>
            <option value="custom">自定义股票池</option>
          </select>
          <textarea v-if="form.universe === 'custom'" v-model="form.codesText"
            class="codes-area" rows="2"
            placeholder="逗号分隔, 如 000001,000002,600519"></textarea>
        </div>

        <div class="cfg-col">
          <div class="cfg-label">回看天数</div>
          <input type="number" v-model.number="form.lookback_days" min="60" max="500" class="num" />
        </div>
        <div class="cfg-col">
          <div class="cfg-label">分档数</div>
          <input type="number" v-model.number="form.n_layers" min="3" max="10" class="num" />
        </div>
      </div>

      <button class="run-btn" :disabled="!canRun || running" @click="run">
        {{ running ? '研究中…' : (form.factors.length ? '开始研究' : '请先选指标') }}
      </button>
    </div>

    <!-- ── 历史研究 ─────────────────────────────────────────────── -->
    <div v-if="history.length" class="card hist-card">
      <div class="hist-head">
        <span class="hist-title">🕘 历史研究 ({{ history.length }})</span>
        <button class="link-btn" @click="loadHistory">刷新</button>
      </div>
      <div class="hist-list">
        <button v-for="h in history" :key="h.job_id" class="hist-row"
          :class="[{ active: job?.job_id === h.job_id }, h.status]"
          @click="restoreJob(h.job_id)">
          <span class="hist-time">{{ fmtTime(h.created_at) }}</span>
          <span class="hist-factors">{{ h.factor_names.map(n => label(n).cn).join('、') }}</span>
          <span class="hist-meta">{{ h.n_stocks || '?' }}股 · {{ h.n_days || '?' }}日</span>
          <span class="hist-status">{{ histStatus(h.status) }}</span>
        </button>
      </div>
    </div>

    <!-- ── 进度 ───────────────────────────────────────────────────── -->
    <div v-if="job" class="card prog-card">
      <span class="status" :class="job.status">{{ statusText }}</span>
      <span v-if="job.phase" class="phase">{{ phaseLabel }} {{ job.progress?.done }}/{{ job.progress?.total }}</span>
      <span v-if="job.error" class="err">{{ job.error }}</span>
    </div>

    <!-- ── 结果 ───────────────────────────────────────────────────── -->
    <template v-if="result">
      <div class="card overview">
        <div class="ov-item"><span>指标数</span><b>{{ result.factor_names.length }}</b></div>
        <div class="ov-item"><span>股票数</span><b>{{ result.n_stocks }}</b></div>
        <div class="ov-item"><span>交易日</span><b>{{ result.n_days }}</b></div>
        <div class="ov-item"><span>数据量</span><b>{{ result.panel_rows.toLocaleString() }}行</b></div>
      </div>

      <!-- 结论: 一句话说清 -->
      <div class="card conc-card">
        <div class="conc-title">💡 结论</div>
        <div class="conc-text">{{ conclusion }}</div>
        <div v-if="usableFactors.length || badFactors.length" class="conc-tags">
          <template v-if="usableFactors.length">
            <span class="tag-label">能用的</span>
            <span v-for="f in usableFactors" :key="'u'+f.name" class="tag pos">{{ label(f.name).cn }}</span>
          </template>
          <template v-if="badFactors.length">
            <span class="tag-label">反向别用</span>
            <span v-for="f in badFactors" :key="'b'+f.name" class="tag neg">{{ label(f.name).cn }}</span>
          </template>
        </div>
      </div>

      <!-- 排行榜: 直接展开, 不折叠 -->
      <div class="card rank-card">
        <div class="rank-head">📊 各指标效果(按准度从高到低)</div>
        <div class="rank-list">
          <div v-for="f in rankedFactors" :key="f.name" class="rank-row" :class="grade(f).cls">
            <!-- 一行: 星级 + 中文名 + 大白话 + 评级 -->
            <div class="rank-main">
              <span class="star">{{ grade(f).star }}</span>
              <span class="fname">{{ label(f.name).cn }}</span>
              <span class="ftalk">{{ label(f.name).talk }}</span>
              <span class="gtxt">{{ grade(f).txt }}</span>
            </div>
            <!-- 直接展开: 一句人话 + 一张图 -->
            <div class="rank-detail">
              <div class="talk">{{ factorTalk(f) }}</div>
              <v-chart class="chart wide" :option="navOption(f)" autoresize />
            </div>
          </div>
        </div>
      </div>
    </template>

    <div v-else-if="!job" class="card empty">
      选几个指标, 点「开始研究」。全市场约 1-2 分钟出结果。
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import axios from 'axios'
import VChart from '../charts'

// 指标中文名 + 大白话 (name -> [中文名, 通俗说])
const FACTOR_LABEL = {
  momentum_5: ['动量5日', '追涨杀跌, A股常反向'],
  momentum_10: ['动量10日', '追涨杀跌'],
  momentum_20: ['动量20日', '追涨杀跌, A股常反向'],
  reversal_5: ['反转5日', '跌多了会反弹, A股有效'],
  reversal_10: ['反转10日', '跌多了会反弹'],
  reversal_20: ['反转20日', '中期反转'],
  roc_10: ['涨幅率10日', '阶段涨幅'],
  rsi_14: ['RSI超买超卖', '超买超卖指标'],
  macd_12_26_9: ['MACD', '趋势指标'],
  low_vol_20: ['低波动20日', '波动小, A股低波溢价'],
  low_vol_60: ['低波动60日', '长期低波, 稳'],
  atr_14: ['ATR振幅', '振幅'],
  atr_pct_14: ['振幅率14日', '波动幅度'],
  bb_width_20: ['布林带宽', '波动区间宽窄'],
  bb_pos_20: ['布林位置', '价位高低'],
  low_turnover_20: ['低换手20日', '成交不活跃, A股低换手溢价'],
  low_turnover_60: ['低换手60日', '长期低换手'],
  vol_ratio_20: ['量比20日', '放量缩量'],
  turnover_rate_20: ['换手率20日', '成交活跃度'],
  obv: ['能量潮OBV', '量价配合'],
  zscore_20: ['偏离度20日', '偏离均线程度'],
  dist_ma_5: ['离均线5日', '偏离均线'],
  dist_ma_20: ['离均线20日', '偏离均线'],
  sma_20: ['均线20日', '趋势'],
  ema_20: ['指数均线', '趋势'],
  ma_cross_10_30: ['均线交叉', '趋势信号'],
  stoch_14: ['随机指标', '超买超卖'],
  hl_range_20: ['高低幅度', '高低点范围'],
  close_to_high_20: ['近高程度', '距高点距离'],
  body_ratio: ['实体比', 'K线形态'],
}
function label(name) {
  const v = FACTOR_LABEL[name]
  return v ? { cn: v[0], talk: v[1] } : { cn: name, talk: '' }
}
// 星级: 基于 ICIR (准度+稳定性)
function grade(f) {
  const icir = f.ic_summary?.ICIR
  if (icir == null || Number.isNaN(icir)) return { star: '-', txt: '无数据', cls: 'none' }
  if (icir < 0) return { star: '❌', txt: '反向, 别用', cls: 'neg' }
  if (icir < 0.1) return { star: '⭐', txt: '偏弱', cls: 'weak' }
  if (icir < 0.3) return { star: '⭐⭐', txt: '有一定效果', cls: 'mid' }
  return { star: '⭐⭐⭐', txt: '明显有效', cls: 'pos' }
}
// 一句人话解读
function factorTalk(f) {
  const g = grade(f)
  const ls = f.layered?.metrics?.long_short_annual
  const lsTxt = (ls != null) ? `(买高分卖低分一年赚 ${(ls*100).toFixed(0)}%)` : ''
  if (g.cls === 'neg') return `这个指标方向反了 ${lsTxt}, 不能直接用, 或反过来理解`
  if (g.cls === 'weak') return `预测力偏弱, 曲线没怎么分开, 参考价值有限`
  if (g.cls === 'mid') return `有点效果 ${lsTxt}, 曲线有分开`
  if (g.cls === 'pos') return `效果明显 ${lsTxt}, 曲线分得开, 建议关注`
  return '数据不足'
}

const availableFactors = ref([])
const form = ref({
  factors: ['momentum_20', 'rsi_14', 'zscore_20', 'bb_pos_20', 'vol_ratio_20', 'atr_pct_14', 'reversal_5', 'reversal_20', 'low_vol_20', 'low_turnover_20'],
  universe: 'all',
  codesText: '',
  lookback_days: 120,
  n_layers: 5,
})
const job = ref(null)
const result = ref(null)
const running = ref(false)
const history = ref([])
let pollTimer = null

onMounted(async () => {
  try {
    const res = await axios.get('/api/factor-research/factors')
    availableFactors.value = res.data
  } catch (e) {
    console.error('拉指标列表失败', e)
  }
  // 恢复上次研究: 刷新/重开页面不丢结果
  const lastJobId = localStorage.getItem('fr_job_id')
  if (lastJobId) {
    try {
      const res = await axios.get(`/api/factor-research/${lastJobId}`)
      job.value = res.data
      if (res.data.status === 'done') {
        result.value = res.data.result
      } else if (res.data.status === 'running') {
        running.value = true
        pollTimer = setInterval(poll, 1500)
      }
    } catch (e) {
      localStorage.removeItem('fr_job_id')  // 后端已无此 job(重启过), 清掉
    }
  }
  loadHistory()
})

async function loadHistory() {
  try {
    const res = await axios.get('/api/factor-research/history')
    history.value = res.data || []
  } catch (e) {
    console.error('拉历史失败', e)
  }
}
async function restoreJob(jobId) {
  try {
    const res = await axios.get(`/api/factor-research/${jobId}`)
    job.value = res.data
    if (res.data.status === 'done') {
      result.value = res.data.result
      running.value = false
      if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
    } else if (res.data.status === 'running') {
      running.value = true
      pollTimer = setInterval(poll, 1500)
    }
    localStorage.setItem('fr_job_id', jobId)
    history.value = history.value.map(h => h.job_id === jobId ? { ...h, ...res.data } : h)
  } catch (e) {
    console.error('恢复历史失败', e)
  }
}
function fmtTime(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  const hh = String(d.getHours()).padStart(2, '0')
  const mi = String(d.getMinutes()).padStart(2, '0')
  return `${mm}-${dd} ${hh}:${mi}`
}
const STATUS_TXT = { queued: '排队', running: '研究中', done: '完成', error: '出错' }
function histStatus(s) { return STATUS_TXT[s] || s }

const canRun = computed(() =>
  form.value.factors.length > 0 &&
  (form.value.universe !== 'custom' || form.value.codesText.trim())
)
const statusText = computed(() => ({
  queued: '排队中', running: '研究中', done: '完成', error: '出错',
}[job.value?.status] || ''))
const phaseLabel = computed(() => ({
  panel: '取数+算指标', analysis: '分析',
}[job.value?.phase] || job.value?.phase || ''))

// 排行: 按 ICIR 降序
const rankedFactors = computed(() => {
  if (!result.value) return []
  return [...result.value.factors].sort((a, b) =>
    (b.ic_summary?.ICIR ?? -999) - (a.ic_summary?.ICIR ?? -999)
  )
})
const usableFactors = computed(() => rankedFactors.value.filter(f => (f.ic_summary?.ICIR ?? 0) >= 0.1))
const badFactors = computed(() => rankedFactors.value.filter(f => (f.ic_summary?.ICIR ?? 0) < 0))
const conclusion = computed(() => {
  const arr = rankedFactors.value
  if (!arr.length) return ''
  const best = arr[0]
  const worst = arr[arr.length - 1]
  const bi = best.ic_summary?.ICIR ?? 0
  const wi = worst.ic_summary?.ICIR ?? 0
  const parts = []
  if (bi >= 0.3) parts.push(`「${label(best.name).cn}」效果最明显`)
  else if (bi >= 0.1) parts.push(`「${label(best.name).cn}」相对最准`)
  else parts.push('这些指标预测力都偏弱, 样本可能太小, 建议选「全市场」重跑')
  if (wi < 0) parts.push(`「${label(worst.name).cn}」方向反了, 别用`)
  return parts.join('；')
})

function toggleFactor(name) {
  const i = form.value.factors.indexOf(name)
  if (i >= 0) form.value.factors.splice(i, 1)
  else form.value.factors.push(name)
}
function selectAll() {
  form.value.factors = availableFactors.value.map(f => f.name)
}

async function run() {
  result.value = null
  const codes = form.value.universe === 'custom'
    ? form.value.codesText.split(/[\s,，]+/).map(s => s.trim()).filter(Boolean)
    : undefined
  try {
    running.value = true
    const res = await axios.post('/api/factor-research/run', {
      factor_names: form.value.factors,
      universe: form.value.universe,
      codes,
      lookback_days: form.value.lookback_days,
      n_layers: form.value.n_layers,
    })
    job.value = res.data
    localStorage.setItem('fr_job_id', res.data.job_id)
    pollTimer = setInterval(poll, 1500)
  } catch (e) {
    running.value = false
    job.value = { status: 'error', error: e.response?.data?.detail || e.message }
  }
}

async function poll() {
  if (!job.value?.job_id) return
  try {
    const res = await axios.get(`/api/factor-research/${job.value.job_id}`)
    job.value = res.data
    if (res.data.status === 'done') {
      clearInterval(pollTimer); pollTimer = null; running.value = false
      result.value = res.data.result
      loadHistory()
    } else if (res.data.status === 'error') {
      clearInterval(pollTimer); pollTimer = null; running.value = false
      loadHistory()
    }
  } catch (e) {
    console.error('轮询失败', e)
  }
}

onUnmounted(() => { if (pollTimer) clearInterval(pollTimer) })

// ── 图表(只留一张最直观的: 分档收益曲线) ──────────────────────
const NAV_COLORS = ['#e74c3c', '#c0392b', '#95a5a6', '#2ecc71', '#27ae60', '#16a085', '#8e44ad']

function navOption(f) {
  const nav = f.layered?.layer_nav || {}
  const keys = Object.keys(nav).sort((a, b) => +a - +b)
  if (!keys.length) return {}
  const dates = Object.keys(nav[keys[0]])
  return {
    title: { text: '把股票按这个指标分档, 各档收益曲线 —— 分得越开, 这个指标越有用', left: 'center', textStyle: { fontSize: 12 } },
    tooltip: { trigger: 'axis' },
    legend: { top: 26, type: 'scroll', data: keys.map(k => '第' + k + '档') },
    grid: { top: 60, left: 55, right: 15, bottom: 25 },
    xAxis: { type: 'category', data: dates, axisLabel: { fontSize: 10 } },
    yAxis: { type: 'value', scale: true, axisLabel: { fontSize: 10 } },
    color: NAV_COLORS,
    series: keys.map(k => ({
      name: '第' + k + '档', type: 'line', showSymbol: false,
      data: dates.map(d => nav[k][d]),
      lineStyle: { width: k == 1 || k == keys.length ? 2.5 : 1.2 },
    })),
  }
}
</script>

<style scoped>
.fr-view { max-width: 1100px; margin: 0 auto; padding: 16px; display: flex; flex-direction: column; gap: 14px; }
.card { background: var(--bg-surface); border-radius: 10px; padding: 16px 18px; box-shadow: 0 1px 4px rgba(0,0,0,.07); }
.cfg-head { display: flex; align-items: baseline; gap: 12px; margin-bottom: 12px; flex-wrap: wrap; }
.cfg-head h2 { font-size: 18px; margin: 0; }
.hint { font-size: 12px; color: #95a5a6; }
.cfg-grid { display: grid; grid-template-columns: 1fr 1fr 120px 120px; gap: 14px; margin-bottom: 14px; }
.cfg-col-wide { grid-column: 1 / -1; }
.cfg-label { font-size: 12px; color: #7f8c8d; margin-bottom: 6px; display: flex; align-items: center; gap: 8px; }
.cnt { color: #3498db; font-weight: 600; }
.link-btn { background: none; border: none; color: #3498db; cursor: pointer; font-size: 12px; padding: 0; }
.link-btn:hover { text-decoration: underline; }
.factor-chips { display: flex; flex-wrap: wrap; gap: 6px; max-height: 120px; overflow-y: auto; }
.chip { padding: 4px 10px; border: 1px solid #dce0e6; border-radius: 14px; background: #f8f9fb; font-size: 12px; cursor: pointer; transition: all .15s; }
.chip:hover { border-color: #3498db; }
.chip.on { background: #3498db; color: #fff; border-color: #3498db; }
.sel, .num, .codes-area { width: 100%; padding: 6px 8px; border: 1px solid #dce0e6; border-radius: 6px; font-size: 13px; box-sizing: border-box; }
.codes-area { margin-top: 6px; resize: vertical; }
.run-btn { padding: 10px 24px; background: #3498db; color: #fff; border: none; border-radius: 8px; font-size: 14px; cursor: pointer; }
.run-btn:disabled { background: #bdc3c7; cursor: not-allowed; }
.prog-card { display: flex; gap: 16px; align-items: center; font-size: 13px; flex-wrap: wrap; }
.status { font-weight: 600; }
.status.running { color: #f39c12; } .status.done { color: #27ae60; } .status.error { color: #e74c3c; }
.phase { color: #7f8c8d; }
.err { color: #e74c3c; }
.overview { display: flex; gap: 24px; align-items: center; flex-wrap: wrap; }
.ov-item { display: flex; flex-direction: column; }
.ov-item span { font-size: 11px; color: #95a5a6; }
.ov-item b { font-size: 17px; }

/* 结论卡 */
.conc-card { border-left: 4px solid #3498db; }
.conc-title { font-size: 15px; font-weight: 600; margin-bottom: 6px; }
.conc-text { font-size: 14px; color: #2c3e50; margin-bottom: 10px; line-height: 1.6; }
.conc-tags { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.tag-label { font-size: 12px; color: #7f8c8d; margin-right: 2px; }
.tag { padding: 3px 10px; border-radius: 12px; font-size: 12px; font-weight: 500; }
.tag.pos { background: #e8f8f0; color: #27ae60; border: 1px solid #27ae6033; }
.tag.neg { background: #fdecea; color: #e74c3c; border: 1px solid #e74c3c33; }

/* 排行榜 (直接展开) */
.rank-card { padding: 14px 18px; }
.rank-head { font-size: 15px; font-weight: 600; margin-bottom: 10px; }
.rank-list { display: flex; flex-direction: column; gap: 12px; }
.rank-row { border: 1px solid var(--bg-hover); border-radius: 8px; overflow: hidden; }
.rank-row.pos { border-left: 4px solid #27ae60; }
.rank-row.mid { border-left: 4px solid #f39c12; }
.rank-row.weak { border-left: 4px solid #bdc3c7; }
.rank-row.neg { border-left: 4px solid #e74c3c; }
.rank-row.none { border-left: 4px solid #ecf0f1; }
.rank-main { display: flex; align-items: center; gap: 12px; padding: 12px 14px; flex-wrap: wrap; background: #fafbfc; }
.star { font-size: 15px; min-width: 50px; }
.fname { font-size: 15px; font-weight: 600; color: #2c3e50; min-width: 100px; }
.ftalk { font-size: 12px; color: #95a5a6; flex: 1; min-width: 120px; }
.gtxt { font-size: 12px; font-weight: 600; padding: 3px 10px; border-radius: 10px; }
.rank-row.pos .gtxt { background: #e8f8f0; color: #27ae60; }
.rank-row.mid .gtxt { background: #fef5e7; color: #f39c12; }
.rank-row.weak .gtxt { background: #f4f6f8; color: #95a5a6; }
.rank-row.neg .gtxt { background: #fdecea; color: #e74c3c; }
.rank-detail { padding: 12px 14px; }
.talk { font-size: 13px; color: #2c3e50; margin-bottom: 10px; line-height: 1.5; }
.chart { height: 300px; border: 1px solid var(--bg-hover); border-radius: 6px; background: var(--bg-surface); }
.chart.wide { width: 100%; }
.empty { text-align: center; color: #95a5a6; padding: 40px; }

/* 历史列表 */
.hist-card { padding: 12px 18px; }
.hist-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
.hist-title { font-size: 14px; font-weight: 600; color: #2c3e50; }
.hist-list { display: flex; flex-direction: column; gap: 6px; max-height: 240px; overflow-y: auto; }
.hist-row { display: flex; align-items: center; gap: 10px; padding: 8px 10px; border: 1px solid var(--bg-hover); border-radius: 6px; background: #fafbfc; cursor: pointer; text-align: left; font-size: 12px; transition: all .15s; }
.hist-row:hover { border-color: #3498db; background: var(--bg-surface); }
.hist-row.active { border-color: #3498db; background: #ebf5fb; }
.hist-time { color: #95a5a6; min-width: 82px; }
.hist-factors { flex: 1; color: #2c3e50; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hist-meta { color: #7f8c8d; }
.hist-status { padding: 2px 8px; border-radius: 8px; font-weight: 600; }
.hist-status.done { background: #e8f8f0; color: #27ae60; }
.hist-status.running { background: #fef5e7; color: #f39c12; }
.hist-status.error { background: #fdecea; color: #e74c3c; }
.hist-status.queued { background: #f4f6f8; color: #95a5a6; }
@media (max-width: 760px) {
  .cfg-grid { grid-template-columns: 1fr 1fr; }
  .ftalk { display: none; }
}
</style>
