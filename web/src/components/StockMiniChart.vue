<template>
  <div class="mini-chart" ref="chartContainer">
    <canvas ref="canvas" :style="{ width: width + 'px', height: height + 'px' }"></canvas>
  </div>
</template>

<script setup>
import { ref, watch, onMounted } from 'vue'

const props = defineProps({
  data: {
    type: Array,
    default: () => []
  },
  width: {
    type: Number,
    default: 120
  },
  height: {
    type: Number,
    default: 48
  },
  color: {
    type: String,
    default: null // 'red' or 'green', if null auto detect
  },
  // 分时模式：X 轴按完整交易日(240 分钟)定位，避免盘初寥寥几点被拉满整宽
  intraday: {
    type: Boolean,
    default: true
  },
  // 昨收基准价(用于基准线与涨跌着色)；缺省时用首点兜底
  preClose: {
    type: Number,
    default: null
  }
})

const canvas = ref(null)
const chartContainer = ref(null)

// 交易日分钟槽位：09:30→0 ... 11:30→120，13:00→121 ... 15:00→240(共 241 槽)
const SESSION_MINUTES = 240
function minuteSlot(hhmm) {
  // hhmm 形如 "0930" / "1305"，也兼容 "09:30"
  const s = String(hhmm).replace(':', '')
  const h = parseInt(s.slice(0, 2), 10)
  const m = parseInt(s.slice(2, 4), 10)
  if (Number.isNaN(h) || Number.isNaN(m)) return null
  const mins = h * 60 + m
  const open1 = 9 * 60 + 30   // 09:30
  const noon = 11 * 60 + 30   // 11:30
  const open2 = 13 * 60       // 13:00
  const close = 15 * 60       // 15:00
  if (mins <= open1) return 0
  if (mins <= noon) return mins - open1
  if (mins < open2) return noon - open1            // 午休并到 120
  if (mins <= close) return (noon - open1) + (mins - open2)
  return SESSION_MINUTES
}

/* 同花顺式迷你分时：
   ① 昨收基准虚线 ② 价格线(按当日红涨绿跌) ③ 均价黄线(有 avg 数据才画)
   ④ 两色渐变面积——基准线上方洇红、下方洇绿(clip 分区填色)
   ⑤ 最新价小圆点带光晕 */
