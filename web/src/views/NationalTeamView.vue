<template>
  <div class="nt-wrap">

    <!-- ── Header ─────────────────────────────────────────────── -->
    <div class="nt-header">
      <div class="nt-title-row">
        <div class="nt-badge">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 21h18"/><path d="M5 21V7l7-4 7 4v14"/><path d="M9 21v-6h6v6"/><path d="M9 10h.01M15 10h.01"/></svg>
          国家队动向 <span class="qf-en">National Team</span>
        </div>
        <div class="nt-meta" v-if="tab === 'flow' && flowData?.ready && !flowLoading">
          <span class="meta-period">{{ flowData.latest_date }}</span>
          <span class="meta-sep">·</span>
          <span>宽基 {{ flowData.total.etf_count }} 只 / 全市场 {{ flowData.market_all.etf_count }} 只</span>
        </div>
        <div class="nt-meta" v-else-if="tab === 'stocks' && data && !loading">
          <span class="meta-period">{{ data.latest_label }}</span>
          <span class="meta-sep">·</span>
          <span>生成于 {{ fmtTime(data.generated_at) }}</span>
          <span class="meta-sep">·</span>
          <span>回看 {{ data.periods?.length || 0 }} 期</span>
        </div>
      </div>
      <button class="nt-refresh" :disabled="busy" @click="refresh">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>
        {{ busy ? '刷新中…' : '重新采集' }}
      </button>
    </div>

    <!-- ── Tab 切换 ───────────────────────────────────────────── -->
    <div class="nt-tabs">
      <button :class="['nt-tab', { active: tab === 'flow' }]" @click="tab = 'flow'">
        宽基ETF资金<span class="tab-sub">日频净流入</span>
      </button>
      <button :class="['nt-tab', { active: tab === 'stocks' }]" @click="tab = 'stocks'">
        个股持仓信号<span class="tab-sub">汇金/证金/社保 · 季频</span>
      </button>
    </div>

    <!-- ══════════════ Tab A：宽基ETF资金 ══════════════ -->
    <template v-if="tab === 'flow'">
      <div v-if="flowLoading && !flowData" class="state-card">
        <div class="loading-ring"></div>
        <div class="state-text">正在加载宽基 ETF 资金数据…</div>
      </div>
      <div v-else-if="flowError" class="state-card error">
        <div class="state-text">{{ flowError }}</div>
        <button class="nt-refresh" @click="loadFlow()">重试</button>
      </div>
      <div v-else-if="flowPending" class="state-card">
        <div class="loading-ring"></div>
        <div class="state-text">{{ flowMsg || 'ETF 份额数据采集中…' }}</div>
        <div class="state-sub">首次采集需回溯近 60 个交易日沪市份额 + 当日双所快照，约 1-3 分钟</div>
      </div>

      <template v-else-if="flowData?.ready">
        <!-- 说明 -->
        <div class="nt-explain">
          <strong>宽基ETF资金监测 · 国家队主战场</strong>
          汇金近年主要增持工具已转向<b>宽基 ETF</b>（沪深300/上证50/中证500/A500 等 16 个宽基指数）。
          净流入 = <b>当日份额变动 × 收盘价</b>（申赎口径）——份额持续放大（尤其市场大跌时）是国家队进场的经典痕迹。
          数据来自沪深交易所官方每日份额快照，<b>日频更新</b>。
        </div>

        <!-- 汇总卡 -->
        <div class="nt-cards">
          <div class="nt-card">
            <div class="v">{{ flowData.latest_date?.slice(5) }}</div>
            <div class="l">最新交易日</div>
          </div>
          <div class="nt-card" :class="flowCardClass(flowData.total.net_in_yi)">
            <div class="v" :class="flowClr(flowData.total.net_in_yi)">{{ fmtSigned(flowData.total.net_in_yi) }}<span class="u">亿</span></div>
            <div class="l">当日净流入</div>
          </div>
          <div class="nt-card">
            <div class="v" :class="flowClr(flowData.total.net_in_5d_yi)">{{ fmtSigned(flowData.total.net_in_5d_yi) }}<span class="u">亿</span></div>
            <div class="l">近5日净流入</div>
          </div>
          <div class="nt-card">
            <div class="v" :class="flowClr(winNetIn)">{{ fmtSigned(winNetIn) }}<span class="u">亿</span></div>
            <div class="l">近{{ flowWin }}日净流入</div>
          </div>
          <div class="nt-card">
            <div class="v">{{ fmtNum(flowData.total.scale_yi) }}<span class="u">亿</span></div>
            <div class="l">宽基ETF总规模</div>
            <div class="s">{{ flowData.total.etf_count }} 只 · {{ fmtNum(flowData.total.share_yi) }} 亿份</div>
          </div>
          <div class="nt-card">
            <div class="v up">{{ flowData.streak_groups }}<span class="u" style="font-size:12px">/ {{ flowData.groups.length }}</span></div>
            <div class="l">连续净申购组数</div>
          </div>
        </div>

        <!-- 主图：净流入柱状 + 指数K线参考 + 全市场对照 -->
        <div class="chart-card">
          <div class="chart-title-row">
            <div class="chart-title">宽基ETF净流入（亿元/日）
              <span class="kline-ref" v-if="klineLoading && !klineData">K线加载中…</span>
              <span class="kline-ref" v-else-if="klineRefName">K线参考：{{ klineRefName }}</span>
              <span class="kline-ref err" v-else-if="klineRefErr" title="指数K线拉取失败，仅显示净流入">K线暂缺</span>
            </div>
            <div class="win-switch">
              <button v-for="w in [5, 10, 20, 60]" :key="w"
                :class="['win-btn', { active: flowWin === w }]" @click="flowWin = w">{{ w }}日</button>
            </div>
          </div>
          <v-chart :option="etfChartOption" autoresize style="height: 280px" />
        </div>

        <!-- 全市场对照 -->
        <div class="ef-contrast">
          全市场 ETF（{{ flowData.market_all.etf_count }} 只，含行业/商品/跨境/债券）
          当日净流入 <b :class="flowClr(flowData.market_all.net_in_yi)">{{ fmtSigned(flowData.market_all.net_in_yi) }} 亿</b>
          vs 宽基 <b :class="flowClr(flowData.total.net_in_yi)">{{ fmtSigned(flowData.total.net_in_yi) }} 亿</b>
          —— 宽基显著强于全市场时，资金偏好「国家队风格」而非行业博弈。
        </div>

        <!-- 指数组 chips -->
        <div class="ef-chips">
          <button class="ef-chip" :class="{ active: !groupKey }" @click="pickGroup('')">
            全部宽基<span class="chip-cnt">{{ flowData.total.etf_count }}</span>
          </button>
          <button v-for="g in flowData.groups" :key="g.key"
            class="ef-chip" :class="{ active: groupKey === g.key }" @click="pickGroup(g.key)">
            {{ g.label }}<span class="chip-cnt">{{ g.etf_count }}</span>
            <span class="chip-flow" :class="flowClr(g.net_in_yi)">{{ fmtSigned(g.net_in_yi) }}</span>
          </button>
        </div>

        <!-- ETF 表（行点击展开前十大持仓） -->
        <div class="tbl-wrap">
          <table class="nt-table">
            <thead>
              <tr>
                <th class="ta-l">ETF</th>
                <th>指数</th>
                <th class="ta-r">规模(亿)</th>
                <th class="ta-r">份额(亿份)</th>
                <th class="ta-r">份额变动</th>
                <th class="ta-r">涨跌</th>
                <th class="ta-r">当日净流入</th>
                <th class="ta-r">近5日</th>
                <th>连续性</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              <template v-for="r in shownEtfRows" :key="r.code">
                <tr :class="{ 'row-open': expandedCode === r.code }" @click="toggleExpand(r.code)">
                  <td class="ta-l">
                    <span class="stock-link" @click.stop="goStock(r.code)">{{ r.name || r.code }}</span>
                    <span class="stock-code">{{ r.code }}</span>
                    <span v-if="r.huijin" class="hj-badge"
                      title="汇金 2024-2025 历史增持主力篮子（据基金定期报告前十大持有人披露，静态名单仅供参考）。净流入统计不筛此名单，全部宽基均计入。">汇金</span>
                  </td>
                  <td>{{ r.glabel }}</td>
                  <td class="ta-r mono">{{ fmtNum(r.scale_yi) }}</td>
                  <td class="ta-r mono">{{ fmtNum(r.share_yi) }}</td>
                  <td class="ta-r mono" :class="flowClr(r.chg_share_pct)">{{ r.chg_share_pct != null ? fmtSigned(r.chg_share_pct) + '%' : '-' }}</td>
                  <td class="ta-r mono" :class="flowClr(r.price_pct)">{{ r.price_pct != null ? fmtSigned(r.price_pct) + '%' : '-' }}</td>
                  <td class="ta-r mono" :class="flowClr(r.net_in_yi)">
                    {{ fmtSigned(r.net_in_yi) }}
                    <span v-if="r.split_flag" class="split-mark" title="份额单日变动>30%且基金规模基本守恒，疑似份额折算">折算?</span>
                  </td>
                  <td class="ta-r mono" :class="flowClr(r.net_in_5d_yi)">{{ fmtSigned(r.net_in_5d_yi) }}</td>
                  <td><span :class="streakClass(r.streak_days)">{{ streakText(r.streak_days) }}</span></td>
                  <td class="exp-arrow" :class="{ open: expandedCode === r.code }">▾</td>
                </tr>
                <tr v-if="expandedCode === r.code" class="holdings-row">
                  <td colspan="10">
                    <div v-if="holdingsMap[r.code]?.loading" class="hd-loading">拉取前十大持仓中…（东财基金季报）</div>
                    <div v-else-if="holdingsMap[r.code]?.error" class="hd-loading err">{{ holdingsMap[r.code].error }}</div>
                    <template v-else-if="holdingsMap[r.code]?.data?.rows?.length">
                      <div class="hd-q">
                        前十大持仓 · {{ holdingsMap[r.code].data.quarter }}
                        （截至 {{ holdingsMap[r.code].data.as_of }}，季报披露约滞后 3-5 周）
                      </div>
                      <table class="nt-table mini">
                        <thead>
                          <tr><th>#</th><th class="ta-l">股票</th><th class="ta-r">占净值%</th><th class="ta-r">持仓市值(亿)</th></tr>
                        </thead>
                        <tbody>
                          <tr v-for="(h, i) in holdingsMap[r.code].data.rows" :key="h.code">
                            <td>{{ i + 1 }}</td>
                            <td class="ta-l">
                              <span class="stock-link" @click="goStock(h.code)">{{ h.name }}</span>
                              <span class="stock-code">{{ h.code }}</span>
                            </td>
                            <td class="ta-r mono">{{ h.weight != null ? h.weight + '%' : '-' }}</td>
                            <td class="ta-r mono">{{ fmtNum(h.mcap_yi) }}</td>
                          </tr>
                        </tbody>
                      </table>
                    </template>
                  </td>
                </tr>
              </template>
              <tr v-if="!shownEtfRows.length">
                <td colspan="10" class="empty-cell">该组暂无宽基 ETF 数据</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="hd-more" v-if="etfRows.length > shownEtf">
          <button class="nt-refresh" @click="shownEtf += 50">显示更多（剩余 {{ etfRows.length - shownEtfRows.length }}）</button>
        </div>

        <!-- 口径注 -->
        <div class="nt-notes">
          <div v-for="(n, i) in flowData.notes" :key="i" class="note-item">· {{ n }}</div>
        </div>
      </template>
    </template>

    <!-- ══════════════ Tab B：个股持仓信号 ══════════════ -->
    <template v-else>
      <div v-if="loading" class="state-card">
        <div class="loading-ring"></div>
        <div class="state-text">{{ pendingMsg || '正在加载国家队调仓数据…' }}</div>
        <div class="state-sub" v-if="pending">首次生成需反查全市场十大流通股东，约 20-60 秒</div>
      </div>
      <div v-else-if="error" class="state-card error">
        <div class="state-text">{{ error }}</div>
        <button class="nt-refresh" @click="load()">重试</button>
      </div>

      <template v-if="data && !loading && !error">
        <!-- 说明 -->
        <div class="nt-explain">
          <strong>个股持仓信号 · 汇金 / 证金 / 社保（季频）</strong>
          从东财 datacenter 反查全市场十大流通股东，跟踪「国家队」成员（汇金资管、证金、社保各组合、
          汇金投资）逐季持仓变动。调仓方向为<b>组内聚合后跨期自算</b>（社保组合轮换不误判）。
          日频动向请切到<b>「宽基ETF资金」</b>页签。
        </div>

        <!-- 信号解读 -->
        <div class="nt-signals" v-if="data.signals?.length">
          <div class="sig-item" v-for="(s, i) in data.signals" :key="i" v-html="s"></div>
        </div>

        <!-- 汇总指标卡 -->
        <div class="nt-cards">
          <div class="nt-card">
            <div class="v">{{ data.global.stocks }}</div>
            <div class="l">现身个股</div>
          </div>
          <div class="nt-card">
            <div class="v">{{ fmtNum(data.global.mcap_yi) }}<span class="u">亿</span></div>
            <div class="l">合计持仓市值</div>
          </div>
          <div class="nt-card">
            <div class="v up">{{ data.global.counts?.new || 0 }}</div>
            <div class="l">新进</div>
          </div>
          <div class="nt-card">
            <div class="v up">{{ data.global.counts?.add || 0 }}</div>
            <div class="l">增持</div>
          </div>
          <div class="nt-card">
            <div class="v down">{{ data.global.counts?.reduce || 0 }}</div>
            <div class="l">减持</div>
          </div>
          <div class="nt-card">
            <div class="v down">{{ data.global.counts?.exit || 0 }}</div>
            <div class="l">退出十大</div>
          </div>
          <div class="nt-card" :class="netInflowClass">
            <div class="v">{{ fmtSigned(data.global.net_inflow_yi) }}<span class="u">亿</span></div>
            <div class="l">净流入(估)</div>
          </div>
        </div>

        <!-- 净流入趋势图 -->
        <div class="chart-card">
          <div class="chart-title">每期净流入（估，亿元）</div>
          <v-chart :option="flowOption" autoresize style="height: 270px" />
        </div>

        <!-- 调仓明细榜 -->
        <div class="nt-moves">
          <div class="mv-tabs">
            <button
              v-for="t in MOVE_TABS" :key="t.key"
              :class="['mv-tab', { active: moveTab === t.key }]"
              @click="moveTab = t.key"
            >{{ t.label }}<span class="mv-cnt">{{ (data.moves?.[t.key] || []).length }}</span></button>
          </div>
          <div class="tbl-wrap">
            <table class="nt-table">
              <thead>
                <tr>
                  <th class="ta-l">股票</th>
                  <th>持有人</th>
                  <th class="ta-r">持股数</th>
                  <th class="ta-r">占流通比</th>
                  <th class="ta-r">持仓市值</th>
                  <th class="ta-r">变动金额(估)</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="r in data.moves?.[moveTab] || []" :key="r.code + (r.holders?.[0] || '')">
                  <td class="ta-l">
                    <span class="stock-link" @click="goStock(r.code)">{{ r.name }}</span>
                    <span class="stock-code">{{ r.code }}</span>
                  </td>
                  <td class="ta-l holders">{{ (r.holders || []).join(' / ') || '-' }}</td>
                  <td class="ta-r mono">{{ fmtShares(r.hold_num) }}</td>
                  <td class="ta-r mono">{{ r.ratio != null ? r.ratio + '%' : '-' }}</td>
                  <td class="ta-r mono">{{ fmtNum(r.mcap_yi) }} 亿</td>
                  <td class="ta-r mono" :class="chgClass(r)">{{ fmtSigned(r.chg_mcap_yi) }} 亿</td>
                </tr>
                <tr v-if="!(data.moves?.[moveTab] || []).length">
                  <td colspan="6" class="empty-cell">本期无{{ moveTabLabel }}记录</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- 口径注 -->
        <div class="nt-notes" v-if="data.notes?.length">
          <div v-for="(n, i) in data.notes" :key="i" class="note-item">· {{ n }}</div>
        </div>
      </template>
    </template>

  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import axios from 'axios'
