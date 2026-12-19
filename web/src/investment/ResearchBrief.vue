<script setup>
import axios from 'axios'
import { computed, onMounted, onUnmounted, reactive } from 'vue'
import { ArrowUpRight } from 'lucide-vue-next'
import { aggregatePicks, backtestLink, commonPicks, latestMood } from '../utils/research'
import { researchRoutes as routes } from './modules'

const sources = {
  screen: ['/api/screener/summary', { compact: true }],
  quant: ['/api/quant/candidates'],
  mood: ['/api/lianban/sentiment', { days: 2 }],
  news: ['/api/news/cls', { category: 'red', count: 40 }],
}
const data = reactive({})
const failures = reactive({})
const active = new Set()
const controller = new AbortController()
let timer
async function load(key) {
  if (active.has(key)) return
  active.add(key)
  const [url, params] = sources[key]
  try {
    const response = await axios.get(url, { params, timeout: 15000, signal: controller.signal })
    if (!response.data || typeof response.data !== 'object') throw new Error()
    data[key] = response.data
    failures[key] = false
  } catch {
    failures[key] = true
    delete data[key]
  } finally {
    active.delete(key)
  }
}
function refresh() {
  for (const key of Object.keys(sources)) load(key)
}
function autoRefresh() {
  if (!document.hidden) refresh()
}
onMounted(() => {
  refresh()
  timer = setInterval(autoRefresh, 120000)
  document.addEventListener('visibilitychange', autoRefresh)
})
onUnmounted(() => {
  controller.abort()
  clearInterval(timer)
  document.removeEventListener('visibilitychange', autoRefresh)
})
defineExpose({ refresh })

const screened = computed(() => aggregatePicks(data.screen?.results || {}))
const candidates = computed(() => data.quant?.candidates || [])
const shared = computed(() => commonPicks(data.screen, data.quant))
const mood = computed(() => latestMood(data.mood))
const headlines = computed(() => (data.news?.items || []).filter(item => item.is_red).slice(0, 2))
</script>

<template>
  <section class="brief st-panel" aria-label="投研速览">
    <div v-for="(shortcut, key) in routes" :key="key" :class="key">
      <div class="line">
        <router-link class="title" :to="shortcut.to">{{ shortcut.label }}<ArrowUpRight :size="14"/></router-link>
        <router-link v-if="key==='screen'" to="/screener?tab=summary">汇总</router-link>
        <router-link v-else-if="key==='quant'" to="/backtest">策略回测</router-link>
        <router-link v-else-if="key==='mood'" to="/sentiment-monitor">舆情监测</router-link>
        <small v-else>{{ data.news?.stale ? '财联社 · 旧缓存' : '财联社' }}</small>
      </div>
      <button v-if="failures[key]" @click="load(key)">读取失败，重试</button>
      <small v-else-if="!data[key]">读取中…</small>
      <template v-else-if="key==='screen'">
        <template v-if="data.screen.saved_at">
          <div>{{ Object.keys(data.screen.results).length }} 个策略 · 去重 {{ screened.length }} 只</div>
          <small>{{ data.screen.saved_at.slice(5,16).replace('T',' ') }} 汇总
            <span class="warning" v-if="data.screen.errors?.length"> · {{ data.screen.errors.length }} 项失败</span>
          </small>
        </template>
        <template v-else>
          <div>近 24 小时暂无汇总</div>
          <router-link to="/screener?tab=summary">运行选股策略 →</router-link>
        </template>
      </template>
      <template v-else-if="key==='quant'">
        <div>{{ data.quant.date?.slice(5) }} · {{ data.quant.pending ? '候选待生成' : '融合候选 ' + candidates.length + ' 只' }}</div>
        <router-link v-if="candidates.length" :to="backtestLink(candidates)">逐股回测前 {{ Math.min(10,candidates.length) }} 只 →</router-link>
        <router-link v-else to="/factor-research">因子研究 →</router-link>
      </template>
      <template v-else-if="key==='mood'">
        <template v-if="mood">
          <div><b>{{ mood.phase || '短线统计' }}</b> · 涨停 {{ mood.up ?? '—' }} / 跌停 {{ mood.down ?? '—' }}</div>
          <router-link to="/lianban">{{ mood.date.slice(5) }} 连板 · 封板率 {{ mood.seal == null ? '—' : mood.seal + '%' }}</router-link>
        </template>
        <template v-else><div>暂无连板情绪数据</div><router-link to="/lianban">查看连板梯队 →</router-link></template>
      </template>
      <template v-else>
        <details v-for="item in headlines" :key="item.id">
          <summary><time>{{ item.date?.slice(5) }} {{ item.time }}</time><span>{{ item.title || item.content }}</span></summary>
          <p>{{ item.content }}</p>
          <div class="related">
            <router-link v-for="s in item.stocks?.filter(s => /^\d{6}$/.test(s.code))" :key="s.code" :to="'/stock/'+s.code">{{ s.name || s.code }}</router-link>
            <a v-if="/^https?:\/\//i.test(item.url)" :href="item.url" target="_blank" rel="noopener">原文 ↗</a>
          </div>
        </details>
        <small v-if="!headlines.length">暂无重点电报</small>
      </template>
    </div>
    <div v-if="shared.length" class="related common">
      <small>同日入选策略与量化候选 · {{ shared.length }} 只</small>
      <router-link v-for="s in shared.slice(0, 5)" :key="s.code" :to="'/stock/'+s.code">{{ s.name || s.code }}</router-link>
      <router-link :to="backtestLink(shared)">逐股回测前 {{ Math.min(10, shared.length) }} 只 →</router-link>
    </div>
  </section>
</template>

<style scoped>
.brief {display:grid;grid-template-columns:1fr 1fr 1.25fr 2.1fr;gap:10px 0;padding:12px 0;margin-bottom:14px;font-size:13px}
.brief>div {min-width:0;padding:0 16px}
.brief>div+div:not(.common) {border-left:1px solid var(--edge)}
.line,.related,.title,summary {display:flex;align-items:center;gap:8px}
.line {justify-content:space-between;margin-bottom:5px;font-size:12px}
.brief .title {gap:4px;color:var(--ink);font-size:15px;font-weight:600}
.title svg {color:var(--blue)}
.brief summary {padding:0;color:var(--ink);cursor:pointer}
.brief summary:hover {color:var(--blue)}
summary span {overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
time {flex:none;font-size:12px;color:var(--muted)}
details[open] summary span {white-space:normal}
.related {flex-wrap:wrap;gap:4px 14px}
.brief .common {grid-column:1/-1;border-top:1px solid var(--edge);padding-top:8px}
@media (max-width:1050px) {
 .brief {grid-template-columns:1fr 1fr 1.25fr}
 .brief .news {grid-column:1/-1;border-left:none!important;border-top:1px solid var(--edge);padding-top:8px}
}
@media (max-width:760px) {
 .brief {grid-template-columns:1fr 1fr;padding:2px 0;gap:0;font-size:12px}
 .brief>div {padding:0 10px}
 .brief .mood {grid-column:1/-1;border-left:none!important;border-top:1px solid var(--edge)}
 .brief .news,.brief .common {padding-top:0}
 .brief .title {font-size:14px}
 .line {gap:4px;margin:0}
 .brief a,.brief summary,.brief>div>small {display:inline-flex;align-items:center;min-height:44px;max-width:100%}
 .brief summary {display:flex}
 .brief summary span {white-space:normal;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
 details[open] summary span {display:block}
 .mood>div:not(.line) {display:inline;margin-right:12px}
}
@media(max-width:370px){.title svg{display:none}.brief>div{padding:0 6px}}
</style>
