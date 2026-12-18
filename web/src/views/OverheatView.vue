<template>
  <div class="overheat-view">
    <div class="qf-page-head">
      <div>
        <div class="qf-title">超涨下跌 <span class="qf-en">Overheat &amp; Pullback</span></div>
        <p class="qf-desc">谁从下面涨上来比较猛：板块层看整体涨幅（本轮涨幅 + 超涨股占比），个股层看每只票「本轮涨幅」与回落迹象（距波高回调 / 当日与 5 日转跌）。与「超跌反弹」同一套波段记档制，方向相反——上涨中自波高回落即封存本轮上涨波（波低日期→波高日期+涨幅），另算回调值与「回调后距低」（还+X% = 保住的涨幅）；回调期间自低点反弹超过 5%（板块合成序列 3%）才算回调结束、开启新一波。点板块行展开个股；「创新高」= 仍在涨，「回调中」= 涨多后开始回落。表头点击可排序。</p>
      </div>
    </div>
    <OverheatPanel />
  </div>
</template>

<script setup>
import OverheatPanel from '../components/OverheatPanel.vue'
</script>

<style scoped>
.overheat-view { padding: 18px 22px; display: flex; flex-direction: column; gap: 14px; max-width: 1400px; margin: 0 auto; }

@media (max-width: 768px) {
  .overheat-view { padding: 12px; }
}
</style>
