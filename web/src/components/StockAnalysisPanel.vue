<template>
  <div class="sap-wrap">

    <!-- ── Loading ─────────────────────────────────────────────────────── -->
    <div v-if="loadingOverview" class="card loading-card">
      <span class="spinner"></span><span class="text-2">加载中...</span>
    </div>

    <template v-else-if="overview">

      <!-- ── 1. 概览 ───────────────────────────────────────────────────── -->
      <template v-if="!hideOverview">
      <div class="ov-card card">
        <div class="ov-left">
          <div class="ov-name">{{ overview.name }}<span class="ov-code">{{ overview.symbol }}</span></div>
          <div class="ov-price-row">
            <span class="ov-price">{{ fmtPrice(overview.price ?? overview.yesterday_close) }}</span>
            <span :class="['ov-chg', chgClass(overview.change_pct)]">{{ fmtChg(overview.change_pct) }}</span>
            <span class="ov-market text-3">{{ overview.market }}</span>
          </div>
          <div class="ov-meta">
            <span>今开 <b>{{ fmtPrice(overview.open) }}</b></span>
            <span>昨收 <b>{{ fmtPrice(overview.yesterday_close) }}</b></span>
            <span>最高 <b class="pos">{{ fmtPrice(overview.high) }}</b></span>
            <span>最低 <b class="neg">{{ fmtPrice(overview.low) }}</b></span>
            <span>成交额 <b>{{ fmtAmount(overview.turnover_amount) }}</b></span>
            <span>换手率 <b>{{ overview.turnover_rate?.toFixed(2) ?? '-' }}%</b></span>
          </div>
        </div>
        <div class="ov-right">
          <div class="ov-metric" v-for="m in overviewMetrics" :key="m.label">
            <span class="ov-metric-val" :class="m.cls">{{ m.value }}</span>
            <span class="ov-metric-lbl">{{ m.label }}</span>
          </div>
        </div>
      </div>

      </template><!-- /hideOverview -->

      <!-- ── 2. 技术信号 ───────────────────────────────────────────────── -->
      <div v-if="!loadingTech && technical" :class="['signal-banner', technical.signal]">
        <span class="signal-label">技术信号</span>
        <span class="signal-val">{{ signalText[technical.signal] ?? '-' }}</span>
        <span class="signal-meta">
          支撑 <b>{{ technical.support ?? '-' }}</b> &nbsp;·&nbsp; 压力 <b>{{ technical.resistance ?? '-' }}</b>
        </span>
        <div class="signal-chips">
          <span v-if="lastRsi" :class="['ind-chip', lastRsi > 70 ? 'overbought' : lastRsi < 30 ? 'oversold' : 'neutral-chip']">
            RSI&nbsp;{{ lastRsi.toFixed(1) }}
          </span>
          <span v-if="macdState" :class="['ind-chip', macdState.goldenCross ? 'golden' : macdState.deathCross ? 'death' : macdState.positive ? 'macd-pos' : 'macd-neg']">
            MACD&nbsp;{{ macdState.label }}
          </span>
        </div>
      </div>

      <!-- ── 2.5 主力行为 ─────────────────────────────────────────────── -->
      <div v-if="!loadingMainforce && mainforce" class="mf-block">
        <div class="mf-title">主力行为</div>
        <div v-if="mainforce.intent" :class="['mf-intent', intentClass(mainforce.intent.score)]">
          <span class="mf-intent-label">{{ mainforce.intent.label }}</span>
          <span class="mf-intent-score">意图分 {{ mainforce.intent.score }}</span>
          <span class="mf-intent-msg">{{ mainforce.intent.msg }}</span>
        </div>
        <div v-if="mainforce.discharge" class="mf-row">
          <span class="mf-tag mf-tag-discharge">出货</span>
          <span :class="['mf-level', 'lvl-discharge-' + lvlKey(mainforce.discharge.level)]">{{ mainforce.discharge.level }}</span>
          <span class="mf-msg">{{ mainforce.discharge.msg }}</span>
          <div v-if="mainforce.discharge.reasons?.length" class="mf-reasons">
            <span v-for="(r, i) in mainforce.discharge.reasons" :key="'d'+i" class="mf-reason">· {{ r.msg }}</span>
          </div>
        </div>
        <div v-if="mainforce.support" class="mf-row">
          <span class="mf-tag mf-tag-support">承接</span>
          <span :class="['mf-level', 'lvl-support-' + lvlKey(mainforce.support.level)]">{{ mainforce.support.level }}</span>
          <span class="mf-msg">{{ mainforce.support.msg }}</span>
          <div v-if="mainforce.support.reasons?.length" class="mf-reasons">
            <span v-for="(r, i) in mainforce.support.reasons" :key="'s'+i" class="mf-reason">· {{ r.msg }}</span>
          </div>
        </div>
        <div v-if="mainforce.accumulation" class="mf-row">
          <span class="mf-tag mf-tag-accumulation">建仓</span>
          <span :class="['mf-level', 'lvl-accumulation-' + lvlKey(mainforce.accumulation.level)]">{{ mainforce.accumulation.level }}</span>
          <span class="mf-msg">{{ mainforce.accumulation.msg }}</span>
          <div v-if="mainforce.accumulation.reasons?.length" class="mf-reasons">
            <span v-for="(r, i) in mainforce.accumulation.reasons" :key="'a'+i" class="mf-reason">· {{ r.msg }}</span>
          </div>
        </div>
        <div v-if="mainforce.control" class="mf-row">
          <span class="mf-tag mf-tag-control">控盘</span>
          <span :class="['mf-level', 'lvl-control-' + lvlKey(mainforce.control.level)]">{{ mainforce.control.level }}</span>
          <span class="mf-msg">{{ mainforce.control.msg }}</span>
          <div v-if="mainforce.control.reasons?.length" class="mf-reasons">
            <span v-for="(r, i) in mainforce.control.reasons" :key="'c'+i" class="mf-reason">· {{ r.msg }}</span>
          </div>
        </div>
      </div>

      <!-- ── 2.6 资金流向(当日四维)─────────────────────────────────── -->
      <div v-if="!loadingFlow4 && capFlow" class="cf4-block">
        <div class="cf4-head">
          <span class="cf4-title">资金流向</span>
          <span v-if="capFlow.meta?.realtime" class="cf4-live">盘中实时</span>
          <span v-if="capFlow.darkflow_summary?.msg" class="cf4-sum">{{ capFlow.darkflow_summary.msg }}</span>
          <div style="flex:1"></div>
          <span v-if="capFlow.meta?.truncated || (capFlow.meta?.tick_count && capFlow.meta.tick_count < 3000)" class="cf4-warn" title="TDX免费逐笔约3000笔,结果为采样">采样</span>
        </div>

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
        <div v-else class="cf4-empty text-3">{{ capFlow.meta?.error ? ('逐笔拉取失败: ' + capFlow.meta.error) : '盘后无当日逐笔,4维次日盘中再看' }}</div>

        <div v-if="capFlow.flow4 && cf4Total > 0" class="cf4-bar">
          <div class="cf4-seg cf4-seg-in"  :style="{flex: max1(capFlow.flow4.dark_in)}"    :title="'暗盘流入 ' + fmtAmount(capFlow.flow4.dark_in)"></div>
          <div class="cf4-seg cf4-seg-in"  :style="{flex: max1(capFlow.flow4.bright_in)}"  :title="'明盘流入 ' + fmtAmount(capFlow.flow4.bright_in)"></div>
          <div class="cf4-seg cf4-seg-out" :style="{flex: max1(capFlow.flow4.bright_out)}" :title="'明盘流出 ' + fmtAmount(capFlow.flow4.bright_out)"></div>
          <div class="cf4-seg cf4-seg-out" :style="{flex: max1(capFlow.flow4.dark_out)}"   :title="'暗盘流出 ' + fmtAmount(capFlow.flow4.dark_out)"></div>
        </div>

        <div v-if="capFlow.flow4" class="cf4-net-row">
          <span class="cf4-net"><span class="cf4-net-lbl">暗盘净</span><b :class="netClass(capFlow.flow4.dark_net)">{{ fmtNet(capFlow.flow4.dark_net) }}</b></span>
          <span class="cf4-net"><span class="cf4-net-lbl">明盘净</span><b :class="netClass(capFlow.flow4.bright_net)">{{ fmtNet(capFlow.flow4.bright_net) }}</b></span>
          <span class="cf4-net"><span class="cf4-net-lbl">主力合计</span><b :class="netClass(capTotalNet)">{{ fmtNet(capTotalNet) }}</b></span>
        </div>

        <div v-if="capFlow.history?.length" class="cf4-spark">
          <span class="cf4-spark-lbl text-3">主力净额 {{ capFlow.history.length }}日</span>
          <div class="cf4-spark-bars">
            <div v-for="(h, i) in capFlow.history" :key="h.date"
                 :class="['cf4-bar-col', h.main_net >= 0 ? 'up' : 'down']"
                 :style="{height: sparkH(h.main_net) + '%'}"
                 :title="h.date + ' · ' + fmtNet(h.main_net)"></div>
          </div>
        </div>
      </div>
      <div v-else-if="loadingFlow4" class="cf4-block cf4-loading">
        <span class="spinner"></span><span class="text-3">拉取逐笔资金(3-15s)...</span>
      </div>
      <div v-else class="cf4-block cf4-loading">
        <span class="cf4-title">资金流向</span>
        <span class="text-3">逐笔资金加载失败(后端未就绪或盘后无逐笔),刷新重试</span>
      </div>

      <!-- ── 3. AI综合分析 ──────────────────────────────────────────────── -->
      <div class="section-block card">
        <div class="sec-title-row">
          <span class="sec-title">AI综合分析</span>
          <button v-if="aiResult && !loadingAI" class="btn-ghost btn-sm" @click="runAI">重新分析</button>
        </div>
        <div v-if="loadingAI" class="sec-loading loading-ai">
          <span class="spinner"></span>AI 正在分析 {{ overview.name }}，请稍候...
        </div>
        <template v-else-if="aiResult">
          <!-- Verdict badges -->
          <div v-if="aiResult.verdicts && Object.keys(aiResult.verdicts).length" class="verdict-row">
            <div v-for="(val, key) in aiResult.verdicts" :key="key" :class="['verdict-chip', verdictClass(val)]">
              <span class="vd-dim">{{ { news:'消息面', tech:'技术面', fundamental:'基本面', overall:'综合' }[key] }}</span>
              <span class="vd-val">{{ val }}</span>
            </div>
          </div>
          <div class="ai-result-body">
            <div class="ai-meta-row">
              <span class="text-3 tiny">{{ aiResult.generated_at?.replace('T',' ') }}</span>
            </div>
            <div class="ai-body" v-html="renderMarkdown(aiResult.analysis)"></div>
          </div>
        </template>
        <div v-else class="sec-empty"><span class="spinner"></span></div>
      </div>

      <!-- ── 3.5 机构荐股 ───────────────────────────────────────────────── -->
      <div class="section-block card">
        <div class="sec-title-row">
          <span class="sec-title">机构荐股</span>
          <span v-if="repSummary?.count" class="rep-sub text-3">近 {{ repSummary.count }} 篇 · 最新 {{ repSummary.latest_date }}</span>
          <div style="flex:1"></div>
          <span v-if="repSummary?.top_rating" :class="['rep-toprating', ratingCls(repSummary.top_rating)]">{{ repSummary.top_rating }}</span>
        </div>

        <div v-if="loadingReports" class="sec-loading"><span class="spinner"></span>加载机构研报...</div>
        <template v-else-if="repSummary?.count">
          <!-- 评级分布 -->
          <div class="rating-chips">
            <span v-for="(n, name) in repSummary.ratings" :key="name" :class="['rating-chip', ratingCls(name)]">
              {{ name }} <b>{{ n }}</b>
            </span>
          </div>

          <!-- 目标价：一致/最高/最低 + 较现价空间 -->
          <div v-if="repSummary.target" class="rep-targets">
            <div class="rt-item rt-avg">
              <span class="rt-lbl">一致目标价</span>
              <span class="rt-val">{{ repSummary.target.avg }}</span>
              <span v-if="targetUpside(repSummary.target.avg) != null" :class="['rt-up', targetUpside(repSummary.target.avg) >= 0 ? 'pos' : 'neg']">
                {{ targetUpside(repSummary.target.avg) >= 0 ? '+' : '' }}{{ targetUpside(repSummary.target.avg) }}%
              </span>
            </div>
            <div class="rt-item"><span class="rt-lbl">最高</span><span class="rt-val">{{ repSummary.target.high }}</span></div>
            <div class="rt-item"><span class="rt-lbl">最低</span><span class="rt-val">{{ repSummary.target.low }}</span></div>
            <div class="rt-item"><span class="rt-lbl">给价机构</span><span class="rt-val">{{ repSummary.target.count }}家</span></div>
          </div>

          <!-- 一致预期 EPS/PE -->
          <div class="consensus">
            <div class="cons-item"><span class="ck">今年</span><span class="cv">EPS {{ fmtNum(repSummary.eps_this) }}</span><span class="ck2">PE {{ fmtNum(repSummary.pe_this) }}</span></div>
            <div class="cons-item"><span class="ck">明年</span><span class="cv">EPS {{ fmtNum(repSummary.eps_next) }}</span><span class="ck2">PE {{ fmtNum(repSummary.pe_next) }}</span></div>
            <div class="cons-item"><span class="ck">后年</span><span class="cv">EPS {{ fmtNum(repSummary.eps_next2) }}</span><span class="ck2">PE {{ fmtNum(repSummary.pe_next2) }}</span></div>
          </div>

          <!-- 研报列表（点击展开正文） -->
          <div class="rep-list">
            <template v-for="r in reports" :key="r.info_code">
              <div class="rep-row" :class="{ open: expanded === r.info_code }"
                   @click="toggleReport(r.info_code)" title="点击查看研报内容">
                <span class="rep-caret">{{ expanded === r.info_code ? '▾' : '▸' }}</span>
                <span :class="['rep-rating', ratingCls(r.rating)]">{{ r.rating || '—' }}</span>
                <span class="rep-title">{{ r.title }}</span>
                <span class="rep-org hide-mobile">{{ r.org }}</span>
                <span class="rep-tp hide-mobile" v-if="r.target_price">目标 {{ r.target_price }}</span>
                <span class="rep-date mono">{{ r.publish_date }}</span>
              </div>
              <div v-if="expanded === r.info_code" class="rep-body">
                <div v-if="reportText[r.info_code]?.loading" class="rep-body-loading">
                  <span class="spinner"></span><span class="text-3">加载研报正文...</span>
                </div>
                <template v-else>
                  <pre v-if="reportText[r.info_code]?.text" class="rep-text">{{ reportText[r.info_code].text }}</pre>
                  <div v-else class="rep-body-empty text-3">未能提取该研报正文（东财反爬/无 PDF）。</div>
                  <a class="rep-pdf-link" :href="reportText[r.info_code]?.pdf_url || pdfUrl(r.info_code)"
                     target="_blank" rel="noopener">打开 PDF 原文 →</a>
                </template>
              </div>
            </template>
          </div>
        </template>
        <div v-else class="sec-empty">暂无机构研报覆盖</div>
      </div>

      <!-- ── 4. 消息面 ─────────────────────────────────────────────────── -->
      <div class="section-block card">
        <div class="sec-title">消息面</div>

        <!-- Sentiment bar -->
        <div v-if="!loadingNews" class="sentiment-bar">
          <div class="sb-item sb-pos">
            <span class="sb-count">{{ sentimentCounts.positive }}</span>
            <span class="sb-lbl">利好</span>
          </div>
          <div class="sb-track">
            <div class="sb-seg seg-pos" :style="{ flex: sentimentCounts.positive }"></div>
            <div class="sb-seg seg-neu" :style="{ flex: sentimentCounts.neutral }"></div>
            <div class="sb-seg seg-neg" :style="{ flex: sentimentCounts.negative }"></div>
          </div>
          <div class="sb-item sb-neu">
            <span class="sb-count">{{ sentimentCounts.neutral }}</span>
            <span class="sb-lbl">中立</span>
          </div>
          <div class="sb-item sb-neg">
            <span class="sb-count">{{ sentimentCounts.negative }}</span>
            <span class="sb-lbl">利空</span>
          </div>
          <div class="sb-total">共 {{ newsItems.length }} 条</div>
        </div>

        <!-- News list -->
        <div v-if="loadingNews" class="sec-loading"><span class="spinner"></span>加载公告...</div>
        <template v-else-if="newsItems.length">
          <div v-for="item in newsItems" :key="item.title+item.date" class="news-item" @click="item._exp = !item._exp">
            <div class="ni-row">
              <span :class="['sdot', item.sentiment]"></span>
              <span class="ni-title">{{ item.title }}</span>
              <span class="ni-time">{{ item.date }}</span>
            </div>
            <div v-if="item._exp && item.url" class="ni-link">
              <a :href="item.url" target="_blank" rel="noopener" class="text-3" style="font-size:11px">查看原文 →</a>
            </div>
          </div>
        </template>
        <div v-else class="sec-empty">暂无公告数据</div>

        <!-- 龙虎榜 -->
        <template v-if="fundamental?.billboard?.length">
          <div class="sub-title" style="margin-top:16px">近期龙虎榜</div>
          <table class="data-table responsive-table">
            <thead><tr><th>日期</th><th>收盘价</th><th>涨跌幅</th><th>上榜原因</th></tr></thead>
            <tbody>
              <tr v-for="b in fundamental.billboard" :key="b.date+b.reason">
                <td class="td-ts" data-label="日期">{{ b.date }}</td>
                <td class="mono" data-label="收盘价">{{ b.close }}</td>
                <td data-label="涨跌幅" :class="chgClass(b.change_pct)">{{ fmtChg(b.change_pct) }}</td>
                <td class="text-2" data-label="上榜原因" style="font-size:12px">{{ b.reason }}</td>
              </tr>
            </tbody>
          </table>
        </template>

        <!-- 十大股东 -->
        <template v-if="fundamental?.holders?.length">
          <div class="sub-title" style="margin-top:16px">十大股东（最新两期）</div>
          <table class="data-table responsive-table">
            <thead><tr><th>报告期</th><th>股东名称</th><th>类型</th><th>持股(万)</th><th>持股%</th><th>变动</th></tr></thead>
            <tbody>
              <tr v-for="h in fundamental.holders" :key="h.name+h.report_date">
                <td class="td-ts" data-label="报告期">{{ h.report_date }}</td>
                <td class="fw-600 cell-primary" data-label="股东名称">{{ h.name }}</td>
                <td data-label="类型"><span v-if="h.type" class="type-chip">{{ h.type }}</span></td>
                <td class="mono" data-label="持股(万)">{{ h.shares ? (h.shares/10000).toFixed(0) : '-' }}</td>
                <td class="mono" data-label="持股%">{{ h.pct?.toFixed(2) ?? '-' }}%</td>
                <td data-label="变动" :class="h.change?.includes('增') ? 'pos' : h.change?.includes('减') ? 'neg' : ''">{{ h.change }}</td>
              </tr>
            </tbody>
          </table>
        </template>
      </div>

    </template>

    <div v-else-if="!loadingOverview" class="card loading-card"><span class="text-3">暂无数据</span></div>
  </div>
