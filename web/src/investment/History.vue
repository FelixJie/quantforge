<script setup>
import { ref, computed, watch } from 'vue'
import { stamp, fmt, pct, request, message } from './shared'
import VChart from '../charts'
const props=defineProps({mode:String})
defineEmits(['snapshot'])
const horizon=ref(5), data=ref(), error=ref('')
let seq=0
watch([horizon,()=>props.mode],async()=>{
  const s=++seq
  error.value=''
  try {
    const r=await request('history?horizon='+horizon.value)
    if(s===seq) data.value=r
  }catch(e){error.value=message(e)}
},{immediate:true})
const stats=computed(()=>data.value?.stats)
const performance=computed(()=>{
  const rows=stats.value.curve
  return {
    grid:{left:52,right:25,top:35,bottom:30},color:['#5596ff','#b591fa'],
    xAxis:{type:'category',data:rows.map(r=>r.end+' '+r.symbol),axisLabel:{color:'#8f9fbc'}},
    yAxis:{type:'value',splitLine:{lineStyle:{color:'#233042'}},axisLabel:{color:'#8f9fbc',formatter:'{value}%'}},
    tooltip:{trigger:'axis',renderMode:'richText'},legend:{textStyle:{color:'#bac7db'}},
    series:['净变动','上证指数'].map((name,i)=>({name,type:'line',data:rows.map(r=>i?r.benchmark:r.net)}))
  }
})
</script>
<template>
  <p class="loss" role="alert" v-if="error">{{error}}</p>
  <div v-else-if="!data" class="st-empty">读取归档…</div>
  <div v-else-if="mode==='reports'" class="st-stack">
    <div v-if="!data.reports.length" class="st-panel st-empty">尚无日报，交易日盘前、盘中及收盘后自动归档。</div>
    <details class="st-panel" v-for="(r,i) in data.reports" :key="r.id" :open="i===0">
      <summary>{{r.day}} · {{r.phase}}报告　{{r.data.title}}　<small>{{stamp(r.ts,false)}} 北京时间</small></summary>
      <template v-if="r.data.attribution">
        <p>{{r.data.start}} 至 {{r.day}} 到期的 5 日样本，已扣除手续费和滑点。</p>
        <div class="st-entry" v-for="group in r.data.attribution" :key="group.kind+group.name">
          <b>{{group.name}}</b>　{{group.metrics.n}} 条 · 超额 {{pct(group.metrics.excess)}} · 最大回撤 {{pct(group.metrics.drawdown)}}
          <p>{{group.note}}</p>
        </div>
      </template>
      <template v-else>
      <p><span v-for="(n,key) in r.data.counts" :key="key">{{key}} {{n}}　</span></p>
      <p v-if="r.data.performance">历史一日验证 {{r.data.performance.n}} 条 · 均值 {{pct(r.data.performance.net)}}</p>
      <div class="st-two">
        <section><h3>重点观察</h3>
          <button class="st-line" v-for="c in r.data.picks" :key="c.id" @click="$emit('snapshot',c.id)"><b>{{c.name}} {{c.symbol}}</b><span>{{c.score??'—'}}</span>{{c.action}} ↗</button>
        </section>
        <section>
          <h3>持仓跟踪</h3>
          <p v-if="!r.data.risks.length">该报告未记录个人持仓。</p>
          <button class="st-line" v-for="c in r.data.risks" :key="c.id" @click="$emit('snapshot',c.id)">{{c.name}} {{c.symbol}}　{{c.action}} ↗</button>
        </section>
      </div>
      </template>
    </details>
  </div>
  <div v-else class="st-stack">
    <section class="st-panel st-stack">
      <div class="st-flex"><h2>信号验证</h2><div class="st-segment"><button v-for="n in [1,5,20]" :class="{selected:horizon===n}" :key="n" @click="horizon=n">{{n}} 日</button></div></div>
      <div class="st-five">
        <span>已验证 / 符合条件<b>{{stats.summary.n}} / {{stats.total}}</b></span>
        <span>方向命中率<b>{{pct(stats.summary.hit)}}</b></span>
        <span>平均净变动<b>{{pct(stats.summary.net)}}</b></span>
        <span>相对 上证指数<b>{{pct(stats.summary.excess)}}</b></span>
        <span>最大回撤<b>{{pct(stats.summary.drawdown)}}</b></span>
      </div>
      <VChart v-if="stats.curve.length" class="st-chart" autoresize :option="performance"/>
      <p v-else>暂无到期且具备完整日线的信号。观察记录不计入命中率。</p>
      <small>同股同日首次满足条件，下一交易日开盘起算，扣双边费用和滑点。只衡量方向，不模拟成交。一日窗口是开盘至收盘的价格变动，未模拟当日卖出。日线缺失或首日一字板不结算。</small>
    </section>
    <section class="st-panel st-stack">
      <h3>策略版本归因</h3>
      <p v-if="!stats.groups.length">暂无可归因样本。</p>
      <div v-for="g in stats.groups" :key="g.kind+g.name" class="st-entry">
        <b>{{g.name}}</b>　{{g.n}} 条 · 净方向命中 {{pct(g.hit)}} · 平均盈亏比 {{fmt(g.ratio)}} · 平均不利波动 {{pct(g.adverse)}} · 最大回撤 {{pct(g.drawdown)}}<br>
        上证指数 {{pct(g.benchmark)}} · 超额 {{pct(g.excess)}} · 成本 {{g.cost}} bp
      </div>
    </section>
    <div class="st-two">
      <section class="st-panel">
        <h3>判断快照 · 最近 150 条</h3>
        <button class="st-line" v-for="s in data.signals" :key="s.id" @click="$emit('snapshot',s.id)">
          <small>{{stamp(s.ts)}}</small><b>{{s.symbol}}</b><span>{{s.personal?'持仓 · ':''}}{{s.action}} ↗</span>
        </button>
      </section>
      <section class="st-panel">
        <h3>已结束跟踪</h3>
        <p v-if="!data.closed.length">暂无已结束的持仓记录。</p>
        <p class="st-entry" v-for="r in data.closed" :key="r.id">{{stamp(r.closed)}} · {{r.symbol}}　{{r.data.shares}} 股<br>{{r.data.thesis}}</p>
      </section>
    </div>
  </div>
</template>
