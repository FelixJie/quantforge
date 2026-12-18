<template>
  <div class="oht-wrap">
    <table class="oht-table">
      <thead>
        <tr>
          <template v-for="c in COLS" :key="c.key">
            <th v-if="!c.boardOnly || showBoard"
                :class="['sortable', { 'ta-l': c.taL, active: sort.key === c.key, hl: c.hl }]"
                :title="'按「' + c.label + '」排序(再点一次反向)'"
                @click="sortKey(c.key)">
              {{ c.label }}<i class="arr">{{ arrow(sort, c.key) }}</i>
            </th>
          </template>
          <th>状态</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="s in sortedRows" :key="s.code" :class="{ stale: s.stale }"
            :title="s.stale ? '该股K线数据陈旧(长期停牌/预热缺数),指标为保守估算' : ''"
            @click="goStock(s.code)">
          <td class="ta-l">
            <span class="s-name">{{ s.name }}</span>
            <span class="s-code">{{ s.code }}</span>
            <span v-if="s.stale" class="stale-mark" title="K线陈旧,指标为估算">⚠</span>
          </td>
          <td v-if="showBoard" class="ta-l s-board">{{ s.board }}</td>
          <td class="num">{{ fmtNum(s.price) }}</td>
          <td class="num" :class="chgCls(s.change_pct)">{{ fmtPct(s.change_pct) }}</td>
          <td class="num hl" :class="gCls(s.g_leg)" :title="waveTip(s)">{{ fmtPct(s.g_leg) }}</td>
          <td class="num dim">{{ fmtPct(s.g120) }}</td>
          <td class="num" :class="offCls(s.off_high)">{{ fmtOff(s.off_high) }}</td>
          <td class="num" :class="s.state === 'new_high' ? 'dim' : 'up'" :title="leftTip(s)">{{ leftTxt(s) }}</td>
          <td class="num dim">{{ s.days_leg != null ? s.days_leg + '日' : '—' }}</td>
          <td class="num" :class="chgCls(s.ret5)">{{ fmtPct(s.ret5) }}</td>
          <td class="num dim">{{ fmtAmt(s.amt5) }}</td>
          <td><span :class="['state-badge', 's-' + s.state]">{{ stateLabel(s.state) }}</span></td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<script setup>
import { ref, computed } from 'vue'
import { useRouter } from 'vue-router'

const router = useRouter()

const props = defineProps({
  stocks: { type: Array, default: () => [] },
  showBoard: { type: Boolean, default: false },
})

