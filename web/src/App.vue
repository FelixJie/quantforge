<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import axios from 'axios'
import { Search, X, Menu, Bell, LogOut, ChevronRight, ArrowRight, LayoutGrid, Download } from 'lucide-vue-next'
import { useAuthStore } from './stores/auth'
import { research, dismissToast, requestOpen } from './stores/research'
import DialogHost from './components/DialogHost.vue'
import { groups, availableModules, currentModule, researchRoutes } from './investment/modules'
import { latestBoard, fetchBoard } from './investment/board'
import './investment/workspace.css'

const route = useRoute(), router = useRouter(), auth = useAuthStore()
const drawer = ref(false), search = ref(''), directory = ref(false), searchInput = ref()
const clock = ref(Date.now()), online = ref(null), main = ref()
const unread = computed(() => latestBoard.value?.notices?.filter(n => !n.seen).length || 0)
const authPage = computed(() => route.path === '/auth')
const catalog = computed(() => availableModules(auth.isAdmin))
const current = computed(() => currentModule(route))
const title = computed(() => route.path.startsWith('/stock/') ? '个股研究 · ' + route.params.code : route.path === '/tools' ? '功能工作台' : current.value?.title || '交易工作台')
const group = computed(() => groups.find(g => g.id === current.value?.group))
const related = computed(() => (current.value?.next || []).map(id => catalog.value.find(m => m.id === id)).filter(Boolean))
const filtered = computed(() => {
  const q = search.value.trim().toLowerCase()
  return catalog.value.filter(m => !q || (m.title + m.description).toLowerCase().includes(q))
})
const beijing = computed(() => new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }).format(clock.value))
const apk = (import.meta.env.VITE_API_BASE || '') + '/api/android/quantforge.apk'
let clockTimer, heartbeatTimer, returnFocus
function isActive(item) { return current.value?.id === item.id }
function navigate(to) { directory.value = false; drawer.value = false; router.push(to) }
function logout() { auth.logout(); navigate('/auth') }
function showDirectory() { returnFocus = document.activeElement; search.value = ''; directory.value = true }
function trapFocus(event) {
  if (event.key !== 'Tab') return
  const controls = [...event.currentTarget.querySelectorAll('button, input')].filter(el => !el.disabled)
  const first = controls[0], last = controls.at(-1)
  if (event.shiftKey && event.target === first) { event.preventDefault(); last?.focus() }
  else if (!event.shiftKey && event.target === last) { event.preventDefault(); first?.focus() }
}
function shortcut(event) {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k' && !authPage.value) {
    event.preventDefault(); showDirectory()
  }
  if (event.key === 'Escape') { directory.value = false; drawer.value = false }
}
function openResearch() {
  requestOpen(research.toast.slug)
  navigate({ path: '/industry-research', query: { slug: research.toast.slug } })
  dismissToast()
}
async function refreshNotifications() {
  if (!auth.isAuthenticated || document.hidden || route.path === '/') return
  try { await fetchBoard() } catch { /* Keep the last known unread count. */ }
}
async function heartbeat() {
  if (!auth.isAuthenticated || document.hidden) return
  try { await axios.post('/api/admin/heartbeat') } catch { /* reconnect on next heartbeat */ }
}
async function checkHealth() {
  try { await axios.get('/api/system/health', { timeout: 8000 }); online.value = true }
  catch { online.value = false }
}
watch(() => route.fullPath, () => {
  drawer.value = false; directory.value = false
  main.value?.scrollTo(0, 0)
})
watch(authPage, value => {
  document.documentElement.classList.toggle('qf-workspace-theme', !value)
}, { immediate: true })
watch(() => auth.isAuthenticated, ok => { if (ok) { heartbeat(); refreshNotifications(); checkHealth() } else latestBoard.value = null })
watch(directory, async value => {
  if (value) {
    const { nextTick } = await import('vue')
    await nextTick(); searchInput.value?.focus()
  } else returnFocus?.focus?.()
})
onMounted(() => {
  document.addEventListener('keydown', shortcut)
  heartbeat(); refreshNotifications(); if (auth.isAuthenticated) checkHealth()
  clockTimer = setInterval(() => { clock.value = Date.now() }, 1000)
  heartbeatTimer = setInterval(() => { heartbeat(); refreshNotifications(); if (auth.isAuthenticated && !document.hidden) checkHealth() }, 30000)
})
onUnmounted(() => {
  clearInterval(clockTimer); clearInterval(heartbeatTimer)
  document.removeEventListener('keydown', shortcut)
  document.documentElement.classList.remove('qf-workspace-theme')
})
</script>