</template>

<script setup>
import { ref, computed, watch } from 'vue'
import axios from 'axios'

const props = defineProps({
  symbol:      { type: String, required: true },
  hideOverview: { type: Boolean, default: false },
})

// ── State ──────────────────────────────────────────────────────────────────────
const overview    = ref(null)
const technical   = ref(null)
const fundamental = ref(null)
const newsItems   = ref([])
const aiResult    = ref(null)
const reports     = ref([])
const repSummary  = ref(null)
const mainforce   = ref(null)   // 主力行为 {discharge, support}
const expanded    = ref(null)   // 当前展开的研报 info_code
const reportText  = ref({})     // info_code -> { loading, text, pdf_url }

const loadingOverview = ref(false)
const loadingTech     = ref(false)
const loadingFund     = ref(false)
const loadingNews     = ref(false)
const loadingAI       = ref(false)
const loadingReports  = ref(false)
const loadingMainforce = ref(false)
const capFlow        = ref(null)     // 资金四象限 {flow4, darkflow_summary, history, meta}
const loadingFlow4   = ref(false)

const signalText = { bullish: '多头趋势', bearish: '空头趋势', neutral: '震荡整理' }

// ── Computed ───────────────────────────────────────────────────────────────────
const overviewMetrics = computed(() => {
  const o = overview.value
  if (!o) return []
  return [
    { label: 'PE(TTM)', value: o.pe_ttm?.toFixed(2) ?? '-' },
    { label: 'PB',      value: o.pb?.toFixed(2) ?? '-' },
    { label: 'ROE',     value: o.roe ? o.roe + '%' : '-', cls: roeClass(o.roe) },
    { label: '总市值',  value: fmtBillion(o.market_cap) },
    { label: '流通市值', value: fmtBillion(o.circ_cap) },
    { label: '毛利率',  value: o.gross_margin != null ? o.gross_margin.toFixed(1) + '%' : '-' },
  ]
})


