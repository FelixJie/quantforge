<template>
  <div class="ds-view">
    <div class="ds-head">
      <div class="ds-head-left">
        <h2>每日汇总 <span class="qf-en">Daily Digest</span></h2>
        <div class="ds-meta" v-if="rec.generated_at">
          生成于 {{ fmtTime(rec.generated_at) }}
          <span v-if="rec.window_start"> · {{ fmtRange(rec.window_start, rec.window_end) }}</span>
          <span v-if="counts"> · {{ counts }}</span>
        </div>
      </div>
      <div class="ds-actions">
        <select v-model="period" class="chat-select" title="总结周期">
          <option value="default">昨日16点→现在</option>
          <option value="3d">近3天</option>
          <option value="7d">近7天</option>
          <option value="custom">自定义</option>
        </select>
        <template v-if="period === 'custom'">
          <input type="datetime-local" v-model="customStart" class="chat-select" />
          <span class="ds-sep">→</span>
          <input type="datetime-local" v-model="customEnd" class="chat-select" />
        </template>
        <select v-model="selId" class="chat-select" @change="onPick">
          <option :value="null">最新</option>
          <option v-for="it in list" :key="it.id" :value="it.id">
            {{ fmtTime(it.generated_at) }}（首{{ it.fenchuan_count }}/飞{{ it.feishu_count }}/荐{{ it.blog_count }}）
          </option>
        </select>
        <button class="btn" @click="refresh" :disabled="loading">
          {{ loading ? '生成中…' : '刷新汇总' }}
        </button>
      </div>
    </div>
    <p class="ds-note">三源（首富群 + 飞书群 + 机构荐股）各自 AI 总结后拼接：首富群按博主分开提炼，大模块用中文序号、小模块用阿拉伯序号。按生成时间点存档，可按周期选择汇总覆盖的时间范围。</p>

    <div v-if="loading" class="ds-progress">
      <div class="ds-progress-info">
        <span class="spinner-sm"></span>
        <span class="ds-progress-stage">{{ statusMsg }}</span>
        <span class="ds-progress-meta">
          <span v-if="elapsedSec != null">已用时 {{ elapsedSec }}s</span>
          <span>{{ progress }}%</span>
        </span>
      </div>
      <div class="ds-progress-bar">
        <div class="ds-progress-fill" :class="{ indet: progress <= 0 }" :style="progress > 0 ? { width: progress + '%' } : {}"></div>
      </div>
    </div>

    <!-- 生成失败/部分源失败：红字横幅明示原因，不埋进正文（下次点刷新自动清除） -->
    <div v-if="errorMsg" class="ds-error">⚠ {{ errorMsg }}</div>

    <div v-if="loading && !rec.summary" class="state">
      <p class="hint">完成后本页自动刷新，无需重复点击。</p>
    </div>
    <div v-else-if="!rec.summary" class="state empty">
      <div class="empty-icon">📝</div>
      <p>还没有汇总</p>
      <p class="hint">点「刷新汇总」生成三源合一要点。</p>
    </div>
    <div v-else class="ds-body">
      <div class="md" v-html="renderMarkdown(rec.summary)"></div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import axios from 'axios'
import { marked } from 'marked'

const rec = ref({
  id: null, summary: '', generated_at: '',
  window_start: '', window_end: '',
  feishu_count: 0, blog_count: 0, fenchuan_count: 0,
})
const list = ref([])
const selId = ref(null)
const loading = ref(false)
const progress = ref(0)
const elapsedSec = ref(null)          // 开始观察生成后的本地计时
const period = ref('default')        // default / 3d / 7d / custom
const customStart = ref('')
const customEnd = ref('')
const statusMsg = ref('汇总后台生成中，完成后自动刷新…')
const errorMsg = ref('')             // 生成失败/部分源失败原因（红字横幅）
let _timer = null

