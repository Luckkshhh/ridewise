import { useEffect, useState } from 'react'
import { ResponsiveContainer, BarChart, Bar, LineChart, Line, XAxis, YAxis, Tooltip, Legend, CartesianGrid } from 'recharts'
import ZoneMap, { ZoneInfo, MoveInfo, ST, win } from './ZoneMap'
import * as api from '../api/client'
import { fmt, req30 } from '../logic'
const sum = (a, f) => a.reduce((s, x) => s + f(x), 0), sg = n => (n > 0 ? '+' : '') + n
const Badge = ({ s }) => <span className={`badge ${ST[s][1]}`}>{ST[s][0]}</span>
const Zs = ({ s }) => <span className={`badge st-${s}`}>{s}</span>
const Note = ({ sim, live }) => live
  ? <small>Window: {win(sim)}. Needed = predicted requests in the window, at 1 request per driver per 15 minutes. Gap = free drivers − needed. Below 0 is a shortage, above 0 a surplus.</small>
  : <small>Window: next 30 minutes ({win(sim)}). Predicted requests = forecast per hour ÷ 2. Capacity = free drivers × 1 request per driver per 30 minutes (2 rides per hour). Gap = capacity − requests. A gap beyond ±2 counts as shortage or surplus.</small>

function ZoneTable({ cc }) {
  return <section className="panel scroll"><h2>Zone comparison</h2><table><thead><tr><th>Zone</th><th>{cc.live ? 'Needed drivers (15 min)' : 'Predicted requests (30 min)'}</th><th>{cc.live ? 'Free drivers' : 'Driver capacity (30 min)'}</th><th>Gap</th><th>Status</th></tr></thead>
    <tbody>{cc.before.map(z => <tr key={z.id} className="click" onClick={() => cc.setSelZone(z.id)}><td>{z.name}</td><td>{req30(z)}</td><td>{z.available}</td><td>{sg(z.gap)}</td><td><Zs s={z.status} /></td></tr>)}</tbody></table>
    <Note sim={cc.sim} live={cc.live} /></section>
}
const Map2 = ({ cc, height, stats = cc.before, beforeStats, moves = cc.moves }) => <ZoneMap stats={stats} beforeStats={beforeStats} moves={moves} selZone={cc.selZone} onZone={cc.setSelZone} selMove={cc.selMove} onMove={cc.setSelMove} height={height} />
const Detail = ({ cc }) => { const m = cc.moves.find(x => x.driverId === cc.selMove), z = cc.before.find(x => x.id === cc.selZone)
  return m ? <MoveInfo m={m} B={cc.before} A={cc.after} zoneName={cc.zoneName} status={cc.status(m.driverId)} sim={cc.sim} />
    : z ? <ZoneInfo z={z} moves={cc.moves} zoneName={cc.zoneName} /> : <section className="panel"><p>Click a zone, or a driver in Driver Allocation, to see the details.</p></section> }

export function Overview({ cc }) {
  const { before: B, moves, status, sim } = cc, n = k => B.filter(z => z.status === k).length, c = k => moves.filter(m => status(m.driverId) === k).length
  const cards = [[cc.live ? 'Needed drivers, next 15 min' : 'Predicted requests, next 30 min', sum(B, req30), `All ${B.length} zones, ${win(sim)}`], ['Available drivers', sum(B, z => z.available), 'Online and free right now'],
    ['Zone balance', `${n('shortage')} shortage, ${n('surplus')} surplus, ${n('balanced')} balanced`, 'Gap beyond ±2 drivers'],
    ['Recommended movements', moves.length, `${c('pending')} recommended, ${c('accepted')} accepted, ${c('completed')} completed, ${c('declined')} declined`],
    ['Last forecast update', cc.at.toLocaleTimeString(), cc.live ? 'Live API' : 'Simulated forecast, not live data']]
  return <><div className="metrics">{cards.map(([l, v, s]) => <div key={l} className="panel"><span>{l}</span><strong className={typeof v === 'string' ? 'sm' : ''}>{v}</strong><small>{s}</small></div>)}</div>
    <Map2 cc={cc} height={420} /><Detail cc={cc} /><ZoneTable cc={cc} /></>
}
export const ZoneMapPage = ({ cc }) => <><Map2 cc={cc} height={560} /><Detail cc={cc} /></>

export function AllocationPage({ cc }) {
  return <><Map2 cc={cc} height={360} /><Detail cc={cc} />
    <section className="panel"><h2>Driver allocation ({cc.moves.length})</h2>
      {!cc.moves.length ? <p>No moves are needed for this time and scenario.</p> : <div className="tall"><table><thead><tr><th>Driver ID</th><th>Current zone</th><th>Destination</th><th>Distance</th><th>Travel time</th><th>Reason</th><th>Status</th></tr></thead>
        <tbody>{cc.moves.map(m => <tr key={m.driverId} className={`click ${cc.selMove === m.driverId ? 'sel' : ''}`} onClick={() => cc.setSelMove(m.driverId)}>
          <td>{m.driverId}</td><td>{cc.zoneName(m.from)}</td><td>{cc.zoneName(m.to)}</td><td>{m.km} km</td><td>{m.travelMin} min</td><td>{m.reason}</td><td><Badge s={cc.status(m.driverId)} /></td></tr>)}</tbody></table></div>}
      <small>Recommended means suggested by the system. Accepted and Completed come from the driver's own replies. Click a row to see its route on the map.</small></section></>
}

