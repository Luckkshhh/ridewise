export const TRIPS_PER_DRIVER = 2 // per hour
export const FARE = 180        // average rupees per ride (assumption)
export const COST_PER_KM = 5   // fuel and wear per empty km (assumption)
export const SPEED_KMPH = 22   // average city speed (assumption)
export const WINDOW_H = 2      // earning window after the move, in hours
export const MIN_WILLINGNESS = 40 // drivers below this are never asked to move
export const RESERVE = 0.1        // share of a zone's need that stays in reserve
export const MAX_MOVE_KM = 30
export const req30 = z => z.needed ?? Math.ceil(z.demand / TRIPS_PER_DRIVER) // requests in the next 30 min: hourly rate / 2, and one driver serves 1 per 30 min
export const fmt = h => `${String(Math.floor(h)).padStart(2, '0')}:${String(Math.round((h % 1) * 60)).padStart(2, '0')}`
// `needs` (zone id -> drivers needed) comes from the backend in live mode; without it the mock rules apply.
export function zoneStats(zones, drivers, demand, needs) {
  return zones.map(z => {
    const available = drivers.filter(d => d.zone === z.id && d.status === 'available').length
    const d = demand[z.id] ?? 0, needed = needs ? needs[z.id] ?? 0 : Math.ceil(d / TRIPS_PER_DRIVER), gap = available - needed
    return { ...z, demand: d, available, needed, gap, status: needs ? (gap < 0 ? 'shortage' : gap > 0 ? 'surplus' : 'balanced') : gap < -2 ? 'shortage' : gap > 2 ? 'surplus' : 'balanced' }
  })
}
export const km = (a, b) => { // straight line x 1.3 as a road estimate
  const x = (b.lng - a.lng) * 108.5, y = (b.lat - a.lat) * 111
  return Math.hypot(x, y) * 1.3
}
const hash = id => [...id].reduce((a, c) => (a * 31 + c.charCodeAt(0)) % 97, 7) / 97
export const willingnessOf = id => Math.round(30 + hash(id) * 65) // placeholder for a real per-driver score
const perDriver = z => Math.min(TRIPS_PER_DRIVER, z.demand / Math.max(1, z.available))
function offer(d, from, to, k) {
  const travelH = k / SPEED_KMPH
  const expectedRides = +(perDriver(to) * Math.max(0, WINDOW_H - travelH)).toFixed(1)
  const earnings = Math.round(expectedRides * FARE), cost = Math.round(k * COST_PER_KM)
  const stayEarnings = Math.round(perDriver(from) * WINDOW_H * FARE)
  return { lat: d.lat, lng: d.lng, driversNeeded: -to.gap, travelMin: Math.round(travelH * 60), expectedRides, earnings, cost, stayEarnings,
    netGain: earnings - cost - stayEarnings, willingness: willingnessOf(d.id) }
}
export const willingLabel = w => (w >= 65 ? 'High' : w >= 40 ? 'Medium' : 'Low')
// Greedy allocation: biggest shortage first; each driver is scored by distance minus willingness/10 (lower is better).
// A source zone only gives up drivers above its need plus a reserve; a driver is used at most once.
// opts.maxTravelMin (optional): skip drivers whose estimated travel time to the destination is longer. Used when planning ahead.
export function recommend(zones, drivers, demand, opts = {}) {
  const stats = zoneStats(zones, drivers, demand), used = new Set(), out = []
  const byId = Object.fromEntries(stats.map(z => [z.id, z]))
  const reserve = Object.fromEntries(stats.map(z => [z.id, Math.ceil(z.needed * RESERVE)]))
  const spare0 = Object.fromEntries(stats.map(z => [z.id, Math.max(0, z.gap - reserve[z.id])])), spare = { ...spare0 }
  for (const to of stats.filter(z => z.status === 'shortage').sort((a, b) => a.gap - b.gap)) {
    let need = -to.gap
    const pool = drivers.filter(d => d.status === 'available' && spare[d.zone] > 0 && !used.has(d.id) && willingnessOf(d.id) >= MIN_WILLINGNESS && km(d, to) <= MAX_MOVE_KM && (opts.maxTravelMin == null || km(d, to) / SPEED_KMPH * 60 <= opts.maxTravelMin))
      .sort((a, b) => (km(a, to) - willingnessOf(a.id) / 10) - (km(b, to) - willingnessOf(b.id) / 10))
    for (const d of pool) {
      if (!need) break
      if (!spare[d.zone]) continue
      spare[d.zone]--; need--; used.add(d.id)
      const k = +km(d, to).toFixed(1), f = byId[d.zone]
      out.push({ driverId: d.id, from: d.zone, to: to.id, km: k,
        reason: `${to.name} is short by ${-to.gap}. ${k} km away and ${willingnessOf(d.id)}% likely to accept.`, ...offer(d, f, to, k),
        sourceAvailable: f.available, sourceNeeded: f.needed, sourceSpare: spare0[d.zone], sourceReserve: reserve[d.zone], destShort: -to.gap })
    }
  }
  out.forEach(m => { m.sourceAfter = byId[m.from].available - out.filter(x => x.from === m.from).length })
  return out
}
export const level = (demand, available) => {
  const r = demand / (TRIPS_PER_DRIVER * Math.max(1, available))
  return r < 0.7 ? 'low' : r < 1.2 ? 'mod' : 'high'
}
