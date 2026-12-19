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

// Shared Stock Trade AI chart theme. Explicit series colors remain intact.
registerTheme('qf-terminal', {
  color: ['#6cbaff', '#67d7ee', '#b399ff', '#f4be79', '#ff84bd', '#28d6a5'],
  backgroundColor: 'transparent',
  textStyle: { color: '#b6c5dc', fontFamily: "'DIN Alternate', 'Bahnschrift', 'PingFang SC', 'Microsoft YaHei', sans-serif" },
  title: { textStyle: { color: '#eaf0fc' }, subtextStyle: { color: '#95a6c0' } },
  legend: { textStyle: { color: '#b6c5dc' } },
  categoryAxis: { axisLine: { lineStyle: { color: '#34465f' } }, axisLabel: { color: '#95a6c0' }, splitLine: { lineStyle: { color: '#233249' } } },
  valueAxis: { axisLabel: { color: '#95a6c0' }, splitLine: { lineStyle: { color: '#233249' } } },
  tooltip: { backgroundColor: '#101a2a', borderColor: '#34465f', textStyle: { color: '#eaf0fc' } },
})

export default VChart
