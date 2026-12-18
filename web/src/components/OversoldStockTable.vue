<template>
  <div class="ost-wrap">
    <table class="ost-table">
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
            :title="s.stale ? '该股K线数据陈旧(长期停牌/预热缺数),回撤为保守估算' : ''"
            @click="goStock(s.code)">
          <td class="ta-l">
            <span class="s-name">{{ s.name }}</span>
            <span class="s-code">{{ s.code }}</span>
            <span v-if="s.stale" class="stale-mark" title="K线陈旧,指标为估算">⚠</span>
          </td>
          <td v-if="showBoard" class="ta-l s-board">{{ s.board }}</td>
          <td class="num">{{ fmtNum(s.price) }}</td>
          <td class="num" :class="chgCls(s.change_pct)">{{ fmtPct(s.change_pct) }}</td>
          <td class="num hl" :class="ddCls(s.dd_leg)" :title="waveTip(s)">{{ fmtPct(s.dd_leg) }}</td>
          <td class="num dim">{{ fmtPct(s.dd120) }}</td>
          <td class="num" :class="offCls(s.off_low)">{{ fmtOff(s.off_low) }}</td>
          <td class="num" :class="s.bounce === 'new_low' ? 'dim' : 'down'" :title="leftTip(s)">{{ leftTxt(s) }}</td>
          <td class="num dim">{{ s.days_leg != null ? s.days_leg + '日' : '—' }}</td>
          <td class="num" :class="chgCls(s.ret5)">{{ fmtPct(s.ret5) }}</td>
          <td class="num dim">{{ fmtAmt(s.amt5) }}</td>
          <td><span :class="['bounce-badge', 'b-' + s.bounce]">{{ bounceLabel(s.bounce) }}</span></td>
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
// dir=1 升序在前(回撤类=最深在前),dir=-1 降序在前(涨幅/金额类=最大在前);空值恒垫底
const COLS = [
  { key: 'name', label: '代码 / 名称', taL: true },
  { key: 'board', label: '板块', taL: true, boardOnly: true },
  { key: 'price', label: '现价' },
  { key: 'change_pct', label: '当日', dir: -1 },
  { key: 'dd_leg', label: '本轮回撤', hl: true },
  { key: 'dd120', label: '距120日高' },
  { key: 'off_low', label: '距波低回升' },
  { key: 'dd_left', label: '反弹后距顶' },
  { key: 'days_leg', label: '本轮天数' },
  { key: 'ret5', label: '5日', dir: -1 },
  { key: 'amt5', label: '5日均额', dir: -1 },
]
const sort = ref({ key: 'dd_leg', dir: 1 })   // 默认:本轮回撤最深在前

function sortKey(k) {
  sort.value = sort.value.key === k ? { key: k, dir: -sort.value.dir } : { key: k, dir: COLS.find(x => x.key === k)?.dir ?? 1 }
}
function arrow(st, k) { return st.key === k ? (st.dir === 1 ? '▲' : '▼') : '' }
// 仍在下跌(new_low)的票没有「反弹后距顶」概念,排序时按空值垫底
function sGet(s, k) { return k === 'dd_left' && s.bounce === 'new_low' ? null : s[k] }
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

const BOUNCE = { bouncing: '反弹中', bounced: '已反弹', bottom: '底部盘整', new_low: '创新低' }
function bounceLabel(b) { return BOUNCE[b] || '—' }

// 本轮回撤 tooltip:波段记档(波顶日期→波低日期+跌幅)+ 反弹信息
function waveTip(s) {
  const base = `本轮: ${s.wave_top_date || '?'} 波顶 → ${s.wave_low_date || '?'} 波低,回撤 ${s.dd_leg}%`
  const rb = s.bounce === 'new_low'
    ? '仍在下跌(贴波低)'
    : `反弹中 +${Number(s.off_low).toFixed(1)}%(${s.rebound_days != null ? s.rebound_days + ' 日' : ''},反弹期间回撤>5% 才开启新波)`
  const left = s.bounce === 'new_low' ? '' : `;反弹后距波顶还差 ${s.dd_left}% 回本`
  return `${base};${rb}${left};距120日高点回撤 ${s.dd120}%`
}

// 反弹后距顶:仍在下跌显示 —,反弹中显示「还-X%」(回本缺口)
function leftTxt(s) { return s.bounce === 'new_low' ? '—' : '还' + fmtSigned(s.dd_left) }
function leftTip(s) {
  return s.bounce === 'new_low'
    ? '仍在下跌,尚未反弹(缺口见「本轮回撤」列)'
    : `反弹后距本轮波顶还剩 ${s.dd_left}%(回本缺口)`
}

function chgCls(v) { return v == null ? '' : v > 0 ? 'up' : v < 0 ? 'down' : '' }
// 本轮回撤:负值即下跌,沿用站点「跌=绿」约定;越深越醒目
function ddCls(v) { return v == null ? '' : v <= -40 ? 'down w7' : v <= -25 ? 'down' : 'dim' }
// 距低点回升:0 = 贴地创新低,正数 = 已回升
function offCls(v) { return v == null ? '' : v <= 1 ? 'down' : v >= 5 ? 'up' : '' }

function fmtNum(v) { return v == null ? '—' : Number(v).toFixed(2) }
function fmtPct(v) { return v == null ? '—' : (v > 0 ? '+' : '') + Number(v).toFixed(2) + '%' }
function fmtSigned(v) { return v == null ? '—' : (v > 0 ? '+' : '') + Number(v).toFixed(2) + '%' }
function fmtOff(v) { return v == null ? '—' : (v <= 1 ? '贴低 ' : '+') + Number(v).toFixed(1) + '%' }
function fmtAmt(v) {
  if (v == null) return '—'
  return v >= 1e8 ? (v / 1e8).toFixed(1) + '亿' : (v / 1e4).toFixed(0) + '万'
}

function goStock(code) { if (code) window.open(router.resolve(`/stock/${code}`).href, '_blank') }
</script>

<style scoped>
.ost-wrap { overflow-x: auto; }
.ost-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.ost-table th { padding: 5px 8px; font-size: 11px; font-weight: 600; color: var(--text-3); white-space: nowrap; border-bottom: 1px solid var(--border); text-align: right; }
.ost-table th.ta-l { text-align: left; }
.ost-table th.hl { color: var(--down); }
.ost-table td { padding: 6px 8px; text-align: right; border-bottom: 1px solid var(--border); white-space: nowrap; font-variant-numeric: tabular-nums; cursor: pointer; }
.ost-table tbody tr:hover { background: var(--bg-elevated); }
.ost-table td.ta-l { text-align: left; }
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
.bounce-badge { font-size: 10.5px; font-weight: 600; border-radius: 999px; padding: 2px 8px; white-space: nowrap; }
.b-bouncing { color: var(--up); background: rgba(220, 38, 38, 0.10); }
.b-bounced { color: var(--text-2); background: var(--bg-elevated); }
.b-bottom { color: var(--text-3); background: var(--bg-surface); border: 1px solid var(--border); }
.b-new_low { color: var(--down); background: rgba(22, 163, 74, 0.10); }

/* 可排序表头 */
th.sortable { cursor: pointer; user-select: none; }
th.sortable:hover { color: var(--text-2); }
th.sortable.active { color: var(--accent); }
th .arr { display: inline-block; width: 11px; font-style: normal; font-size: 8.5px; opacity: 0.85; }
</style>