function drawChart() {
  if (!canvas.value || !props.data || props.data.length < 2) return

  const ctx = canvas.value.getContext('2d')
  const data = props.data

  // HiDPI：物理像素 = 逻辑尺寸 × dpr，再整体缩放，避免高分屏发糊
  const dpr = window.devicePixelRatio || 1
  if (canvas.value.width !== Math.round(props.width * dpr) ||
      canvas.value.height !== Math.round(props.height * dpr)) {
    canvas.value.width = Math.round(props.width * dpr)
    canvas.value.height = Math.round(props.height * dpr)
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, props.width, props.height)

  const closes = data.map(d => d.close)
  const avgs = data.map(d => (d.avg != null && Number.isFinite(d.avg)) ? d.avg : null)
  const hasAvg = avgs.some(a => a != null)
  // 基准价：优先昨收，否则用首点。用于着色 + 基准线，并纳入纵轴范围。
  const base = props.preClose != null && Number.isFinite(props.preClose)
    ? props.preClose
    : closes[0]
  const allVals = hasAvg ? [...closes, ...avgs.filter(a => a != null), base] : [...closes, base]
  const min = Math.min(...allVals)
  const max = Math.max(...allVals)
  const range = max - min || 1
  // 上下各留 6% 余量,避免最高点贴边被裁
  const pad = range * 0.08

  // 颜色：相对昨收的涨跌
  const last = closes[closes.length - 1]
  const isDown = props.color === 'green' || (!props.color && last < base)
  const lineColor = isDown ? '#16a34a' : '#dc2626'
  const upTint = 'rgba(220, 38, 38, 0.16)'
  const dnTint = 'rgba(22, 163, 74, 0.15)'

  const padding = 3
  const chartWidth = props.width - padding * 2
  const chartHeight = props.height - padding * 2
  const top = padding + pad / (range + pad * 2) * chartHeight
  const bottom = padding + chartHeight - pad / (range + pad * 2) * chartHeight

  // X 坐标：分时模式按交易日分钟定位(固定满日宽度)，否则等距铺满
  const xAt = (d, i) => {
    if (props.intraday) {
      const slot = minuteSlot(d.datetime ?? d.time)
      if (slot != null) return padding + (slot / SESSION_MINUTES) * chartWidth
    }
    return padding + (i / (data.length - 1)) * chartWidth
  }
  const yAt = (c) => top + (1 - (c - min + pad) / (range + pad * 2)) * (bottom - top)

  // 基准线(昨收) —— 一条淡淡的水平虚线
  const baseY = yAt(base)
  ctx.save()
  ctx.beginPath()
  ctx.setLineDash([3, 3])
  ctx.moveTo(padding, baseY)
  ctx.lineTo(padding + chartWidth, baseY)
  ctx.strokeStyle = 'rgba(100, 116, 139, 0.40)'
  ctx.lineWidth = 1
  ctx.stroke()
  ctx.restore()

  // 价格/均价路径(均价断点分段)
  const pricePath = () => {
    ctx.beginPath()
    data.forEach((d, i) => {
      const x = xAt(d, i), y = yAt(d.close)
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y)
    })
  }
  const segs = []
  let cur = null
  data.forEach((d, i) => {
    if (avgs[i] != null) {
      if (!cur) cur = []
      cur.push([xAt(d, i), yAt(avgs[i])])
    } else if (cur) { segs.push(cur); cur = null }
  })
  if (cur) segs.push(cur)

  // 两色渐变面积：以基准线为界,上方洇红 / 下方洇绿(先建面积路径,再用 clip 分区填)
  pricePath()
  const lastX = xAt(data[data.length - 1], data.length - 1)
  const firstX = xAt(data[0], 0)
  ctx.lineTo(lastX, padding + chartHeight)
  ctx.lineTo(firstX, padding + chartHeight)
  ctx.closePath()
  ctx.save()
  ctx.clip()
  // 基准线上方 → 红系渐变
  if (baseY > padding) {
    const gUp = ctx.createLinearGradient(0, padding, 0, baseY)
    gUp.addColorStop(0, upTint); gUp.addColorStop(1, 'rgba(220, 38, 38, 0.02)')
    ctx.fillStyle = gUp
    ctx.fillRect(padding, padding, chartWidth, baseY - padding)
  }
  // 基准线下方 → 绿系渐变
  if (baseY < padding + chartHeight) {
    const gDn = ctx.createLinearGradient(0, baseY, 0, padding + chartHeight)
    gDn.addColorStop(0, 'rgba(22, 163, 74, 0.02)'); gDn.addColorStop(1, dnTint)
    ctx.fillStyle = gDn
    ctx.fillRect(padding, baseY, chartWidth, padding + chartHeight - baseY)
  }
  ctx.restore()

  // 价格折线(圆角收边)
  pricePath()
  ctx.strokeStyle = lineColor
  ctx.lineWidth = 1.4
  ctx.lineJoin = 'round'
  ctx.lineCap = 'round'
  ctx.stroke()

  // 均价线(同花顺标志性的黄线)
  if (hasAvg) {
    ctx.save()
    ctx.strokeStyle = '#e8a825'
    ctx.lineWidth = 1
    ctx.lineJoin = 'round'
    for (const seg of segs) {
      ctx.beginPath()
      seg.forEach(([x, y], i) => { if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y) })
      ctx.stroke()
    }
    ctx.restore()
  }

  // 最新价光点
  const ly = yAt(last)
  ctx.beginPath()
  ctx.arc(lastX, ly, 4.5, 0, Math.PI * 2)
  ctx.fillStyle = isDown ? 'rgba(22, 163, 74, 0.18)' : 'rgba(220, 38, 38, 0.18)'
  ctx.fill()
  ctx.beginPath()
  ctx.arc(lastX, ly, 1.8, 0, Math.PI * 2)
  ctx.fillStyle = lineColor
  ctx.fill()
}

watch(() => props.data, () => {
  drawChart()
}, { deep: true })
watch(() => [props.width, props.height, props.preClose], () => {
  drawChart()
})

onMounted(() => {
  drawChart()
})
</script>

<style scoped>
.mini-chart {
  display: flex;
  align-items: center;
  justify-content: center;
}

.mini-chart canvas {
  display: block;
}
</style>
