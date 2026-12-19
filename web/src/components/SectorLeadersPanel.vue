<template>
  <div class="leaders-panel">
    <!-- 工具栏 -->
    <div class="toolbar">
      <div class="view-tabs">
        <button v-for="k in KINDS" :key="k.key" :class="['view-tab', kind === k.key ? 'active' : '']"
                @click="switchKind(k.key)">{{ k.label }}</button>
      </div>
      <div class="toolbar-right">
        <select v-model="sortBy" class="sort-select" title="板块排序">
          <option value="amount">按板块成交额</option>
          <option value="change_pct">按板块涨跌幅</option>
          <option value="vol_score">按量价龙头评分</option>
          <option value="resonance">共振优先</option>
        </select>
        <button class="btn-ghost btn-sm" :disabled="loading" @click="load(true)">
          {{ loading ? '计算中…' : '刷新' }}
        </button>
        <button class="btn-ghost btn-sm" @click="showDoc = !showDoc">
          {{ showDoc ? '收起说明' : '策略说明' }}
        </button>
      </div>
    </div>

    <!-- 策略说明(可折叠) -->
    <div v-if="showDoc" class="doc-card">
      <div class="doc-grid">
        <div class="doc-col">
          <div class="doc-title">基本面龙头 · 板块核心资产(定盘星)</div>
          <div v-for="f in DOC.fund" :key="f.k" class="doc-row">
            <span class="doc-w">{{ f.w }}</span><span class="doc-l">{{ f.k }}</span><span class="doc-d">{{ f.d }}</span>
          </div>
        </div>
        <div class="doc-col">
          <div class="doc-title">市场量价龙头 · 资金焦点(人气王)</div>
          <div v-for="f in DOC.vol" :key="f.k" class="doc-row">
            <span class="doc-w">{{ f.w }}</span><span class="doc-l">{{ f.k }}</span><span class="doc-d">{{ f.d }}</span>
          </div>
        </div>
      </div>
      <p class="doc-note">
        评分 = 各因子在<b>板块内</b>的横截面分位按权重合成(缺因子自动归一)。
        双龙头为同一只股票时标记「共振」= 基本面与资金双重认可的 strongest 信号;
        基本面龙头与量价龙头严重分化(大盘白马 vs 小盘题材)则提示板块内部结构极端。
        成交额为近5日均值;量价历史基于本地日K(涨停按 20cm/10cm 区分阈值)。
      </p>
    </div>

    <!-- 概览条 -->
    <div v-if="data" class="meta-bar">
      <span>{{ data.kind_label }} {{ data.count }} 个</span>
      <span class="dot">·</span>
      <span>业绩期 {{ data.perf_period }}(覆盖 {{ Math.round((data.perf_coverage || 0) * 100) }}%)</span>
      <template v-if="data.summary">
        <span class="dot">·</span>
        <span>双龙头共振 <b :class="data.summary.resonance_count ? 'up' : ''">{{ data.summary.resonance_count }}</b> 个</span>
        <span v-if="data.summary.resonance_boards?.length" class="res-names">
          {{ data.summary.resonance_boards.join('、') }}
        </span>
      </template>
      <span class="dot">·</span><span class="text-dim">生成于 {{ (data.generated_at || '').replace('T', ' ') }}</span>
    </div>

    <!-- 加载/错误/空态 -->
    <div v-if="loading && !data" class="state-box">正在计算双龙头评分…(首次约 3-5 秒)</div>
    <div v-else-if="errorMsg" class="state-box err">{{ errorMsg }}</div>
    <div v-else-if="data && !data.boards?.length" class="state-box">
      {{ data.reason || '暂无板块数据(成分股预热中,稍后刷新)' }}
    </div>

    <!-- 板块卡片网格 -->
    <div v-if="data?.boards?.length" class="boards-grid">
      <div v-for="b in sortedBoards" :key="b.name" class="board-card">
        <div class="board-head">
          <span class="board-name" :title="b.name">{{ b.name }}</span>
          <span :class="(b.change_pct || 0) >= 0 ? 'up' : 'down'" class="board-chg">{{ fmtPct(b.change_pct) }}</span>
          <span class="board-meta">{{ b.stock_count }}只 · 5日均额 {{ fmtYi(b.amount) }}</span>
          <span v-if="b.resonance" class="res-badge" title="基本面龙头与量价龙头为同一只股票">共振</span>
        </div>
        <div class="leaders-row">
          <div class="leader-card fund" @click="goStock(b.fundamental?.code)">
            <div class="lc-head">
              <span class="lc-tag">基本面龙头</span>
              <span class="lc-score">{{ b.fundamental?.score ?? '—' }}</span>
            </div>
            <div class="lc-body">
              <span class="lc-name">{{ b.fundamental?.name || '—' }}</span>
              <span class="lc-code">{{ b.fundamental?.code || '' }}</span>
              <span v-if="b.fundamental?.change_pct != null"
                    :class="(b.fundamental.change_pct || 0) >= 0 ? 'up' : 'down'" class="lc-chg">{{ fmtPct(b.fundamental.change_pct) }}</span>
            </div>
            <div v-if="b.fundamental?.reason" class="lc-reason">{{ b.fundamental.reason }}</div>
            <div class="lc-stats">
              <span>市值 {{ fmtCap(b.fundamental?.market_cap) }}</span>
              <span>PE {{ b.fundamental?.pe ?? '—' }}</span>
              <span>净利增速 {{ b.fundamental?.growth != null ? fmtPct(b.fundamental.growth) : '—' }}</span>
            </div>
            <div v-if="b.fund_ladder?.length" class="lc-ladder">
              梯队:
              <span v-for="s in b.fund_ladder" :key="s.code" class="lad-item"
                    @click.stop="goStock(s.code)">{{ s.name }}</span>
            </div>
          </div>

          <div class="leader-card vol" @click="goStock(b.volume?.code)">
            <div class="lc-head">
              <span class="lc-tag">量价龙头</span>
              <span class="lc-score">{{ b.volume?.score ?? '—' }}</span>
            </div>
            <div class="lc-body">
              <span class="lc-name">{{ b.volume?.name || '—' }}</span>
              <span class="lc-code">{{ b.volume?.code || '' }}</span>
              <span v-if="b.volume?.change_pct != null"
                    :class="(b.volume.change_pct || 0) >= 0 ? 'up' : 'down'" class="lc-chg">{{ fmtPct(b.volume.change_pct) }}</span>
            </div>
            <div v-if="b.volume?.reason" class="lc-reason">{{ b.volume.reason }}</div>
            <div class="lc-stats">
              <span>60日 {{ fmtPct(b.volume?.ret60) }}</span>
              <span>额占比 {{ b.volume?.amount_share != null ? b.volume.amount_share + '%' : '—' }}</span>
              <span>涨停 {{ b.volume?.limit_days ?? 0 }}次</span>
            </div>
            <div v-if="b.vol_ladder?.length" class="lc-ladder">
              梯队:
              <span v-for="s in b.vol_ladder" :key="s.code" class="lad-item"
                    @click.stop="goStock(s.code)">{{ s.name }}</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import axios from 'axios'

