<script setup>
import { ref, onMounted } from 'vue'
import { fields, stamp, request, message } from './shared'
const meta=ref(), cfg=ref(), pool=ref(''), error=ref(''), busy=ref(false), info=ref('')
const emit=defineEmits(['changed'])
const nums={ active_count:'补充成交额前 N 只', threshold:'研究分门槛', max_gain:'防追高涨幅 (%)', max_risk:'上沿风险上限 (%)',min_volume_ratio:'日量比下限', fee_bps:'单边综合费率 (bp)', slip_bps:'单边滑点 (bp)' }
const status={ok:'正常',failed:'不可用',partial:'部分缺失',idle:'非连续竞价时段'}
async function load(){
  try {
    meta.value=await request('config')
    cfg.value=meta.value.config
    pool.value=cfg.value.pool.join(', ')
  } catch(e){error.value=message(e)}
}
onMounted(load)
async function save(refresh=false){
  busy.value=true
  error.value=info.value=''
  try {
    if(refresh) await request('refresh',{})
    else {
      cfg.value.pool=pool.value.split(/[,，\s]+/).filter(Boolean)
      await request('config',cfg.value,'put')
      await load()
    }
    info.value=refresh?'已请求重新扫描，后台在线时生效。':'策略已保存，下次扫描按新条件判断。'
    emit('changed')
  }catch(e){ error.value=message(e) }
  finally{ busy.value=false }
}
</script>
<template>
  <form class="st-stack" @submit.prevent="save()">
    <div class="st-flex">
      <h2>沪深 A 股 · 公共策略</h2>
      <div class="st-actions"><button type="button" class="st-btn" :disabled="busy" @click="save(true)">请求扫描</button><button class="st-btn primary" :disabled="busy || !cfg">保存配置</button></div>
    </div>
    <p v-if="error" role="alert" class="warning">{{error}}</p><p v-if="info" class="ai">{{info}}</p>
    <template v-if="cfg">
      <div class="st-two">
        <section class="st-panel st-stack">
          <label>基础股票池 · 1–60 只沪深 A 股，六位代码<textarea v-model="pool" rows="5" required /></label>
          <small>按行情快照额外加入成交额前 N 只，过滤风险标记并去重。N 为 0 时仅扫描基础池。自选和持仓不进入公共池。</small>
          <h3>风控与验证成本</h3>
          <div class="st-formgrid">
            <label v-for="(v,k) in nums" :key="k">{{v}}<input type="number" v-model.number="cfg[k]" step="any" min="0" required></label>
          </div>
          <small>综合费率和滑点均为估算，复盘按双边计入。费率请结合实际佣金和税费设置。</small>
        </section>
        <section class="st-panel st-stack">
          <h3>信号来源</h3>
          <label class="st-flex" v-for="(v,k) in meta.sources" :key="k">
            <span><input type="checkbox" v-model="cfg.sources" :value="k" :disabled="k==='daily'"> {{v.label}}</span>
            <small>{{cfg.sources.includes(k)?(status[v.state?.status]||'待采集'):'关闭'}}　{{stamp(v.state?.ts)}}</small>
          </label>
          <small>外盘只提供产业链参考。关闭盘中报价后，不能触发盘中入场和价格风控。</small>
          <h3>评分权重 · 合计 {{Object.values(cfg.weights).reduce((a,v)=>a+Number(v),0)}}%</h3>
          <div class="st-formgrid">
            <label v-for="(v,k) in fields" :key="k">{{v}}<input type="number" v-model.number="cfg.weights[k]" min="0" max="100" required></label>
          </div>
        </section>
      </div>
      <section class="st-panel">
        <h3>运行监控</h3>
        <p>上次后台扫描 {{stamp(meta.worker?.ts)}} · 北京时间</p>
        <p>外部推送　成功 {{meta.delivery.sent||0}}　待发送 {{meta.delivery.pending||0}}　失败 {{meta.delivery.failed||0}}</p>
        <details><summary>最近操作</summary><p v-for="(log,i) in meta.audit" :key="i">{{stamp(log.ts)}}　{{log.event}}</p></details>
      </section>
    </template>
  </form>
</template>
