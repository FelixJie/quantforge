<template>
  <div class="fs-view">
    <!-- ══ 模式切换 ══════════════════════════════════════════ -->
    <div class="mode-tabs">
      <button class="mode-tab" :class="{ active: mode === 'messages' }" @click="mode = 'messages'">消息检索</button>
      <button class="mode-tab gear" :class="{ active: showSettings }" @click="toggleSettings" title="群标签设置">⚙ 群标签</button>
    </div>

    <!-- ══ 群标签设置面板 ════════════════════════════════════ -->
    <div v-if="showSettings" class="settings-panel">
      <div class="set-head">
        <h3>群标签设置</h3>
        <span class="set-note">直接拖动行可调整顺序（也可用 ↑↓）；「只看转发前缀」可填多个（逗号分隔，如 <code>3, 胡汉三</code>）；勾选「汇总」决定每日汇总包含哪些群；勾选「置顶」把常用群固定到标签栏前面（置顶顺序在标签栏拖拽调整）。</span>
      </div>
      <div v-if="!draft.length" class="state sm">还没抓到任何群。请先到管理后台完成飞书授权并「立即抓取」。</div>
      <div v-else class="set-list">
        <div v-for="(g, i) in draft" :key="g.chat_id" class="set-row"
             :class="{ dragging: rowDrag.from === i, dragover: rowDrag.over === i, pinned: g.pinned }"
             :draggable="true"
             @dragstart="onRowDragStart($event, i)"
             @dragend="onRowDragEnd"
             @dragover.prevent="onRowDragOver(i)"
             @dragleave="onRowDragLeave(i)"
             @drop.prevent="onRowDrop(i)">
          <div class="set-order">
            <button class="ord-btn" :disabled="i === 0" @click="moveGroup(i, -1)" title="上移">↑</button>
            <button class="ord-btn" :disabled="i === draft.length - 1" @click="moveGroup(i, 1)" title="下移">↓</button>
          </div>
          <div class="set-name" :title="g.chat_id">{{ g.name }}</div>
          <input
            v-model="g.markersStr" class="set-marker" draggable="false"
            placeholder="只看转发前缀，可多个：3, 胡汉三"
          />
          <label class="set-sum">
            <input type="checkbox" v-model="g.in_summary" /> 汇总
          </label>
          <label class="set-pin" :title="g.pinned ? '已置顶到标签栏前面' : '置顶到标签栏前面'">
            <input type="checkbox" v-model="g.pinned" /> 置顶
          </label>
        </div>
      </div>
      <div class="set-actions">
        <button class="btn ghost sm" @click="showSettings = false">取消</button>
        <button class="btn sm" @click="saveGroupPrefs" :disabled="savingPrefs || !draft.length">
          {{ savingPrefs ? '保存中…' : '保存' }}
        </button>
      </div>
    </div>

    <!-- ══ 鉴权诊断条：未授权/抓取出错时给出精确原因 + 一键诊断 ═══ -->
    <transition name="slide">
      <div v-if="mode === 'messages' && authDiagnosis" class="auth-issue" :class="authDiagnosis.level">
        <div class="ai-icon">{{ authDiagnosis.icon }}</div>
        <div class="ai-body">
          <div class="ai-title">{{ authDiagnosis.title }}</div>
          <div class="ai-detail">{{ authDiagnosis.detail }}</div>
          <div class="ai-action" v-if="authDiagnosis.action">{{ authDiagnosis.action }}</div>
        </div>
        <button class="btn ghost sm" @click="runDiagnose" :disabled="diagnosing">
          {{ diagnosing ? '诊断中…' : '诊断连接' }}
        </button>
      </div>
    </transition>

    <!-- ══ 诊断结果面板 ═══════════════════════════════════════ -->
    <div v-if="diagnosis" class="diag-panel">
      <div class="diag-head">
        <span class="dh-title">鉴权链路诊断</span>
        <span class="dh-verdict" :class="diagnosis.ok ? 'ok' : 'fail'">{{ diagnosis.ok ? '全部通过 ✓' : '存在失败 ✗' }}</span>
        <button class="dh-close" @click="diagnosis = null" aria-label="关闭">✕</button>
      </div>
      <div class="diag-steps">
        <div v-for="s in diagnosis.steps" :key="s.step" class="diag-step" :class="s.ok ? 'ok' : 'fail'">
          <span class="ds-mark">{{ s.ok ? '✓' : '✗' }}</span>
          <div class="ds-content">
            <div class="ds-name">{{ stepName(s.step) }}</div>
            <div class="ds-msg">{{ s.msg }}</div>
          </div>
        </div>
      </div>
      <div class="diag-meta" v-if="diagnosis.redirect_uri">
        <span class="dm-label">回调地址</span>
        <code>{{ diagnosis.redirect_uri }}</code>
        <span class="dm-hint">需与飞书开放平台「重定向 URL」完全一致，否则 OAuth 授权会失败</span>
      </div>
      <div class="diag-foot" v-if="diagnosis.auth_mode">
        当前授权模式：<b>{{ diagnosis.auth_mode === 'tenant' ? '应用身份（自动授权）' : '用户 OAuth 授权' }}</b>
        <span v-if="diagnosis.auth_mode === 'tenant'">—— 机器人须已被拉进目标群才能读到消息</span>
      </div>
    </div>

    <!-- ══ 顶栏 ══════════════════════════════════════════════ -->
    <div class="fs-header" v-show="mode === 'messages'">
      <div class="header-left">
        <h2 class="fs-title">飞书群消息</h2>
        <div class="status-pills">
          <span class="pill">{{ status.count?.toLocaleString() ?? 0 }} 条</span>
          <span class="pill">{{ groups.length }} 群</span>
          <span class="pill" :class="status.authed && !status.uat_expired ? 'ok' : 'warn'" :title="status.last_run?.error || ''">
            {{ status.authed && !status.uat_expired ? '已授权' : status.authed ? 'Token 过期' : '未授权' }}
          </span>
          <span class="pill" v-if="status.last_fetch" title="上次抓取时间">更新 {{ fmtTime(status.last_fetch) }}</span>
        </div>
      </div>
      <div class="header-right">
        <div class="search-wrap">
          <span class="search-ico">🔍</span>
          <input
            ref="searchInputRef" v-model="search" class="search-box"
            placeholder="搜索消息 / 群名…（按 / 聚焦）"
            @input="onSearchInput" @keyup.enter="submitSearch"
          />
          <button v-if="search" class="search-clear" @click="clearSearch" title="清除搜索 (Esc)">✕</button>
        </div>
        <button class="btn ghost" @click="runDiagnose" :disabled="diagnosing" title="测试鉴权链路" v-if="!authDiagnosis">
          {{ diagnosing ? '诊断中…' : '🩺 诊断' }}
        </button>
        <label class="dedup-toggle" v-if="!activeChat" title="同一条转发在多个群重复时只显示一条">
          <input type="checkbox" v-model="dedup" @change="loadMessages(1)" /> 去重
        </label>
        <label class="dedup-toggle" title="开启后每分钟自动拉取并显示最新消息">
          <input type="checkbox" v-model="autoRefresh" /> 自动刷新
        </label>
        <button class="btn" @click="refresh" :disabled="refreshing">
          {{ refreshing ? '抓取中…' : '立即抓取' }}
        </button>
      </div>
    </div>

    <!-- ══ 消息检索模式 ══════════════════════════════════════ -->
    <div v-show="mode === 'messages'">
      <!-- 群标签（置顶优先，点击即查询）-->
      <div class="quick-chips" v-if="groups.length">
        <button class="chip" :class="{ on: !activeChat }" @click="pickGroup('')">全部群</button>
        <button
          v-for="(g, idx) in tabGroups" :key="g.chat_id"
          class="chip" :class="{ on: activeChat === g.chat_id, dragging: chipDrag.from === idx, dragover: chipDrag.over === idx }"
          :draggable="hasPins"
          :title="hasPins ? '拖动可调整顺序' : ''"
          @click="pickGroup(g.chat_id)"
          @dragstart="onChipDragStart($event, idx)"
          @dragend="onChipDragEnd"
          @dragover.prevent="onChipDragOver(idx)"
          @dragleave="onChipDragLeave(idx)"
          @drop.prevent="onChipDrop(idx)"
        >
          {{ g.name }}
          <span v-if="g.markers && g.markers.length" class="chip-mark">仅「{{ g.markers.join(' / ') }}：」</span>
        </button>
        <button
          class="chip add" :class="{ on: showAllGroups }"
          @click="showAllGroups = !showAllGroups"
          :title="hasPins ? '管理置顶标签' : '把常用群置顶为标签'"
        >{{ showAllGroups ? '收起' : (hasPins ? '＋标签' : '置顶标签') }}</button>
      </div>

      <!-- 置顶挑选：点 ★ 置顶常用群；📌 把已置顶群提到最前（服务端持久，跨设备一致）-->
      <div v-if="showAllGroups && groups.length" class="pin-picker">
        <div class="pin-tip">点 <b>★</b> 把常用群置顶到标签栏；已置顶的群可点 <b>📌</b> 提到最前。设置按账户保存到云端，换设备也记得。</div>
        <input v-model="groupFilter" class="group-filter" :placeholder="`输入群名筛选…（共 ${groups.length} 群）`" />
        <div class="pin-list">
          <button
            v-for="g in filteredGroups" :key="g.chat_id"
            class="pin-item" :class="{ pinned: isPinned(g.chat_id) }"
            @click="togglePin(g.chat_id)"
          >
            <span class="star">{{ isPinned(g.chat_id) ? '★' : '☆' }}</span>
            <span class="pin-name">{{ g.name }}</span>
            <span v-if="isPinned(g.chat_id)" class="pin-top"
                  title="置顶到最前" @click.stop="pinToTop(g.chat_id)">📌</span>
          </button>
          <div v-if="!filteredGroups.length" class="pin-empty">没有匹配「{{ groupFilter }}」的群</div>
        </div>
      </div>

      <!-- 搜索工具条：日期快选 + 只看带图 -->
      <div class="search-toolbar">
        <div class="st-group">
          <span class="st-label">时间</span>
          <button v-for="opt in dateOpts" :key="opt.value"
                  class="st-chip" :class="{ on: dateRange === opt.value }"
                  @click="setDateRange(opt.value)">{{ opt.label }}</button>
        </div>
        <div class="st-group">
          <label class="st-toggle" title="只显示含图片的消息">
            <input type="checkbox" v-model="onlyImages" @change="loadMessages(1)" /> 🖼 只看带图
          </label>
          <label class="st-toggle" title="只显示含视频的消息">
            <input type="checkbox" v-model="onlyVideos" @change="loadMessages(1)" /> 🎬 只看视频
          </label>
        </div>
      </div>

      <!-- 最近搜索（无活跃搜索词时显示，点击即查）-->
      <div class="recent-row" v-if="!search && recentSearches.length">
        <span class="recent-label">最近</span>
        <button v-for="(q, i) in recentSearches" :key="i" class="recent-chip" @click="search = q; loadMessages(1)">
          {{ q }}
        </button>
      </div>

      <!-- 活跃筛选条 -->
      <div v-if="hasActiveFilters && !loading" class="filter-bar">
        <span class="filter-summary">
          <template v-if="search">
            <span class="fx-tag">含「<b>{{ search }}</b>」<button class="fx" @click="search = ''; loadMessages(1)">✕</button></span>
          </template>
          <template v-if="activeChat">
            <span class="fx-tag">群「{{ activeChatName }}」<button class="fx" @click="pickGroup('')">✕</button></span>
          </template>
          <template v-if="dateRange">
            <span class="fx-tag">{{ dateLabel }}<button class="fx" @click="setDateRange('')">✕</button></span>
          </template>
          <template v-if="onlyImages">
            <span class="fx-tag">只看带图<button class="fx" @click="onlyImages = false; loadMessages(1)">✕</button></span>
          </template>
          <template v-if="onlyVideos">
            <span class="fx-tag">只看视频<button class="fx" @click="onlyVideos = false; loadMessages(1)">✕</button></span>
          </template>
          <span class="filter-count">共 {{ total.toLocaleString() }} 条</span>
        </span>
        <button class="filter-reset" @click="resetAllFilters">清除全部</button>
      </div>

      <!-- ══ 列表 ══════════════════════════════════════════════ -->
      <!-- 顶部翻页：免得每次都得拉到最底才能翻页 -->
      <div ref="feedTopRef" v-if="!loading && messages.length && total > pageSize" class="pager top">
        <button class="btn ghost sm" :disabled="page <= 1" @click="gotoPage(page - 1)">上一页</button>
        <span class="pager-info">{{ page }} / {{ totalPages }}</span>
        <button class="btn ghost sm" :disabled="page >= totalPages" @click="gotoPage(page + 1)">下一页</button>
      </div>

      <div v-if="loading" class="state">
        <div class="spinner"></div>
        <p>加载中…</p>
      </div>
      <div v-else-if="!messages.length" class="state empty">
        <div class="empty-icon">📭</div>
        <p>暂无消息</p>
        <p class="hint">{{ hasActiveFilters ? '换个搜索词或筛选条件试试。' : '点「立即抓取」拉取最新群消息。' }}</p>
      </div>

      <div v-else class="msg-feed">
        <template v-for="g in grouped" :key="g.date">
          <div class="date-divider"><span>{{ g.date }}</span></div>
          <article v-for="m in g.items" :key="m.message_id" class="msg-card"
                   :class="{ system: m.msg_type === 'system' }">
            <div class="msg-avatar" :style="{ background: chatColor(m.chat_id || m.chat_name) }">
              {{ avatarChar(m.chat_name) }}
            </div>
            <div class="msg-main">
              <header class="msg-head">
                <span class="msg-chat">{{ m.chat_name || '未命名群' }}</span>
                <span class="msg-time">{{ fmtClock(m.created_at) }}</span>
                <span v-if="m.msg_type === 'interactive' || m.msg_type === 'post'" class="msg-type">
                  {{ m.msg_type === 'interactive' ? '卡片' : '富文本' }}
                </span>
              </header>
              <div class="msg-body">
                <template v-for="(seg, i) in renderSegments(m)" :key="i">
                  <img v-if="seg.type === 'image'" :src="seg.url" class="msg-img" loading="lazy"
                       @click="openLightbox([seg.url], 0)" @error="onImgError" />
                  <video v-else-if="seg.type === 'video'" :src="seg.url" controls preload="metadata"
                         class="msg-video" @error="onVideoError"></video>
                  <p v-else-if="seg.text" class="msg-text" v-html="seg.html"></p>
                </template>
              </div>
              <div v-if="m.ocr_text && m.ocr_text.trim()" class="msg-ocr"
                   :class="{ on: ocrExpand[m.message_id] }" @click="toggleOcr(m)">
                <span class="ocr-label">{{ isVideoMsg(m) ? '📜 视频识文' : '📜 图字' }}</span>
                <span class="ocr-text" :class="{ clip: !ocrExpand[m.message_id] }">{{ m.ocr_text }}</span>
              </div>
            </div>
          </article>
        </template>
      </div>

      <!-- 分页（底部）-->
      <div v-if="!loading && total > pageSize" class="pager">
        <button class="btn ghost" :disabled="page <= 1" @click="gotoPage(page - 1)">上一页</button>
        <span class="pager-info">{{ page }} / {{ totalPages }}</span>
        <button class="btn ghost" :disabled="page >= totalPages" @click="gotoPage(page + 1)">下一页</button>
      </div>
    </div>

    <!-- 图片放大 -->
    <transition name="fade">
      <div v-if="lightbox.open" class="lightbox" @click="lightbox.open = false">
        <button class="lb-close" @click.stop="lightbox.open = false" aria-label="关闭">✕</button>
        <img class="lb-img" :src="lightbox.url" @click.stop @error="onImgError" />
      </div>
    </transition>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onUnmounted, nextTick } from 'vue'