const counts = computed(() => {
  const r = rec.value
  if (!r.feishu_count && !r.blog_count && !r.fenchuan_count) return ''
  return `首富群 ${r.fenchuan_count} · 飞书 ${r.feishu_count} · 荐股 ${r.blog_count}`
})

function renderMarkdown(text) {
  if (!text) return ''
  try { return marked.parse(text) }
  catch { return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;') }
}
function fmtTime(s) {
  if (!s) return ''
  try {
    const d = new Date(s)
    return isNaN(d.getTime()) ? s : d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
  } catch { return s }
}
function fmtRange(a, b) {
  const f = s => { const d = new Date(s); return isNaN(d) ? '' : d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) }
  return a ? `${f(a)} -> ${f(b)}` : ''
}
function isoLocal(d) {
  const p = n => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`
}
function periodParams() {
  // 依 period 构造后端 start/end（YYYY-MM-DDTHH:MM）；default 不传用默认窗口
  if (period.value === '3d') return { start: isoLocal(new Date(Date.now() - 3 * 86400000)) }
  if (period.value === '7d') return { start: isoLocal(new Date(Date.now() - 7 * 86400000)) }
  if (period.value === 'custom') return { start: customStart.value, end: customEnd.value }
  return {}
}

async function loadList() {
  try { list.value = (await axios.get('/api/daily-summary/list')).data.items || [] }
  catch (e) { list.value = [] }
}
async function loadRec(id = null) {
  try {
    const { data } = await axios.get('/api/daily-summary', { params: id != null ? { id } : {} })
    Object.assign(rec.value, data)
  } catch (e) { /* ignore */ }
}
function onPick() { loadRec(selId.value) }

async function refresh() {
  if (loading.value) return
  const params = periodParams()
  if (period.value === 'custom' && (!params.start || !params.end)) {
    rec.value.summary = '请填写自定义起止时间'
    return
  }
  loading.value = true
  progress.value = 0
  elapsedSec.value = null
  errorMsg.value = ''
  statusMsg.value = '汇总后台生成中，完成后自动刷新…'
  let polling = false
  try {
    const { data } = await axios.post('/api/daily-summary/refresh', null, { params })
    if (data.status === 'already_running') statusMsg.value = '汇总正在生成中（后台已在跑，稍候即可）…'
    polling = true
    poll()
  } catch (e) {
    errorMsg.value = '汇总生成失败：' + (e.response?.data?.detail || e.message)
  } finally {
    if (!polling) loading.value = false
  }
}
function poll() {
  if (_timer) clearTimeout(_timer)
  const startedAt = Date.now()
  // 后端飞书源单独允许 900s，轮询上限须覆盖它，否则中途假超时
  const TIMEOUT = 15.5 * 60 * 1000
  const tick = async () => {
    elapsedSec.value = Math.round((Date.now() - startedAt) / 1000)
    try {
      const { data } = await axios.get('/api/daily-summary/refresh/status')
      if (!data.running) {
        if (data.error) {
          // 失败/部分源失败：红字横幅明示原因；若仍有存档（部分成功）也照常拉取展示
          errorMsg.value = data.error
          if (data.id != null) {
            selId.value = null
            await loadRec()
            await loadList()
          }
        } else {
          selId.value = null
          await loadRec()
          await loadList()
        }
        progress.value = data.error ? progress.value : 100
        loading.value = false
        return
      }
      if (data.progress != null) progress.value = Math.max(progress.value, data.progress)
      if (data.stage) statusMsg.value = data.stage
    } catch (e) { /* 忽略单次轮询错误 */ }
    if (Date.now() - startedAt > TIMEOUT) {
      statusMsg.value = '后台仍在生成，请稍后回来刷新查看'
      loading.value = false
      return
    }
    _timer = setTimeout(tick, 3000)
  }
  _timer = setTimeout(tick, 3000)
}

async function resumeIfRunning() {
  // 进页时后端可能已在生成（别的标签页点过/刷新了页面）：接管轮询并锁定按钮
  try {
    const { data } = await axios.get('/api/daily-summary/refresh/status')
    if (data.running) {
      loading.value = true
      progress.value = data.progress || 0
      statusMsg.value = data.stage || '汇总后台生成中，完成后自动刷新…'
      poll()
    }
  } catch (e) { /* ignore */ }
}

onMounted(async () => {
  await Promise.all([loadList(), loadRec()])
  resumeIfRunning()
})
onUnmounted(() => { if (_timer) clearTimeout(_timer) })
</script>

<style scoped>
.ds-view { max-width: 960px; margin: 0 auto; }
.ds-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 6px; }
.ds-head-left h2 { font-size: 18px; margin: 0 0 4px; }
.ds-meta { font-size: 12px; color: var(--text-3, #999); }
.ds-actions { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.ds-sep { font-size: 12px; color: var(--text-3, #999); }
.ds-note { font-size: 12px; color: var(--text-3, #999); margin: 0 0 14px; }
.btn { padding: 6px 14px; border-radius: 6px; border: 1px solid var(--border, #ddd); background: var(--accent, var(--accent)); color: #fff; cursor: pointer; font-size: 13px; }
.btn:disabled { opacity: .6; cursor: default; }
.chat-select { padding: 5px 8px; border: 1px solid var(--border, #ddd); border-radius: 6px; font-size: 13px; background: var(--bg-card, #fff); color: inherit; }
.state { text-align: center; padding: 40px; color: var(--text-3, #999); }
.spinner { width: 24px; height: 24px; border: 2px solid var(--border, #ddd); border-top-color: var(--accent, var(--accent)); border-radius: 50%; margin: 0 auto 10px; animation: ds-spin 1s linear infinite; }
.spinner-sm { display: inline-block; width: 14px; height: 14px; border: 2px solid var(--border, #ddd); border-top-color: var(--accent, var(--accent)); border-radius: 50%; animation: ds-spin 1s linear infinite; flex: none; }
@keyframes ds-spin { to { transform: rotate(360deg); } }
.ds-progress { margin: 0 0 14px; }
.ds-progress-info { display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--text-2, #666); margin-bottom: 6px; }
.ds-progress-stage { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ds-progress-meta { display: flex; gap: 8px; color: var(--text-3, #999); flex: none; }
.ds-progress-bar { height: 6px; border-radius: 3px; background: var(--border, #eee); overflow: hidden; }
.ds-progress-fill { height: 100%; border-radius: 3px; background: var(--accent, var(--accent)); transition: width .6s ease; }
.ds-progress-fill.indet { width: 100%; animation: ds-indet 1.4s ease-in-out infinite; background: linear-gradient(90deg, transparent, var(--accent, var(--accent)), transparent); }
@keyframes ds-indet { 0% { transform: translateX(-100%); } 100% { transform: translateX(100%); } }
.ds-error { color: var(--danger); background: rgba(220, 38, 38, .08); border: 1px solid rgba(220, 38, 38, .35); border-radius: 8px; padding: 10px 12px; font-size: 13px; line-height: 1.6; margin: 0 0 14px; white-space: pre-wrap; word-break: break-all; }
.empty-icon { font-size: 36px; }
.hint { font-size: 12px; }
.ds-body { background: var(--bg-card, #fff); border: 1px solid var(--border, #eee); border-radius: 10px; padding: 18px 20px; line-height: 1.75; }
.md :deep(h2) { font-size: 16px; margin: 20px 0 10px; padding: 6px 10px; border-left: 4px solid var(--accent, var(--accent)); background: rgba(37, 99, 235, .07); border-radius: 4px; }
.md :deep(h3) { font-size: 14px; margin: 14px 0 6px; padding-left: 8px; border-left: 3px solid var(--border, #ccc); color: var(--text-2, #555); }
.md :deep(ul) { padding-left: 22px; }
.md :deep(p) { margin: 6px 0; }
</style>
