<template>
  <div class="crowd-view">
    <!-- 行业 / 概念 切换 -->
    <div class="view-tabs">
      <button :class="['view-tab', kind === 'industry' ? 'active' : '']" @click="switchKind('industry')">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/></svg>
        行业拥挤度
      </button>
      <button :class="['view-tab', kind === 'concept' ? 'active' : '']" @click="switchKind('concept')">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>
        概念拥挤度
      </button>
      <div class="tab-spacer"></div>
      <button class="btn-ghost btn-sm" @click="load(true)" :disabled="loading">刷新</button>
    </div>

    <div v-if="loading" class="card loading-card">
      <span class="spinner"></span>
      <span class="text-2">计算{{ kindLabel }}拥挤度（多因子合成）...</span>
    </div>

    <div v-if="!loading && errorMsg" class="error-box">{{ errorMsg }}</div>

    <template v-if="!loading && data && boards.length">
      <!-- 方法说明 -->
      <div class="method-note">
        <span>拥挤度 = 成交占比·换手·动量·估值·赚钱效应·放量 六因子横截面分位合成（0–100，越高越拥挤）。</span>
        <span v-if="data.has_history">已积累 {{ data.history_days }} 日历史，含放量倍数 / 20日动量 / 成交占比时序分位。</span>
        <span v-else class="muted">历史不足（{{ data.history_days }} 日），动量暂用当日涨跌、放量待数据积累后启用。</span>
        <span class="muted">近一年走势含基于本地日K的3因子(成交占比+动量+放量)近似回填段，与上线后6因子实时合成口径不同，仅供趋势对比；蓝线=成交占比%。</span>
        <button class="method-toggle" @click="showMethod = !showMethod">
          {{ showMethod ? '收起算法说明 ▲' : '拥挤度怎么算？ ▼' }}
        </button>
      </div>

      <!-- 算法详解（可展开） -->
      <div v-if="showMethod" class="card method-detail">
        <p class="md-lead">
          「拥挤度」衡量一个板块在 <b>资金、交易、动量、估值</b> 上是不是<b>过度集中、过热</b>。
          每个因子先在<b>所有板块里排名</b>（横截面分位，0–100，值越大分位越高），再按权重加权平均成 0–100 分。
          缺失的因子（如冷启动无历史的放量、概念板块无估值）会被剔除，按剩余权重重新归一，<b>当天即可出分</b>。
        </p>

        <div class="md-block">
          <div class="md-title">六个因子与权重</div>
          <table class="md-table">
            <tbody>
              <tr><td class="mw">成交额占全市场比</td><td class="mw-w">0.28</td><td>拥挤核心——钱往这挤</td></tr>
              <tr><td class="mw">换手率</td><td class="mw-w">0.20</td><td>投机强度</td></tr>
              <tr><td class="mw">近 20 日动量</td><td class="mw-w">0.18</td><td>是不是已经过热（历史不足时用当日涨跌）</td></tr>
              <tr><td class="mw">估值水平（PB）</td><td class="mw-w">0.13</td><td>贵 = 拥挤；概念无 PE/PB 自动跳过</td></tr>
              <tr><td class="mw">赚钱效应</td><td class="mw-w">0.12</td><td>上涨家数占比，涨势一致性</td></tr>
              <tr><td class="mw">放量倍数</td><td class="mw-w">0.14</td><td>今日量 ÷ 自身均量；需 ≥5 日历史</td></tr>
            </tbody>
          </table>
        </div>

        <div class="md-block">
          <div class="md-title">两类分位</div>
          <ul class="md-list">
            <li><b>横截面分位</b>：在所有板块里排名（并列取平均秩），主因子都用它，冷启动当天即可算。</li>
            <li><b>时序分位</b>：今日值在该板块<b>自己历史</b>里的位置，用于放量倍数 / 20 日动量 / 成交占比时序（需攒够 5 日历史，越跑越准）。</li>
          </ul>
        </div>

        <div class="md-block">
          <div class="md-title">分档阈值（0–100）</div>
          <div class="md-bands">
            <span class="md-band bg-extreme">≥85 极度拥挤</span>
            <span class="md-band bg-high">≥70 拥挤</span>
            <span class="md-band bg-warm">≥55 偏热</span>
            <span class="md-band bg-neutral">≥40 中性</span>
            <span class="md-band bg-cool">≥25 偏冷</span>
            <span class="md-band bg-cold">&lt;25 冷清</span>
          </div>
        </div>

        <div class="md-block">
          <div class="md-title">市场概览怎么定</div>
          <ul class="md-list">
            <li><b>市场拥挤温度</b> = 全部板块拥挤度的<b>中位数</b>。</li>
            <li><b>拥挤格局</b>：按拥挤度 ≥70 的板块占比 —— ≥18% 过热 / ≥10% 升温 / ≥4% 均衡 / 否则清淡。</li>
            <li><b>拥挤抬升最快</b>：成交占比相对自身历史均值上升最多的板块。</li>
          </ul>
        </div>

        <p class="md-foot">
          一句话：横截面排名（谁最挤）+ 时序分位（自己有没有比平时更挤），多因子加权成 0–100 分，再看全市场中位数判断整体冷热。
        </p>
      </div>

      <!-- 概览条 -->
      <div class="overview-bar card">
        <div class="ov-item">
          <span class="ov-lbl">市场拥挤温度</span>
          <span class="ov-val" :class="tempClass">{{ data.summary.temp }}<small>°</small></span>
          <span class="ov-sub">中位拥挤度</span>
        </div>
        <div class="ov-sep"></div>
        <div class="ov-item">
          <span class="ov-lbl">拥挤格局</span>
          <span class="ov-val" :class="regimeClass">{{ data.summary.regime }}</span>
          <span class="ov-sub">
            {{ data.summary.hot_count }} 个 ≥70
            <span v-if="data.summary.risk_count" class="risk-pill">⚠ {{ data.summary.risk_count }} 踩踏风险</span>
          </span>
        </div>
        <div class="ov-sep"></div>
        <div class="ov-item ov-flex">
          <span class="ov-lbl">最拥挤</span>
          <div class="ov-chips">
            <span v-for="(nm, i) in data.summary.most_crowded" :key="nm" class="ov-chip hot"
                  @click="selectBoard(nm)">{{ i + 1 }}. {{ nm }}</span>
          </div>
        </div>
        <div class="ov-sep" v-if="data.summary.rising.length"></div>
        <div class="ov-item ov-flex" v-if="data.summary.rising.length">
          <span class="ov-lbl">拥挤抬升最快</span>
          <div class="ov-chips">
            <span v-for="r in data.summary.rising" :key="r.name" class="ov-chip rising"
                  @click="selectBoard(r.name)" :title="'成交占比较自身均值 +' + (r.delta != null ? r.delta.toFixed(2) : '—') + 'pp'">
              {{ r.name }} ▲
            </span>
          </div>
        </div>
      </div>

      <!-- AI 规律总结：拥挤度×涨跌回测 + GLM 解读 -->
      <div class="card insight-card">
        <div class="insight-head">
          <span class="text-1 fw-600">🎯 AI 规律总结</span>
          <span class="text-3 insight-meta" v-if="insight && insight.ready">
            {{ insight.n_samples }}样本·{{ insight.history_days }}日历史
            <span v-if="insight.generated_at">· {{ insight.generated_at.slice(5, 16) }}</span>
          </span>
          <button class="insight-refresh" @click="loadInsight(true)" :disabled="insightLoading">
            {{ insightLoading ? '生成中…' : '🔄 刷新' }}
          </button>
        </div>

        <div v-if="insightLoading && !insight" class="insight-state">
          <span class="spinner spinner-sm"></span> 回测统计 + AI 总结生成中（约10秒，首次较慢）…
        </div>
        <div v-else-if="insightError" class="insight-state insight-error">{{ insightError }}</div>
        <template v-else-if="insight">
          <div v-if="!insight.ready" class="insight-notready">
            <span class="text-3">{{ insight.reason }}（当前 {{ insight.history_days }}/{{ insight.need }} 日）</span>
            <button class="btn-ghost btn-sm" @click="switchKind('industry')">查看行业侧总结</button>
          </div>
          <template v-else>
            <div class="insight-stats">
              <button class="stats-toggle" @click="showInsightStats = !showInsightStats">
                {{ showInsightStats ? '收起回测数据 ▲' : '展开回测数据：6档拥挤度 × 后续涨跌 ▼' }}
              </button>
              <div v-if="showInsightStats" class="stats-body">
                <table class="stats-table">
                  <thead><tr><th>档位</th><th>样本</th><th>次日</th><th>5日</th><th>20日</th><th>5日胜率</th><th>20日胜率</th></tr></thead>
                  <tbody>
                    <tr v-for="b in insight.stats.bands" :key="b.band">
                      <td>{{ b.band }}</td>
                      <td class="mono text-3">{{ b.n }}</td>
                      <td class="mono" :class="pctClass(b.ret1_mean)">{{ fmtPct(b.ret1_mean) }}</td>
                      <td class="mono" :class="pctClass(b.ret5_mean)">{{ fmtPct(b.ret5_mean) }}</td>
                      <td class="mono" :class="pctClass(b.ret20_mean)">{{ fmtPct(b.ret20_mean) }}</td>
                      <td class="mono text-3">{{ b.ret5_win != null ? b.ret5_win + '%' : '-' }}</td>
                      <td class="mono text-3">{{ b.ret20_win != null ? b.ret20_win + '%' : '-' }}</td>
                    </tr>
                  </tbody>
                </table>
                <div class="stats-extra text-3">
                  拥挤度 vs 20日收益 r={{ insight.stats.corr.next20 != null ? insight.stats.corr.next20.toFixed(3) : '-' }} ｜
                  占比创新高5日 {{ fmtPct(insight.stats.share_extreme.hi90_ret5?.mean) }} / 新低 {{ fmtPct(insight.stats.share_extreme.lo10_ret5?.mean) }} ｜
                  高拥挤+当日涨5日 {{ fmtPct(insight.stats.risk_signal.ret5?.mean) }} 胜率{{ insight.stats.risk_signal.ret5?.win }}%
                </div>
              </div>
            </div>
            <div class="insight-summary" v-html="renderedSummary"></div>
          </template>
        </template>
      </div>

      <!-- 分档分布 -->
      <div class="card band-card">
        <div class="band-head">
          <span class="text-1 fw-600">拥挤度分档分布</span>
          <span class="text-3" style="font-size:11px">共 {{ boards.length }} 个板块 · 点击分档筛选</span>
        </div>
        <div class="band-dist">
          <button v-for="b in data.summary.bands" :key="b.band"
                  :class="['band-seg', 'bg-' + b.band, bandFilter === b.band ? 'sel' : '', !b.count ? 'empty' : '']"
                  :style="{ flex: Math.max(b.count, 0.15) }"
                  @click="toggleBandFilter(b.band)"
                  :title="b.label + '：' + b.count + ' 个'">
            <span class="band-seg-cnt">{{ b.count }}</span>
            <span class="band-seg-lbl">{{ b.label }}</span>
          </button>
        </div>
      </div>

      <!-- 气泡图：动量 × 拥挤度 -->
      <div class="card chart-card">
        <div class="chart-header">
          <span class="text-1 fw-600">拥挤度 × 动量象限</span>
          <span class="text-3" style="font-size:11px">横轴=近期动量，纵轴=拥挤度，气泡大小=成交额，颜色=分档；右上=高位拥挤(注意风险)</span>
        </div>
        <v-chart class="bubble-chart" :option="bubbleOption" autoresize @click="onBubbleClick" />
      </div>

      <!-- 多选对比：固定若干板块的拥挤度/成交占比走势对比 -->
      <div class="card compare-card">
        <div class="compare-head">
          <span class="text-1 fw-600">对比趋势</span>
          <div class="compare-dim">
            <button :class="['dim-btn', compareDim==='crowding'?'on':'']" @click="compareDim='crowding'">拥挤度</button>
            <button :class="['dim-btn', compareDim==='amount_share'?'on':'']" @click="compareDim='amount_share'">成交占比</button>
          </div>
          <span class="text-3" style="font-size:11px">在下方列表点 📌 固定最多 6 个板块对比</span>
        </div>
        <div v-if="pinned.length" class="compare-chips">
          <span v-for="nm in pinned" :key="nm" class="cmp-chip" @click="togglePin(nm)">{{ nm }} <b>✕</b></span>
        </div>
        <v-chart v-if="compareOption" class="compare-chart" :option="compareOption" autoresize />
        <div v-else class="compare-empty text-3">点击下方排行榜每行的 📌 固定板块进行对比</div>
      </div>

      <!-- 排行榜 + 明细 -->
      <div class="crowd-split">
        <!-- 左：排行榜 -->
        <div class="card table-wrap split-left">
          <div class="tbl-controls">
            <div class="board-search-wrap">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
              <input class="board-search" v-model="query" placeholder="搜索板块..." />
            </div>
            <span v-if="bandFilter" class="filter-tag" @click="bandFilter = ''">{{ bandLabelOf(bandFilter) }} ✕</span>
            <span class="count-hint">{{ shown.length }} 个</span>
          </div>
          <table class="data-table crowd-table">
            <thead>
              <tr>
                <th>#</th>
                <th>板块</th>
                <th class="th-sort" @click="setSort('crowding')">拥挤度<span v-if="sortKey==='crowding'" class="sa">{{ sortAsc?'↑':'↓' }}</span></th>
                <th class="th-sort" @click="setSort('amount_share')">成交占比<span v-if="sortKey==='amount_share'" class="sa">{{ sortAsc?'↑':'↓' }}</span></th>
                <th class="th-sort" @click="setSort('turnover_rate')">换手<span v-if="sortKey==='turnover_rate'" class="sa">{{ sortAsc?'↑':'↓' }}</span></th>
                <th class="th-sort" @click="setSort('momentum_nd')">动量<span v-if="sortKey==='momentum_nd'" class="sa">{{ sortAsc?'↑':'↓' }}</span></th>
                <th class="th-sort" @click="setSort('volume_surge')">放量<span v-if="sortKey==='volume_surge'" class="sa">{{ sortAsc?'↑':'↓' }}</span></th>
                <th>关键特征</th>
                <th>趋势</th>
                <th>对比</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(b, i) in shown" :key="b.name"
                  :class="['stock-row', selected === b.name ? 'row-selected' : '']" @click="selectBoard(b.name)">
                <td class="text-3 mono">{{ i + 1 }}</td>
                <td class="fw-600 board-cell">
                  <span v-if="b.signal && b.signal !== 'normal'" :class="['sig-dot', 'sig-' + b.signal]" :title="signalText(b.signal)"></span>{{ b.name }}
                </td>
                <td>
                  <div class="crowd-cell">
                    <div class="crowd-bar-bg"><div :class="['crowd-bar', 'bg-' + b.band]" :style="{ width: b.crowding + '%' }"></div></div>
                    <span class="crowd-num" :class="'tx-' + b.band">{{ b.crowding }}</span>
                  </div>
                </td>
                <td class="mono text-2">{{ b.amount_share != null ? b.amount_share.toFixed(2) + '%' : '—' }}</td>
                <td class="mono text-3">{{ b.turnover_rate != null ? b.turnover_rate.toFixed(2) + '%' : '—' }}</td>
                <td :class="['mono', (b.momentum_nd ?? 0) >= 0 ? 'pos' : 'neg']">
                  {{ b.momentum_nd != null ? ((b.momentum_nd >= 0 ? '+' : '') + b.momentum_nd.toFixed(1) + '%') : '—' }}
                </td>
                <td class="mono" :class="surgeClass(b.volume_surge)">{{ b.volume_surge != null ? b.volume_surge.toFixed(2) + '×' : '—' }}</td>
                <td class="tags-cell">
                  <span v-for="t in (b.tags || []).slice(0, 2)" :key="t" :class="['feat-tag', tagClass(t)]">{{ t }}</span>
                  <span v-if="!(b.tags && b.tags.length)" class="text-3">—</span>
                </td>
                <td><span :class="['trend-ar', 'tr-' + b.trend]">{{ trendIcon(b.trend) }}</span></td>
                <td><button :class="['pin-btn', pinned.includes(b.name) ? 'on' : '']" @click.stop="togglePin(b.name)" :title="pinned.includes(b.name) ? '移除对比' : '固定对比'">📌</button></td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- 右：选中板块因子明细 -->
        <div class="split-right">
          <template v-if="selectedBoard">
            <div class="card detail-card">
              <div class="detail-head">
                <div>
                  <span class="text-1 fw-700" style="font-size:15px">{{ selectedBoard.name }}</span>
                  <span :class="['band-tag', 'bg-' + selectedBoard.band]">{{ selectedBoard.band_label }}</span>
                </div>
                <div class="detail-score" :class="'tx-' + selectedBoard.band">{{ selectedBoard.crowding }}<small>/100</small></div>
              </div>

              <!-- 归因 + 信号 -->
              <div class="attr-row">
                <span class="attr-lead" v-if="selectedBoard.lead_label">
                  主导：<b>{{ selectedBoard.lead_label }}</b>
                </span>
                <span v-if="selectedBoard.signal && selectedBoard.signal !== 'normal'"
                      :class="['attr-sig', 'sigbg-' + selectedBoard.signal]">
                  {{ signalText(selectedBoard.signal) }}
                </span>
              </div>

              <!-- 近一年拥挤度趋势 -->
              <div class="trend-block">
                <div class="trend-head">
                  <span class="text-1 fw-600">近一年拥挤度趋势</span>
                  <span class="text-3" v-if="trendPoints.length">{{ trendPoints.length }} 个交易日 · 当前 {{ selectedBoard.crowding }}</span>
                </div>
                <div v-if="trendLoading" class="trend-state"><span class="spinner spinner-sm"></span> 加载趋势...</div>
                <v-chart v-else-if="trendPoints.length >= 2" class="trend-chart" :option="trendOption" autoresize />
                <div v-else class="trend-state text-3">
                  历史不足，暂无法绘制趋势（已积累 {{ trendPoints.length }} 日，随每日累积自动补全）。
                </div>
              </div>

              <div class="factor-head">
                <span>因子拆解</span>
                <span class="text-3">分位 · <span class="fh-contrib">贡献分</span>（按贡献排序）</span>
              </div>
              <div class="factor-list">
                <div v-for="f in factorRows(selectedBoard)" :key="f.key"
                     :class="['factor-row', f.key === selectedBoard.lead_factor ? 'is-lead' : '']">
                  <span class="factor-lbl">{{ f.label }}</span>
                  <div class="factor-bar-bg">
                    <div class="factor-bar" :style="{ width: (f.pct ?? 0) + '%', background: factorColor(f.pct) }"></div>
                  </div>
                  <span class="factor-pct">{{ f.pct != null ? f.pct.toFixed(0) : '—' }}</span>
                  <span class="factor-contrib" :title="'对总分贡献 ' + (f.contrib != null ? f.contrib : '—')">
                    {{ f.contrib != null ? '+' + f.contrib.toFixed(1) : '—' }}
                  </span>
                  <span class="factor-raw text-3">{{ f.raw }}</span>
                </div>
              </div>

              <div class="detail-extra">
                <div class="ex-tile"><span class="ex-lbl">涨跌</span><span :class="(selectedBoard.change_pct ?? 0) >= 0 ? 'pos' : 'neg'">{{ fmtPct(selectedBoard.change_pct) }}</span></div>
                <div class="ex-tile"><span class="ex-lbl">上涨/下跌</span><span><span class="pos">{{ selectedBoard.up_count ?? '—' }}</span>/<span class="neg">{{ selectedBoard.down_count ?? '—' }}</span></span></div>
                <div class="ex-tile" v-if="selectedBoard.avg_pb != null"><span class="ex-lbl">平均PB</span><span>{{ selectedBoard.avg_pb.toFixed(2) }}</span></div>
                <div class="ex-tile" v-if="selectedBoard.net_flow != null"><span class="ex-lbl">资金净流</span><span :class="selectedBoard.net_flow >= 0 ? 'pos' : 'neg'">{{ (selectedBoard.net_flow >= 0 ? '+' : '') + selectedBoard.net_flow.toFixed(2) }}亿</span></div>
                <div class="ex-tile" v-if="selectedBoard.share_ts_pct != null"><span class="ex-lbl">成交占比时序分位</span><span :class="selectedBoard.share_ts_pct >= 70 ? 'neg-warn' : ''">{{ selectedBoard.share_ts_pct.toFixed(0) }}%</span></div>
                <div class="ex-tile"><span class="ex-lbl">成交额</span><span>{{ fmtAmount(selectedBoard.amount) }}</span></div>
              </div>

              <div class="detail-tip" :class="tipTone(selectedBoard)">{{ crowdTip(selectedBoard) }}</div>

              <a class="action-link" :href="'/?tab=sector'" target="_blank" rel="noopener" @click.prevent="goConstituents(selectedBoard.name)">查看成分股 →</a>
            </div>
          </template>
          <div v-else class="card split-placeholder">
            <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M3 3v18h18"/><path d="M18 9l-5 5-3-3-4 4"/></svg>
            <span class="text-3">点击板块查看拥挤度因子拆解</span>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<script>
