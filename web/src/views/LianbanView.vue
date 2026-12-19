<template>
  <div class="lianban-view">
    <div class="qf-page-head">
      <div>
        <div class="qf-title">连板聚焦 <span class="qf-en">Limit-Up Ladder</span></div>
        <p class="qf-desc">
          以昨日涨停名单为主视角：逐股标注今日晋级 / 炸板 / 断板并给晋级率；
          板块按大主题归并看主线；情绪周期含未来三日推演。
          盘中实时（60s 缓存），收盘后 15:10 归档；历史日期纯本地库。点击个股进入个股页。
        </p>
      </div>
      <div class="qf-actions head-ctrl">
        <span v-if="overview?.source" class="src-badge" :class="overview.source">
          {{ overview.source === 'live' ? '实时' : '归档' }}
        </span>
        <input v-model="dateStr" type="date" class="date-input" :max="today" @change="loadAll(true)" />
        <button class="btn-ghost btn-sm" @click="dateStr = today">今天</button>
        <button class="btn-ghost btn-sm" :disabled="loadingOv" @click="loadAll(true)">
          {{ loadingOv ? '刷新中…' : '刷新' }}
        </button>
      </div>
    </div>

    <!-- 情绪指标卡 -->
    <div v-if="cards" class="cards-row">
      <div class="stat-card phase-card" :title="PHASE_TIP" :style="{ '--tile-accent': phaseColor(phaseNow) }">
        <div class="stat-num phase-num" :class="phaseClass(phaseNow)">{{ phaseNow || '—' }}</div>
        <div class="stat-label">情绪阶段 · 规则判定</div>
      </div>
      <div class="stat-card hot">
        <div class="stat-num up">{{ cards.zt_count ?? '—' }}</div>
        <div class="stat-label">涨停</div>
      </div>
      <div class="stat-card">
        <div class="stat-num down">{{ cards.dt_count ?? '—' }}</div>
        <div class="stat-label" :title="cards.dt_count == null ? '跌停池仅近 30 个交易日可得' : ''">跌停{{ cards.dt_count == null ? '(不可得)' : '' }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-num warn">{{ cards.zb_count ?? '—' }}</div>
        <div class="stat-label">炸板{{ zbRate != null ? ` · 炸板率 ${zbRate}%` : '' }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-num" :class="sealClass">{{ cards.seal_rate != null ? cards.seal_rate + '%' : '—' }}</div>
        <div class="stat-label">封板率</div>
      </div>
      <div class="stat-card">
        <div class="stat-num up">{{ cards.top_height ? cards.top_height + ' 板' : '—' }}</div>
        <div class="stat-label">{{ heightHint }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-num">{{ cards.lb_count ?? '—' }}</div>
        <div class="stat-label">连板家数</div>
      </div>
      <div v-if="promotionView" class="stat-card" title="昨日涨停名单今日晋级(板数+1)占比; 断板/炸板不计入">
        <div class="stat-num" :class="promoClass">{{ promotionView.summary.rate }}%</div>
        <div class="stat-label">总晋级率 · {{ promotionView.summary.passed }}/{{ promotionView.summary.base }}</div>
      </div>
    </div>

    <!-- Tabs -->
    <div class="toolbar">
      <div class="view-tabs">
        <button v-for="t in TABS" :key="t.key" :class="['view-tab', tab === t.key ? 'active' : '']"
                @click="switchTab(t.key)">{{ t.label }}</button>
      </div>
      <div v-if="tab === 'sectors'" class="toolbar-right">
        <div class="view-tabs">
          <button :class="['view-tab', kind === 'theme' ? 'active' : '']" @click="switchKind('theme')">主题</button>
          <button :class="['view-tab', kind === 'industry' ? 'active' : '']" @click="switchKind('industry')">行业</button>
        </div>
        <button class="btn-ghost btn-sm" :disabled="aiLoading" @click="loadAiBrief(true)">
          {{ aiLoading ? 'AI 解读中…' : 'AI 解读' }}
        </button>
      </div>
      <div v-else-if="tab === 'cycle'" class="toolbar-right">
        <select v-model.number="days" class="sort-select" @change="loadSentiment(true)">
          <option :value="7">近 7 日</option>
          <option :value="14">近 14 日</option>
          <option :value="30">近 30 日</option>
          <option :value="60">近 60 日</option>
        </select>
      </div>
    </div>

    <!-- ── Tab 1: 连板梯队（昨日涨停 → 今日晋级）────────────────────── -->
    <template v-if="tab === 'ladders'">
      <div v-if="loadingOv && !overview" class="state-box">加载涨停池…</div>
      <div v-else-if="errorMsgOv" class="state-box err">{{ errorMsgOv }}</div>
      <div v-else-if="!overview || overview.status === 'empty'" class="state-box">
        该日期无涨停数据（休市或未归档），换个日期或点刷新。
      </div>
      <template v-else>
        <div v-if="overview.gaps?.length" class="gap-banner">
          ⚠ 梯队断层：缺 {{ overview.gaps.join(' / ') }} 板
          <span class="gap-note">（中间高度无人接力，情绪断档）</span>
        </div>

        <!-- 晋级主视角 -->
        <div v-if="promotionView" class="promo-summary">
          <span class="promo-title">昨日涨停 {{ promotionView.summary.base }} 家 → 今日晋级 {{ promotionView.summary.passed }} 家</span>
          <span class="promo-big" :class="promoClass">{{ promotionView.summary.rate }}%</span>
          <span class="promo-hint">总晋级率（{{ overview.prev_date }} → {{ overview.date }}）· 按昨日连板高度分组，逐股标注今日结果</span>
        </div>

        <!-- 几进几速览: 今日 N 板晋级结构一眼读 -->
        <div v-if="promotionView" class="jj-strip">
          <span v-for="g in promotionView.groups" :key="'jj' + g.from_h" class="jj-chip"
                :class="{ hot: g.rate >= 40 }">
            <b>{{ g.from_h }}进{{ g.to_h }}</b>
            <span>{{ g.passed }}/{{ g.base }}</span>
            <i :class="g.rate >= 40 ? 'up' : g.rate >= 25 ? 'warn' : 'down'">{{ g.rate }}%</i>
          </span>
        </div>

        <!-- AI 梯队思考（与板块 tab 的主题分析共用一次生成） -->
        <div class="ai-card">
          <div class="ai-head">
            <span class="ai-title">AI 梯队思考</span>
            <span v-if="aiBrief?.generated_at" class="ai-time">生成于 {{ aiBrief.generated_at.slice(5, 16).replace('T', ' ') }}</span>
            <button class="btn-ghost btn-sm ai-btn" :disabled="aiLoading" @click="loadAiBrief(true)">
              {{ aiLoading ? '解读生成中…' : (aiBrief?.ladder ? '重新解读' : '生成解读') }}
            </button>
          </div>
          <div v-if="aiLoading && !aiBrief?.ladder" class="ai-loading">
            GLM 生成中，约 10–30 秒（结果缓存：当日 30 分钟、历史 1 天内不重抽）
          </div>
          <div v-else-if="aiBrief?.ladder" class="ai-text">{{ aiBrief.ladder }}</div>
          <div v-else-if="aiErr" class="ai-err">{{ aiErr }}</div>
          <div v-else class="ai-loading">点「生成解读」，AI 基于今日几进几 / 断层 / 板块数据给一段复盘思考。</div>
        </div>

        <div class="ladder-strip">
          <template v-if="promotionView">
            <div v-for="g in promotionView.groups" :key="'g' + g.from_h" class="ladder-col"
                 :class="{ hot: g.rate >= 40 }">
              <div class="ladder-head">
                <span class="ladder-h">昨{{ g.from_h }}板</span>
                <span class="ladder-cnt">→{{ g.to_h }}板 · {{ g.passed }}/{{ g.base }}</span>
                <span class="grade" :class="g.grade">{{ g.grade || '—' }}</span>
              </div>
              <div class="ladder-body">
                <div v-for="s in g.stocks" :key="s.code" class="stock-chip" :title="promoChipTitle(s)"
                     @click="goStock(s.code)">
                  <span class="oc-badge" :class="s.outcome">{{ outcomeLabel(s) }}</span>
                  <span class="chip-name">{{ s.name }}</span>
                  <span class="chip-pct" :class="(ocPct(s) ?? 0) >= 0 ? 'up' : 'down'">{{ fmtPct(ocPct(s)) }}</span>
                </div>
              </div>
            </div>
          </template>
          <!-- 昨日名单未归档时退回今日梯队视角 -->
          <template v-else>
            <div v-for="l in overview.ladders" :key="l.lianban" class="ladder-col"
                 :class="{ gap: l.gap_below }">
              <div v-if="l.gap_below" class="gap-tag">断层</div>
              <div class="ladder-head">
                <span class="ladder-h" :class="{ top: l.lianban === cards?.top_height }">{{ l.lianban }} 板</span>
                <span class="ladder-cnt">×{{ l.count }}</span>
              </div>
              <div class="ladder-body">
                <div v-for="s in l.stocks" :key="s.code" class="stock-chip" :title="chipTitle(s)"
                     @click="goStock(s.code)">
                  <span class="chip-name">{{ s.name }}</span>
                  <span :class="(s.change_pct || 0) >= 0 ? 'up' : 'down'" class="chip-pct">{{ fmtPct(s.change_pct) }}</span>
                  <span v-if="(s.concepts || []).length" class="chip-tag">{{ s.concepts[0] }}</span>
                </div>
              </div>
            </div>
          </template>
          <div v-if="firstBoards.length" class="ladder-col new-col">
            <div class="ladder-head">
              <span class="ladder-h">今日首板</span>
              <span class="ladder-cnt">新增 ×{{ firstBoards.length }}</span>
            </div>
            <div class="ladder-body">
              <div v-for="s in firstBoards" :key="s.code" class="stock-chip" :title="chipTitle(s)"
                   @click="goStock(s.code)">
                <span class="chip-name">{{ s.name }}</span>
                <span :class="(s.change_pct || 0) >= 0 ? 'up' : 'down'" class="chip-pct">{{ fmtPct(s.change_pct) }}</span>
                <span v-if="(s.concepts || []).length" class="chip-tag">{{ s.concepts[0] }}</span>
              </div>
            </div>
          </div>
        </div>

        <div v-if="!promotionView" class="promo-hint-box">
          昨日名单未归档，晋级视图不可用（需前一交易日已归档，首次使用会自动回填 60 天）；上面是今日梯队视角。
        </div>

        <div v-if="overview.zhaban?.length" class="zb-row">
          <span class="zb-label">炸板 {{ overview.zhaban.length }}</span>
          <span v-for="s in overview.zhaban" :key="s.code" class="zb-chip" :title="`${s.industry || ''} ${fmtPct(s.change_pct)}`"
                @click="goStock(s.code)">{{ s.name }}<i>{{ fmtPct(s.change_pct) }}</i></span>
        </div>
      </template>
    </template>

    <!-- ── Tab 2: 板块梯队 ─────────────────────────────────── -->
    <template v-if="tab === 'sectors'">
      <div v-if="loadingSec && !sectors" class="state-box">聚合板块梯队…</div>
      <div v-else-if="errorMsgSec" class="state-box err">{{ errorMsgSec }}</div>
      <div v-else-if="!sectors || sectors.status === 'empty'" class="state-box">
        该日期无涨停数据，无法聚合板块。
      </div>
      <template v-else>
        <div class="meta-bar">
          <span v-if="kind === 'theme'">主题口径：概念/行业归并大主线（PCB、CPO/光模块、液冷/算力、机器人…）＋ 玄学题材（羊字辈=羊/阳/洋/牧、马字辈）＋ 地名炒地图，按个股名匹配，一股可属多主题；覆盖不到的不再设「其他」。「昨日接力」= 昨日该板块涨停今日晋级几家的晋级率，判板块强不强、有没有后续</span>
          <span v-else>行业口径：按东财行业字段聚合（池自带，覆盖 100%）。「昨日接力」= 昨日该板块涨停今日晋级几家的晋级率</span>
        </div>
        <div class="sector-list">
          <div v-for="b in sectors.sectors" :key="b.name" class="board-card" @click="toggleBoard(b.name)">
            <div class="board-head">
              <span class="h-badge" :class="{ top: b.top_height >= 5 }">{{ b.top_height }} 板</span>
              <span class="board-name" :title="b.name">{{ b.name }}</span>
              <span class="board-meta">涨停 {{ b.zt_count }} · 连板 {{ b.lb_count }} · 封单 {{ fmtYi(b.total_fund) }}</span>
              <span class="expand-mark">{{ expanded === b.name ? '收起' : '展开' }}</span>
            </div>
            <div class="board-ladder">
              <span v-for="(n, h) in b.ladder_dist" :key="h" class="dist-chip"
                    :class="{ hot: Number(h) >= 3 }">{{ h }}板×{{ n }}</span>
            </div>
            <div class="leader-line" @click.stop>
              <span class="ll-label">龙头</span>
              <span class="ll-name" @click="goStock(b.leader?.code)">{{ b.leader?.name }}</span>
              <span class="ll-meta">{{ b.leader?.lianban }}板 · 封单 {{ fmtYi(b.leader?.fund) }}</span>
              <span v-if="(b.leader?.concepts || []).length" class="ll-tag">{{ b.leader.concepts.slice(0, 2).join('/') }}</span>
            </div>
            <div v-if="b.promo" class="promo-line" :title="promoTitle(b.promo)" @click.stop>
              <span class="pl-label">昨日接力</span>
              <span class="pl-dist">
                <template v-for="(c, h, i) in b.promo.dist" :key="h">{{ h }}板 {{ c.passed }}/{{ c.base }}<template v-if="i < Object.keys(b.promo.dist).length - 1"> · </template></template>
              </span>
              <span class="pl-rate" :class="promoRateClass(b.promo.rate)">晋级 {{ b.promo.passed }}/{{ b.promo.base }} · {{ b.promo.rate }}%</span>
            </div>
            <div v-if="themeAi(b.name)" class="board-ai" @click.stop>AI：{{ themeAi(b.name) }}</div>
            <div v-else-if="aiLoading" class="board-ai dim" @click.stop>AI 分析中…</div>
            <table v-if="expanded === b.name" class="data-table members" @click.stop>
              <thead>
                <tr><th>代码</th><th>名称</th><th>板数</th><th>涨幅</th><th>封单</th><th>首封</th><th>炸板次</th><th>概念</th></tr>
              </thead>
              <tbody>
                <tr v-for="m in b.members" :key="m.code" @click="goStock(m.code)">
                  <td class="mono">{{ m.code }}</td>
                  <td class="strong">{{ m.name }}</td>
                  <td>{{ m.lianban }}</td>
                  <td :class="(m.change_pct || 0) >= 0 ? 'up' : 'down'">{{ fmtPct(m.change_pct) }}</td>
                  <td>{{ fmtYi(m.fund) }}</td>
                  <td class="mono">{{ fmtTime(m.seal_first) }}</td>
                  <td>{{ m.zhaban_times || 0 }}</td>
                  <td class="concept-td" :title="(m.concepts || []).join('、')">{{ (m.concepts || []).slice(0, 3).join('、') || (m.industry || '—') }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </template>
    </template>

    <!-- ── Tab 3: 情绪周期 ─────────────────────────────────── -->
    <template v-if="tab === 'cycle'">
      <div v-if="loadingSent && !sentiment" class="state-box">加载历史情绪…</div>
      <div v-else-if="!sentiment || !sentiment.count" class="state-box">
        暂无历史数据：收盘后 15:10 自动归档，首次使用会回填近 60 天。
      </div>
      <template v-else>
        <div v-if="sentiment.forecast" class="card chart-card fc-hero">
          <div class="fc-hero-title">
            未来三日推演
            <span class="fc-hero-sub">历史相似日 kNN + 规则阶段链 · 沿「今日实际 → D+1 → D+2 → D+3」推演</span>
          </div>
          <div class="fc-days">
            <div class="day-card actual" :style="{ borderLeftColor: phaseColor(sentiment.forecast.phase_now) }">
              <div class="dc-date">{{ sentiment.forecast.base_date?.slice(5) }} · 实际</div>
              <div class="dc-phase" :class="phaseClass(sentiment.forecast.phase_now)">{{ sentiment.forecast.phase_now }}</div>
              <div class="dc-nums">
                <span><i>涨停</i><b class="up">{{ fcActual.zt ?? '—' }}</b></span>
                <span><i>最高</i><b>{{ fcActual.top != null ? fcActual.top + '板' : '—' }}</b></span>
                <span><i>封板率</i><b>{{ fcActual.seal != null ? fcActual.seal + '%' : '—' }}</b></span>
                <span><i>连板</i><b>{{ fcActual.lb ?? '—' }}</b></span>
              </div>
            </div>
            <template v-for="(p, i) in sentiment.forecast.phases" :key="'fc' + i">
              <div class="fc-arrow">→</div>
              <div class="day-card fcast" :style="{ borderLeftColor: phaseColor(p) }">
                <div class="dc-date">{{ sentiment.forecast.dates[i] }} · 推演</div>
                <div class="dc-phase" :class="phaseClass(p)">{{ p }}</div>
                <div class="dc-nums">
                  <span><i>涨停</i><b>{{ sentiment.forecast.zt[i] ?? '—' }}</b></span>
                  <span><i>最高</i><b>{{ sentiment.forecast.top[i] != null ? sentiment.forecast.top[i] + '板' : '—' }}</b></span>
                  <span><i>封板率</i><b>{{ sentiment.forecast.seal[i] != null ? sentiment.forecast.seal[i] + '%' : '—' }}</b></span>
                  <span><i>连板</i><b>{{ sentiment.forecast.lb[i] ?? '—' }}</b></span>
                </div>
              </div>
            </template>
          </div>
          <div class="fc-meta">
            <span v-if="sentiment.forecast.analog_dates?.length">相似历史日: {{ sentiment.forecast.analog_dates.map(d => d.slice(5)).join(' · ') }}</span>
            <span>{{ sentiment.forecast.note }}</span>
          </div>
        </div>
        <div class="card chart-card">
          <div class="chart-title">涨停 / 炸板家数 与 封板率、首板晋级率</div>
          <v-chart class="chart main" :option="mainOption" autoresize />
        </div>
        <div class="card chart-card">
          <div class="chart-title">梯队高度 与 连板家数（虚线为预测）</div>
          <v-chart class="chart sub" :option="heightOption" autoresize />
        </div>
        <div class="meta-bar">
          <span class="text-dim">跌停家数未上图：跌停池仅近 30 个交易日可得，更早日份为断点。</span>
        </div>
      </template>
    </template>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import axios from 'axios'
import VChart from '../charts'

const router = useRouter()

const TABS = [
  { key: 'ladders', label: '连板梯队' },
  { key: 'sectors', label: '板块梯队' },
  { key: 'cycle', label: '情绪周期' },
]

const tab = ref('ladders')
const dateStr = ref('')
const kind = ref('theme')
const days = ref(30)
const expanded = ref('')

const overview = ref(null)
const sectors = ref(null)
const sentiment = ref(null)
const aiBrief = ref(null)
const aiLoading = ref(false)
const aiErr = ref('')
const loadingOv = ref(false)
const loadingSec = ref(false)
const loadingSent = ref(false)
const errorMsgOv = ref('')
const errorMsgSec = ref('')
const _cache = { ov: {}, sec: {}, sent: {}, ai: {} }
let _aiKeyLoaded = ''

const today = (() => {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
})()

const cards = computed(() => overview.value?.cards || null)
const promotionView = computed(() => overview.value?.promotion_view || null)
const firstBoards = computed(() => {
  const l = overview.value?.ladders?.find(x => x.lianban === 1)
  return l?.stocks || []
})
const promoClass = computed(() => {
  const r = promotionView.value?.summary?.rate
  if (r == null) return ''
  return r >= 40 ? 'up' : r >= 25 ? 'warn' : 'down'
})
const zbRate = computed(() => {
  const c = cards.value
  if (!c || c.zt_count == null || c.zb_count == null) return null
  const denom = c.zt_count + c.zb_count
  return denom ? Math.round(c.zb_count / denom * 1000) / 10 : null
})
const sealClass = computed(() => {
  const r = cards.value?.seal_rate
  if (r == null) return ''
  return r >= 75 ? 'up' : r >= 55 ? 'warn' : 'down'
})
const heightHint = computed(() => {
  const g = overview.value?.gaps
  if (!g) return '最高板'
  return g.length ? `最高板 · 断档 ${g.length} 层` : '最高板 · 梯队完整'
})

// 情绪阶段(来自情绪周期推演; 任意 Tab 下都展示在指标卡行)
const phaseNow = computed(() => sentiment.value?.forecast?.phase_now || '')
// 今日实际值: 情绪序列最后一个非空项(推演卡「实际」用)
function _lastNN(arr) {
  for (let i = (arr || []).length - 1; i >= 0; i--) if (arr[i] != null) return arr[i]
  return null
}
const fcActual = computed(() => {
  const s = sentiment.value
  if (!s?.count) return {}
  return { zt: _lastNN(s.zt), top: _lastNN(s.top), seal: _lastNN(s.seal), lb: _lastNN(s.lb) }
})

function fmtPct(v) {
  if (v == null) return '—'
  return (v > 0 ? '+' : '') + Number(v).toFixed(2) + '%'
}
function fmtYi(v) {
  if (v == null) return '—'
  return v >= 1e8 ? (v / 1e8).toFixed(1) + '亿' : (v / 1e4).toFixed(0) + '万'
}
function fmtTime(t) {
  if (!t) return '—'
  const s = String(t)
  if (s.includes(':')) return s
  return s.length === 6 ? `${s.slice(0, 2)}:${s.slice(2, 4)}:${s.slice(4, 6)}` : s
}
function chipTitle(s) {
  const parts = [`${s.code} ${s.name}`]
  if (s.fund != null) parts.push(`封单 ${fmtYi(s.fund)}`)
  if (s.seal_first) parts.push(`首封 ${fmtTime(s.seal_first)}`)
  if (s.zhaban_times) parts.push(`炸板 ${s.zhaban_times} 次`)
  if ((s.concepts || []).length) parts.push(s.concepts.join('/'))
  return parts.join(' · ')
}
// 晋级视图 chips
function outcomeLabel(s) {
  return { advance: '晋级', zhaban: '炸板', break: '断板', shift: '涨停' }[s.outcome] || '—'
}
function ocPct(s) { return s.today ? s.today.change_pct : null }
function promoChipTitle(s) {
  const parts = [`${s.code} ${s.name}`, `昨日${s.lianban}板`]
  if (s.outcome === 'advance') parts.push(`今日晋级 ${s.today?.lianban ?? '—'} 板`, `封单 ${fmtYi(s.today?.fund)}`)
  else if (s.outcome === 'zhaban') parts.push('今日炸板')
  else if (s.outcome === 'break') parts.push(s.today?.change_pct != null ? `今日未涨停 ${fmtPct(s.today.change_pct)}` : '今日未涨停（断板）')
  else parts.push(`今日涨停 ${s.today?.lianban ?? '—'} 板（连板口径异常）`)
  if (s.seal_first) parts.push(`昨首封 ${fmtTime(s.seal_first)}`)
  return parts.join(' · ')
}
// 情绪阶段配色(分化=涨停家数升但高度没跟, 单列紫色)
function phaseClass(p) {
  return { 高潮: 'p-hot', 发酵: 'p-ferment', 回暖: 'p-warm', 退潮: 'p-ebb', 冰点: 'p-ice', 分化: 'p-split' }[p] || 'p-flat'
}
function phaseColor(p) {
  return { 高潮: '#dc2626', 发酵: '#ea580c', 回暖: '#16a34a', 退潮: '#64748b', 冰点: '#2563eb', 分化: '#7c3aed' }[p] || 'var(--text-3)'
}
const PHASE_TIP = '规则判定: 冰点=高度≤2且涨停远低于均值 · 退潮=高度+家数齐缩 · 高潮=高度≥4且不弱于10日均值·封板健康 · 回暖/发酵=向上(差别在广度) · 分化=家数升但高度没跟; 详见情绪周期 Tab'

function goStock(code) { if (code) window.open(router.resolve(`/stock/${code}`).href, '_blank') }

function toggleBoard(name) { expanded.value = expanded.value === name ? '' : name }

function switchTab(t) {
  tab.value = t
  if (t === 'sectors') loadSectors()
  if (t === 'cycle') loadSentiment()
  if (t === 'ladders' || t === 'sectors') loadAiBrief(false, true)   // 静默自动: 有缓存即显, 无则后台生成
}
function switchKind(k) {
  if (kind.value === k) return
  kind.value = k
  loadSectors()
  loadAiBrief(false, true)   // 口径换 → 主题分析按新口径取(有缓存不重抽)
}

// ── AI 解读（梯队思考 + 各主题一句话分析, 一次生成两端共用）───────
function themeAi(name) { return aiBrief.value?.themes?.[name] || '' }

// 板块昨日接力: 晋级率配色与 tooltip
function promoRateClass(r) { return r == null ? '' : r >= 40 ? 'up' : r >= 25 ? 'warn' : 'down' }
function promoTitle(p) {
  return `昨日该板块涨停 ${p.base} 家，今日晋级（板数+1）${p.passed} 家；断板/炸板不计入晋级。晋级率高=板块有后续、接力健康`
}

async function loadAiBrief(force = false, silent = false) {
  const d = dateStr.value || today
  const ck = `${d}:${kind.value}`
  if (!force && _cache.ai[ck]) {
    _aiKeyLoaded = ck
    aiBrief.value = _cache.ai[ck]
    aiErr.value = ''
    return
  }
  if (_aiKeyLoaded !== ck) aiBrief.value = null   // 换日期/口径先清旧解读
  aiLoading.value = true
  if (!silent) aiErr.value = ''
  try {
    const res = await axios.get('/api/lianban/ai-brief', {
      params: { kind: kind.value, ...(d === today ? {} : { date: d }) },
    })
    if (res.data?.status === 'ok') {
      _cache.ai[ck] = res.data
      _aiKeyLoaded = ck
      aiBrief.value = res.data
      aiErr.value = ''
    } else if (!silent) {
      aiErr.value = res.data?.detail || 'AI 解读暂不可用（该日期无数据）'
    }
  } catch (e) {
    if (!silent) aiErr.value = e.response?.data?.detail || 'AI 解读生成失败，请重试'
  }
  aiLoading.value = false
}

// ── 数据加载 ──────────────────────────────────────────────
async function loadOverview(force = false) {
  const d = dateStr.value || today
  const ck = `ov:${d}`
  if (!force && _cache.ov[ck]) { overview.value = _cache.ov[ck]; return }
  loadingOv.value = true
  errorMsgOv.value = ''
  try {
    const res = await axios.get('/api/lianban/overview', { params: d === today ? {} : { date: d } })
    overview.value = res.data
    if (res.data?.status === 'ok') {
      _cache.ov[ck] = res.data
      loadAiBrief(false, true)   // 进页面/换日期后静默触发 AI 解读(有缓存即显)
    }
  } catch (e) {
    errorMsgOv.value = e.response?.data?.detail || '连板数据获取失败'
    overview.value = null
  }
  loadingOv.value = false
}

async function loadSectors(force = false) {
  const d = dateStr.value || today
  const ck = `sec:${d}:${kind.value}`
  if (!force && _cache.sec[ck]) { sectors.value = _cache.sec[ck]; return }
  loadingSec.value = true
  errorMsgSec.value = ''
  try {
    const res = await axios.get('/api/lianban/sectors', { params: { kind: kind.value, ...(d === today ? {} : { date: d }) } })
    sectors.value = res.data
    if (res.data?.status === 'ok') _cache.sec[ck] = res.data
  } catch (e) {
    errorMsgSec.value = e.response?.data?.detail || '板块梯队获取失败'
    sectors.value = null
  }
  loadingSec.value = false
}

async function loadSentiment(force = false) {
  const ck = `sent:${days.value}`
  if (!force && _cache.sent[ck]) { sentiment.value = _cache.sent[ck]; return }
  loadingSent.value = true
  try {
    const res = await axios.get('/api/lianban/sentiment', { params: { days: days.value } })
    sentiment.value = res.data
    _cache.sent[ck] = res.data
  } catch (e) {
    sentiment.value = null
  }
  loadingSent.value = false
}

function loadAll(force = false) {
  expanded.value = ''
  loadOverview(force)
  if (tab.value === 'sectors') loadSectors(force)
  if (tab.value === 'cycle') loadSentiment(force)
}

// ── 图表 ─────────────────────────────────────────────────
const mainOption = computed(() => {
  const s = sentiment.value
  if (!s?.count) return {}
  const f = s.forecast
  const pad = f ? [null, null, null] : []
  const cats = [...s.dates.map(d => d.slice(5)), ...(f ? f.dates : [])]
  const sealFc = f
    ? [...Array(s.seal.length - 1).fill(null), s.seal[s.seal.length - 1], ...f.seal]
    : []
  // 近 10 日涨停均值参考线
  const ztNN = (s.zt || []).filter(x => x != null).slice(-10)
  const ztMa = ztNN.length ? Math.round(ztNN.reduce((a, b) => a + b, 0) / ztNN.length * 10) / 10 : null
  return {
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    legend: { top: 0, textStyle: { fontSize: 11 } },
    grid: { left: 44, right: 48, top: 32, bottom: 26 },
    xAxis: { type: 'category', data: cats },
    yAxis: [
      { type: 'value', name: '家数', nameTextStyle: { fontSize: 10 } },
      { type: 'value', name: '%', max: 100, nameTextStyle: { fontSize: 10 }, axisLabel: { formatter: '{value}%' } },
    ],
    series: [
      { name: '涨停', type: 'bar', data: [...s.zt, ...pad], itemStyle: { color: '#dc2626', borderRadius: [3, 3, 0, 0] }, barMaxWidth: 14,
        ...(ztMa != null ? { markLine: { silent: true, symbol: 'none', lineStyle: { color: 'rgba(220,38,38,0.4)', type: 'dashed' }, label: { formatter: '10日均值 {c}', fontSize: 10, color: 'rgba(220,38,38,0.85)' }, data: [{ yAxis: ztMa }] } } : {}) },
      { name: '炸板', type: 'bar', data: [...s.zb, ...pad], itemStyle: { color: '#f59e0b', borderRadius: [3, 3, 0, 0] }, barMaxWidth: 14 },
      { name: '封板率', type: 'line', yAxisIndex: 1, data: [...s.seal, ...pad], smooth: true, showSymbol: false, lineStyle: { width: 2 }, itemStyle: { color: '#16a34a' } },
      { name: '首板晋级率', type: 'line', yAxisIndex: 1, data: [...s.promo12, ...pad], smooth: true, connectNulls: false, lineStyle: { width: 1.5, type: 'dashed' }, itemStyle: { color: '#2563eb' } },
      ...(f ? [{
        name: '封板率·预测', type: 'line', yAxisIndex: 1, data: sealFc, smooth: true, showSymbol: true,
        lineStyle: { width: 2, type: 'dashed' }, itemStyle: { color: '#16a34a' },
      }] : []),
    ],
  }
})

const heightOption = computed(() => {
  const s = sentiment.value
  if (!s?.count) return {}
  const f = s.forecast
  const pad = f ? [null, null, null] : []
  const cats = [...s.dates.map(d => d.slice(5)), ...(f ? f.dates : [])]
  const topFc = f
    ? [...Array(s.top.length - 1).fill(null), s.top[s.top.length - 1], ...f.top]
    : []
  const lbFc = f
    ? [...Array(s.lb.length - 1).fill(null), s.lb[s.lb.length - 1], ...f.lb]
    : []
  return {
    tooltip: { trigger: 'axis' },
    legend: { top: 0, textStyle: { fontSize: 11 } },
    grid: { left: 44, right: 20, top: 32, bottom: 26 },
    xAxis: { type: 'category', data: cats },
    yAxis: { type: 'value', minInterval: 1 },
    series: [
      { name: '最高板', type: 'line', step: 'middle', data: [...s.top, ...pad], lineStyle: { width: 2.5, color: '#dc2626' }, itemStyle: { color: '#dc2626' } },
      { name: '连板家数', type: 'line', data: [...s.lb, ...pad], smooth: true, symbol: 'none', lineStyle: { width: 1.5 }, itemStyle: { color: '#7c3aed' }, areaStyle: { color: 'rgba(124, 58, 237, 0.10)' } },
      ...(f ? [
        { name: '最高板·预测', type: 'line', step: 'middle', data: topFc, lineStyle: { width: 2, type: 'dashed', color: '#dc2626' }, itemStyle: { color: '#dc2626' } },
        { name: '连板·预测', type: 'line', data: lbFc, smooth: true, lineStyle: { width: 1.5, type: 'dashed', color: '#7c3aed' }, itemStyle: { color: '#7c3aed' } },
      ] : []),
    ],
  }
})

onMounted(() => {
  loadOverview()
  loadSentiment()   // 情绪阶段卡在任意 Tab 都展示, 挂载即取(本地库, 轻量)
})
</script>

<style scoped>
.lianban-view { padding: 18px 22px; display: flex; flex-direction: column; gap: 14px; max-width: 1400px; margin: 0 auto; }
.head-ctrl { display: flex; align-items: center; gap: 8px; }
.date-input { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-sm); color: var(--text-2); font-size: 12.5px; padding: 5px 8px; }
.btn-sm { padding: 5px 12px; font-size: 12px; }
.src-badge { font-size: 10.5px; font-weight: 700; border-radius: 999px; padding: 3px 10px; letter-spacing: 1px; }
.src-badge.live { color: #fff; background: linear-gradient(135deg, var(--danger), #ea580c); }
.src-badge.archive { color: var(--text-2); background: var(--bg-elevated); border: 1px solid var(--border); }

/* 指标卡 — 顶部语义饰条 */
.cards-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 10px; }
.stat-card { position: relative; overflow: hidden; background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-lg); padding: 12px 14px; transition: transform 0.15s, border-color 0.15s, box-shadow 0.15s; }
.stat-card::before { content: ''; position: absolute; top: 0; left: 0; right: 0; height: 2px; background: var(--tile-accent, transparent); }
.stat-card:hover { transform: translateY(-1px); border-color: var(--border-light); box-shadow: 0 3px 10px rgba(23,32,54,0.08); }
.stat-card.hot { --tile-accent: var(--up); border-color: rgba(220, 38, 38, 0.35); background: linear-gradient(180deg, rgba(220, 38, 38, 0.06), transparent); }
.stat-card.phase-card { --tile-accent: var(--accent); border-color: rgba(37, 99, 235, 0.28); background: linear-gradient(180deg, rgba(37, 99, 235, 0.05), transparent 60%); }
.phase-num { font-size: 19px; letter-spacing: 1px; }
.stat-num { font-size: 22px; font-weight: 800; font-variant-numeric: tabular-nums; line-height: 1.2; }
.stat-label { font-size: 11.5px; color: var(--text-3); margin-top: 3px; }
.up { color: var(--up); }
.down { color: var(--down); }
.warn { color: var(--warning); }

/* 工具栏 */
.toolbar { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.view-tabs { display: flex; align-items: center; gap: 2px; background: rgba(23, 35, 61, 0.06); border: none; border-radius: 10px; padding: 3px; }
.view-tab { display: flex; align-items: center; gap: 6px; padding: 5px 14px; border-radius: 8px; background: transparent; border: none; color: var(--text-2); font-size: 12.5px; font-weight: 600; cursor: pointer; transition: all 0.15s; }
.view-tab:hover { color: var(--text-1); }
.view-tab.active { background: var(--bg-surface); color: var(--text-1); box-shadow: 0 1px 3px rgba(23,35,61,0.14), 0 0 0 1px rgba(23,35,61,0.05); }
.toolbar-right { display: flex; align-items: center; gap: 8px; }
.sort-select { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-sm); color: var(--text-2); font-size: 12.5px; padding: 5px 8px; cursor: pointer; }
.btn-ghost { background: transparent; border: 1px solid var(--border); border-radius: var(--radius-sm); color: var(--text-2); cursor: pointer; }
.btn-ghost:disabled { opacity: 0.5; cursor: wait; }
.text-dim { color: var(--text-3); }
.meta-bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 12.5px; color: var(--text-2); }

/* 状态框 */
.state-box { padding: 40px 16px; text-align: center; color: var(--text-3); font-size: 13px; background: var(--bg-surface); border: 1px dashed var(--border); border-radius: var(--radius-md); }
.state-box.err { color: var(--up); border-color: rgba(220, 38, 38, 0.35); }

/* 断层横幅 */
.gap-banner { font-size: 13px; font-weight: 600; color: var(--up); background: rgba(220, 38, 38, 0.07); border: 1px solid rgba(220, 38, 38, 0.3); border-radius: var(--radius-md); padding: 9px 14px; }
.gap-note { font-weight: 400; color: var(--text-3); font-size: 12px; }

/* 晋级主视角 */
.promo-summary { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.promo-title { font-size: 13.5px; font-weight: 700; color: var(--text-1); }
.promo-big { font-size: 20px; font-weight: 800; font-variant-numeric: tabular-nums; }
.promo-hint { font-size: 11.5px; color: var(--text-3); }
.promo-hint-box { font-size: 12px; color: var(--text-3); background: var(--bg-surface); border: 1px dashed var(--border); border-radius: var(--radius-md); padding: 9px 14px; }

/* 几进几速览条 */
.jj-strip { display: flex; gap: 8px; flex-wrap: wrap; }
.jj-chip { display: inline-flex; align-items: baseline; gap: 6px; font-size: 12px; color: var(--text-2); background: var(--bg-surface); border: 1px solid var(--border); border-radius: 6px; padding: 4px 10px; font-variant-numeric: tabular-nums; }
.jj-chip b { font-size: 12.5px; color: var(--text-1); }
.jj-chip i { font-style: normal; font-weight: 700; }
.jj-chip.hot { border-color: rgba(220, 38, 38, 0.45); background: linear-gradient(180deg, rgba(220, 38, 38, 0.05), transparent); }

/* AI 解读卡 */
.ai-card { background: linear-gradient(180deg, rgba(37, 99, 235, 0.05), var(--bg-surface)); border: 1px solid var(--border); border-radius: var(--radius-md); padding: 10px 14px; display: flex; flex-direction: column; gap: 6px; }
.ai-head { display: flex; align-items: center; gap: 10px; }
.ai-title { font-size: 13px; font-weight: 700; color: var(--accent); }
.ai-time { font-size: 11px; color: var(--text-3); }
.ai-btn { margin-left: auto; }
.ai-text { font-size: 13px; line-height: 1.75; color: var(--text-1); white-space: pre-wrap; }
.ai-loading { font-size: 12.5px; color: var(--text-3); }
.ai-err { font-size: 12.5px; color: var(--up); }
.board-ai { font-size: 12px; line-height: 1.65; color: var(--text-2); background: var(--bg-elevated); border-left: 3px solid var(--accent); border-radius: 4px; padding: 6px 10px; }
.board-ai.dim { color: var(--text-3); }

/* 梯队横排 */
.ladder-strip { display: flex; gap: 10px; overflow-x: auto; padding-bottom: 6px; }
.ladder-col { flex: 0 0 208px; background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-md); padding: 10px; position: relative; }
.ladder-col.hot { border-color: rgba(220, 38, 38, 0.4); }
.ladder-col.new-col { border-style: dashed; }
.ladder-col.gap { border-color: rgba(220, 38, 38, 0.45); }
.gap-tag { position: absolute; top: -9px; left: 10px; font-size: 10px; font-weight: 700; color: #fff; background: var(--danger); border-radius: 3px; padding: 1px 6px; letter-spacing: 2px; }
.ladder-head { display: flex; align-items: baseline; gap: 6px; margin-bottom: 8px; }
.ladder-h { font-size: 15px; font-weight: 800; color: var(--text-1); }
.ladder-h.top { color: var(--up); font-size: 17px; }
.ladder-cnt { font-size: 11.5px; color: var(--text-3); }
.ladder-body { display: flex; flex-direction: column; gap: 4px; max-height: 420px; overflow-y: auto; }
.stock-chip { display: flex; align-items: baseline; gap: 5px; padding: 4px 7px; border-radius: 5px; background: var(--bg-elevated); cursor: pointer; font-size: 12px; }
.stock-chip:hover { outline: 1px solid var(--border); }
.chip-name { flex: 0 1 auto; min-width: 0; font-weight: 600; color: var(--text-1); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.chip-pct { font-size: 11px; font-variant-numeric: tabular-nums; margin-left: auto; }
.chip-tag { font-size: 10px; color: var(--text-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 56px; }
.oc-badge { flex: 0 0 auto; font-size: 10px; font-weight: 700; border-radius: 3px; padding: 1px 5px; }
.oc-badge.advance { color: #fff; background: var(--danger); }
.oc-badge.zhaban { color: #92400e; background: rgba(217, 119, 6, 0.18); }
.oc-badge.break { color: var(--text-3); background: var(--bg-elevated); }
.oc-badge.shift { color: var(--text-2); background: var(--bg-elevated); border: 1px dashed var(--border); }

/* 炸板行 */
.zb-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.zb-label { font-size: 12px; font-weight: 700; color: var(--warning); }
.zb-chip { font-size: 11.5px; color: var(--text-2); background: var(--bg-surface); border: 1px dashed rgba(217, 119, 6, 0.5); border-radius: 5px; padding: 2px 8px; cursor: pointer; }
.zb-chip i { font-style: normal; margin-left: 4px; font-size: 10.5px; color: var(--text-3); }
.zb-chip:hover { color: var(--text-1); }

/* 表格(板块展开) */
.data-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.data-table th { text-align: left; color: var(--text-3); font-weight: 500; font-size: 11.5px; padding: 6px 10px; border-bottom: 1px solid var(--border); }
.data-table td { padding: 6px 10px; border-bottom: 1px solid var(--border); color: var(--text-2); }
.data-table tr:hover td { background: var(--bg-hover); }
.data-table tr:last-child td { border-bottom: none; }
.strong { font-weight: 700; color: var(--text-1); }
.mono { font-variant-numeric: tabular-nums; }
.grade { font-size: 11px; font-weight: 700; border-radius: 3px; padding: 1px 7px; }
.grade.强 { color: #fff; background: var(--danger); }
.grade.中 { color: #92400e; background: rgba(217, 119, 6, 0.18); }
.grade.弱 { color: var(--text-3); background: var(--bg-elevated); }

/* 板块梯队 */
.sector-list { display: flex; flex-direction: column; gap: 10px; }
.board-card { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-md); padding: 12px 14px; cursor: pointer; display: flex; flex-direction: column; gap: 8px; }
.board-card:hover { border-color: var(--text-3); }
.board-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.h-badge { font-size: 12px; font-weight: 800; color: var(--text-2); background: var(--bg-elevated); border: 1px solid var(--border); border-radius: 6px; padding: 2px 9px; font-variant-numeric: tabular-nums; }
.h-badge.top { color: #fff; background: linear-gradient(135deg, var(--danger), #ea580c); border: none; }
.board-name { font-size: 14.5px; font-weight: 700; color: var(--text-1); }
.board-meta { font-size: 11.5px; color: var(--text-3); }
.expand-mark { margin-left: auto; font-size: 11px; color: var(--text-3); }
.board-ladder { display: flex; gap: 5px; flex-wrap: wrap; }
.dist-chip { font-size: 11px; color: var(--text-2); background: var(--bg-elevated); border-radius: 4px; padding: 2px 7px; font-variant-numeric: tabular-nums; }
.dist-chip.hot { color: var(--up); font-weight: 700; }
.leader-line { display: flex; align-items: baseline; gap: 8px; font-size: 12.5px; flex-wrap: wrap; }
.ll-label { font-size: 11px; color: var(--text-3); letter-spacing: 2px; }
.ll-name { font-weight: 700; color: var(--up); cursor: pointer; }
.ll-name:hover { text-decoration: underline; }
.ll-meta { color: var(--text-2); font-variant-numeric: tabular-nums; }
.ll-tag { font-size: 11px; color: var(--text-3); }
.promo-line { display: flex; align-items: baseline; gap: 8px; font-size: 12px; flex-wrap: wrap; }
.pl-label { font-size: 11px; color: var(--text-3); letter-spacing: 2px; }
.pl-dist { color: var(--text-2); font-variant-numeric: tabular-nums; }
.pl-rate { font-weight: 700; font-variant-numeric: tabular-nums; }
.members { cursor: default; }
.concept-td { max-width: 260px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

/* 情绪周期 + 推演 */
.chart-card { padding: 12px 14px; }
.chart-title { font-size: 13px; font-weight: 700; color: var(--text-1); margin-bottom: 6px; }
.chart { width: 100%; }
.chart.main { height: 330px; }
.chart.sub { height: 190px; }
.fc-hero { display: flex; flex-direction: column; gap: 10px; background: linear-gradient(180deg, color-mix(in srgb, var(--danger) 3%, var(--bg-surface)), var(--bg-surface)); }
.fc-hero-title { font-size: 13.5px; font-weight: 700; color: var(--text-1); }
.fc-hero-sub { font-size: 11px; font-weight: 400; color: var(--text-3); margin-left: 8px; }
.fc-days { display: flex; align-items: stretch; gap: 8px; flex-wrap: wrap; }
.day-card { flex: 1 1 148px; min-width: 138px; border-radius: var(--radius-md); padding: 10px 12px; display: flex; flex-direction: column; gap: 8px; background: var(--bg-elevated); border: 1px solid var(--border); border-left: 3px solid var(--text-3); transition: transform 0.15s, box-shadow 0.15s; }
.day-card:hover { transform: translateY(-2px); box-shadow: 0 3px 10px rgba(15, 23, 42, 0.10); }
.day-card.actual { background: var(--bg-surface); border-style: solid; box-shadow: 0 1px 6px rgba(15, 23, 42, 0.08); }
.day-card.fcast { border-style: dashed; border-left-style: solid; }
.dc-date { font-size: 11px; color: var(--text-3); font-variant-numeric: tabular-nums; }
.dc-phase { align-self: flex-start; font-size: 13px; font-weight: 800; border-radius: 999px; padding: 3px 12px; }
.dc-nums { display: grid; grid-template-columns: 1fr 1fr; gap: 3px 12px; }
.dc-nums span { display: flex; justify-content: space-between; align-items: baseline; font-size: 12px; }
.dc-nums i { font-style: normal; color: var(--text-3); font-size: 10.5px; }
.dc-nums b { font-weight: 700; color: var(--text-1); font-variant-numeric: tabular-nums; }
.dc-nums b.up { color: var(--up); }
.fc-arrow { align-self: center; color: var(--text-3); font-size: 15px; }
.fc-meta { display: flex; flex-direction: column; gap: 2px; font-size: 11.5px; color: var(--text-3); }
.p-hot { color: #fff; background: var(--danger); }
.p-ferment { color: #fff; background: #ea580c; }
.p-warm { color: #fff; background: var(--success); }
.p-ebb { color: var(--border-light); background: var(--text-3); }
.p-ice { color: #fff; background: var(--accent); }
.p-split { color: #fff; background: #7c3aed; }
.p-flat { color: var(--text-2); background: var(--bg-elevated); }

@media (max-width: 768px) {
  .lianban-view { padding: 12px; }
  .head-ctrl { width: 100%; }
}
</style>
