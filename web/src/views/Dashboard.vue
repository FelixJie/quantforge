<template>
  <div class="dashboard">
    <div class="tab-pane">
    <!-- ── 大盘指数 ─────────────────────────────────────────── -->
    <div v-if="indices.length" class="index-section">
      <div class="index-group">
        <span class="index-group-label">国内</span>
        <div class="index-strip">
          <div v-for="idx in domesticIndices" :key="idx.code" class="idx-card">
            <div class="idx-name">{{ idx.name }}</div>
            <div class="idx-price mono" :class="chgClass(idx.change_pct)">{{ idx.price != null ? idx.price.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : '-' }}</div>
            <div class="idx-chg" :class="chgClass(idx.change_pct)">
              <span>{{ idx.change != null ? (idx.change >= 0 ? '+' : '') + idx.change.toFixed(2) : '-' }}</span>
              <span>{{ fmtPct(idx.change_pct) }}</span>
            </div>
          </div>
        </div>
      </div>
      <div class="index-group" v-if="globalIndices.length">
        <span class="index-group-label">全球</span>
        <div class="index-strip">
          <div v-for="idx in globalIndices" :key="idx.code" class="idx-card">
            <div class="idx-name">{{ idx.name }}</div>
            <div class="idx-price mono" :class="chgClass(idx.change_pct)">{{ idx.price != null ? idx.price.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : '-' }}</div>
            <div class="idx-chg" :class="chgClass(idx.change_pct)">
              <span>{{ idx.change != null ? (idx.change >= 0 ? '+' : '') + idx.change.toFixed(2) : '-' }}</span>
              <span>{{ fmtPct(idx.change_pct) }}</span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Stat cards row -->
    <!-- market volume-price risk (two-market amount ratio + SH change_pct) -->
    <div class="mk-vol-risk" v-if="mkVolRisk" :class="'mvr-' + mkVolRisk.level">
      <div class="mvr-top">
        <div class="mvr-left">
          <span class="mvr-level">{{ mvrLevelLabel[mkVolRisk.level] || '观望' }}</span>
          <span class="mvr-label">{{ mkVolRisk.label }}</span>
        </div>
        <div class="mvr-desc" v-if="mkVolRisk.desc">{{ mkVolRisk.desc }}</div>
        <div class="mvr-metrics">
          <span class="mvr-metric" v-if="mkVolRisk.ratio != null">量比 <b :class="chgClass(mkVolRisk.ratio - 1)">{{ mkVolRisk.ratio.toFixed(2) }}</b></span>
          <span class="mvr-metric" v-if="mkVolRisk.today_amount_yi != null">全市场成交额 <b>{{ fmtYi(mkVolRisk.today_amount_yi) }}</b></span>
          <span class="mvr-metric" v-if="mkVolRisk.expected_yi != null">今日预期 <b>{{ fmtYi(mkVolRisk.expected_yi) }}</b></span>
          <span class="mvr-metric" v-if="mkVolRisk.vs_prev_pct != null">较昨日 <b :class="chgClass(mkVolRisk.vs_prev_pct)">{{ fmtSignedPct(mkVolRisk.vs_prev_pct) }}</b></span>
          <span class="mvr-metric" v-if="mkVolRisk.index_change_pct != null">上证 <b :class="chgClass(mkVolRisk.index_change_pct)">{{ fmtPct(mkVolRisk.index_change_pct) }}</b></span>
        </div>
      </div>
      <!-- 全市场量能日频曲线: 柱=成交额, 线=量比(相对前5日均量); 今日柱=最新聚合点 -->
      <div class="mvr-chart" v-if="volSeries.length > 2">
        <div class="mvr-chart-head">
          <span class="mvr-cap"><i class="mvr-dot bar"></i>成交额<i class="mvr-dot line"></i>量比<span v-if="volTodayTs"> · 今日 {{ volTodayTs }} 聚合</span></span>
          <div class="mvr-actions">
            <div class="mvr-range">
              <button v-for="r in volRanges" :key="r.d" :class="{ on: volRange === r.d }" @click="setVolRange(r.d)">{{ r.label }}</button>
            </div>
            <button class="mvr-refresh" :class="{ spinning: volRefreshing }" :disabled="volRefreshing" @click="refreshVolAgg" title="重新聚合量能数据">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-2.64-6.36"/><polyline points="21 3 21 9 15 9"/></svg>
            </button>
          </div>
        </div>
        <v-chart class="mvr-vchart" :option="volChartOption" autoresize />
      </div>
    </div>

    <!-- ── 短线情绪周期(连板聚焦): 今日阶段 + 三日推演 + 关键计数 ── -->
    <div v-if="spLast" class="sent-strip" :style="{ borderLeftColor: phaseColor(spPhase) }">
      <div class="sp-main">
        <span class="sp-title">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>
          短线情绪
        </span>
        <span class="sp-phase" :class="phaseClass(spPhase)" :title="spPhaseTip">{{ spPhase || '—' }}</span>
        <span v-if="sentiment?.forecast" class="sp-chain">
          <span class="sp-arrow">→</span>
          <template v-for="(p, i) in sentiment.forecast.phases" :key="'fc' + i">
            <span class="sp-fdate">{{ sentiment.forecast.dates[i] }}</span>
            <span class="sp-phase sm" :class="phaseClass(p)">{{ p }}</span>
          </template>
        </span>
        <span v-else class="sp-hist">推演历史积累中（≥8 个交易日后可用）</span>
      </div>
      <div class="sp-metrics">
        <span class="sp-metric">涨停 <b class="pos">{{ spLast.zt ?? '—' }}</b><i v-if="spZtDelta != null" :class="spZtDelta >= 0 ? 'pos' : 'neg'">{{ spZtDelta >= 0 ? '+' : '' }}{{ spZtDelta }}</i></span>
        <span class="sp-metric">炸板 <b>{{ spLast.zb ?? '—' }}</b></span>
        <span class="sp-metric">封板率 <b>{{ spLast.seal != null ? spLast.seal + '%' : '—' }}</b></span>
        <span class="sp-metric">最高板 <b>{{ spLast.top ?? '—' }}</b></span>
        <span class="sp-metric">连板 <b>{{ spLast.lb ?? '—' }}</b></span>
        <span class="sp-metric">首板晋级 <b>{{ spPromo != null ? spPromo + '%' : '—' }}</b></span>
      </div>
      <span v-if="spBars.length" class="sp-spark" :title="spBars.map(b => b.label).join('　')">
        <svg viewBox="0 0 135 34" preserveAspectRatio="none">
          <rect v-for="(b, i) in spBars" :key="i" :x="i * 9 + 1" :y="32 - b.h" width="6" :height="b.h" rx="1.5"
                :fill="i === spBars.length - 1 ? '#dc2626' : 'rgba(220,38,38,0.35)'" />
        </svg>
      </span>
      <router-link to="/lianban" class="panel-link" target="_blank" rel="noopener">连板聚焦 →</router-link>
    </div>

    <div class="stats-row">
      <!-- AI 今日精选 -->
      <div class="metric-card">
        <div class="metric-label">AI 今日精选</div>
        <div class="metric-value" :style="picks.length ? { color: 'var(--accent)' } : {}">{{ picks.length || '-' }}</div>
        <div class="metric-sub">{{ picksData?.candidate_count ? `从 ${picksData.candidate_count} 只候选` : '今日推荐' }}</div>
      </div>

      <!-- 策略命中率 + 平均收益（合并一框，可选周期）-->
      <div class="metric-card combo">
        <div class="combo-head">
          <span class="metric-label">{{ periodLabel }}策略命中率</span>
          <div class="seg-toggle mini">
            <button v-for="p in periodOpts" :key="p.days"
                    :class="['seg-btn', { active: statPeriod === p.days }]"
                    @click="setStatPeriod(p.days)">{{ p.short }}</button>
          </div>
        </div>
        <div class="wr-rows">
          <div class="wr-row" v-for="r in strategyWRs" :key="r.label">
            <span class="wr-name">{{ r.label }}</span>
            <span class="wr-rate" :style="r.win_rate != null ? { color: accColor(r.win_rate) } : {}">
              {{ r.win_rate != null ? r.win_rate + '%' : '-' }}<small v-if="r.evaluated"> · {{ r.evaluated }}只</small>
            </span>
            <span class="wr-chg" :style="r.avg_change != null ? { color: r.avg_change >= 0 ? 'var(--profit)' : 'var(--loss)' } : {}">{{ fmtPct(r.avg_change) }}</span>
          </div>
        </div>
      </div>

      <!-- 自选股数 + 今日均涨（合并一框）-->
      <div class="metric-card combo">
        <div class="combo-head"><span class="metric-label">自选股</span></div>
        <div class="combo-body">
          <div class="combo-item">
            <div class="metric-value">{{ watchItems.length || '-' }}</div>
            <div class="metric-sub">{{ watchItems.length ? `上涨 ${wlUp} 只` : '未添加自选' }}</div>
          </div>
          <div class="combo-item">
            <div class="metric-value" :style="wlAvg != null ? { color: wlAvg >= 0 ? 'var(--profit)' : 'var(--loss)' } : {}">{{ wlAvg != null ? fmtPct(wlAvg) : '-' }}</div>
            <div class="metric-sub">今日均涨</div>
          </div>
        </div>
      </div>
    </div>

    <!-- ── 投资日历 ───────────────────────────────────────── -->
    <div class="panel invest-timeline-panel">
      <div class="panel-header">
        <span class="panel-title">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>
          投资日历
        </span>
        <span class="panel-sub" v-if="macroUpdated">数据更新 {{ macroUpdated.slice(11,16) }}</span>
      </div>

      <!-- ① 月度投资提醒(LLM 综合当月财联社素材动态生成, 按月缓存) -->
      <div class="month-alert-card" v-if="monthAlert">
        <div class="ma-head">
          <span class="ma-title">📌 {{ monthAlert.month }}月投资提醒</span>
        </div>
        <div class="ma-themes" v-if="monthAlert.themes?.length">
          <span class="ma-label">关注主题</span>
          <span class="ma-chip" v-for="t in monthAlert.themes" :key="t">{{ t }}</span>
        </div>
        <div class="ma-line" v-if="monthAlert.logic"><span class="ma-label">逻辑</span>{{ monthAlert.logic }}</div>
        <div class="ma-line" v-if="monthAlert.tactic"><span class="ma-label">策略</span>{{ monthAlert.tactic }}</div>
        <div class="ma-line ma-risk" v-if="monthAlert.risks"><span class="ma-label">风险</span>{{ monthAlert.risks }}</div>
      </div>

    </div>

    <!-- ── 自选走势 ─────────────────────────────────────────── -->
    <div class="panel wl-trend-panel">
      <div class="panel-header">
        <span class="panel-title">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z"/></svg>
          自选走势
        </span>
        <div class="panel-actions">
          <div class="seg-toggle mini wl-sort">
            <button :class="['seg-btn', { active: wlSort === 'default' }]" @click="setWlSort('default')">默认</button>
            <button :class="['seg-btn', { active: wlSort === 'change' }]" @click="setWlSort('change')">涨幅</button>
          </div>
          <div class="view-toggle">
            <button :class="['vt-btn', { active: wlView === 'card' }]" @click="setWlView('card')" title="卡片视图">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>
            </button>
            <button :class="['vt-btn', { active: wlView === 'list' }]" @click="setWlView('list')" title="列表视图">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/></svg>
            </button>
          </div>
          <router-link to="/watchlist" class="panel-link" target="_blank" rel="noopener">自选股 →</router-link>
        </div>
      </div>
      <div v-if="wlDisplayList.length && wlView === 'card'" class="wl-trend-grid">
        <router-link v-for="w in wlDisplayList" :key="w.code" :to="'/stock/' + w.code" class="wlt-card" target="_blank" rel="noopener">
          <div class="wlt-head">
            <div class="wlt-id">
              <span class="wlt-name">{{ w.name }}</span>
              <span class="wlt-code mono">{{ w.code }}</span>
            </div>
            <span class="wlt-chg" :class="chgClass(w.change_pct)">{{ fmtPct(w.change_pct) }}</span>
          </div>
          <div class="wlt-spark">
            <StockMiniChart v-if="w.chart.length" :data="w.chart" :width="220" :height="44" :color="w.color" :pre-close="w.pre" />
            <span v-else class="wlt-empty">—</span>
          </div>
        </router-link>
      </div>
      <div v-else-if="wlDisplayList.length" class="wl-trend-list">
        <router-link v-for="w in wlDisplayList" :key="w.code" :to="'/stock/' + w.code" class="wltl-row" target="_blank" rel="noopener">
          <div class="wltl-id">
            <span class="wltl-name">{{ w.name }}</span>
            <span class="wltl-code mono">{{ w.code }}</span>
          </div>
          <div class="wltl-spark">
            <StockMiniChart v-if="w.chart.length" :data="w.chart" :width="120" :height="28" :color="w.color" :pre-close="w.pre" />
          </div>
          <span class="wltl-price mono">{{ w.price != null ? w.price.toFixed(2) : '-' }}</span>
          <span class="wltl-chg" :class="chgClass(w.change_pct)">{{ fmtPct(w.change_pct) }}</span>
        </router-link>
      </div>
      <div v-else class="empty-state small">
        <p>自选股为空</p>
        <p class="empty-hint">在自选股管理中添加关注标的</p>
      </div>
    </div>

    <!-- ── 榜单条数 + 板块类型（同一行，紧凑）──────────────────── -->

    <div class="rank-toolbar">
      <div class="tb-group">
        <span class="rank-toolbar-label">榜单显示</span>
        <div class="seg-toggle">
          <button v-for="n in topOpts" :key="n" :class="['seg-btn', { active: rankTop === n }]" @click="setRankTop(n)">前 {{ n }}</button>
        </div>
      </div>
      <div class="tb-group">
        <span class="rank-toolbar-label">板块类型</span>
        <div class="seg-toggle">
          <button :class="['seg-btn', { active: boardKind === 'concept' }]" @click="switchBoardKind('concept')">概念</button>
          <button :class="['seg-btn', { active: boardKind === 'industry' }]" @click="switchBoardKind('industry')">行业</button>
        </div>
      </div>
    </div>

    <!-- ── 涨幅 / 涨速 榜单（个股 + 板块，四格一行）────────────── -->
    <div class="board-grid">
      <!-- 个股涨幅 -->
      <div class="panel">
        <div class="panel-header">
          <span class="panel-title">个股涨幅</span>
          <span class="panel-meta">实时</span>
        </div>
        <div v-if="loadingGainers" class="list-skeleton">
          <div class="skeleton-row" v-for="i in 6" :key="i"><span class="skeleton w-sm"></span><span class="skeleton"></span><span class="skeleton w-md"></span></div>
        </div>
        <div v-else-if="gainers.length" class="rank-list">
          <router-link v-for="(s, i) in gainers" :key="s.code" :to="'/stock/' + s.code" class="rank-row" target="_blank" rel="noopener">
            <span class="rank-no" :class="'top' + (i < 3 ? i + 1 : 0)">{{ i + 1 }}</span>
            <div class="rank-id"><span class="rank-name">{{ s.name }}</span><span class="rank-code mono">{{ s.code }}</span></div>
            <span class="rank-price mono">{{ s.price != null ? s.price.toFixed(2) : '-' }}</span>
            <span class="rank-val pos">{{ fmtPct(s.change_pct) }}</span>
          </router-link>
        </div>
        <div v-else class="empty-state small"><p>暂无数据</p></div>
      </div>

      <!-- 个股 1 分钟涨速 -->
      <div class="panel">
        <div class="panel-header">
          <span class="panel-title">个股 1 分钟涨速</span>
          <span class="panel-meta">{{ hasStockSpeed ? '实时涨速' : '暂按涨幅' }}</span>
        </div>
        <div v-if="loadingSpeedStocks" class="list-skeleton">
          <div class="skeleton-row" v-for="i in 6" :key="i"><span class="skeleton w-sm"></span><span class="skeleton"></span><span class="skeleton w-md"></span></div>
        </div>
        <div v-else-if="speedStocks.length" class="rank-list">
          <router-link v-for="(s, i) in speedStocks" :key="s.code" :to="'/stock/' + s.code" class="rank-row" target="_blank" rel="noopener">
            <span class="rank-no" :class="'top' + (i < 3 ? i + 1 : 0)">{{ i + 1 }}</span>
            <div class="rank-id"><span class="rank-name">{{ s.name }}</span><span class="rank-code mono">{{ s.code }}</span></div>
            <span class="rank-price" :class="chgClass(s.change_pct)">{{ fmtPct(s.change_pct) }}</span>
            <span class="rank-val" :class="chgClass(s.speed)">{{ s.speed != null ? fmtPct(s.speed) : '—' }}</span>
          </router-link>
        </div>
        <div v-else class="empty-state small"><p>暂无数据</p></div>
      </div>

      <!-- 板块涨幅榜（概念/行业） -->
      <div class="panel">
        <div class="panel-header">
          <span class="panel-title">{{ boardKind === 'concept' ? '概念' : '行业' }}涨幅榜</span>
          <span class="panel-meta">实时</span>
        </div>
        <div v-if="loadingBoardGainers" class="list-skeleton">
          <div class="skeleton-row" v-for="i in 6" :key="i"><span class="skeleton w-sm"></span><span class="skeleton"></span><span class="skeleton w-md"></span></div>
        </div>
        <div v-else-if="boardGainers.length" class="rank-list">
          <router-link
            v-for="(s, i) in boardGainers" :key="s.code || s.name"
            :to="{ path: '/market-hub', query: { sector: boardKind } }"
            class="rank-row" target="_blank" rel="noopener"
          >
            <span class="rank-no" :class="'top' + (i < 3 ? i + 1 : 0)">{{ i + 1 }}</span>
            <div class="rank-id">
              <span class="rank-name">{{ s.name }}</span>
              <span class="rank-code" v-if="s.leader">领涨 {{ s.leader }}</span>
            </div>
            <span class="rank-val pos">{{ fmtPct(s.change_pct) }}</span>
          </router-link>
        </div>
        <div v-else class="empty-state small"><p>暂无数据</p></div>
      </div>

      <!-- 板块 1 分钟涨速（概念/行业） -->
      <div class="panel">
        <div class="panel-header">
          <span class="panel-title">{{ boardKind === 'concept' ? '概念' : '行业' }} 1 分钟涨速</span>
          <span class="panel-meta">{{ hasBoardSpeed ? '实时涨速' : '暂按涨幅' }}</span>
        </div>
        <div v-if="loadingBoardSpeed" class="list-skeleton">
          <div class="skeleton-row" v-for="i in 6" :key="i"><span class="skeleton w-sm"></span><span class="skeleton"></span><span class="skeleton w-md"></span></div>
        </div>
        <div v-else-if="boardSpeedItems.length" class="rank-list">
          <router-link
            v-for="(s, i) in boardSpeedItems" :key="s.code || s.name"
            :to="{ path: '/market-hub', query: { sector: boardKind } }"
            class="rank-row" target="_blank" rel="noopener"
          >
            <span class="rank-no" :class="'top' + (i < 3 ? i + 1 : 0)">{{ i + 1 }}</span>
            <div class="rank-id">
              <span class="rank-name">{{ s.name }}</span>
              <span class="rank-code" v-if="s.leader">领涨 {{ s.leader }}</span>
            </div>
            <span class="rank-price" :class="chgClass(s.change_pct)">{{ fmtPct(s.change_pct) }}</span>
            <span class="rank-val" :class="chgClass(s.speed)">{{ s.speed != null ? fmtPct(s.speed) : '—' }}</span>
          </router-link>
        </div>
        <div v-else class="empty-state small"><p>暂无数据</p></div>
      </div>
    </div>

    </div>

  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import axios from 'axios'