// 模块级缓存：切页返回 / F5 不重算（5 分钟有效）。
const _CROWD_TTL = 5 * 60 * 1000
const _crowdCache = { industry: null, concept: null, ts: { industry: 0, concept: 0 } }
</script>

<script setup>
import VChart from '../charts'
import { ref, computed, onMounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import axios from 'axios'
import { marked } from 'marked'

const router  = useRouter()
const kind    = ref('industry')
const data    = ref(null)
const loading = ref(false)
const errorMsg = ref('')
const query   = ref('')
const bandFilter = ref('')
const sortKey = ref('crowding')
const sortAsc = ref(false)
const selected = ref('')
const showMethod = ref(false)

// ── AI 规律总结（拥挤度×涨跌回测 + GLM 解读）──────────────────
const insight = ref(null)
const insightLoading = ref(false)
const insightError = ref('')
const showInsightStats = ref(false)
const _insightCache = { industry: null, concept: null }

const renderedSummary = computed(() => {
  const txt = insight.value?.summary || ''
  if (!txt) return ''
  try { return marked.parse(txt) } catch {
    return txt.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/\n/g, '<br>')
  }
})

async function loadInsight(force = false) {
  const k = kind.value
  if (!force && _insightCache[k]) { insight.value = _insightCache[k]; return }
  insightLoading.value = true
  insightError.value = ''
  try {
    const res = await axios.get('/api/sector/crowding-insight', { params: { kind: k, force } })
    insight.value = res.data
    _insightCache[k] = res.data
  } catch (e) {
    insightError.value = e.response?.data?.detail || 'AI 规律总结获取失败'
  }
  insightLoading.value = false
}

