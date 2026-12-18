<template>
  <div class="crowding-view">
    <div class="qf-page-head">
      <div>
        <div class="qf-title">板块拥挤度 <span class="qf-en">Sector Crowding</span></div>
        <p class="qf-desc">多因子合成行业/概念板块拥挤度（0–100），识别资金过度集中、踩踏退潮风险；点击板块查看其近一年拥挤度趋势。</p>
      </div>
    </div>
    <SectorCrowdingPanel />
  </div>
</template>

<script setup>
import SectorCrowdingPanel from '../components/SectorCrowdingPanel.vue'
</script>

<style scoped>
.crowding-view { padding: 18px 22px; display: flex; flex-direction: column; gap: 14px; max-width: 1400px; margin: 0 auto; }
.page-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.page-h2 { font-size: 18px; font-weight: 700; color: var(--text-1); margin: 0; }
.page-sub { font-size: 12.5px; color: var(--text-3); margin: 4px 0 0; line-height: 1.6; max-width: 880px; }

@media (max-width: 768px) {
  .crowding-view { padding: 12px; }
}
</style>