<template>
  <router-view v-if="authPage" />
  <div v-else class="qf-workspace">
    <header class="qw-header">
      <button class="qw-menu qw-icon" aria-label="打开功能导航" :aria-expanded="drawer" @click="drawer = !drawer"><Menu :size="20" /></button>
      <router-link class="qw-brand" to="/" aria-label="Stock Trade AI 交易指挥台"><span class="qw-mark"><i/><i/><i/></span>Stock Trade <em>AI</em></router-link>
      <nav class="qw-primary" aria-label="核心工作区">
        <router-link to="/" :class="{active: route.path === '/' && !route.query.page}">交易台</router-link>
        <router-link to="/?page=hold" :class="{active: route.path === '/' && route.query.page === 'hold'}">我的持仓</router-link>
        <router-link to="/?page=reports" :class="{active: route.path === '/' && route.query.page === 'reports'}">交易日报</router-link>
        <router-link to="/?page=history" :class="{active: route.path === '/' && route.query.page === 'history'}">历史复盘</router-link>
      </nav>
      <div class="qw-tools">
        <button class="qw-search-button" @click="showDirectory"><Search :size="16"/><span>搜索功能</span><kbd>⌘ / Ctrl K</kbd></button>
        <button class="qw-icon" title="通知中心" aria-label="通知中心" @click="navigate('/?panel=alerts')"><Bell :size="18"/><i v-if="unread" class="qw-unread" aria-label="有未读通知"/></button>
        <button class="qw-avatar" title="订阅设置" aria-label="订阅设置" @click="navigate('/?panel=prefs')">{{auth.user?.username?.[0]?.toUpperCase()}}</button>
        <button class="qw-icon" title="退出登录" aria-label="退出登录" @click="logout"><LogOut :size="17"/></button>
      </div>
    </header>
    <div class="qw-body">
      <button v-if="drawer" class="qw-shade" aria-label="关闭导航" @click="drawer = false" />
      <aside class="qw-sidebar" :class="{open: drawer}" aria-label="功能导航">
        <router-link class="qw-directory-link" to="/tools"><LayoutGrid :size="16"/>功能工作台<ChevronRight :size="14"/></router-link>
        <nav class="qw-research-links" aria-label="投研快捷入口">
          <router-link v-for="item in researchRoutes" :key="item.path" :to="item.to">{{item.label}}</router-link>
        </nav>
        <nav v-for="g in groups" :key="g.id" :aria-label="g.title">
          <h2>{{g.title}}</h2>
          <router-link v-for="item in catalog.filter(m => m.group === g.id)" :key="item.id" :to="item.to" :class="{active: isActive(item)}" :aria-current="isActive(item) ? 'page' : undefined">{{item.title}}</router-link>
        </nav>
        <a class="qw-download" :href="apk"><Download :size="14"/>下载 Android App</a>
      </aside>
      <div class="qw-work">
        <div class="qw-context">
          <div><span>{{group?.title || '研究工作台'}}</span><ChevronRight :size="13"/><strong>{{title}}</strong></div>
          <span class="qw-system"><i :class="{offline: online === false}"/>{{online === null ? '连接中' : online ? '服务正常' : '连接异常'}}<time>北京 {{beijing}}</time></span>
        </div>
        <main ref="main" class="qw-main" id="workspace-main" tabindex="-1">
          <template v-if="route.path === '/tools'">
            <section class="qw-directory">
              <div class="qw-directory-head"><div><p>STOCK TRADE AI / WORKSPACE</p><h1>功能工作台</h1><p>从市场线索到研究验证，再到持仓跟踪。</p></div><label class="qw-input"><Search :size="17"/><input v-model="search" aria-label="筛选工作台功能" placeholder="搜索功能或用途…"/></label></div>
              <section v-for="g in groups.filter(g => filtered.some(m => m.group === g.id))" :key="g.id" class="qw-module-group">
                <h2>{{g.title}}</h2><p>{{g.note}}</p>
                <div class="qw-module-grid"><router-link v-for="item in filtered.filter(m => m.group === g.id)" :key="item.id" :to="item.to"><strong>{{item.title}}<ArrowRight :size="16"/></strong><span>{{item.description}}</span></router-link></div>
              </section>
              <p v-if="!filtered.length" role="status">没有匹配的功能，请换个关键词。</p>
            </section>
          </template>
          <router-view v-else v-slot="{Component}"><component :is="Component" /></router-view>
        </main>
        <nav class="qw-next" :class="{ 'qw-no-related': !related.length }" aria-label="关联工作流程">
          <div class="qw-mobile-research">
            <router-link to="/">首页</router-link>
            <router-link v-for="item in researchRoutes" :key="item.path" :to="item.to" :aria-label="item.label">{{item.short}}</router-link>
          </div>
          <span v-if="related.length">继续研究</span>
          <router-link v-for="item in related" :key="item.id" :to="item.to">{{item.title}}<ArrowRight :size="13"/></router-link>
        </nav>
      </div>
    </div>
    <div v-if="directory" class="qw-modal-backdrop" @click.self="directory = false">
      <section class="qw-command" role="dialog" aria-modal="true" aria-labelledby="qw-search-title" @keydown="trapFocus">
        <div class="qw-command-head"><h2 id="qw-search-title">搜索全部功能</h2><button class="qw-icon" aria-label="关闭搜索" @click="directory = false"><X :size="20"/></button></div>
        <label class="qw-input"><Search :size="18"/><input ref="searchInput" v-model="search" aria-label="搜索功能名称或用途" placeholder="例如：回测、研报、持仓…" @keydown.enter="filtered[0] && navigate(filtered[0].to)"/></label>
        <div class="qw-results"><button v-for="item in filtered" :key="item.id" @click="navigate(item.to)"><span><strong>{{item.title}}</strong><small>{{item.description}}</small></span><ChevronRight :size="16"/></button><p v-if="!filtered.length">没有找到相关功能</p></div>
      </section>
    </div>
    <div v-if="research.toast" class="qw-research-toast" role="status"><span>{{research.toast.keyword}} · {{research.toast.type === 'done' ? '产业链分析已完成' : research.toast.msg || '分析失败，请重试'}}</span><button v-if="research.toast.type === 'done'" @click="openResearch">查看研究</button><button aria-label="关闭任务提醒" @click="dismissToast"><X :size="16"/></button></div>
  </div>
  <DialogHost />
</template>
