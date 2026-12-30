import { useState } from 'react'
import { MapContainer, TileLayer, Circle, CircleMarker, Polyline, Tooltip } from 'react-leaflet'
export const COLORS = { shortage: '#D95757', surplus: '#397BCA', balanced: '#A8B0AA', high: '#E6A23C', low: '#9FBFE3', event: '#1E2A3A' }

export default function MapView({ stats, drivers, events, selected, onSelect, profit, me, routes = [], defaultMode = 'supply' }) {
  const [mode, setMode] = useState(defaultMode)
  const [show, setShow] = useState({ drivers: true, events: true, hotspots: true })
  const avg = stats.reduce((s, z) => s + z.demand, 0) / (stats.length || 1)
  const maxP = Math.max(1, ...Object.values(profit || {}))
  const colour = z => mode === 'profit' ? '#2F6BDB' : mode === 'supply' ? COLORS[z.status] : z.demand >= avg ? COLORS.high : COLORS.low
  const keys = mode === 'supply' ? ['shortage', 'surplus', 'balanced'] : mode === 'demand' ? ['high', 'low'] : []
  return (
    <section className="panel">
      <div className="toolbar">
        <div className="seg">{[['supply', 'Supply gap'], ['demand', 'Demand level'], ...(profit ? [['profit', 'My profit']] : [])].map(([k, l]) =>
          <button key={k} className={mode === k ? 'on' : ''} onClick={() => setMode(k)}>{l}</button>)}</div>
        {Object.keys(show).map(k => <label key={k}><input type="checkbox" checked={show[k]}
          onChange={() => setShow({ ...show, [k]: !show[k] })} /> {k}</label>)}
      </div>
      <MapContainer center={[12.96, 77.61]} zoom={11} className="map">
        <TileLayer url="https://tile.openstreetmap.org/{z}/{x}/{y}.png" attribution="&copy; OpenStreetMap contributors" />
        {stats.map(z => <Circle key={z.id} center={[z.lat, z.lng]} radius={3600} eventHandlers={{ click: () => onSelect(z.id) }}
          pathOptions={{ color: colour(z), fillOpacity: mode === 'profit' ? 0.06 + 0.5 * Math.max(0, profit[z.id] ?? 0) / maxP : selected === z.id ? 0.4 : 0.18, weight: selected === z.id ? 4 : 2 }}>
          <Tooltip>{z.name}: {z.demand} requests/h, {z.available} available, {z.needed} needed{profit && `. Your net here: ₹${Math.round(profit[z.id] ?? 0)}`}</Tooltip>
        </Circle>)}
        {show.hotspots && stats.filter(z => z.demand >= avg).map(z => <CircleMarker key={z.id} center={[z.lat, z.lng]}
          radius={6} interactive={false} pathOptions={{ stroke: false, color: COLORS.high, fillOpacity: 0.35 }} />)}
        {show.drivers && drivers.filter(d => d.status !== 'offline').map(d => <CircleMarker key={d.id} center={[d.lat, d.lng]} radius={6}
          pathOptions={{ color: d.status === 'available' ? '#166534' : '#334155', fillOpacity: 1 }}>
          <Tooltip direction="top" className="zlabel">
            {d.status === 'available' ? 'Available driver' : 'Busy driver'}
          </Tooltip></CircleMarker>)}
        {me && routes.map((r, i) => <Polyline key={r.id} positions={[[me.lat, me.lng], [r.lat, r.lng]]} pathOptions={{ color: '#397BCA', weight: i ? 2 : 5, dashArray: i ? '6 8' : null }} />)}
        {me && <CircleMarker center={[me.lat, me.lng]} radius={6} pathOptions={{ color: '#fff', weight: 3, fillColor: '#397BCA', fillOpacity: 1 }}><Tooltip direction="top">You</Tooltip></CircleMarker>}
        {show.events && events.map(e => <CircleMarker key={e.id} center={[e.lat, e.lng]} radius={6}
          pathOptions={{ color: '#fff', fillColor: COLORS.event, fillOpacity: 1 }}>
          <Tooltip><b>{e.name}</b><br />{e.venue}</Tooltip></CircleMarker>)}
      </MapContainer>
      <div className="legend">{keys.map(k => <span key={k}><i style={{ background: COLORS[k] }} />{k}{mode === 'demand' && ' demand'}</span>)}
        {mode === 'profit' && <span>Darker green: more net earnings for you</span>}<span><i style={{ background: COLORS.event }} />event</span><span><i style={{ background: '#166534' }} />available driver</span><span><i style={{ background: '#334155' }} />busy driver</span></div>
    </section>
  )
}