const router = useRouter()

const KINDS = [
  { key: 'sw', label: '申万一级' },
  { key: 'industry', label: '行业板块' },
  { key: 'concept', label: '概念板块' },
]
const DOC = {
  fund: [
    { k: '市值体量', w: '30%', d: '龙头要有定盘星的体量(权重股)' },
    { k: '净利规模', w: '25%', d: '累计归母净利,绝对赚钱能力' },
    { k: '净利同比', w: '20%', d: '成长性,避开夕阳巨头' },
    { k: '营收同比', w: '10%', d: '成长第二印证' },
    { k: '估值偏低', w: '15%', d: 'PE 越低越好(反向)' },
  ],
  vol: [
    { k: '60日动量', w: '25%', d: '中期涨幅,龙头领涨' },
    { k: '20日动量', w: '15%', d: '短期爆发力' },
    { k: '成交额占比', w: '25%', d: '个股/板块成交额,资金聚集度' },
    { k: '换手活跃', w: '10%', d: '交易活跃度' },
    { k: '涨停龙头', w: '10%', d: '近60日涨停天数,情绪龙头' },
    { k: '跑赢板块', w: '15%', d: '相对板块超额收益(欧奈尔RS)' },
  ],
}

const kind = ref('sw')
const sortBy = ref('amount')
const loading = ref(false)
const errorMsg = ref('')
const data = ref(null)
const showDoc = ref(false)
const _cache = {}

