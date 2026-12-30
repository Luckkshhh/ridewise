import { useEffect, useState } from 'react'
import * as api from './api/client'
import { isLive } from './api/client'
import { evaluate, defaultProfile, SEED_LOG } from './profit'
import { DriverHome, Earnings, WhatIf, Profile } from './components/Driver'
import DriverApp, { SignIn } from './components/DriverApp'
import Landing from './components/Landing'
const route = () => location.hash === '#centre' ? 'centre' : location.hash === '#driver' ? 'driver' : 'landing'
import { AllocationPage, Simulation, ModelPerf } from './components/ControlCentre'
import CommandCentre from './components/CommandCentre'
import { makeTC } from './i18nCC'
import { zoneStats, fmt } from './logic'
import { demoFleet, targetHour, unmet, AHEAD } from './plan'
import MapView from './components/MapView'
import { Charts, Events, Drivers, Moves, DriverOffers } from './components/Panels'
const GROUPS = { gMain: ['Command Centre', 'Demand Forecast', 'Driver Allocation', 'Simulation', 'Model Performance'], gMore: ['Events', 'Drivers'] }

const SUB = {
  Overview: 'Demand, drivers and recommended moves for the next 30 minutes.', 'Demand Forecast': 'Predicted demand by zone and across the day.',
  'Zone Map': 'Shortage, surplus and recommended driver movements by zone.', 'Driver Allocation': 'Which driver goes where, and why.',
  Simulation: 'What the zones look like before and after the recommended moves.', 'Model Performance': 'How close the forecast is to actual demand.',
  Allocation: 'Driver-to-zone moves from the greedy allocation, with the reasons and a before-and-after view.',
  'My drive': 'Stay or move: the option that earns you the most after costs.', Earnings: 'Your income, costs and progress towards today’s target.',
  'What-if': 'See how far you would need to travel for a move to pay off.', Profile: 'Your vehicle, costs and preferences shape every recommendation.',
  Dashboard: 'Predicted demand, driver supply and suggested moves across Bengaluru.', 'Live map': 'Six zones, event venues, drivers and hotspots.',
  Demand: 'Forecast demand by zone and over the day.', Events: 'Upcoming events that will change demand.',
  Drivers: 'Who is online and where they are.', Repositioning: 'City-wide moves that balance supply and demand.' }