export function Simulation({ cc }) {
  const { before: B, after: A, moves, sim } = cc, [view, setView] = useState('after'), Ab = Object.fromEntries(A.map(z => [z.id, z]))
  const imb = s => sum(s, z => Math.abs(z.gap)), n = (s, k) => s.filter(z => z.status === k).length, ok = imb(A) < imb(B)
  const left = (k) => A.filter(z => z.status === k).map(z => `${z.name} (${sg(z.gap)})${k === 'shortage' && z.reason ? `: ${z.reason}` : ''}`).join('; ') || 'none'
  return <><div className="metrics">{[['Movements simulated', moves.length, 'All recommended moves applied'], ['Shortage zones', `${n(B, 'shortage')} → ${n(A, 'shortage')}`, 'Before → after'],
      ['Surplus zones', `${n(B, 'surplus')} → ${n(A, 'surplus')}`, 'Before → after'], ['Total imbalance', `${imb(B)} → ${imb(A)}`, 'Sum of gaps across zones, in drivers'], ...(cc.demo ? [['Unmet requests (demo, estimate)', `${cc.unmetBefore} to ${cc.unmetAfter}`, 'Same simulated fleet, without and with repositioning']] : [])]
      .map(([l, v, s]) => <div key={l} className="panel"><span>{l}</span><strong>{v}</strong><small>{s}</small></div>)}</div>
    <p className={ok ? 'notice ok' : 'notice'}>{ok ? 'Improved' : moves.length ? 'Not improved' : 'No change'}: the supply-demand imbalance goes from {imb(B)} to {imb(A)} drivers after {moves.length} movements.
      Still short: {left('shortage')}. Still in surplus: {left('surplus')}.</p>
    <div className="seg">{[['before', 'Before'], ['after', 'After']].map(([k, l]) => <button key={k} className={view === k ? 'on' : ''} onClick={() => setView(k)}>{l} repositioning</button>)}</div>
    <Map2 cc={cc} height={420} stats={view === 'after' ? A : B} beforeStats={view === 'after' ? B : undefined} moves={view === 'after' ? moves : []} />
    <section className="panel"><h2>Free drivers per zone</h2><ResponsiveContainer height={240}><BarChart data={B.map(z => ({ name: z.name.split(' (')[0], Before: z.available, After: Ab[z.id].available, 'Needed': req30(z) }))}>
      <XAxis dataKey="name" fontSize={12} /><YAxis fontSize={12} /><Tooltip /><Legend /><Bar dataKey="Before" fill="#9AA7B8" /><Bar dataKey="After" fill="#2F6BDB" /><Bar dataKey="Needed" fill="#E3A33B" /></BarChart></ResponsiveContainer></section>
    <section className="panel scroll"><table><thead><tr><th>Zone</th><th>Needed</th><th>Free drivers</th><th>Gap</th><th>Status</th></tr></thead><tbody>{B.map(z => <tr key={z.id}><td>{z.name}</td><td>{req30(z)}</td>
      <td>{z.available} → <b>{Ab[z.id].available}</b></td><td>{sg(z.gap)} → <b>{sg(Ab[z.id].gap)}</b></td><td><Zs s={z.status} /> → <Zs s={Ab[z.id].status} /></td></tr>)}</tbody></table>
      <Note sim={sim} live={cc.live} /><small>This simulation compares driver counts with predicted demand only. It does not measure waiting time or completed rides.</small></section></>
}

export function ModelPerf() {
  const [m, setM] = useState(null), [err, setErr] = useState('')
  useEffect(() => { api.getModelPerformance().then(setM).catch(e => setErr(e.message)) }, [])
  if (err) return <p className="error">Could not load model results: {err}</p>
  if (!m) return <p>Loading…</p>
  return <>{m.synthetic && <p className="notice">Placeholder numbers: no trained model is connected, so these come from a synthetic test and say nothing about the real Random Forest.</p>}
    <div className="metrics">{[['MAE', m.mae.toFixed(2), 'Average error, in requests per zone per hour'], ['RMSE', m.rmse.toFixed(2), 'Like MAE, but large misses count more'], ['Test points', m.n, 'zone-hours compared']]
      .map(([l, v, s]) => <div key={l} className="panel"><span>{l}</span><strong>{v}</strong><small>{s}</small></div>)}</div>
    <section className="panel"><h2>Actual vs predicted requests per hour, all zones</h2><ResponsiveContainer height={300}>
      <LineChart data={m.points.map(p => ({ ...p, time: fmt(p.hour) }))}><CartesianGrid stroke="#E6ECF4" /><XAxis dataKey="time" fontSize={12} /><YAxis fontSize={12} /><Tooltip /><Legend />
        <Line dataKey="actual" stroke="#1E2A3A" dot={false} strokeWidth={2} /><Line dataKey="predicted" stroke="#2F6BDB" dot={false} strokeWidth={2} /></LineChart></ResponsiveContainer>
      <small>{m.model}</small></section></>
}
