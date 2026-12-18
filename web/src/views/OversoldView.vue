<template>
  <div class="oversold-view">
    <div class="qf-page-head">
      <div>
        <div class="qf-title">超跌反弹 <span class="qf-en">Oversold Rebound</span></div>
        <p class="qf-desc">谁从上面跌下来比较多：板块层看整体回撤（中位回撤 + 超跌股占比），个股层看每只票「本轮回撤」与反弹迹象（距低点回升 / 当日与 5 日转正）。本轮回撤按波段记档制切分——下跌中自低点回升即封存本轮下跌波（波顶日期→波低日期+跌幅），另算反弹值与「反弹后距顶」（还-X% = 回本缺口）；反弹期间自反弹高点回撤超过 5%（板块合成序列 3%）才算反弹结束、开启新一波。点板块行展开个股；「反弹中」徽标 = 超跌且回升未兑现，「创新低」提示仍在探底。表头点击可排序。</p>
      </div>
    </div>
    <OversoldPanel />
  </div>
</template>

<script setup>
import OversoldPanel from '../components/OversoldPanel.vue'
</script>

<style scoped>
.oversold-view { padding: 18px 22px; display: flex; flex-direction: column; gap: 14px; max-width: 1400px; margin: 0 auto; }
.page-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.page-h2 { font-size: 18px; font-weight: 700; color: var(--text-1); margin: 0; }
.page-sub { font-size: 12.5px; color: var(--text-3); margin: 4px 0 0; line-height: 1.6; max-width: 880px; }

@media (max-width: 768px) {
  .oversold-view { padding: 12px; }
}
</style>