function pctClass(v) { return v == null ? 'text-3' : v >= 0 ? 'pos' : 'neg' }

const kindLabel = computed(() => (kind.value === 'concept' ? '概念' : '行业'))
const boards = computed(() => data.value?.boards || [])

const BAND_LABELS = { extreme: '极度拥挤', high: '拥挤', warm: '偏热', neutral: '中性', cool: '偏冷', cold: '冷清' }
const BAND_COLORS = { extreme: '#b91c1c', high: '#ef4444', warm: '#f59e0b', neutral: '#64748b', cool: '#0ea5e9', cold: '#3b82f6' }
function bandLabelOf(k) { return BAND_LABELS[k] || k }

const tempClass = computed(() => {
  const t = data.value?.summary?.temp ?? 50
  return t >= 65 ? 'hot' : t >= 45 ? 'warm-tx' : 'cool-tx'
})
const regimeClass = computed(() => {
  const r = data.value?.summary?.regime
  return r === '过热' ? 'hot' : r === '升温' ? 'warm-tx' : r === '清淡' ? 'cool-tx' : ''
})

const shown = computed(() => {
  let arr = boards.value
  if (bandFilter.value) arr = arr.filter(b => b.band === bandFilter.value)
  if (query.value.trim()) arr = arr.filter(b => b.name?.includes(query.value.trim()))
  arr = [...arr].sort((a, b) => {
    const av = a[sortKey.value] ?? (sortAsc.value ? Infinity : -Infinity)
    const bv = b[sortKey.value] ?? (sortAsc.value ? Infinity : -Infinity)
    return sortAsc.value ? av - bv : bv - av
  })
  return arr
})