import VChart from '../charts'

const router = useRouter()

const MOVE_TABS = [
  { key: 'new', label: '新进' },
  { key: 'add', label: '增持' },
  { key: 'reduce', label: '减持' },
  { key: 'exit', label: '退出十大' },
]

const tab = ref('flow')            // flow=宽基ETF资金 / stocks=个股持仓信号
const busy = ref(false)

// ── Tab A：宽基ETF资金 ─────────────────────────────────────────
const flowData = ref(null)
const flowLoading = ref(false)
const flowPending = ref(false)
const flowMsg = ref('')
const flowError = ref('')
const flowWin = ref(20)            // 图表窗口 5/10/20/60
const groupKey = ref('')           // 选中的指数组（''=全部宽基）
const shownEtf = ref(30)
const expandedCode = ref('')       // 行点击展开持仓的 ETF
const holdingsMap = ref({})        // code -> {loading, data, error}
let flowTimer = null

async function loadFlow() {
  flowLoading.value = true
  flowError.value = ''
  try {
    const res = await axios.get('/api/national-team/etf-flow', { params: { days: 60 } })
    if (res.data?.pending) {
      flowPending.value = true
      flowMsg.value = res.data.message || ''
      flowData.value = null
      scheduleFlowPoll()
    } else if (res.data?.error) {
      flowError.value = res.data.error
    } else {
      flowData.value = res.data
      flowPending.value = false
    }
  } catch (e) {
    flowError.value = '加载失败：' + (e.response?.data?.detail || e.message)
  } finally {
    flowLoading.value = false
  }
}

