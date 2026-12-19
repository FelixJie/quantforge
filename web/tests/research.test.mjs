import test from 'node:test'
import assert from 'node:assert/strict'
import { aggregatePicks, backtestLink, cnDate, commonPicks, latestMood } from '../src/utils/research.js'
import { backtestRequest, querySymbols, runOne } from '../src/utils/backtest.js'

const a = { code: '000001' }, b = { code: '600000' }
const screen = {
  saved_at: '2025-01-06T09:45:00+08:00',
  results: {
    trend: { stocks: [a, a, b] }, value: { stocks: [b] }, failed: { error: 'no data', stocks: [a] },
  },
}

test('deduplicate within strategies and only intersect same-day lists', () => {
  const ranked = aggregatePicks(screen.results)
  assert.deepEqual(ranked.map(r => [r.code, r.strategies.length]), [[b.code, 2], [a.code, 1]])
  const quant = { date: '2025-01-06', candidates: [a] }
  assert.deepEqual(commonPicks(screen, quant), [ranked[1]])
  assert.deepEqual(commonPicks(screen, { ...quant, date: '2025-01-05' }), [])
  assert.deepEqual(commonPicks(screen, { ...quant, pending: true }), [])
})

test('use Shanghai date, keep zeroes and omit mismatched sentiment phase', () => {
  assert.equal(cnDate(new Date('2025-01-05T18:00:00Z')), '2025-01-06')
  const data = { dates: ['2025-01-06'], zt: [0], dt: [0], seal: [0],
    forecast: { base_date: '2025-01-03', phase_now: '高潮' } }
  const mood = latestMood(data)
  assert.equal(mood.phase, null)
  assert.equal(mood.seal, 0)
  assert.equal(mood.up, 0)
  assert.equal(latestMood({ dates: [] }), null)
  assert.equal(latestMood({ dates: ['2025-01-06'] }), null)
})

test('carry ranked codes and YAML parameters into individual runs', () => {
  const { query } = backtestLink([b, a, a], 'yaml_trend')
  assert.equal(query.strategy, 'yaml_trend')
  assert.deepEqual(querySymbols(query), ['600000', '000001'])
  assert.deepEqual(querySymbols({ symbol: ['000001', 'bad', '600000'] }), ['000001', '600000'])
  const strategy = { module_path: 'DualMA', execution_params: { fast_period: 7 } }
  for (const code of querySymbols(query)) {
    const request = backtestRequest({ capital: 120000 }, strategy, code)
    assert.deepEqual(request.symbols, [code])
    assert.equal(request.initial_capital, 120000)
    assert.deepEqual(request.params, { fast_period: 7, symbol: code })
  }
})

test('download missing bars for the requested symbol at most once', async () => {
  const calls = []
  const api = {
    post: async (url, body) => {
      calls.push([url, body.symbol ?? body.symbols[0]])
      return { data: { job_id: 'test', status: 'queued' } }
    },
    get: async () => ({ data: { status: 'error', error: 'No bar data available' } }),
  }
  const result = await runOne(api, { symbols: [b.code] }, new AbortController().signal, () => {}, async () => {})
  assert.equal(result.status, 'error')
  assert.deepEqual(calls, [
    ['/api/backtest/run', b.code], ['/api/market/download', b.code], ['/api/backtest/run', b.code],
  ])
})
