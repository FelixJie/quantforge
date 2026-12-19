<template>
  <div class="um-view">
    <div class="um-head">
      <div class="um-head-left">
        <h2>美股映射 <span class="qf-en">US Map</span></h2>
        <div class="um-meta" v-if="metaAsOf">
          美股交易日 {{ metaAsOf || '未知' }}
          <span v-if="metaLive" class="um-live">· 盘中实时</span>
          <span v-else>· 已收盘</span>
          · {{ view === 'sector' ? '点击左侧板块查看 A 股映射' : '点击左侧美股龙头查看 A 股映射个股' }}
        </div>
      </div>
      <div class="um-head-right">
        <div class="um-toggle">
          <button :class="{ on: view === 'sector' }" @click="switchView('sector')">板块映射</button>
          <button :class="{ on: view === 'stock' }" @click="switchView('stock')">个股映射</button>
        </div>
        <button class="btn" @click="reload" :disabled="loadingSectors || loadingStocks">
          {{ loadingSectors || loadingStocks ? '刷新中…' : '刷新' }}
        </button>
      </div>
    </div>
    <p class="um-note">板块映射：美股 GICS 大行业 + 27 个主题 ETF（黄金/铜/白银/半导体/铀/锂/中概互联/生科/软件/AI/云计算/机器人/网安/稀土/油服/天然气/清洁能源/光伏/风电/电网/房屋建筑/基建/运输/钢铁/农业/游戏/基因编辑）上一交易日表现 -> A 股板块与个股，每张板块卡附映射理由；个股映射：47 张美股龙头卡（英伟达/博通/苹果/特斯拉/礼来/军工/商业航天/稳定币/维谛/伊顿/GE Vernova/EDA 双雄/美铝/网安双雄…）-> A 股核心映射个股（带映射关系）+ 对应板块全量成分。隔夜领涨的美股方向，往往带动 A 股同产业链次日的联动。</p>

    <div v-if="sectorError && view === 'sector'" class="um-error">⚠ {{ sectorError }}</div>

    <div class="um-layout" v-if="view === 'sector' && sectors.length">
      <!-- 左：美股板块涨跌榜 -->
      <aside class="um-rank">
        <div class="um-rank-title">美股板块涨跌榜</div>
        <button v-for="s in sectors" :key="s.etf" class="um-rank-row" :class="{ active: s.etf === cur }"
                @click="select(s.etf)">
          <span class="um-rank-bar" :class="chgCls(s.change_pct)"
                :style="{ width: barWidth(s.change_pct) }"></span>
          <span class="um-rank-body">
            <span class="um-rank-name">{{ cnName(s.etf) }}<em v-if="s.group === 'theme'" class="um-rank-tag">主题</em></span>
            <span class="um-rank-code">{{ s.etf }}</span>
          </span>
          <span class="um-rank-pct" :class="chgCls(s.change_pct)">{{ fmtPct(s.change_pct) }}</span>
        </button>
      </aside>

      <!-- 右：选中板块的映射详情 -->
      <section class="um-detail">
        <div v-if="loadingMapping" class="state"><span class="spinner-sm"></span> 加载 A 股映射中…</div>
        <div v-else-if="mappingError" class="um-error">⚠ {{ mappingError }}</div>
        <template v-else-if="mapping">
          <div class="um-us-head">
            <div class="um-us-title">
              <span class="um-us-name">{{ mapping.name }}</span>
              <span class="um-us-etf">{{ mapping.etf }}</span>
              <span class="um-us-pct" :class="chgCls(mapping.us.change_pct)">
                {{ fmtPct(mapping.us.change_pct) }}
              </span>
            </div>
            <p class="um-us-note">{{ mapping.note }}</p>
          </div>

          <!-- AI 传导逻辑 -->
          <div class="um-ai" v-if="insight">
            <div class="um-ai-title">🧭 AI 传导逻辑</div>
            <div class="um-ai-summary" v-if="insightData.summary">{{ insightData.summary }}</div>
            <div class="um-ai-block" v-if="curInsight">
              <div class="um-ai-driver" v-if="curInsight.driver"><b>驱动</b> {{ curInsight.driver }}</div>
              <div class="um-ai-chain" v-if="curInsight.chain"><b>传导</b> {{ curInsight.chain }}</div>
            </div>
          </div>
          <div class="um-ai um-ai-pending" v-else-if="insightLoading"><span class="spinner-sm"></span> AI 传导逻辑生成中…</div>
          <div class="um-ai um-ai-pending" v-else-if="insightError">
            <span class="um-ai-err">⚠ {{ insightError }}</span>
            <button class="btn btn-sm" @click="loadInsight" :disabled="insightLoading">重试</button>
          </div>

          <!-- A股映射板块 -->
          <div class="um-boards">
            <div v-for="b in mapping.boards" :key="b.name" class="um-board">
              <div class="um-board-head">
                <span class="um-board-name">{{ b.name }}<em v-if="b.matched_by === 'picks'" class="um-rank-tag">精选</em></span>
                <span class="um-board-pct" :class="chgCls(b.a_change_pct)">{{ fmtPct(b.a_change_pct) }}</span>
                <span class="um-board-meta">{{ b.count }} 只成分 · 领涨 {{ b.leader || '-' }}</span>
                <span class="um-board-reason" v-if="b.reason" :title="b.reason">
                  <b>映射</b> {{ b.reason }}
                </span>
                <span class="um-board-logic" v-if="boardLogic(b.name)" :title="boardLogic(b.name)">
                  {{ boardLogic(b.name) }}
                </span>
              </div>
              <table class="um-stocks">
                <thead>
                  <tr><th>代码</th><th>名称</th><th v-if="hasReasons(b)" class="um-reason">映射关系</th><th class="r">现价</th><th class="r">涨幅</th>
                      <th class="r">成交额</th><th class="r">市值</th><th class="r">PE</th></tr>
                </thead>
                <tbody>
                  <tr v-for="s in b.stocks" :key="s.code" @click="goStock(s.code)">
                    <td class="mono">{{ s.code }}</td>
                    <td>{{ s.name }}</td>
                    <td v-if="hasReasons(b)" class="um-reason">{{ s.reason || '—' }}</td>
                    <td class="r">{{ fmtNum(s.price) }}</td>
                    <td class="r" :class="chgCls(s.change_pct)">{{ fmtPct(s.change_pct) }}</td>
                    <td class="r">{{ fmtYi(s.turnover) }}</td>
                    <td class="r">{{ fmtYi(s.market_cap) }}</td>
                    <td class="r muted">{{ fmtNum(s.pe) }}</td>
                  </tr>
                  <tr v-if="!b.stocks?.length"><td :colspan="hasReasons(b) ? 8 : 7" class="muted um-empty-cell">成分股获取失败</td></tr>
                </tbody>
              </table>
            </div>
          </div>
        </template>
      </section>
    </div>
    <div v-else-if="loadingSectors && view === 'sector'" class="state"><span class="spinner-sm"></span> 加载美股板块行情中…</div>

    <!-- 个股映射：美股龙头 -> A股个股 -->
    <template v-if="view === 'stock'">
      <div v-if="stockError" class="um-error">⚠ {{ stockError }}</div>
      <div class="um-layout" v-if="leaders.length">
        <!-- 左：美股龙头隔夜涨跌榜 -->
        <aside class="um-rank">
          <div class="um-rank-title">美股龙头隔夜涨跌</div>
          <button v-for="l in leaders" :key="l.id" class="um-rank-row" :class="{ active: l.id === curLeaderId }"
                  @click="selectLeader(l.id)">
            <span class="um-rank-bar" :class="chgCls(l.change_pct)"
                  :style="{ width: barWidthLeaders(l.change_pct) }"></span>
            <span class="um-rank-body">
              <span class="um-rank-name">{{ l.name }}<em class="um-rank-tag">{{ l.group }}</em></span>
              <span class="um-rank-code">{{ leaderTickers(l) }}</span>
            </span>
            <span class="um-rank-pct" :class="chgCls(l.change_pct)">{{ fmtPct(l.change_pct) }}</span>
          </button>
        </aside>

        <!-- 右：选中龙头的 A股映射详情 -->
        <section class="um-detail">
          <template v-if="curLeader">
            <div class="um-us-head">
              <div class="um-us-title">
                <span class="um-us-name">{{ curLeader.name }}</span>
                <em class="um-rank-tag">{{ curLeader.group }}</em>
                <span v-for="u in curLeader.us" :key="u.etf" class="um-us-chip">
                  {{ u.etf }} {{ fmtNum(u.close) }}
                  <b :class="chgCls(u.change_pct)">{{ fmtPct(u.change_pct) }}</b>
                </span>
              </div>
              <p class="um-us-note">{{ curLeader.note }}</p>
            </div>

            <div class="um-boards">
            <div class="um-board">
              <div class="um-board-head">
                <span class="um-board-name">核心映射个股</span>
                <span class="um-board-meta">{{ curLeader.a_stocks.length }} 只 · 按映射紧密度排序 · 点击行跳转个股页</span>
              </div>
              <table class="um-stocks">
                <thead>
                  <tr><th>代码</th><th>名称</th><th class="um-reason">映射关系</th><th class="r">现价</th><th class="r">涨幅</th>
                      <th class="r">成交额</th><th class="r">市值</th><th class="r">PE</th></tr>
                </thead>
                <tbody>
                  <tr v-for="s in curLeader.a_stocks" :key="s.code" @click="goStock(s.code)">
                    <td class="mono">{{ s.code }}</td>
                    <td>{{ s.name }}</td>
                    <td class="um-reason">{{ s.reason }}</td>
                    <td class="r">{{ fmtNum(s.price) }}</td>
                    <td class="r" :class="chgCls(s.change_pct)">{{ fmtPct(s.change_pct) }}</td>
                    <td class="r">{{ fmtYi(s.turnover) }}</td>
                    <td class="r">{{ fmtYi(s.market_cap) }}</td>
                    <td class="r muted">{{ fmtNum(s.pe) }}</td>
                  </tr>
                  <tr v-if="!curLeader.a_stocks?.length"><td colspan="8" class="muted um-empty-cell">映射股行情获取失败</td></tr>
                </tbody>
              </table>
            </div>

            <!-- 全量成分板块（特斯拉/苹果概念/国防军工…新浪板块全成分） -->
            <div v-for="b in curLeader.boards || []" :key="b.name" class="um-board">
              <div class="um-board-head">
                <span class="um-board-name">{{ b.name }}</span>
                <span class="um-board-pct" :class="chgCls(b.a_change_pct)">{{ fmtPct(b.a_change_pct) }}</span>
                <span class="um-board-meta">全量成分 {{ b.count }} 只 · 展示前 {{ (b.stocks || []).length || 8 }}（涨幅+成交额综合） · 领涨 {{ b.leader || '-' }}</span>
              </div>
              <table class="um-stocks">
                <thead>
                  <tr><th>代码</th><th>名称</th><th class="r">现价</th><th class="r">涨幅</th>
                      <th class="r">成交额</th><th class="r">市值</th><th class="r">PE</th></tr>
                </thead>
                <tbody>
                  <tr v-for="s in b.stocks" :key="s.code" @click="goStock(s.code)">
                    <td class="mono">{{ s.code }}</td>
                    <td>{{ s.name }}</td>
                    <td class="r">{{ fmtNum(s.price) }}</td>
                    <td class="r" :class="chgCls(s.change_pct)">{{ fmtPct(s.change_pct) }}</td>
                    <td class="r">{{ fmtYi(s.turnover) }}</td>
                    <td class="r">{{ fmtYi(s.market_cap) }}</td>
                    <td class="r muted">{{ fmtNum(s.pe) }}</td>
                  </tr>
                  <tr v-if="!(b.stocks || []).length"><td colspan="7" class="muted um-empty-cell">成分股获取失败</td></tr>
                </tbody>
              </table>
            </div>
            </div>
          </template>
          <div v-else class="state">选择左侧美股龙头查看映射</div>
        </section>
      </div>
      <div v-else-if="loadingStocks" class="state"><span class="spinner-sm"></span> 加载美股龙头行情中…</div>
    </template>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import axios from 'axios'

