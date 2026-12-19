<template>
  <div class="mo-page">
    <!-- ── Hero: 综合温度 + 今日看点 ── -->
    <div class="card hero">
      <div class="hero-left">
        <div class="gauge-wrap">
          <svg viewBox="0 0 200 112" class="gauge">
            <path d="M 18 102 A 82 82 0 0 1 182 102" fill="none" stroke="var(--border)" stroke-width="14" stroke-linecap="round"/>
            <path d="M 18 102 A 82 82 0 0 1 182 102" fill="none" :stroke="scoreColor" stroke-width="14" stroke-linecap="round"
                  :stroke-dasharray="GAUGE_LEN" :stroke-dashoffset="GAUGE_LEN * (1 - (score ?? 0) / 100)" class="gauge-fill"/>
          </svg>
          <div class="gauge-center">
            <div class="gauge-num">{{ score ?? '—' }}</div>
            <div class="gauge-label" :style="{ color: scoreColor }">{{ label || (loading ? '加载中' : '暂不可用') }}</div>
          </div>
        </div>
        <div class="hero-meta">
          <div class="hero-headline">{{ loadFailed ? '加载失败，请刷新重试' : headline || '聚合各模块数据中…' }}</div>
          <div class="hero-sub">
            <span>{{ date }}</span>
            <span v-if="ov?.coverage_pct < 100" class="warn-chip">有效权重 {{ ov.coverage_pct }}% · {{ ov.coverage_pct < 50 ? '不足一半，暂停综合评分' : '仅按有效项加权' }}</span>
            <span v-if="staleSources" class="warn-chip">{{ staleSources }} 项数据源未就绪</span>
            <button class="mini-btn" @click="load(true)" :disabled="loading">{{ loading ? '刷新中…' : '刷新' }}</button>
          </div>
        </div>
      </div>
      <div class="hero-watch">
        <div class="watch-title">今日要看什么</div>
        <div v-for="(w, i) in watch" :key="i" class="watch-item" :class="'lv-' + w.level" @click="go(w.link)">
          <span class="watch-dot"></span>{{ w.text }}
        </div>
        <div v-if="!watch.length && !loading" class="watch-item lv-info"><span class="watch-dot"></span>暂无提示</div>
      </div>
    </div>

    <!-- ── 指数横排 ── -->
    <div class="idx-row" v-if="indices.length">
      <div v-for="ix in indices" :key="ix.code" class="card idx-card">
        <div class="idx-name">{{ ix.name }}</div>
        <div class="idx-price" :class="chgCls(ix.change_pct)">{{ fmtPrice(ix.price) }}</div>
        <div class="idx-chg" :class="chgCls(ix.change_pct)">{{ fmtPct(ix.change_pct) }}</div>
      </div>
    </div>

    <!-- ── 六维评分 ── -->
    <div class="card subs-card">
      <div class="card-title">六维评分 <span class="title-note">加权合成综合温度 · 点行进对应模块</span></div>
      <div v-for="s in subList" :key="s.key" class="sub-row" @click="go(s.link)">
        <div class="sub-name">
          {{ s.label }}
          <span class="sub-w">{{ Math.round(s.weight * 100) }}%</span>
          <span class="q" @click.stop="toggleRead(s.key)" :title="'怎么看'">?</span>
        </div>
        <div class="sub-bar"><div class="sub-fill" :style="{ width: (s.score ?? 0) + '%', background: scoreColorOf(s.score) }"></div>
          <div class="sub-score">{{ s.score ?? '—' }}</div>
        </div>
        <div class="sub-verdict">{{ s.verdict }}</div>
      </div>
      <div v-for="k in expandedReads" :key="'r' + k" class="read-note">{{ subsDetail[k]?.read }}</div>
    </div>

    <!-- ── 指标卡片区 ── -->
    <div class="grid">
      <!-- 情绪面 -->
      <div class="card blk">
        <div class="card-title">情绪面 <router-link class="goto" to="/lianban">连板聚焦 →</router-link></div>
        <div class="kv"><span>情绪阶段 {{ sentFc?.base_date }}</span><b :class="phaseCls(phase)">{{ phase || '—' }}</b></div>
        <div class="kv"><span>涨停 / 跌停</span><b><span class="up">{{ cards?.zt_count ?? '—' }}</span> / <span class="down">{{ cards?.dt_count ?? '—' }}</span></b></div>
        <div class="kv"><span>炸板 / 封板率</span><b><span class="warn">{{ cards?.zb_count ?? '—' }}</span> / {{ cards?.seal_rate != null ? cards.seal_rate + '%' : '—' }}</b></div>
        <div class="kv"><span>最高板 / 连板家数</span><b>{{ cards?.top_height ?? '—' }} 板 / {{ cards?.lb_count ?? '—' }}</b></div>
        <div v-if="sentFc" class="fc-strip">
          三日推演: <b>{{ sentFc.phase_now }}</b>
          <span v-for="(p, i) in sentFc.phases" :key="i" class="fc-arrow">{{ sentFc.dates?.[i] }} <b :class="phaseCls(p)">{{ p }}</b></span>
        </div>
        <div v-if="phaseAbility" class="ab-box">
          <div class="ab-head">
            阶段能力指引
            <span v-if="phaseAbility.effective !== phaseAbility.phase" class="ab-eff">按「{{ phaseAbility.effective }}」档执行</span>
          </div>
          <div class="ab-row"><span class="ab-k">核心能力</span>
            <span v-for="c in phaseAbility.core" :key="c" class="ab-tag">{{ c }}</span>
          </div>
          <div class="ab-row"><span class="ab-k">仓位</span><span>{{ phaseAbility.position }}</span></div>
          <div class="ab-row"><span class="ab-k">该做什么</span><span>{{ phaseAbility.action }}</span></div>
          <div class="ab-row ab-avoid"><span class="ab-k">最忌</span><span>{{ phaseAbility.avoid }}</span></div>
          <div class="ab-row"><span class="ab-k">重点盯</span><span>{{ phaseAbility.watch }}</span></div>
          <div class="ab-row"><span class="ab-k">重点看</span>
            <span v-for="t in phaseAbility.tabs" :key="t.path" class="ab-tab" :title="t.why" @click="go(t.path)">
              {{ t.label }}<i>›</i>
            </span>
          </div>
          <div v-for="t in phaseAbility.tabs" :key="'w' + t.path" class="ab-why">· {{ t.label }}: {{ t.why }}</div>
          <div v-for="(n, i) in phaseAbility.notes" :key="'n' + i" class="ab-note">⚠ {{ n }}</div>
        </div>
        <div class="read-inline">怎么看: 冰点→回暖→发酵→高潮→退潮; 封板率>75%强、<60%弱; 首板晋级率是回暖领先指标。</div>
      </div>

      <!-- 宽度 -->
      <div class="card blk">
        <div class="card-title">市场宽度 <router-link class="goto" to="/market-hub">市场总览 →</router-link></div>
        <div class="bd-bar">
          <div class="bd-up" :style="{ flex: breadth?.up_count || 0.001 }">{{ breadth?.up_count ?? '—' }} 涨</div>
          <div class="bd-flat" :style="{ flex: breadth?.flat_count || 0.001 }">{{ breadth?.flat_count ?? '—' }}</div>
          <div class="bd-down" :style="{ flex: breadth?.down_count || 0.001 }">{{ breadth?.down_count ?? '—' }} 跌</div>
        </div>
        <div class="kv"><span>涨跌比</span><b>{{ breadth?.advance_decline_ratio ?? '—' }}</b></div>
        <div class="kv"><span>涨停 / 跌停家数</span><b><span class="up">{{ breadth?.limit_up ?? '—' }}</span> / <span class="down">{{ breadth?.limit_down ?? '—' }}</span></b></div>
        <div class="read-inline">怎么看: 涨跌比>2 普涨、<0.7 普跌; 跌停多于涨停是强风险信号。</div>
      </div>

      <!-- 量能 -->
      <div class="card blk">
        <div class="card-title">量能 <router-link class="goto" to="/market-hub">市场总览 →</router-link></div>
        <div class="kv"><span>量价风险</span><b>{{ volRisk?.label || '—' }}</b></div>
        <div class="kv"><span>量比(vs 5日均量)</span><b>{{ volRisk?.ratio ?? '—' }}</b></div>
        <div class="kv"><span>两市成交额</span><b>{{ volRisk?.today_amount_yi != null ? volRisk.today_amount_yi + ' 亿' : '—' }}</b></div>
        <div class="kv"><span>预估全天 / 较昨日</span><b>{{ volRisk?.expected_yi != null ? volRisk.expected_yi + ' 亿' : '—' }}
          <span v-if="volRisk?.vs_prev_pct != null" :class="chgCls(volRisk.vs_prev_pct)">{{ volRisk.vs_prev_pct > 0 ? '+' : '' }}{{ volRisk.vs_prev_pct }}%</span></b></div>
        <div class="read-inline">怎么看: 量比 1.0-1.3 温和放量最健康; <0.8 缩量观望; >1.5 巨量, 涨为确认跌为出货。</div>
      </div>

      <!-- 资金面 -->
      <div class="card blk">
        <div class="card-title">资金面 <router-link class="goto" to="/national-team">国家队动向 →</router-link></div>
        <div class="kv"><span>宽基ETF今日净流入</span><b :class="numCls(etfTotal?.net_in_yi)">{{ fmtYi(etfTotal?.net_in_yi) }}</b></div>
        <div class="kv"><span>近5日净流入</span><b :class="numCls(etfTotal?.net_in_5d_yi)">{{ fmtYi(etfTotal?.net_in_5d_yi) }}</b></div>
        <div class="kv"><span>连续同向</span><b>{{ etfTotal?.streak_days ?? '—' }} 天</b></div>
        <div class="kv"><span>南向资金净流入</span><b :class="numCls(southNet)">{{ fmtYi(southNet) }}</b></div>
        <div class="read-inline">怎么看: 宽基ETF份额净变动=国家队护盘痕迹(日频); 北向已停披露。两融增速代表杠杆资金进取度。</div>
      </div>

      <!-- 趋势 -->
      <div class="card blk">
        <div class="card-title">趋势预测 <router-link class="goto" to="/trend">趋势预测 →</router-link></div>
        <div v-for="t in trendIndex" :key="t.code" class="kv">
          <span>{{ t.name }}</span>
          <b>{{ t.direction }}
            <span v-if="t.conf != null" class="muted">置信{{ confPct(t.conf) }}</span>
            <span v-if="t.change_pct != null" :class="chgCls(t.change_pct)">{{ fmtPct(t.change_pct) }}</span>
          </b>
        </div>
        <div v-if="trendSectors.bull?.length" class="fc-strip">看多板块: <b v-for="s in trendSectors.bull" :key="s.name" class="up">{{ s.name }} </b></div>
        <div v-if="trendSectors.bear?.length" class="fc-strip">看空板块: <b v-for="s in trendSectors.bear" :key="s.name" class="down">{{ s.name }} </b></div>
        <div class="read-inline">怎么看: 三维度(技术/情绪/信息)合成, 每日16:30结算。看方向更要看置信度与维度一致性。</div>
      </div>

      <!-- 舆情 -->
      <div class="card blk">
        <div class="card-title">舆情三主体 <router-link class="goto" to="/sentiment-monitor">舆情监测 →</router-link></div>
        <div class="kv"><span>散户(股吧)</span><b :class="netCls(narr?.retail?.net)">{{ fmtNet(narr?.retail?.net) }}</b></div>
        <div class="kv"><span>机构(研报/星球)</span><b :class="netCls(narr?.institution?.net)">{{ fmtNet(narr?.institution?.net) }}</b></div>
        <div class="kv"><span>自媒体</span><b :class="netCls(narr?.media?.net)">{{ fmtNet(narr?.media?.net) }}</b></div>
        <div class="read-inline">怎么看: 净情感 0=中性。机构升散户降常见于磨底; 三主体齐降警惕系统性转弱。</div>
      </div>

      <!-- 隔夜外盘 -->
      <div class="card blk">
        <div class="card-title">隔夜美股板块 <router-link class="goto" to="/us-map">美股映射 →</router-link></div>
        <div class="kv" v-for="s in usTop" :key="'t' + s.etf"><span>{{ s.name }}</span><b :class="chgCls(s.change_pct)">{{ fmtPct(s.change_pct) }}</b></div>
        <div class="kv" v-for="s in usBottom" :key="'b' + s.etf"><span>{{ s.name }}</span><b :class="chgCls(s.change_pct)">{{ fmtPct(s.change_pct) }}</b></div>
        <div class="read-inline">怎么看: 美股板块ETF领先映射A股对应产业链的开盘情绪(黄金/科技/能源等)。</div>
      </div>

      <!-- 日历 + 量化 -->
      <div class="card blk">
        <div class="card-title">近期日程 / 量化管线 <router-link class="goto" to="/quant">量化决策 →</router-link></div>
        <div class="kv" v-for="(e, i) in macroList" :key="'m' + i"><span class="muted">{{ e.date }}</span><b class="cal-title">{{ e.title }}</b></div>
        <div class="kv"><span>今日量化候选</span><b>{{ quant.n_candidates ?? '—' }} 只 <span class="muted">({{ quantStageText }})</span></b></div>
        <div class="read-inline">怎么看: 大事件日(数据发布/议息)前波动放大; 量化候选 15:30 收盘后更新, 次日消费。</div>
      </div>
    </div>

    <!-- ── AI 解读 ── -->
    <div class="card ai-card">
      <div class="card-title">AI 综合解读
        <span class="title-note">基于上面全部数字的一次性总结 · 30 分钟缓存</span>
        <button class="mini-btn" @click="loadAi(true)" :disabled="aiLoading">{{ aiLoading ? '生成中…' : (ai ? '重新生成' : '生成解读') }}</button>
      </div>
      <div v-if="aiError" class="ai-err">{{ aiError }}</div>
      <div v-if="ai" class="ai-overall">{{ ai.overall }}</div>
      <div v-if="ai?.watch?.length" class="ai-watch">
        <div v-for="(w, i) in ai.watch" :key="i" class="ai-watch-item">
          <b>{{ w.indicator }}</b>: {{ w.why }}<span v-if="w.hint" class="muted"> → {{ w.hint }}</span>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import axios from 'axios'