const selectedBoard = computed(() => boards.value.find(b => b.name === selected.value) || null)

// ── 单一板块近一年拥挤度趋势 ──────────────────────────────────
const trendPoints  = ref([])
const trendLoading = ref(false)
const _trendCache  = {}   // key: kind|name → points

async function loadTrend(name) {
  if (!name) { trendPoints.value = []; return }
  const key = kind.value + '|' + name
  if (_trendCache[key]) { trendPoints.value = _trendCache[key]; return }
  trendLoading.value = true
  trendPoints.value = []
  try {
    const res = await axios.get('/api/sector/crowding-trend', {
      params: { kind: kind.value, name, lookback: 250 },
    })
    const pts = res.data?.points || []
    _trendCache[key] = pts
    trendPoints.value = pts
  } catch (e) {
    trendPoints.value = []
  }
  trendLoading.value = false
}
watch(selected, (nm) => loadTrend(nm))

const BAND_THRESHOLDS = [
  { v: 85, color: 'rgba(185,28,28,0.10)' },
  { v: 70, color: 'rgba(239,68,68,0.08)' },
  { v: 55, color: 'rgba(245,158,11,0.07)' },
]
const trendOption = computed(() => {
  const pts = trendPoints.value
  if (pts.length < 2) return null
  const dates = pts.map(p => p.date)
  const crowd = pts.map(p => p.crowding)
  const share = pts.map(p => p.amount_share)
  const approxFlags = pts.map(p => (p.approx === 1 ? 1 : 0))
  const firstApprox = approxFlags.indexOf(1)
  const lastApprox = approxFlags.lastIndexOf(1)
  return {
    backgroundColor: 'transparent',
    grid: { left: 38, right: 44, top: 22, bottom: 28 },
    tooltip: {
      trigger: 'axis',
      formatter: ps => {
        const i = ps[0].dataIndex
        const p = pts[i]
        return `${p.date}<br/>拥挤度：<b>${p.crowding != null ? p.crowding : '—'}</b>`
          + `<br/>成交占比：${p.amount_share != null ? p.amount_share.toFixed(2) + '%' : '—'}`
          + `<br/>涨跌：${p.change_pct != null ? (p.change_pct >= 0 ? '+' : '') + p.change_pct.toFixed(2) + '%' : '—'}`
      },
    },
    xAxis: {
      type: 'category', data: dates, boundaryGap: false,
      axisLabel: { fontSize: 9, color: '#94a3b8', showMaxLabel: true,
                   formatter: v => (v || '').slice(5) },
      axisLine: { lineStyle: { color: 'rgba(148,163,184,0.3)' } },
    },
    yAxis: [
      { type: 'value', name: '拥挤度', min: 0, max: 100,
        nameTextStyle: { fontSize: 9, color: '#94a3b8' },
        axisLabel: { fontSize: 9, color: '#94a3b8' },
        splitLine: { lineStyle: { color: 'rgba(148,163,184,0.12)' } } },
      { type: 'value', name: '占比%', position: 'right',
        nameTextStyle: { fontSize: 9, color: '#94a3b8' },
        axisLabel: { fontSize: 9, color: '#94a3b8' },
        splitLine: { show: false } },
    ],
    legend: { data: ['拥挤度', '成交占比'], top: 0, right: 0, textStyle: { fontSize: 10 }, itemWidth: 14, itemHeight: 8 },
    series: [
      {
        name: '拥挤度', type: 'line', data: crowd, smooth: true, symbol: 'none',
        lineStyle: { width: 2, color: '#ef4444' },
        areaStyle: { color: 'rgba(239,68,68,0.10)' },
        markLine: {
          silent: true, symbol: 'none',
          lineStyle: { color: 'rgba(239,68,68,0.4)', type: 'dashed' },
          label: { show: true, formatter: '拥挤 70', fontSize: 8, color: '#ef4444' },
          data: [{ yAxis: 70 }],
        },
        markArea: firstApprox >= 0 ? {
          silent: true,
          itemStyle: { color: 'rgba(100,116,139,0.10)' },
          label: { show: true, formatter: '历史回填·3因子近似', fontSize: 9, color: '#64748b', position: 'insideTopLeft' },
          data: [[{ xAxis: dates[firstApprox] }, { xAxis: dates[lastApprox] }]],
        } : undefined,
      },
      {
        name: '成交占比', type: 'line', yAxisIndex: 1, data: share, smooth: true,
        symbol: 'none', lineStyle: { width: 1, color: '#3b82f6', opacity: 0.7 },
      },
    ],
  }
})