const router = useRouter()
const sectors = ref([])
const asOf = ref('')
const isLive = ref(false)
const loadingSectors = ref(false)
const sectorError = ref('')

const cur = ref('')
const mapping = ref(null)
const loadingMapping = ref(false)
const mappingError = ref('')

const insight = ref(null)
const insightLoading = ref(false)
const insightError = ref('')

// 个股映射视图状态
const view = ref('sector')
const leaders = ref([])
const stockAsOf = ref('')
const stockIsLive = ref(false)
const loadingStocks = ref(false)
const stockError = ref('')
const curLeaderId = ref('')

const metaAsOf = computed(() => (view.value === 'sector' ? asOf.value : stockAsOf.value))
const metaLive = computed(() => (view.value === 'sector' ? isLive.value : stockIsLive.value))
const curLeader = computed(() => leaders.value.find(l => l.id === curLeaderId.value) || null)

// ETF 代码 -> 中文名（榜单窄列显示中文短名）
const CN_NAMES = {
  XLK: '信息技术', XLC: '通信服务', XLF: '金融', XLE: '能源', XLV: '医疗保健',
  XLY: '可选消费', XLP: '必需消费', XLI: '工业', XLB: '材料', XLU: '公用事业', XLRE: '房地产',
  GDX: '黄金', COPX: '铜', SLV: '白银', SMH: '半导体', URA: '铀/核电', LIT: '锂',
  KWEB: '中概互联', XBI: '生物科技', IGV: '软件', AIQ: '人工智能', SKYY: '云计算',
  BOTZ: '机器人', HACK: '网络安全', REMX: '稀土', OIH: '油服', FCG: '天然气',
  ICLN: '清洁能源', TAN: '光伏', FAN: '风电', GRID: '电网', ITB: '房屋建筑',
  PAVE: '基建', IYT: '运输', SLX: '钢铁', MOO: '农业', ESPO: '游戏电竞', ARKG: '基因编辑',
}
const cnName = etf => CN_NAMES[etf] || etf