const lastRsi = computed(() => {
  const arr = (technical.value?.rsi || []).filter(v => v != null)
  return arr.length ? arr[arr.length - 1] : null
})

const macdState = computed(() => {
  const m = technical.value?.macd
  if (!m) return null
  const hist = (m.hist || []).filter(v => v != null)
  const dif  = (m.dif  || []).filter(v => v != null)
  const dea  = (m.dea  || []).filter(v => v != null)
  if (!hist.length) return null
  const lastHist = hist[hist.length - 1]
  const prevHist = hist.length > 1 ? hist[hist.length - 2] : 0
  const lastDif  = dif.length ? dif[dif.length - 1] : 0
  const lastDea  = dea.length ? dea[dea.length - 1] : 0
  // Detect cross
  const prevDif  = dif.length > 1 ? dif[dif.length - 2] : lastDif
  const prevDea  = dea.length > 1 ? dea[dea.length - 2] : lastDea
  const goldenCross = prevDif <= prevDea && lastDif > lastDea
  const deathCross  = prevDif >= prevDea && lastDif < lastDea
  return {
    hist: lastHist,
    growing: lastHist > prevHist,
    positive: lastHist > 0,
    goldenCross,
    deathCross,
    label: goldenCross ? '金叉' : deathCross ? '死叉' : lastHist > 0 ? '多头' : '空头',
  }
})

