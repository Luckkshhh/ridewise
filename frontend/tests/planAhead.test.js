import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import * as mock from '../src/api/mock.js'
import { recommend, zoneStats, TRIPS_PER_DRIVER } from '../src/logic.js'
import { demoFleet, compare, targetHour, unmet, seeded, AHEAD, DEMO_SEED } from '../src/plan.js'

// Two zones about 10 km apart (22 min at the 22 km/h estimate). A has spare drivers, B is short.
const zones = [{ id: 'A', lat: 12.95, lng: 77.6 }, { id: 'B', lat: 12.95, lng: 77.67 }]
const fleet = Array.from({ length: 12 }, (_, i) => ({ id: `D${i}`, zone: 'A', lat: 12.95, lng: 77.6, status: 'available' }))
const demand = { A: 2, B: 12 }

test('plan ahead: no move is allowed that takes longer than the planning window', () => {
  assert.deepEqual(AHEAD, [15, 30])
  const free = recommend(zones, fleet, demand)
  assert.ok(free.length > 0 && free.every(m => m.travelMin > 15 && m.travelMin <= 30), 'fixture: moves take 20 to 30 min')
  assert.equal(recommend(zones, fleet, demand, { maxTravelMin: 15 }).length, 0, 'a 22 min move does not fit in 15 min')
  const in30 = recommend(zones, fleet, demand, { maxTravelMin: 30 })
  assert.equal(in30.length, free.length, 'a 22 min move fits in 30 min')
  assert.ok(in30.every(m => m.travelMin <= 30))
  assert.deepEqual(recommend(zones, fleet, demand, {}).map(m => m.driverId), free.map(m => m.driverId), 'no option, same plan as before')
})

test('plan ahead on the mock zones: every move fits, and the forecast is the later window', () => {
  assert.equal(targetHour({ hour: 10, ahead: 30 }), 10.5)
  assert.equal(targetHour({ hour: 10 }), 10)
  for (const hour of [10, 18]) for (const scenario of ['normal', 'event']) for (const ahead of AHEAD) {
    const d = mock.demandAt(targetHour({ hour, ahead }), scenario), c = compare({ zones: mock.zones, drivers: demoFleet(mock.zones, d), demand: d, ahead })
    assert.ok(c.moves.every(m => m.travelMin <= ahead), `${hour} ${scenario} ${ahead}`)
  }
})

test('demo fleet: seeded, about enough drivers for total demand, unevenly placed, in memory only', () => {
  const d = mock.demandAt(18, 'event'), a = demoFleet(mock.zones, d), b = demoFleet(mock.zones, d)
  assert.deepEqual(a, b, 'same seed, same fleet')
  assert.notDeepEqual(a, demoFleet(mock.zones, d, DEMO_SEED + 1), 'a different seed gives a different fleet')
  const need = mock.zones.reduce((s, z) => s + Math.ceil(d[z.id] / TRIPS_PER_DRIVER), 0)
  assert.equal(a.length, need)
  assert.equal(new Set(a.map(x => x.id)).size, a.length)
  assert.ok(a.every(x => x.status === 'available' && x.demo && mock.zones.some(z => z.id === x.zone)))
  const per = mock.zones.map(z => a.filter(x => x.zone === z.id).length)
  assert.ok(Math.max(...per) >= 2 * Math.min(...per), 'placement is uneven: ' + per)
  const r1 = seeded(7), r2 = seeded(7); assert.deepEqual([r1(), r1(), r1()], [r2(), r2(), r2()])
})

test('demo fleet never touches the network or a database', () => {
  const real = globalThis.fetch; globalThis.fetch = () => { throw new Error('network used') }
  try { const d = mock.demandAt(10, 'event'); compare({ zones: mock.zones, drivers: demoFleet(mock.zones, d), demand: d }) } finally { globalThis.fetch = real }
  const src = readFileSync(new URL('../src/plan.js', import.meta.url), 'utf8').split('\n').filter(l => !l.trim().startsWith('//')).join('\n')
  assert.ok(!/fetch|supabase|localStorage|sessionStorage|XMLHttpRequest/i.test(src))
})

test('same fleet with and without repositioning: unmet demand never rises and no source zone is pushed short', () => {
  const rows = []
  for (const hour of [10, 18]) for (const scenario of ['normal', 'event']) {
    const d = mock.demandAt(hour, scenario), c = compare({ zones: mock.zones, drivers: demoFleet(mock.zones, d), demand: d })
    assert.equal(c.unmetBefore, unmet(zoneStats(mock.zones, demoFleet(mock.zones, d), d)))
    assert.ok(c.unmetAfter <= c.unmetBefore)
    c.before.forEach((z, i) => { if (z.gap >= 0) assert.ok(c.after[i].gap >= 0, 'a source zone stays at or above its need') })
    assert.equal(c.after.reduce((s, z) => s + z.available, 0), c.fleet, 'the same drivers, only moved')
    rows.push(`${String(hour).padStart(2, '0')}:00 ${scenario}: fleet ${c.fleet}, unmet ${c.unmetBefore} without, ${c.unmetAfter} with (${c.moves.length} moves)`)
  }
  console.log(rows.join('\n'))
})