const insightData = computed(() => insight.value?.data || {})
const curInsight = computed(() => insightData.value.etfs?.[cur.value] || null)
function boardLogic(name) {
  return curInsight.value?.boards?.[name] || ''
}
// 精选个股卡（matched_by=picks）的成分带映射理由列；新浪全量成分无理由
function hasReasons(b) {
  return (b.stocks || []).some(s => s.reason)
}

function chgCls(v) { return (v ?? 0) > 0 ? 'up' : (v ?? 0) < 0 ? 'down' : '' }
function fmtPct(v) { return v == null || isNaN(v) ? '-' : (v > 0 ? '+' : '') + Number(v).toFixed(2) + '%' }
function fmtNum(v) { return v == null || isNaN(v) ? '-' : Number(v).toFixed(2) }
function fmtYi(v) { // 元 -> 亿
  if (v == null || isNaN(v) || !v) return '-'
  const yi = v / 1e8
  return yi >= 100 ? yi.toFixed(0) + '亿' : yi.toFixed(1) + '亿'
}
function barWidth(v) {
  const maxAbs = Math.max(...sectors.value.map(s => Math.abs(s.change_pct || 0)), 0.01)
  return Math.min(100, Math.abs(v || 0) / maxAbs * 100) + '%'
}
function barWidthLeaders(v) {
  const maxAbs = Math.max(...leaders.value.map(l => Math.abs(l.change_pct || 0)), 0.01)
  return Math.min(100, Math.abs(v || 0) / maxAbs * 100) + '%'
}
function leaderTickers(l) { return (l.us || []).map(u => u.etf).join('·') }
function goStock(code) { if (code) router.push(`/stock/${code}`) }

