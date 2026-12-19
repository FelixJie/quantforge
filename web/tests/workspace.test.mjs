import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'

const source = await readFile(new URL('../src/investment/modules.js', import.meta.url), 'utf8')
const { modules, availableModules, currentModule, groups, researchRoutes } = await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'))

test('every active page has a workspace destination, including old deep links', async () => {
  const main = await readFile(new URL('../src/main.js', import.meta.url), 'utf8')
  const routes = [...main.matchAll(/^\s*\{ path: '([^']+)', component:/gm)].map(m => m[1])
  const secondary = new Set(['/auth', '/tools', '/stock/:code'])
  for (const path of routes) {
    if (!secondary.has(path)) assert.ok(currentModule({ path, query: {} }), `Uncatalogued route: ${path}`)
  }
  assert.equal(currentModule({ path: '/morning', query: {} }).id, 'daily-report')
  assert.equal(currentModule({ path: '/review', query: {} }).id, 'daily-report')
  assert.equal(currentModule({ path: '/verify-detail', query: {} }).id, 'verify')
})

test('private workspace modes stay distinct even though they share the root route', () => {
  const ids = ['', 'hold', 'reports', 'history', 'admin'].map(page => currentModule({ path: '/', query: page ? { page } : {} }).id)
  assert.equal(new Set(ids).size, 5)
  assert.equal(currentModule({ path: '/', query: { page: 'unknown' } }).id, 'terminal')
})

test('ordinary accounts cannot discover admin destinations through search or workflow links', () => {
  const publicCatalog = availableModules(false)
  assert.ok(publicCatalog.every(m => m.to !== '/admin' && m.to !== '/?page=admin'))
  assert.ok(availableModules(true).some(m => m.to === '/admin'))
  const visible = new Set(publicCatalog.map(m => m.id))
  for (const m of publicCatalog) {
    const links = m.next.map(id => publicCatalog.find(n => n.id === id)).filter(Boolean)
    assert.ok(links.every(n => visible.has(n.id) && !n.admin))
  }
})

test('workspace destinations and workflow references are unique and resolve', () => {
  assert.equal(new Set(modules.map(m => m.id)).size, modules.length)
  assert.equal(new Set(modules.map(m => m.to)).size, modules.length)
  for (const m of modules) {
    assert.ok(groups.some(g => g.id === m.group), m.id)
    for (const id of m.next) assert.ok(modules.some(n => n.id === id), `${m.id} -> ${id}`)
  }
})

test('research shortcuts open ordinary workspace pages and prioritize red headlines', () => {
  const catalog = availableModules(false)
  assert.deepEqual(Object.keys(researchRoutes), ['screen', 'quant', 'mood', 'news'])
  for (const { path, to } of Object.values(researchRoutes)) {
    assert.equal(to.split('?')[0], path)
    assert.ok(catalog.some(item => item.to === path))
  }
  assert.equal(researchRoutes.news.to, '/cls?category=red')
})
