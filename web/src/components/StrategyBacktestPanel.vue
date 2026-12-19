<template>
  <div class="bt-panel">
    <div class="bt-head">
      <div>
        <div class="bt-title">策略回测 · 历史截面重构</div>
        <div class="bt-sub">限定周期用所选策略在历史 K 线上重跑选股 + 组合模拟，看收益率曲线；后台运行，曲线随计算逐步生长</div>
      </div>
      <button class="bt-close" title="关闭" @click="$emit('close')">✕</button>
    </div>

    <!-- 表单 -->
    <div class="bt-form">
      <label class="bt-field">
        <span>策略</span>
        <select v-model="form.strategy">
          <option v-for="s in STRATS" :key="s.key" :value="s.key" :disabled="!s.ok">
            {{ s.label }}{{ s.ok ? '' : '（竞价型，不可回测）' }}
          </option>
        </select>
      </label>
      <label class="bt-field">
        <span>周期</span>
        <select v-model="form.preset" @change="applyPreset">
          <option value="1m">近1月</option>
          <option value="3m">近3月</option>
          <option value="6m">近6月</option>
          <option value="1y">近1年</option>
          <option value="custom">自定义</option>
        </select>
      </label>
      <template v-if="form.preset === 'custom'">
        <label class="bt-field">
          <span>开始</span>
          <input v-model="form.start" type="date" :max="form.end" />
        </label>
        <label class="bt-field">
          <span>结束</span>
          <input v-model="form.end" type="date" :max="todayStr" />
        </label>
      </template>
      <label class="bt-field">
        <span>每日TopN</span>
        <select v-model.number="form.topN">
          <option :value="5">5 只</option>
          <option :value="10">10 只</option>
          <option :value="20">20 只</option>
        </select>
      </label>
      <label class="bt-field">
        <span>本金</span>
        <input v-model.number="form.capital" type="number" min="100000" step="100000" />
      </label>
      <label class="bt-field">
        <span>最长持有(日)</span>
        <input v-model.number="form.maxHold" type="number" min="3" max="60" />
      </label>
      <button class="bt-run" :disabled="running" @click="run">{{ running ? '回测中…' : '开始回测' }}</button>
    </div>

    <!-- 运行态：进度条 + 阶段文案 -->
    <div v-if="running" class="bt-running">
      <div class="bt-phase">
        <span class="bt-spinner"></span>
        <span>{{ phaseText }}</span>
        <span class="bt-pct">{{ Math.round(progress * 100) }}%</span>
      </div>
      <div class="bt-bar"><div class="bt-bar-fill" :style="{ width: Math.min(100, progress * 100) + '%' }"></div></div>
    </div>
    <div v-if="error" class="bt-error">{{ error }}</div>

    <!-- 权益曲线（运行中=部分曲线实时生长；完成后=选中结果叠加对比） -->
    <div v-if="chartOption" class="bt-chart">
      <v-chart :option="chartOption" autoresize style="width:100%;height:300px" />
    </div>

    <!-- 已保存结果：多选叠加对比 -->
    <div v-if="results.length" class="bt-results">
      <div class="bt-res-title">已保存结果（勾选叠加对比）</div>
      <label v-for="r in results" :key="r.id" class="bt-res-item">
        <input type="checkbox" v-model="r.selected" />
        <span class="bt-res-dot" :style="{ background: r.color }"></span>
        <span class="bt-res-label">{{ r.label }}</span>
        <span :class="['bt-res-ret', r.stats.total_return_pct >= 0 ? 'up' : 'down']">
          {{ r.stats.total_return_pct >= 0 ? '+' : '' }}{{ r.stats.total_return_pct }}%
        </span>
        <span class="bt-res-excess">超额 {{ r.stats.excess_return_pct >= 0 ? '+' : '' }}{{ r.stats.excess_return_pct }}%</span>
        <button class="bt-res-del" title="删除该结果" @click.prevent="removeResult(r)">✕</button>
      </label>
    </div>

    <!-- 指标卡（取最新选中结果） -->
    <div v-if="focus" class="bt-stats">
      <div class="bt-stat"><div class="bt-stat-v" :class="focus.stats.total_return_pct >= 0 ? 'up' : 'down'">{{ fmtPct(focus.stats.total_return_pct) }}</div><div class="bt-stat-l">总收益</div></div>
      <div class="bt-stat"><div class="bt-stat-v" :class="focus.stats.annual_return_pct >= 0 ? 'up' : 'down'">{{ fmtPct(focus.stats.annual_return_pct) }}</div><div class="bt-stat-l">年化</div></div>
      <div class="bt-stat"><div class="bt-stat-v" :class="focus.stats.excess_return_pct >= 0 ? 'up' : 'down'">{{ fmtPct(focus.stats.excess_return_pct) }}</div><div class="bt-stat-l">超额(vs沪深300)</div></div>
      <div class="bt-stat"><div class="bt-stat-v down">{{ fmtPct(-Math.abs(focus.stats.max_drawdown_pct || 0)) }}</div><div class="bt-stat-l">最大回撤</div></div>
      <div class="bt-stat"><div class="bt-stat-v">{{ focus.stats.sharpe ?? '-' }}</div><div class="bt-stat-l">夏普</div></div>
      <div class="bt-stat"><div class="bt-stat-v">{{ fmtPct(focus.stats.win_rate_pct || 0) }}</div><div class="bt-stat-l">胜率</div></div>
      <div class="bt-stat"><div class="bt-stat-v">{{ focus.stats.n_trades ?? 0 }}</div><div class="bt-stat-l">交易笔数</div></div>
      <div class="bt-stat"><div class="bt-stat-v">{{ focus.stats.avg_hold_days ?? '-' }}</div><div class="bt-stat-l">平均持有(日)</div></div>
    </div>
    <div v-if="focus" class="bt-summary">{{ focus.summary }}</div>

    <!-- 交易明细折叠表 -->
    <details v-if="focus && focus.trades && focus.trades.length" class="bt-trades-wrap">
      <summary>交易明细（{{ focus.trades.length }} 笔）</summary>
      <div class="bt-trades-scroll">
        <table class="bt-trades">
          <thead>
            <tr><th>日期</th><th>代码</th><th>名称</th><th>方向</th><th>价格</th><th>数量</th><th>原因</th><th>盈亏</th></tr>
          </thead>
          <tbody>
            <tr v-for="(t, i) in focus.trades" :key="i">
              <td class="mono">{{ t.date }}</td>
              <td class="mono">{{ t.code }}</td>
              <td>{{ t.name }}</td>
              <td :class="t.side === 'buy' ? 'up' : 'down'">{{ t.side === 'buy' ? '买入' : '卖出' }}</td>
              <td class="mono">{{ t.price }}</td>
              <td class="mono">{{ t.volume }}</td>
              <td class="bt-reason">{{ reasonCn(t.reason) }}</td>
              <td class="mono" :class="(t.realized_pnl || 0) > 0 ? 'up' : (t.realized_pnl || 0) < 0 ? 'down' : ''">
                {{ t.side === 'sell' ? fmtMoney(t.realized_pnl) : '-' }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </details>

    <div class="bt-caveats">
      口径说明：历史截面重构为规则口径近似 —— momentum 用规则触发版（非 AI 评选），probe/dip/ambush 逐日重放与线上一致的扫描函数；
      股票池按当前快照剔除 ST/退市/北交所近似历史，市值/换手类过滤缺历史快照已省略。成交口径与模拟盘一致：
      信号次日开盘等权买入（开盘高于买价 3% 放弃、不追高）、当日触及止损/目标按触价成交（T+1、含佣金印花税）、持有满 N 个交易日收盘卖出、期末强平。
      超短量价（ultra）为盘前竞价型策略，日线无法还原，不支持回测。重构为全市场逐日扫描，probe/dip/ambush 跑一年约需 1-4 分钟，请耐心等待。
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import axios from 'axios'
import VChart from '../charts'

const props = defineProps({ strategy: { type: String, default: 'momentum' } })
defineEmits(['close'])

const STRATS = [
  { key: 'momentum', label: '动能买点', ok: true },
  { key: 'addsig', label: '补仓信号', ok: true },
  { key: 'probe', label: '试盘点', ok: true },
  { key: 'dip', label: '大跌抄底', ok: true },
  { key: 'ambush', label: '低吸埋伏', ok: true },
  { key: 'ultra', label: '超短量价', ok: false },
]
const STRAT_CN = Object.fromEntries(STRATS.map(s => [s.key, s.label]))
const PRESET_DAYS = { '1m': 30, '3m': 91, '6m': 182, '1y': 365 }
const PALETTE = ['#2563eb', '#16a34a', '#ea580c', '#7c3aed', '#db2777', '#0891b2']
const REASON_CN = {
  stop_loss: '止损', take_profit: '止盈', max_hold: '到期卖出', period_end: '期末强平', ai_pick: '策略信号',
}

const todayStr = new Date().toISOString().slice(0, 10)
const _fmtD = d => d.toISOString().slice(0, 10)
const _shift = days => { const d = new Date(); d.setDate(d.getDate() - days); return _fmtD(d) }

const form = reactive({
  strategy: STRATS.some(s => s.key === props.strategy && s.ok) ? props.strategy : 'momentum',
  preset: '3m',
  start: _shift(91),
  end: todayStr,
  topN: 10,
  capital: 1000000,
  maxHold: 20,
})

// 父 tab 切换时同步策略下拉（回测运行中不打断）
watch(() => props.strategy, v => { if (!running.value && STRATS.some(s => s.key === v && s.ok)) form.strategy = v })

function applyPreset() {
  if (form.preset === 'custom') return
  form.end = todayStr
  form.start = _shift(PRESET_DAYS[form.preset] || 91)
}

// ── 运行态 ──────────────────────────────────────────────────────────────
const running = ref(false)
const progress = ref(0)
const phase = ref('')
const error = ref('')
const live = ref({ curve: [], bench: [], initial: 0, strategy: '', label: '' })
let pollTimer = null
let jobId = null

const phaseText = computed(() => {
  if (phase.value === 'reconstruct') return '历史选股重构中（全市场逐日扫描）'
  if (phase.value === 'simulate') return '组合模拟中'
  if (phase.value === 'queued') return '排队中（同一时刻只跑一个回测）'
  return '启动中'
})

function stopPoll() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
}