const router = useRouter()
const GAUGE_LEN = 258

const ov = ref(null)
const loading = ref(false)
const ai = ref(null)
const aiLoading = ref(false)
const aiError = ref('')
const expandedReads = ref([])

const loadFailed = ref(false)
const score = computed(() => ov.value?.score)
const label = computed(() => ov.value?.label)
const headline = computed(() => ov.value?.headline)
const date = computed(() => ov.value?.date)
const watch = computed(() => ov.value?.watch || [])
const subsDetail = computed(() => ov.value?.subs_detail || {})
const subList = computed(() => {
  const subs = ov.value?.subs || {}
  return ['emotion', 'breadth', 'volume', 'money', 'trend', 'narrative']
    .map(k => subs[k]).filter(Boolean)
})
const staleSources = computed(() => {
  const s = ov.value?.sources_ok || {}
  return Object.values(s).filter(v => !v).length || 0
})
const indices = computed(() => ov.value?.sections?.indices || [])
const breadth = computed(() => ov.value?.sections?.breadth)
const volRisk = computed(() => ov.value?.sections?.volume_risk)
const cards = computed(() => ov.value?.sections?.lianban_cards)
const phase = computed(() => ov.value?.sections?.lianban_phase)
const phaseAbility = computed(() => ov.value?.phase_ability)
const sentFc = computed(() => ov.value?.sections?.sentiment_forecast)
const etfTotal = computed(() => ov.value?.sections?.etf_total)
const southNet = computed(() => ov.value?.sections?.south_net)
const trendIndex = computed(() => ov.value?.sections?.trend_index || [])
const trendSectors = computed(() => ov.value?.sections?.trend_sectors || {})
const narr = computed(() => ov.value?.sections?.narrative)
const usTop = computed(() => ov.value?.sections?.us_sectors?.top || [])
const usBottom = computed(() => ov.value?.sections?.us_sectors?.bottom || [])
const macroList = computed(() => ov.value?.sections?.macro_timeline || [])
const quant = computed(() => ov.value?.sections?.quant || {})
const quantStageText = computed(() => {
  const st = quant.value?.status
  return st === 'pending' ? '待跑' : (st || '—')
})

