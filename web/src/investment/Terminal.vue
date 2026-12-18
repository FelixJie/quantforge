<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Activity, PanelsTopLeft, Wallet, History as HistoryIcon, Settings2, Bell, LogOut, X, RotateCw, Plus, ArrowUpRight, BookOpen } from 'lucide-vue-next'
import { useAuthStore } from '../stores/auth'
import { request, message, fmt, pct, tone, stamp } from './shared'
import Radar from './Radar.vue'
import Decision from './Decision.vue'
import History from './History.vue'
import Admin from './Admin.vue'
import './terminal.css'

const auth=useAuthStore(), router=useRouter(),route=useRoute()
const nav=computed(()=>[
  ['home','交易台',PanelsTopLeft],['hold','我的持仓',Wallet],
  ['reports','交易日报',BookOpen],['history','历史复盘',HistoryIcon],
  ...(auth.isAdmin?[['admin','策略设置',Settings2]]:[])
])
const page=computed(()=>nav.value.find(n=>n[0]===route.query.page)||nav.value[0])
const mode=computed(()=>page.value[0])
const board=ref(), error=ref(''), busy=ref(false)
const dialog=ref(), modal=ref(''), modalError=ref(''), record=ref(), form=ref({}), saving=ref(false), toaster=ref(''), workspace=ref()
const unread=computed(()=>board.value?.notices.filter(r=>!r.seen).length||0)
const time=ref(Date.now()/1000)
const modalTitle={decision:'研究详情',snapshot:'历史判断',track:'录入持仓',invalidate:'确认投资逻辑失效',close:'结束持仓跟踪',alerts:'通知中心',prefs:'订阅设置'}
const labels={symbol:'沪深 A 股代码',shares:'持仓股数',cost:'每股成本（元）',target:'止盈价（元）',stop:'失效价（元）',horizon:'跟踪交易日数'}
let timer,clock,dismiss
function toast(text){toaster.value=text;clearTimeout(dismiss);dismiss=setTimeout(()=>toaster.value='',3800)}
async function reload(){
  if(busy.value)return
  busy.value=true
  try {
    const data=await request('board')
    if(board.value && data.notices[0]?.id> (board.value.notices[0]?.id||0))toast(data.notices[0].message)
    board.value=data
    error.value=''
    time.value=data.now
    if(modal.value==='decision' && dialog.value?.open){
      const updated=record.value.holding?data.positions.find(c=>c.holding.id===record.value.holding.id):data.cards.find(c=>c.symbol===record.value.symbol)
      if(updated)record.value=updated
      else if(!record.value.bars)dialog.value.close()
    }
  }catch(e){error.value=message(e);board.value=null;dialog.value?.close()}
  finally{busy.value=false}
}
function go(page){
  router.push({path:'/',query:page==='home'?{}:{page}})
}
watch(mode,()=>workspace.value?.scrollTo(0,0))
function open(name,obj){
  record.value=obj
  modal.value=name
  form.value=name==='track'?{symbol:obj||'',horizon:20}:name==='prefs'?{...board.value.prefs}:{}
  modalError.value=''
  if(!dialog.value.open)dialog.value.showModal()
  dialog.value.scrollTop=0
}
async function snapshot(id){
  try {open('snapshot',await request('signals/'+id))} catch(e){toast(message(e))}
}
async function save(){
  saving.value=true
  try {
    const name=modal.value
    if(name==='track')await request('holdings',form.value)
    else if(name==='prefs')await request('subscription',form.value,'put')
    else if(name==='alerts')await request('read',{})
    else await request('holdings/'+record.value.holding.id,{action:name,reason:form.value.reason})
    dialog.value.close()
    if(name==='track')go('hold')
    await reload()
    toast(name==='alerts'?'通知已读':'已保存')
  } catch(e){modalError.value=message(e)}
  finally{saving.value=false}
}
function logout(){auth.logout();router.push('/auth')}
function resume(){if(!document.hidden)reload()}
onMounted(()=>{
  reload()
  timer=setInterval(resume,20000)
  clock=setInterval(()=>{time.value++},1000)
  document.addEventListener('visibilitychange',resume)
})
onUnmounted(()=>{clearInterval(timer);clearInterval(clock);clearTimeout(dismiss);document.removeEventListener('visibilitychange',resume)})
</script>