async function run() {
  if (running.value) return
  error.value = ''
  if (!form.start || !form.end || form.end < form.start) { error.value = '请检查起止日期'; return }
  const days = Math.round((new Date(form.end) - new Date(form.start)) / 86400000)
  if (days > 365) { error.value = '回测区间过长（上限 365 自然日）'; return }

  running.value = true
  progress.value = 0
  phase.value = 'queued'
  live.value = { curve: [], bench: [], initial: form.capital, strategy: form.strategy,
                 label: `${STRAT_CN[form.strategy]} · ${form.start}~${form.end}` }
  try {
    const res = await axios.post('/api/ai-picks/backtest', {
      strategy: form.strategy, start: form.start, end: form.end,
      top_n: form.topN, initial_capital: form.capital, max_hold: form.maxHold,
    })
    jobId = res.data.job_id
    pollTimer = setInterval(poll, 2000)
    poll()
  } catch (e) {
    error.value = e.response?.data?.detail || '提交失败，请稍后重试'
    running.value = false
  }
}

async function poll() {
  if (!jobId) return
  try {
    const res = await axios.get(`/api/ai-picks/backtest/${jobId}`)
    const j = res.data
    progress.value = j.progress || 0
    phase.value = j.phase || ''
    if (j.equity_curve?.length) {
      live.value.curve = j.equity_curve
      live.value.bench = j.benchmark_curve || []
    }
    if (j.status === 'done') {
      stopPoll()
      running.value = false
      saveResult(j.result)
    } else if (j.status === 'error') {
      stopPoll()
      running.value = false
      error.value = j.error || '回测失败'
    }
  } catch (e) {
    if (e.response?.status === 404) {
      stopPoll(); running.value = false
      error.value = '任务已丢失（服务重启），请重新提交'
    }
    /* 其余瞬时错误下轮再试 */
  }
}