import StockMiniChart from '../components/StockMiniChart.vue'
import { useWatchlistStore } from '../stores/watchlist'
import VChart from '../charts'

const wlStore = useWatchlistStore()

// 大盘指数（上证/深成/创业板/沪深300 + 港美等），来自 watchlist store
const indices = computed(() => wlStore.indices)

const DOMESTIC_CODES = new Set(['000001','399001','399006','000688','899050','000300','000905','000852'])
const domesticIndices = computed(() => indices.value.filter(i => DOMESTIC_CODES.has(i.code)))
const globalIndices = computed(() => indices.value.filter(i => !DOMESTIC_CODES.has(i.code)))

// 自选走势：每只自选股 → {名称, 涨跌幅, 当日分时曲线, 昨收基准}
const wlChartList = computed(() => wlStore.watchlist.map(s => {
  const rt = wlStore.realtimeData[s.code] || {}
  return {
    code: s.code,
    name: s.name,
    price: rt.price ?? rt.last ?? null,
    change_pct: rt.change_pct ?? null,
    chart: wlStore.miniChartData[s.code] || [],
    pre: wlStore.miniChartPre[s.code] ?? rt.pre_close ?? null,
    // 迷你图：红=涨 绿=跌（A股色序，与组件内着色一致）
    color: rt.change_pct == null ? null : (rt.change_pct >= 0 ? 'red' : 'green'),
  }
}))

