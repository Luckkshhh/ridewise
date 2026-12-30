import { useState } from 'react'
import { ResponsiveContainer, BarChart, Bar, LineChart, Line, XAxis, YAxis, Tooltip, Legend } from 'recharts'
import { fmt, willingLabel } from '../logic'

export function Charts({ stats, trends, selected, hour }) {
  const total = t => Object.entries(t.demand).reduce((s, [id, v]) => s + (!selected || id === selected ? v : 0), 0)
  const line = trends.normal.map((p, i) => ({ time: fmt(p.hour), normal: total(p), event: total(trends.event[i] ?? p) }))
  return <div className="two">
    <section className="panel"><h2>Demand and required drivers at {fmt(hour)}</h2>
      <ResponsiveContainer height={280}><BarChart data={stats.map(z => ({ ...z, name: z.name.split(' (')[0] }))}>
        <XAxis dataKey="name" fontSize={12} /><YAxis fontSize={12} /><Tooltip /><Legend />
        <Bar dataKey="demand" name="Requests/h" fill="#397BCA" /><Bar dataKey="needed" name="Drivers needed" fill="#E6A23C" />
        <Bar dataKey="available" name="Available" fill="#2F6BDB" />
      </BarChart></ResponsiveContainer></section>
    <section className="panel"><h2>Normal day vs event day, {stats.find(z => z.id === selected)?.name ?? 'all zones'}</h2>
      <ResponsiveContainer height={280}><LineChart data={line}>
        <XAxis dataKey="time" fontSize={12} /><YAxis fontSize={12} /><Tooltip /><Legend />
        <Line dataKey="normal" stroke="#397BCA" dot={false} strokeWidth={2} /><Line dataKey="event" stroke="#D95757" dot={false} strokeWidth={2} />
      </LineChart></ResponsiveContainer></section>
  </div>
}

export function Events({ events, zoneName, scenario, onJump }) {
  return <section className="panel scroll"><h2>Upcoming events</h2>
    {scenario === 'normal' && <p>Normal-day scenario is on, so events do not affect demand.</p>}
    <table><thead><tr><th>Event</th><th>Venue</th><th>Zone</th><th>Time</th><th>Attendance</th><th></th></tr></thead>
      <tbody>{[...events].sort((a, b) => a.start - b.start).map(e => <tr key={e.id}>
        <td>{e.name}</td><td>{e.venue}</td><td>{zoneName(e.zone)}</td><td>{fmt(e.start)} to {fmt(e.end)}</td>
        <td>{e.attendance == null ? 'Not available' : e.attendance.toLocaleString('en-IN')}</td><td><button onClick={() => onJump(e)}>See end-of-event surge</button></td>
      </tr>)}</tbody></table></section>
}

export function Drivers({ drivers, zoneName }) {
  const [status, setStatus] = useState('all'), [q, setQ] = useState('')
  const rows = drivers.filter(d => (status === 'all' || d.status === status) &&
    `${d.id} ${zoneName(d.zone)}`.toLowerCase().includes(q.toLowerCase()))
  return <section className="panel scroll"><h2>Drivers ({rows.length})</h2>
    <div className="toolbar"><input placeholder="Search ID or zone" value={q} onChange={e => setQ(e.target.value)} />
      <select value={status} onChange={e => setStatus(e.target.value)}>
        {['all', 'available', 'on trip', 'offline', 'repositioning'].map(s => <option key={s}>{s}</option>)}</select></div>
    <div className="tall"><table><thead><tr><th>Driver</th><th>Status</th><th>Zone</th><th>Location</th></tr></thead>
      <tbody>{rows.map(d => <tr key={d.id}><td>{d.id}</td><td>{d.status}</td><td>{zoneName(d.zone)}</td>
        <td>{d.lat.toFixed(4)}, {d.lng.toFixed(4)}</td></tr>)}</tbody></table></div></section>
}