// ── 表头点击排序 ──────────────────────────────────────────────
// dir=1 升序在前(回落类=跌最多在前),dir=-1 降序在前(涨幅/金额类=最大在前);空值恒垫底
const COLS = [
  { key: 'name', label: '代码 / 名称', taL: true },
  { key: 'board', label: '板块', taL: true, boardOnly: true },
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
const sort = ref({ key: 'g_leg', dir: -1 })   // 默认:本轮涨幅最猛在前

function sortKey(k) {
  sort.value = sort.value.key === k ? { key: k, dir: -sort.value.dir } : { key: k, dir: COLS.find(x => x.key === k)?.dir ?? 1 }
}
function arrow(st, k) { return st.key === k ? (st.dir === 1 ? '▲' : '▼') : '' }
// 仍在上涨(new_high)的票没有「回调后距低」概念,排序时按空值垫底
function sGet(s, k) { return k === 'gain_left' && s.state === 'new_high' ? null : s[k] }
function cmp(va, vb, dir) {
  if (va == null && vb == null) return 0
  if (va == null) return 1
  if (vb == null) return -1
  if (typeof va === 'string' || typeof vb === 'string') return String(va).localeCompare(String(vb)) * dir
  return (va - vb) * dir
}
const sortedRows = computed(() => {
  const { key, dir } = sort.value
  return [...(props.stocks || [])].sort((a, b) => cmp(sGet(a, key), sGet(b, key), dir))
})

const STATE = { new_high: '创新高', pulling: '回调中', pulled: '已回落' }
function stateLabel(s) { return STATE[s] || '—' }

function chgCls(v) { return v == null ? '' : v > 0 ? 'up' : v < 0 ? 'down' : '' }
// 本轮涨幅:正值即上涨,沿用站点「涨=红」约定;越猛越醒目
function gCls(v) { return v == null ? '' : v >= 40 ? 'up w7' : v >= 25 ? 'up' : 'dim' }
// 距波高回落:0 = 贴高创新高,负值 = 已回落
function offCls(v) { return v == null ? '' : v >= -1 ? 'up' : v <= -5 ? 'down' : '' }

function fmtNum(v) { return v == null ? '—' : Number(v).toFixed(2) }
function fmtPct(v) { return v == null ? '—' : (v > 0 ? '+' : '') + Number(v).toFixed(2) + '%' }
function fmtSigned(v) { return v == null ? '—' : (v > 0 ? '+' : '') + Number(v).toFixed(2) + '%' }
function fmtOff(v) { return v == null ? '—' : (v >= -1 ? '贴高 ' : '') + Number(v).toFixed(1) + '%' }
function fmtAmt(v) {
  if (v == null) return '—'
  return v >= 1e8 ? (v / 1e8).toFixed(1) + '亿' : (v / 1e4).toFixed(0) + '万'
}

// 本轮涨幅 tooltip:波段记档(波低日期→波高日期+涨幅)+ 回调信息
function waveTip(s) {
  const base = `本轮: ${s.wave_low_date || '?'} 波低 → ${s.wave_high_date || '?'} 波高,涨幅 ${s.g_leg}%`
  const rb = s.state === 'new_high'
    ? '仍在上涨(贴波高)'
    : `回调中 ${Number(s.off_high).toFixed(1)}%(${s.pullback_days != null ? s.pullback_days + ' 日' : ''},回调期间反弹>5% 才开启新波)`
  const left = s.state === 'new_high' ? '' : `;回调后距波低还剩 ${s.gain_left}% 涨幅`
  return `${base};${rb}${left};距120日最低收盘 ${s.g120}%`
}

// 回调后距低:仍在上涨显示 —,回调中显示「还+X%」(保住的涨幅)
function leftTxt(s) { return s.state === 'new_high' ? '—' : '还' + fmtSigned(s.gain_left) }
function leftTip(s) {
  return s.state === 'new_high'
    ? '仍在上涨,尚未回调(利润见「本轮涨幅」列)'
    : `回调后距本轮波低还剩 ${s.gain_left}% 涨幅(保住的利润)`
}

function goStock(code) { if (code) window.open(router.resolve(`/stock/${code}`).href, '_blank') }
</script>

<style scoped>
.oht-wrap { overflow-x: auto; }
.oht-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.oht-table th { padding: 5px 8px; font-size: 11px; font-weight: 600; color: var(--text-3); white-space: nowrap; border-bottom: 1px solid var(--border); text-align: right; }
.oht-table th.ta-l { text-align: left; }
.oht-table th.hl { color: var(--up); }
.oht-table td { padding: 6px 8px; text-align: right; border-bottom: 1px solid var(--border); white-space: nowrap; font-variant-numeric: tabular-nums; cursor: pointer; }
.oht-table tbody tr:hover { background: var(--bg-elevated); }
.oht-table td.ta-l { text-align: left; }
.ta-l { text-align: left; }
.num { font-variant-numeric: tabular-nums; }
.hl { font-weight: 700; }
.dim { color: var(--text-3); }
.w7 { font-weight: 700; }
.up { color: var(--up); }
.down { color: var(--down); }
.s-name { font-weight: 600; color: var(--text-1); margin-right: 6px; }
.s-code { font-size: 11px; color: var(--text-3); }
.s-board { font-size: 11.5px; color: var(--text-3); }
.stale-mark { margin-left: 4px; font-size: 10px; opacity: 0.75; }
tbody tr.stale .s-name, tbody tr.stale .num { opacity: 0.6; }
.state-badge { font-size: 10.5px; font-weight: 600; border-radius: 999px; padding: 2px 8px; white-space: nowrap; }
.s-new_high { color: var(--up); background: rgba(220, 38, 38, 0.10); }
.s-pulling { color: var(--down); background: rgba(22, 163, 74, 0.10); }
.s-pulled { color: var(--text-2); background: var(--bg-elevated); }

/* 可排序表头 */
th.sortable { cursor: pointer; user-select: none; }
th.sortable:hover { color: var(--text-2); }
th.sortable.active { color: var(--accent); }
th .arr { display: inline-block; width: 11px; font-style: normal; font-size: 8.5px; opacity: 0.85; }
</style>
