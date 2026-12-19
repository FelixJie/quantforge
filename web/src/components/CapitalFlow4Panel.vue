<!--
  资金流向·当日四维面板（共享组件）
  ─────────────────────────────────────────────
  数据源：GET /api/capital/flow4/{code}
    flow4:  { dark_in, dark_out, bright_in, bright_out, dark_net, bright_net }  单位：元
    darkflow_summary.msg  拆单摘要
    history[{date, main_net}]  近 120 日主力净额（东财被劫持时可能为空）
    meta:  { realtime, truncated, tick_count, error }

  语义：暗盘=拆单隐藏的大单意图（TDX 逐笔推算，仅当日盘中）；明盘=可见大单+超大单（≥20万）
  配色：红=流入/净额为正（var(--up)），绿=流出/净额为负（var(--down)）  —— A 股惯例
-->
<template>
  <div class="cf4-block">
    <div class="cf4-head">
      <span class="cf4-title">资金流向 · 当日四维</span>
      <span v-if="capFlow?.meta?.realtime" class="cf4-live">盘中实时</span>
      <span v-if="capFlow?.darkflow_summary?.msg" class="cf4-sum">{{ capFlow.darkflow_summary.msg }}</span>
      <div style="flex:1"></div>
      <button class="cf4-refresh" :disabled="loading" @click="load(true)" title="重新拉取逐笔">↻</button>
      <span v-if="capFlow?.meta?.truncated || (capFlow?.meta?.tick_count && capFlow.meta.tick_count < 3000)"
            class="cf4-warn" title="TDX 免费逐笔约 3000 笔，结果为采样">采样</span>
    </div>

    <!-- 加载中 -->
    <div v-if="loading && !capFlow" class="cf4-state">
      <span class="spinner"></span><span class="text-3">拉取逐笔资金(3-15s)...</span>
    </div>

    <!-- 失败 -->
    <div v-else-if="!capFlow" class="cf4-state">
      <span class="text-3">逐笔资金加载失败（后端未就绪或盘后无逐笔）</span>
      <button class="cf4-retry" @click="load(true)">刷新重试</button>
    </div>

    <!-- 成功 -->
    <template v-else>
      <div v-if="capFlow.flow4" class="cf4-grid">
        <div class="cf4-card cf4-in">
          <span class="cf4-val">{{ fmtAmount(capFlow.flow4.dark_in) }}</span>
          <span class="cf4-lbl">暗盘流入</span>
        </div>
        <div class="cf4-card cf4-out">
          <span class="cf4-val">{{ fmtAmount(capFlow.flow4.dark_out) }}</span>
          <span class="cf4-lbl">暗盘流出</span>
        </div>
        <div class="cf4-card cf4-in">
          <span class="cf4-val">{{ fmtAmount(capFlow.flow4.bright_in) }}</span>
          <span class="cf4-lbl">明盘流入</span>
        </div>
        <div class="cf4-card cf4-out">
          <span class="cf4-val">{{ fmtAmount(capFlow.flow4.bright_out) }}</span>
          <span class="cf4-lbl">明盘流出</span>
        </div>
      </div>
      <div v-else class="cf4-empty text-3">
        {{ capFlow.meta?.error ? ('逐笔拉取失败：' + capFlow.meta.error) : '盘后无当日逐笔，4 维次日盘中再看' }}
      </div>

      <!-- 暗盘/明盘 流入流出比例条 -->
      <div v-if="capFlow.flow4 && cf4Total > 0" class="cf4-bar">
        <div class="cf4-seg cf4-seg-in"  :style="{ flex: max1(capFlow.flow4.dark_in) }"
             :title="'暗盘流入 ' + fmtAmount(capFlow.flow4.dark_in)"></div>
        <div class="cf4-seg cf4-seg-in"  :style="{ flex: max1(capFlow.flow4.bright_in) }"
             :title="'明盘流入 ' + fmtAmount(capFlow.flow4.bright_in)"></div>
        <div class="cf4-seg cf4-seg-out" :style="{ flex: max1(capFlow.flow4.bright_out) }"
             :title="'明盘流出 ' + fmtAmount(capFlow.flow4.bright_out)"></div>
        <div class="cf4-seg cf4-seg-out" :style="{ flex: max1(capFlow.flow4.dark_out) }"
             :title="'暗盘流出 ' + fmtAmount(capFlow.flow4.dark_out)"></div>
      </div>

      <!-- 净额汇总 -->
      <div v-if="capFlow.flow4" class="cf4-net-row">
        <span class="cf4-net"><span class="cf4-net-lbl">暗盘净</span><b :class="netClass(capFlow.flow4.dark_net)">{{ fmtNet(capFlow.flow4.dark_net) }}</b></span>
        <span class="cf4-net"><span class="cf4-net-lbl">明盘净</span><b :class="netClass(capFlow.flow4.bright_net)">{{ fmtNet(capFlow.flow4.bright_net) }}</b></span>
        <span class="cf4-net"><span class="cf4-net-lbl">主力合计</span><b :class="netClass(capTotalNet)">{{ fmtNet(capTotalNet) }}</b></span>
      </div>

      <!-- 近 120 日主力净额 sparkline -->
      <div v-if="capFlow.history?.length" class="cf4-spark">
        <span class="cf4-spark-lbl text-3">主力净额 {{ capFlow.history.length }}日</span>
        <div class="cf4-spark-bars">
          <div v-for="h in capFlow.history" :key="h.date"
               :class="['cf4-bar-col', h.main_net >= 0 ? 'up' : 'down']"
               :style="{ height: sparkH(h.main_net) + '%' }"
               :title="h.date + ' · ' + fmtNet(h.main_net)"></div>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