// ── 结果保存 / 叠加 ──────────────────────────────────────────────────────
const results = ref([])

function saveResult(result) {
  const id = `${form.strategy}|${form.start}|${form.end}|${form.topN}|${form.maxHold}`
  const prev = results.value.find(r => r.id === id)
  const color = prev?.color || PALETTE[results.value.length % PALETTE.length]
  if (prev) {
    Object.assign(prev, { stats: result.stats, trades: result.trades, summary: result.summary,
                          curve: result.equity_curve, bench: result.benchmark_curve, initial: form.capital })
    prev.selected = true
    return
  }
  results.value.push({
    id, color, selected: true,
    label: `${STRAT_CN[form.strategy] ?? form.strategy} · ${form.start}~${form.end} · Top${form.topN} · 持${form.maxHold}日`,
    strategy: form.strategy, stats: result.stats, trades: result.trades, summary: result.summary,
    curve: result.equity_curve, bench: result.benchmark_curve, initial: form.capital,
  })
}

function removeResult(r) {
  results.value = results.value.filter(x => x !== r)
}

const focus = computed(() => results.value.filter(r => r.selected).slice(-1)[0] || null)

// ── 图表：日期并集对齐，净值（equity/initial）叠加 ───────────────────────
const chartOption = computed(() => {
  const shown = running.value && live.value.curve.length
    ? [{ id: 'live', color: PALETTE[0], label: `${live.value.label}（计算中）`,
         curve: live.value.curve, bench: live.value.bench, initial: live.value.initial }]
    : results.value.filter(r => r.selected)
  if (!shown.length) return null

  // 日期并集（保持有序），各序列按日期对齐，缺日期留 null
  const dateSet = new Set()
  for (const s of shown) for (const p of s.curve) dateSet.add(p.date)
  const dates = [...dateSet].sort()

  const series = shown.map((s, i) => {
    const m = new Map(s.curve.map(p => [p.date, p.equity]))
    const data = dates.map(d => (m.get(d) == null ? null : +(m.get(d) / (s.initial || 1)).toFixed(4)))
    return { name: s.label, type: 'line', showSymbol: false, connectNulls: false,
             data, lineStyle: { width: i === 0 && running.value ? 2.5 : 2, color: s.color },
             itemStyle: { color: s.color },
             areaStyle: (i === 0 && shown.length === 1) ? { opacity: 0.06, color: s.color } : undefined }
  })
  // 基准：取第一个序列的基准线（同为初始本金归一）
  const b0 = shown[0]
  if (b0.bench?.length) {
    const m = new Map(b0.bench.map(p => [p.date, p.equity]))
    series.push({ name: '沪深300', type: 'line', showSymbol: false, connectNulls: false,
                  data: dates.map(d => (m.get(d) == null ? null : +(m.get(d) / (b0.initial || 1)).toFixed(4))),
                  lineStyle: { width: 1.5, type: 'dashed', color: '#94a3b8' },
                  itemStyle: { color: '#94a3b8' } })
  }
  return {
    backgroundColor: 'transparent',
    tooltip: { trigger: 'axis', valueFormatter: v => v == null ? '-' : v.toFixed(4) },
    legend: { top: 0, textStyle: { fontSize: 11 } },
    grid: { left: 46, right: 14, top: 28, bottom: 40 },
    xAxis: { type: 'category', data: dates, axisLabel: { fontSize: 10 } },
    yAxis: { type: 'value', scale: true, axisLabel: { fontSize: 10 } },
    dataZoom: dates.length > 90 ? [{ type: 'inside' }, { type: 'slider', height: 16, bottom: 6 }] : undefined,
    series,
  }
})