const sortedBoards = computed(() => {
  const bs = [...(data.value?.boards || [])]
  if (sortBy.value === 'change_pct') bs.sort((a, b) => (b.change_pct || 0) - (a.change_pct || 0))
  else if (sortBy.value === 'vol_score') bs.sort((a, b) => (b.volume?.score || 0) - (a.volume?.score || 0))
  else if (sortBy.value === 'resonance') bs.sort((a, b) => (b.resonance ? 1 : 0) - (a.resonance ? 1 : 0) || (b.amount || 0) - (a.amount || 0))
  else bs.sort((a, b) => (b.amount || 0) - (a.amount || 0))
  return bs
})

function fmtYi(v) { return v == null ? '—' : v >= 1e12 ? (v / 1e12).toFixed(1) + '万亿' : (v / 1e8).toFixed(0) + '亿' }
function fmtCap(v) { return v == null ? '—' : v >= 1e12 ? (v / 1e12).toFixed(2) + '万亿' : (v / 1e8).toFixed(0) + '亿' }
function fmtPct(v) {
  if (v == null) return '—'
  return (v > 0 ? '+' : '') + Number(v).toFixed(2) + '%'
}

function goStock(code) { if (code) window.open(router.resolve(`/stock/${code}`).href, '_blank') }

async function load(force = false) {
  const k = kind.value
  if (!force && _cache[k]) { data.value = _cache[k]; return }
  loading.value = true
  errorMsg.value = ''
  try {
    const res = await axios.get('/api/sector-leaders', { params: { kind: k, refresh: force } })
    data.value = res.data
    if (res.data?.boards?.length) _cache[k] = res.data
  } catch (e) {
    errorMsg.value = e.response?.data?.detail || '龙头股数据获取失败'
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
.leaders-panel { display: flex; flex-direction: column; gap: 12px; }

.toolbar { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.view-tabs { display: flex; align-items: center; gap: 3px; background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-md); padding: 3px; }
.view-tab { display: flex; align-items: center; gap: 6px; padding: 6px 14px; border-radius: calc(var(--radius-md) - 2px); background: transparent; border: none; color: var(--text-3); font-size: 13px; cursor: pointer; transition: all 0.15s; }
.view-tab:hover { color: var(--text-1); }
.view-tab.active { background: var(--bg-elevated); color: var(--text-1); box-shadow: 0 1px 3px rgba(15,23,42,0.12); }
.toolbar-right { display: flex; align-items: center; gap: 8px; }
.sort-select { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-sm); color: var(--text-2); font-size: 12.5px; padding: 5px 8px; cursor: pointer; }
.btn-sm { padding: 5px 12px; font-size: 12px; }
.btn-ghost { background: transparent; border: 1px solid var(--border); border-radius: var(--radius-sm); color: var(--text-2); cursor: pointer; }
.btn-ghost:disabled { opacity: 0.5; cursor: wait; }

.up { color: var(--up); }
.down { color: var(--down); }

/* 策略说明卡 */
.doc-card { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-md); padding: 14px 16px; }
.doc-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 18px; }
.doc-title { font-size: 13px; font-weight: 700; color: var(--text-1); margin-bottom: 8px; }
.doc-row { display: flex; align-items: baseline; gap: 8px; padding: 3px 0; font-size: 12px; }
.doc-w { min-width: 36px; color: var(--accent, var(--accent)); font-weight: 600; font-variant-numeric: tabular-nums; }
.doc-l { min-width: 64px; color: var(--text-1); font-weight: 500; }
.doc-d { color: var(--text-3); }
.doc-note { margin: 10px 0 0; font-size: 12px; color: var(--text-3); line-height: 1.7; }

