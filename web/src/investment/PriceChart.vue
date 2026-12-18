<script setup>
import { computed, ref, watch } from 'vue'
import VChart from '../charts'
import { request, message, fmt, stamp } from './shared'

const props = defineProps({symbol:String, version:String, plan:Object, bars:Array, quote:Object})
const rows=ref([]), loading=ref(true), error=ref(''), span=ref(20), levels=ref(true)
let seq=0
watch(()=>[props.symbol,props.version,!!props.bars],async()=>{
  const key=++seq
  loading.value=true
  error.value=''
  rows.value=[]
  try {
    const result=props.bars||await request('bars/'+props.symbol)
    if (key===seq) rows.value=result
  } catch(e) {
    if (key===seq) error.value=message(e)
  } finally { if(key===seq) loading.value=false }
},{immediate:true})

function avg(n,end=rows.value.length){
  return end<n?null:Number((rows.value.slice(end-n,end).reduce((a,b)=>a+b.close,0)/n).toFixed(2))
}
const volumeOk=computed(()=>{
  const volumes=rows.value.slice(-span.value).map(b=>b.volume).sort((a,b)=>a-b)
  const mid=volumes[Math.floor(volumes.length/2)]
  return volumes.every(v=>v>=mid/20 && v<=mid*20)
})
const chart=computed(()=>{
  const all=rows.value, view=all.slice(-span.value), dates=view.map(b=>b.datetime)
  const up='#ff596b', down='#15ce9a', axis={color:'#91a5c0',fontSize:10}
  const plan=levels.value && props.plan
  function ma(n,color) {
    return {name:'MA'+n,type:'line',symbol:'none',lineStyle:{color,width:1.45},itemStyle:{color},
      data:view.map((b,i)=>avg(n,all.length-view.length+i+1))}
  }
  const marks=plan?{
    markArea:{silent:true,itemStyle:{color:'#55b9ff21',borderWidth:1,borderColor:'#59b8ff60'},
      data:[[{yAxis:plan.low},{yAxis:plan.high}]]},
    markLine:{symbol:'none',silent:true,animation:false,
      data:[['止盈 1',plan.targets[0],up],['失效',plan.stop,down]].map(([name,yAxis,color])=>({
        name,yAxis,lineStyle:{color,type:'dashed',width:1},
        label:{show:true,formatter:name+' '+fmt(yAxis),position:'insideStartTop',color,fontSize:10,backgroundColor:'#0d1827e6',padding:[2,3]}
      }))}
  }:{}
  return {
    backgroundColor:'transparent',animation:false,
    tooltip:{trigger:'axis',axisPointer:{type:'cross'},confine:true,renderMode:'richText',backgroundColor:'#192439',
      textStyle:{fontSize:12,color:'#dbe6ff'},borderColor:'#334360'},
    axisPointer:{link:[{xAxisIndex:'all'}]},
    grid:[{top:18,left:3,right:51,height:volumeOk.value?'65%':'81%'},{top:'76%',left:3,right:51,height:'14%'}],
    xAxis:[0,1].map(i=>({gridIndex:i,type:'category',data:dates,boundaryGap:true,
      axisLine:{show:false},axisTick:{show:false},axisLabel:{...axis,show:i===1,hideOverlap:true,formatter:s=>s.slice(5)}})),
    yAxis:[0,1].map(i=>({gridIndex:i,scale:true,type:'value',position:'right',splitNumber:i?1:5,
      ...(!i&&plan?{min:({min})=>Math.min(min,plan.stop)*.99,max:({max})=>Math.max(max,plan.targets[0])*1.012}:{}),
      splitLine:{show:!i,lineStyle:{color:'#263449',type:'dashed'}},axisLabel:{...axis,show:!i,formatter:v=>fmt(v),showMinLabel:false,showMaxLabel:false}})),
    dataZoom:[{type:'inside',xAxisIndex:[0,1],minValueSpan:8,zoomOnMouseWheel:'ctrl'}],
    series:[{type:'candlestick',name:'日 K',barMaxWidth:13,itemStyle:{color:up,color0:down,borderColor:up,borderColor0:down},
      ...marks,dimensions:['日期','开','收','低','高'],encode:{x:0,y:[1,2,3,4]},data:view.map(r=>[r.datetime,r.open,r.close,r.low,r.high])},
      ma(5,'#ffc66c'),ma(20,'#a38cff'),{type:'bar',name:'成交量（源数据）',xAxisIndex:1,yAxisIndex:1,barMaxWidth:13,
      data:volumeOk.value?view.map(b=>({value:b.volume,itemStyle:{color:(b.close>=b.open?up:down)+'99'}})):[]}]
  }
})
</script>

<template>
  <div class="st-legend">
    <span><span style="color:#ffc66c">MA5 {{fmt(avg(5))}}</span>　<span style="color:#b9a6ff">MA20 {{fmt(avg(20))}}</span></span>
    <div class="st-segment">
      <button v-if="plan" class="st-band" :class="{selected:levels}" :aria-pressed="levels" @click="levels=!levels">买区</button>
      <button v-for="n in [20,60,120]" :key="n" :class="{selected:n===span}" @click="span=n">{{n}} 日</button>
    </div>
  </div>
  <div v-if="loading || error || !rows.length" class="st-empty st-chart">{{error || (loading?'正在读取日线…':'尚无已收盘日线')}}</div>
  <VChart v-else class="st-chart" autoresize :option="chart" :update-options="{notMerge:true}" />
  <div class="st-flex st-asof"><small>日 K · {{rows.at(-1)?.datetime||'—'}}　{{plan&&levels?'蓝色买区':''}}{{volumeOk?'':' · 异常量柱已隐藏'}}</small><small :class="{warning:!quote?.usable}">{{quote?.live?'盘中 '+stamp(quote.ts,false):quote?.usable?'收盘参考 · 元':'历史参考 · 报价不可用'}}</small></div>
</template>