import { ref, computed, watch } from 'vue'
import axios from 'axios'

const props = defineProps({ symbol: { type: String, required: true } })

const capFlow = ref(null)      // { flow4, darkflow_summary, history, meta }
const loading = ref(false)

// 研报/flow4 接口要纯 6 位代码，剥掉 SH/SZ/BJ 前后缀
function plainCode(sym) {
  return String(sym || '').toUpperCase().replace(/^(SH|SZ|BJ)/, '').replace(/\.(SH|SZ|BJ)$/, '')
}

async function load(force = false) {
  const code = plainCode(props.symbol)
  if (!code) return
  loading.value = true
  if (force) capFlow.value = null
  try {
    const r = await axios.get(`/api/capital/flow4/${code}`, { timeout: 30000 })
    capFlow.value = r.data
  } catch { capFlow.value = null }
  loading.value = false
}

// ── Computed ───────────────────────────────────────────────────
const cf4Total = computed(() => {
  const f = capFlow.value?.flow4
  if (!f) return 0
  return Math.abs(f.dark_in || 0) + Math.abs(f.dark_out || 0) + Math.abs(f.bright_in || 0) + Math.abs(f.bright_out || 0)
})
const capTotalNet = computed(() => {
  const f = capFlow.value?.flow4
  if (!f) return 0
  return (f.dark_net || 0) + (f.bright_net || 0)
})
const cf4SparkMax = computed(() => {
  const h = capFlow.value?.history || []
  let m = 0
  for (const r of h) m = Math.max(m, Math.abs(r.main_net || 0))
  return m || 1
})

// ── Helpers ────────────────────────────────────────────────────
function max1(v) { return Math.max(v || 0, 0) }
function sparkH(net) { return Math.max(4, Math.min(100, Math.abs(net || 0) / cf4SparkMax.value * 100)) }
function netClass(v) { return v == null ? '' : v > 0 ? 'cf4-pos' : v < 0 ? 'cf4-neg' : 'cf4-zero' }
function fmtNet(v) {
  if (v == null || isNaN(v)) return '-'
  const sign = v < 0 ? '-' : ''
  const a = Math.abs(v)
  if (a >= 1e8) return sign + (a / 1e8).toFixed(2) + '亿'
  if (a >= 1e4) return sign + (a / 1e4).toFixed(1) + '万'
  return sign + a.toFixed(0)
}
function fmtAmount(v) {
  if (!v) return '-'
  return v >= 1e8 ? (v / 1e8).toFixed(2) + '亿' : v >= 1e4 ? (v / 1e4).toFixed(0) + '万' : String(v)
}

