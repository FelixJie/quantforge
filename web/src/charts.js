// 共享 ECharts 注册：图表页局部 `import VChart from '../charts'` 使用，
// 不在 main.js 全局注册 —— 否则 echarts(~500KB) 会被打进首包，
// 而首页/登录页并不画图。模板里 <v-chart> 会解析到 VChart。
import VChart from 'vue-echarts'
import { use, registerTheme } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import {
  LineChart, CandlestickChart, BarChart, TreemapChart, ScatterChart,
} from 'echarts/charts'
import {
  GridComponent, TooltipComponent, LegendComponent, AxisPointerComponent,
  DataZoomComponent, TitleComponent, MarkLineComponent, MarkPointComponent, MarkAreaComponent,
} from 'echarts/components'

use([
  CanvasRenderer,
  LineChart, CandlestickChart, BarChart, TreemapChart, ScatterChart,
  GridComponent, TooltipComponent, LegendComponent, AxisPointerComponent,
  DataZoomComponent, TitleComponent, MarkLineComponent, MarkPointComponent, MarkAreaComponent,
])

// 全站默认图表主题「qf-light」（main.js 里 app.provide('ecTheme') 注入，
// 所有 <v-chart> 自动套用，无需每页传 :theme）：
// ① 全局字体 = DIN 行情数字 + 中文回落（各视图 axisLabel 不写 fontFamily 时自动继承）
// ② 多系列默认调色板（视图显式指定 series 颜色则仍以视图为准）
// 只放「各页通常不显式设置」的键，深度合并不会覆盖各视图自己的样式。
registerTheme('qf-light', {
  color: ['#2563eb', '#0891b2', '#7c3aed', '#d97706', '#db2777', '#0d9488', '#65a30d', '#9333ea'],
  textStyle: {
    fontFamily: "'DIN Alternate', 'Bahnschrift', 'Roboto Condensed', 'PingFang SC', 'Microsoft YaHei', 'Segoe UI', sans-serif",
  },
})

export default VChart
