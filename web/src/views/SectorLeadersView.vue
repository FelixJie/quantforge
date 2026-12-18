<template>
  <div class="leaders-view">
    <div class="qf-page-head">
      <div>
        <div class="qf-title">板块龙头股 <span class="qf-en">Sector Leaders</span></div>
        <p class="qf-desc">每个板块的双维度龙头识别：基本面龙头（市值/利润/成长 = 核心资产定盘星）× 市场量价龙头（动量/资金/涨停 = 人气焦点），双龙头同一只即「共振」。点击龙头卡进入个股页。</p>
      </div>
    </div>
    <SectorLeadersPanel />
  </div>
</template>

<script setup>
import SectorLeadersPanel from '../components/SectorLeadersPanel.vue'
</script>

<style scoped>
.leaders-view { padding: 18px 22px; display: flex; flex-direction: column; gap: 14px; max-width: 1400px; margin: 0 auto; }
.page-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.page-h2 { font-size: 18px; font-weight: 700; color: var(--text-1); margin: 0; }
.page-sub { font-size: 12.5px; color: var(--text-3); margin: 4px 0 0; line-height: 1.6; max-width: 880px; }

@media (max-width: 768px) {
  .leaders-view { padding: 12px; }
}
</style>