// ── 格式化 ──────────────────────────────────────────────────────────────
const fmtPct = v => (v == null ? '-' : `${v >= 0 ? '' : ''}${(+v).toFixed(2)}%`)
const fmtMoney = v => (v == null || v === 0 ? '-' : `${v >= 0 ? '+' : ''}${Math.round(v).toLocaleString()}`)
const reasonCn = r => REASON_CN[r] || r || '-'

onBeforeUnmount(stopPoll)
</script>

<style scoped>
.bt-panel { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-lg); padding: 14px 16px; margin-bottom: 14px; }
.bt-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; margin-bottom: 10px; }
.bt-title { font-size: 14px; font-weight: 700; color: var(--text-1); }
.bt-sub { font-size: 11.5px; color: var(--text-3); margin-top: 3px; line-height: 1.5; }
.bt-close { border: none; background: var(--bg-hover); color: var(--text-3); width: 24px; height: 24px; border-radius: 6px; cursor: pointer; font-size: 12px; flex-shrink: 0; }
.bt-close:hover { color: var(--text-1); }

.bt-form { display: flex; flex-wrap: wrap; gap: 8px; align-items: flex-end; }
.bt-field { display: flex; flex-direction: column; gap: 3px; font-size: 11px; color: var(--text-3); }
.bt-field select, .bt-field input { background: var(--bg-base); border: 1px solid var(--border); border-radius: var(--radius-md); color: var(--text-1); font-size: 12px; padding: 5px 8px; min-width: 0; }
.bt-field input[type="number"] { width: 96px; }
.bt-field input[type="date"] { width: 128px; }
.bt-run { margin-left: auto; border: none; background: var(--accent); color: #fff; font-size: 12.5px; font-weight: 600; padding: 7px 18px; border-radius: var(--radius-md); cursor: pointer; }
.bt-run:disabled { opacity: 0.55; cursor: not-allowed; }

.bt-running { margin-top: 10px; }
.bt-phase { display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--text-2); }
.bt-pct { font-family: var(--font-mono); font-weight: 700; color: var(--accent); }
.bt-spinner { width: 12px; height: 12px; border: 2px solid var(--border); border-top-color: var(--accent); border-radius: 50%; animation: bt-spin 0.8s linear infinite; }
@keyframes bt-spin { to { transform: rotate(360deg); } }
.bt-bar { height: 6px; background: var(--bg-base); border-radius: 3px; margin-top: 6px; overflow: hidden; }
.bt-bar-fill { height: 100%; background: var(--accent); border-radius: 3px; transition: width 0.5s ease; }
.bt-error { margin-top: 8px; font-size: 12px; color: var(--danger); background: rgba(220,38,38,0.07); border: 1px solid rgba(220,38,38,0.25); border-radius: var(--radius-md); padding: 8px 12px; }