<template>
<div class="st3">
  <header>
    <div class="st-brand"><span class="st-logo"><i/><i/><i/></span>Stock Trade <em>AI</em></div>
    <nav>
      <button v-for="[id,title,icon] in nav" :key="id" :class="{selected:mode===id}" @click="go(id)">
        <component :is="icon" :size="16"/>{{title}}
      </button>
    </nav>
    <div class="st-tools">
      <router-link to="/a-share">全部功能 <ArrowUpRight :size="14"/></router-link>
      <button title="通知中心" aria-label="通知中心" @click="open('alerts')" :disabled="!board"><Bell :size="18"/><i v-if="unread"/></button>
      <button class="st-avatar" title="订阅设置" aria-label="订阅设置" @click="open('prefs')" :disabled="!board">{{auth.user?.username?.[0]?.toUpperCase()}}</button>
      <button title="退出登录" aria-label="退出登录" @click="logout"><LogOut :size="16"/></button>
    </div>
  </header>
  <main ref="workspace">
    <div class="st-wrap">
      <div class="st-heading">
        <div class="st-actions"><h1>{{mode==='home'?'A 股交易指挥台':page[1]}}</h1>
          <span v-if="board" class="st-phase"><i/>沪深 · {{board.market.phase}}</span>
          <small v-if="mode==='home'&&board" class="st-status">{{board.market.phase==='盘中'?'入场达标':'次日关注'}} {{board.cards.filter(c=>['条件满足','次日关注'].includes(c.action)).length}} 只</small>
        </div>
        <div class="st-actions">
          <small v-if="board" :class="{warning:!board.worker}">{{board.worker?'扫描于 '+stamp(board.ts,false):'后台离线 · 按需读取'}}</small>
          <span class="st-time">北京 {{stamp(time).slice(5,10)}}　{{stamp(time,false)}}</span>
          <button class="st-btn" title="刷新页面数据" aria-label="刷新页面数据" :disabled="busy" @click="reload"><RotateCw :size="15"/></button>
        </div>
      </div>
      <p role="alert" class="st-panel warning" v-if="error">{{error}}　<button class="st-btn" @click="reload">重试</button></p>
      <p class="st-empty" v-else-if="!board">读取扫描结果…</p>
      <template v-else>
        <p v-if="!board.market.last" class="st-banner warning">交易日历缺失或超出范围，已暂停报价判断和信号验证。</p>
        <Radar v-if="mode==='home'" :board="board" @decision="open('decision',$event)" @track="open('track',$event)" @hold="go('hold')"/>
        <template v-else-if="mode==='hold'">
          <div class="st-flex st-margin">
            <p>按录入日跟踪持仓，止盈和止损仅作提醒。卖出前请核实 T+1 可卖数量。</p>
            <button class="st-btn primary" @click="open('track')"><Plus :size="16"/> 录入持仓</button>
          </div>
          <p class="st-panel st-empty" v-if="!board.positions.length">还没有跟踪中的持仓。录入成本、目标和原始逻辑后，系统将持续评估风险。</p>
          <div class="st-two">
            <section v-for="c in board.positions" :key="c.id" class="st-panel st-stack">
              <div class="st-flex"><h2>{{c.name}} <small>{{c.symbol}}</small>　<span :class="tone(c.pnl)">{{pct(c.pnl)}}</span></h2><b class="warning">{{c.action}}</b></div>
              <div class="st-trio">
                <span>数量 / 成本<b>{{c.holding.shares}} / {{c.holding.cost}}</b></span>
                <span>失效 / 止盈<b>{{c.holding.stop}} / {{c.holding.target}}</b></span>
                <span>参考价（元）<b>{{fmt(c.quote?.price)}}</b></span>
              </div>
              <p>{{c.quote?.date || '缺少报价'}} · {{c.quote?.live?'盘中报价':c.quote?.usable?'收盘参考':'暂停价格判断'}} <span v-if="c.locked" class="warning"> · 今日买入部分不可卖</span></p>
              <p>原始逻辑 · {{c.holding.thesis}}<br>失效条件 · {{c.holding.invalidation}}<br>跟踪周期 · {{c.holding.horizon}} 个交易日</p>
              <p>{{c.thesis_status}}<br>{{c.changes.join(' · ')}}</p>
              <p class="warning">继续持有的风险 · {{c.risks.join(' · ')}}</p>
              <div class="st-actions">
                <button class="st-btn" @click="open('decision',c)">查看依据</button>
                <button v-if="!c.holding.invalidated" class="st-btn" @click="open('invalidate',c)">标记逻辑失效</button>
                <button class="st-btn" @click="open('close',c)">结束跟踪</button>
              </div>
            </section>
          </div>
        </template>
        <History v-else-if="['history','reports'].includes(mode)" :mode="mode" @snapshot="snapshot"/>
        <Admin v-else-if="mode==='admin'" @changed="reload"/>
        <footer><span><Activity :size="13"/> 沪深 A 股 · 人民币 · 北京时间</span><span>规则筛选仅供研究 · 当日买入部分受 T+1 限制 · 不自动下单</span></footer>
      </template>
    </div>
  </main>
  <dialog ref="dialog" @click.self="dialog.close()" aria-labelledby="st-dialog-title">
    <div class="st-dialog">
      <div class="st-flex"><h2 id="st-dialog-title">{{modalTitle[modal]}}</h2><button aria-label="关闭" @click="dialog.close()"><X :size="20"/></button></div>
      <Decision v-if="modal==='decision'||modal==='snapshot'" :card="record" :historical="modal==='snapshot'" @track="open('track',$event)" @snapshot="snapshot"/>
      <form v-else class="st-stack" @submit.prevent="save">
        <template v-if="modal==='track'">
          <p>已持有再录入。失效价须低于成本，止盈价须高于成本。</p>
          <div class="st-formgrid">
            <label v-for="(v,k) in labels" :key="k">{{v}}<input v-if="k==='symbol'" v-model.trim="form[k]" type="text" inputmode="numeric" pattern="(60[0135]|688|00[0123]|30[01])[0-9]{3}" maxlength="6" placeholder="六位代码" required/>
              <input v-else v-model.number="form[k]" type="number" :step="['horizon','shares'].includes(k)?1:'any'" min="0" required /></label>
          </div>
          <label><input type="checkbox" v-model="form.bought_today"> 今天有买入（提示 T+1 限制）</label>
          <label>原始投资逻辑<textarea v-model.trim="form.thesis" rows="3" minlength="2" required/></label>
          <label>什么变化会使逻辑失效？<textarea v-model.trim="form.invalidation" minlength="2" required/></label>
        </template>
        <template v-if="modal==='invalidate'||modal==='close'">
          <p>{{record.symbol}} · {{modal==='close'?'将持仓归档并停止跟踪，不会提交卖单。':'确认后将触发退出评估并保留记录。'}}</p>
          <label>确认原因<textarea required minlength="2" v-model="form.reason"/></label>
        </template>
        <template v-if="modal==='alerts' && board">
          <div class="st-flex"><p>{{unread}} 条未读</p><button type="button" @click="open('prefs')">订阅设置 ↗</button></div>
          <button type="button" class="st-line" v-for="r in board.notices" :key="r.id" @click="snapshot(r.signal)"><small>{{stamp(r.ts)}}</small><span :class="r.seen?'':'ai'">{{r.message}}</span> ↗</button>
          <p v-if="!board.notices.length">满足研究条件或出现持仓风险时，将在这里通知你。</p>
        </template>
        <template v-if="modal==='prefs' && board">
          <label><input type="checkbox" v-model="form.opportunities"> 盘中满足入场条件</label>
          <label><input type="checkbox" v-model="form.risks"> 持仓风险变化</label>
          <label>同类提醒冷却分钟数<input type="number" min="5" max="1440" v-model.number="form.cooldown"></label>
          <small>站内通知每 20 秒更新。外部推送仅发送代码和事件类型。</small>
          <label><input type="checkbox" v-model="form.telegram" :disabled="!board.external"> Telegram</label>
          <label><input type="checkbox" v-model="form.email" :disabled="!board.external"> 电子邮件</label>
          <small v-if="!board.external">当前用户未绑定服务端专属接收地址。</small>
        </template>
        <p v-if="modalError" class="warning" role="alert">{{modalError}}</p>
        <button class="st-btn primary" :disabled="saving">{{modal==='alerts'?'全部标记为已读':'确认保存'}}</button>
      </form>
    </div>
  </dialog>
  <div role="status" class="st-toast" v-if="toaster">{{toaster}}</div>
</div>
</template>
