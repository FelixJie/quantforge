<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import axios from 'axios'
import { Search, Radar, Crosshair, Star, ArrowUpRight, ArrowRight, ChevronRight, Wallet, Plus, X, Network, Layers, ChartCandlestick, ShieldAlert } from 'lucide-vue-next'
import { request, fmt, pct, tone, stamp, message } from './shared'
import Spark from './Spark.vue'
import PriceChart from './PriceChart.vue'

const props=defineProps({board:{type:Object,required:true}})
defineEmits(['decision','track','hold'])
const sort=ref('default'), tab=ref('全部'), keyword=ref(''), selected=ref(''), extra=ref()
const results=ref([]), watched=ref([]), notice=ref(''), searching=ref(false), adding=ref(false)
const focusNode=ref(), list=ref()
const cards=computed(()=>props.board.cards)
const focus=computed(()=>cards.value.find(c=>c.symbol===selected.value)||extra.value||cards.value[0])
const plan=computed(()=>focus.value?.plan)
const held=computed(()=>props.board.positions.find(c=>c.symbol===focus.value?.symbol))
const linkNote=computed(()=>{
  const c=focus.value, link=c?.links[0]
  if(!link)return ''
  if(link.intraday||!c.quote?.usable||link.date>=c.quote.date)return '下一交易日观察本股是否放量走强'
  if(!link.change||!c.quote.change)return '暂未观察到同向变化'
  return link.change*c.quote.change>0?'本股与外盘同向，仍需量价确认':'本股与外盘分化，以本股量价为准'
})
const riskCount=computed(()=>props.board.positions.filter(c=>['评估退出','评估减仓','重新评估'].includes(c.action)).length)
const moves=computed(()=>cards.value.filter(c=>c.quote?.usable && c.quote.change!=null))
const ups=computed(()=>moves.value.filter(c=>c.quote.change>0).length)
const downs=computed(()=>moves.value.filter(c=>c.quote.change<0).length)
const inZone=c=>['条件满足','次日关注','等待确认'].includes(c.action)
const match=(c,q)=>(c.name+c.symbol+c.sector).replaceAll(' ','').toUpperCase().includes(q.toUpperCase().replaceAll(' ',''))
const filtered=computed(()=>{
  const q=keyword.value.trim()
  const out=cards.value.filter(c=>q?match(c,q):tab.value==='全部'||(tab.value==='买区内'?inZone(c):tab.value==='自选'?watched.value.some(w=>w.code===c.symbol):c.action===tab.value))
  if(sort.value!=='default'){
    const val=c=>(sort.value==='change'?c.quote?.change:c.score)??-Infinity
    out.sort((a,b)=>val(b)-val(a))
  }
  return out
})
const outside=computed(()=>{
  const items=keyword.value.trim()?results.value:tab.value==='自选'?watched.value:[]
  return items.filter(r=>!cards.value.some(c=>c.symbol===r.code))
})
const summary=computed(()=>{
  const c=focus.value,p=plan.value
  if(!p)return c.veto[0]||'暂时无法建立计划'
  if(c.action==='条件满足')return '价格与量价条件已满足，核实公告及可成交性后再决定。'
  if(c.action==='次日关注')return '收盘满足筛选条件，下一交易日等盘中翻红且价格仍在买区。'
  if(c.action==='不追高')return c.conditions[0]+'，等待降温'
  if(c.action==='等企稳')return '等价格重回 '+fmt(p.low)+' 元上方，未企稳前不入场'
  if(c.action==='等回调')return '回落 '+fmt((1-p.high/c.quote.price)*100)+'% 才到买区上沿，等回调后再确认'
  return c.conditions[0]
})
function color(change){
  if(!change)return '#203049'
  const rgb=change>0?'243,67,91':'7,175,133'
  return 'rgba('+rgb+','+Math.min(.85,.22+Math.abs(change)*.115)+')'
}
let seq=0
watch(keyword,(value,_,onCleanup)=>{
  results.value=[]
  notice.value=''
  searching.value=!!value.trim()
  list.value?.scrollTo(0,0)
  if(!value.trim())return
  const id=setTimeout(async()=>{
    try {
      const found=await request('search?q='+encodeURIComponent(value.trim()))
      if(keyword.value===value)results.value=found
    }catch(e){notice.value=message(e)}
    finally{if(keyword.value===value)searching.value=false}
  },200)
  onCleanup(()=>clearTimeout(id))
})
async function choose(code,scroll=true){
  const id=++seq
  notice.value=''
  try {
    const detail=cards.value.some(c=>c.symbol===code)?null:await request('inspect/'+code)
    if(id!==seq)return
    extra.value=detail
    selected.value=code
    await nextTick()
    if(scroll)focusNode.value?.scrollIntoView({block:window.innerWidth<=760?'start':'nearest'})
  } catch(e){if(id===seq){notice.value=message(e);extra.value=null}}
}
watch(()=>props.board.ts,()=>{
  if(extra.value)choose(extra.value.symbol,false)
})
onMounted(async()=>{
  try{
    const {data}=await axios.get('/api/watchlist/',{timeout:9000})
    watched.value=data.filter(r=>/^(60[0135]|688|00[0123]|30[01])[0-9]{3}$/.test(r.code))
  }catch{notice.value='自选读取失败，请稍后重试'}
})
async function add(){
  const row={code:focus.value.symbol,name:focus.value.name}
  adding.value=true
  try{
    await axios.post('/api/watchlist/',row,{timeout:9000})
    watched.value.push(row)
  }catch(e){notice.value=message(e)}
  finally{adding.value=false}
}
function setTab(name){
  tab.value=name
  keyword.value=''
  list.value?.scrollTo(0,0)
}
function searchFirst(){
  const code=filtered.value[0]?.symbol||outside.value[0]?.code
  if(code)choose(code)
}
</script>