function scheduleFlowPoll() {
  clearTimeout(flowTimer)
  flowTimer = setTimeout(async () => {
    try {
      const res = await axios.get('/api/national-team/etf-flow', { params: { days: 60 } })
      if (res.data?.pending) { scheduleFlowPoll(); return }
      if (res.data?.error) { flowError.value = res.data.error; flowPending.value = false; return }
      flowData.value = res.data
      flowPending.value = false
      flowMsg.value = ''
    } catch (e) { scheduleFlowPoll() }
  }, 4000)
}

function pickGroup(key) {
  groupKey.value = groupKey.value === key ? '' : key
  shownEtf.value = 30
  expandedCode.value = ''
}

// ── 指数 K 线参考（选指数组即叠加该指数日K；全部宽基=沪深300） ──
const klineMap = ref({})           // indexKey -> {name, label, bars} | {error}
const klineInflight = ref({})      // indexKey -> true（请求中标记，防并发漏加载）

const klineIndex = computed(() => groupKey.value || 'csi300')
const klineData = computed(() => klineMap.value[klineIndex.value] || null)
const klineLoading = computed(() => !klineData.value && !!klineInflight.value[klineIndex.value])
const klineRefName = computed(() => (klineData.value && !klineData.value.error) ? klineData.value.name : '')
const klineRefErr = computed(() => klineData.value?.error || '')

