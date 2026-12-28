import { useEffect, useRef, useState } from 'react'
import { MapContainer, TileLayer, Polygon, Polyline, CircleMarker, Tooltip, useMap, useMapEvents } from 'react-leaflet'
import { STATUS, ROUTE, zonePolygon, short } from './ZoneMap'
import { zoneLabel } from '../i18n'
import { req30 } from '../logic'
import { HOTSPOTS, zoneOf, freeNear, hs } from '../hotspots'
export const BLR_BOUNDS = [[12.78, 77.45], [13.13, 77.82]] // the map cannot be panned away from Bengaluru
export const trafficColor = v => (v < 0.34 ? '#2E9E6B' : v < 0.67 ? '#E3A33B' : '#D95C5C')
const Probe = ({ onMap, onZoom }) => { const map = useMap(); onMap(map); useEffect(() => { onZoom(map.getZoom()) }, []); useMapEvents({ zoomend: () => onZoom(map.getZoom()) }); return null }
// Groups nearby drivers into one marker; the grid gets finer as you zoom in, and single drivers show from zoom 14.
export function cluster(list, zoom) {
  if (zoom >= 14) return list.map(d => ({ lat: d.lat, lng: d.lng, n: 1, id: d.id }))
  const cell = 0.2 / 2 ** (zoom - 9), g = {}
  list.forEach(d => { const k = Math.floor(d.lat / cell) + ':' + Math.floor(d.lng / cell); const c = g[k] || (g[k] = { lat: 0, lng: 0, n: 0 }); c.lat += d.lat; c.lng += d.lng; c.n++ })
  return Object.values(g).map(c => ({ lat: c.lat / c.n, lng: c.lng / c.n, n: c.n }))
}