const sentimentCounts = computed(() => {
  const items = newsItems.value
  return {
    positive: items.filter(i => i.sentiment === 'positive').length,
    neutral:  items.filter(i => i.sentiment === 'neutral' || !i.sentiment).length,
    negative: items.filter(i => i.sentiment === 'negative').length,
  }
})

// ── Data loading ───────────────────────────────────────────────────────────────
async function loadAll(sym) {
  if (!sym) return
  loadingOverview.value = true
  overview.value = null; technical.value = null; fundamental.value = null
  newsItems.value = []; aiResult.value = null
  reports.value = []; repSummary.value = null
  mainforce.value = null
  capFlow.value = null
  expanded.value = null; reportText.value = {}
  try {
    const res = await axios.get(`/api/stock-analysis/${sym}/overview`)
    overview.value = res.data
  } catch {}
  loadingOverview.value = false
  // Load all data in parallel, then auto-trigger AI
  await Promise.all([loadTechnical(sym), loadFundamental(sym), loadNews(sym), loadReports(sym), loadMainforce(sym), loadFlow4(sym)])
  runAI()
}

async function loadTechnical(sym) {
  loadingTech.value = true
  try { const r = await axios.get(`/api/stock-analysis/${sym}/technical`, { params: { days: 120 } }); technical.value = r.data } catch {}
  loadingTech.value = false
}

async function loadFundamental(sym) {
  loadingFund.value = true
  try { const r = await axios.get(`/api/stock-analysis/${sym}/fundamental`); fundamental.value = r.data } catch {}
  loadingFund.value = false
}

async function loadNews(sym) {
  loadingNews.value = true
  try { const r = await axios.get(`/api/news/stock/${sym}`, { params: { count: 30 } }); newsItems.value = (r.data.items || []).map(i => ({ ...i, _exp: false })) } catch {}
  loadingNews.value = false
}

async function runAI() {
  loadingAI.value = true; aiResult.value = null
  try { const r = await axios.post(`/api/stock-analysis/${props.symbol}/ai`); aiResult.value = r.data }
  catch (e) { aiResult.value = { analysis: 'AI分析失败: ' + (e.response?.data?.detail || e.message), generated_at: new Date().toISOString(), context: {} } }
  loadingAI.value = false
}

// 机构荐股（研报）：研报接口要纯 6 位代码，剥掉 SH/SZ/BJ 前后缀
function plainCode(sym) {
  return String(sym || '').toUpperCase().replace(/^(SH|SZ|BJ)/, '').replace(/\.(SH|SZ|BJ)$/, '')
}
async function loadReports(sym) {
  const code = plainCode(sym)
  loadingReports.value = true
  try {
    const [repRes, sumRes] = await Promise.all([
      axios.get(`/api/research/reports/${code}`, { params: { page_size: 20 } }),
      axios.get(`/api/research/summary/${code}`),
    ])
    reports.value = repRes.data.reports || []
    repSummary.value = sumRes.data || null
  } catch (e) {
    reports.value = []; repSummary.value = null
  }
  loadingReports.value = false
}

async function loadMainforce(sym) {
  loadingMainforce.value = true
  try {
    const r = await axios.get(`/api/stock-analysis/${sym}/momentum`, { params: { days: 120 } })
    mainforce.value = r.data?.mainforce || null
  } catch { mainforce.value = null }
  loadingMainforce.value = false
}

