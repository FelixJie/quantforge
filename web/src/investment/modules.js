// One catalog for navigation, search, workflow links and route titles.
export const groups = [
  { id: 'trade', title: '交易与持仓', note: '发现机会 → 研究依据 → 跟踪持仓' },
  { id: 'market', title: '市场与机会', note: '行情、板块、资金与主题机会' },
  { id: 'research', title: '研究与资讯', note: '信息采集 → 交叉验证 → 研究结论' },
  { id: 'quant', title: '策略与验证', note: '选股 → 回测 → 验证 → 量化决策' },
  { id: 'system', title: '设置与管理', note: '策略参数、使用统计与系统管理' },
]

export const modules = [
  ['terminal', 'trade', '/', '交易指挥台', '盘中信号、买区与风险判断', ['ai-picks', 'watchlist', 'quant']],
  ['hold', 'trade', '/?page=hold', '我的持仓', '录入已持有股票，跟踪逻辑、止盈与失效条件', ['watchlist', 'compare', 'history']],
  ['trade-reports', 'trade', '/?page=reports', '交易日报', '查看交易台信号与每日跟踪报告', ['daily-report', 'history']],
  ['history', 'trade', '/?page=history', '历史复盘', '回看信号快照和当时的研究依据', ['verify', 'backtest']],
  ['watchlist', 'trade', '/watchlist', '自选股', '管理自选名单、行情与关注信号', ['ai-picks', 'compare', 'terminal']],
  ['a-share', 'market', '/a-share', '市场综合看板', '指数、量能、情绪与市场机会汇总', ['market', 'market-overview', 'lianban']],
  ['market-overview', 'market', '/market-overview', '大盘仪表盘', '观察市场情绪、整体市场状态和量价风险', ['market', 'sentiment', 'terminal']],
  ['market', 'market', '/market-hub', '市场总览', '行情、资金流向与行业板块', ['leaders', 'crowding', 'watchlist']],
  ['leaders', 'market', '/sector-leaders', '板块龙头', '从行业强弱定位领涨个股', ['crowding', 'compare', 'watchlist']],
  ['crowding', 'market', '/sector-crowding', '板块拥挤度', '观察板块热度与交易拥挤风险', ['leaders', 'overheat']],
  ['oversold', 'market', '/oversold', '超跌反弹', '筛选超跌机会，结合趋势确认', ['trend', 'compare', 'terminal']],
  ['overheat', 'market', '/overheat', '超涨下跌', '识别过热与回撤风险', ['crowding', 'hold']],
  ['sentiment', 'market', '/sentiment-monitor', '舆情监测', '跟踪市场舆情和情绪变化', ['news', 'lianban']],
  ['lianban', 'market', '/lianban', '连板聚焦', '涨停、连板与短线情绪周期', ['sentiment', 'market-overview']],
  ['surge', 'market', '/price-surge', '涨价逻辑', '追踪商品涨价及产业受益链', ['materials', 'industry']],
  ['materials', 'market', '/ai-materials', 'AI 物料价格', '观察算力产业链上游物料价格', ['surge', 'us-map', 'industry']],
  ['trend', 'market', '/trend', '趋势预测', '研究趋势与量价变化', ['verify', 'compare', 'terminal']],
  ['us-map', 'market', '/us-map', '海外产业链映射', '从海外变化寻找 A 股产业映射', ['industry', 'materials', 'terminal']],
  ['national', 'market', '/national-team', '国家队动向', '跟踪长期资金与机构持仓变化', ['quarterly', 'watchlist']],
  ['ai-picks', 'research', '/ai-picks', 'AI 推荐', '汇总推荐依据、策略与补仓信号', ['verify', 'compare', 'terminal']],
  ['quarterly', 'research', '/quarterly', '季报分析', '研究财务表现、持仓与基本面', ['reports', 'national', 'compare']],
  ['industry', 'research', '/industry-research', '产业链分析', '汇总研报并生成产业链研究看板', ['reports', 'us-map', 'compare']],
  ['news', 'research', '/cls', '财联社电报', '跟踪重点新闻、实时资讯与市场事件', ['sentiment', 'ai-picks']],
  ['reports', 'research', '/reports', '研报', '检索、上传与分析研究报告', ['industry', 'quarterly']],
  ['summary', 'research', '/daily-summary', '每日汇总', '汇总当日信息与研究线索', ['daily-report', 'trade-reports']],
  ['blog', 'research', '/blog', '机构荐股', '按机构与来源查看推荐内容', ['verify', 'compare']],
  ['feishu', 'research', '/feishu', '飞书群', '查看群消息与研究线索', ['blog', 'ai-picks']],
  ['daily-report', 'research', '/report', '每日报告', '每日晨报与收盘复盘', ['trade-reports', 'history']],
  ['chat', 'research', '/chat', 'AI 对话', '围绕行情与研究材料进行分析', ['reports', 'industry']],
  ['screener', 'quant', '/screener', '策略选股', '配置筛选条件与选股策略', ['backtest', 'verify', 'quant']],
  ['backtest', 'quant', '/backtest', '策略回测', '检验历史表现与策略参数', ['factor', 'verify', 'quant']],
  ['verify', 'quant', '/verify', '推荐验证', '验证推荐与信号的后续表现', ['history', 'backtest']],
  ['compare', 'quant', '/stock-compare', '个股对比', '横向比较股票与研究依据', ['screener', 'watchlist', 'terminal']],
  ['factor', 'quant', '/factor-research', '因子研究', '因子检验、分层分析与回测', ['backtest', 'screener']],
  ['quant', 'quant', '/quant', '量化决策', '策略流水线、风险控制与模拟账本', ['backtest', 'verify', 'terminal']],
  ['strategy-settings', 'system', '/?page=admin', '交易台策略设置', '管理交易台扫描与策略参数', ['quant', 'admin'], true],
  ['llm', 'system', '/llm-stats', '模型使用统计', '查看模型调用与用量', ['chat']],
  ['admin', 'system', '/admin', '管理后台', '用户、权限、采集与系统配置', ['strategy-settings', 'llm'], true],
].map(([id, group, to, title, description, next, admin = false]) => ({ id, group, to, title, description, next, admin }))

export function availableModules(isAdmin) {
  return modules.filter(m => !m.admin || isAdmin)
}

export function currentModule(route) {
  if (route.path === '/') {
    return modules.find(m => m.to === (route.query.page ? '/?page=' + route.query.page : '/')) || modules[0]
  }
  const aliases = { '/morning': '/report', '/review': '/report', '/verify-detail': '/verify' }
  return modules.find(m => m.to === (aliases[route.path] || route.path))
}

// Resolve the desk and navigation shortcuts against the same workspace catalog.
function shortcut(id, short, label, query = '') {
  const item = modules.find(m => m.id === id && !m.admin)
  return { path: item.to, to: item.to + query, label: label || item.title, short }
}

export const researchRoutes = {
  screen: shortcut('screener', '选股'),
  quant: shortcut('quant', '量化'),
  mood: shortcut('market-overview', '情绪', '市场情绪'),
  news: shortcut('news', '新闻', '重点新闻', '?category=red'),
}