const rs = n => `₹${n.toLocaleString('en-IN')}`
const Will = ({ w }) => w == null ? <span className="badge high">Willing</span> : <span className={`badge ${willingLabel(w).toLowerCase()}`}>{willingLabel(w)} ({w}%)</span>

export function Moves({ moves, zoneName, onApprove }) {
  const likely = moves.filter(m => m.willingness == null || m.willingness >= 65)
  return <section className="panel scroll"><div className="toolbar"><h2>Personalised moves ({moves.length})</h2>
    {likely.length > 0 && <button onClick={() => onApprove(likely)}>Approve likely to accept ({likely.length})</button>}
    {moves.length > 0 && <button className="primary" onClick={() => onApprove(moves)}>Approve all</button>}</div>
    {!moves.length ? <p>No moves to make. Try another time or the event-day scenario.</p> :
      <div className="tall"><table><thead><tr><th>Driver</th><th>Location</th><th>From</th><th>To</th><th>Drivers needed there</th>
        <th>Distance</th><th>Expected rides</th><th>Earnings</th><th>Move cost</th><th>Gain vs staying</th><th>Willingness</th><th></th></tr></thead>
        <tbody>{moves.map(m => <tr key={m.driverId}><td>{m.driverId}</td><td>{m.lat.toFixed(3)}, {m.lng.toFixed(3)}</td>
          <td>{zoneName(m.from)}</td><td>{zoneName(m.to)}</td><td>{m.driversNeeded}</td><td>{m.km} km</td><td>{m.expectedRides}</td>
          <td>{rs(m.earnings)}</td><td>{rs(m.cost)}</td><td className={m.netGain >= 0 ? 'pos' : 'neg'}>{rs(m.netGain)}</td>
          <td><Will w={m.willingness} /></td><td><button onClick={() => onApprove([m])}>Approve</button></td></tr>)}</tbody></table></div>}
  </section>
}

export function DriverOffers({ moves, drivers, zoneName, onApprove, onDecline }) {
  const [id, setId] = useState('')
  const ids = drivers.filter(d => d.status === 'available' || d.status === 'repositioning').map(d => d.id)
  const driver = drivers.find(d => d.id === id), m = moves.find(x => x.driverId === id)
  return <section className="panel"><h2>Driver offers</h2>
    <p>Pick a driver to see the offer they would receive.</p>
    <select value={id} onChange={e => setId(e.target.value)}><option value="">Choose a driver</option>
      {ids.map(i => <option key={i} value={i}>{i}{moves.some(x => x.driverId === i) ? ' (has offer)' : ''}</option>)}</select>
    {driver && !m && <p>{driver.status === 'repositioning' ? `${id} has accepted a move and is heading to ${zoneName(driver.zone)}.`
      : `No offer for ${id} right now. They stay in ${zoneName(driver.zone)}.`}</p>}
    {m && <div className="offer"><h3>Move to {zoneName(m.to)}</h3>
      <p>Now in {zoneName(m.from)} ({m.lat.toFixed(3)}, {m.lng.toFixed(3)}). {m.km} km, about {m.travelMin} min. {m.driversNeeded} more drivers are needed there.</p>
      <dl><div><dt>Expected rides (next 2 h)</dt><dd>{m.expectedRides}</dd></div><div><dt>Approx. earnings</dt><dd>{rs(m.earnings)}</dd></div>
        <div><dt>Cost of moving</dt><dd>{rs(m.cost)}</dd></div><div><dt>If you stay</dt><dd>{rs(m.stayEarnings)}</dd></div>
        <div><dt>Gain from moving</dt><dd className={m.netGain >= 0 ? 'pos' : 'neg'}>{rs(m.netGain)}</dd></div>
        <div><dt>Likelihood to accept</dt><dd><Will w={m.willingness} /></dd></div></dl>
      <div className="toolbar"><button className="primary" onClick={() => onApprove([m])}>Accept move</button>
        <button onClick={() => onDecline(m.driverId)}>Decline</button></div></div>}
  </section>
}