/* 概览条 */
.meta-bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 12.5px; color: var(--text-2); }
.meta-bar .dot { color: var(--text-3); opacity: 0.6; }
.res-names { color: var(--up); }
.text-dim { color: var(--text-3); }

/* 状态框 */
.state-box { padding: 40px 16px; text-align: center; color: var(--text-3); font-size: 13px; background: var(--bg-surface); border: 1px dashed var(--border); border-radius: var(--radius-md); }
.state-box.err { color: var(--up); border-color: rgba(220,38,38,0.35); }

/* 板块卡片 */
.boards-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 12px; }
.board-card { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-md); padding: 12px 14px; display: flex; flex-direction: column; gap: 10px; }
.board-head { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.board-name { font-size: 14px; font-weight: 700; color: var(--text-1); }
.board-chg { font-size: 13px; font-weight: 600; font-variant-numeric: tabular-nums; }
.board-meta { font-size: 11.5px; color: var(--text-3); }
.res-badge { font-size: 10.5px; font-weight: 700; color: #fff; background: linear-gradient(135deg, var(--danger), var(--warning)); border-radius: 999px; padding: 2px 9px; margin-left: auto; letter-spacing: 1px; }

/* 双龙头卡 */
.leaders-row { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.leader-card { border-radius: var(--radius-sm); padding: 10px 11px; cursor: pointer; border: 1px solid var(--border); transition: transform 0.12s, box-shadow 0.12s; display: flex; flex-direction: column; gap: 6px; }
.leader-card:hover { transform: translateY(-2px); box-shadow: 0 4px 14px rgba(15,23,42,0.14); }
.leader-card.fund { background: linear-gradient(180deg, rgba(37,99,235,0.07), rgba(37,99,235,0.02)); border-color: rgba(37,99,235,0.25); }
.leader-card.vol { background: linear-gradient(180deg, rgba(220,38,38,0.06), rgba(220,38,38,0.02)); border-color: rgba(220,38,38,0.25); }
.lc-head { display: flex; align-items: center; justify-content: space-between; }
.lc-tag { font-size: 10.5px; font-weight: 600; color: var(--text-3); letter-spacing: 2px; }
.leader-card.fund .lc-tag { color: var(--accent); }
.leader-card.vol .lc-tag { color: var(--danger); }
.lc-score { font-size: 16px; font-weight: 800; font-variant-numeric: tabular-nums; }
.leader-card.fund .lc-score { color: var(--accent); }
.leader-card.vol .lc-score { color: var(--danger); }
.lc-body { display: flex; align-items: baseline; gap: 7px; flex-wrap: wrap; }
.lc-name { font-size: 15px; font-weight: 700; color: var(--text-1); }
.lc-code { font-size: 11px; color: var(--text-3); font-variant-numeric: tabular-nums; }
.lc-chg { font-size: 12px; font-weight: 600; }
.lc-reason { font-size: 11px; color: var(--text-2); background: var(--bg-elevated); border-radius: 4px; padding: 3px 7px; line-height: 1.5; }
.lc-stats { display: flex; gap: 10px; flex-wrap: wrap; font-size: 11.5px; color: var(--text-2); font-variant-numeric: tabular-nums; }
.lc-ladder { font-size: 11px; color: var(--text-3); display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
.lad-item { cursor: pointer; color: var(--text-2); padding: 1px 6px; border-radius: 3px; background: var(--bg-elevated); }
.lad-item:hover { color: var(--text-1); text-decoration: underline; }

@media (max-width: 900px) {
  .boards-grid { grid-template-columns: 1fr; }
  .doc-grid { grid-template-columns: 1fr; }
}
</style>
