import { useState } from 'react'
import { ResponsiveContainer, BarChart, Bar, XAxis, YAxis, Tooltip, Legend } from 'recharts'
import MapView from './MapView'
import { fmt } from '../logic'
import { VEHICLES, costPerKm, today, week, demandIn, bestWithin } from '../profit'
export const rs = n => { const v = Math.round(n) || 0; return `${v < 0 ? '-' : ''}₹${Math.abs(v).toLocaleString('en-IN')}` }

function Option({ o, best, onAccept, onReject }) {
  const rows = [['Distance', o.stay ? 'Here' : `${o.km} km, ${o.travelMin} min`], ['Expected rides', o.rides],
    ['Gross earnings', rs(o.gross)], ['Commission', `-${rs(o.commission)}`], ['Fuel and repositioning', `-${rs(o.fuel)}`]]
  return <div className={`opt ${best ? 'best' : ''}`}>
    <div className="toolbar"><h3>{o.stay ? 'Stay here' : o.name}</h3>{best && <span className="badge high">Best for you</span>}</div>
    <dl>{rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
    <div className="net"><span>Expected net</span><strong>{rs(o.net)}</strong></div>
    {!o.stay && <p className={o.gain >= 0 ? 'pos' : 'neg'}>{o.gain >= 0 ? '+' : ''}{rs(o.gain)} compared with staying</p>}
    {!o.stay && <div className="toolbar"><button className="primary" onClick={() => onAccept(o)}>Accept</button>
      <button onClick={() => onReject(o)}>Reject</button></div>}
  </div>
}

export function DriverHome({ c }) {
  const { me, p, r, stats, drivers, events, zoneName, sim, trend, driverIds, setDriverId, banner, selected, onSelect } = c
  const zone = stats.find(z => z.id === me.zone), t = today(p, sim.hour), v = r.verdict
  const profit = Object.fromEntries(r.options.map(o => [o.id, o.net]))
  const alerts = events.filter(e => sim.scenario === 'event' && sim.hour <= e.end + 1 && e.start - sim.hour <= 4)
  const metrics = [['Net profit today', rs(t.net)], ['Rides today', t.rides], ['Fuel spent', rs(t.fuel)], ['Target', `${Math.min(100, Math.round(t.net / p.target * 100))}% of ${rs(p.target)}`]]
  return <>
    <section className="panel toolbar">
      <label>Driver <select value={me.id} onChange={e => setDriverId(e.target.value)}>{driverIds.map(i => <option key={i}>{i}</option>)}</select></label>
      <span className="badge high">Online</span>
      <span>{zoneName(me.zone)} ({me.lat.toFixed(3)}, {me.lng.toFixed(3)})</span>
      <span>{p.vehicle}, {rs(costPerKm(p) * 100)} per 100 km</span>
    </section>
    {banner && <p className="notice">{banner}</p>}
    <div className="metrics">{metrics.map(([l, x]) => <div key={l} className="panel"><span>{l}</span><strong>{x}</strong></div>)}</div>
    <section className="panel hero">
      {r.shiftOver ? <h2>Your shift has ended. Change the time or your working hours in Profile.</h2> : <>
        <h2>{v.action === 'move' ? `Move to ${v.option.name}` : `Stay in ${zoneName(me.zone)}`}</h2>
        <p>{v.action === 'move' ? `About ${rs(v.gain)} more than staying over the next ${r.H} h, after fuel and commission.`
          : `No move beats staying by ${rs(p.minGain)} or more right now.`}</p>
        <div className="opts">{[r.stay, ...r.top3].map(o => <Option key={o.id} o={o} best={o.id === v.option.id} onAccept={c.onAccept} onReject={c.onReject} />)}</div>
        {r.skipped.length > 0 && <small>Skipped: {r.skipped.map(s => `${s.name.split(' (')[0]} (${s.reason})`).join(', ')}</small>}</>}
    </section>
    <MapView stats={stats} drivers={drivers} events={events} selected={selected} onSelect={onSelect}
      profit={r.shiftOver ? null : profit} me={me} routes={r.top3} defaultMode="profit" />
    <div className="two">
      <section className="panel"><h2>Around you in {zoneName(me.zone)}</h2>
        <p>{zone.demand} requests per hour now. {zone.available} drivers available, {zone.needed} needed.</p>
        <table><thead><tr><th>Next</th><th>Predicted requests per hour</th></tr></thead><tbody>{[15, 30, 60].map(m =>
          <tr key={m}><td>{m} min</td><td>{Math.round(demandIn(trend, me.zone, sim.hour + m / 60, zone.demand))}</td></tr>)}</tbody></table></section>
      <section className="panel"><h2>Event alerts</h2>{alerts.length ? alerts.map(e => <p key={e.id}><b>{e.name}</b> at {e.venue}:{' '}
        {e.start > sim.hour ? `starts ${fmt(e.start)}` : `ends ${fmt(e.end)}`},{' '}
        {e.attendance == null ? 'attendance unavailable.' : `about ${e.attendance.toLocaleString('en-IN')} people.`}
        Expect a surge in {zoneName(e.zone)}.</p>) : <p>No events affecting demand in the next 4 hours.</p>}</section>
    </div></>
}

export function Earnings({ c }) {
  const { p, sim, log } = c, t = today(p, sim.hour), days = [...week(p), { day: 'Today', ...t }]
  const wk = days.reduce((s, d) => s + d.net, 0), pct = Math.min(100, t.net / p.target * 100)
  return <>
    <div className="metrics">{[['Net today', rs(t.net)], ['Net this week', rs(wk)], ['Net per hour today', rs(t.perHour)], ['Fuel today', rs(t.fuel)]]
      .map(([l, x]) => <div key={l} className="panel"><span>{l}</span><strong>{x}</strong></div>)}</div>
    <section className="panel"><h2>Daily target: {rs(t.net)} of {rs(p.target)}</h2><div className="bar"><i style={{ width: `${pct}%` }} /></div>
      <small>Earnings shown here are simulated from your profile and the clock.</small></section>
    <section className="panel"><h2>This week</h2><ResponsiveContainer height={260}>
      <BarChart data={days.map(d => ({ day: d.day, Net: Math.round(d.net), Fuel: Math.round(d.fuel), Commission: Math.round(d.commission) }))}>
        <XAxis dataKey="day" fontSize={12} /><YAxis fontSize={12} /><Tooltip /><Legend />
        <Bar dataKey="Net" stackId="a" fill="#2F6BDB" /><Bar dataKey="Fuel" stackId="a" fill="#E6A23C" /><Bar dataKey="Commission" stackId="a" fill="#C9D0CB" />
      </BarChart></ResponsiveContainer></section>
    <section className="panel scroll"><h2>Recommendations and outcomes</h2><table><thead><tr><th>When</th><th>Recommendation</th><th>Predicted gain</th><th>Outcome</th></tr></thead>
      <tbody>{log.map((l, i) => <tr key={i}><td>{l.when}</td><td>{l.action}</td><td>{rs(l.predicted)}</td><td>{l.outcome}</td></tr>)}</tbody></table>
      <small>Entries from earlier days are simulated.</small></section></>
}

export function WhatIf({ c }) {
  const { r } = c, [maxKm, setMaxKm] = useState(10)
  if (r.shiftOver) return <section className="panel"><h2>Your shift has ended.</h2></section>
  const pick = bestWithin(r.options, maxKm), data = [...r.options].sort((a, b) => a.km - b.km)
    .map(o => ({ name: o.stay ? 'Stay' : `${o.name.split(' (')[0]} (${o.km} km)`, Net: Math.round(o.net) }))
  return <section className="panel"><h2>What if I am willing to travel up to {maxKm} km?</h2>
    <label className="slider"><input type="range" min="0" max="30" value={maxKm} onChange={e => setMaxKm(+e.target.value)} /></label>
    <p>{pick.stay ? `Staying is your best option within ${maxKm} km, at ${rs(r.stay.net)} net.`
      : `Moving to ${pick.name} (${pick.km} km) gives ${rs(pick.net)} net, ${rs(pick.gain)} more than staying.`}</p>
    <ResponsiveContainer height={280}><BarChart data={data}><XAxis dataKey="name" fontSize={12} /><YAxis fontSize={12} /><Tooltip />
      <Bar dataKey="Net" fill="#397BCA" /></BarChart></ResponsiveContainer>
    <small>Crowded zones are left out of the pick. The chart shows expected net for the next {r.H} h.</small></section>
}

export function Profile({ c }) {
  const { p, me, save } = c, u = VEHICLES[p.vehicle].unit
  const num = (k, label, step = 1) => <label>{label}<input type="number" step={step} value={p[k]} onChange={e => save({ [k]: +e.target.value })} /></label>
  return <section className="panel"><h2>Profile for {me.id}</h2>
    <div className="form">
      <label>Vehicle<select value={p.vehicle} onChange={e => { const v = VEHICLES[e.target.value]; save({ vehicle: e.target.value, efficiency: v.eff, fuelPrice: v.price }) }}>
        {Object.keys(VEHICLES).map(k => <option key={k}>{k}</option>)}</select></label>
      {num('efficiency', `Efficiency (${u})`, 0.5)}{num('fuelPrice', 'Fuel or charging price (₹ per litre, kg or kWh)', 0.5)}
      {num('avgFare', 'Average earnings per ride (₹)')}{num('commission', 'Platform commission (%)')}{num('target', 'Daily earnings target (₹)')}
      {num('shiftStart', 'Shift starts (hour, 0 to 23)')}{num('shiftEnd', 'Shift ends (hour, 0 to 23)')}
      {num('maxMoveKm', 'Furthest you will reposition (km)')}{num('minGain', 'Smallest gain worth moving for (₹)')}
    </div>
    <p>Cost of driving: {rs(costPerKm(p) * 100)} per 100 km. Changes save in this browser and update your recommendations straight away.</p></section>
}
