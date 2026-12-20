import { existsSync, readFileSync, readdirSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const dist = resolve(root, 'dist')
function assert(condition, message) {
  if (!condition) throw new Error(`Build verification failed: ${message}`)
}

const html = readFileSync(resolve(dist, 'index.html'), 'utf8')
assert(html.includes('type="module"'), 'application entry is missing')
assert(existsSync(resolve(dist, 'favicon.svg')), 'desktop favicon is missing')
assert(!html.includes('rel="manifest"') && !html.includes('apple-touch-icon'), 'retired install metadata must not ship')
const bundles = readdirSync(resolve(dist, 'assets')).filter((name) => name.endsWith('.js'))
assert(bundles.length > 0, 'application JavaScript is missing')
const javascript = bundles.map((name) => readFileSync(resolve(dist, 'assets', name), 'utf8')).join('\n')
assert(existsSync(resolve(dist, 'avatars/cartoon/bear.png')), 'lesson presenter is missing')
assert(!javascript.includes('/avatars/ticket') && !javascript.includes('/avatars/ws'), 'retired paid avatar connection must not ship')
for (const credential of ['Student123!', 'Admin123!']) {
  assert(!javascript.includes(credential), 'demo credentials must not ship in production bundles')
}
console.log('Build verification passed: desktop assets and credential hygiene are valid.')