// localStorage 小工具（视图/周期/条数偏好持久化）
const LS = {
  get(k, d) { try { const v = localStorage.getItem(k); return v == null ? d : JSON.parse(v) } catch { return d } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)) } catch { /* ignore */ } },
}

const picksData    = ref(null)
const watchItems   = ref([])
const strategyWRs  = ref([])     // 3 策略各自命中率+平均收益（首页命中率卡，按周期选 horizon）
const loadingPicks = ref(true)
const loadingWatch = ref(true)

// 命中率/收益统计周期：0=实时(今日开盘价->现价) / 1=昨日(昨日开盘价->现价) / 3·7·30=持有N个交易日收盘卖出滚动统计。
// 全部走 /strategy-winrate(与荐股页同源口径)。
const statPeriod = ref(LS.get('home_stat_period', 1))
const periodOpts = [
  { days: 0, short: '实时', label: '实时' },
  { days: 1, short: '昨日', label: '昨日' },
  { days: 3, short: '3日', label: '持有3日' },
  { days: 7, short: '7日', label: '持有7日' },
  { days: 30, short: '30日', label: '持有30日' },
]
const periodLabel = computed(() => (periodOpts.find(p => p.days === statPeriod.value) || periodOpts[0]).label)

// 自选走势视图：card(卡片) / list(列表)，与自选股页两种形态一致
const wlView = ref(LS.get('home_wl_view', 'card'))
function setWlView(v) { wlView.value = v; LS.set('home_wl_view', v) }

