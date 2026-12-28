import test from 'node:test'
import assert from 'node:assert/strict'
import * as mock from '../src/api/mock.js'
import { recommend, zoneStats, willingnessOf, MIN_WILLINGNESS } from '../src/logic.js'
const cases = [[8, 'normal'], [9, 'event'], [18, 'event'], [20.5, 'event'], [22, 'event'], [23, 'event'], [3, 'normal']]
test('allocation rules hold for every scenario', () => {
  for (const [h, s] of cases) {
    const demand = mock.demandAt(h, s), moves = recommend(mock.zones, mock.drivers, demand), st = Object.fromEntries(zoneStats(mock.zones, mock.drivers, demand).map(z => [z.id, z]))
    assert.equal(new Set(moves.map(m => m.driverId)).size, moves.length, 'no driver used twice')
    for (const m of moves) { assert.ok(m.willingness >= MIN_WILLINGNESS && willingnessOf(m.driverId) === m.willingness); assert.equal(st[m.to].status, 'shortage'); assert.notEqual(m.from, m.to) }
    for (const z of Object.values(st)) {
      assert.ok(moves.filter(m => m.to === z.id).length <= Math.max(0, -z.gap), 'never more than the shortage')
      const out = moves.filter(m => m.from === z.id).length
      if (out) assert.ok(z.available - out >= z.needed, 'source keeps at least its need')
    }
  }
})
