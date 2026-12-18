<script setup>
import { computed } from 'vue'
const props=defineProps({quote:Object})
const points=computed(()=>{
  const rows=props.quote.trail
  const min=Math.min(...rows), diff=Math.max(...rows)-min
  return rows.map((v,i)=>[(i*112/(rows.length-1)).toFixed(1),diff?(37-(v-min)*33/diff).toFixed(1):20].join(',')).join(' ')
})
</script>
<template>
  <svg class="st-spark" viewBox="0 0 112 42" preserveAspectRatio="none" aria-hidden="true">
    <defs><linearGradient :id="'spark-'+quote.symbol" x2="0" y2="1"><stop stop-color="currentColor" stop-opacity=".33"/><stop offset="1" stop-color="currentColor" stop-opacity="0"/></linearGradient></defs>
    <polygon :fill="'url(#spark-'+quote.symbol+')'" :points="'0,42 '+points+' 112,42'"/>
    <polyline :points="points" fill="none" stroke="currentColor" stroke-linejoin="round" stroke-width="1.8" vector-effect="non-scaling-stroke"/>
  </svg>
</template>