<template>
  <div class="st-tape st-panel">
    <router-link v-for="x in board.indices" :key="x.symbol" to="/market-overview" :title="x.date+' 收盘 · 近 25 日走势'">
      <div><span>{{x.name}} <small>{{x.date.slice(5)}} 收</small></span>
        <div :class="tone(x.change)"><b>{{fmt(x.price)}}</b> {{pct(x.change)}}</div></div>
      <Spark :quote="x" :class="tone(x.change)"/>
    </router-link>
    <p v-if="!board.indices.length">暂无最新完整指数日线</p>
    <div class="st-breadth">
      <div class="st-flex"><span>池内涨跌</span><small>有效报价 {{moves.length}} / {{cards.length}}</small></div>
      <div class="st-bar"><i :style="{width:100*ups/(moves.length||1)+'%'}"/><i :style="{width:100*downs/(moves.length||1)+'%'}"/></div>
      <div class="st-flex"><b class="gain">↑ {{ups}}</b><small>平 {{moves.length-ups-downs}}</small><b class="loss">↓ {{downs}}</b></div>
    </div>
  </div>

  <div class="st-grid">
    <section class="st-panel st-list">
      <div class="st-flex">
        <h2><Radar :size="18"/> 机会雷达 <small>{{cards.length}}</small></h2>
        <select aria-label="排序" v-model="sort"><option value="default">信号优先</option><option value="change">涨跌幅</option><option value="score">研究分</option></select>
      </div>
      <label class="st-search"><Search :size="15"/><input v-model="keyword" maxlength="24" placeholder="搜索沪深代码、名称或池内行业" @keydown.enter="searchFirst" @keydown.esc="keyword=''"><button v-if="keyword" aria-label="清空搜索" @click="keyword=''"><X :size="15"/></button></label>
      <div class="st-filters">
        <button v-for="name in ['全部','买区内','等回调','自选']" :key="name" :class="{selected:tab===name&&!keyword}" @click="setTab(name)">{{name}}{{name==='买区内'?' '+cards.filter(inZone).length:''}}</button>
      </div>
      <small v-if="notice" role="alert" class="warning">{{notice}}</small>
      <div class="st-ticker st-col"><span>股票</span><span>价格 / 涨跌</span><span>信号</span><span>评分</span></div>
      <div class="st-scroll" ref="list">
        <button class="st-ticker" v-for="c in filtered" :key="c.symbol" :class="{selected:focus?.symbol===c.symbol}" @click="choose(c.symbol)">
          <span><b>{{c.name}}</b><small>{{c.symbol}}</small></span>
          <span :class="tone(c.quote?.change)"><b>{{fmt(c.quote?.price)}}</b><small>{{pct(c.quote?.change)}}</small></span>
          <span class="st-signal" :class="inZone(c)?'ready':['不追高','风险过高'].includes(c.action)?'caution':''">{{c.action}}</span>
          <span class="st-num">{{fmt(c.score,0)}}</span>
        </button>
        <button v-for="c in outside" :key="c.code" class="st-line st-result" @click="choose(c.code)"><b>{{c.name}}</b><small>{{c.code}}</small> 查看计划 <ChevronRight :size="14"/></button>
        <p class="st-empty" v-if="!filtered.length&&!outside.length">{{searching?'查询中…':keyword?'未找到该沪深股票':tab==='自选'?'搜索个股，点击星标加入自选':'暂时没有符合条件的股票'}}</p>
      </div>
      <div class="st-flex st-tail"><router-link to="/watchlist">我的自选 ↗</router-link><router-link to="/ai-picks">AI 选股 ↗</router-link><router-link to="/screener">策略选股 ↗</router-link></div>
    </section>

    <article class="st-panel st-focus" ref="focusNode" v-if="focus">
      <div class="st-flex">
        <div>
          <h2>{{focus.name}} <small>{{focus.symbol}} · {{focus.sector}}</small>
            <router-link v-if="watched.some(w=>w.code===focus.symbol)" to="/watchlist" title="已加入自选" class="warning"><Star :size="16" fill="currentColor"/></router-link>
            <button v-else aria-label="加入自选" title="加入自选" :disabled="adding" @click="add"><Star :size="16"/></button>
          </h2>
          <div class="st-price" :class="tone(focus.quote?.change)">{{fmt(focus.quote?.price)}} <span>{{pct(focus.quote?.change)}}</span></div>
        </div>
        <div class="st-actions">
          <router-link class="st-detail" :to="'/stock/'+focus.symbol">个股研究<ArrowUpRight :size="14"/></router-link>
          <div class="st-score" :style="{'--score':(focus.score||0)+'%'}"><b>{{fmt(focus.score,0)}}</b><small>研究分</small></div>
        </div>
      </div>
      <PriceChart :symbol="focus.symbol" :version="focus.bar_hash" :plan="held?null:plan" :bars="focus.bars" :quote="focus.quote"/>
      <div class="st-callout">
        <div class="st-flex"><h3><Crosshair :size="16"/> {{held?'入场筛选 · ':''}}{{focus.action}}</h3>
          <button @click="$emit('decision',focus)">查看依据 <ArrowRight :size="14"/></button></div>
        <p>{{summary}}</p>
        <small v-if="focus.ratio!=null">量比 {{fmt(focus.ratio)}} 倍　·　5 日超额 {{focus.relative>0?'+':''}}{{fmt(focus.relative)}} 个百分点　·　门槛 {{board.threshold}} 分</small>
        <small v-else>{{focus.veto.slice(1).join(' · ')||'数据不完整时不触发入场提醒'}}</small>
      </div>
    </article>

    <aside v-if="focus">
      <section class="st-panel st-order">
        <div class="st-flex"><h2><ChartCandlestick :size="18"/> {{held?'持仓退出计划':'买卖计划'}}</h2><small>{{held?held.holding.horizon+' 个交易日':focus.horizon}}</small></div>
        <template v-if="held">
          <div class="st-range"><span>持仓盈亏 · {{held.holding.shares}} 股</span><b :class="tone(held.pnl)">{{pct(held.pnl)}}</b></div>
          <div class="st-levels">
            <div><i/><span>持仓成本</span><b>{{fmt(held.holding.cost)}}</b><small>元</small></div>
            <div><i/><span>止盈减仓</span><b class="gain">{{fmt(held.holding.target)}}</b><small>元</small></div>
            <div><i/><span>止损失效</span><b class="loss">{{fmt(held.holding.stop)}}</b><small>元</small></div>
          </div>
          <p class="warning">{{held.action}} · {{held.changes.join(' · ')}}</p>
        </template>
        <template v-else-if="plan">
          <div class="st-range"><span>买入观察区 <small>元</small> <span v-if="focus.action==='风险过高'" class="warning">· 风险超限，暂停入场</span></span><b>{{fmt(plan.low)}} – {{fmt(plan.high)}}</b></div>
          <div class="st-levels">
            <div><i/><span>第一止盈</span><b class="gain">{{fmt(plan.targets[0])}}</b><small>1.5 R</small></div>
            <div><i/><span>第二止盈</span><b class="gain">{{fmt(plan.targets[1])}}</b><small>2.5 R</small></div>
            <div><i/><span>止损失效</span><b class="loss">{{fmt(plan.stop)}}</b><small>−{{fmt(plan.risk,1)}}%</small></div>
          </div>
          <small>R 按买区中点至止损价计算，跌幅按上沿估算。</small>
        </template>
        <div v-else class="st-disabled"><ShieldAlert :size="20"/><p>{{focus.veto[0]||'条件不完整'}}。暂不提供买卖价位。</p></div>
        <button class="st-btn primary" v-if="!held" @click="$emit('track',focus.symbol)"><Plus :size="16"/> 录入已持有股票</button>
        <button class="st-btn primary" v-else @click="$emit('decision',held)">查看持仓风控 <ChevronRight :size="15"/></button>
      </section>
      <section class="st-panel st-links">
        <div class="st-flex"><h2><Network :size="17"/> 产业链线索</h2><router-link to="/cls">快讯 ↗</router-link></div>
        <template v-if="focus.links.length">
          <div class="st-flex"><b>{{focus.links[0].theme}}</b><small>{{focus.links[0].date.slice(5)}} 美股{{focus.links[0].intraday?'盘中快照':'收盘参考'}}</small></div>
          <div class="st-flex"><span>{{focus.links[0].name}}</span><b :class="tone(focus.links[0].change)">{{pct(focus.links[0].change)}}</b></div>
          <p>{{focus.links[0].reason}} · {{linkNote}}</p>
          <button @click="$emit('decision',focus)">查看关联依据 · 不计分 <ChevronRight :size="13"/></button>
        </template>
        <template v-else>
          <p>{{focus.name}} · {{focus.sector}} 暂无有效外盘映射，按本地量价判断。</p>
          <router-link to="/sector-leaders">查看板块龙头 ↗</router-link>
        </template>
      </section>
      <section class="st-panel st-risk">
        <div class="st-flex"><h2><Wallet :size="17"/> 持仓风控 <small>{{board.positions.length}} 只</small></h2><button aria-label="录入持仓" @click="$emit('track')"><Plus :size="17"/></button></div>
        <button v-if="!board.positions.length" class="st-add" @click="$emit('track')">设置止盈止损提醒 <ChevronRight :size="14"/></button>
        <button v-else class="st-line" @click="$emit('hold')"><b>{{board.positions[0].name}}</b>{{board.positions[0].action}} <span class="warning">{{riskCount}} 条风险 ↗</span></button>
      </section>
    </aside>
  </div>

  <section class="st-panel st-heat">
    <div class="st-flex"><h2><Layers :size="17"/> 股票池热力图</h2><small>日涨跌幅 · 红涨绿跌 · 灰色为平盘或报价不可用</small></div>
    <div><button v-for="c in cards" :key="c.symbol" :class="{selected:focus?.symbol===c.symbol}" :style="{backgroundColor:color(c.quote?.usable?c.quote.change:null)}" @click="choose(c.symbol)"><b>{{c.name}}</b>{{pct(c.quote?.usable?c.quote.change:null)}}</button></div>
  </section>
</template>