async function loadKline() {
  const idx = klineIndex.value
  if (klineMap.value[idx] || klineInflight.value[idx]) return
  klineInflight.value = { ...klineInflight.value, [idx]: true }
  try {
    const res = await axios.get('/api/national-team/etf-flow/index-kline', { params: { index: idx } })
    klineMap.value = { ...klineMap.value, [idx]: res.data?.error ? { error: res.data.error } : res.data }
  } catch (e) {
    klineMap.value = { ...klineMap.value, [idx]: { error: '指数K线拉取失败' } }
  } finally {
    const s = { ...klineInflight.value }
    delete s[idx]
    klineInflight.value = s
  }
}

watch(groupKey, () => { loadKline() })

async function toggleExpand(code) {
  if (expandedCode.value === code) { expandedCode.value = ''; return }
  expandedCode.value = code
  if (holdingsMap.value[code]) return
  const h = { loading: true, data: null, error: '' }
  holdingsMap.value = { ...holdingsMap.value, [code]: h }
  try {
    const res = await axios.get('/api/national-team/etf-flow/holdings', { params: { code } })
    if (res.data?.error) h.error = res.data.error
    else h.data = res.data
  } catch (e) {
    h.error = '拉取失败：' + (e.response?.data?.detail || e.message)
  } finally {
    h.loading = false
    holdingsMap.value = { ...holdingsMap.value }
  }
}

