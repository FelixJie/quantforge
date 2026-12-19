<template>
  <div class="cls-page">
    <div class="qf-page-head">
      <div class="qf-title">财联社电报 <span class="qf-en">CLS Telegraph</span></div>
      <div class="cls-filters" v-if="!searchMode">
        <button :class="['mtab', clsCategory === '' ? 'active' : '']" @click="switchClsCategory('')">全部</button>
        <button :class="['mtab', clsCategory === 'red' ? 'active' : '']" @click="switchClsCategory('red')">重点</button>
      </div>
      <div class="cls-search">
        <span class="search-ico">🔍</span>
        <input v-model="searchKw" class="search-input" type="search" placeholder="搜索电报关键词/个股…"
               @keyup.enter="doSearch" />
        <button v-if="searchMode" class="search-clear" @click="clearSearch" title="返回">✕</button>
      </div>
      <div class="tab-spacer"></div>
      <button class="btn-ghost btn-sm" @click="toggleSummary" :class="{ active: showSummary }">📊 汇总分析</button>
      <button v-if="!searchMode" class="btn-ghost btn-sm" @click="loadCls(true)" :disabled="loadingCls">
        <span v-if="loadingCls" class="spinner spinner-sm"></span>
        <span v-else>刷新</span>
      </button>
    </div>

    <div v-if="loadError" role="alert" class="text-2">{{ loadError }}
      <button class="btn-ghost btn-sm" @click="searchMode ? loadSearch() : loadCls()">重试</button>
    </div>
    <div v-if="staleAt && !searchMode" class="text-2" role="status">电报更新失败，显示 {{ fmtUpdated(staleAt) }} 的缓存</div>

    <!-- ── 汇总分析面板 ── -->
    <div v-if="showSummary" class="panel summary-panel">
      <div v-if="loadingSummary" class="panel-loading">
        <span class="spinner"></span><span class="text-2">AI 正在汇总盘面…</span>
      </div>
      <template v-else-if="summary?.count">
        <div class="summary-head">
          <span class="summary-title">全部电报汇总</span>
          <span v-if="summary.sentiment" :class="['sent-pill', sentClass(summary.sentiment.level)]">
            情绪 {{ summary.sentiment.label }} · {{ summary.sentiment.score }}
          </span>
          <span class="tab-spacer"></span>
          <button class="btn-ghost btn-xs" @click="loadSummary(true)" :disabled="loadingSummary">重新分析</button>
        </div>
        <div v-if="summary.summary" class="summary-text">{{ summary.summary }}</div>
        <div v-else class="summary-text text-3">AI 暂未给出综述，可点「重新分析」重试。</div>
        <div v-if="summary.themes?.length" class="summary-block">
          <span class="summary-label">热点主题</span>
          <span class="cls-chip subj" v-for="t in summary.themes" :key="t.name"
                title="搜索该主题相关电报" @click="searchSubject(t.name)">{{ t.name }}<i v-if="t.count > 1">×{{ t.count }}</i></span>
        </div>
        <div v-if="summary.hot_stocks?.length" class="summary-block">
          <span class="summary-label">高频个股</span>
          <span class="cls-chip stock" v-for="s in summary.hot_stocks" :key="s.name"
                :title="s.code ? '查看个股详情' : '搜索相关电报'" @click="s.code ? openStock(s) : searchSubject(s.name)">{{ s.name }}<i>×{{ s.count }}</i></span>
        </div>
        <div class="summary-foot text-3">{{ summary.stale ? '旧缓存 · ' : '' }}基于最近 {{ summary.count }} 条全部电报 · {{ fmtUpdated(summary.updated_at) }}</div>
      </template>
      <div v-else class="empty-card"><span class="text-3">暂无汇总，点「重新分析」生成</span></div>
    </div>

    <div class="panel cls-board">
      <div v-if="searchMode" class="search-hint">
        <span class="text-2">“{{ activeKw }}” 搜索结果</span>
        <span class="text-3" v-if="!loadingCls">共 {{ clsItems.length }} 条{{ clsMore || hasMore ? '+' : '' }}</span>
      </div>
      <div v-if="loadingCls && !clsItems.length" class="panel-loading">
        <span class="spinner"></span><span class="text-2">加载中...</span>
      </div>
      <template v-else-if="clsItems.length">
        <div class="cls-timeline" ref="timelineRef" @scroll="onTimelineScroll">
          <!-- 新电报提示条(吸顶) -->
          <button v-if="pendingCount" class="cls-newbar" @click="applyPending()">
            🔔 {{ pendingCount }} 条新电报 · 点击查看 <i>▾</i>
          </button>
          <div v-for="item in clsItems" :key="item.id"
               :class="['cls-item', { 'is-red': item.is_red, 'is-new': item._isNew }]"
               @click="onItemClick(item)">
            <div class="cls-time" :title="item.date || item.time">{{ item.time }}<br>{{ item.date?.slice(5) }}</div>
            <div class="cls-body">
              <div class="cls-text">
                <span v-if="item._isNew" class="new-badge">NEW</span>
                <span :class="['sdot', item.sentiment]"></span>
                <div class="cls-main">
                  <div v-if="item._head || item._badge" class="cls-head">
                    <span v-if="item._badge" class="cls-badge">{{ item._badge }}</span>
                    <span v-if="item._head" v-html="highlight(item._head)"></span>
                  </div>
                  <div v-if="item._body"
                       :class="['cls-text-body', { lead: !item._head, clamped: bodyClamped(item) }]"
                       v-html="highlight(item._body)"></div>
                  <div v-if="bodyClamped(item)" class="cls-toggle" @click.stop="item._expanded = true">展开全文 ▾</div>
                  <div v-else-if="expandable(item) && item._expanded" class="cls-toggle" @click.stop="item._expanded = false">收起 ▴</div>
                </div>
              </div>
              <div class="cls-tags" v-if="item.stocks?.length || item.subjects?.length">
                <span class="cls-chip stock" v-for="s in item.stocks" :key="s.code || s.name"
                      :title="s.code ? '查看个股详情' : ''" @click.stop="openStock(s)">{{ s.name || s.code }}</span>
                <span class="cls-chip subj" v-for="t in item.subjects" :key="t"
                      title="搜索该主题相关电报" @click.stop="searchSubject(t)">{{ t }}</span>
              </div>
              <div class="cls-stats" v-if="item.reading_num || item.share_num || item.comment_num || item.url">
                <span v-if="item.reading_num">👁 {{ fmtNum(item.reading_num) }}</span>
                <span v-if="item.share_num">↗ {{ fmtNum(item.share_num) }}</span>
                <span v-if="item.comment_num">💬 {{ fmtNum(item.comment_num) }}</span>
                <a v-if="item.url" :href="item.url" target="_blank" rel="noopener" class="cls-link" @click.stop>原文 ↗</a>
              </div>
            </div>
          </div>
        </div>
        <button class="cls-more" @click="loadMore" :disabled="clsMore || !canLoadMore">
          <span v-if="clsMore" class="spinner spinner-sm"></span>
          <span v-else>{{ canLoadMore ? '加载更多' : '没有更多了' }}</span>
        </button>
      </template>
      <div v-else class="empty-card">
        <span class="text-3">{{ searchMode ? '没有匹配的电报，换个关键词试试' : '暂无电报，点击刷新重试' }}</span>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import axios from 'axios'