.bt-chart { margin-top: 12px; }
.bt-results { margin-top: 10px; display: flex; flex-direction: column; gap: 4px; }
.bt-res-title { font-size: 11.5px; color: var(--text-3); }
.bt-res-item { display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--text-2); cursor: pointer; }
.bt-res-dot { width: 10px; height: 10px; border-radius: 3px; flex-shrink: 0; }
.bt-res-label { color: var(--text-1); }
.bt-res-ret { font-family: var(--font-mono); font-weight: 700; }
.bt-res-excess { font-size: 11px; color: var(--text-3); }
.bt-res-del { border: none; background: transparent; color: var(--text-3); cursor: pointer; font-size: 11px; }
.bt-res-del:hover { color: var(--danger); }

.bt-stats { margin-top: 12px; display: grid; grid-template-columns: repeat(auto-fit, minmax(96px, 1fr)); gap: 8px; }
.bt-stat { background: var(--bg-base); border-radius: var(--radius-md); padding: 8px 10px; }
.bt-stat-v { font-size: 16px; font-weight: 800; font-family: var(--font-mono); color: var(--text-1); line-height: 1.2; }
.bt-stat-l { font-size: 10.5px; color: var(--text-3); margin-top: 2px; }
.up { color: var(--danger); }
.down { color: var(--success); }
.bt-summary { margin-top: 8px; font-size: 11.5px; color: var(--text-3); line-height: 1.6; }

.bt-trades-wrap { margin-top: 10px; }
.bt-trades-wrap summary { font-size: 12px; color: var(--text-2); cursor: pointer; user-select: none; }
.bt-trades-scroll { max-height: 320px; overflow: auto; margin-top: 6px; border: 1px solid var(--border); border-radius: var(--radius-md); }
.bt-trades { width: 100%; border-collapse: collapse; font-size: 11.5px; }
.bt-trades th { position: sticky; top: 0; background: var(--bg-base); color: var(--text-3); font-weight: 600; text-align: left; padding: 6px 10px; border-bottom: 1px solid var(--border); }
.bt-trades td { padding: 5px 10px; border-bottom: 1px solid var(--border); color: var(--text-2); }
.bt-trades tr:last-child td { border-bottom: none; }
.bt-reason { max-width: 200px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mono { font-family: var(--font-mono); }

.bt-caveats { margin-top: 10px; font-size: 10.5px; color: var(--text-3); line-height: 1.7; background: var(--bg-base); border-radius: var(--radius-md); padding: 8px 12px; }
</style>
