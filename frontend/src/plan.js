// Plan-ahead and demo-scenario helpers. Pure functions: no network, no storage, nothing is sent to the backend or Supabase.
import { zoneStats, recommend, TRIPS_PER_DRIVER } from './logic.js'

export const AHEAD = [15, 30]            // minutes you can plan ahead; 30 is the default when the option is switched on
export const DEMO_SEED = 42              // fixed once and never changed to improve the result

// The demand window the plan serves starts `ahead` minutes after the planning time.
export const targetHour = sim => sim.hour + (sim.ahead || 0) / 60

// Unmet demand in a window = requests the free drivers cannot serve (one request per driver per window), summed over zones.
export const unmet = stats => stats.reduce((s, z) => s + Math.max(0, -z.gap), 0)

// Small seeded generator (mulberry32), so the same seed always gives the same fleet.
export function seeded(seed) {
  let a = seed >>> 0
  return () => { a = (a + 0x6D2B79F5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296 }
}

// A simulated fleet: as many available drivers as the zones need in total, placed unevenly (squared random weights per zone).
export function demoFleet(zones, demand, seed = DEMO_SEED) {
  const n = zones.reduce((s, z) => s + Math.ceil((demand[z.id] ?? 0) / TRIPS_PER_DRIVER), 0), r = seeded(seed)
  const w = zones.map(() => 0.05 + r() ** 2), total = w.reduce((s, x) => s + x, 0)
  return Array.from({ length: n }, (_, i) => {
    let u = r() * total, k = 0
    while (k < zones.length - 1 && u >= w[k]) u -= w[k++]
    const z = zones[k], ang = r() * 2 * Math.PI, rad = 0.022 * Math.sqrt(r())
    return { id: `DEMO-${String(i + 1).padStart(3, '0')}`, zone: z.id, lat: z.lat + Math.sin(ang) * rad, lng: z.lng + Math.cos(ang) * rad, status: 'available', demo: true }
  })
}

// The same fleet with and without the recommended moves, for one planning time.
export function compare({ zones, drivers, demand, ahead = 0 }) {
  const moves = recommend(zones, drivers, demand, ahead ? { maxTravelMin: ahead } : {})
  const to = Object.fromEntries(moves.map(m => [m.driverId, m.to])), at = Object.fromEntries(zones.map(z => [z.id, z]))
  const moved = drivers.map(d => to[d.id] ? { ...d, zone: to[d.id], lat: at[to[d.id]].lat, lng: at[to[d.id]].lng } : d)
  const before = zoneStats(zones, drivers, demand), after = zoneStats(zones, moved, demand)
  return { moves, before, after, fleet: drivers.length, unmetBefore: unmet(before), unmetAfter: unmet(after) }
}