// 图表：柱=宽基合计（或选中组）净流入，蜡烛=对应指数日K（右轴），线=全市场对照
function etfTooltipFmt(params) {
  const lines = []
  for (const p of params || []) {
    if (p.seriesType === 'candlestick') {
      const v = Array.isArray(p.value) ? p.value.slice(-4) : []
      if (v.length === 4 && v.every(x => x != null)) {
        lines.push(`${p.marker}${p.seriesName}　开 ${v[0]}　收 ${v[1]}　低 ${v[2]}　高 ${v[3]}`)
      }
    } else if (p.value != null) {
      lines.push(`${p.marker}${p.seriesName}　${p.value} 亿`)
    }
  }
  const head = params?.[0]?.axisValue ? `${params[0].axisValue}<br/>` : ''
  return head + lines.join('<br/>')
}

const etfChartOption = computed(() => {
  const d = flowData.value
  if (!d?.ready) return {}
  const g = groupKey.value ? d.groups.find(x => x.key === groupKey.value) : null
  const main = ((g ? g.series : d.total.series) || []).slice(-flowWin.value)
  const mkt = (d.market_all.series || []).slice(-flowWin.value)
  const kmap = {}
  for (const b of (klineData.value?.bars || [])) kmap[b.date] = b
  const candles = main.map(s => {
    const b = kmap[s.date]
    return b ? [b.open, b.close, b.low, b.high] : null
  })
  const kName = klineRefName.value || (g ? g.label : '沪深300')
  return {
    tooltip: { trigger: 'axis', formatter: etfTooltipFmt },
    legend: { top: 0, textStyle: { fontSize: 11 } },
    grid: { left: 56, right: 64, top: 30, bottom: 24 },
    xAxis: { type: 'category', data: main.map(s => (s.date || '').slice(5)), axisLabel: { fontSize: 10, rotate: 30 } },
    yAxis: [
      { type: 'value', name: '亿元', axisLabel: { fontSize: 10 } },
      { type: 'value', name: '指数', scale: true, splitLine: { show: false }, axisLabel: { fontSize: 10 } },
    ],
    series: [
      {
        name: g ? `${g.label}净流入` : '宽基合计净流入', type: 'bar',
        data: main.map(s => s.net_in_yi), barMaxWidth: 30,
        itemStyle: { color: p => (p.value == null ? '#94a3b8' : (p.value >= 0 ? '#dc2626' : '#16a34a')) },
      },
      {
        name: kName, type: 'candlestick', yAxisIndex: 1, data: candles,
        itemStyle: {
          color: 'rgba(220,38,38,.45)', color0: 'rgba(22,163,74,.45)',
          borderColor: 'rgba(220,38,38,.9)', borderColor0: 'rgba(22,163,74,.9)',
        },
      },
      {
        name: '全市场ETF对照', type: 'line', smooth: true, symbol: 'none',
        data: mkt.map(s => s.net_in_yi),
        itemStyle: { color: '#7c3aed' }, lineStyle: { width: 1.5, opacity: .75 },
      },
    ],
  }
})