async function loadFlow4(sym) {
  const code = plainCode(sym)
  loadingFlow4.value = true
  try {
    const r = await axios.get(`/api/capital/flow4/${code}`)
    capFlow.value = r.data
  } catch { capFlow.value = null }
  loadingFlow4.value = false
}

async function toggleReport(infoCode) {
  if (!infoCode) return
  if (expanded.value === infoCode) { expanded.value = null; return }  // 收起
  expanded.value = infoCode
  if (reportText.value[infoCode]) return  // 已取过，复用缓存
  reportText.value = { ...reportText.value, [infoCode]: { loading: true, text: '', pdf_url: pdfUrl(infoCode) } }
  try {
    const { data } = await axios.get(`/api/research/report-text/${infoCode}`)
    reportText.value = { ...reportText.value, [infoCode]: { loading: false, text: data.text || '', pdf_url: data.pdf_url || pdfUrl(infoCode) } }
  } catch {
    reportText.value = { ...reportText.value, [infoCode]: { loading: false, text: '', pdf_url: pdfUrl(infoCode) } }
  }
}

// ── Helpers ────────────────────────────────────────────────────────────────────
const cf4Total = computed(() => {
  const f = capFlow.value?.flow4
  if (!f) return 0
  return Math.abs(f.dark_in||0) + Math.abs(f.dark_out||0) + Math.abs(f.bright_in||0) + Math.abs(f.bright_out||0)
})
const capTotalNet = computed(() => {
  const f = capFlow.value?.flow4
  if (!f) return 0
  return (f.dark_net||0) + (f.bright_net||0)
})
const cf4SparkMax = computed(() => {
  const h = capFlow.value?.history || []
  let m = 0
  for (const r of h) m = Math.max(m, Math.abs(r.main_net||0))
  return m || 1
})
function max1(v) { return Math.max(v || 0, 0) }
function sparkH(net) { return Math.max(4, Math.min(100, Math.abs(net||0) / cf4SparkMax.value * 100)) }
function netClass(v) { return v == null ? '' : v > 0 ? 'cf4-pos' : v < 0 ? 'cf4-neg' : 'cf4-zero' }
function fmtNet(v) {
  if (v == null || isNaN(v)) return '-'
  const sign = v < 0 ? '-' : ''
  const a = Math.abs(v)
  if (a >= 1e8) return sign + (a/1e8).toFixed(2) + '亿'
  if (a >= 1e4) return sign + (a/1e4).toFixed(1) + '万'
  return sign + a.toFixed(0)
}
function fmtPrice(v)   { return (v == null || v === 0) ? '-' : Number(v).toFixed(2) }
function fmtChg(v)     { return v == null ? '-' : (v >= 0 ? '+' : '') + Number(v).toFixed(2) + '%' }
function fmtAmount(v)  { if (!v) return '-'; return v >= 1e8 ? (v/1e8).toFixed(2)+'亿' : v >= 1e4 ? (v/1e4).toFixed(0)+'万' : String(v) }
function fmtBillion(v) { return v ? (v/1e8).toFixed(1)+'亿' : '-' }
function fmtNum(v)     { return (v == null || v === '') ? '-' : Number(v).toFixed(2) }
function lvlKey(l)     { return l === '高' ? 'high' : l === '中' ? 'mid' : 'low' }
function intentClass(s) { return s == null ? '' : s >= 60 ? 'intent-strong-pos' : s >= 30 ? 'intent-pos' : s <= -60 ? 'intent-strong-neg' : s <= -30 ? 'intent-neg' : 'intent-neutral' }
function chgClass(v)   { return v == null ? '' : v > 0 ? 'pos' : v < 0 ? 'neg' : '' }

// 研报相关 helper
function pdfUrl(infoCode) { return `https://pdf.dfcfw.com/pdf/H3_${infoCode}_1.pdf` }
function ratingCls(r) {
  const s = String(r || '')
  if (/买入|增持|强烈推荐|推荐|跑赢|outperform|buy/i.test(s)) return 'buy'
  if (/卖出|减持|回避|跑输|underperform|sell/i.test(s)) return 'sell'
  return 'hold'
}
// 一致目标价较当前价的上涨空间(%)
function targetUpside(tp) {
  const cur = overview.value?.price ?? overview.value?.yesterday_close
  if (!cur || !tp) return null
  return Math.round((tp / cur - 1) * 1000) / 10
}
function roeClass(v)   { return v == null ? '' : v > 15 ? 'pos' : v > 0 ? '' : 'neg' }
const VERDICT_POS = new Set(['利好','看涨','低估','买入'])
const VERDICT_NEG = new Set(['利空','看跌','高估','减仓'])
function verdictClass(v) {
  if (VERDICT_POS.has(v)) return 'vd-pos'
  if (VERDICT_NEG.has(v)) return 'vd-neg'
  return 'vd-neu'
}

function renderMarkdown(text) {
  if (!text) return ''
  return text
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/^#{1,3}\s+(.+)$/gm, '<h4>$1</h4>')
    .replace(/\n/g, '<br>')
}

watch(() => props.symbol, sym => { if (sym) loadAll(sym) }, { immediate: true })
</script>

<style scoped>
.sap-wrap { display: flex; flex-direction: column; gap: 12px; }

/* ── Overview ── */
.ov-card { display: flex; gap: 24px; padding: 16px 20px; flex-wrap: wrap; }
.ov-left { flex: 1; min-width: 260px; }
.ov-name { font-size: 17px; font-weight: 700; color: var(--text-1); }
.ov-code { font-size: 12px; color: var(--text-3); font-family: var(--font-mono); margin-left: 8px; }
.ov-price-row { display: flex; align-items: baseline; gap: 10px; margin: 6px 0; }
.ov-price { font-size: 26px; font-weight: 700; color: var(--text-1); font-family: var(--font-mono); }
.ov-chg   { font-size: 15px; font-weight: 600; }
.ov-market { font-size: 12px; }
.ov-meta { display: flex; flex-wrap: wrap; gap: 14px; font-size: 12px; color: var(--text-2); margin-top: 6px; }
.ov-meta b { color: var(--text-1); }
.ov-right { display: flex; flex-wrap: wrap; gap: 10px; align-content: flex-start; }
.ov-metric { background: var(--bg-elevated); border-radius: var(--radius-sm); padding: 7px 12px; text-align: center; min-width: 70px; }
.ov-metric-val { display: block; font-size: 15px; font-weight: 700; font-family: var(--font-mono); color: var(--text-1); }
.ov-metric-lbl { font-size: 10px; color: var(--text-3); margin-top: 2px; }

