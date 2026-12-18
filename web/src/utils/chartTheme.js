// 浅色护眼主题下的 ECharts 公共配色 / 配置
// 单一来源,供各视图图表复用,避免每处硬编码深色值。
// A 股语义:红涨绿跌。
// 令牌与 assets/global.css 同步(11-23 精修版):坐标轴/tooltip 数字走 DIN。

export const UP = '#dc2626'      // 红 = 涨
export const DOWN = '#16a34a'    // 绿 = 跌
export const ACCENT = '#2563eb'  // 品牌蓝
export const CYAN = '#0891b2'
export const PURPLE = '#7c3aed'
export const AMBER = '#d97706'

// 文本/线条/网格基色(与 global.css 令牌一致)
export const TEXT_1 = '#17233d'
export const TEXT_2 = '#4a5872'
export const TEXT_3 = '#74839f'
export const BORDER = '#e8ecf3'
export const BORDER_LIGHT = '#d5dcec'
export const SPLIT = '#eef1f6'
export const SURFACE = '#ffffff'

// 行情数字字体:macOS/iOS=DIN Alternate,Windows=Bahnschrift(Win10+ 自带 DIN 衍生)
export const NUM_FONT = "'DIN Alternate', 'Bahnschrift', 'Roboto Condensed', 'Segoe UI', -apple-system, sans-serif"

// 多系列调色板(折线/柱状对比用,白底可读)
export const PALETTE = [ACCENT, CYAN, PURPLE, AMBER, '#db2777', '#0d9488', '#65a30d', '#9333ea']

// 浅色 tooltip
export const tooltip = (extra = {}) => ({
  backgroundColor: 'rgba(255,255,255,0.96)',
  borderColor: BORDER,
  borderWidth: 1,
  padding: [7, 10],
  textStyle: { color: TEXT_1, fontSize: 11 },
  extraCssText: 'box-shadow: 0 4px 14px rgba(23,32,54,0.12); border-radius: 6px;',
  ...extra,
})

// 浅色 category 轴
export const catAxis = (extra = {}) => ({
  type: 'category',
  axisTick: { show: false },
  axisLine: { lineStyle: { color: BORDER_LIGHT } },
  axisLabel: { color: TEXT_2, fontSize: 10, fontFamily: NUM_FONT },
  ...extra,
})

// 浅色 value 轴
export const valAxis = (extra = {}) => ({
  type: 'value',
  axisLine: { show: false },
  axisTick: { show: false },
  axisLabel: { color: TEXT_2, fontSize: 10, fontFamily: NUM_FONT },
  splitLine: { lineStyle: { color: SPLIT } },
  ...extra,
})

// 十字准星 axisPointer
export const crossPointer = {
  type: 'cross',
  lineStyle: { color: '#b6c2d6' },
  crossStyle: { color: '#b6c2d6' },
  label: { backgroundColor: '#3d4a63', fontSize: 10 },
}