import axios from 'axios'
import { marked } from 'marked'
import { useAuthStore } from '../stores/auth'

marked.setOptions({ breaks: true, gfm: true })

const auth = useAuthStore()
const mode = ref('messages')          // 'messages' | 'summary'

// 全部群标签 + 偏好
const groups = ref([])                // [{chat_id, name, markers:[], in_summary}]
const showSettings = ref(false)
const draft = ref([])                 // 设置面板工作副本
const savingPrefs = ref(false)

// ── 个人习惯（按账户存 localStorage，云端无关）────────────────────────────
const pinned = ref([])                // 置顶标签 chat_id 列表（标签栏只显示这些群）
const summarySel = ref([])            // 自选汇总群 chat_id 列表（空=全部群）
const showAllGroups = ref(false)      // 标签栏是否展开「全部群」用于挑选置顶
const groupFilter = ref('')           // 置顶挑选面板里的群名筛选
const autoRefresh = ref(true)         // 每分钟自动拉取并显示最新消息

// ── 鉴权诊断 ────────────────────────────────────────────────
const diagnosing = ref(false)
const diagnosis = ref(null)           // /diagnose 返回的步骤结果
const statusLoaded = ref(false)       // 首次 /status 取回前不显示诊断条，避免误判闪烁

// 群名筛选（置顶挑选面板，应对 100+ 群）
const filteredGroups = computed(() => {
  const q = groupFilter.value.trim().toLowerCase()
  const list = q ? groups.value.filter(g => (g.name || '').toLowerCase().includes(q)) : groups.value
  // 已置顶群排前（按 pinned 序），方便管理置顶顺序 / 置顶到最前
  const order = new Map(pinned.value.map((id, i) => [id, i]))
  return [...list].sort((a, b) => {
    const ai = order.has(a.chat_id) ? order.get(a.chat_id) : 1e9
    const bi = order.has(b.chat_id) ? order.get(b.chat_id) : 1e9
    return ai - bi
  })
})