/* ── Signal banner ── */
.signal-banner { display: flex; align-items: center; gap: 14px; padding: 10px 18px; border-radius: var(--radius-md); border: 1px solid var(--border); flex-wrap: wrap; }
/* A股语义：看多=红(涨)、看空=绿(跌) */
.signal-banner.bullish { background: rgba(220,38,38,.08); border-color: rgba(220,38,38,.27); }
.signal-banner.bearish { background: rgba(22,163,74,.08); border-color: rgba(22,163,74,.27); }
.signal-banner.neutral { background: var(--bg-surface); }
.signal-label { font-size: 10px; color: var(--text-3); font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em; }
.signal-val { font-size: 14px; font-weight: 700; }
.signal-banner.bullish .signal-val { color: var(--up); }
.signal-banner.bearish .signal-val { color: var(--down); }
.signal-meta { font-size: 12px; color: var(--text-2); flex: 1; }
.signal-chips { display: flex; gap: 6px; margin-left: auto; }
.ind-chip { font-size: 11px; font-weight: 600; padding: 2px 9px; border-radius: 10px; white-space: nowrap; }
.ind-chip.neutral-chip { background: var(--bg-elevated); color: var(--text-2); }
.ind-chip.overbought   { background: #ef444418; color: var(--danger); }
.ind-chip.oversold     { background: #16a34a18; color: var(--success); }
.ind-chip.golden  { background: #f59e0b22; color: var(--warning); }
.ind-chip.death   { background: #6b728022; color: #94a3b8; }
.ind-chip.macd-pos { background: #16a34a18; color: var(--success); }
.ind-chip.macd-neg { background: #ef444418; color: var(--danger); }

/* ── 机构荐股 ── */
.rep-sub { font-size: 11px; }
.rep-toprating { font-size: 12px; font-weight: 700; padding: 2px 10px; border-radius: 6px; }
.rep-toprating.buy  { color: var(--up, #f5394c); background: rgba(245,57,76,0.14); }
.rep-toprating.sell { color: var(--down, #20b26c); background: rgba(32,178,108,0.14); }
.rep-toprating.hold { color: var(--text-2); background: var(--bg-base); }
.rating-chips { display: flex; flex-wrap: wrap; gap: 6px; margin: 10px 0; }
.rating-chip { font-size: 12px; color: var(--text-2); background: var(--bg-base); border: 1px solid var(--border); border-radius: 12px; padding: 2px 10px; }
.rating-chip.buy  { color: var(--up, #f5394c); border-color: rgba(245,57,76,0.4); }
.rating-chip.sell { color: var(--down, #20b26c); border-color: rgba(32,178,108,0.4); }
.rating-chip b { margin-left: 2px; }

.rep-targets { display: flex; flex-wrap: wrap; gap: 10px; margin: 10px 0; }
.rt-item { background: var(--bg-elevated, var(--bg-base)); border-radius: var(--radius-sm); padding: 7px 12px; min-width: 76px; }
.rt-lbl { display: block; font-size: 10px; color: var(--text-3); margin-bottom: 3px; }
.rt-val { font-size: 15px; font-weight: 700; font-family: var(--font-mono); color: var(--text-1); }
.rt-avg { background: rgba(99,102,241,0.1); border: 1px solid rgba(99,102,241,0.25); }
.rt-up { font-size: 12px; font-weight: 600; margin-left: 6px; }
.rt-up.pos { color: var(--up, #f5394c); }
.rt-up.neg { color: var(--down, #20b26c); }

.consensus { display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0; }
.cons-item { display: flex; align-items: center; gap: 8px; background: var(--bg-base); border-radius: var(--radius-sm); padding: 5px 12px; font-size: 12px; }
.cons-item .ck { color: var(--text-3); }
.cons-item .cv { color: var(--text-1); font-weight: 600; }
.cons-item .ck2 { color: var(--text-2); }

.rep-list { display: flex; flex-direction: column; margin-top: 6px; }
.rep-row { display: flex; align-items: center; gap: 8px; padding: 7px 0; border-top: 1px solid var(--border); text-decoration: none; font-size: 12px; cursor: pointer; }
.rep-row:hover { background: var(--bg-hover); }
.rep-row.open .rep-title { color: var(--accent, #6366f1); }
.rep-caret { flex-shrink: 0; color: var(--text-3); font-size: 10px; width: 11px; }
.rep-body { padding: 4px 0 10px 19px; border-bottom: 1px dashed var(--border); }
.rep-body-loading { display: flex; align-items: center; gap: 8px; padding: 6px 0; font-size: 12px; }
.rep-body-empty { font-size: 12px; padding: 6px 0; }
.rep-text { white-space: pre-wrap; word-break: break-word; font-family: inherit; font-size: 12px; line-height: 1.7; color: var(--text-2); max-height: 400px; overflow-y: auto; margin: 0 0 8px; padding: 10px 12px; background: var(--bg-base); border-radius: var(--radius-sm); }
.rep-pdf-link { font-size: 12px; color: var(--accent, #6366f1); text-decoration: none; }
.rep-pdf-link:hover { text-decoration: underline; }
.rep-rating { flex-shrink: 0; font-size: 11px; font-weight: 700; padding: 1px 7px; border-radius: 5px; color: var(--text-2); background: var(--bg-base); min-width: 36px; text-align: center; }
.rep-rating.buy  { color: var(--up, #f5394c); background: rgba(245,57,76,0.12); }
.rep-rating.sell { color: var(--down, #20b26c); background: rgba(32,178,108,0.12); }
.rep-title { flex: 1; color: var(--text-1); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rep-org { color: var(--text-3); white-space: nowrap; }
.rep-tp { color: var(--accent, #6366f1); white-space: nowrap; }
.rep-date { color: var(--text-3); white-space: nowrap; font-size: 11px; }

/* ── Section blocks ── */
.section-block { padding: 16px 18px; }
.sec-title { font-size: 13px; font-weight: 700; color: var(--text-1); margin-bottom: 12px; }
.sec-title-row { display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; }
.sec-title-row .sec-title { margin-bottom: 0; }
.sec-loading { display: flex; align-items: center; gap: 8px; padding: 12px 0; color: var(--text-3); font-size: 13px; }
.loading-ai  { padding: 20px 0; }
.sec-empty   { font-size: 12px; color: var(--text-3); padding: 12px 0; }
.sub-title { font-size: 11px; font-weight: 700; color: var(--text-3); text-transform: uppercase; letter-spacing: 0.04em; margin: 14px 0 8px; }

/* ── Fundamentals ── */
.fund-metrics { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 4px; }
.fund-card { background: var(--bg-elevated); border-radius: var(--radius-sm); padding: 10px 14px; min-width: 90px; text-align: center; }
.fund-val  { font-size: 18px; font-weight: 700; font-family: var(--font-mono); color: var(--text-1); }
.fund-lbl  { font-size: 10px; color: var(--text-3); margin-top: 3px; }
.fund-hint { font-size: 10px; color: var(--text-2); margin-top: 2px; }

/* ── Tables ── */
.data-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.data-table th { color: var(--text-3); font-weight: 600; text-align: left; padding: 5px 8px; border-bottom: 1px solid var(--border); font-size: 10px; text-transform: uppercase; letter-spacing: 0.03em; }
.data-table td { padding: 7px 8px; border-bottom: 1px solid var(--border); color: var(--text-1); }
.data-table tr:last-child td { border-bottom: none; }
.td-ts { font-size: 11px; color: var(--text-3); font-family: var(--font-mono); white-space: nowrap; }
.type-chip { font-size: 10px; color: var(--accent); background: var(--accent-dim); padding: 1px 5px; border-radius: 6px; }
.fw-600 { font-weight: 600; }
.mono   { font-family: var(--font-mono); }

/* ── Sentiment bar ── */
.sentiment-bar {
  display: flex; align-items: center; gap: 10px;
  margin-bottom: 12px; padding: 10px 14px;
  background: var(--bg-elevated); border-radius: var(--radius-sm);
}
.sb-item  { display: flex; flex-direction: column; align-items: center; gap: 2px; min-width: 36px; }
.sb-count { font-size: 18px; font-weight: 700; font-family: var(--font-mono); }
.sb-lbl   { font-size: 10px; color: var(--text-3); }
.sb-pos .sb-count { color: var(--danger); }
.sb-neu .sb-count { color: var(--text-3); }
.sb-neg .sb-count { color: var(--success); }
.sb-track { flex: 1; height: 8px; border-radius: 4px; overflow: hidden; display: flex; gap: 2px; background: var(--bg-card); }
.sb-seg   { height: 100%; border-radius: 4px; transition: flex 0.3s; min-width: 4px; }
.seg-pos  { background: var(--danger); }
.seg-neu  { background: var(--text-3); }
.seg-neg  { background: var(--success); }
.sb-total { font-size: 11px; color: var(--text-3); white-space: nowrap; }

/* ── News AI ── */
.news-ai-box {
  border: 1px solid var(--border); border-radius: var(--radius-sm);
  margin-bottom: 12px; overflow: hidden;
}
.news-ai-hd {
  display: flex; align-items: center; justify-content: space-between;
  padding: 8px 12px; background: var(--bg-elevated);
  border-bottom: 1px solid var(--border);
}
.news-ai-label { font-size: 11px; font-weight: 700; color: var(--text-2); text-transform: uppercase; letter-spacing: 0.04em; }
.news-ai-loading { display: flex; align-items: center; gap: 6px; font-size: 11px; color: var(--text-3); }
.news-ai-body {
  padding: 10px 14px; font-size: 12px; line-height: 1.8;
  color: var(--text-1); white-space: pre-wrap;
}
.news-ai-body :deep(strong) { font-weight: 700; color: var(--accent); }
.news-ai-body :deep(h4) { font-size: 12px; font-weight: 700; margin: 8px 0 3px; color: var(--text-1); }
.news-ai-placeholder { padding: 12px 14px; font-size: 12px; color: var(--text-3); font-style: italic; }

/* ── News list ── */
.news-item { padding: 9px 0; border-bottom: 1px solid var(--border); cursor: pointer; transition: background 0.1s; }
.news-item:last-of-type { border-bottom: none; }
.news-item:hover { background: var(--bg-hover); margin: 0 -4px; padding-left: 4px; padding-right: 4px; border-radius: 4px; }
.ni-row   { display: flex; align-items: flex-start; gap: 8px; }
.ni-title { flex: 1; font-size: 12px; color: var(--text-1); line-height: 1.45; }
.ni-time  { font-size: 11px; color: var(--text-3); flex-shrink: 0; white-space: nowrap; }
.ni-link  { padding-left: 15px; margin-top: 4px; }
.sdot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; margin-top: 5px; }
.sdot.positive { background: var(--danger); }
.sdot.negative { background: var(--success); }
.sdot.neutral  { background: var(--text-3); }

/* ── AI section ── */
.verdict-row { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 12px; }
.verdict-chip {
  display: flex; flex-direction: column; align-items: center; gap: 2px;
  padding: 8px 16px; border-radius: var(--radius-md);
  border: 1px solid var(--border); min-width: 72px;
}
/* A股语义：利好/看涨=红、利空/看跌=绿 */
.vd-pos { background: rgba(220,38,38,.08); border-color: rgba(220,38,38,.27); }
.vd-neg { background: rgba(22,163,74,.08); border-color: rgba(22,163,74,.27); }
.vd-neu { background: var(--bg-elevated); }
.vd-dim { font-size: 10px; color: var(--text-3); text-transform: uppercase; letter-spacing: 0.04em; }
.vd-val { font-size: 14px; font-weight: 700; }
.vd-pos .vd-val { color: var(--up); }
.vd-neg .vd-val { color: var(--down); }
.vd-neu .vd-val { color: var(--text-2); }

.ai-result-body { display: flex; flex-direction: column; gap: 10px; }
.ai-meta-row { display: flex; align-items: center; gap: 10px; }
.ai-body { font-size: 13px; line-height: 1.8; color: var(--text-1); white-space: pre-wrap; }
.ai-body :deep(strong) { font-weight: 700; color: var(--accent); }
.ai-body :deep(h4) { font-size: 13px; font-weight: 700; margin: 10px 0 4px; }

.loading-card { display: flex; align-items: center; gap: 10px; padding: 24px; }
.btn-sm { padding: 5px 14px; font-size: 12px; }
.btn-xs { padding: 3px 10px; font-size: 11px; }
.tiny   { font-size: 11px; }
.pos { color: var(--success); }
.neg { color: var(--danger); }

/* ── 移动端适配 ─────────────────────────────────────────── */
@media (max-width: 768px) {
  /* 概览卡：左右两栏改纵向堆叠，左侧不再强制最小宽度 */
  .ov-card { flex-direction: column; gap: 14px; padding: 14px; }
  .ov-left { min-width: 0; }
  .ov-right { width: 100%; }

  /* 区块内边距收紧 */
  .section-block { padding: 12px; }

  /* 信号条 chips 靠右换行 */
  .signal-chips { margin-left: 0; width: 100%; }
}

/* 主力行为 */
.mf-block { display:flex; flex-direction:column; gap:8px; padding:10px 18px; border-radius: var(--radius-md); border:1px solid var(--border); background: var(--bg-surface); }
.mf-title { font-size:10px; color: var(--text-3); font-weight:700; text-transform:uppercase; letter-spacing:.05em; }
.mf-row { display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
.mf-tag { font-size:11px; font-weight:700; padding:2px 8px; border-radius:4px; }
.mf-tag-discharge { background:#ef444418; color: var(--danger); }
.mf-tag-support   { background:#16a34a18; color: var(--success); }
.mf-level { font-size:11px; font-weight:700; padding:2px 8px; border-radius:10px; }
.mf-level.lvl-discharge-high { background:#ef4444; color:#fff; }
.mf-level.lvl-discharge-mid  { background:#f59e0b22; color:var(--warning); }
.mf-level.lvl-discharge-low  { background: var(--bg-elevated); color: var(--text-3); }
.mf-level.lvl-support-high { background:var(--success); color:#fff; }
.mf-level.lvl-support-mid  { background:#3b82f622; color:var(--accent); }
.mf-level.lvl-support-low  { background: var(--bg-elevated); color: var(--text-3); }
.mf-msg { font-size:12px; color: var(--text-2); flex:1; }
.mf-reasons { width:100%; display:flex; flex-direction:column; gap:2px; padding-left:4px; }
.mf-reason { font-size:11px; color: var(--text-3); }


.mf-tag-accumulation { background:#f59e0b18; color:var(--warning); }
.mf-tag-control      { background:#8b5cf618; color:#7c3aed; }
.mf-level.lvl-accumulation-high { background:#f59e0b; color:#fff; }
.mf-level.lvl-accumulation-mid  { background:#fbbf2422; color:var(--warning); }
.mf-level.lvl-accumulation-low  { background: var(--bg-elevated); color: var(--text-3); }
.mf-level.lvl-control-high { background:#8b5cf6; color:#fff; }
.mf-level.lvl-control-mid  { background:#6366f122; color:#4f46e5; }
.mf-level.lvl-control-low  { background: var(--bg-elevated); color: var(--text-3); }


.mf-intent { display:flex; align-items:center; gap:10px; padding:8px 12px; border-radius:6px; flex-wrap:wrap; }
.mf-intent-label { font-size:13px; font-weight:700; }
.mf-intent-score { font-size:11px; font-weight:600; padding:2px 8px; border-radius:10px; background: rgba(255,255,255,.08); }
.mf-intent-msg { font-size:12px; color: var(--text-2); flex:1; }
.mf-intent.intent-strong-pos { background: rgba(22,163,74,.12); }
.mf-intent.intent-strong-pos .mf-intent-label { color: var(--success); }
.mf-intent.intent-pos { background: rgba(22,163,74,.07); }
.mf-intent.intent-pos .mf-intent-label { color: var(--success); }
.mf-intent.intent-strong-neg { background: rgba(220,38,38,.12); }
.mf-intent.intent-strong-neg .mf-intent-label { color: var(--danger); }
.mf-intent.intent-neg { background: rgba(220,38,38,.07); }
.mf-intent.intent-neg .mf-intent-label { color: var(--danger); }
.mf-intent.intent-neutral { background: var(--bg-elevated); }
.mf-intent.intent-neutral .mf-intent-label { color: var(--text-2); }

/* ── 资金流向(四维)── */
.cf4-block { display:flex; flex-direction:column; gap:10px; padding:12px 18px; border-radius: var(--radius-md); border:1px solid var(--border); background: var(--bg-surface); }
.cf4-loading { flex-direction:row; align-items:center; gap:8px; color: var(--text-3); font-size:12px; }
.cf4-loading .cf4-title { margin-right:4px; }
.cf4-head { display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
.cf4-title { font-size:10px; color: var(--text-3); font-weight:700; text-transform:uppercase; letter-spacing:.05em; }
.cf4-live { font-size:10px; color: var(--danger); background:#ef444418; padding:1px 7px; border-radius:8px; font-weight:600; }
.cf4-sum { font-size:11px; color: var(--text-2); flex:1; min-width:120px; }
.cf4-warn { font-size:10px; color:var(--warning); background:#f59e0b22; padding:1px 7px; border-radius:8px; }
.cf4-grid { display:grid; grid-template-columns:repeat(4,1fr); gap:8px; }
.cf4-card { background: var(--bg-elevated); border-radius: var(--radius-sm); padding:8px 6px; text-align:center; border-top:2px solid transparent; }
.cf4-card.cf4-in { border-top-color: var(--up, #f5394c); }
.cf4-card.cf4-out { border-top-color: var(--down, #20b26c); }
.cf4-val { display:block; font-size:15px; font-weight:700; font-family: var(--font-mono); }
.cf4-card.cf4-in .cf4-val { color: var(--up, #f5394c); }
.cf4-card.cf4-out .cf4-val { color: var(--down, #20b26c); }
.cf4-lbl { display:block; font-size:10px; color: var(--text-3); margin-top:2px; }
.cf4-bar { display:flex; height:10px; border-radius:5px; overflow:hidden; gap:1px; background: var(--bg-card); }
.cf4-seg { height:100%; min-width:2px; transition:flex .3s; }
.cf4-seg-in { background: var(--up, #f5394c); }
.cf4-seg-out { background: var(--down, #20b26c); }
.cf4-net-row { display:flex; gap:18px; flex-wrap:wrap; font-size:12px; color: var(--text-2); }
.cf4-net b { font-family: var(--font-mono); margin-left:4px; }
.cf4-net-lbl { color: var(--text-3); font-size:11px; }
.cf4-pos { color: var(--up, #f5394c); }
.cf4-neg { color: var(--down, #20b26c); }
.cf4-zero { color: var(--text-3); }
.cf4-spark { display:flex; align-items:center; gap:10px; }
.cf4-spark-lbl { font-size:10px; white-space:nowrap; }
.cf4-spark-bars { flex:1; display:flex; align-items:flex-end; gap:1px; height:36px; }
.cf4-bar-col { flex:1; min-width:1px; border-radius:1px 1px 0 0; }
.cf4-bar-col.up { background: var(--up, #f5394c); }
.cf4-bar-col.down { background: var(--down, #20b26c); }
.cf4-empty { font-size:12px; padding:6px 0; }
@media (max-width:768px) {
  .cf4-grid { grid-template-columns:repeat(2,1fr); }
  .cf4-block { padding:12px; }
}
</style>