function switchView(v) {
  view.value = v
  if (v === 'stock' && !leaders.value.length && !loadingStocks.value) loadStocks()
}
function selectLeader(id) { curLeaderId.value = id }

async function loadSectors() {
  loadingSectors.value = true
  sectorError.value = ''
  try {
    const { data } = await axios.get('/api/us-map/sectors')
    sectors.value = data.sectors || []
    asOf.value = data.as_of || ''
    isLive.value = !!data.is_live
    if (sectors.value.length && !cur.value) {
      // 默认选中涨幅最高且为正的板块（全部下跌则选跌幅最小的）
      const pick = sectors.value.find(s => (s.change_pct || 0) > 0) || sectors.value[0]
      await select(pick.etf)
    }
  } catch (e) {
    sectorError.value = '美股板块行情获取失败：' + (e.response?.data?.detail || e.message)
  } finally {
    loadingSectors.value = false
  }
}

async function select(etf) {
  if (cur.value === etf && mapping.value) return
  cur.value = etf
  insight.value = null
  insightError.value = ''
  loadingMapping.value = true
  mappingError.value = ''
  try {
    const { data } = await axios.get('/api/us-map/mapping', { params: { etf, top: 6 } })
    mapping.value = data
    loadInsight()   // 映射到位后懒加载 AI 解读（12h 缓存，通常秒回）
  } catch (e) {
    mapping.value = null
    mappingError.value = 'A 股映射获取失败：' + (e.response?.data?.detail || e.message)
  } finally {
    loadingMapping.value = false
  }
}