// ── 多选对比：固定若干板块的拥挤度/成交占比走势对比 ──────────────────────────
const pinned = ref([])
const compareSeries = ref([])
const compareDim = ref('crowding')
const _compareCache = {}   // key: kind|dim|names -> series

async function loadCompare() {
  if (!pinned.value.length) { compareSeries.value = []; return }
  const key = kind.value + '|' + compareDim.value + '|' + pinned.value.join(',')
  if (_compareCache[key]) { compareSeries.value = _compareCache[key]; return }
  try {
    const res = await axios.get('/api/sector/crowding-trend-batch', {
      params: { kind: kind.value, names: pinned.value.join(','), lookback: 250 },
    })
    _compareCache[key] = res.data?.series || []
    compareSeries.value = _compareCache[key]
  } catch { compareSeries.value = [] }
}

function togglePin(nm) {
  const i = pinned.value.indexOf(nm)
  if (i >= 0) pinned.value.splice(i, 1)
  else if (pinned.value.length < 6) pinned.value.push(nm)
  loadCompare()
}
watch(compareDim, loadCompare)

const CMP_COLORS = ['#ef4444', '#3b82f6', '#16a34a', '#f59e0b', '#7c3aed', '#0891b2']
const compareOption = computed(() => {
  const s = compareSeries.value
  if (!s || s.length < 1) return null
  const dateSet = new Set()
  s.forEach(ser => (ser.points || []).forEach(p => dateSet.add(p.date)))
  const dates = [...dateSet].sort()
  const dim = compareDim.value
  const series = s.map((ser, i) => {
    const m = {}
    ;(ser.points || []).forEach(p => { m[p.date] = p[dim] })
    return {
      name: ser.name, type: 'line', smooth: true, symbol: 'none', connectNulls: true,
      data: dates.map(d => (m[d] != null ? m[d] : null)),
      lineStyle: { width: 2, color: CMP_COLORS[i % CMP_COLORS.length] },
    }
  })
  return {
    backgroundColor: 'transparent',
    legend: { top: 0, textStyle: { fontSize: 11 }, type: 'scroll' },
    grid: { left: 40, right: 16, top: 30, bottom: 28 },
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: dates, boundaryGap: false,
      axisLabel: { fontSize: 9, color: '#94a3b8', formatter: v => (v || '').slice(5) } },
    yAxis: { type: 'value', min: dim === 'crowding' ? 0 : null, max: dim === 'crowding' ? 100 : null,
      axisLabel: { fontSize: 9, color: '#94a3b8' },
      splitLine: { lineStyle: { color: 'rgba(148,163,184,0.12)' } } },
    series,
  }
})

const FACTOR_DEFS = [
  { key: 'amount_share', label: '成交占比', raw: b => b.amount_share != null ? b.amount_share.toFixed(2) + '%' : '—' },
  { key: 'turnover',     label: '换手强度', raw: b => b.turnover_rate != null ? b.turnover_rate.toFixed(2) + '%' : '—' },
  { key: 'momentum',     label: '近期动量', raw: b => b.momentum_nd != null ? ((b.momentum_nd >= 0 ? '+' : '') + b.momentum_nd.toFixed(1) + '%') : '—' },
  { key: 'valuation',    label: '估值水平', raw: b => b.avg_pb != null ? 'PB ' + b.avg_pb.toFixed(2) : '—' },
  { key: 'breadth',      label: '赚钱效应', raw: b => (b.up_count != null && b.down_count != null) ? `${b.up_count}涨/${b.down_count}跌` : '—' },
  { key: 'volume',       label: '放量倍数', raw: b => b.volume_surge != null ? b.volume_surge.toFixed(2) + '×' : '—' },
]
function factorRows(b) {
  return FACTOR_DEFS
    .map(f => ({ key: f.key, label: f.label, pct: b.factors?.[f.key], contrib: b.contrib?.[f.key], raw: f.raw(b) }))
    .sort((a, c) => (c.contrib ?? -1) - (a.contrib ?? -1))
}
const SIGNAL_TEXT = {
  risk:  '⚠ 高位拥挤+上涨动量，警惕踩踏退潮',
  fade:  '资金高度集中但动量转弱，留意拥挤退潮',
  watch: '低拥挤+占比抬升，左侧蓄势可关注',
}
function signalText(s) { return SIGNAL_TEXT[s] || '' }
const TAG_TONE = { 资金集中: 'tg-red', 换手过热: 'tg-red', 动量过热: 'tg-red', 放量异动: 'tg-red', 估值偏贵: 'tg-amber', 普涨一致: 'tg-amber', 占比抬升: 'tg-blue' }
function tagClass(t) { return TAG_TONE[t] || 'tg-gray' }
function factorColor(pct) {
  if (pct == null) return 'var(--border)'
  if (pct >= 80) return '#b91c1c'
  if (pct >= 60) return '#f59e0b'
  if (pct >= 40) return '#64748b'
  return '#3b82f6'
}

function setSort(k) {
  if (sortKey.value === k) sortAsc.value = !sortAsc.value
  else { sortKey.value = k; sortAsc.value = false }
}
function toggleBandFilter(k) { bandFilter.value = bandFilter.value === k ? '' : k }
function selectBoard(nm) { selected.value = selected.value === nm ? '' : nm }
function trendIcon(t) { return t === 'up' ? '▲' : t === 'down' ? '▼' : '—' }
function surgeClass(v) { return v == null ? 'text-3' : v >= 2 ? 'neg-warn' : v >= 1.3 ? 'warm-tx' : 'text-3' }

function fmtPct(v) { return v == null ? '—' : (v >= 0 ? '+' : '') + v.toFixed(2) + '%' }
function fmtAmount(v) {
  if (!v) return '—'
  if (v >= 1e8) return (v / 1e8).toFixed(1) + '亿'
  if (v >= 1e4) return (v / 1e4).toFixed(0) + '万'
  return v.toFixed(0)
}

function tipTone(b) {
  if (b.crowding >= 70 && (b.momentum_nd ?? 0) > 0) return 'tone-risk'
  if (b.crowding <= 35 && (b.momentum_nd ?? 0) >= 0) return 'tone-watch'
  return ''
}
function crowdTip(b) {
  const hot = b.crowding >= 70, rising = b.trend === 'up'
  if (hot && (b.momentum_nd ?? 0) > 0) return '高位拥挤 + 上涨动量：交易过度集中，警惕踩踏/退潮风险。'
  if (hot) return '资金高度集中但动量转弱，留意拥挤退潮。'
  if (b.crowding <= 35 && rising) return '低拥挤且占比抬升：关注度回升，可能处于左侧蓄势。'
  if (b.crowding <= 25) return '交易清淡、关注度低，分歧不大。'
  return '拥挤度中性，无明显过度集中。'
}

function goConstituents(name) {
  window.open(router.resolve({ path: '/', query: { tab: 'sector', sector: name } }).href, '_blank')
}