const router  = useRouter()
const clsItems    = ref([])
const loadingCls  = ref(false)
const route = useRoute()
const clsCategory = computed(() => route.query.category === 'red' ? 'red' : '')
const staleAt = ref('')
const loadError = ref('')
let revision = 0
const clsCursor   = ref('')
const clsMore     = ref(false)     // 加载更多中
const timelineRef = ref(null)
let clsTimer = null

// ── 搜索 ──────────────────────────────────────────────────────
const searchKw   = ref('')         // 输入框
const activeKw   = ref('')         // 当前生效的搜索词
const searchMode = computed(() => !!activeKw.value)
const searchPage = ref(0)
const hasMore    = ref(false)

// ── 新电报缓冲(自动刷新不打断浏览) ────────────────────────────
const pendingItems  = ref([])
const pendingCount  = computed(() => pendingItems.value.length)

// ── 汇总分析 ──────────────────────────────────────────────────
const showSummary    = ref(false)
const loadingSummary = ref(false)
const summary        = ref(null)

const canLoadMore = computed(() =>
  searchMode.value ? hasMore.value : !!clsCursor.value)

function escapeHtml(s) {
  return String(s || '').replace(/[&<>"']/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
}
function highlight(text) {
  const safe = escapeHtml(text)
  if (!activeKw.value) return safe
  const kw = activeKw.value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  return safe.replace(new RegExp(kw, 'gi'), m => `<mark>${m}</mark>`)
}
function fmtUpdated(iso) {
  if (!iso) return ''
  return iso.replace('T', ' ').slice(5, 16)
}
function fmtNum(n) {
  n = Number(n) || 0
  if (n >= 10000) return (n / 10000).toFixed(1).replace(/\.0$/, '') + '万'
  return n ? String(n) : ''
}
function sentClass(level) {
  if (level && level.includes('bull')) return 'pos'
  if (level && level.includes('bear')) return 'neg'
  return 'neu'
}

// ── 标题/正文拆分 ─────────────────────────────────────────────
// content 常以【标题】开头；title 有时是 content 前 40 字硬截断。
// 拆出干净标题头 + 正文，避免重复展示与断句截断。
function normClsItem(i, expanded = false) {
  const c = String(i.content || '').trim()
  const t = String(i.title || '').trim()
  let head = '', body = c, badge = ''
  const m = c.match(/^\s*【(.+?)】\s*/)
  if (m) { head = m[1].trim(); body = c.slice(m[0].length).trim() }
  else if (t && c.startsWith(t)) { body = c.slice(t.length).trim() || c }
  else if (t) { head = t }
  // 标题自带【栏目】前缀(如 风口研报·公司) → 拆成小徽标
  const bm = head.match(/^【(.+?)】\s*(.*)$/)
  if (bm) { badge = bm[1].trim(); head = bm[2].trim() }
  return { ...i, _expanded: expanded, _head: head, _body: body, _badge: badge }
}
function expandable(it) {
  return !it.is_red && !!it._body && it._body.length > 80
}
function bodyClamped(it) {
  return !it._expanded && expandable(it)
}
function onItemClick(it) {
  if (expandable(it)) it._expanded = !it._expanded
}

// ── 新增信息标记 ──────────────────────────────────────────────
const SEEN_KEY = 'cls_seen_news'
const SEEN_MAX = 800
function loadSeen() {
  try { return new Set(JSON.parse(localStorage.getItem(SEEN_KEY) || '[]')) }
  catch { return new Set() }
}
function saveSeen(set) {
  try { localStorage.setItem(SEEN_KEY, JSON.stringify([...set].slice(-SEEN_MAX))) } catch {}
}
function markNew(items) {
  const seen = loadSeen()
  const firstRun = seen.size === 0
  for (const it of items) {
    const key = it.title + '|' + (it.date || '')
    it._isNew = !firstRun && !seen.has(key)
    seen.add(key)
  }
  saveSeen(seen)
  return items
}

function beginRequest(reset) {
  loadError.value = ''
  if (reset) {
    revision++
    clsMore.value = false
    staleAt.value = ''
    clsItems.value = []
  }
  return revision
}
function finishRequest(id) {
  if (id === revision) {
    loadingCls.value = false
    clsMore.value = false
  }
}

async function loadCls(reset = true) {
  const id = beginRequest(reset)
  if (reset) { loadingCls.value = true; clsCursor.value = ''; pendingItems.value = [] }
  else { clsMore.value = true }
  try {
    const res = await axios.get('/api/news/cls', {
      params: { count: 40, category: clsCategory.value, last_time: reset ? '' : clsCursor.value },
    })
    if (id !== revision) return
    if (reset) staleAt.value = res.data.stale ? res.data.updated_at : ''
    const items = (res.data.items || []).map(i => normClsItem(i))
    clsCursor.value = res.data.next_cursor || ''
    if (reset) clsItems.value = markNew(items)
    else {
      const seen = new Set(clsItems.value.map(i => i.id))
      clsItems.value = [...clsItems.value, ...items.filter(i => !seen.has(i.id))]
    }
  } catch {
    if (id === revision) loadError.value = '电报读取失败'
  } finally { finishRequest(id) }
}

// ── 自动刷新：只探测新电报，不重置已加载列表 ────────────────────
async function checkNew() {
  if (searchMode.value || loadingCls.value || document.hidden) return
  const id = revision
  if (!clsItems.value.length) { loadCls(true); return }
  try {
    const res = await axios.get('/api/news/cls', {
      params: { count: 40, category: clsCategory.value },
    })
    if (id !== revision) return
    staleAt.value = res.data.stale ? res.data.updated_at : ''
    if (res.data.stale) return
    const ids = new Set(clsItems.value.map(i => i.id))
    const fresh = (res.data.items || [])
      .filter(i => !ids.has(i.id))
      .map(i => normClsItem(i))
    markNew(fresh)
    if (!fresh.length) return
    // 用户在列表顶部：直接插入；否则挂起提示条
    if ((timelineRef.value?.scrollTop ?? 0) < 120) applyPending(fresh)
    else pendingItems.value = fresh
  } catch {}
}
function applyPending(extra = null) {
  const list = extra ?? pendingItems.value
  if (!list.length) return
  const ids = new Set(clsItems.value.map(i => i.id))
  clsItems.value = [...list.filter(i => !ids.has(i.id)), ...clsItems.value]
  pendingItems.value = []
  nextTick(() => timelineRef.value?.scrollTo({ top: 0, behavior: 'smooth' }))
}

// ── 滚动到底自动加载 ──────────────────────────────────────────
function onTimelineScroll() {
  const el = timelineRef.value
  if (!el) return
  if (el.scrollTop + el.clientHeight < el.scrollHeight - 400) return
  if (clsMore.value || loadingCls.value || !canLoadMore.value) return
  loadMore()
}

function switchClsCategory(cat) {
  if (clsCategory.value === cat) return
  router.replace({ path: '/cls', query: cat ? { category: cat } : {} })
}
watch(clsCategory, clearSearch)

// ── 搜索逻辑 ──────────────────────────────────────────────────
async function loadSearch(reset = true) {
  const id = beginRequest(reset)
  if (reset) { loadingCls.value = true; searchPage.value = 0; pendingItems.value = [] }
  else { clsMore.value = true; searchPage.value += 1 }
  try {
    const res = await axios.get('/api/news/cls/search', {
      params: { keyword: activeKw.value, page: searchPage.value, rn: 30 },
    })
    if (id !== revision) return
    const items = (res.data.items || []).map(i => normClsItem(i, true))
    hasMore.value = !!res.data.has_more
    if (reset) clsItems.value = items
    else {
      const seen = new Set(clsItems.value.map(i => i.id))
      clsItems.value = [...clsItems.value, ...items.filter(i => !seen.has(i.id))]
    }
  } catch {
    if (id === revision) {
      if (!reset) searchPage.value--
      loadError.value = '搜索失败'
    }
  } finally { finishRequest(id) }
}

function doSearch() {
  const kw = searchKw.value.trim()
  if (!kw) { clearSearch(); return }
  activeKw.value = kw
  loadSearch(true)
}
function clearSearch() {
  searchKw.value = ''
  activeKw.value = ''
  clsItems.value = []
  loadCls(true)
}
function searchSubject(t) {
  if (!t) return
  searchKw.value = t
  activeKw.value = t
  loadSearch(true)
}
function openStock(s) {
  if (!s?.code) return
  router.push(`/stock/${s.code}`)
}
function loadMore() {
  searchMode.value ? loadSearch(false) : loadCls(false)
}

// ── 汇总分析逻辑 ──────────────────────────────────────────────
async function loadSummary(force = false) {
  if (loadingSummary.value) return
  if (summary.value && !force) return
  loadingSummary.value = true
  try {
    const res = await axios.get('/api/news/cls/summary', { params: { count: 50 } })
    summary.value = res.data
  } catch {} finally { loadingSummary.value = false }
}
function toggleSummary() {
  showSummary.value = !showSummary.value
  if (showSummary.value) loadSummary(false)
}

onMounted(() => {
  loadCls(true)
  clsTimer = setInterval(checkNew, 120000)
})
onUnmounted(() => { if (clsTimer) clearInterval(clsTimer) })
</script>

<style scoped>
.cls-page { padding: 20px 24px; display: flex; flex-direction: column; gap: 14px; min-height: 100%; }
.page-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.page-title { font-size: 17px; font-weight: 700; color: var(--text-1); margin: 0; }
.tab-spacer { flex: 1; }
.cls-filters { display: flex; gap: 4px; background: var(--bg-hover); border-radius: 6px; padding: 2px; }
.mtab { padding: 3px 10px; border-radius: 4px; border: none; background: transparent; color: var(--text-2); font-size: 11px; cursor: pointer; }
.mtab.active { background: var(--bg-surface); color: var(--accent); }

/* 搜索框 */
.cls-search { display: flex; align-items: center; gap: 5px; background: var(--bg-hover); border: 1px solid var(--border); border-radius: 8px; padding: 3px 9px; min-width: 200px; }
.cls-search:focus-within { border-color: var(--accent); }
.search-ico { font-size: 12px; opacity: 0.6; }
.search-input { flex: 1; min-width: 0; border: none; background: transparent; color: var(--text-1); font-size: 12px; outline: none; }
.search-input::placeholder { color: var(--text-3); }
.search-clear { border: none; background: transparent; color: var(--text-3); cursor: pointer; font-size: 13px; padding: 0 2px; }
.search-clear:hover { color: var(--danger); }

.panel { background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--radius-lg); }
.panel-loading { font-size: 12px; color: var(--text-3); padding: 24px 0; text-align: center; display: flex; align-items: center; justify-content: center; gap: 6px; }

/* ── 汇总分析面板 ── */
.summary-panel { padding: 14px 16px; display: flex; flex-direction: column; gap: 10px; }
.summary-head { display: flex; align-items: center; gap: 10px; }
.summary-title { font-size: 13px; font-weight: 700; color: var(--text-1); }
.sent-pill { font-size: 11px; padding: 2px 8px; border-radius: 10px; font-weight: 600; }
.sent-pill.pos { color: var(--danger); background: #dc262615; }
.sent-pill.neg { color: var(--success); background: color-mix(in srgb, var(--success) 14%, transparent); }
.sent-pill.neu { color: var(--text-2); background: var(--bg-elevated); }
.summary-text { font-size: 13px; line-height: 1.75; color: var(--text-1); white-space: pre-wrap; }
.summary-block { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; }
.summary-label { font-size: 11px; color: var(--text-3); margin-right: 2px; }
.summary-block .cls-chip i { font-style: normal; opacity: 0.6; margin-left: 2px; }
.summary-foot { font-size: 11px; }

/* ── 财联社电报 ── */
.cls-board { padding: 0; overflow: hidden; }
.search-hint { display: flex; align-items: center; justify-content: space-between; padding: 9px 16px; border-bottom: 1px solid var(--border); font-size: 12px; }
.cls-timeline { max-height: calc(100vh - 200px); overflow-y: auto; }

/* 新电报提示条 */
.cls-newbar { position: sticky; top: 0; z-index: 3; width: 100%; padding: 8px 12px; border: none; background: color-mix(in srgb, var(--accent, #f59e0b) 12%, var(--bg-surface)); color: var(--accent, #f59e0b); font-size: 12px; font-weight: 600; cursor: pointer; border-bottom: 1px solid var(--border); }
.cls-newbar:hover { background: color-mix(in srgb, var(--accent, #f59e0b) 20%, var(--bg-surface)); }
.cls-newbar i { font-style: normal; font-size: 10px; }

.cls-item { display: flex; gap: 12px; padding: 11px 16px; border-bottom: 1px solid var(--border); cursor: pointer; transition: background 0.1s; }
.cls-item:last-child { border-bottom: none; }
.cls-item:hover { background: var(--bg-hover); }
.cls-item.is-red { box-shadow: inset 3px 0 0 var(--danger); background: color-mix(in srgb, var(--danger) 3%, transparent); }
.cls-item.is-new { background: color-mix(in srgb, var(--accent) 7%, transparent); }
.cls-time { font-size: 12px; color: var(--text-3); font-family: var(--font-mono); flex-shrink: 0; padding-top: 1px; white-space: nowrap; }
.cls-item.is-red .cls-time { color: var(--danger); }
.cls-body { flex: 1; min-width: 0; }
.cls-text { display: flex; align-items: flex-start; gap: 8px; }
.cls-main { flex: 1; min-width: 0; }
.cls-head { font-size: 14px; font-weight: 600; color: var(--text-1); line-height: 1.6; }
.cls-item.is-red .cls-head { color: var(--danger); font-weight: 700; }
.cls-badge { display: inline-block; font-size: 10px; font-weight: 700; color: var(--accent, #f59e0b); background: color-mix(in srgb, var(--accent, #f59e0b) 10%, transparent); padding: 1px 6px; border-radius: 4px; margin-right: 6px; vertical-align: 1.5px; white-space: nowrap; }
.cls-text-body { font-size: 13px; color: var(--text-2); line-height: 1.7; margin-top: 4px; }
.cls-text-body.lead { font-size: 13.5px; color: var(--text-1); margin-top: 0; }
.cls-item.is-red .cls-text-body { color: var(--text-1); }
.cls-text-body.clamped { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.cls-toggle { font-size: 11px; color: var(--text-3); cursor: pointer; margin-top: 3px; width: fit-content; user-select: none; }
.cls-toggle:hover { color: var(--accent); }
.cls-tags { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 7px; }
.cls-chip { font-size: 11px; padding: 1px 7px; border-radius: 4px; white-space: nowrap; cursor: pointer; }
.cls-chip.stock { color: var(--danger); background: #dc262615; }
.cls-chip.stock:hover { background: #dc262630; text-decoration: underline; }
.cls-chip.subj { color: var(--text-2); background: var(--bg-elevated); }
.cls-chip.subj:hover { color: var(--accent); background: color-mix(in srgb, var(--accent) 10%, transparent); }
.cls-stats { display: flex; gap: 12px; margin-top: 6px; font-size: 11px; color: var(--text-3); }
.cls-link { color: var(--text-3); text-decoration: none; margin-left: auto; }
.cls-link:hover { color: var(--accent); }
.cls-more { width: 100%; padding: 10px; border: none; border-top: 1px solid var(--border); background: transparent; color: var(--text-2); font-size: 12px; cursor: pointer; }
.cls-more:hover:not(:disabled) { background: var(--bg-hover); color: var(--text-1); }
.cls-more:disabled { color: var(--text-3); cursor: default; }

.new-badge { display: inline-block; font-size: 10px; font-weight: 800; line-height: 1; color: #fff; background: var(--accent, #f59e0b); padding: 2px 5px; border-radius: 4px; vertical-align: 1px; letter-spacing: 0.5px; margin-top: 3px; }
.sdot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; margin-top: 6px; }
.sdot.positive { background: var(--success); }
.sdot.negative { background: var(--danger); }
.sdot.neutral  { background: var(--text-3); }
:deep(mark) { background: var(--accent, #f59e0b); color: #fff; border-radius: 2px; padding: 0 2px; }

.empty-card { padding: 24px; text-align: center; }
.text-2 { color: var(--text-2); }
.text-3 { color: var(--text-3); }
.btn-ghost { background: transparent; border: 1px solid var(--border); border-radius: var(--radius-sm); color: var(--text-2); cursor: pointer; padding: 5px 12px; font-size: 12px; }
.btn-ghost:hover { border-color: var(--accent); color: var(--accent); }
.btn-ghost.active { border-color: var(--accent); color: var(--accent); background: color-mix(in srgb, var(--accent) 8%, transparent); }
.btn-sm { padding: 4px 10px; font-size: 12px; }
.btn-xs { padding: 2px 8px; font-size: 11px; }

@media (max-width: 768px) {
  .cls-page { padding: 10px 12px; }
  .page-head { gap: 8px; }
  .page-title { width: 100%; }
  .cls-search { flex: 1; min-width: 0; order: 5; }
  .cls-timeline { max-height: calc(100vh - 240px); }
  /* 放大触摸目标 */
  .mtab { padding: 6px 12px; }
  .btn-sm { padding: 6px 12px; }
  .cls-toggle { padding: 4px 0; }
}
</style>