function _prefKey() { return `feishu_prefs_${auth.user?.id || 'anon'}` }
function _readLocalPinned() {
  // 仅用于一次性迁移：pinned 现由服务端持久化，本地不再作真源
  try {
    const p = JSON.parse(localStorage.getItem(_prefKey()) || '{}')
    return Array.isArray(p.pinned) ? p.pinned : []
  } catch { return [] }
}
function _clearLocalPinned() {
  // 迁移成功后清掉本地残留 pinned，避免「全部取消置顶」后被旧本地值重新迁回
  try {
    const p = JSON.parse(localStorage.getItem(_prefKey()) || '{}')
    if (Array.isArray(p.pinned)) {
      delete p.pinned
      localStorage.setItem(_prefKey(), JSON.stringify(p))
    }
  } catch { /* ignore */ }
}
function _saveLocalPrefs() {
  // 读改写：只动 recent；summary/lastSummaryEnd 已迁到 DailySummaryView，避免互相覆盖
  try {
    const cur = JSON.parse(localStorage.getItem(_prefKey()) || '{}')
    cur.recent = recentSearches.value
    localStorage.setItem(_prefKey(), JSON.stringify(cur))
  } catch { /* ignore */ }
}
function restoreLocalPrefs() {
  let p = {}
  try { p = JSON.parse(localStorage.getItem(_prefKey()) || '{}') } catch { p = {} }
  const ids = new Set(groups.value.map(g => g.chat_id))
  // pinned 现由服务端持久化（loadGroups 设置），此处不再从本地恢复
  summarySel.value = (Array.isArray(p.summary) ? p.summary : []).filter(id => ids.has(id))
  recentSearches.value = Array.isArray(p.recent) ? p.recent : []
  lastSummaryEnd.value = typeof p.lastSummaryEnd === 'string' ? p.lastSummaryEnd : ''
}

// 每日汇总
const summary = reactive({ day: '', summary: '', msg_count: 0, window_start: '', window_end: '', generated_at: '' })
const summaryDates = ref([])
const summaryDay = ref('')            // '' = 今天
const summaryLoading = ref(false)
// 时间窗：进入时起始=上次汇总结束时间(按账户记忆)，截止=现在；都填了=自定义(走缓存)，留空=默认窗口(走当日存档)
const summaryStart = ref('')          // YYYY-MM-DDTHH:MM
const summaryEnd = ref('')            // 进入汇总页时自动填「现在」
const summaryCustomTime = computed(() => summaryStart.value !== '' || summaryEnd.value !== '')
// 上次汇总的结束时间（按账户存 localStorage）：下次进入时起始时间默认用它，形成「自上次以来」的增量
const lastSummaryEnd = ref('')

function _dtLocal(d) {
  // Date -> datetime-local 输入值 YYYY-MM-DDTHH:MM
  const pad = n => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}
function isToday(dtLocalStr) {
  if (!dtLocalStr) return false
  const d = new Date(dtLocalStr)
  if (isNaN(d.getTime())) return false
  const t = new Date()
  return d.getFullYear() === t.getFullYear() &&
         d.getMonth() === t.getMonth() && d.getDate() === t.getDate()
}
function initSummaryWindow() {
  // 截止时间 = 现在（直接显示）；起始时间 = 上次最后时间，没有则回退「昨天 16:00」
  const now = new Date()
  summaryEnd.value = _dtLocal(now)
  const last = lastSummaryEnd.value ? new Date(lastSummaryEnd.value) : null
  // 须比现在至少早 1 分钟，否则到分钟相等会让后端 ws==we 报错 -> 回退昨天16:00
  if (last && !isNaN(last.getTime()) && (now - last) > 60000) {
    summaryStart.value = lastSummaryEnd.value
  } else {
    const cut = new Date(now)
    cut.setDate(cut.getDate() - 1)
    cut.setHours(16, 0, 0, 0)
    summaryStart.value = _dtLocal(cut)
  }
}

const messages = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = 50
const loading = ref(false)
const refreshing = ref(false)
const search = ref('')
const activeChat = ref('')
const dedup = ref(true)               // 「全部群」时跨群去重
const searchInputRef = ref(null)

// ── 搜索增强：日期快选 + 只看带图 + 最近搜索 ──────────────────
const dateRange = ref('')             // ''|'today'|'yesterday'|'7d'
const onlyImages = ref(false)
const onlyVideos = ref(false)
const recentSearches = ref([])
const dateOpts = [
  { value: '', label: '全部' },
  { value: 'today', label: '今天' },
  { value: 'yesterday', label: '昨天' },
  { value: '7d', label: '近7天' },
]
const dateLabel = computed(() => dateOpts.find(o => o.value === dateRange.value)?.label || '')