// 表格行：全部宽基按规模降序 / 选中组原序
const etfRows = computed(() => {
  const gs = flowData.value?.groups || []
  if (groupKey.value) {
    const g = gs.find(x => x.key === groupKey.value)
    return (g?.etfs || []).map(e => ({ ...e, glabel: g.label }))
  }
  return gs.flatMap(g => g.etfs.map(e => ({ ...e, glabel: g.label })))
    .sort((a, b) => (b.scale_yi || 0) - (a.scale_yi || 0))
})

const shownEtfRows = computed(() => etfRows.value.slice(0, shownEtf.value))

const winNetIn = computed(() => {
  const series = flowData.value?.total?.series || []
  const vals = series.slice(-flowWin.value)
  return Math.round(vals.reduce((a, s) => a + (s.net_in_yi || 0), 0) * 100) / 100
})

// ── Tab B：个股持仓信号 ────────────────────────────────────────
const data = ref(null)
const loading = ref(false)
const pending = ref(false)
const pendingMsg = ref('')
const error = ref('')
const moveTab = ref('new')
let pollTimer = null

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await axios.get('/api/national-team/overview')
    if (res.data?.pending) {
      pending.value = true
      pendingMsg.value = res.data.message || ''
      data.value = null
      schedulePoll()
    } else if (res.data?.error) {
      error.value = res.data.error
    } else {
      data.value = res.data
      pending.value = false
    }
  } catch (e) {
    error.value = '加载失败：' + (e.response?.data?.detail || e.message)
  } finally {
    loading.value = false
  }
}

function schedulePoll() {
  clearTimeout(pollTimer)
  pollTimer = setTimeout(async () => {
    try {
      const res = await axios.get('/api/national-team/overview')
      if (res.data?.pending) { schedulePoll(); return }
      if (res.data?.error) { error.value = res.data.error; pending.value = false; return }
      data.value = res.data
      pending.value = false
      pendingMsg.value = ''
    } catch (e) { schedulePoll() }
  }, 4000)
}

const netInflowClass = computed(() =>
  (data.value?.global?.net_inflow_yi || 0) >= 0 ? 'up-card' : 'down-card')

const moveTabLabel = computed(() =>
  MOVE_TABS.find(t => t.key === moveTab.value)?.label || '')

const flowOption = computed(() => {
  const trend = data.value?.global?.trend || []
  const labels = trend.map(t => t.label)
  const vals = trend.map(t => t.net_inflow_yi)
  return {
    tooltip: { trigger: 'axis', valueFormatter: v => (v == null ? '-' : v + ' 亿') },
    grid: { left: 56, right: 20, top: 20, bottom: 24 },
    xAxis: { type: 'category', data: labels, axisLabel: { fontSize: 10, rotate: 30 } },
    yAxis: { type: 'value', name: '亿元', axisLabel: { fontSize: 10 } },
    series: [{
      type: 'bar', data: vals, barMaxWidth: 34,
      itemStyle: {
        color: p => (p.value >= 0 ? '#dc2626' : '#16a34a'),
      },
    }],
  }
})

// ── 刷新（两个页签一起触发） ───────────────────────────────────
async function refresh() {
  busy.value = true
  try {
    await axios.post('/api/national-team/etf-flow/refresh')
    await axios.post('/api/national-team/overview/refresh')
  } catch (e) { /* 已在后台启动或进行中，继续等 */ }
  setTimeout(async () => {
    await Promise.all([loadFlow(), load()])
    busy.value = false
  }, 8000)
}

// ── 工具 ───────────────────────────────────────────────────────
const fmtNum = v => v == null ? '-' : Number(v).toLocaleString('zh-CN', { maximumFractionDigits: 1 })
const fmtSigned = v => v == null ? '-' : (v > 0 ? '+' : '') + Number(v).toFixed(1)
const fmtShares = v => {
  if (v == null) return '-'
  const n = Number(v)
  return n >= 1e8 ? (n / 1e8).toFixed(2) + ' 亿' : (n / 1e4).toFixed(0) + ' 万'
}
const fmtTime = t => t ? t.replace('T', ' ').slice(5, 16) : ''
const chgClass = r => (r.chg_mcap_yi || 0) > 0 ? 'up' : (r.chg_mcap_yi || 0) < 0 ? 'down' : ''
const flowClr = v => v == null ? '' : v >= 0 ? 'up' : 'down'
const flowCardClass = v => (v == null || v >= 0) ? 'up-card' : 'down-card'
const streakClass = d => d > 0 ? 'up' : d < 0 ? 'down' : ''
const streakText = d => d > 0 ? `连续${d}日申购` : d < 0 ? `连续${-d}日赎回` : '-'

function goStock(code) {
  if (code) router.push(`/stock/${code}`)
}

onMounted(() => { loadFlow(); load(); loadKline() })
onUnmounted(() => { clearTimeout(pollTimer); clearTimeout(flowTimer) })
</script>

