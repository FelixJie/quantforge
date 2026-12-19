// Each strategy votes at most once per code, even if the feed has duplicate rows.
export function aggregatePicks(results, strategies = []) {
  const meta = new Map(strategies.map(s => [s.key, s]))
  const stocks = new Map()
  for (const [key, result] of Object.entries(results)) {
    if (result.error) continue
    const strategy = meta.get(key) || result.strategy
    const seen = new Set()
    for (const stock of result.stocks || []) {
      if (!stock.code || seen.has(stock.code)) continue
      seen.add(stock.code)
      if (!stocks.has(stock.code)) stocks.set(stock.code, { ...stock, strategies: [] })
      stocks.get(stock.code).strategies.push({
        key, id: strategy?.id || key, name: strategy?.display_name || key,
        color: strategy?.category_color || 'var(--accent)',
      })
    }
  }
  return [...stocks.values()].sort((a, b) => b.strategies.length - a.strategies.length)
}

export function commonPicks(screen, quant) {
  if (!screen?.saved_at || !quant?.date || quant.pending ||
      screen.saved_at.slice(0, 10) !== quant.date) return []
  const codes = new Set(quant.candidates.map(c => c.code))
  return aggregatePicks(screen.results).filter(s => codes.has(s.code))
}

export function latestMood(data) {
  const index = (data?.dates?.length || 0) - 1
  if (index < 0) return null
  const date = data.dates[index]
  const phase = data.forecast?.base_date === date ? data.forecast.phase_now : null
  const [up, down, seal] = ['zt', 'dt', 'seal'].map(k => data[k]?.[index])
  if (!phase && up == null && down == null && seal == null) return null
  return {
    date, phase, up, down, seal, top: data.top?.[index], broken: data.zb?.[index],
    consecutive: data.lb?.[index], promotion: data.promo12?.[index],
  }
}

export function backtestLink(stocks, strategy) {
  const symbols = [...new Set(stocks.map(s => s.code).filter(Boolean))].slice(0, 10)
  return { path: '/backtest', query: { symbols: symbols.join(','), strategy } }
}

export const cnDate = (date = new Date()) =>
  date.toLocaleDateString('sv-SE', { timeZone: 'Asia/Shanghai' })