function _ymd(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
function dateRangeParams() {
  if (!dateRange.value) return {}
  const now = new Date()
  let start, end
  if (dateRange.value === 'today') { start = now; end = now }
  else if (dateRange.value === 'yesterday') {
    const y = new Date(now); y.setDate(y.getDate() - 1); start = y; end = y
  } else { // 7d
    const s = new Date(now); s.setDate(s.getDate() - 6); start = s; end = now
  }
  return { start: `${_ymd(start)}T00:00:00`, end: `${_ymd(end)}T23:59:59` }
}
function setDateRange(v) { dateRange.value = v; loadMessages(1) }

function pushRecent(q) {
  q = (q || '').trim()
  if (!q) return
  const list = recentSearches.value.filter(x => x !== q)
  list.unshift(q)
  recentSearches.value = list.slice(0, 8)
  _saveLocalPrefs()
}

const hasActiveFilters = computed(() =>
  !!(search.value || activeChat.value || dateRange.value || onlyImages.value || onlyVideos.value))

const status = reactive({
  count: 0, last_fetch: null, authed: false, uat_expired: true, user_name: '',
  needs_config: false, creds_set: false, auth_mode: '', redirect_uri: '',
})

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
const activeChatName = computed(() =>
  groups.value.find(g => g.chat_id === activeChat.value)?.name || '')

// ── 鉴权诊断：把后端状态字段翻译成人话 + 明确下一步动作 ───────
const authDiagnosis = computed(() => {
  if (!statusLoaded.value) return null   // 状态未取回前不误判
  if (status.needs_config) {
    return { level: 'warn', icon: '⚙️', title: '飞书应用凭据未配置',
      detail: 'App ID / App Secret 缺失，无法获取或续期 Token，自动抓取已停摆。',
      action: '到管理后台「飞书授权」填入凭据后即可恢复。' }
  }
  if (!status.authed) {
    if (status.auth_mode === 'user') {
      return { level: 'warn', icon: '🔑', title: '飞书尚未授权',
        detail: '用户 OAuth 模式下还没有有效的 user_access_token。',
        action: '到管理后台「飞书授权」点「去飞书授权」完成 OAuth。' }
    }
    return { level: 'warn', icon: '🔑', title: '飞书未授权',
      detail: '应用身份模式下凭据可能无效或机器人未在群内。',
      action: '点「诊断连接」查看具体失败原因。' }
  }
  if (status.uat_expired) {
    return { level: 'warn', icon: '⚠️', title: 'Token 已过期',
      detail: '用户授权 Token 已过期且未能自动续期。',
      action: '到管理后台「飞书授权」重新授权。' }
  }
  // 已授权但上次抓取出错：亮出真实错误，别再只显示「已授权」
  if (status.last_run?.error) {
    return { level: 'error', icon: '⚠️', title: '上次抓取出错',
      detail: status.last_run.error,
      action: '点「诊断连接」排查；若提示机器人不在群，请把机器人拉进目标群。' }
  }
  return null
})

async function runDiagnose() {
  diagnosing.value = true
  try {
    const { data } = await axios.get('/api/feishu/diagnose')
    diagnosis.value = data
    // 诊断后顺带刷新状态（token 可能已续期）
    await loadStatus()
  } catch (e) {
    diagnosis.value = { ok: false, steps: [
      { step: 'request', ok: false, msg: '诊断请求失败：' + (e.response?.data?.detail || e.message) }
    ] }
  } finally { diagnosing.value = false }
}
function stepName(s) {
  return { creds: '1. 应用凭据', token: '2. 获取 Token', chats: '3. 群列表',
           messages: '4. 读取消息', request: '请求' }[s] || s
}

// ── 搜索（即时搜索 + 清除 + 命中高亮）──────────────────────────
let _searchTimer = null
function onSearchInput() {
  clearTimeout(_searchTimer)
  _searchTimer = setTimeout(() => loadMessages(1), 350)
}
function submitSearch() {
  pushRecent(search.value)
  loadMessages(1)
}
function clearSearch() { search.value = ''; loadMessages(1) }
function resetAllFilters() {
  search.value = ''; activeChat.value = ''; dateRange.value = ''
  onlyImages.value = false; onlyVideos.value = false; loadMessages(1)
}

// 把命中的搜索词包成 <mark>（跳过 HTML 标签内部，避免破坏链接/标签）
function markSearch(html) {
  const q = (search.value || '').trim()
  if (!q) return html
  const esc = escapeHtml(q).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  try {
    return html.replace(new RegExp(`(${esc})(?![^<]*>)`, 'gi'), '<mark>$1</mark>')
  } catch { return html }
}

// ── 置顶标签 ────────────────────────────────────────────────
const hasPins = computed(() => pinned.value.length > 0)
// 标签栏可点的群：有置顶就只显示置顶（按置顶顺序），否则显示全部群
const tabGroups = computed(() => {
  if (!hasPins.value) return groups.value
  const map = new Map(groups.value.map(g => [g.chat_id, g]))
  return pinned.value.map(id => map.get(id)).filter(Boolean)
})
function isPinned(id) { return pinned.value.includes(id) }
function _savePinnedServer() {
  // pinned 服务端持久化（跨设备一致）；乐观更新本地后异步落库，失败不回滚（下次 loadGroups 校正）
  axios.put('/api/feishu/groups/prefs', { pinned: [...pinned.value] }).catch(() => {})
}
function togglePin(id) {
  const i = pinned.value.indexOf(id)
  if (i >= 0) pinned.value.splice(i, 1)
  else pinned.value.push(id)
  _savePinnedServer()
}
function pinToTop(id) {
  // 置顶到最前：移到 pinned 列表首位（已在置顶则上提，未置顶则加入并置首）
  const i = pinned.value.indexOf(id)
  if (i >= 0) pinned.value.splice(i, 1)
  pinned.value.unshift(id)
  _savePinnedServer()
}

// ── 标签栏拖拽排序（仅置顶模式：拖动调整 pinned 顺序，服务端持久）──
const chipDrag = reactive({ from: -1, over: -1 })
function onChipDragStart(e, idx) {
  if (!hasPins.value) { e.preventDefault(); return }
  chipDrag.from = idx
  e.dataTransfer.effectAllowed = 'move'
  try { e.dataTransfer.setData('text/plain', String(idx)) } catch {}
}
function onChipDragEnd() { chipDrag.from = -1; chipDrag.over = -1 }
function onChipDragOver(idx) {
  if (chipDrag.from < 0 || chipDrag.from === idx) return
  chipDrag.over = idx
}
function onChipDragLeave(idx) { if (chipDrag.over === idx) chipDrag.over = -1 }
function onChipDrop(dropIdx) {
  const from = chipDrag.from
  chipDrag.from = -1; chipDrag.over = -1
  if (from < 0 || from === dropIdx) return
  const arr = [...pinned.value]
  const [moved] = arr.splice(from, 1)
  arr.splice(dropIdx, 0, moved)
  pinned.value = arr
  _savePinnedServer()
}

// ── 自选汇总群（空=全部）────────────────────────────────────
function isSummarySel(id) {
  return summarySel.value.length ? summarySel.value.includes(id) : true
}
function toggleSummaryGroup(id) {
  if (!summarySel.value.length) {
    // 从「全部」首次取消某群：先展开成显式全集再去掉它
    summarySel.value = groups.value.map(g => g.chat_id).filter(x => x !== id)
  } else {
    const i = summarySel.value.indexOf(id)
    if (i >= 0) summarySel.value.splice(i, 1)
    else summarySel.value.push(id)
    // 选满即等价于「全部」，回到空集（用全局缓存更省）
    if (summarySel.value.length === groups.value.length) summarySel.value = []
  }
  _saveLocalPrefs()
  loadSummary()
}
function selectAllSummary() { summarySel.value = []; _saveLocalPrefs(); loadSummary() }
// 汇总请求参数：全部/空 → 不传（走全局当日汇总），子集 → 传 chat_id 串
const summaryParam = computed(() => {
  const n = summarySel.value.length
  if (!n || n === groups.value.length) return undefined
  return summarySel.value.join(',')
})

// 汇总范围群名
const summaryGroups = computed(() =>
  summarySel.value.length ? groups.value.filter(g => summarySel.value.includes(g.chat_id)) : groups.value)
const summaryGroupNames = computed(() => summaryGroups.value.map(g => g.name).join(' · '))
const summaryGroupLabel = computed(() => {
  const arr = summaryGroups.value
  if (!arr.length) return '未选择群'
  if (arr.length <= 4) return summaryGroupNames.value
  return `${arr.slice(0, 4).map(g => g.name).join(' · ')} 等 ${arr.length} 群`
})

// 按日期分组（保持后端的倒序）
const grouped = computed(() => {
  const out = []
  let cur = null
  for (const m of messages.value) {
    const d = dayLabel(m.created_at)
    if (!cur || cur.date !== d) { cur = { date: d, items: [] }; out.push(cur) }
    cur.items.push(m)
  }
  return out
})

const lightbox = reactive({ open: false, url: '' })
function openLightbox(urls, i) { lightbox.url = urls[i] || ''; lightbox.open = true }
function onImgError(e) { if (e?.target) e.target.style.display = 'none' }
function onVideoError(e) { if (e?.target) e.target.style.display = 'none' }

const todayStr = new Date().toLocaleDateString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' })

function renderMarkdown(text) {
  if (!text) return ''
  try { return marked.parse(text) }
  catch { return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;') }
}
function fmtRange(a, b) {
  const f = s => { const d = new Date(s); return isNaN(d) ? '' : d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) }
  return a ? `${f(a)} → ${f(b)}` : ''
}

// ── 时间格式化 ──────────────────────────────────────────────
function fmtTime(s) {
  if (!s) return ''
  try {
    const d = new Date(s)
    if (isNaN(d.getTime())) return s
    return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
  } catch { return s }
}
function fmtClock(s) {
  try {
    const d = new Date(s)
    if (isNaN(d.getTime())) return ''
    return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
  } catch { return '' }
}
function dayLabel(s) {
  try {
    const d = new Date(s)
    if (isNaN(d.getTime())) return '未知日期'
    const today = new Date(); today.setHours(0, 0, 0, 0)
    const that = new Date(d); that.setHours(0, 0, 0, 0)
    const diff = Math.round((today - that) / 86400000)
    if (diff === 0) return '今天'
    if (diff === 1) return '昨天'
    return d.toLocaleDateString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', weekday: 'short' })
  } catch { return '未知日期' }
}

// ── 群头像（取群名首字 + 稳定配色）──────────────────────────
const COLORS = ['#2563eb', '#0891b2', '#7c3aed', '#db2777', '#ea580c', '#16a34a', '#ca8a04', '#dc2626']
function chatColor(key) {
  const s = String(key || '')
  let h = 0
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0
  return COLORS[h % COLORS.length]
}
function avatarChar(name) {
  const s = (name || '群').trim()
  return s ? s[0] : '群'
}

// ── 内容渲染：图片 + 话题标签 + 链接 ────────────────────────
const IMG_MD = /!\[[^\]]*\]\((https?:\/\/[^\s)]+)\)/g
const IMG_BARE = /(https?:\/\/[^\s)]+\.(?:jpg|jpeg|png|gif|webp)(?:\?[^\s)]*)?)/gi
// 视频直链（.mp4 等）：震哥62 等第三方同步群的视频以卡片里公网 mp4 链接形式存在，
// 前端 <video> 直播（pic.guhai888.cn 支持 Range、无 Referer 校验，无需后端代理）。
// [^\s)\\] 排除空白/右括号/反斜杠转义；非贪婪到扩展名，再吃可选 query。
const VIDEO_URL = /https?:\/\/[^\s)\\]+?\.(?:mp4|mov|avi|mkv|webm|m4v)(?:\?[^\s)\\]*)?/gi
const VIDEO_URL_TEST = /https?:\/\/[^\s)\\]+?\.(?:mp4|mov|avi|mkv|webm|m4v)(?:\?[^\s)\\]*)?/i

function escapeHtml(t) {
  return t.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}
// 文本片段高亮：#话题# → chip，裸链接 → a，换行 → <br>
function highlight(text) {
  let html = escapeHtml(text)
  html = html.replace(/#([^#\n]{1,30})#/g, '<span class="tag">#$1#</span>')
  html = html.replace(/(https?:\/\/[^\s<]+)/g, '<a href="$1" target="_blank" rel="noopener">$1</a>')
  return html.replace(/\n/g, '<br>')
}

// 把整体清洗（去全角空格噪声/多余空行），并切成 图片/文本 片段
function renderSegments(m) {
  let raw = m.content_text || ''
  if (!raw) return [{ type: 'text', text: `[${m.msg_type || '非文本'}消息]`, html: `<span class="muted">[${m.msg_type || '非文本'}消息]</span>` }]

  // 收集图片 URL
  const imgs = []
  let mt
  IMG_MD.lastIndex = 0
  while ((mt = IMG_MD.exec(raw)) !== null) imgs.push(mt[1])
  let textOnly = raw.replace(IMG_MD, ' ')
  IMG_BARE.lastIndex = 0
  while ((mt = IMG_BARE.exec(textOnly)) !== null) imgs.push(mt[1])
  textOnly = textOnly.replace(IMG_BARE, ' ')
  // 收集视频 URL（震哥62 等群的视频以卡片里公网 mp4 链接形式存在）
  const vids = []
  VIDEO_URL.lastIndex = 0
  while ((mt = VIDEO_URL.exec(textOnly)) !== null) vids.push(mt[0])
  textOnly = textOnly.replace(VIDEO_URL, ' ')
  // 移除视频链接的空包裹残留（如「自定义【】()」抽走 url 后剩下的空括号）
  textOnly = textOnly.replace(/【】\s*\(\s*\)/g, ' ').replace(/\[[^\]]*\]\s*\(\s*\)/g, ' ')

  // 清洗：全角空格→普通空格、压缩 3+ 空行、首尾裁剪
  textOnly = textOnly.replace(/　/g, ' ').replace(/[ \t]+\n/g, '\n')
                     .replace(/\n{3,}/g, '\n\n').trim()

  const segs = []
  if (textOnly) segs.push({ type: 'text', text: textOnly, html: markSearch(highlight(textOnly)) })
  for (const u of imgs) segs.push({ type: 'image', url: u })
  for (const u of vids) segs.push({ type: 'video', url: u })
  return segs.length ? segs : [{ type: 'text', text: '', html: '' }]
}
function isVideoMsg(m) { return VIDEO_URL_TEST.test(m.content_text || '') }