<style scoped>
.nt-wrap { max-width: 1280px; margin: 0 auto; padding: 18px 16px 40px; display: flex; flex-direction: column; gap: 14px; }

/* header */
.nt-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.nt-title-row { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.nt-badge { display: inline-flex; align-items: center; gap: 6px; font-size: 14px; font-weight: 700; color: var(--text-1); background: var(--bg-card); border: 1px solid var(--border); padding: 6px 12px; border-radius: 8px; }
.nt-meta { font-size: 12px; color: var(--text-3); display: flex; gap: 6px; align-items: center; }
.meta-period { color: var(--cyan); font-weight: 600; }
.meta-sep { opacity: .5; }
.nt-refresh { display: inline-flex; align-items: center; gap: 6px; border: 1px solid var(--border); background: var(--bg-card); color: var(--text-2); padding: 7px 14px; border-radius: 8px; font-size: 12.5px; cursor: pointer; }
.nt-refresh:disabled { opacity: .5; cursor: not-allowed; }
.nt-refresh:hover:not(:disabled) { border-color: var(--cyan); color: var(--cyan); }

/* tabs */
.nt-tabs { display: flex; gap: 8px; }
.nt-tab { flex: 0 0 auto; display: inline-flex; align-items: baseline; gap: 8px; border: 1px solid var(--border); background: var(--bg-card); color: var(--text-2); font-size: 13.5px; font-weight: 600; padding: 9px 18px; border-radius: 10px; cursor: pointer; transition: border-color .15s, color .15s; }
.nt-tab:hover { border-color: var(--cyan); }
.nt-tab.active { border-color: var(--cyan); color: var(--cyan); background: rgba(8,145,178,.06); box-shadow: 0 0 0 1px var(--cyan) inset; }
.tab-sub { font-size: 10.5px; font-weight: 400; color: var(--text-3); }
.nt-tab.active .tab-sub { color: var(--cyan); opacity: .75; }

/* state cards */
.state-card { background: var(--bg-card); border: 1px solid var(--border); border-radius: 10px; padding: 44px 20px; display: flex; flex-direction: column; align-items: center; gap: 12px; }
.state-text { font-size: 13px; color: var(--text-2); }
.state-sub { font-size: 11.5px; color: var(--text-3); }
.state-card.error .state-text { color: var(--danger); }
.loading-ring { width: 26px; height: 26px; border: 3px solid var(--border); border-top-color: var(--cyan); border-radius: 50%; animation: spin 1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }

/* explain */
.nt-explain { background: var(--bg-card); border: 1px solid var(--border); border-radius: 10px; padding: 12px 16px; font-size: 12.5px; line-height: 1.8; color: var(--text-2); }
.nt-explain strong { color: var(--text-1); }
.nt-explain b { color: var(--cyan); font-weight: 600; }

/* signals */
.nt-signals { display: flex; flex-direction: column; gap: 6px; }
.sig-item { background: var(--bg-card); border: 1px solid var(--border); border-left: 3px solid var(--cyan); border-radius: 8px; padding: 9px 14px; font-size: 12.5px; color: var(--text-2); line-height: 1.7; }
.sig-item :deep(b) { color: var(--text-1); }

/* summary cards */
.nt-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 10px; }
.nt-card { background: var(--bg-card); border: 1px solid var(--border); border-radius: 10px; padding: 14px 12px; text-align: center; }
.nt-card .v { font-size: 20px; font-weight: 700; color: var(--text-1); font-variant-numeric: tabular-nums; }
.nt-card .v .u { font-size: 11px; font-weight: 400; color: var(--text-3); margin-left: 2px; }
.nt-card .l { margin-top: 4px; font-size: 11.5px; color: var(--text-3); }
.nt-card .s { margin-top: 2px; font-size: 10.5px; color: var(--text-3); opacity: .8; }
.nt-card .v.up { color: var(--up); }
.nt-card .v.down { color: var(--down); }
.nt-card.up-card { border-color: rgba(220,38,38,.35); }
.nt-card.down-card { border-color: rgba(22,163,74,.35); }

/* charts */
.chart-card { background: var(--bg-card); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px 8px; }
.chart-title { font-size: 12.5px; font-weight: 600; color: var(--text-1); margin-bottom: 4px; }
.kline-ref { display: inline-block; font-size: 11px; font-weight: 500; color: var(--text-3); background: var(--bg-surface); border: 1px solid var(--border); border-radius: 6px; padding: 1px 8px; margin-left: 8px; vertical-align: 1px; }
.kline-ref.err { color: var(--danger); }
.chart-title-row { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; }
.win-switch { display: flex; gap: 4px; }
.win-btn { border: 1px solid var(--border); background: var(--bg-card); color: var(--text-3); font-size: 11px; padding: 3px 10px; border-radius: 6px; cursor: pointer; }
.win-btn.active { border-color: var(--cyan); color: var(--cyan); background: rgba(8,145,178,.06); }