export default function FleetMap({ stats, moves, drivers, traffic, selZone, selMove, onZone, tc, lang }) {
  const mapRef = useRef(null), [zoom, setZoom] = useState(11), [on, setOn] = useState({ demand: true, drivers: true, traffic: false, routes: true })
  const hasTraffic = !!traffic && Object.values(traffic).some(Number.isFinite), byId = Object.fromEntries(stats.map(z => [z.id, z]))
  const bounds = stats.flatMap(zonePolygon), sm = moves.find(m => m.driverId === selMove), maxD = Math.max(1, ...stats.map(z => z.demand))
  const active = z => z.id === selZone || (sm && (sm.from === z.id || sm.to === z.id)), zn = z => zoneLabel(lang, z)
  const flows = Object.values(moves.reduce((a, m) => { const k = m.from + '>' + m.to; a[k] = a[k] || { from: m.from, to: m.to, n: 0, km: 0 }; a[k].n++; a[k].km += m.km; return a }, {}))
  const lbl = z => z.status === 'shortage' ? tc('lblShort', { n: -z.gap }) : z.status === 'surplus' ? tc('lblSpare', { n: z.gap }) : tc('lblBal')
  const [spot, setSpot] = useState(null), sz = spot && zoneOf(spot, stats)
  const pick = h => { setSpot(h); mapRef.current?.setView([h.lat, h.lng], 14) }
  const toggle = k => setOn(o => ({ ...o, [k]: !o[k] }))
  return <section className="panel mappanel">
    <div className="toolbar">
      {[['demand', 'lDemand'], ['drivers', 'lDrivers'], ['traffic', 'lTraffic'], ['routes', 'lRoutes']].map(([k, l]) => {
        const off = k === 'traffic' && !hasTraffic
        return <label key={k} className={`chip ${on[k] && !off ? 'on' : ''} ${off ? 'off' : ''}`} title={off ? tc('trafficOff') : ''}>
          <input type="checkbox" checked={on[k] && !off} disabled={off} onChange={() => toggle(k)} />{tc(l)}{off ? ` (${tc('mTrafficNA')})` : ''}</label> })}
      <input type="search" list="spots" aria-label={hs(lang, 'search')} placeholder={hs(lang, 'search')} onChange={e => { const h = HOTSPOTS.find(h => h.name === e.target.value); if (h) pick(h) }} />
      <datalist id="spots">{HOTSPOTS.map(h => <option key={h.name} value={h.name} />)}</datalist>
      <span className="grow" /><button onClick={() => mapRef.current?.fitBounds(bounds, { padding: [24, 24] })}>{tc('resetMap')}</button></div>
    <MapContainer bounds={bounds} boundsOptions={{ padding: [24, 24] }} maxBounds={BLR_BOUNDS} maxBoundsViscosity={1} minZoom={10} maxZoom={17} className="map" style={{ height: 560 }}>
      <Probe onMap={m => { mapRef.current = m }} onZoom={setZoom} />
      <TileLayer url="https://tile.openstreetmap.org/{z}/{x}/{y}.png" attribution="&copy; OpenStreetMap contributors" />
      {on.traffic && hasTraffic && stats.filter(z => Number.isFinite(traffic[z.id])).map(z => <Polygon key={'t' + z.id} positions={zonePolygon(z)} interactive={false}
        pathOptions={{ color: trafficColor(traffic[z.id]), weight: 9, opacity: 0.75, fill: false }} />)}
      {stats.map(z => <Polygon key={z.id} positions={zonePolygon(z)} eventHandlers={{ click: () => onZone(z.id) }}
        pathOptions={{ color: STATUS[z.status], weight: active(z) ? 4 : 2, fillColor: on.demand ? '#2F6BDB' : STATUS[z.status],
          fillOpacity: on.demand ? 0.08 + 0.5 * z.demand / maxD : active(z) ? 0.3 : 0.18 }}>
        <Tooltip permanent direction="center" className="zlabel">{short(zn(z))}<small>{lbl(z)}</small></Tooltip></Polygon>)}
      {on.drivers && [['available', '#2E9E6B'], ['on trip', '#7C8AA3']].flatMap(([st, col]) => cluster(drivers.filter(d => d.status === st), zoom).map((c, i) =>
        <CircleMarker key={st + i + c.n} center={[c.lat, c.lng]} radius={c.n === 1 ? 5 : 8 + Math.min(14, Math.sqrt(c.n) * 2.2)} pathOptions={{ color: '#fff', weight: 1.5, fillColor: col, fillOpacity: 0.92 }}>
          {c.n > 1 ? <Tooltip permanent direction="center" className="cnum">{c.n}</Tooltip> : <Tooltip>{c.id}</Tooltip>}</CircleMarker>))}
      {on.routes && flows.filter(f => byId[f.from] && byId[f.to]).map(f => { const a = byId[f.from], b = byId[f.to]
        return <span key={f.from + f.to}><Polyline positions={[[a.lat, a.lng], [b.lat, b.lng]]} pathOptions={{ color: ROUTE, weight: 2 + Math.min(8, f.n / 2), opacity: sm ? 0.25 : 0.8, dashArray: '8 6' }}>
          <Tooltip sticky>{tc('mapFlow', { n: f.n, a: short(zn(a)), b: short(zn(b)), km: (f.km / f.n).toFixed(1) })}</Tooltip></Polyline>
          <CircleMarker center={[b.lat, b.lng]} radius={5} interactive={false} pathOptions={{ color: ROUTE, fillColor: ROUTE, fillOpacity: 1, opacity: sm ? 0.25 : 1 }} /></span> })}
      {HOTSPOTS.map(h => <CircleMarker key={h.name + (zoom >= 13)} center={[h.lat, h.lng]} radius={spot?.name === h.name ? 9 : 5} eventHandlers={{ click: () => setSpot(h) }} pathOptions={{ color: '#12254A', weight: 2, fillColor: '#fff', fillOpacity: 1 }}>
        <Tooltip permanent={zoom >= 13} direction="top">{h.name}</Tooltip></CircleMarker>)}
      {sm && byId[sm.to] && <><Polyline positions={[[sm.lat, sm.lng], [byId[sm.to].lat, byId[sm.to].lng]]} pathOptions={{ color: '#12254A', weight: 5 }}>
        <Tooltip sticky>{tc('mapRoute', { id: sm.driverId, km: sm.km, m: sm.travelMin })}</Tooltip></Polyline>
        <CircleMarker center={[sm.lat, sm.lng]} radius={8} pathOptions={{ color: '#fff', weight: 2, fillColor: '#12254A', fillOpacity: 1 }} /></>}
    </MapContainer>
    {spot && <p className="notice" role="status"><b>{spot.name}</b>: {freeNear(spot, drivers)} {hs(lang, 'free')}. {hs(lang, 'zoneOnly')} ({short(zn(sz))}): {req30(sz)} {hs(lang, 'req')}, {moves.filter(m => m.to === sz.id).length} {hs(lang, 'inbound')}.</p>}
    <div className="legend">
      {[['shortage', 'gShort'], ['surplus', 'gSurplus'], ['balanced', 'gBalanced']].map(([k, l]) => <span key={k}><i style={{ background: STATUS[k] }} />{tc(l)}</span>)}
      {on.drivers && <><span><i style={{ background: '#2E9E6B' }} />{tc('gAvail')}</span><span><i style={{ background: '#7C8AA3' }} />{tc('gBusy')}</span></>}
      {on.routes && <span><i style={{ background: ROUTE }} />{tc('gRoute')}</span>}{on.demand && <span><i style={{ background: '#2F6BDB' }} />{tc('gDemand')}</span>}
      {on.traffic && hasTraffic && <span><i style={{ background: 'linear-gradient(90deg,#2E9E6B,#E3A33B,#D95C5C)' }} />{tc('gTraffic')}</span>}</div>
  </section>
}