async function loadInsight() {
  if (!cur.value || insightLoading.value) return
  insightLoading.value = true
  insightError.value = ''
  try {
    const { data } = await axios.get('/api/us-map/ai-insight', { params: { etfs: cur.value } })
    insight.value = data
  } catch (e) {
    insightError.value = 'AI 传导解读生成失败：' + (e.response?.data?.detail || e.message)
  } finally {
    insightLoading.value = false
  }
}

async function loadStocks() {
  loadingStocks.value = true
  stockError.value = ''
  try {
    const { data } = await axios.get('/api/us-map/stocks')
    leaders.value = data.leaders || []
    stockAsOf.value = data.as_of || ''
    stockIsLive.value = !!data.is_live
    if (leaders.value.length && !curLeaderId.value) {
      curLeaderId.value = leaders.value[0].id   // 默认选中隔夜涨幅最高的龙头
    }
  } catch (e) {
    stockError.value = '美股龙头行情获取失败：' + (e.response?.data?.detail || e.message)
  } finally {
    loadingStocks.value = false
  }
}

async function reload() {
  if (view.value === 'stock') {
    leaders.value = []
    curLeaderId.value = ''
    await loadStocks()
    return
  }
  sectors.value = []
  cur.value = ''
  mapping.value = null
  insight.value = null
  await loadSectors()
}

onMounted(loadSectors)
</script>