// ── 图片/视频文字（OCR）：长文本默认折叠，点击展开 ───────────
const ocrExpand = ref({})   // { message_id: true }
function toggleOcr(m) {
  const id = m.message_id
  ocrExpand.value[id] = !ocrExpand.value[id]
}

// ── 数据加载 ────────────────────────────────────────────────
async function loadStatus() {
  try {
    Object.assign(status, (await axios.get('/api/feishu/status')).data)
    statusLoaded.value = true
  } catch (e) { /* ignore */ }
}
async function loadGroups() {
  try {
    const { data } = await axios.get('/api/feishu/groups')
    groups.value = data.groups || []
    const ids = new Set(groups.value.map(g => g.chat_id))
    const serverPinned = (data.pinned || []).filter(id => ids.has(id))
    if (serverPinned.length) {
      pinned.value = serverPinned
      _clearLocalPinned()   // 服务端已有，清掉本地残留
    } else {
      // 一次性迁移：服务端无置顶但本地 localStorage 有 -> 推到服务端持久化
      const local = _readLocalPinned().filter(id => ids.has(id))
      if (local.length) {
        pinned.value = local
        axios.put('/api/feishu/groups/prefs', { pinned: local })
          .then(() => _clearLocalPinned())
          .catch(() => {})
      }
    }
  } catch (e) { groups.value = [] }
  restoreLocalPrefs()
}
async function loadMessages(p = 1, silent = false) {
  if (!silent) loading.value = true
  page.value = p
  try {
    const { data } = await axios.get('/api/feishu/messages', {
      params: {
        page: p, page_size: pageSize,
        search: search.value || undefined,
        chat_id: activeChat.value || undefined,
        dedup: !activeChat.value && dedup.value ? true : undefined,
        ...dateRangeParams(),
        has_image: onlyImages.value ? true : undefined,
        has_video: onlyVideos.value ? true : undefined,
      },
    })
    messages.value = data.messages || []
    total.value = data.total || 0
    // 有结果时把搜索词记进最近搜索
    if (search.value && data.total > 0 && !silent) pushRecent(search.value)
  } catch (e) {
    // 静默轮询失败时保留现有列表，不清空打断阅读
    if (!silent) { messages.value = []; total.value = 0 }
  } finally { if (!silent) loading.value = false }
}
async function refresh() {
  refreshing.value = true
  try {
    await axios.post('/api/feishu/refresh')
    await Promise.all([loadStatus(), loadGroups(), loadMessages(1)])
  } catch (e) { /* ignore */ } finally { refreshing.value = false }
}
function pickGroup(chatId) {
  activeChat.value = chatId
  loadMessages(1)
}

// ── 翻页：切到新页后滚到列表顶，免得每次都得拉到最底 ──
const feedTopRef = ref(null)
async function gotoPage(p) {
  if (p < 1 || p > totalPages.value) return
  await loadMessages(p)
  nextTick(() => {
    const el = feedTopRef.value
    const scroller = el?.closest('.page-content') || (typeof document !== 'undefined' && document.querySelector('.page-content'))
    if (!scroller) return
    if (el) {
      scroller.scrollTop += el.getBoundingClientRect().top - scroller.getBoundingClientRect().top - 8
    } else {
      scroller.scrollTop = 0
    }
  })
}

// ── 群标签设置 ──────────────────────────────────────────────
function toggleSettings() {
  showSettings.value = !showSettings.value
  if (showSettings.value) {
    draft.value = groups.value.map(g => ({
      chat_id: g.chat_id,
      name: g.name,
      markersStr: (g.markers || []).join(', '),
      in_summary: g.in_summary !== false,
      pinned: isPinned(g.chat_id),
    }))
  }
}
function moveGroup(i, dir) {
  const j = i + dir
  if (j < 0 || j >= draft.value.length) return
  const arr = draft.value
  ;[arr[i], arr[j]] = [arr[j], arr[i]]
}

// ── 设置面板拖拽排序（拖动整行调整 draft 顺序，保存时落库）──
const rowDrag = reactive({ from: -1, over: -1 })
function onRowDragStart(e, i) {
  rowDrag.from = i
  e.dataTransfer.effectAllowed = 'move'
  try { e.dataTransfer.setData('text/plain', String(i)) } catch {}
}
function onRowDragEnd() { rowDrag.from = -1; rowDrag.over = -1 }
function onRowDragOver(i) {
  if (rowDrag.from < 0 || rowDrag.from === i) return
  rowDrag.over = i
}
function onRowDragLeave(i) { if (rowDrag.over === i) rowDrag.over = -1 }
function onRowDrop(i) {
  const from = rowDrag.from
  rowDrag.from = -1; rowDrag.over = -1
  if (from < 0 || from === i) return
  const [moved] = draft.value.splice(from, 1)
  draft.value.splice(i, 0, moved)
}
async function saveGroupPrefs() {
  savingPrefs.value = true
  const order = draft.value.map(g => g.chat_id)
  const summarySel = draft.value.filter(g => g.in_summary).map(g => g.chat_id)
  // 置顶：增删式更新，保留标签栏拖拽出来的既有顺序，新勾选的追加到末尾。
  // 设置面板的「置顶」勾选只管「谁置顶」，置顶顺序仍由标签栏拖拽控制，两入口不互相覆盖。
  const wantPin = new Set(draft.value.filter(g => g.pinned).map(g => g.chat_id))
  const pinnedSel = [
    ...pinned.value.filter(id => wantPin.has(id)),
    ...draft.value.filter(g => g.pinned && !pinned.value.includes(g.chat_id)).map(g => g.chat_id),
  ]
  const markers = {}
  for (const g of draft.value) {
    const list = (g.markersStr || '').split(/[,，;；\s]+/).map(s => s.trim()).filter(Boolean)
    if (list.length) markers[g.chat_id] = list
  }
  try {
    const { data } = await axios.put('/api/feishu/groups/prefs', { order, summary: summarySel, markers, pinned: pinnedSel })
    groups.value = data.groups || []
    pinned.value = data.pinned || []   // 与标签栏「＋标签」入口双向同步
    showSettings.value = false
    await loadMessages(1)
  } catch (e) { /* ignore */ } finally { savingPrefs.value = false }
}

// ── 每日汇总 ────────────────────────────────────────────────
async function loadSummary() {
  try {
    const params = { groups: summaryParam.value }
    if (summaryCustomTime.value) {
      // 自定义时间窗：不传 date，后端按 end 所在日 + 时间指纹取缓存
      if (summaryStart.value) params.start = summaryStart.value
      if (summaryEnd.value) params.end = summaryEnd.value
    } else {
      params.date = summaryDay.value || undefined
    }
    const { data } = await axios.get('/api/feishu/summary', { params })
    Object.assign(summary, data)
  } catch (e) { /* ignore */ }
}
async function loadSummaryDates() {
  try { summaryDates.value = (await axios.get('/api/feishu/summary/list')).data.items || [] }
  catch (e) { summaryDates.value = [] }
}
let _summaryPollTimer = null
async function refreshSummary() {
  if (summaryLoading.value) return
  summaryLoading.value = true
  let polling = false
  try {
    // 截止时间默认是「现在」：若仍为今天则顺延到当前时刻，再抓取 + 汇总
    if (isToday(summaryEnd.value)) summaryEnd.value = _dtLocal(new Date())
    const params = { groups: summaryParam.value }
    if (summaryCustomTime.value) {
      if (summaryStart.value) params.start = summaryStart.value
      if (summaryEnd.value) params.end = summaryEnd.value
    }
    const { data } = await axios.post('/api/feishu/summary/refresh', null, { params })
    summaryDay.value = ''
    if (data.status === 'fresh') {
      // 3 分钟内刚生成过：直接读缓存，不重跑 AI
      summary.summary = data.message || '汇总已是最新'
      await loadSummary()
      await loadSummaryDates()
    } else {
      // started / already_running：后台生成，前端轮询直到完成（不再同步卡等）
      polling = true
      summary.summary = '汇总后台生成中，完成后自动刷新…'
      _pollSummaryRefresh(data.key)
    }
  } catch (e) {
    summary.summary = '汇总生成失败：' + (e.response?.data?.detail || e.message)
  } finally {
    if (!polling) summaryLoading.value = false
  }
}
// 轮询后台汇总生成状态：running=false 即拉结果，5 分钟超时兜底
function _pollSummaryRefresh(key) {
  if (_summaryPollTimer) clearTimeout(_summaryPollTimer)
  const startedAt = Date.now()
  const TIMEOUT = 5 * 60 * 1000
  const tick = async () => {
    try {
      const { data } = await axios.get('/api/feishu/summary/refresh/status',
        { params: key ? { key } : {} })
      if (!data.running) {
        if (data.error) {
          summary.summary = '汇总生成失败：' + data.error
        } else {
          await loadSummary()
          await loadSummaryDates()
          if (summaryEnd.value) {
            lastSummaryEnd.value = summaryEnd.value
            _saveLocalPrefs()
          }
        }
        summaryLoading.value = false
        return
      }
    } catch (e) { /* 忽略单次轮询错误，继续下一次 */ }
    if (Date.now() - startedAt > TIMEOUT) {
      summary.summary = '后台仍在生成，请稍后回来刷新查看'
      summaryLoading.value = false
      return
    }
    _summaryPollTimer = setTimeout(tick, 3000)
  }
  _summaryPollTimer = setTimeout(tick, 3000)
}