// 自选走势排序：default(自选顺序) / change(按涨幅降序)
const wlSort = ref(LS.get('home_wl_sort', 'default'))
function setWlSort(v) { wlSort.value = v; LS.set('home_wl_sort', v) }
const wlDisplayList = computed(() => {
  if (wlSort.value !== 'change') return wlChartList.value
  return [...wlChartList.value].sort((a, b) => (b.change_pct ?? -Infinity) - (a.change_pct ?? -Infinity))
})

// 榜单保留条数（可选 10/15/20/30）
const topOpts = [10, 15, 20, 30]
const rankTop = ref(LS.get('home_rank_top', 15))

// 榜单看板
const gainers        = ref([])
const speedStocks    = ref([])
const boardKind          = ref(LS.get('home_board_kind', 'industry'))  // concept | industry
const boardGainers       = ref([])
const boardSpeedItems    = ref([])
const loadingBoardGainers = ref(true)
const loadingBoardSpeed   = ref(true)
const loadingGainers          = ref(true)
const loadingSpeedStocks      = ref(true)
const mkVolRisk          = ref(null)
const mvrLevelLabel      = { high: '高风险', mid: '中风险', low: '低风险', watch: '观望' }

// ── 全市场量能历史曲线(量价风险卡, 预聚合) ──
// 后端调度器提前聚合落库: 盘中每半小时+手动刷新记今日点, 16:00 盘后写每日趋势正式快照。
// 本页只读库秒回; 刷新按钮触发重新聚合后轮询观察变化。
const volHist     = ref([])      // 已完成交易日序列(每日16:00快照, 升序)
const volToday    = ref(null)    // 今日最新聚合点 {date, amount_yi, ratio, ..., ts}
const volMeta     = ref(null)    // 聚合状态 {last_run, reason, ...}
const volRange    = ref(LS.get('home_vol_range', 60))
const volRanges   = [{ d: 22, label: '1月' }, { d: 60, label: '3月' }, { d: 120, label: '半年' }]
const volRefreshing = ref(false)
function setVolRange(d) { volRange.value = d; LS.set('home_vol_range', d) }

const volSeries = computed(() => {
  const base = (volHist.value || []).slice(-volRange.value + 1)
  const t = volToday.value
  const last = base.length ? base[base.length - 1] : null
  if (t?.amount_yi != null && (!last || last.date !== t.date)) {
    base.push({ ...t, is_today: true })
  }
  return base
})
const volTodayTs = computed(() => volToday.value?.ts ? String(volToday.value.ts).slice(11, 16) : '')

async function refreshVolAgg() {
  if (volRefreshing.value) return
  volRefreshing.value = true
  try {
    await axios.post('/api/home/market-volume-history/refresh').catch(() => {})
    const before = JSON.stringify([volHist.value.length, volToday.value?.ts, volMeta.value?.last_run])
    for (let i = 0; i < 10; i++) {          // 轮询等聚合完成(数据源 ~15s)
      await new Promise(r => setTimeout(r, 3000))
      try {
        const r = await axios.get('/api/home/market-volume-history')
        volHist.value = r.data?.items || []
        volToday.value = r.data?.today || null
        volMeta.value = r.data?.meta || null
      } catch {}
      if (JSON.stringify([volHist.value.length, volToday.value?.ts, volMeta.value?.last_run]) !== before) break
    }
  } finally { volRefreshing.value = false }
}

const volChartOption = computed(() => {
  const items = volSeries.value
  if (items.length < 3) return null
  const dates = items.map(x => x.date.slice(5))
  const todayIdx = items.findIndex(x => x.is_today)
  const amt = items.map((x, i) => i === todayIdx && x.amount_yi != null
    ? { value: x.amount_yi, itemStyle: { color: '#8fb3f2' } }   // 今日盘中柱淡色区分
    : x.amount_yi)
  const ratio = items.map(x => x.ratio)
  const _pct = v => v != null ? (v >= 0 ? '+' : '') + v + '%' : '-'
  return {
    grid: { left: 4, right: 4, top: 26, bottom: 0, containLabel: true },
    tooltip: {
      trigger: 'axis', axisPointer: { type: 'shadow' },
      backgroundColor: 'rgba(16,26,42,0.97)', borderColor: '#34465f',
      textStyle: { color: '#3a4356', fontSize: 11 },
      formatter(params) {
        const it = items[params[0]?.dataIndex]
        if (!it) return ''
        const todayLabel = it.is_today ? ` · 今日 ${it.ts ? String(it.ts).slice(11, 16) : ''} 聚合` : ''
        return [
          `<b>${it.date}${todayLabel}</b>`,
          `成交额 ${it.amount_yi != null ? Math.round(it.amount_yi).toLocaleString() + '亿' : '-'}`,
          `量比 ${it.ratio != null ? Number(it.ratio).toFixed(2) : '-'}`,
          `较昨日 ${_pct(it.vs_prev_pct)}`,
          `上证 ${it.sh_chg != null ? (it.sh_chg >= 0 ? '+' : '') + Number(it.sh_chg).toFixed(2) + '%' : '-'}`,
        ].join('<br/>')
      },
    },
    xAxis: {
      type: 'category', data: dates,
      axisLine: { lineStyle: { color: '#34465f' } }, axisTick: { show: false },
      axisLabel: { color: '#8a94a6', fontSize: 10, interval: Math.max(0, Math.round(dates.length / 8) - 1) },
    },
    yAxis: [
      { type: 'value', scale: true, name: '成交额(亿)',
        nameTextStyle: { color: '#8a94a6', fontSize: 10, align: 'left' },
        axisLabel: { color: '#8a94a6', fontSize: 10,
          formatter: v => v >= 10000 ? (v / 10000).toFixed(1) + '万' : Math.round(v) },
        splitLine: { lineStyle: { color: '#eef1f5' } } },
      { type: 'value', scale: true, name: '量比',
        nameTextStyle: { color: '#8a94a6', fontSize: 10, align: 'right' },
        axisLabel: { color: '#8a94a6', fontSize: 10, formatter: v => Number(v).toFixed(1) },
        splitLine: { show: false } },
    ],
    series: [
      { name: '成交额', type: 'bar', data: amt, yAxisIndex: 0, barMaxWidth: 9,
        itemStyle: { color: '#2563eb', borderRadius: [2, 2, 0, 0] } },
      { name: '量比', type: 'line', data: ratio, yAxisIndex: 1, smooth: true, symbol: 'none',
        lineStyle: { color: '#d97706', width: 1.5 }, itemStyle: { color: '#d97706' },
        markLine: { silent: true, symbol: 'none',
          lineStyle: { color: '#b7c0cf', type: 'dashed', width: 1 },
          label: { formatter: '量比1.0', color: '#8a94a6', fontSize: 10, position: 'insideEndTop' },
          data: [{ yAxis: 1 }] } },
    ],
  }
})