<style scoped>
.um-view { max-width: 1180px; margin: 0 auto; }
.um-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 6px; }
.um-head-left h2 { font-size: 18px; margin: 0 0 4px; }
.um-head-right { display: flex; align-items: center; gap: 10px; }
.um-toggle { display: inline-flex; border: 1px solid var(--border, #ddd); border-radius: 8px; overflow: hidden; }
.um-toggle button { padding: 6px 14px; font-size: 13px; border: none; background: transparent; color: var(--text-2, #666); cursor: pointer; }
.um-toggle button + button { border-left: 1px solid var(--border, #ddd); }
.um-toggle button.on { background: var(--accent, var(--accent)); color: #fff; font-weight: 600; }
.um-meta { font-size: 12px; color: var(--text-3, #999); }
.um-live { color: var(--warning); font-weight: 600; }
.um-note { font-size: 12px; color: var(--text-3, #999); margin: 0 0 14px; }
.btn { padding: 6px 14px; border-radius: 6px; border: 1px solid var(--border, #ddd); background: var(--accent, var(--accent)); color: #fff; cursor: pointer; font-size: 13px; }
.btn:disabled { opacity: .6; cursor: default; }
.btn-sm { padding: 3px 10px; font-size: 12px; }
.um-error { color: var(--danger); background: rgba(220, 38, 38, .08); border: 1px solid rgba(220, 38, 38, .35); border-radius: 8px; padding: 10px 12px; font-size: 13px; line-height: 1.6; margin: 0 0 14px; }
.state { text-align: center; padding: 40px; color: var(--text-3, #999); display: flex; align-items: center; justify-content: center; gap: 8px; }
.spinner-sm { display: inline-block; width: 14px; height: 14px; border: 2px solid var(--border, #ddd); border-top-color: var(--accent, var(--accent)); border-radius: 50%; animation: um-spin 1s linear infinite; flex: none; }
@keyframes um-spin { to { transform: rotate(360deg); } }
.up { color: var(--danger); }
.down { color: var(--success); }
.muted { color: var(--text-3, #999); }
.mono { font-family: var(--font-mono, monospace); }

.um-layout { display: grid; grid-template-columns: 230px 1fr; gap: 16px; align-items: start; }
@media (max-width: 860px) {
  .um-layout { grid-template-columns: 1fr; }
  .um-rank { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 6px; }
}

/* 左：涨跌榜 */
.um-rank { background: var(--bg-card, #fff); border: 1px solid var(--border, #eee); border-radius: 10px; padding: 10px; display: flex; flex-direction: column; gap: 4px; }
.um-rank-title { font-size: 12px; color: var(--text-3, #999); padding: 2px 6px 8px; }
.um-rank-row { position: relative; display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 7px 8px; border: 1px solid transparent; border-radius: 8px; background: none; cursor: pointer; overflow: hidden; text-align: left; }
.um-rank-row:hover { background: var(--bg-hover, rgba(0, 0, 0, .04)); }
.um-rank-row.active { border-color: var(--accent, var(--accent)); background: rgba(37, 99, 235, .06); }
.um-rank-bar { position: absolute; right: 0; top: 15%; height: 70%; opacity: .12; border-radius: 4px; }
.um-rank-bar.up { background: var(--danger); }
.um-rank-bar.down { background: var(--success); }
.um-rank-body { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
.um-rank-name { font-size: 13px; font-weight: 500; color: var(--text-1); white-space: nowrap; }
.um-rank-tag { font-style: normal; font-size: 10px; font-weight: 400; color: #b45309; background: rgba(217, 119, 6, .12); border-radius: 4px; padding: 0 4px; margin-left: 5px; vertical-align: 1px; }
.um-rank-code { font-size: 11px; color: var(--text-3, #999); font-family: var(--font-mono, monospace); }
.um-rank-pct { font-size: 13px; font-weight: 700; position: relative; font-family: var(--font-mono, monospace); }

/* 右：映射详情 */
.um-us-head { background: var(--bg-card, #fff); border: 1px solid var(--border, #eee); border-radius: 10px; padding: 12px 16px; margin-bottom: 12px; }
.um-us-title { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.um-us-name { font-size: 17px; font-weight: 700; }
.um-us-etf { font-size: 12px; color: var(--text-3, #999); font-family: var(--font-mono, monospace); }
.um-us-pct { font-size: 16px; font-weight: 700; font-family: var(--font-mono, monospace); }
.um-us-chip { font-size: 12px; color: var(--text-2, #666); background: var(--bg-hover, rgba(0, 0, 0, .04)); border-radius: 6px; padding: 2px 8px; font-family: var(--font-mono, monospace); white-space: nowrap; }
.um-us-chip b { font-weight: 700; margin-left: 2px; }
.um-us-note { font-size: 12px; color: var(--text-3, #999); margin: 6px 0 0; line-height: 1.6; }

/* AI 卡 */
.um-ai { background: linear-gradient(135deg, rgba(37, 99, 235, .05), rgba(147, 51, 234, .05)); border: 1px solid rgba(37, 99, 235, .2); border-radius: 10px; padding: 12px 16px; margin-bottom: 12px; }
.um-ai-title { font-size: 13px; font-weight: 700; margin-bottom: 8px; }
.um-ai-summary { font-size: 13px; line-height: 1.7; padding: 8px 10px; background: var(--bg-card, #fff); border-radius: 8px; margin-bottom: 8px; }
.um-ai-block { display: flex; flex-direction: column; gap: 5px; }
.um-ai-driver, .um-ai-chain { font-size: 12px; line-height: 1.7; color: var(--text-2, #666); }
.um-ai-driver b, .um-ai-chain b { color: var(--text-1); margin-right: 4px; }
.um-ai-pending { display: flex; align-items: center; gap: 10px; font-size: 13px; color: var(--text-3, #999); }
.um-ai-err { color: var(--danger); flex: 1; }

/* 板块列表 */
.um-boards { display: flex; flex-direction: column; gap: 12px; }
.um-board { background: var(--bg-card, #fff); border: 1px solid var(--border, #eee); border-radius: 10px; overflow: hidden; }
.um-board-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 10px 14px; border-bottom: 1px solid var(--border, #eee); }
.um-board-name { font-size: 14px; font-weight: 700; }
.um-board-pct { font-size: 13px; font-weight: 700; font-family: var(--font-mono, monospace); }
.um-board-meta { font-size: 11px; color: var(--text-3, #999); }
.um-board-logic { font-size: 11px; color: var(--accent, var(--accent)); flex-basis: 100%; line-height: 1.5; }
.um-board-reason { font-size: 11px; color: #0d9488; flex-basis: 100%; line-height: 1.5; }
.um-board-reason b { font-weight: 600; margin-right: 2px; opacity: .75; }
.um-stocks { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.um-stocks th { text-align: left; font-weight: 500; color: var(--text-3, #999); padding: 7px 14px; border-bottom: 1px solid var(--border, #eee); font-size: 11px; }
.um-stocks td { padding: 7px 14px; border-bottom: 1px solid var(--border, #eee); }
.um-stocks tbody tr { cursor: pointer; }
.um-stocks tbody tr:hover { background: var(--bg-hover, rgba(0, 0, 0, .03)); }
.um-stocks tbody tr:last-child td { border-bottom: none; }
.um-stocks .r { text-align: right; font-family: var(--font-mono, monospace); }
.um-stocks .um-reason { font-size: 11.5px; color: var(--text-2, #666); line-height: 1.4; }
.um-empty-cell { text-align: center; padding: 14px; }
</style>
