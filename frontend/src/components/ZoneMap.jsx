import { useRef } from 'react'
import { MapContainer, TileLayer, Polygon, Polyline, CircleMarker, Tooltip, useMap } from 'react-leaflet'
import { req30, fmt } from '../logic'
export const STATUS = { shortage: '#D95C5C', surplus: '#2E9E6B', balanced: '#E3A33B' }
export const ROUTE = '#2F6BDB'
export const ST = { pending: ['Recommended', 'medium'], accepted: ['Accepted', 'high'], completed: ['Completed', 'done'], declined: ['Declined', 'low'] }
// Approximate zone boundaries (hexagons, about 2.8 km radius). A backend can send its own `polygon` per zone.
export const zonePolygon = z => z.polygon ?? Array.from({ length: 6 }, (_, i) => { const a = Math.PI / 3 * i + Math.PI / 6; return [z.lat + 0.025 * Math.sin(a), z.lng + 0.026 * Math.cos(a)] })
const Grab = ({ onMap }) => { onMap(useMap()); return null }
export const short = n => n.split(' (')[0]
export const win = sim => `${fmt(sim.hour)} to ${fmt(sim.hour + (sim.windowH ?? 0.5))}`

export default function ZoneMap({ stats, moves, selZone, onZone, selMove, onMove, height = 460 }) {
  const mapRef = useRef(null), byId = Object.fromEntries(stats.map(z => [z.id, z]))
  const bounds = stats.flatMap(zonePolygon), sm = moves.find(m => m.driverId === selMove)
  const flows = Object.values(moves.reduce((a, m) => { const k = m.from + '>' + m.to; a[k] = a[k] || { from: m.from, to: m.to, n: 0, km: 0 }; a[k].n++; a[k].km += m.km; return a }, {}))
  const active = z => z.id === selZone || (sm && (sm.from === z.id || sm.to === z.id))
  return <section className="panel">
    <div className="toolbar"><div className="legend">
      {Object.entries(STATUS).map(([k, c]) => <span key={k}><i style={{ background: c }} />{k}</span>)}
      <span><i style={{ background: ROUTE }} />recommended route (thicker means more drivers)</span></div>
      <button onClick={() => mapRef.current?.fitBounds(bounds, { padding: [20, 20] })}>Reset map</button></div>
    <MapContainer bounds={bounds} boundsOptions={{ padding: [20, 20] }} className="map" style={{ height }}>
      <Grab onMap={m => { mapRef.current = m }} />
      <TileLayer url="https://tile.openstreetmap.org/{z}/{x}/{y}.png" attribution="&copy; OpenStreetMap contributors" />
      {stats.map(z => <Polygon key={z.id} positions={zonePolygon(z)} eventHandlers={{ click: () => onZone(z.id) }}
        pathOptions={{ color: STATUS[z.status], fillColor: STATUS[z.status], weight: active(z) ? 4 : 2, fillOpacity: active(z) ? 0.35 : 0.2 }}>
        <Tooltip direction="center" className="zlabel zone-map-label">{short(z.name)}<small>{z.status === 'shortage' ? `short by ${-z.gap}` : z.status === 'surplus' ? `${z.gap} spare` : 'balanced'}</small></Tooltip></Polygon>)}
      {flows.filter(f => byId[f.from] && byId[f.to]).map(f => { const a = byId[f.from], b = byId[f.to]
        return <span key={f.from + f.to}>
          <Polyline positions={[[a.lat, a.lng], [b.lat, b.lng]]} pathOptions={{ color: ROUTE, weight: 2 + Math.min(8, f.n / 2), opacity: sm ? 0.2 : 0.75 }}>
            <Tooltip sticky>{f.n} drivers, {short(a.name)} to {short(b.name)}, average {(f.km / f.n).toFixed(1)} km</Tooltip></Polyline>
          <CircleMarker center={[b.lat, b.lng]} radius={5} pathOptions={{ color: ROUTE, fillColor: ROUTE, fillOpacity: 1, opacity: sm ? 0.2 : 1 }} interactive={false} /></span> })}
      {sm && byId[sm.to] && <>
        <Polyline positions={[[sm.lat, sm.lng], [byId[sm.to].lat, byId[sm.to].lng]]} pathOptions={{ color: ROUTE, weight: 5 }}>
          <Tooltip sticky>{sm.driverId}: {sm.km} km, about {sm.travelMin} min</Tooltip></Polyline>
        <CircleMarker center={[sm.lat, sm.lng]} radius={7} pathOptions={{ color: '#fff', weight: 2, fillColor: ROUTE, fillOpacity: 1 }} /></>}
    </MapContainer>
  </section>
}

export function ZoneInfo({ z, moves, zoneName }) {
  const list = (ms, k) => Object.entries(ms.reduce((a, m) => ({ ...a, [m[k]]: (a[m[k]] ?? 0) + 1 }), {})).map(([id, n]) => `${n} from/to ${zoneName(id)}`.replace('from/to', k === 'from' ? 'from' : 'to')).join(', ') || 'none'
  return <section className="panel"><div className="toolbar"><h2>{z.name}</h2><span className={`badge st-${z.status}`}>{z.status}</span></div>
    <p>Needs {req30(z)} drivers for the window. {z.available} drivers are free. Gap {z.gap > 0 ? '+' : ''}{z.gap}.</p>{z.reason && <p>Still short after the moves: {z.reason}.</p>}
    <p>Incoming drivers: {list(moves.filter(m => m.to === z.id), 'from')}. Outgoing drivers: {list(moves.filter(m => m.from === z.id), 'to')}.</p></section>
}

export function MoveInfo({ m, B, A, zoneName, status, sim }) {
  const f = B.find(z => z.id === m.from), need = m.sourceNeeded ?? f.needed, reserve = m.sourceReserve ?? Math.ceil(need * 0.1)
  return <section className="panel"><div className="toolbar"><h2>{m.driverId}: {zoneName(m.from)} to {zoneName(m.to)}</h2>
    <span className={`badge ${ST[status][1]}`}>{ST[status][0]}</span></div>
    <p><b>Route:</b> {m.km} km, about {m.travelMin} min.</p>
    <p><b>Why this driver:</b> {zoneName(m.to)} is short by {m.destShort} drivers for {win(sim)}. {m.driverId} is free, {m.km} km away and {m.willingness == null ? 'willing to move' : `${m.willingness}% likely to accept`}. The plan fills the most shortage first, then favours higher-priority zones, then the shortest total distance.</p>
    <p><b>Why {zoneName(m.from)} can spare them:</b> it has {m.sourceAvailable ?? f.available} free drivers and needs {need}. {reserve > 0 ? `It keeps a reserve of ${reserve}, so` : 'Only drivers above its need leave, so'} {m.sourceSpare ?? Math.max(0, f.gap - reserve)} can leave. After all moves it still has {m.sourceAfter ?? A.find(z => z.id === m.from).available}.</p></section>
}
