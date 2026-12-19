export function querySymbols(query) {
  const input = query.symbols ?? query.symbol
  if (input == null) return ['000001']
  return [...new Set([input].flat().flatMap(s => String(s).split(','))
    .map(s => s.trim()).filter(s => /^\d{6}$/.test(s)))]
}

export function backtestRequest(form, strategy, symbol) {
  return {
    strategy: strategy.module_path, symbols: [symbol],
    start: form.start, end: form.end, initial_capital: form.capital,
    enable_risk: form.enable_risk,
    params: { ...strategy.execution_params, symbol },
  }
}

function delay(signal) {
  return new Promise((resolve, reject) => {
    const abort = () => { clearTimeout(timer); reject(signal.reason) }
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', abort)
      resolve()
    }, 1000)
    signal.addEventListener('abort', abort, { once: true })
  })
}

// Single-symbol strategies must receive a fresh account and history for each code.
export async function runOne(api, request, signal, progress, wait = delay) {
  const config = { signal, timeout: 60000 }
  for (let attempt = 0; attempt < 2; attempt++) {
    signal.throwIfAborted()
    progress({ status: 'running' })
    const { data } = await api.post('/api/backtest/run', request, config)
    if (!data.job_id) throw new Error('未收到回测任务编号')
    let job = data
    while (['queued', 'running'].includes(job.status)) {
      signal.throwIfAborted()
      await wait(signal)
      job = (await api.get('/api/backtest/' + data.job_id, config)).data
    }
    if (job.status === 'done') return job
    if (job.status !== 'error') throw new Error('回测结果格式错误')
    if (attempt || !job.error?.includes('No bar data')) return job
    progress({ status: 'downloading' })
    await api.post('/api/market/download', {
      symbol: request.symbols[0], start: request.start, end: request.end,
    }, config)
  }
}