const scoreColor = computed(() => scoreColorOf(score.value))

function scoreColorOf(v) {
  if (v == null) return 'var(--text-3)'
  if (v < 25) return '#3b82f6'
  if (v < 40) return '#64748b'
  if (v < 60) return '#d97706'
  if (v < 75) return '#ea580c'
  return '#dc2626'
}
function phaseCls(p) {
  return { '高潮': 'up', '发酵': 'up', '回暖': 'warn', '分化': '', '退潮': 'down', '冰点': 'ice' }[p] || ''
}
function chgCls(v) {
  if (v == null || v === 0) return ''
  return v > 0 ? 'up' : 'down'
}
function numCls(v) {
  if (v == null || v === 0) return ''
  return v > 0 ? 'up' : 'down'
}
function netCls(v) {
  if (v == null) return ''
  return v > 3 ? 'up' : (v < -3 ? 'down' : '')
}
function fmtPct(v) {
  if (v == null) return '—'
  return `${v > 0 ? '+' : ''}${Number(v).toFixed(2)}%`
}
function fmtPrice(v) {
  return v == null ? '—' : Number(v).toFixed(2)
}
function fmtYi(v) {
  if (v == null) return '—'
  return `${v > 0 ? '+' : ''}${Number(v).toFixed(1)} 亿`
}
function fmtNet(v) {
  if (v == null) return '—'
  return `${v > 0 ? '+' : ''}${Number(v).toFixed(1)}%`
}
function confPct(c) {
  const n = c <= 1 ? Math.round(c * 100) : Math.round(c)
  return `${n}%`
}
function toggleRead(key) {
  const i = expandedReads.value.indexOf(key)
  if (i >= 0) expandedReads.value.splice(i, 1)
  else expandedReads.value.push(key)
}
function go(link) {
  if (link) router.push(link)
}