// 改自定义时间 -> 清历史日期，按新时间窗取缓存
function onSummaryTimeInput() {
  summaryDay.value = ''
  loadSummary()
}
// 选历史日期 -> 恢复默认时间窗，走当日存档
function onPickSummaryDay() {
  summaryStart.value = ''
  summaryEnd.value = ''
  loadSummary()
}
function resetSummaryWindow() {
  // 「恢复默认」= 起始回到上次最后时间、截止回到现在
  summaryDay.value = ''
  initSummaryWindow()
  loadSummary()
}
async function switchSummary() {
  mode.value = 'summary'
  // 首次进入或时间窗被清空时：起始=上次最后时间，截止=现在（直接显示）
  if (!summaryStart.value && !summaryEnd.value && !summaryDay.value) {
    initSummaryWindow()
  }
  if (!summaryDates.value.length) await loadSummaryDates()
  await loadSummary()
}

// ── 自动刷新：每分钟拉一轮状态 + 首页消息（仅消息检索页、页面可见时）────────
let _pollTimer = null
async function pollTick() {
  if (!autoRefresh.value || mode.value !== 'messages') return
  if (typeof document !== 'undefined' && document.hidden) return
  await loadStatus()
  // 只在停留首页、且未翻页阅读时静默刷新，避免打断正在看的内容
  if (page.value === 1) await loadMessages(1, true)
}

// ── 键盘快捷键：/ 聚焦搜索，Esc 清除/失焦 ────────────────────
function onKeydown(e) {
  const tag = (e.target?.tagName || '').toLowerCase()
  const inField = tag === 'input' || tag === 'textarea'
  if (e.key === '/' && !inField) {
    e.preventDefault()
    searchInputRef.value?.focus()
  } else if (e.key === 'Escape' && document.activeElement === searchInputRef.value) {
    if (search.value) { search.value = ''; loadMessages(1) }
    else searchInputRef.value?.blur()
  }
}

onMounted(async () => {
  await Promise.all([loadStatus(), loadGroups()])
  await loadMessages(1)
  _pollTimer = setInterval(pollTick, 60_000)
  if (typeof document !== 'undefined') document.addEventListener('keydown', onKeydown)
})
onUnmounted(() => {
  if (_pollTimer) clearInterval(_pollTimer)
  if (_summaryPollTimer) clearTimeout(_summaryPollTimer)
  if (typeof document !== 'undefined') document.removeEventListener('keydown', onKeydown)
})
</script>

<style scoped>
.fs-view { padding: 18px 24px 40px; max-width: 960px; margin: 0 auto; }