// symbol 切换即重载（immediate：组件挂载首载）
watch(() => props.symbol, () => load(), { immediate: true })
</script>

<style scoped>
.cf4-block { display: flex; flex-direction: column; gap: 10px; padding: 12px 16px;
  border-radius: var(--radius-xl); border: 1px solid var(--border); background: var(--bg-surface); }
.cf4-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.cf4-title { font-size: 11px; color: var(--text-3); font-weight: 700; text-transform: uppercase; letter-spacing: .04em; }
.cf4-live { font-size: 10px; color: var(--danger, #ef4444); background: #ef444418; padding: 1px 7px; border-radius: 8px; font-weight: 600; }
.cf4-sum { font-size: 11px; color: var(--text-2); flex: 1; min-width: 120px; }
.cf4-warn { font-size: 10px; color: var(--warning); background: #f59e0b22; padding: 1px 7px; border-radius: 8px; }
.cf4-refresh { background: var(--bg-elevated); border: 1px solid var(--border); color: var(--text-3);
  border-radius: var(--radius-sm); width: 22px; height: 22px; cursor: pointer; font-size: 12px; line-height: 1; }
.cf4-refresh:hover:not(:disabled) { color: var(--accent); border-color: var(--border-light); }
.cf4-refresh:disabled { opacity: .5; cursor: default; }

.cf4-state { display: flex; align-items: center; gap: 10px; color: var(--text-3); font-size: 12px; padding: 4px 0; }
.cf4-retry { font-size: 11px; color: var(--accent); background: none; border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 3px 10px; cursor: pointer; }
.cf4-retry:hover { border-color: var(--accent); }

.cf4-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
.cf4-card { background: var(--bg-elevated); border-radius: var(--radius-sm); padding: 8px 6px; text-align: center; border-top: 2px solid transparent; }
.cf4-card.cf4-in { border-top-color: var(--up, #f5394c); }
.cf4-card.cf4-out { border-top-color: var(--down, #20b26c); }
.cf4-val { display: block; font-size: 15px; font-weight: 700; font-family: var(--font-mono); }
.cf4-card.cf4-in .cf4-val { color: var(--up, #f5394c); }
.cf4-card.cf4-out .cf4-val { color: var(--down, #20b26c); }
.cf4-lbl { display: block; font-size: 10px; color: var(--text-3); margin-top: 2px; }

.cf4-bar { display: flex; height: 10px; border-radius: 5px; overflow: hidden; gap: 1px; background: var(--bg-elevated); }
.cf4-seg { height: 100%; min-width: 2px; transition: flex .3s; }
.cf4-seg-in { background: var(--up, #f5394c); }
.cf4-seg-out { background: var(--down, #20b26c); }

.cf4-net-row { display: flex; gap: 18px; flex-wrap: wrap; font-size: 12px; color: var(--text-2); }
.cf4-net b { font-family: var(--font-mono); margin-left: 4px; font-weight: 700; }
.cf4-net-lbl { color: var(--text-3); font-size: 11px; }
.cf4-pos { color: var(--up, #f5394c); }
.cf4-neg { color: var(--down, #20b26c); }
.cf4-zero { color: var(--text-3); }

.cf4-spark { display: flex; align-items: center; gap: 10px; }
.cf4-spark-lbl { font-size: 10px; white-space: nowrap; }
.cf4-spark-bars { flex: 1; display: flex; align-items: flex-end; gap: 1px; height: 36px; }
.cf4-bar-col { flex: 1; min-width: 1px; border-radius: 1px 1px 0 0; }
.cf4-bar-col.up { background: var(--up, #f5394c); }
.cf4-bar-col.down { background: var(--down, #20b26c); }

.cf4-empty { font-size: 12px; padding: 6px 0; }

@media (max-width: 768px) {
  .cf4-grid { grid-template-columns: repeat(2, 1fr); }
  .cf4-block { padding: 12px; }
  .cf4-net-row { gap: 12px; }
}
</style>