// ── 短线情绪周期(连板聚焦 /api/lianban/sentiment, 本地归档库, 一次性轻量拉取) ──
const sentiment = ref(null)

async function loadSentimentHome() {
  try {
    const r = await axios.get('/api/lianban/sentiment', { params: { days: 15 } })
    if (r.data?.count) sentiment.value = r.data
  } catch { /* 静默: 无归档数据时整条隐藏 */ }
}

function _lastNN(arr) {
  for (let i = (arr || []).length - 1; i >= 0; i--) if (arr[i] != null) return arr[i]
  return null
}

const spPhase = computed(() => sentiment.value?.forecast?.phase_now || '')
const spLast = computed(() => {
  const s = sentiment.value
  if (!s?.count) return null
  return { zt: _lastNN(s.zt), zb: _lastNN(s.zb), seal: _lastNN(s.seal), top: _lastNN(s.top), lb: _lastNN(s.lb) }
})
// 涨停家数较上一交易日的增减
const spZtDelta = computed(() => {
  const zt = sentiment.value?.zt || []
  for (let i = zt.length - 1; i >= 0; i--) {
    if (zt[i] != null) {
      for (let j = i - 1; j >= 0; j--) if (zt[j] != null) return zt[i] - zt[j]
      return null
    }
  }
  return null
})
const spPromo = computed(() => _lastNN(sentiment.value?.promo12 || []))
// 迷你柱状图: 近 15 个有值交易日的涨停家数
const spBars = computed(() => {
  const s = sentiment.value
  if (!s?.count) return []
  const pairs = s.dates.map((d, i) => ({ d, v: s.zt[i] })).filter(x => x.v != null).slice(-15)
  const max = Math.max(...pairs.map(x => x.v), 1)
  return pairs.map(x => ({ h: Math.max(3, Math.round(x.v / max * 28)), label: `${x.d.slice(5)} 涨停 ${x.v} 家` }))
})
// 情绪阶段配色(与连板聚焦页一致)
function phaseClass(p) {
  return { 高潮: 'p-hot', 发酵: 'p-ferment', 回暖: 'p-warm', 退潮: 'p-ebb', 冰点: 'p-ice', 分化: 'p-split' }[p] || 'p-flat'
}
function phaseColor(p) {
  return { 高潮: '#dc2626', 发酵: '#ea580c', 回暖: '#16a34a', 退潮: '#64748b', 冰点: '#2563eb', 分化: '#7c3aed' }[p] || 'var(--text-3)'
}
const spPhaseTip = '冰点: 高度≤2且涨停远低于均值 / 回暖·发酵: 向上 / 高潮: 高度≥4且封板健康 / 退潮: 高度+家数齐缩 / 分化: 家数升但高度没跟 —— 规则判定, 详见连板聚焦'

// 月度投资提醒(动态生成); 财联社未来时间线已从首页下线, 不再取用 timeline 字段
const macroUpdated      = ref(null)
const monthAlert        = ref(null)

const picks = computed(() => picksData.value?.picks || [])

// 涨速是否已采样出来（否则为按涨幅回退，盘中约 1 分钟后才有真实涨速）
const hasStockSpeed   = computed(() => speedStocks.value.some(s => s.speed != null))
const hasBoardSpeed   = computed(() => boardSpeedItems.value.some(s => s.speed != null))

// 自选汇总（合并卡用）
const wlUp = computed(() => watchItems.value.filter(w => (w.change_pct ?? 0) > 0).length)
const wlAvg = computed(() => {
  const chg = watchItems.value.filter(w => w.change_pct != null)
  return chg.length ? chg.reduce((s, w) => s + w.change_pct, 0) / chg.length : null
})

function accColor(v) {
  if (v == null) return 'var(--text-1)'
  if (v >= 60) return 'var(--profit)'
  if (v >= 40) return 'var(--accent)'
  return 'var(--loss)'
}
function chgClass(v) { return v == null ? '' : (v >= 0 ? 'pos' : 'neg') }
function fmtPct(v) { return v != null ? (v >= 0 ? '+' : '') + v.toFixed(2) + '%' : '-' }
// 成交额(元) -> 亿/万
function fmtAmount(v) {
  if (v == null) return '-'
  if (v >= 1e8) return (v / 1e8).toFixed(2) + '亿'
  if (v >= 1e4) return (v / 1e4).toFixed(1) + '万'
  return v.toFixed(0)
}
// 成交额(亿元) -> 千分位整数 + 亿
function fmtYi(v) {
  if (v == null) return '-'
  return Math.round(v).toLocaleString('zh-CN') + '亿'
}
// 较昨日 ±%
function fmtSignedPct(v) {
  if (v == null) return '-'
  return (v >= 0 ? '+' : '') + v.toFixed(1) + '%'
}

// A 股交易时段判断（周一~五 9:30–11:30 / 13:00–15:00）。
// 涨速榜只在交易时段才有意义，收盘/周末不空转轮询。
function isTradingHours() {
  const now = new Date()
  const day = now.getDay()
  if (day === 0 || day === 6) return false
  const hm = now.getHours() * 60 + now.getMinutes()
  return (hm >= 9 * 60 + 30 && hm <= 11 * 60 + 30) || (hm >= 13 * 60 && hm <= 15 * 60)
}
const tradingNow = ref(isTradingHours())

// 实时榜单：涨速依赖后端滚动采样，交易时段持续轮询才能让采样累积出 ~5 分钟前的基准。
let fetchingBoards = false
let boardTick = 0   // 轮询计数：指数每轮刷新；分时曲线每 ~30s(6 轮)重取一次
async function fetchBoards() {
  if (document.hidden) return  // 标签页在后台时不空转轮询
  if (fetchingBoards) return  // 上一轮未完成则跳过，避免轮询重叠堆积
  fetchingBoards = true
  try {
  await Promise.all([
    axios.get('/api/home/gainers', { params: { top: rankTop.value } }).then(r => { gainers.value = r.data?.items || [] }).catch(() => {}).finally(() => { loadingGainers.value = false }),
    axios.get('/api/home/speed/stocks', { params: { top: rankTop.value } }).then(r => { speedStocks.value = r.data?.items || [] }).catch(() => {}).finally(() => { loadingSpeedStocks.value = false }),
    fetchBoardGain(),
    fetchBoardSpeed(),
    // 指数行情随榜单一起轻量刷新；自选行情(含涨跌幅)同步刷新
    wlStore.fetchShIndex().catch(() => {}),
    wlStore.loadWatchlist().catch(() => {}),
  ])
  // 分时曲线较重(minute-batch)，每 ~30s 强制重取一次让曲线延伸
  if (++boardTick % 6 === 0) {
    wlStore.fetchAllMiniChartData(true).catch(() => {})
    axios.get('/api/home/market-volume-risk').then(r => { mkVolRisk.value = r.data }).catch(() => {})
  }
  } finally {
    fetchingBoards = false
  }
}

// 指标卡里的命中率/收益/自选随实时盘面一起拉一次（轻量、不轮询）。
async function loadStatsExtras() {
  await Promise.all([
    axios.get('/api/ai-picks/daily').then(r => { picksData.value = r.data }).catch(() => {}).finally(() => { loadingPicks.value = false }),
    axios.get('/api/watchlist/overview').then(r => { watchItems.value = r.data?.items || [] }).catch(() => {}).finally(() => { loadingWatch.value = false }),
    fetchRecentWR(),
    axios.get('/api/home/market-volume-risk').then(r => { mkVolRisk.value = r.data }).catch(() => {}),
    axios.get('/api/home/market-volume-history').then(r => {
      volHist.value = r.data?.items || []
      volToday.value = r.data?.today || null
      volMeta.value = r.data?.meta || null
    }).catch(() => {}),
    loadSentimentHome(),
  ])
}

