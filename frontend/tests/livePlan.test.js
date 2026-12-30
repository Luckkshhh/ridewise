import test from 'node:test'
import assert from 'node:assert/strict'
import { zoneStats, req30 } from '../src/logic.js'

const zones = [{ id: 'Z16', name: 'Chinnaswamy Stadium' }, { id: 'Z17', name: 'Manyata Tech Park' }, { id: 'Z01', name: 'MG Road' }]
const drivers = [
  ...Array.from({ length: 2 }, (_, i) => ({ id: `a${i}`, zone: 'Z16', status: 'available' })),
  ...Array.from({ length: 5 }, (_, i) => ({ id: `b${i}`, zone: 'Z01', status: 'available' })),
]

test('live mode takes the number of drivers needed from the backend and uses strict gap rules', () => {
  const stats = Object.fromEntries(zoneStats(zones, drivers, { Z16: 99, Z17: 99, Z01: 99 }, { Z16: 7, Z17: 3, Z01: 5 }).map(z => [z.id, z]))
  assert.equal(stats.Z16.needed, 7)
  assert.equal(stats.Z16.gap, -5)
  assert.equal(stats.Z16.status, 'shortage')
  assert.equal(stats.Z17.gap, -3)
  assert.equal(stats.Z01.gap, 0)
  assert.equal(stats.Z01.status, 'balanced')
  assert.equal(req30(stats.Z16), 7, 'the display reads the backend need, not demand / 2')
})

test('a gap of -1 is a shortage in live mode but balanced under the mock rules', () => {
  assert.equal(zoneStats(zones, drivers, {}, { Z16: 3 }).find(z => z.id === 'Z16').status, 'shortage')
  assert.equal(zoneStats(zones, drivers, { Z16: 6 }).find(z => z.id === 'Z16').status, 'balanced')
})
