// Pure profit maths: no React, no browser APIs, so it can be unit tested.
import { km, SPEED_KMPH, TRIPS_PER_DRIVER } from './logic.js'
export const TRIP_KM = 7        // average paid trip length (assumption)
export const WINDOW_H = 2       // look-ahead window in hours
export const VEHICLES = {
  'Petrol hatchback': { eff: 18, price: 102, unit: 'km/l' },
  'Petrol sedan': { eff: 13, price: 102, unit: 'km/l' },
  'CNG auto': { eff: 28, price: 76, unit: 'km/kg' },
  'Electric hatchback': { eff: 7, price: 12, unit: 'km/kWh' },
}
export const costPerKm = p => p.fuelPrice / p.efficiency
export function defaultProfile(id) {
  const seed = [...id].reduce((a, c) => a + c.charCodeAt(0), 0), vehicle = Object.keys(VEHICLES)[seed % 4], v = VEHICLES[vehicle]
  return { seed, vehicle, efficiency: v.eff, fuelPrice: v.price, avgFare: 150 + (seed % 7) * 12, commission: 20,
    target: 2200, shiftStart: 8, shiftEnd: 22, maxMoveKm: 15, minGain: 60 }
}
export function demandIn(trend, id, h, fallback = 0) {
  if (!trend?.length) return fallback
  const hi = trend.findIndex(p => p.hour >= h)
  if (hi <= 0) return trend[hi === 0 ? 0 : trend.length - 1].demand[id] ?? fallback
  const a = trend[hi - 1], b = trend[hi], f = (h - a.hour) / (b.hour - a.hour)
  return a.demand[id] + (b.demand[id] - a.demand[id]) * f
}
const windowDemand = (trend, id, hour, H, fb) => {
  const n = Math.max(1, Math.round(H / 0.25)); let s = 0
  for (let i = 0; i < n; i++) s += demandIn(trend, id, hour + i * 0.25, fb)
  return s / n
}
export function evaluate({ driver, profile: p, stats, trend, hour, exclude = [] }) {
  const H = Math.min(WINDOW_H, p.shiftEnd - hour)
  if (H <= 0) return { shiftOver: true, H: 0, options: [], top3: [], skipped: [], verdict: null }
  const cpk = costPerKm(p)
  const options = stats.map(z => {
    const stay = z.id === driver.zone, dist = stay ? 0 : +km(driver, z).toFixed(1)
    const travelH = dist / SPEED_KMPH, prod = Math.max(0, H - travelH)
    const rate = Math.min(TRIPS_PER_DRIVER, windowDemand(trend, z.id, hour, H, z.demand) / Math.max(1, z.available + (stay ? 0 : 1)))
    const rides = rate * prod, gross = rides * p.avgFare, commission = gross * p.commission / 100
    const repoFuel = dist * cpk, rideFuel = rides * TRIP_KM * cpk
    return { id: z.id, name: z.name, lat: z.lat, lng: z.lng, stay, km: dist, travelMin: Math.round(travelH * 60),
      rides: +rides.toFixed(1), gross, commission, repoFuel, rideFuel, fuel: repoFuel + rideFuel,
      net: gross - commission - repoFuel - rideFuel, crowded: !stay && z.gap >= 0, tooFar: dist > p.maxMoveKm, noTime: !stay && prod < 0.5 }
  })
  const stay = options.find(o => o.stay)
  options.forEach(o => { o.gain = o.net - stay.net; o.eligible = !o.stay && !o.crowded && !o.tooFar && !o.noTime && !exclude.includes(o.id) && o.gain > 0 })
  const top3 = options.filter(o => o.eligible).sort((a, b) => b.net - a.net).slice(0, 3)
  const skipped = options.filter(o => !o.stay && (o.crowded || o.tooFar || o.noTime))
    .map(o => ({ name: o.name, reason: o.crowded ? 'already crowded' : o.tooFar ? 'beyond your max distance' : 'not enough shift time' }))
  const best = top3[0]
  return { H, options, stay, top3, skipped, verdict: best && best.gain >= p.minGain ? { action: 'move', option: best, gain: best.gain } : { action: 'stay', option: stay, gain: 0 } }
}
export const bestWithin = (options, maxKm) =>
  options.filter(o => o.stay || (o.km <= maxKm && !o.crowded && !o.noTime)).sort((a, b) => b.net - a.net)[0]

// Simulated earnings history, driven by the profile so each driver differs.
const sheet = (p, rides, worked) => {
  const gross = rides * p.avgFare, commission = gross * p.commission / 100, fuel = rides * (TRIP_KM + 2.5) * costPerKm(p)
  const net = gross - commission - fuel
  return { rides, worked, gross, commission, fuel, net, perHour: worked ? net / worked : 0 }
}
export const today = (p, hour) => {
  const worked = Math.max(0, Math.min(hour, p.shiftEnd) - p.shiftStart)
  return sheet(p, Math.round(worked * (1.3 + (p.seed % 5) / 10)), worked)
}
export const week = p => Array.from({ length: 6 }, (_, i) => ({
  day: new Date(Date.now() - (6 - i) * 864e5).toLocaleDateString('en-IN', { weekday: 'short' }),
  ...sheet(p, 15 + ((p.seed + i * 7) % 9), 8 + ((p.seed + i) % 3)) }))
export const SEED_LOG = [
  { when: 'Yesterday 18:10', action: 'Move to East (Whitefield)', predicted: 240, outcome: 'Earned ₹210 more than staying' },
  { when: 'Yesterday 13:05', action: 'Move to Central (MG Road)', predicted: 120, outcome: 'Earned ₹40 more than staying' },
  { when: '2 days ago 19:30', action: 'Rejected move to North (Hebbal)', predicted: 90, outcome: 'Stayed and earned ₹30 less than predicted' },
]