// 策略命中率 + 平均收益（按所选周期，3 策略各自一行）：走 /strategy-winrate/breakdown
// (与荐股页同源口径的聚合)：实时(0)=今日开盘价->现价；昨日(1)=昨日开盘价->现价；
// 3·7·30=持有N个交易日收盘卖出滚动统计。
async function fetchRecentWR() {
  try {
    const r = await axios.get('/api/predictions/strategy-winrate/breakdown')
    const key = statPeriod.value === 0 ? 'realtime'
              : statPeriod.value === 1 ? 'yesterday'
              : String(statPeriod.value)
    strategyWRs.value = (r.data?.strategies || []).map(s => {
      const h = (s.horizons || []).find(x => x.key === key) || {}
      return {
        label: s.label,
        win_rate: h.win_rate ?? null,
        avg_change: h.avg_change ?? null,
        evaluated: h.evaluated || 0,
      }
    })
  } catch { /* 保留旧值 */ }
}

function setStatPeriod(d) {
  if (statPeriod.value === d) return
  statPeriod.value = d
  LS.set('home_stat_period', d)
  fetchRecentWR()
}

// 板块涨幅榜（概念/行业）。轮询时静默刷新，不闪骨架。
async function fetchBoardGain() {
  try {
    const r = await axios.get('/api/home/board-gainers', { params: { kind: boardKind.value, top: rankTop.value } })
    boardGainers.value = r.data?.items || []
  } catch { /* 保留旧值 */ }
  finally { loadingBoardGainers.value = false }
}

// 板块涨速榜（概念/行业）。轮询时静默刷新，不闪骨架。
async function fetchBoardSpeed() {
  try {
    const r = await axios.get('/api/home/board-speed', { params: { kind: boardKind.value, top: rankTop.value } })
    boardSpeedItems.value = r.data?.items || []
  } catch { /* 保留旧值 */ }
  finally { loadingBoardSpeed.value = false }
}

function switchBoardKind(k) {
  if (boardKind.value === k) return
  boardKind.value = k
  LS.set('home_board_kind', k)
  loadingBoardGainers.value = true
  loadingBoardSpeed.value = true
  boardGainers.value = []
  boardSpeedItems.value = []
  fetchBoardGain()
  fetchBoardSpeed()
}

function setRankTop(n) {
  if (rankTop.value === n) return
  rankTop.value = n
  LS.set('home_rank_top', n)
  // 立即按新条数刷新三榜，复用 fetchBoards() 走同样的防重叠逻辑
  // （fetchBoards 内部读取 rankTop.value，故须先设好 rankTop 再调用）
  fetchBoards()
}

// 大盘指数 + 自选走势：指数行情、自选列表、当日分时曲线一次拉齐
async function loadWatchTrends() {
  await Promise.all([
    wlStore.fetchShIndex().catch(() => {}),
    wlStore.loadWatchlist().catch(() => {}),
  ])
  await wlStore.fetchAllMiniChartData().catch(() => {})
}

// 月度投资提醒(按月缓存; 同端点的 timeline 字段首页已不再展示)
async function loadMacroTimeline() {
  try {
    const r = await axios.get('/api/home/macro-timeline')
    monthAlert.value   = r.data?.month_alert || null
    macroUpdated.value = r.data?.updated_at || null
  } catch { /* 保留旧值 */ }
}

let boardTimer = null
function startPolling() {
  if (boardTimer) return
  if (!isTradingHours()) return   // 非交易时段不轮询
  boardTimer = setInterval(() => {
    tradingNow.value = isTradingHours()
    if (!tradingNow.value) { stopPolling(); return }  // 收盘自动停
    fetchBoards()
  }, 5000)
}
function stopPolling() {
  if (boardTimer) { clearInterval(boardTimer); boardTimer = null }
}

onMounted(async () => {
  tradingNow.value = isTradingHours()
  await Promise.all([fetchBoards(), loadStatsExtras(), loadWatchTrends(), loadMacroTimeline()])
  startPolling()
})

onUnmounted(() => {
  stopPolling()
})
</script>

<style scoped>
.dashboard { padding: 24px; display: flex; flex-direction: column; gap: 20px; }

.tab-pane { display: flex; flex-direction: column; gap: 20px; animation: pane-in 0.22s ease; }
@keyframes pane-in {
  from { opacity: 0; transform: translateY(4px); }
  to   { opacity: 1; transform: translateY(0); }
}

.stats-row { display: grid; grid-template-columns: 1fr 2fr 1.6fr; gap: 12px; }
/* 首页指标卡：左侧 accent 细条 + 数值垂直收口，区分主次（覆盖全局 .metric-card） */
.stats-row .metric-card { position: relative; padding-left: 16px; }
.stats-row .metric-card::before {
  content: ''; position: absolute; left: 0; top: 10px; bottom: 10px; width: 3px;
  border-radius: 0 2px 2px 0; background: var(--accent); opacity: 0.5;
  transition: opacity var(--trans-base);
}
.stats-row .metric-card:hover::before { opacity: 1; }

/* 合并卡（命中率+收益 / 自选股数+均涨）：表头 + 两列指标 */
.metric-card.combo { display: flex; flex-direction: column; gap: 8px; }
.combo-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.combo-body { display: grid; grid-template-columns: 1fr 1fr; gap: 4px; }
.combo-item { display: flex; flex-direction: column; gap: 2px; }
.combo-item .metric-value { font-size: 22px; font-weight: 700; line-height: 1.1; }
.combo-item .metric-sub { font-size: 11px; color: var(--text-3); }
.seg-toggle.mini .seg-btn { padding: 2px 7px; font-size: 11px; }

/* 命中率卡·三策略分行：策略名 | 命中率·样本 | 平均收益 */
.wr-rows { display: flex; flex-direction: column; gap: 6px; }
.wr-row { display: grid; grid-template-columns: 1fr auto auto; align-items: baseline; gap: 10px; }
.wr-name { font-size: 12px; color: var(--text-2); font-weight: 500; }
.wr-rate { font-size: 17px; font-weight: 700; font-variant-numeric: tabular-nums; }
.wr-rate small { font-size: 11px; font-weight: 400; color: var(--text-3); margin-left: 2px; }
.wr-chg { font-size: 12px; font-weight: 600; min-width: 56px; text-align: right; font-variant-numeric: tabular-nums; }