/* contrast line */
.ef-contrast { background: var(--bg-surface); border: 1px dashed var(--border); border-radius: 8px; padding: 9px 14px; font-size: 12px; color: var(--text-3); line-height: 1.7; }
.ef-contrast b { font-variant-numeric: tabular-nums; }
.ef-contrast b.up { color: var(--up); }
.ef-contrast b.down { color: var(--down); }

/* index chips */
.ef-chips { display: flex; gap: 8px; flex-wrap: wrap; }
.ef-chip { display: inline-flex; align-items: center; gap: 6px; border: 1px solid var(--border); background: var(--bg-card); color: var(--text-2); font-size: 12px; padding: 6px 12px; border-radius: 18px; cursor: pointer; transition: border-color .15s; }
.ef-chip:hover { border-color: var(--cyan); }
.ef-chip.active { border-color: var(--cyan); color: var(--cyan); background: rgba(8,145,178,.06); box-shadow: 0 0 0 1px var(--cyan) inset; }
.chip-cnt { font-size: 10px; background: var(--bg-surface); border-radius: 8px; padding: 1px 6px; color: var(--text-3); }
.chip-flow { font-size: 11px; font-weight: 700; font-variant-numeric: tabular-nums; }
.chip-flow.up { color: var(--up); }
.chip-flow.down { color: var(--down); }

/* tables */
.tbl-wrap { background: var(--bg-card); border: 1px solid var(--border); border-radius: 10px; overflow-x: auto; }
.nt-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.nt-table th { padding: 9px 10px; text-align: center; font-weight: 600; color: var(--text-3); background: var(--bg-surface); border-bottom: 1px solid var(--border); white-space: nowrap; font-size: 11.5px; }
.nt-table td { padding: 8px 10px; text-align: center; border-bottom: 1px solid var(--border-light); color: var(--text-2); white-space: nowrap; }
.nt-table tbody tr:hover { background: var(--bg-hover); }
.nt-table .ta-l { text-align: left; }
.nt-table .ta-r { text-align: right; }
.mono { font-variant-numeric: tabular-nums; font-family: var(--font-mono, monospace); }
.stock-link { color: var(--cyan); cursor: pointer; font-weight: 600; }
.stock-link:hover { text-decoration: underline; }
.stock-code { color: var(--text-3); font-size: 11px; margin-left: 5px; }
.holders { max-width: 240px; overflow: hidden; text-overflow: ellipsis; }
.up { color: var(--up); }
.down { color: var(--down); }
.empty-cell { text-align: center; color: var(--text-3); padding: 22px; }

/* etf table extras */
.nt-table tbody tr.row-open { background: var(--bg-hover); }
.hj-badge { font-size: 10px; color: var(--danger); background: rgba(220,38,38,.08); border: 1px solid rgba(220,38,38,.25); border-radius: 4px; padding: 0 5px; margin-left: 5px; }
.split-mark { font-size: 10px; color: var(--amber); border: 1px solid rgba(217,119,6,.3); border-radius: 4px; padding: 0 4px; margin-left: 4px; cursor: help; }
.exp-arrow { color: var(--text-3); font-size: 11px; transition: transform .15s; }
.exp-arrow.open { transform: rotate(180deg); color: var(--cyan); }
.holdings-row td { background: var(--bg-surface); padding: 10px 14px; white-space: normal; }
.hd-loading { font-size: 12px; color: var(--text-3); padding: 4px 0; }
.hd-loading.err { color: var(--danger); }
.hd-q { font-size: 11.5px; color: var(--text-3); margin-bottom: 6px; }
.nt-table.mini { font-size: 11.5px; }
.nt-table.mini th { padding: 6px 8px; }
.nt-table.mini td { padding: 5px 8px; border-bottom: 1px solid var(--border-light); }
.hd-more { display: flex; justify-content: center; }

/* moves tabs */
.mv-tabs { display: flex; gap: 8px; flex-wrap: wrap; }
.mv-tab { border: 1px solid var(--border); background: var(--bg-card); color: var(--text-2); font-size: 12.5px; padding: 6px 14px; border-radius: 20px; cursor: pointer; display: inline-flex; align-items: center; gap: 6px; }
.mv-tab.active { border-color: var(--cyan); color: var(--cyan); background: rgba(8,145,178,.06); }
.mv-cnt { font-size: 10.5px; background: var(--bg-surface); border-radius: 8px; padding: 1px 6px; color: var(--text-3); }
.nt-moves { display: flex; flex-direction: column; gap: 10px; }

/* notes */
.nt-notes { background: var(--bg-surface); border: 1px dashed var(--border); border-radius: 8px; padding: 10px 14px; }
.note-item { font-size: 11.5px; color: var(--text-3); line-height: 1.8; }
</style>