// ── 气泡图 ────────────────────────────────────────────────────
const bubbleOption = computed(() => {
  const arr = boards.value
  if (!arr.length) return null
  const maxAmt = Math.max(...arr.map(b => b.amount || 0), 1)
  const points = arr.map(b => ({
    name: b.name,
    value: [b.momentum_nd ?? 0, b.crowding],
    symbolSize: 8 + 26 * Math.sqrt((b.amount || 0) / maxAmt),
    itemStyle: { color: BAND_COLORS[b.band] || '#64748b', opacity: 0.82, borderColor: '#fff', borderWidth: 0.6 },
    _b: b,
  }))
  return {
    backgroundColor: 'transparent',
    grid: { left: 48, right: 18, top: 16, bottom: 40 },
    tooltip: {
      formatter: p => {
        const b = p.data._b
        return `<b>${b.name}</b><br/>拥挤度：<b>${b.crowding}</b> (${b.band_label})<br/>`
          + `动量：${b.momentum_nd != null ? b.momentum_nd.toFixed(1) + '%' : '—'}<br/>`
          + `成交占比：${b.amount_share != null ? b.amount_share.toFixed(2) + '%' : '—'}`
          + (b.volume_surge != null ? `<br/>放量：${b.volume_surge.toFixed(2)}×` : '')
      }
    },
    xAxis: {
      type: 'value', name: '近期动量%', nameLocation: 'middle', nameGap: 24,
      nameTextStyle: { fontSize: 10, color: '#94a3b8' },
      axisLabel: { fontSize: 10, color: '#94a3b8' },
      splitLine: { lineStyle: { color: 'rgba(148,163,184,0.12)' } },
    },
    yAxis: {
      type: 'value', name: '拥挤度', min: 0, max: 100,
      nameTextStyle: { fontSize: 10, color: '#94a3b8' },
      axisLabel: { fontSize: 10, color: '#94a3b8' },
      splitLine: { lineStyle: { color: 'rgba(148,163,184,0.12)' } },
    },
    series: [{
      type: 'scatter', data: points,
      markLine: {
        silent: true, symbol: 'none',
        lineStyle: { color: 'rgba(239,68,68,0.45)', type: 'dashed' },
        label: { show: true, formatter: '拥挤线 70', fontSize: 9, color: '#ef4444', position: 'insideEndTop' },
        data: [{ yAxis: 70 }],
      },
    }],
  }
})
function onBubbleClick(p) { if (p.data?._b?.name) selectBoard(p.data._b.name) }

// ── 数据加载 ──────────────────────────────────────────────────
async function load(force = false) {
  const k = kind.value
  if (!force && _crowdCache[k] && Date.now() - _crowdCache.ts[k] < _CROWD_TTL) {
    data.value = _crowdCache[k]
    return
  }
  loading.value = true
  errorMsg.value = ''
  try {
    const res = await axios.get('/api/sector/crowding', { params: { kind: k } })
    data.value = res.data
    _crowdCache[k] = res.data
    _crowdCache.ts[k] = Date.now()
  } catch (e) {
    errorMsg.value = e.response?.data?.detail || '拥挤度数据获取失败'
    data.value = null
  }
  loading.value = false
}

function switchKind(k) {
  if (kind.value === k) return
  kind.value = k
  selected.value = ''
  bandFilter.value = ''
  pinned.value = []
  compareSeries.value = []
  insight.value = _insightCache[k] || null
  load()
  loadInsight()
}

onMounted(() => { load(); loadInsight() })
</script>

<style scoped>
.crowd-view { display: flex; flex-direction: column; gap: 14px; }

.view-tabs { display: flex; align-items: center; gap: 3px; background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-md); padding: 3px; }
.view-tab { display: flex; align-items: center; gap: 6px; padding: 6px 14px; border-radius: calc(var(--radius-md) - 2px); background: transparent; border: none; color: var(--text-3); font-size: 13px; cursor: pointer; transition: all 0.15s; }
.view-tab:hover { color: var(--text-1); }
.view-tab.active { background: var(--bg-elevated); color: var(--text-1); box-shadow: 0 1px 3px rgba(15,23,42,0.12); }
.tab-spacer { flex: 1; }
.btn-sm { padding: 5px 12px; font-size: 12px; }
.btn-ghost { background: transparent; border: 1px solid var(--border); border-radius: var(--radius-sm); color: var(--text-2); cursor: pointer; }
.btn-ghost:hover { border-color: var(--accent); color: var(--accent); }

.loading-card { display: flex; align-items: center; gap: 10px; padding: 30px; }
.card { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-lg); }
.error-box { background: rgba(239,68,68,0.1); border: 1px solid rgba(239,68,68,0.3); color: var(--danger); border-radius: var(--radius-md); padding: 10px 14px; font-size: 13px; }
.method-note { font-size: 11.5px; color: var(--text-3); line-height: 1.6; padding: 0 2px; }
.muted { color: var(--text-3); }
.method-toggle { margin-left: 6px; background: transparent; border: none; color: var(--accent); font-size: 11.5px; cursor: pointer; padding: 0; white-space: nowrap; }
.method-toggle:hover { text-decoration: underline; }