/* 大盘指数区（国内/全球分组）*/
.index-section { display: flex; flex-direction: column; gap: 8px; }
.index-group { display: flex; align-items: flex-start; gap: 10px; }
.index-group-label { font-size: 11px; font-weight: 600; color: var(--text-3); letter-spacing: 0.05em; writing-mode: vertical-lr; text-orientation: mixed; padding: 6px 0; flex-shrink: 0; min-width: 14px; }
.index-strip { flex: 1; display: grid; grid-template-columns: repeat(auto-fill, minmax(118px, 1fr)); gap: 10px; }
.idx-card { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-lg); padding: 10px 12px; display: flex; flex-direction: column; gap: 3px; transition: box-shadow 0.15s ease, transform 0.15s ease, border-color 0.15s ease; }
.idx-card:hover { transform: translateY(-1px); border-color: var(--border-light); box-shadow: 0 3px 10px rgba(23,32,54,0.08); }
.idx-name { font-size: 12px; color: var(--text-2); font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.idx-price { font-size: 18px; font-weight: 700; letter-spacing: -0.3px; }
.idx-chg { display: flex; justify-content: space-between; font-size: 11.5px; font-weight: 600; font-variant-numeric: tabular-nums; }

/* 自选走势网格 */
.wl-trend-panel { margin-bottom: 0; }
.wl-trend-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 1px; background: var(--border); }
.wlt-card { background: var(--bg-surface); padding: 12px 14px; text-decoration: none; color: var(--text-1); display: flex; flex-direction: column; gap: 8px; transition: background 0.12s; }
.wlt-card:hover { background: var(--bg-hover); }
.wlt-head { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
.wlt-id { display: flex; align-items: baseline; gap: 6px; min-width: 0; }
.wlt-name { font-size: 13px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.wlt-code { font-size: 10px; color: var(--text-3); flex-shrink: 0; }
.wlt-chg { font-size: 12.5px; font-weight: 700; flex-shrink: 0; font-variant-numeric: tabular-nums; }
.wlt-spark { display: flex; align-items: center; justify-content: center; height: 44px; }
.wlt-empty { color: var(--text-3); font-size: 12px; }

/* 自选走势·列表视图 */
.wl-trend-list { display: flex; flex-direction: column; }
.wltl-row { display: flex; align-items: center; gap: 12px; padding: 9px 16px; text-decoration: none; color: var(--text-1); border-bottom: 1px solid var(--border); transition: background 0.12s; }
.wltl-row:last-child { border-bottom: none; }
.wltl-row:hover { background: var(--bg-hover); }
.wltl-id { display: flex; align-items: baseline; gap: 6px; width: 160px; min-width: 0; }
.wltl-name { font-size: 13px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.wltl-code { font-size: 10px; color: var(--text-3); flex-shrink: 0; }
.wltl-spark { flex: 1; display: flex; align-items: center; min-width: 0; height: 28px; }
.wltl-price { font-size: 12px; color: var(--text-2); width: 64px; text-align: right; flex-shrink: 0; }
.wltl-chg { font-size: 12.5px; font-weight: 700; width: 64px; text-align: right; flex-shrink: 0; font-variant-numeric: tabular-nums; }

/* 面板右侧操作区（视图切换 / 链接 / 分段开关）*/
.panel-actions { display: flex; align-items: center; gap: 10px; }
.view-toggle { display: inline-flex; gap: 2px; background: var(--bg-hover); padding: 2px; border-radius: 7px; }
.vt-btn { display: inline-flex; align-items: center; justify-content: center; padding: 3px 8px; border: none; background: transparent; color: var(--text-2); border-radius: 5px; cursor: pointer; transition: all 0.12s; }
.vt-btn:hover { color: var(--text-1); }
.vt-btn.active { background: var(--bg-surface); color: var(--accent); box-shadow: 0 1px 2px rgba(0,0,0,0.06); }

/* 榜单条数 + 板块类型 工具条（同一行，紧凑）*/
.rank-toolbar { display: flex; align-items: center; gap: 24px; flex-wrap: wrap; }
.tb-group { display: flex; align-items: center; gap: 10px; }
.rank-toolbar-label { font-size: 12px; color: var(--text-2); font-weight: 500; white-space: nowrap; }

/* Panel */
.panel { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-xl); overflow: hidden; margin-bottom: 16px; }
.panel:last-child { margin-bottom: 0; }
.panel-header { display: flex; align-items: center; justify-content: space-between; padding: 14px 16px 12px; border-bottom: 1px solid var(--border); }
.panel-title { display: flex; align-items: center; gap: 6px; font-size: 13px; font-weight: 600; color: var(--text-1); }
.panel-title svg { color: var(--accent); }
.panel-link { font-size: 12px; color: var(--accent); text-decoration: none; }
.panel-link:hover { text-decoration: underline; }
.panel-loading { display: flex; align-items: center; gap: 8px; padding: 20px 16px; color: var(--text-2); font-size: 12px; }

.empty-state { padding: 32px 16px; text-align: center; color: var(--text-2); }
.empty-state.small { padding: 20px 16px; }
.list-skeleton { padding: 4px 4px 8px; }
.empty-state p { font-size: 13px; margin: 0; }
.empty-hint { font-size: 12px; color: var(--text-3); margin-top: 6px !important; }

.panel-meta { font-size: 11px; color: var(--text-3); }

/* 排名榜单（个股涨幅 / 涨速 + 板块涨幅榜 / 涨速，四格一行）*/
.board-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; }
.board-grid .panel { margin-bottom: 0; }
.rank-list { display: flex; flex-direction: column; max-height: 480px; overflow-y: auto; }
.rank-row { display: flex; align-items: center; gap: 9px; padding: 8px 12px; text-decoration: none; color: var(--text-1); border-bottom: 1px solid var(--border); transition: background 0.12s; }
.rank-row:last-child { border-bottom: none; }
.rank-row:not(.static):hover { background: var(--bg-hover); }
.rank-no { font-size: 11px; font-weight: 700; color: var(--text-3); width: 18px; text-align: center; flex-shrink: 0; }
/* 前三名金银铜徽章 */
.rank-no.top1, .rank-no.top2, .rank-no.top3 {
  color: #fff; border-radius: 50%; width: 18px; height: 18px; line-height: 18px;
}
.rank-no.top1 { background: #f59e0b; }   /* 金 */
.rank-no.top2 { background: #94a3b8; }   /* 银 */
.rank-no.top3 { background: #c2843f; }   /* 铜 */
.rank-id { flex: 1; display: flex; flex-direction: column; gap: 1px; min-width: 0; }
.rank-name { font-size: 12.5px; font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rank-code { font-size: 10px; color: var(--text-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rank-price { font-size: 11.5px; width: 54px; text-align: right; flex-shrink: 0; }
.rank-val { font-size: 12.5px; font-weight: 700; width: 56px; text-align: right; flex-shrink: 0; }

.seg-toggle { display: inline-flex; gap: 2px; background: var(--bg-hover); padding: 2px; border-radius: 7px; }
.seg-btn { padding: 3px 12px; border: none; background: transparent; color: var(--text-2); font-size: 12px; font-weight: 600; border-radius: 5px; cursor: pointer; transition: all 0.12s; }
.seg-btn:hover { color: var(--text-1); }
.seg-btn.active { background: var(--bg-surface); color: var(--accent); box-shadow: 0 1px 2px rgba(0,0,0,0.06); }

.pos { color: var(--profit); }
.neg { color: var(--loss); }

/* 大盘量价风险卡: 状态行 + 量能历史曲线 */
.mk-vol-risk { display: flex; flex-direction: column; gap: 10px; padding: 12px 16px; border-radius: var(--radius-xl); border: 1px solid var(--border); background: var(--bg-surface); border-left: 4px solid var(--text-3); }
.mk-vol-risk.mvr-high { border-left-color: var(--loss); background: color-mix(in srgb, var(--loss) 8%, var(--bg-surface)); }
.mk-vol-risk.mvr-mid { border-left-color: var(--warn, #f0a020); background: color-mix(in srgb, var(--warn, #f0a020) 8%, var(--bg-surface)); }
.mk-vol-risk.mvr-low { border-left-color: var(--profit); background: color-mix(in srgb, var(--profit) 8%, var(--bg-surface)); }
.mvr-top { display: flex; align-items: center; gap: 16px; flex-wrap: wrap; }
.mvr-left { display: flex; align-items: center; gap: 10px; flex-shrink: 0; }
.mvr-level { font-size: 11px; font-weight: 700; padding: 3px 8px; border-radius: 4px; background: color-mix(in srgb, var(--text-3) 20%, transparent); color: var(--text-1); }
.mvr-high .mvr-level { background: color-mix(in srgb, var(--loss) 22%, transparent); color: var(--loss); }
.mvr-mid .mvr-level { background: color-mix(in srgb, var(--warn, #f0a020) 22%, transparent); color: var(--warn, #f0a020); }
.mvr-low .mvr-level { background: color-mix(in srgb, var(--profit) 22%, transparent); color: var(--profit); }
.mvr-label { font-size: 13px; font-weight: 600; color: var(--text-1); }
.mvr-desc { flex: 1; min-width: 200px; font-size: 12px; color: var(--text-2); line-height: 1.5; }
.mvr-metrics { display: flex; align-items: center; gap: 16px; flex-shrink: 0; }
.mvr-metric { font-size: 11px; color: var(--text-3); white-space: nowrap; }
.mvr-metric b { font-size: 13px; font-weight: 700; color: var(--text-1); margin-left: 3px; font-variant-numeric: tabular-nums; }
.mvr-chart { min-width: 0; }
.mvr-chart-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 2px; }
.mvr-cap { font-size: 11px; color: var(--text-3); display: inline-flex; align-items: center; gap: 5px; }
.mvr-dot { width: 8px; height: 8px; border-radius: 2px; display: inline-block; }
.mvr-dot.bar { background: var(--accent); }
.mvr-dot.line { background: var(--warning); border-radius: 50%; height: 3px; width: 12px; }
.mvr-range { display: inline-flex; gap: 4px; }
.mvr-range button { font-size: 11px; padding: 2px 9px; border-radius: 4px; border: 1px solid var(--border); background: transparent; color: var(--text-3); cursor: pointer; }
.mvr-range button.on { background: color-mix(in srgb, var(--accent) 12%, transparent); color: var(--accent); border-color: color-mix(in srgb, var(--accent) 30%, transparent); font-weight: 600; }
.mvr-actions { display: inline-flex; align-items: center; gap: 8px; }
.mvr-refresh { display: inline-flex; align-items: center; justify-content: center; width: 24px; height: 24px; border-radius: 4px; border: 1px solid var(--border); background: transparent; color: var(--text-3); cursor: pointer; }
.mvr-refresh:hover { color: var(--accent); border-color: color-mix(in srgb, var(--accent) 30%, transparent); }
.mvr-refresh:disabled { cursor: wait; opacity: .7; }
.mvr-refresh.spinning svg { animation: mvr-spin 1s linear infinite; }
@keyframes mvr-spin { to { transform: rotate(360deg); } }
.mvr-vchart { width: 100%; height: 210px; }
@media (max-width: 768px) { .mvr-top { flex-direction: column; align-items: flex-start; gap: 8px; } .mvr-metrics { flex-wrap: wrap; gap: 10px; } .mvr-vchart { height: 180px; } }

/* ── 短线情绪周期条(数据源: 连板聚焦情绪周期) ── */
.sent-strip { display: flex; align-items: center; gap: 18px; padding: 12px 16px; border-radius: var(--radius-xl); border: 1px solid var(--border); border-left: 4px solid var(--text-3); background: var(--bg-surface); flex-wrap: wrap; }
.sp-main { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.sp-title { display: flex; align-items: center; gap: 6px; font-size: 13px; font-weight: 600; color: var(--text-1); }
.sp-title svg { color: var(--accent); }
.sp-phase { font-size: 12.5px; font-weight: 700; border-radius: 999px; padding: 3px 12px; }
.sp-phase.sm { font-size: 11px; padding: 2px 9px; }
.p-hot { color: #fff; background: var(--danger); }
.p-ferment { color: #fff; background: #ea580c; }
.p-warm { color: #fff; background: var(--success); }
.p-ebb { color: var(--border-light); background: var(--text-3); }
.p-ice { color: #fff; background: var(--accent); }
.p-split { color: #fff; background: #7c3aed; }
.p-flat { color: var(--text-2); background: var(--bg-hover); }
.sp-arrow { color: var(--text-3); font-size: 12px; }
.sp-fdate { font-size: 11px; color: var(--text-3); font-variant-numeric: tabular-nums; }
.sp-hist { font-size: 11.5px; color: var(--text-3); }
.sp-metrics { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; }
.sp-metric { font-size: 11px; color: var(--text-3); white-space: nowrap; }
.sp-metric b { font-size: 13.5px; font-weight: 700; color: var(--text-1); margin-left: 3px; font-variant-numeric: tabular-nums; }
.sp-metric i { font-style: normal; font-size: 10.5px; font-weight: 600; margin-left: 3px; }
.sp-spark { width: 135px; height: 34px; flex-shrink: 0; display: flex; }
.sp-spark svg { width: 100%; height: 100%; }
.sent-strip .panel-link { margin-left: auto; }
@media (max-width: 768px) { .sent-strip { gap: 10px; } .sent-strip .panel-link { margin-left: 0; } }

@media (max-width: 1200px) {
  .board-grid { grid-template-columns: repeat(2, 1fr); }
}

@media (max-width: 768px) {
  .dashboard { padding: 12px; gap: 14px; }
  .stats-row { grid-template-columns: 1fr; gap: 8px; }
  .board-grid { grid-template-columns: 1fr; }
  .panel-header { padding: 12px 12px 10px; }
  .panel-actions { flex-wrap: wrap; }
  .index-group { flex-direction: column; gap: 6px; }
  .index-group-label { writing-mode: horizontal-tb; padding: 0; }
  .index-strip { grid-template-columns: repeat(auto-fill, minmax(100px, 1fr)); width: 100%; }
}

/* ── 投资时间线 ── */
.invest-timeline-panel .panel-sub { font-size: 11px; color: var(--muted, #888); margin-left: auto; padding-right: 12px; }


/* ── 每月例行上涨板块(申万一级近10年胜率) ── */

/* ── 季节性指数切换 ── */

/* ── 投资提醒卡片(置顶) ── */
.month-alert-card { margin: 8px 12px; padding: 12px 14px; border-radius: 10px; background: linear-gradient(135deg, color-mix(in srgb, var(--accent, #f59e0b) 10%, transparent), transparent); border: 1px solid color-mix(in srgb, var(--accent, #f59e0b) 25%, transparent); }
.ma-head { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 10px; }
.ma-title { font-size: 15px; font-weight: 700; color: var(--text-1, #eee); }
.ma-themes { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; margin-bottom: 6px; }
.ma-chip { font-size: 12.5px; padding: 3px 9px; border-radius: 10px; background: color-mix(in srgb, var(--accent, #f59e0b) 15%, transparent); color: var(--accent, #f59e0b); font-weight: 600; }
.ma-chip i { font-style: normal; margin-left: 2px; opacity: .85; }
.ma-line { font-size: 13.5px; line-height: 1.7; color: var(--text-1, #eee); margin-bottom: 3px; }
.ma-line .ma-label { display: inline-block; min-width: 44px; color: var(--text-3, #888); font-weight: 600; }
.ma-line.ma-risk { color: var(--loss, #e55); }
.ma-line.ma-risk .ma-label { color: var(--loss, #e55); }


@media (max-width: 768px) {
  .month-alert-card { margin: 10px 8px; }
}

</style>