async function load(refresh = false) {
  loading.value = true
  loadFailed.value = false
  try {
    const r = await axios.get('/api/market-overview', { params: refresh ? { refresh: true } : {} })
    ov.value = r.data
  } catch (e) {
    loadFailed.value = true
    ov.value = null
    console.warn('market-overview 加载失败', e)
  } finally {
    loading.value = false
  }
}
async function loadAi(refresh = false) {
  aiLoading.value = true
  aiError.value = ''
  try {
    const r = await axios.get('/api/market-overview/ai-brief', { params: refresh ? { refresh: true } : {} })
    if (r.data?.status === 'ok') ai.value = r.data
    else aiError.value = r.data?.detail || '生成失败, 请稍后重试'
  } catch (e) {
    aiError.value = 'AI 调用失败, 请稍后重试'
  } finally {
    aiLoading.value = false
  }
}

onMounted(() => load(false))
</script>

<style scoped>
.mo-page { display: flex; flex-direction: column; gap: 14px; max-width: 1280px; margin: 0 auto; padding: 18px 22px 24px; }

/* hero */
.hero { display: flex; gap: 24px; padding: 18px 22px; align-items: stretch; flex-wrap: wrap; }
.hero-left { display: flex; gap: 18px; align-items: center; flex: 1 1 380px; }
.gauge-wrap { position: relative; width: 190px; flex: none; }
.gauge { width: 100%; }
.gauge-fill { transition: stroke-dashoffset 0.6s ease; }
.gauge-center { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; padding-top: 12px; }
.gauge-num { font-size: 40px; font-weight: 700; line-height: 1; color: var(--text-1); }
.gauge-label { font-size: 14px; font-weight: 600; margin-top: 4px; }
.hero-meta { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.hero-headline { font-size: 15px; line-height: 1.55; color: var(--text-1); font-weight: 500; }
.hero-sub { display: flex; gap: 10px; align-items: center; color: var(--text-3); font-size: 12px; flex-wrap: wrap; }
.warn-chip { color: var(--warning); background: rgba(217, 119, 6, 0.1); border-radius: 10px; padding: 1px 8px; }
.hero-watch { flex: 1 1 320px; border-left: 1px solid var(--border); padding-left: 20px; display: flex; flex-direction: column; gap: 7px; justify-content: center; }
.watch-title { font-size: 10.5px; font-weight: 700; color: var(--text-3); letter-spacing: 0.14em; margin-bottom: 4px; display: flex; align-items: center; gap: 8px; }
.watch-title::after { content: ''; flex: 1; height: 1px; background: linear-gradient(90deg, var(--border), transparent); }
.watch-item { font-size: 13px; line-height: 1.5; display: flex; gap: 8px; align-items: baseline; cursor: pointer; color: var(--text-1); }
.watch-item:hover { text-decoration: underline; }
.watch-dot { width: 7px; height: 7px; border-radius: 50%; flex: none; position: relative; top: -1px; }
.lv-risk .watch-dot { background: var(--danger); }
.lv-warn .watch-dot { background: var(--warning); }
.lv-info .watch-dot { background: #3b82f6; }

/* indices */
.idx-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 10px; }
.idx-card { padding: 10px 14px; text-align: center; }
.idx-name { font-size: 12px; color: var(--text-3); }
.idx-price { font-size: 20px; font-weight: 700; margin-top: 2px; }
.idx-chg { font-size: 12px; margin-top: 2px; }

/* subs */
.subs-card { padding: 14px 20px; }
.card-title { font-size: 14px; font-weight: 700; color: var(--text-1); margin-bottom: 10px; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.title-note { font-size: 12px; font-weight: 400; color: var(--text-3); }
.sub-row { display: grid; grid-template-columns: 150px 1fr 1.6fr; gap: 12px; align-items: center; padding: 6px 0; cursor: pointer; }
.sub-row:hover { background: var(--bg-hover); border-radius: 8px; }
.sub-name { font-size: 13px; color: var(--text-1); display: flex; align-items: center; gap: 6px; }
.sub-w { font-size: 11px; color: var(--text-3); }
.q { width: 15px; height: 15px; border-radius: 50%; background: var(--bg-active); color: var(--text-3); font-size: 11px; display: inline-flex; align-items: center; justify-content: center; cursor: help; }
.sub-bar { position: relative; height: 8px; background: var(--bg-active); border-radius: 4px; }
.sub-fill { height: 100%; border-radius: 4px; transition: width 0.5s ease; }
.sub-score { position: absolute; right: -2px; top: -18px; font-size: 12px; font-weight: 700; color: var(--text-2); }
.sub-verdict { font-size: 12px; color: var(--text-2); line-height: 1.4; }
.read-note { font-size: 12px; color: var(--text-3); background: var(--accent-dim); border-radius: 8px; padding: 8px 12px; margin: 4px 0; line-height: 1.5; }

/* grid blocks */
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(330px, 1fr)); gap: 12px; }
.blk { padding: 14px 18px; }
.goto { font-size: 12px; font-weight: 400; color: var(--accent); margin-left: auto; text-decoration: none; }
.goto:hover { text-decoration: underline; }
.kv { display: flex; justify-content: space-between; gap: 10px; padding: 4px 0; font-size: 13px; color: var(--text-2); border-bottom: 1px dashed var(--border); }
.kv:last-of-type { border-bottom: none; }
.kv b { color: var(--text-1); font-weight: 600; display: flex; gap: 8px; align-items: baseline; }
.kv .cal-title { font-weight: 500; text-align: right; font-size: 12.5px; }
.read-inline { font-size: 11.5px; color: var(--text-3); margin-top: 8px; line-height: 1.5; }
.muted { color: var(--text-3); font-size: 12px; font-weight: 400; }
.up { color: var(--up); }
.down { color: var(--down); }
.warn { color: var(--warning); }
.ice { color: #3b82f6; }

.bd-bar { display: flex; height: 22px; border-radius: 6px; overflow: hidden; margin: 8px 0; font-size: 11.5px; color: #fff; }
.bd-up { background: var(--up); display: flex; align-items: center; justify-content: center; min-width: 30px; padding: 0 4px; }
.bd-flat { background: var(--text-3); display: flex; align-items: center; justify-content: center; min-width: 18px; padding: 0 4px; }
.bd-down { background: var(--down); display: flex; align-items: center; justify-content: center; min-width: 30px; padding: 0 4px; }

.fc-strip { font-size: 12.5px; color: var(--text-2); margin-top: 8px; display: flex; gap: 8px; flex-wrap: wrap; align-items: baseline; }
.fc-arrow::before { content: '→'; color: var(--text-3); margin-right: 4px; }

.ab-box { margin-top: 10px; background: var(--accent-dim); border-radius: 10px; padding: 10px 12px; display: flex; flex-direction: column; gap: 5px; }
.ab-head { font-size: 12.5px; font-weight: 700; color: var(--text-1); display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.ab-eff { font-size: 11px; font-weight: 600; color: var(--warning); background: rgba(217, 119, 6, 0.12); border-radius: 8px; padding: 1px 8px; }
.ab-row { font-size: 12px; color: var(--text-2); line-height: 1.5; display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; }
.ab-k { flex: none; font-size: 11px; color: var(--text-3); width: 52px; text-align: justify; text-align-last: justify; }
.ab-tag { background: var(--bg-elevated); border: 1px solid var(--border-light); color: var(--text-1); border-radius: 8px; padding: 0 8px; font-size: 11.5px; font-weight: 600; }
.ab-avoid span:last-child { color: var(--down); }
.ab-note { font-size: 11.5px; color: var(--warning); line-height: 1.5; }
.ab-tab { background: var(--bg-elevated); border: 1px solid var(--accent); color: var(--accent); border-radius: 8px; padding: 0 8px; font-size: 11.5px; font-weight: 600; cursor: pointer; display: inline-flex; align-items: center; gap: 3px; }
.ab-tab:hover { background: var(--accent-dim); }
.ab-tab i { font-style: normal; opacity: 0.6; }
.ab-why { font-size: 11px; color: var(--text-3); line-height: 1.5; padding-left: 60px; }

/* AI */
.ai-card { padding: 14px 20px; }
.mini-btn { border: 1px solid var(--border-light); background: var(--bg-elevated); color: var(--text-1); border-radius: 8px; padding: 4px 12px; font-size: 12px; cursor: pointer; }
.mini-btn:hover { border-color: var(--accent); color: var(--accent); }
.mini-btn:disabled { opacity: 0.5; cursor: default; }
.ai-err { color: var(--warning); font-size: 13px; }
.ai-overall { font-size: 14px; line-height: 1.7; color: var(--text-1); background: var(--accent-dim); border-radius: 10px; padding: 12px 14px; }
.ai-watch { margin-top: 10px; display: flex; flex-direction: column; gap: 6px; }
.ai-watch-item { font-size: 13px; line-height: 1.55; color: var(--text-2); padding-left: 14px; position: relative; }
.ai-watch-item::before { content: '▸'; position: absolute; left: 0; color: var(--accent); }

@media (max-width: 900px) {
  .hero-watch { border-left: none; padding-left: 0; }
  .sub-row { grid-template-columns: 110px 1fr; }
  .sub-verdict { grid-column: 1 / -1; padding-left: 2px; }
}
</style>