export default function App() {
  const [page, setPage] = useState('Command Centre')
  const [sim, setSim] = useState({ hour: 18, scenario: 'event', interval: 60, windowH: isLive ? 0.25 : 0.5, ahead: 0 })
  const [demo, setDemo] = useState(false)
  const [base, setBase] = useState(null)
  const [data, setData] = useState(null)
  const [approved, setApproved] = useState({})
  const [declined, setDeclined] = useState([])
  const [driverId, setDriverId] = useState(null)
  const [session, setSession] = useState(() => { try { return sessionStorage.getItem('rw_driver') } catch { return null } })
  const [driverName, setDriverName] = useState(() => { try { return sessionStorage.getItem('rw_driver_login_name') } catch { return null } })
  const [centreSession, setCentreSession] = useState(() => { try { return sessionStorage.getItem('rw_centre') } catch { return null } })
  const [centreId, setCentreId] = useState(() => { try { return sessionStorage.getItem('rw_centre_id') } catch { return null } })
  const [serverResp, setServerResp] = useState({})
  const [completed, setCompleted] = useState([])
  const [selMove, setSelMove] = useState(null)
  const [ui, setUi] = useState(route)
  const [lang, setLang] = useState(() => { try { return localStorage.getItem('rw_lang') || 'en' } catch { return 'en' } })
  const chooseLang = l => { setLang(l); try { localStorage.setItem('rw_lang', l) } catch {} }
  useEffect(() => { const f = () => setUi(route()); addEventListener('hashchange', f); return () => removeEventListener('hashchange', f) }, [])
  const [rejected, setRejected] = useState([])
  const [tick, setTick] = useState(0)
  const [log, setLog] = useState(SEED_LOG)
  const [profiles, setProfiles] = useState(() => { try { return JSON.parse(localStorage.getItem('rw_profiles')) || {} } catch { return {} } })
  const [selected, setSelected] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    Promise.all([api.getZones(), api.getEvents(), api.getDrivers(), api.getDashboard()])
      .then(([zones, events, drivers, info]) => setBase({ zones, events, drivers, info }))
      .catch(e => setError(e.message))
  }, [])
  useEffect(() => {
    let stale = false
    if (isLive && tick) api.getDrivers().then(d => { if (!stale) setBase(b => ({ ...b, drivers: d })) }).catch(() => {})
    // Plan ahead: the plan is made at sim.hour for demand that starts sim.ahead minutes later. `eff` is the demand window everything else shows.
    const eff = { ...sim, hour: targetHour(sim) }
    const extra = { ahead: sim.ahead, demo }
    const normalP = api.predict({ ...eff, ...extra, scenario: 'normal' }), eventP = api.predict({ ...eff, ...extra, scenario: 'event' })
    // Demo scenario (mock only): a seeded, in-memory fleet sized to the forecast total. It is never sent to the API or stored.
    const planP = demo && !isLive
      ? Promise.all([normalP, eventP, api.getZones()]).then(([n, e, zs]) => { const fleet = demoFleet(zs, (eff.scenario === 'event' ? e : n).demand); return api.reposition({ ...eff, ahead: sim.ahead, drivers: fleet }).then(plan => [plan, fleet]) })
      : api.reposition({ ...eff, ...extra }).then(plan => [plan, demo ? plan.drivers : null]) // live demo: the backend builds the fleet in memory
    Promise.all([normalP, eventP, planP, api.getResponses()])
      .then(([normal, event, [plan, fleet], resp]) => { if (!stale) { setData({ normal, event, moves: plan.moves, plan, fleet, sim: eff, src: sim, at: new Date() }); setServerResp(resp); setError('') } })
      .catch(e => { if (!stale) setError(e.message) })
    return () => { stale = true }
  }, [sim, tick, demo])

  useEffect(() => { // live mode: accepted/declined replies come from the server
    if (!isLive || !data || data.fleet) return // demo drivers have no server replies
    const a = {}, d = [], k = []
    data.moves.forEach(m => { const r = serverResp[m.driverId]; if (r?.to !== m.to) return; if (r.status === 'declined') d.push(m.driverId); else { a[m.driverId] = m.to; if (r.status === 'completed') k.push(m.driverId) } })
    setApproved(a); setDeclined(d); setCompleted(k)
  }, [serverResp, data])
  useEffect(() => { if (!isLive) return; const t = setInterval(() => setTick(n => n + 1), 15000); return () => clearInterval(t) }, [])
  const setAhead = ahead => change({ ahead, hour: Math.min(sim.hour, Math.floor((24 - sim.interval / 60 - ahead / 60) / (sim.interval / 60)) * sim.interval / 60) })
  const change = patch => { setSim(s => ({ ...s, ...patch })); setApproved({}); setDeclined([]); setRejected([]); setCompleted([]); setSelMove(null) }
  if (ui === 'landing') return <Landing />
  if (!base || !data) return <p className="loading">{error ? `Could not load data: ${error}. Check that the backend is running.` : 'Loading RideWise…'}</p>

  const pool = data.fleet ?? base.drivers
  const remote = isLive && !data.fleet // replies go to the server, except for demo drivers, which are never stored
  const drivers = pool.map(d => { const z = base.zones.find(z => z.id === approved[d.id]); return z ? { ...d, zone: z.id, lat: z.lat, lng: z.lng, status: 'repositioning' } : d })
  // approved drivers count towards their destination
  // Live mode: how many drivers each zone needs comes from the backend plan, never from a frontend rule.
  const needs = data.plan.zones && Object.fromEntries(data.plan.zones.map(z => [z.zone_id, z.required_drivers]))
  const stats = zoneStats(base.zones, drivers.map(d => d.status === 'repositioning' ? { ...d, status: 'available' } : d), data[data.sim.scenario].demand, needs)
  const moves = data.moves.filter(m => !approved[m.driverId] && !declined.includes(m.driverId))
  const zoneName = id => base.zones.find(z => z.id === id)?.name ?? id
  const send = (list, status) => Promise.all(list.map(m => api.postResponse(m.driverId, { status, to: m.to })))
    .then(() => api.getResponses()).then(setServerResp).catch(e => setError(e.message))
  const approve = list => remote ? send(list, 'accepted') : setApproved(a => ({ ...a, ...Object.fromEntries(list.map(m => [m.driverId, m.to])) }))
  const names = s => stats.filter(z => z.status === s).map(z => z.name.split(' (')[0]).join(', ') || 'None'
  const metrics = [
    ['Predicted requests per hour', stats.reduce((s, z) => s + z.demand, 0)],
    ['Available drivers', drivers.filter(d => d.status === 'available').length],
    ['Shortage zones', names('shortage'), 'shortage'],
    ['Surplus zones', names('surplus'), 'surplus'],
  ]
  const driverIds = drivers.filter(d => d.status === 'available' || d.status === 'repositioning').map(d => d.id)
  const meId = ui === 'driver' ? (session || driverId) : (driverId || session || data.moves.find(m => driverIds.includes(m.driverId))?.driverId || driverIds[0])
  const me = drivers.find(d => d.id === meId)
  const sd = data.sim, p = { ...defaultProfile(meId || ''), ...(pool.find(d => d.id === meId)?.profile ?? {}), ...profiles[meId] }
  const r = !me ? null : evaluate({ driver: me, profile: p, stats, trend: data[sd.scenario].trend, hour: sd.hour,
    exclude: rejected.filter(x => x.startsWith(meId + ':')).map(x => x.split(':')[1]) })
  const note = (o, action, outcome) => setLog(l => [{ when: `Today ${fmt(sd.hour)}`, action: `${action} ${o.name}`, predicted: Math.round(o.gain), outcome }, ...l])
  const c = { me, p, r, stats, drivers, events: base.events, zoneName, sim: sd, trend: data[sd.scenario].trend, driverIds, setDriverId, log, selected,
    onSelect: id => setSelected(s => s === id ? null : id),
    banner: approved[meId] ? `You accepted a move to ${zoneName(approved[meId])}. Your location is now there.` : '',
    onAccept: o => { approve([{ driverId: meId, to: o.id }]); note(o, 'Move to', 'Accepted, in progress') },
    onReject: o => { setRejected(x => [...x, `${meId}:${o.id}`]); note(o, 'Rejected move to', 'Stayed') },
    save: patch => setProfiles(ps => { const n = { ...ps, [meId]: { ...ps[meId], ...patch } }; try { localStorage.setItem('rw_profiles', JSON.stringify(n)) } catch {} return n }) }
  const map = <MapView stats={stats} drivers={drivers} events={base.events} selected={selected}
    onSelect={id => setSelected(s => s === id ? null : id)} />
  const recs = <Moves moves={moves} zoneName={zoneName} onApprove={approve} />

  const demandNow = data[sd.scenario].demand, moveTo = Object.fromEntries(data.moves.map(m => [m.driverId, m.to]))
  const afterDrivers = pool.map(d => { const z = base.zones.find(z => z.id === moveTo[d.id]); return z ? { ...d, zone: z.id, lat: z.lat, lng: z.lng } : d })
  const planStats = key => data.plan.zones && base.zones.map(z => { const p = data.plan.zones.find(x => x.zone_id === z.id)
    const available = p[`available_${key}`], gap = p[`gap_${key}`]
    return { ...z, demand: p.predicted_demand, available, needed: p.required_drivers, gap, status: p[`status_${key}`], reason: p.unfilled_reason } })
  const before = planStats('before') ?? zoneStats(base.zones, pool, demandNow), after = planStats('after') ?? zoneStats(base.zones, afterDrivers, demandNow)
  const respond = id => completed.includes(id) ? 'completed' : approved[id] ? 'accepted' : declined.includes(id) ? 'declined' : 'pending'
  const mv = data.moves.find(m => m.driverId === meId)
  const tc = makeTC(lang, isLive ? 15 : 30), ccLang = lang === 'kn' ? 'kn' : 'en'
  const cc = { tc, lang: ccLang, scenario: sd.scenario, pending: data.src !== sim, error, traffic: data[sd.scenario].traffic, events: base.events, fleet: drivers, onRefresh: () => setTick(n => n + 1),
    onAccept: m => approve([m]), onReject: m => remote ? send([m], 'declined') : setDeclined(d => [...d, m.driverId]), before, after, moves: data.moves, status: respond, zoneName, drivers: pool, afterDrivers, sim: sd, at: data.at, live: isLive, demo: !!data.fleet, unmetBefore: unmet(before), unmetAfter: unmet(after),
    selZone: selected, setSelZone: id => setSelected(s => s === id ? null : id), selMove, setSelMove: id => setSelMove(s => s === id ? null : id) }
  const signIn = (name, pw, role = 'driver') => api.login(name, pw, role).then(r => {
    if (role === 'operator') {
      const centreName = r.loginName || r.controllerId
      try {
        sessionStorage.setItem('rw_centre', centreName)
        if (r.controllerId) sessionStorage.setItem('rw_centre_id', r.controllerId)
        else sessionStorage.removeItem('rw_centre_id')
      } catch {}
      setCentreSession(centreName); setCentreId(r.controllerId || null); return
    }
    const display = r.loginName?.trim()
    if (!display) throw new Error('Your account is missing a user name. Please contact support.')
    try { sessionStorage.setItem('rw_driver', r.driverId); sessionStorage.setItem('rw_driver_login_name', display); sessionStorage.removeItem('rw_driver_name') } catch {}
    setDriverId(r.driverId); setSession(r.driverId); setDriverName(display)
  })
  const signUp = (name, pw, role = 'driver') => api.signup(name, pw, role).then(r => {
    if (role === 'operator') {
      const centreName = r.loginName || r.controllerId
      try {
        sessionStorage.setItem('rw_centre', centreName)
        if (r.controllerId) sessionStorage.setItem('rw_centre_id', r.controllerId)
        else sessionStorage.removeItem('rw_centre_id')
      } catch {}
      setCentreSession(centreName); setCentreId(r.controllerId || null); return
    }
    const display = r.loginName?.trim()
    if (!display) throw new Error('Your account is missing a user name. Please contact support.')
    try { sessionStorage.setItem('rw_driver', r.driverId); sessionStorage.setItem('rw_driver_login_name', display); sessionStorage.removeItem('rw_driver_name') } catch {}
    setDriverId(r.driverId); setSession(r.driverId); setDriverName(display)
  })
  if (ui === 'driver' && (!session || !driverName)) return <SignIn lang={lang} setLang={chooseLang} hint={data.moves[0]?.driverId ?? 'KA-D101'} role="driver" onSignIn={signIn} onSignUp={signUp} />
  if (ui === 'centre' && !centreSession) return <SignIn lang={lang} setLang={chooseLang} hint={data.moves[0]?.driverId ?? 'KA-D101'} role="operator" onSignIn={signIn} onSignUp={signUp} />
  if (ui === 'driver') return <DriverApp lang={lang} setLang={chooseLang} c={{ me: me ?? drivers[0], orig: pool.find(d => d.id === meId) ?? pool[0], mv, status: mv ? respond(meId) : 'none', loginName: driverName,
    stats: before, after, trend: data[sd.scenario].trend, sim: sd, driverIds, moveIds: data.moves.map(m => m.driverId), setDriverId, zones: base.zones, live: isLive,
    onAccept: () => approve([{ driverId: meId, to: mv.to }]), onDecline: () => remote ? send([{ driverId: meId, to: mv.to }], 'declined') : setDeclined(d => [...d, meId]),
    onLogout: () => { try { sessionStorage.removeItem('rw_driver'); sessionStorage.removeItem('rw_driver_name'); sessionStorage.removeItem('rw_driver_login_name') } catch {} setSession(null); setDriverId(null); setDriverName(null) },
    onArrive: () => remote ? send([{ driverId: meId, to: mv.to }], 'completed') : setCompleted(c => [...c, meId]),
    onUndo: () => remote ? send([{ driverId: meId, to: mv?.to }], 'pending') : (setApproved(a => { const n = { ...a }; delete n[meId]; return n }), setDeclined(d => d.filter(x => x !== meId)), setCompleted(c => c.filter(x => x !== meId))) }} />
  return <div className="app">
    <nav><h1 className="brand"><i className="logo">R</i>RideWise</h1>{Object.entries(GROUPS).map(([g, ps]) => <div key={g} className="group"><span>{tc(g)}</span>{ps.map(q => <button key={q} className={q === page ? 'on' : ''} onClick={() => setPage(q)}>{tc('p:' + q)}</button>)}</div>)}
      <a className="switch" href="#driver">{tc('openDriver')}</a><a className="switch" href="#">{tc('allInterfaces')}</a>
      {centreId && <small>Controller ID: {centreId}</small>}
      <button type="button" className="switch" onClick={() => { try { sessionStorage.removeItem('rw_centre'); sessionStorage.removeItem('rw_centre_id') } catch {} setCentreSession(null); setCentreId(null) }}>Log out ({centreSession})</button><small>{tc('support')} {base.info.model}</small></nav>
    <main>
      <div className="page-head"><h1>{page === 'Command Centre' ? tc('tCommand') : tc('p:' + page)}</h1>{(page === 'Command Centre' || ccLang === 'en') && <p>{page === 'Command Centre' ? tc('subCommand') : SUB[page]}</p>}</div>
      <header className="panel toolbar controls"><span className={`badge ${isLive ? 'high' : 'medium'}`}>{isLive ? tc('liveApi') : tc('simulated')}</span>
        <div className="seg">{[['normal', isLive ? 'Events off (replay)' : tc('scNormal')], ['event', tc('scEvent')]].map(([k, l]) =>
          <button key={k} className={sim.scenario === k ? 'on' : ''} onClick={() => change({ scenario: k })}>{l}</button>)}</div>
        <label className="slider">{sim.ahead ? 'Plan at' : tc('time')} {sim.ahead ? <b>{fmt(sim.hour)}</b> : <b>{fmt(sim.hour)} to {fmt(sim.hour + sim.windowH)}</b>}
          <input type="range" min="0" max={24 - sim.interval / 60 - (sim.ahead || 0) / 60} step={sim.interval / 60} value={sim.hour}
            onChange={e => change({ hour: +e.target.value })} /></label>
        <label>{tc('interval')} <select value={sim.interval} onChange={e => {
          const interval = +e.target.value, step = interval / 60
          change({ interval, hour: Math.floor(sim.hour / step) * step })
        }}>{[15, 30, 60].map(v => <option key={v} value={v}>{tc('intervalOpt', { n: v })}</option>)}</select></label>
        <label><input type="checkbox" checked={sim.ahead > 0} onChange={e => setAhead(e.target.checked ? 30 : 0)} /> Plan ahead</label>
        {sim.ahead > 0 && <select aria-label="Plan ahead by" value={sim.ahead} onChange={e => setAhead(+e.target.value)}>{AHEAD.map(v => <option key={v} value={v}>{v} min</option>)}</select>}
        <label><input type="checkbox" checked={demo} onChange={() => { setDemo(d => !d); change({}) }} /> Demo scenario</label>
        {selected && <button onClick={() => setSelected(null)}>{tc('clearZone', { z: zoneName(selected) })}</button>}
        <span className="grow" /><select aria-label={tc('language')} value={ccLang} onChange={e => chooseLang(e.target.value)}><option value="en">English</option><option value="kn">ಕನ್ನಡ</option></select>
      </header>
      {sim.ahead > 0 && <p className="notice">Planning ahead: at {fmt(sim.hour)} the plan moves drivers for demand from {fmt(sd.hour)} to {fmt(sd.hour + sim.windowH)}. Only moves with an estimated travel time of {sim.ahead} min or less are allowed. Assumption: drivers who are available at {fmt(sim.hour)} stay available until they arrive. Drivers on a trip or offline are not counted. {isLive ? `The forecast uses a separate model trained without lag inputs (${data.plan.forecast?.model}, error ${data.plan.forecast?.mae?.toFixed(2)} requests per 15 min per zone on held-out data), so no demand observed after ${fmt(sim.hour)} is used. Moves also stay within ${data.plan.max_distance_km?.toFixed(1)} km.` : `The mock forecast depends only on the clock time and the event schedule, so no demand observed after ${fmt(sim.hour)} is used.`}{!data.moves.length && ' No recommended move arrives in time for this window.'}</p>}
      {data.fleet && <p className="notice"><b>Demo scenario:</b> a simulated fleet of {data.fleet.length} drivers, seeded and kept in memory only. It is never saved to Supabase or any database, and it is not real driver data. Unmet requests in this window (estimate from the forecast): {unmet(before)} without repositioning, {unmet(after)} with it, same fleet.</p>}
      {isLive && data.event.replay_date && <p className="notice">Replay, not a live forecast: demand is predicted for {data.event.replay_date} using the real recorded demand just before the chosen time. "Events off" only switches the event inputs off. The recorded demand still contains any event's effect, so it is not a true no-event forecast.</p>}
      {error && <p className="notice bad">{tc('errLoad', { e: error })} <button onClick={() => setTick(n => n + 1)}>{tc('retry')}</button></p>}
      {page === 'Command Centre' && <CommandCentre cc={cc} />}
      {page === 'Driver Allocation' && <AllocationPage cc={cc} />}
      {page === 'Simulation' && <Simulation cc={cc} />}
      {page === 'Model Performance' && <ModelPerf />}
      {page === 'My drive' && me && <DriverHome c={c} />}
      {page === 'Earnings' && me && <Earnings c={c} />}
      {page === 'What-if' && me && <WhatIf c={c} />}
      {page === 'Profile' && me && <Profile c={c} />}
      {page === 'Dashboard' && <>
        <div className="metrics">{metrics.map(([l, v, c]) => <div key={l} className={`panel ${c ?? ''}`}><span>{l}</span><strong>{v}</strong></div>)}</div>
        {map}{recs}</>}
      {page === 'Live map' && <div className="full">{map}</div>}
      {page === 'Demand Forecast' && <Charts stats={stats} trends={{ normal: data.normal.trend, event: data.event.trend }} selected={selected} hour={data.sim.hour} />}
      {page === 'Events' && <Events events={base.events} zoneName={zoneName} scenario={sim.scenario}
        onJump={e => { change({ scenario: 'event', hour: Math.min(e.end, 23) }); setSelected(e.zone); setPage('Dashboard') }} />}
      {page === 'Drivers' && <Drivers drivers={drivers} zoneName={zoneName} />}
      {page === 'Repositioning' && recs}
      {page === 'Driver offers' && <DriverOffers moves={moves} drivers={drivers} zoneName={zoneName} onApprove={approve}
        onDecline={id => setDeclined(d => [...d, id])} />}
    </main>
  </div>
}