/* 算法详解 */
.method-detail { padding: 16px 18px; display: flex; flex-direction: column; gap: 14px; font-size: 12.5px; line-height: 1.7; color: var(--text-2); }
.md-lead { margin: 0; }
.md-lead b, .md-list b, .md-foot b { color: var(--text-1); }
.md-block { display: flex; flex-direction: column; gap: 7px; }
.md-title { font-size: 12px; font-weight: 700; color: var(--text-1); }
.md-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.md-table td { padding: 5px 8px; border-bottom: 1px solid var(--border); vertical-align: top; }
.md-table tr:last-child td { border-bottom: none; }
.md-table .mw { color: var(--text-1); font-weight: 600; white-space: nowrap; }
.md-table .mw-w { font-family: var(--font-mono); color: var(--accent); text-align: center; white-space: nowrap; }
.md-list { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 5px; }
.md-bands { display: flex; flex-wrap: wrap; gap: 6px; }
.md-band { font-size: 11px; font-weight: 700; color: #fff; padding: 3px 10px; border-radius: 12px; white-space: nowrap; }
.md-foot { margin: 0; padding: 9px 12px; background: var(--bg-base); border: 1px solid var(--border); border-radius: var(--radius-md); color: var(--text-1); }

/* 概览条 */
.overview-bar { display: flex; align-items: stretch; padding: 14px 6px; flex-wrap: wrap; gap: 4px; }
.ov-item { display: flex; flex-direction: column; gap: 3px; padding: 0 18px; justify-content: center; min-width: 110px; }
.ov-flex { flex: 1; min-width: 200px; }
.ov-lbl { font-size: 11px; color: var(--text-3); }
.ov-val { font-size: 24px; font-weight: 800; color: var(--text-1); line-height: 1.1; }
.ov-val small { font-size: 13px; font-weight: 600; }
.ov-val.hot { color: var(--danger); }
.ov-val.warm-tx { color: #f59e0b; }
.ov-val.cool-tx { color: #3b82f6; }
.ov-sub { font-size: 11px; color: var(--text-3); }
.ov-sep { width: 1px; background: var(--border); margin: 4px 0; }
.ov-chips { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 2px; }
.ov-chip { font-size: 11.5px; padding: 3px 9px; border-radius: 12px; cursor: pointer; transition: all 0.12s; white-space: nowrap; }
.ov-chip.hot { background: rgba(239,68,68,0.12); color: var(--danger); }
.ov-chip.rising { background: rgba(245,158,11,0.14); color: var(--warning); }
.ov-chip:hover { filter: brightness(0.95); transform: translateY(-1px); }

/* AI 规律总结卡片 */
.insight-card { padding: 14px 16px; display: flex; flex-direction: column; gap: 10px; }
.insight-head { display: flex; align-items: center; gap: 10px; }
.insight-meta { font-size: 11px; margin-left: 2px; }
.insight-refresh { margin-left: auto; background: transparent; border: 1px solid var(--border); border-radius: var(--radius-sm); color: var(--text-2); font-size: 12px; padding: 4px 10px; cursor: pointer; }
.insight-refresh:hover:not(:disabled) { border-color: var(--accent); color: var(--accent); }
.insight-refresh:disabled { opacity: 0.6; cursor: default; }
.insight-state { display: flex; align-items: center; gap: 8px; font-size: 12.5px; color: var(--text-3); padding: 14px 4px; }
.insight-error { color: var(--danger); }
.insight-notready { display: flex; align-items: center; gap: 12px; padding: 10px 12px; background: var(--bg-base); border: 1px dashed var(--border); border-radius: var(--radius-md); font-size: 12.5px; }
.insight-stats { display: flex; flex-direction: column; gap: 8px; }
.stats-toggle { background: transparent; border: none; color: var(--accent); font-size: 12px; cursor: pointer; padding: 0; text-align: left; }
.stats-toggle:hover { text-decoration: underline; }
.stats-body { display: flex; flex-direction: column; gap: 8px; padding: 10px 12px; background: var(--bg-base); border: 1px solid var(--border); border-radius: var(--radius-md); overflow-x: auto; }
.stats-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.stats-table th { color: var(--text-3); font-weight: 600; padding: 5px 8px; text-align: right; border-bottom: 1px solid var(--border); white-space: nowrap; }
.stats-table th:first-child { text-align: left; }
.stats-table td { padding: 5px 8px; text-align: right; border-bottom: 1px solid var(--border); }
.stats-table td:first-child { text-align: left; color: var(--text-1); }
.stats-table tr:last-child td { border-bottom: none; }
.stats-extra { font-size: 11px; line-height: 1.7; }
.insight-summary { font-size: 13px; line-height: 1.75; color: var(--text-2); padding: 4px 2px; }
.insight-summary :deep(h1), .insight-summary :deep(h2), .insight-summary :deep(h3) { font-size: 14px; font-weight: 700; color: var(--text-1); margin: 12px 0 6px; }
.insight-summary :deep(h4) { font-size: 13px; font-weight: 700; color: var(--text-1); margin: 10px 0 4px; }
.insight-summary :deep(p) { margin: 6px 0; }
.insight-summary :deep(ul), .insight-summary :deep(ol) { margin: 6px 0; padding-left: 20px; }
.insight-summary :deep(li) { margin: 3px 0; }
.insight-summary :deep(strong) { color: var(--text-1); }
.insight-summary :deep(table) { width: 100%; border-collapse: collapse; margin: 8px 0; font-size: 12px; }
.insight-summary :deep(th), .insight-summary :deep(td) { border: 1px solid var(--border); padding: 4px 8px; }
.insight-summary :deep(code) { background: var(--bg-hover); padding: 1px 5px; border-radius: 3px; font-size: 12px; }
.insight-summary :deep(blockquote) { border-left: 3px solid var(--accent); margin: 6px 0; padding: 2px 12px; color: var(--text-3); }

/* 分档分布 */
.band-card { padding: 14px 16px; }
.band-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; }
.fw-600 { font-weight: 600; }
.band-dist { display: flex; gap: 4px; height: 56px; }
.band-seg { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 2px; border: none; border-radius: var(--radius-sm); color: #fff; cursor: pointer; min-width: 40px; transition: all 0.15s; opacity: 0.92; }
.band-seg:hover { opacity: 1; }
.band-seg.sel { outline: 2px solid var(--text-1); outline-offset: 1px; }
.band-seg.empty { opacity: 0.4; }
.band-seg-cnt { font-size: 16px; font-weight: 800; }
.band-seg-lbl { font-size: 10px; opacity: 0.92; white-space: nowrap; }

/* 分档颜色 */
.bg-extreme { background: #b91c1c; }
.bg-high    { background: #ef4444; }
.bg-warm    { background: #f59e0b; }
.bg-neutral { background: var(--text-3); }
.bg-cool    { background: #0ea5e9; }
.bg-cold    { background: #3b82f6; }
.tx-extreme { color: #b91c1c; }
.tx-high    { color: #ef4444; }
.tx-warm    { color: var(--warning); }
.tx-neutral { color: var(--text-3); }
.tx-cool    { color: #0ea5e9; }
.tx-cold    { color: #3b82f6; }

/* 图表 */
.chart-card { padding: 14px; overflow: hidden; }
.chart-header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; gap: 8px; }
.bubble-chart { height: 320px; }

/* 多选对比卡片 */
.compare-card { padding: 14px; display: flex; flex-direction: column; gap: 10px; }
.compare-head { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.compare-dim { display: flex; gap: 3px; background: var(--bg-base); border-radius: var(--radius-sm); padding: 2px; }
.dim-btn { border: none; background: transparent; padding: 4px 12px; border-radius: calc(var(--radius-sm) - 1px); font-size: 12px; color: var(--text-3); cursor: pointer; }
.dim-btn.on { background: var(--bg-elevated); color: var(--text-1); box-shadow: 0 1px 2px rgba(15,23,42,0.1); }
.compare-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.cmp-chip { font-size: 11.5px; padding: 3px 9px; background: var(--accent-dim); border: 1px solid var(--accent); border-radius: 12px; color: var(--accent); cursor: pointer; display: inline-flex; align-items: center; gap: 5px; }
.cmp-chip b { font-size: 11px; opacity: 0.7; }
.cmp-chip:hover b { opacity: 1; }
.compare-chart { height: 280px; width: 100%; }
.compare-empty { padding: 50px 20px; text-align: center; font-size: 12px; }
.pin-btn { border: none; background: transparent; font-size: 14px; cursor: pointer; padding: 2px 4px; opacity: 0.45; transition: all 0.15s; line-height: 1; }
.pin-btn:hover { opacity: 0.9; }
.pin-btn.on { opacity: 1; transform: scale(1.15); }

/* 排行 + 明细 左右分布 */
.crowd-split { display: flex; gap: 14px; align-items: flex-start; }
.split-left { flex: 1 1 60%; min-width: 0; }
.split-right { flex: 1 1 40%; min-width: 0; }
.tbl-controls { display: flex; align-items: center; gap: 10px; padding: 10px 14px; flex-wrap: wrap; }
.board-search-wrap { display: flex; align-items: center; gap: 6px; background: var(--bg-base); border: 1px solid var(--border); border-radius: var(--radius-md); padding: 5px 10px; }
.board-search { background: transparent; border: none; color: var(--text-1); font-size: 13px; outline: none; width: 150px; }
.filter-tag { font-size: 11px; padding: 3px 9px; background: var(--accent-dim); border: 1px solid var(--accent); border-radius: 4px; color: var(--accent); cursor: pointer; }
.count-hint { font-size: 11px; color: var(--text-3); margin-left: auto; }

.table-wrap { overflow-x: auto; max-height: 620px; overflow-y: auto; }
.data-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.crowd-table th { background: var(--bg-hover); color: var(--text-2); font-weight: 600; padding: 9px 10px; text-align: left; border-bottom: 1px solid var(--border); white-space: nowrap; position: sticky; top: 0; z-index: 1; }
.crowd-table td { padding: 7px 10px; border-bottom: 1px solid var(--border); color: var(--text-1); white-space: nowrap; }
.crowd-table tr:last-child td { border-bottom: none; }
.th-sort { cursor: pointer; user-select: none; }
.th-sort:hover { color: var(--accent); }
.sa { color: var(--accent); margin-left: 2px; }
.stock-row { cursor: pointer; }
.stock-row:hover { background: var(--bg-hover); }
.stock-row.row-selected { background: var(--accent-dim); }
.board-cell { color: var(--text-1); }

.crowd-cell { display: flex; align-items: center; gap: 8px; }
.crowd-bar-bg { width: 64px; height: 7px; background: var(--bg-hover); border-radius: 4px; overflow: hidden; flex-shrink: 0; }
.crowd-bar { height: 100%; border-radius: 4px; transition: width 0.3s; }
.crowd-num { font-size: 13px; font-weight: 700; font-family: var(--font-mono); min-width: 30px; }

.trend-ar { font-size: 12px; font-weight: 700; }
.tr-up { color: var(--danger); }
.tr-down { color: var(--success); }
.tr-flat { color: var(--text-3); }

/* 明细卡 */
.detail-card { padding: 16px; display: flex; flex-direction: column; gap: 14px; }
.detail-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; }
.band-tag { font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 10px; color: #fff; margin-left: 8px; }
.detail-score { font-size: 30px; font-weight: 800; line-height: 1; }
.detail-score small { font-size: 13px; font-weight: 600; color: var(--text-3); }
.factor-head { display: flex; align-items: center; justify-content: space-between; font-size: 11px; color: var(--text-2); font-weight: 600; margin-top: 2px; }
.fh-contrib { color: var(--accent); }
.factor-list { display: flex; flex-direction: column; gap: 9px; }
.factor-row { display: grid; grid-template-columns: 56px 1fr 26px 36px auto; align-items: center; gap: 8px; padding: 2px 4px; border-radius: 6px; }
.factor-row.is-lead { background: var(--accent-dim); }
.factor-row.is-lead .factor-lbl { color: var(--text-1); font-weight: 700; }
.factor-lbl { font-size: 12px; color: var(--text-2); }
.factor-bar-bg { height: 8px; background: var(--bg-hover); border-radius: 4px; overflow: hidden; }
.factor-bar { height: 100%; border-radius: 4px; transition: width 0.3s; }
.factor-pct { font-size: 12px; font-weight: 700; font-family: var(--font-mono); color: var(--text-1); text-align: right; }
.factor-contrib { font-size: 11px; font-weight: 700; font-family: var(--font-mono); color: var(--accent); text-align: right; }
.factor-raw { font-size: 11px; min-width: 60px; text-align: right; }

/* 近一年趋势 */
.trend-block { display: flex; flex-direction: column; gap: 8px; padding: 10px 12px; background: var(--bg-base); border: 1px solid var(--border); border-radius: var(--radius-md); }
.trend-head { display: flex; align-items: center; justify-content: space-between; font-size: 12px; }
.trend-chart { height: 180px; width: 100%; }
.trend-state { display: flex; align-items: center; gap: 8px; font-size: 12px; padding: 28px 6px; justify-content: center; }

/* 归因 + 信号 */
.attr-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: -2px; }
.attr-lead { font-size: 12px; color: var(--text-2); }
.attr-lead b { color: var(--text-1); }
.attr-sig { font-size: 11.5px; font-weight: 600; padding: 3px 10px; border-radius: 12px; }
.sigbg-risk { background: rgba(239,68,68,0.12); color: var(--danger); }
.sigbg-fade { background: rgba(245,158,11,0.14); color: var(--warning); }
.sigbg-watch { background: rgba(59,130,246,0.12); color: var(--accent); }

/* 排行榜信号点 + 关键特征标签 */
.sig-dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 6px; vertical-align: middle; }
.sig-risk { background: var(--danger); box-shadow: 0 0 0 2px rgba(220,38,38,0.18); }
.sig-fade { background: #f59e0b; }
.sig-watch { background: #3b82f6; }
.tags-cell { white-space: normal; }
.feat-tag { display: inline-block; font-size: 10.5px; padding: 1px 7px; border-radius: 10px; margin: 1px 3px 1px 0; white-space: nowrap; }
.tg-red { background: rgba(239,68,68,0.12); color: var(--danger); }
.tg-amber { background: rgba(245,158,11,0.14); color: var(--warning); }
.tg-blue { background: rgba(59,130,246,0.12); color: var(--accent); }
.tg-gray { background: var(--bg-hover); color: var(--text-3); }
.risk-pill { display: inline-block; font-size: 10px; font-weight: 700; color: var(--danger); background: rgba(239,68,68,0.12); padding: 1px 6px; border-radius: 8px; margin-left: 4px; }

.detail-extra { display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px; }
.ex-tile { display: flex; align-items: center; justify-content: space-between; gap: 6px; padding: 7px 10px; background: var(--bg-base); border: 1px solid var(--border); border-radius: var(--radius-md); font-size: 12px; }
.ex-lbl { color: var(--text-3); }
.ex-tile span:last-child { font-weight: 700; font-family: var(--font-mono); }

.detail-tip { font-size: 12px; line-height: 1.6; padding: 9px 12px; border-radius: var(--radius-md); background: var(--bg-base); border: 1px solid var(--border); color: var(--text-2); }
.tone-risk { background: rgba(239,68,68,0.08); border-color: rgba(239,68,68,0.3); color: #b91c1c; }
.tone-watch { background: rgba(59,130,246,0.08); border-color: rgba(59,130,246,0.3); color: var(--accent); }
.neg-warn { color: var(--danger); font-weight: 700; }

.action-link { font-size: 12px; padding: 6px 12px; background: var(--bg-elevated); border: 1px solid var(--border); border-radius: var(--radius-sm); color: var(--text-2); text-decoration: none; text-align: center; }
.action-link:hover { border-color: var(--accent); color: var(--accent); }
.split-placeholder { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 12px; padding: 60px 20px; color: var(--text-3); min-height: 240px; }

.pos { color: var(--danger); }
.neg { color: var(--success); }
.mono { font-family: var(--font-mono); }
.text-1 { color: var(--text-1); }
.text-2 { color: var(--text-2); }
.text-3 { color: var(--text-3); }
.warm-tx { color: var(--warning); }
.cool-tx { color: #3b82f6; }
.hot { color: var(--danger); }

/* 移动端 */
@media (max-width: 768px) {
  .view-tabs { overflow-x: auto; -webkit-overflow-scrolling: touch; }
  .view-tab { white-space: nowrap; flex-shrink: 0; }
  .overview-bar { overflow-x: auto; flex-wrap: nowrap; -webkit-overflow-scrolling: touch; }
  .ov-item { flex-shrink: 0; }
  .ov-flex { min-width: 220px; }
  .ov-sep { flex-shrink: 0; }
  .chart-header { flex-wrap: wrap; gap: 4px; }
  .bubble-chart { height: 280px; }
  .band-seg-lbl { transform: scale(0.9); }
  /* 左右分布改上下堆叠 */
  .crowd-split { flex-direction: column; }
  .split-left, .split-right { width: 100%; flex: 1 1 auto; }
  .crowd-table { min-width: 660px; }
  .detail-extra { grid-template-columns: 1fr; }
}
</style>
