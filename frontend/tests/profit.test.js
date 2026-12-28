import test from 'node:test'
import assert from 'node:assert/strict'
import { evaluate, defaultProfile, demandIn, bestWithin, VEHICLES, costPerKm } from '../src/profit.js'
const Z = (id, lat, lng, demand, available, needed) => ({ id, name: id, lat, lng, demand, available, needed, gap: available - needed })
const trendOf = stats => [0, 12, 24].map(hour => ({ hour, demand: Object.fromEntries(stats.map(z => [z.id, z.demand])) }))
const prof = (o = {}) => ({ ...defaultProfile('X'), vehicle: 'Petrol hatchback', efficiency: 18, fuelPrice: 102, avgFare: 200, commission: 20, shiftEnd: 22, ...o })
const run = (stats, driver, p, hour = 18) => evaluate({ driver, profile: p, stats, trend: trendOf(stats), hour })

test('stay: gross, commission, fuel and net add up', () => {
  const s = [Z('A', 12.97, 77.6, 40, 10, 20)]
  const o = run(s, { id: 'd', zone: 'A', lat: 12.97, lng: 77.6 }, prof()).stay
  assert.equal(o.rides, 4); assert.equal(o.gross, 800); assert.equal(o.commission, 160)
  assert.ok(Math.abs(o.net - (800 - 160 - 4 * 7 * 102 / 18)) < 1e-6)
})
test('electric vehicle pays less to reposition than petrol sedan', () => {
  const s = [Z('A', 12.97, 77.6, 10, 12, 5), Z('B', 12.97, 77.66, 90, 5, 45)], d = { id: 'd', zone: 'A', lat: 12.97, lng: 77.6 }
  const ev = prof({ efficiency: VEHICLES['Electric hatchback'].eff, fuelPrice: 12 }), sedan = prof({ efficiency: 13 })
  assert.ok(run(s, d, ev).options[1].repoFuel < run(s, d, sedan).options[1].repoFuel)
  assert.ok(costPerKm(ev) < costPerKm(sedan))
})
test('crowded zones are never recommended', () => {
  const s = [Z('A', 12.97, 77.6, 10, 12, 5), Z('B', 12.97, 77.66, 90, 50, 45)]
  const r = run(s, { id: 'd', zone: 'A', lat: 12.97, lng: 77.6 }, prof())
  assert.equal(r.top3.length, 0); assert.equal(r.verdict.action, 'stay'); assert.equal(r.skipped[0].reason, 'already crowded')
})
test('different drivers get different recommendations', () => {
  const s = [Z('A', 12.97, 77.6, 10, 12, 5), Z('B', 12.97, 77.66, 90, 5, 45), Z('C', 12.9, 77.6, 60, 5, 30), Z('D', 12.9, 77.54, 5, 10, 3)]
  const a = run(s, { id: 'a', zone: 'A', lat: 12.97, lng: 77.6 }, prof()), d = run(s, { id: 'd', zone: 'D', lat: 12.9, lng: 77.54 }, prof())
  assert.equal(a.top3[0].id, 'B'); assert.equal(d.top3[0].id, 'C')  // B is beyond D's 15 km limit
  assert.ok(d.skipped.some(x => x.reason === 'beyond your max distance'))
})
test('no move when too little shift time is left', () => {
  const s = [Z('A', 12.97, 77.6, 10, 12, 5), Z('B', 12.97, 77.66, 90, 5, 45)]
  const r = run(s, { id: 'd', zone: 'A', lat: 12.97, lng: 77.6 }, prof({ shiftEnd: 18.3 }))
  assert.equal(r.verdict.action, 'stay'); assert.equal(run(s, { id: 'd', zone: 'A', lat: 12.97, lng: 77.6 }, prof(), 22.5).shiftOver, true)
})
test('demand interpolation and what-if limit', () => {
  const t = [{ hour: 0, demand: { A: 10 } }, { hour: 1, demand: { A: 30 } }]
  assert.equal(demandIn(t, 'A', 0.5), 20); assert.equal(demandIn(t, 'A', 5), 30)
  const s = [Z('A', 12.97, 77.6, 10, 12, 5), Z('B', 12.97, 77.66, 90, 5, 45)]
  const r = run(s, { id: 'd', zone: 'A', lat: 12.97, lng: 77.6 }, prof())
  assert.equal(bestWithin(r.options, 3).id, 'A'); assert.equal(bestWithin(r.options, 20).id, 'B')
})
