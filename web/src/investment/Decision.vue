<script setup>
import { fields, fmt, pct, stamp, tone } from './shared'
import { ShieldCheck, Network } from 'lucide-vue-next'
defineProps({card:Object, historical:Boolean})
defineEmits(['track','snapshot'])
</script>
<template>
  <div class="st-stack">
    <div class="st-flex">
      <h2>{{card.name}} <small>{{card.symbol}}</small>　{{card.action}}</h2><b class="ai">{{fmt(card.score,1)}} <small>/ 100</small></b>
    </div>
    <p v-if="historical" class="warning">原始判断 #{{card.id}} · {{stamp(card.ts)}}，未按最新行情重算</p>
    <p v-if="card.holding">原始逻辑 · {{card.holding.thesis}}<br>失效条件 · {{card.holding.invalidation}}<br>成本 {{fmt(card.holding.cost)}}　止损 {{fmt(card.holding.stop)}}　止盈 {{fmt(card.holding.target)}} 元<br>{{card.changes.join(' · ')}}</p>
    <p>{{card.quote?.source||'缺失报价'}}　{{card.quote?.ts?stamp(card.quote.ts):card.quote?.date}}　{{fmt(card.quote?.price)}} 元　{{pct(card.quote?.change)}}<br>
      {{card.horizon}} · 研究分仅用于排序，不代表胜率
    </p>
    <section v-if="card.plan && !card.holding">
      <h3>回调买入计划</h3>
      <div class="st-trio">
        <span>观察区间<b>{{fmt(card.plan.low)}} – {{fmt(card.plan.high)}}</b></span>
        <span>止损失效<b class="loss">{{fmt(card.plan.stop)}}</b></span>
        <span>两档止盈<b>{{card.plan.targets.map(v=>fmt(v)).join(' / ')}}</b></span>
      </div>
      <small>{{card.plan.basis}}</small>
    </section>
    <section v-if="!card.holding">
      <h3><ShieldCheck :size="16"/> 买入前确认</h3><p>{{card.trigger}}</p>
      <p v-for="v in card.veto" :key="v" class="warning">• {{v}}</p>
      <p v-for="v in card.conditions" :key="v">• {{v}}</p>
    </section>
    <section>
      <h3>行情依据与风险</h3>
      <p v-for="v in card.why" :key="v">• {{v}}</p>
      <p v-for="v in (card.holding?card.risks.slice(-1):card.risks)" :key="v" class="warning">• {{v}}</p>
    </section>
    <section>
      <h3>量价评分</h3>
      <div v-for="(title,k) in fields" :key="k" class="st-dimension">
        <span>{{title}}</span><div class="st-track"><i :style="{width:(card.dims[k]||0)+'%'}"></i></div><b>{{card.dims[k]??'—'}}</b>
      </div>
    </section>
    <section v-if="card.links.length">
      <h3><Network :size="16"/> {{card.name}} · 海外产业链关联</h3>
      <div v-for="r in card.links" :key="r.name" class="st-entry">
        <b>{{r.theme}} · {{r.name}}</b>　<span :class="tone(r.change)">{{pct(r.change)}}</span>
        <p>{{r.reason}}</p>
        <small>美股 {{r.date}} {{r.intraday?'盘中快照':'收盘参考'}} · 北京时间 {{stamp(r.fetched)}} 采集</small>
      </div>
      <small>按产业链关系映射，不代表因果。外盘涨跌不计入研究分或触发条件。</small>
    </section>
    <small>{{card.strategy}} <template v-if="card.data_version"><br>数据版本 {{card.data_version}} · 双边费用及滑点假设 {{card.cost_bps}} bp</template></small>
    <p v-for="r in card.results" :key="r.horizon">{{r.horizon}} 日{{r.direction===-1?'退出相对继续持有的净差额':'净方向变动'}} {{pct(r.net)}} · 相对同向上证指数 {{pct(r.excess)}} · 最大回撤 {{pct(r.drawdown)}}</p>
    <div class="st-actions" v-if="!historical">
      <router-link class="st-btn" :to="{path:'/backtest',query:{symbol:card.symbol}}">策略回测</router-link>
      <button v-if="card.id" class="st-btn" @click="$emit('snapshot',card.id)">上次判断快照 #{{card.id}}</button>
      <button v-if="!card.holding" class="st-btn primary" @click="$emit('track',card.symbol)">录入已持有股票</button>
    </div>
  </div>
</template>