/* 模式切换 */
.mode-tabs { display: flex; gap: 6px; margin-bottom: 16px; flex-wrap: wrap; }
.mode-tab {
  padding: 7px 18px; border-radius: var(--radius-md); cursor: pointer;
  font-size: 13px; font-weight: 600; border: 1px solid var(--border);
  background: var(--bg-base); color: var(--text-2);
  transition: all .15s;
}
.mode-tab.active { background: var(--accent); color: #fff; border-color: var(--accent); }
.mode-tab:hover:not(.active) { color: var(--text-1); background: var(--bg-hover); }
.mode-tab.gear { margin-left: auto; }

/* ── 鉴权诊断条 ── */
.auth-issue {
  display: flex; align-items: flex-start; gap: 12px;
  background: var(--bg-base); border: 1px solid var(--border);
  border-left: 4px solid var(--warning);
  border-radius: var(--radius-md); padding: 12px 14px; margin-bottom: 14px;
}
.auth-issue.error { border-left-color: var(--danger, var(--danger)); }
.ai-icon { font-size: 20px; line-height: 1.4; flex-shrink: 0; }
.ai-body { flex: 1; min-width: 0; }
.ai-title { font-size: 13.5px; font-weight: 700; color: var(--text-1); margin-bottom: 2px; }
.ai-detail { font-size: 12.5px; color: var(--text-2); line-height: 1.6; word-break: break-word; }
.ai-action { font-size: 12px; color: var(--accent); margin-top: 4px; }

/* ── 诊断面板 ── */
.diag-panel {
  background: var(--bg-base); border: 1px solid var(--border);
  border-radius: var(--radius-md); padding: 14px 16px; margin-bottom: 14px;
}
.diag-head { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; }
.dh-title { font-size: 13.5px; font-weight: 700; color: var(--text-1); }
.dh-verdict { font-size: 11.5px; padding: 2px 9px; border-radius: 20px; font-weight: 600; }
.dh-verdict.ok { color: var(--success); background: rgba(22,163,74,.1); }
.dh-verdict.fail { color: var(--danger, var(--danger)); background: rgba(220,38,38,.1); }
.dh-close {
  margin-left: auto; border: none; background: var(--bg-hover); color: var(--text-3);
  width: 22px; height: 22px; border-radius: 50%; cursor: pointer; font-size: 12px; padding: 0;
}
.dh-close:hover { color: var(--text-1); }
.diag-steps { display: flex; flex-direction: column; gap: 8px; }
.diag-step { display: flex; gap: 10px; align-items: flex-start; }
.ds-mark {
  flex-shrink: 0; width: 20px; height: 20px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  font-size: 12px; font-weight: 700; color: #fff;
}
.diag-step.ok .ds-mark { background: var(--success); }
.diag-step.fail .ds-mark { background: var(--danger, var(--danger)); }
.ds-content { flex: 1; min-width: 0; }
.ds-name { font-size: 12.5px; font-weight: 600; color: var(--text-1); }
.ds-msg { font-size: 12px; color: var(--text-2); line-height: 1.55; word-break: break-word; }
.diag-meta { margin-top: 12px; padding-top: 10px; border-top: 1px solid var(--border);
  font-size: 11.5px; color: var(--text-3); display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.dm-label { color: var(--text-2); font-weight: 600; }
.diag-meta code { background: var(--bg-hover); padding: 1px 6px; border-radius: 4px; color: var(--text-1); }
.dm-hint { color: var(--text-3); }
.diag-foot { margin-top: 8px; font-size: 11.5px; color: var(--text-3); }
.diag-foot b { color: var(--text-1); }

/* 群标签设置面板 */
.settings-panel {
  background: var(--bg-base); border: 1px solid var(--border);
  border-radius: var(--radius-md); padding: 14px 16px; margin-bottom: 16px;
}
.set-head { margin-bottom: 12px; }
.set-head h3 { font-size: 14px; font-weight: 700; color: var(--text-1); margin: 0 0 4px; }
.set-note { font-size: 11px; color: var(--text-3); line-height: 1.6; }
.set-note code { background: var(--bg-hover); padding: 0 4px; border-radius: 4px; }
.set-list { display: flex; flex-direction: column; gap: 8px; }
.set-row { display: flex; align-items: center; gap: 10px; }
.set-order { display: flex; flex-direction: column; gap: 2px; }
.ord-btn {
  width: 22px; height: 16px; line-height: 14px; font-size: 10px; cursor: pointer;
  border: 1px solid var(--border); background: var(--bg-base); color: var(--text-2);
  border-radius: 4px; padding: 0;
}
.ord-btn:hover:not(:disabled) { color: var(--text-1); background: var(--bg-hover); }
.ord-btn:disabled { opacity: .35; cursor: not-allowed; }
.set-name { width: 120px; font-size: 12.5px; font-weight: 600; color: var(--text-1);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; flex-shrink: 0; }
.set-marker {
  flex: 1; min-width: 0; background: var(--bg-elev, var(--bg-base));
  border: 1px solid var(--border); border-radius: var(--radius-md); color: var(--text-1);
  padding: 5px 9px; font-size: 12px; outline: none;
}
.set-marker:focus { border-color: var(--accent); }
.set-sum { display: inline-flex; align-items: center; gap: 4px; font-size: 12px;
  color: var(--text-2); white-space: nowrap; cursor: pointer; }
.set-pin { display: inline-flex; align-items: center; gap: 4px; font-size: 12px;
  color: var(--text-2); white-space: nowrap; cursor: pointer; }
.set-row.pinned { background: var(--bg-hover); border-radius: var(--radius-sm); }
.set-row.pinned .set-pin { color: var(--accent); font-weight: 600; }
.set-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 14px; }
.set-row[draggable="true"] { cursor: grab; border-radius: var(--radius-sm); }
.set-row[draggable="true"]:active { cursor: grabbing; }
.set-row.dragging { opacity: .35; background: var(--bg-hover); }
.set-row.dragover { box-shadow: inset 0 2px 0 0 var(--accent); }

/* 群标签 */
.quick-chips { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 12px; }
.chip {
  display: inline-flex; align-items: center; gap: 6px;
  padding: 5px 12px; border-radius: 20px; cursor: pointer; font-size: 12.5px;
  border: 1px solid var(--border); background: var(--bg-base); color: var(--text-2);
  transition: all .15s;
}
.chip:hover:not(:disabled) { color: var(--text-1); background: var(--bg-hover); }
.chip.on { background: var(--accent); color: #fff; border-color: var(--accent); }
.chip-mark { font-size: 10px; padding: 0 5px; border-radius: 8px;
  background: rgba(255,255,255,.18); }
.chip:not(.on) .chip-mark { background: var(--bg-hover); color: var(--text-3); }
.chip.add { border-style: dashed; color: var(--text-3); }
.chip.add.on { background: var(--bg-hover); color: var(--text-1); border-style: solid; }
.chip[draggable="true"] { cursor: grab; }
.chip[draggable="true"]:active { cursor: grabbing; }
.chip.dragging { opacity: .4; }
.chip.dragover { border-color: var(--accent); box-shadow: 0 0 0 2px rgba(37,99,235,.18); transform: translateY(-1px); }

/* 置顶挑选 */
.pin-picker {
  background: var(--bg-base); border: 1px solid var(--border);
  border-radius: var(--radius-md); padding: 12px 14px; margin-bottom: 12px;
}
.pin-tip { font-size: 11.5px; color: var(--text-3); line-height: 1.6; margin-bottom: 10px; }
.pin-tip b { color: var(--warning); }
.pin-list { display: flex; gap: 8px; flex-wrap: wrap; }
.pin-item {
  display: inline-flex; align-items: center; gap: 5px;
  padding: 5px 11px; border-radius: 20px; cursor: pointer; font-size: 12.5px;
  border: 1px solid var(--border); background: var(--bg-base); color: var(--text-2);
}
.pin-item:hover { background: var(--bg-hover); color: var(--text-1); }
.pin-item.pinned { border-color: var(--accent); color: var(--text-1); }
.pin-item .star { font-size: 13px; color: var(--text-3); }
.pin-item.pinned .star { color: #f59e0b; }
.pin-top {
  font-size: 12px; line-height: 1; padding: 2px 3px; border-radius: 4px;
  opacity: .55; transition: opacity .15s, background .15s;
}
.pin-top:hover { opacity: 1; background: var(--bg-hover); }

/* ── 搜索工具条 ── */
.search-toolbar {
  display: flex; align-items: center; gap: 18px; flex-wrap: wrap;
  margin-bottom: 10px;
}
.st-group { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.st-label { font-size: 11.5px; color: var(--text-3); font-weight: 600; }
.st-chip {
  padding: 4px 11px; border-radius: 20px; cursor: pointer; font-size: 12px;
  border: 1px solid var(--border); background: var(--bg-base); color: var(--text-2);
  transition: all .15s;
}
.st-chip:hover { background: var(--bg-hover); color: var(--text-1); }
.st-chip.on { background: var(--accent); color: #fff; border-color: var(--accent); }
.st-toggle { display: inline-flex; align-items: center; gap: 4px; font-size: 12px;
  color: var(--text-2); cursor: pointer; }

/* 最近搜索 */
.recent-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-bottom: 12px; }
.recent-label { font-size: 11.5px; color: var(--text-3); font-weight: 600; }
.recent-chip {
  padding: 3px 10px; border-radius: 20px; cursor: pointer; font-size: 11.5px;
  border: 1px dashed var(--border); background: transparent; color: var(--text-3);
  transition: all .15s;
}
.recent-chip:hover { color: var(--accent); border-color: var(--accent); border-style: solid; }

/* 自选汇总群 */
.sum-groups {
  background: var(--bg-base); border: 1px solid var(--border);
  border-radius: var(--radius-md); padding: 12px 14px; margin-bottom: 14px;
}
.sg-head { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
.sg-label { font-size: 12.5px; font-weight: 700; color: var(--text-1); }
.sg-count { font-size: 11.5px; color: var(--text-3); }
.link-btn {
  margin-left: auto; background: none; border: none; cursor: pointer;
  font-size: 12px; color: var(--accent); padding: 0;
}
.link-btn:disabled { color: var(--text-3); cursor: default; }
.sg-chips { display: flex; gap: 8px; flex-wrap: wrap; }
.sg-chip {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 5px 11px; border-radius: 20px; cursor: pointer; font-size: 12.5px;
  border: 1px solid var(--border); background: var(--bg-base); color: var(--text-3);
}
.sg-chip:hover { background: var(--bg-hover); }
.sg-chip.on { border-color: var(--accent); color: var(--text-1); background: rgba(37,99,235,.08); }
.sg-tick { font-size: 11px; color: var(--accent); width: 10px; }

.btn.sm { padding: 5px 11px; font-size: 11.5px; }

.dedup-toggle { display: inline-flex; align-items: center; gap: 4px; font-size: 12px;
  color: var(--text-2); white-space: nowrap; cursor: pointer; }

/* 汇总 */
.summary-wrap { }
.sum-header { display: flex; align-items: center; justify-content: space-between;
  gap: 14px; flex-wrap: wrap; margin-bottom: 8px; }
.sum-note { font-size: 11.5px; color: var(--text-3); margin: 0 0 14px; line-height: 1.6; }
.sum-time { display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  margin: 0 0 10px; font-size: 12px; color: var(--text-3); }
.sum-time .st-label { font-weight: 600; color: var(--text-2); }
.sum-time .st-sep { color: var(--text-3); }
.sum-time .time-input { font-size: 12.5px; padding: 5px 8px; border: 1px solid var(--border);
  border-radius: var(--radius-sm); background: var(--bg-base); color: var(--text-1); }
.sum-time .time-input:focus { border-color: var(--accent); outline: none; }
.sum-time .st-hint { color: var(--text-3); }
.sum-meta { font-size: 11px; color: var(--text-3); margin-bottom: 10px; }
.sum-body { background: var(--bg-base); border: 1px solid var(--border);
  border-radius: var(--radius-md); padding: 16px 18px; }
.md { font-size: 13.5px; color: var(--text-1); line-height: 1.75; word-break: break-word; }
.md :deep(h2) { font-size: 15px; font-weight: 700; margin: 18px 0 8px; color: var(--text-1);
  border-bottom: 1px solid var(--border); padding-bottom: 5px; }
.md :deep(h2:first-child) { margin-top: 0; }
.md :deep(h3) { font-size: 13.5px; font-weight: 700; margin: 12px 0 6px; }
.md :deep(ul), .md :deep(ol) { padding-left: 20px; margin: 6px 0; }
.md :deep(li) { margin: 3px 0; }
.md :deep(p) { margin: 6px 0; }
.md :deep(strong) { color: var(--accent); }
.md :deep(table) { border-collapse: collapse; width: 100%; margin: 8px 0; font-size: 12.5px; }
.md :deep(th), .md :deep(td) { border: 1px solid var(--border); padding: 5px 8px; text-align: left; }
.md :deep(code) { background: var(--bg-hover); padding: 1px 5px; border-radius: 4px; font-size: 12px; }

/* 顶栏 */
.fs-header {
  display: flex; align-items: center; justify-content: space-between;
  gap: 14px; flex-wrap: wrap; margin-bottom: 16px;
}
.header-left { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.fs-title { font-size: 20px; font-weight: 700; color: var(--text-1); margin: 0; }
.status-pills { display: flex; gap: 6px; flex-wrap: wrap; }
.pill {
  font-size: 11px; padding: 3px 9px; border-radius: 20px;
  background: var(--bg-hover); color: var(--text-3); border: 1px solid var(--border);
  white-space: nowrap;
}
.pill.ok { color: var(--success); border-color: rgba(22,163,74,.3); background: rgba(22,163,74,.08); }
.pill.warn { color: var(--warning); border-color: rgba(240,180,40,.3); background: rgba(240,180,40,.08); }

.header-right { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.search-wrap {
  display: inline-flex; align-items: center; gap: 6px;
  background: var(--bg-base); border: 1px solid var(--border);
  border-radius: var(--radius-md); padding: 0 10px; transition: all .15s;
}
.search-wrap:focus-within { border-color: var(--accent); box-shadow: 0 0 0 3px rgba(37,99,235,.12); }
.search-ico { font-size: 12px; opacity: .6; }
.search-box {
  background: transparent; border: none; color: var(--text-1);
  padding: 7px 2px; font-size: 12.5px; outline: none; width: 200px;
}
.search-clear {
  border: none; background: var(--bg-hover); color: var(--text-3);
  width: 18px; height: 18px; border-radius: 50%; cursor: pointer; font-size: 10px;
  line-height: 18px; padding: 0; flex-shrink: 0;
}
.search-clear:hover { color: var(--text-1); }
.chat-select {
  background: var(--bg-base); border: 1px solid var(--border);
  border-radius: var(--radius-md); color: var(--text-1);
  padding: 6px 10px; font-size: 12px; outline: none; max-width: 170px;
}
.chat-select:focus { border-color: var(--accent); }

/* 活跃筛选条 */
.filter-bar {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  background: var(--bg-base); border: 1px solid var(--border);
  border-radius: var(--radius-md); padding: 7px 12px; margin-bottom: 12px;
}
.filter-summary { font-size: 12px; color: var(--text-2); display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.fx-tag {
  display: inline-flex; align-items: center; gap: 5px;
  background: var(--bg-hover); border-radius: 20px; padding: 2px 4px 2px 9px; font-size: 11.5px;
}
.fx-tag b { color: var(--accent); }
.fx {
  border: none; background: rgba(0,0,0,.08); color: var(--text-2);
  width: 16px; height: 16px; border-radius: 50%; cursor: pointer; font-size: 9px;
  line-height: 16px; padding: 0; flex-shrink: 0;
}
.fx:hover { background: var(--danger, var(--danger)); color: #fff; }
.filter-count { margin-left: 6px; color: var(--text-3); }
.filter-reset {
  border: none; background: none; cursor: pointer; font-size: 12px;
  color: var(--accent); padding: 0; white-space: nowrap;
}
.filter-reset:hover { text-decoration: underline; }

/* 群名筛选输入（置顶挑选面板）*/
.group-filter {
  width: 100%; box-sizing: border-box; margin-bottom: 10px;
  background: var(--bg-elev, var(--bg-base)); border: 1px solid var(--border);
  border-radius: var(--radius-md); color: var(--text-1);
  padding: 6px 10px; font-size: 12px; outline: none;
}
.group-filter:focus { border-color: var(--accent); }
.pin-empty { font-size: 12px; color: var(--text-3); padding: 6px 2px; }

.btn {
  padding: 7px 15px; border-radius: var(--radius-md); border: 1px solid var(--accent);
  background: var(--accent); color: #fff; font-size: 12.5px; font-weight: 600; cursor: pointer;
  transition: all .15s;
}
.btn:hover:not(:disabled) { filter: brightness(1.08); }
.btn:disabled { opacity: .55; cursor: not-allowed; }
.btn.ghost { background: transparent; color: var(--text-2); border-color: var(--border); }
.btn.ghost:hover:not(:disabled) { color: var(--text-1); background: var(--bg-hover); }

.state { text-align: center; color: var(--text-3); padding: 56px 0; font-size: 13px; }
.state.sm { padding: 18px 0; font-size: 12px; }
.state.empty { display: flex; flex-direction: column; align-items: center; gap: 4px; }
.empty-icon { font-size: 40px; opacity: .5; margin-bottom: 6px; }
.hint { font-size: 11.5px; color: var(--text-3); margin-top: 4px; }
.spinner {
  width: 28px; height: 28px; border: 3px solid var(--border);
  border-top-color: var(--accent); border-radius: 50%;
  margin: 0 auto 12px; animation: fs-spin .8s linear infinite;
}
@keyframes fs-spin { to { transform: rotate(360deg); } }

/* 日期分隔 */
.date-divider { display: flex; align-items: center; gap: 10px; margin: 20px 0 10px; }
.date-divider::before, .date-divider::after {
  content: ''; flex: 1; height: 1px; background: var(--border);
}
.date-divider span {
  font-size: 11px; color: var(--text-3); font-weight: 600; white-space: nowrap;
  background: var(--bg-base); padding: 0 8px;
}

/* 消息流 */
.msg-feed { display: flex; flex-direction: column; }
.msg-card {
  display: flex; gap: 12px; padding: 12px 10px;
  border-radius: var(--radius-md);
  border-bottom: 1px solid var(--border);
  transition: background .12s;
}
.msg-card:hover { background: var(--bg-hover); }
.msg-card:last-child { border-bottom: none; }
.msg-card.system { opacity: .65; }
.msg-card.system .msg-text { font-style: italic; color: var(--text-3); }

.msg-avatar {
  flex-shrink: 0; width: 36px; height: 36px; border-radius: 10px;
  display: flex; align-items: center; justify-content: center;
  color: #fff; font-size: 15px; font-weight: 700; user-select: none;
}
.msg-main { flex: 1; min-width: 0; }
.msg-head { display: flex; align-items: baseline; gap: 8px; margin-bottom: 4px; flex-wrap: wrap; }
.msg-chat { font-size: 13px; font-weight: 600; color: var(--text-1); }
.msg-time { font-size: 11px; color: var(--text-3); }
.msg-type {
  font-size: 10px; padding: 0 6px; border-radius: 10px; line-height: 16px;
  background: var(--bg-hover); color: var(--text-3); border: 1px solid var(--border);
}

.msg-body { display: flex; flex-direction: column; gap: 8px; }
.msg-text {
  margin: 0; font-size: 13.5px; color: var(--text-1); line-height: 1.75;
  word-break: break-word; white-space: normal;
}
.msg-text :deep(.tag) {
  color: var(--accent); font-weight: 600;
  background: rgba(37,99,235,.08); padding: 0 4px; border-radius: 4px;
}
.msg-text :deep(a) { color: var(--accent); text-decoration: none; word-break: break-all; }
.msg-text :deep(a:hover) { text-decoration: underline; }
.msg-text :deep(.muted) { color: var(--text-3); font-style: italic; }
.msg-text :deep(mark) {
  background: rgba(240,180,40,.32); color: inherit;
  border-radius: 3px; padding: 0 1px; font-weight: 600;
}

.msg-img {
  max-width: min(320px, 100%); max-height: 360px; border-radius: var(--radius-md);
  border: 1px solid var(--border); cursor: zoom-in; object-fit: contain; display: block;
  transition: filter .15s, transform .15s;
}
.msg-img:hover { filter: brightness(1.04); transform: scale(1.01); }

.msg-video {
  max-width: min(320px, 100%); max-height: 360px; border-radius: var(--radius-md);
  border: 1px solid var(--border); display: block; background: #000;
}

.msg-ocr {
  margin-top: 4px; padding: 6px 9px; border-radius: var(--radius-sm);
  background: var(--bg-alt, #f5f6f8); border-left: 3px solid var(--accent, #3b82f6);
  font-size: 12.5px; line-height: 1.55; color: var(--text-2, #4b5563);
  cursor: pointer; word-break: break-word;
}
.msg-ocr .ocr-label { color: var(--text-3, #8a93a6); margin-right: 6px; font-weight: 600; white-space: nowrap; }
.msg-ocr .ocr-text { display: block; white-space: pre-wrap; }
.msg-ocr .ocr-text.clip {
  display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden;
}
.msg-ocr.on .ocr-text.clip { -webkit-line-clamp: unset; }

.pager { display: flex; align-items: center; justify-content: center; gap: 16px; margin-top: 24px; }
.pager-info { font-size: 12px; color: var(--text-3); }
.pager.top { margin-top: 4px; margin-bottom: 14px; }

/* lightbox */
.lightbox {
  position: fixed; inset: 0; z-index: 1000;
  background: rgba(0,0,0,.82); backdrop-filter: blur(2px);
  display: flex; align-items: center; justify-content: center; cursor: zoom-out;
}
.lb-img {
  max-width: 92vw; max-height: 88vh; object-fit: contain;
  border-radius: var(--radius-md); box-shadow: 0 8px 40px rgba(0,0,0,.5); cursor: default;
}
.lb-close {
  position: fixed; top: 18px; right: 22px; width: 38px; height: 38px;
  border-radius: 50%; border: none; cursor: pointer; font-size: 18px;
  background: rgba(255,255,255,.12); color: #fff; line-height: 1;
}
.lb-close:hover { background: rgba(255,255,255,.24); }
.fade-enter-active, .fade-leave-active { transition: opacity .2s; }
.fade-enter-from, .fade-leave-to { opacity: 0; }
.slide-enter-active, .slide-leave-active { transition: all .2s; }
.slide-enter-from, .slide-leave-to { opacity: 0; transform: translateY(-6px); }

@media (max-width: 768px) {
  .fs-view { padding: 12px 12px 32px; }
  .fs-header { gap: 10px; }
  .search-box { flex: 1; min-width: 120px; width: auto; }
  .chat-select { flex: 1; min-width: 110px; max-width: none; }
  .msg-img { max-width: 100%; }
  .set-row { flex-wrap: wrap; }
  .set-name { width: auto; flex: 1; }
  .set-marker { flex-basis: 100%; order: 5; }
  /* 筛选条窄屏换行，避免清除按钮挤掉筛选摘要 */
  .filter-bar { flex-wrap: wrap; }
  /* 放大触摸目标：排序按钮 + 搜索清除 */
  .ord-btn { width: 28px; height: 22px; line-height: 20px; font-size: 12px; }
  .search-clear { width: 24px; height: 24px; line-height: 24px; font-size: 12px; }
}
</style>
