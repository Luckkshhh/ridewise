// Simulated data. Times are decimal hours (19.5 = 7:30 PM).
export const zones = [
  { id: 'central', name: 'Central (MG Road)', lat: 12.9756, lng: 77.605, base: 80, fleet: 22 },
  { id: 'north', name: 'North (Hebbal)', lat: 13.0358, lng: 77.597, base: 55, fleet: 24 },
  { id: 'east', name: 'East (Whitefield)', lat: 12.9698, lng: 77.75, base: 75, fleet: 26 },
  { id: 'southeast', name: 'Electronic City', lat: 12.8452, lng: 77.6602, base: 40, fleet: 34 },
  { id: 'south', name: 'South (Jayanagar)', lat: 12.925, lng: 77.5838, base: 55, fleet: 36 },
  { id: 'west', name: 'West (Rajajinagar)', lat: 12.9915, lng: 77.5454, base: 45, fleet: 28 },
]
export const events = [
  { id: 'e1', name: 'T20 cricket match', venue: 'M. Chinnaswamy Stadium', zone: 'central', lat: 12.9788, lng: 77.5996, start: 19.5, end: 23, attendance: 35000 },
  { id: 'e2', name: 'Live music concert', venue: 'Manpho Convention Centre', zone: 'north', lat: 13.0456, lng: 77.62, start: 18, end: 22, attendance: 8000 },
  { id: 'e3', name: 'Industrial exhibition', venue: 'BIEC', zone: 'west', lat: 13.0627, lng: 77.4753, start: 10, end: 18, attendance: 12000 },
  { id: 'e4', name: 'Tech expo', venue: 'KTPO', zone: 'east', lat: 12.9846, lng: 77.728, start: 9, end: 17, attendance: 6000 },
]
export const drivers = zones.flatMap((z, i) =>
  Array.from({ length: z.fleet }, (_, n) => ({
    id: `KA-D${i + 1}${String(n + 1).padStart(2, '0')}`,
    zone: z.id,
    lat: z.lat + Math.sin(n * 2.4) * 0.022 * Math.sqrt((n + 1) / z.fleet),
    lng: z.lng + Math.cos(n * 2.4) * 0.022 * Math.sqrt((n + 1) / z.fleet),
    status: n % 9 === 4 ? 'offline' : n % 5 === 2 ? 'on trip' : 'available',
  })))

const bump = (h, mid, width) => Math.exp(-(((h - mid) / width) ** 2))
export function demandAt(hour, scenario) {
  const curve = 0.25 + 0.65 * bump(hour, 9, 1.8) + 0.75 * bump(hour, 18.5, 2.5) + 0.2 * bump(hour, 13, 2)
  return Object.fromEntries(zones.map(z => {
    let d = z.base * curve
    if (scenario === 'event') events.filter(e => e.zone === z.id).forEach(e => {
      // arrivals before the start, a sharper surge after the end
      const f = hour >= e.start - 2 && hour < e.start ? 0.5 : hour >= e.start && hour < e.end ? 0.15
        : hour >= e.end && hour < e.end + 1.5 ? 1 : 0
      d += e.attendance * 0.004 * f
    })
    return [z.id, Math.round(d)]
  }))
}
// PLACEHOLDER: a synthetic test, not a trained model. Real metrics come from /model-performance.
export function modelPerformance() {
  const points = [], err = []
  for (let h = 0; h < 24; h++) {
    const p = demandAt(h, 'event'); let a = 0, q = 0
    zones.forEach((z, i) => { const act = Math.round(p[z.id] * (1 + 0.1 * Math.sin(7 * h + i))); err.push(act - p[z.id]); a += act; q += p[z.id] })
    points.push({ hour: h, actual: a, predicted: q })
  }
  return { synthetic: true, model: 'Placeholder (no trained model connected)', n: err.length, points,
    mae: err.reduce((s, e) => s + Math.abs(e), 0) / err.length, rmse: Math.sqrt(err.reduce((s, e) => s + e * e, 0) / err.length) }
}
