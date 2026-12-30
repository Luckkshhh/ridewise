import { zoneLabel } from '../i18n'
import { fmt, req30 } from '../logic'
import FleetMap, { trafficColor } from './FleetMap'
import { ST, short } from './ZoneMap'
const sum = (a, f) => a.reduce((s, x) => s + f(x), 0), sg = n => (n > 0 ? '+' : '') + n, inr = n => '₹' + Math.round(n).toLocaleString('en-IN')
const SK = { pending: 'sPending', accepted: 'sAccepted', completed: 'sCompleted', declined: 'sDeclined' }

export default function CommandCentre({ cc }) {
  const { tc, lang, before: B, after: A, moves, status, sim, scenario, live, at, pending, fleet: drivers, traffic, events, selZone, selMove } = cc
  const Z = Object.fromEntries(B.map(z => [z.id, z])), zn = id => (Z[id] ? zoneLabel(lang, Z[id]) : id), zs = id => short(zn(id))
  const count = s => drivers.filter(d => d.status === s).length, c = k => moves.filter(m => status(m.driverId) === k).length
  const req = sum(B, req30), net = sum(B, z => z.available) - req, nShort = B.filter(z => z.status === 'shortage').length, nSpare = B.filter(z => z.status === 'surplus').length
  const tv = traffic ? Object.values(traffic).filter(Number.isFinite) : [], tavg = tv.length ? tv.reduce((a, b) => a + b, 0) / tv.length : null
  const tl = v => (v < 0.34 ? tc('trLow') : v < 0.67 ? tc('trMid') : tc('trHigh')), mins = m => m.travelMin ?? Math.round(m.km / 22 * 60)
  const km = sum(moves, m => m.km), cost = moves.length && moves.every(m => typeof m.cost === 'number') ? sum(moves, m => m.cost) : moves.length ? null : 0
  const sm = moves.find(m => m.driverId === selMove), zsel = Z[selZone]
  const stat = s => <span className={`badge st-${s}`}>{tc({ shortage: 'gShort', surplus: 'gSurplus', balanced: 'gBalanced' }[s])}</span>
  const uns = s => sum(s, z => Math.max(0, req30(z) - z.available)), util = s => { const cap = sum(s, z => z.available); return cap ? Math.round(100 * sum(s, z => Math.min(req30(z), z.available)) / cap) : 0 }
  const list = (ms, k) => Object.entries(ms.reduce((a, m) => ({ ...a, [m[k]]: (a[m[k]] ?? 0) + 1 }), {})).map(([id, n]) => tc(k === 'from' ? 'zdFrom' : 'zdTo', { n, z: zs(id) })).join(', ') || tc('zdNone')
  const alerts = [...events.filter(e => scenario === 'event' && sim.hour <= e.end + 1 && e.start - sim.hour <= 4).map(e => tc('evAlert', { e: e.name, v: e.venue, z: zs(e.zone), w: e.start > sim.hour ? tc('evStarts', { t: fmt(e.start) }) : tc('evEnds', { t: fmt(e.end) }) })),
    ...B.filter(z => z.status === 'shortage').map(z => tc('shortAlert', { z: short(zoneLabel(lang, z)), n: -z.gap }))]
  const strip = [[tc('mReq'), req, tc('mReqCap', { n: B.length })], [tc('mDrivers'), tc('mDriversVal', { a: count('available'), b: count('on trip') }), tc('mDriversCap', { o: count('offline') })],
    [tc('mGap'), net < 0 ? tc('mGapShort', { n: -net }) : tc('mGapSpare', { n: net }), tc('mGapCap', { s: nShort, p: nSpare })],
    [tc('mTraffic'), tavg == null ? tc('mTrafficNA') : tl(tavg), tavg == null ? tc('mTrafficCap') : tc('mTrafficAvg', { v: tavg.toFixed(2) })],
    [tc('mMoves'), moves.length, tc('mMovesCap', { a: c('accepted'), c: c('completed'), d: c('declined') })],
    [tc('mCost'), tc('mCostVal', { km: km.toFixed(0), c: cost == null ? tc('na') : inr(cost) }), tc('mCostCap', { m: moves.length ? Math.round(sum(moves, mins) / moves.length) : 0 })]]
  const rows = [[tc('cmpUnserved'), uns(B), uns(A)], [tc('cmpUtil'), util(B) + '%', util(A) + '%'], [tc('cmpDist'), '0 km', km.toFixed(1) + ' km'],
    [tc('cmpCost'), inr(0), cost == null ? tc('na') : inr(cost)], [tc('cmpWait'), tc('cmpNM'), tc('cmpNM')]]
  return <>
    <section className="panel banner"><span><b>{tc('window')}:</b> {fmt(sim.hour)} to {fmt(sim.hour + (sim.windowH ?? 0.5))}</span><span className={`badge ${scenario === 'event' ? 'high' : 'medium'}`}>{tc(scenario === 'event' ? 'scEvent' : 'scNormal')}</span>
      <span className="grow" />{pending && <span className="muted">{tc('updating')}</span>}<span className={`badge ${live ? 'high' : 'medium'}`}>{live ? tc('liveApi') : tc('simulated')}</span>
      <span className="muted">{tc('updated', { t: at.toLocaleTimeString() })}</span><button onClick={cc.onRefresh}>{tc('refresh')}</button></section>
    <section className="panel strip">{strip.map(([l, v, s]) => <div key={l}><span>{l}</span><strong className={typeof v === 'string' ? 'sm' : ''}>{v}</strong><small>{s}</small></div>)}</section>
    <div className="cc-grid">
      <FleetMap stats={B} moves={moves} drivers={drivers} traffic={traffic} selZone={selZone} selMove={selMove} onZone={cc.setSelZone} tc={tc} lang={lang} />
      <div className="side">
        {sm && <section className="panel"><div className="toolbar"><h2>{tc('rvTitle', { id: sm.driverId })}</h2><span className={`badge ${ST[status(sm.driverId)][1]}`}>{tc(SK[status(sm.driverId)])}</span></div>
          <dl className="kv"><div><dt>{tc('rvFrom')}</dt><dd>{zs(sm.from)}</dd></div><div><dt>{tc('rvTo')}</dt><dd>{zs(sm.to)}</dd></div><div><dt>{tc('cDemand')}</dt><dd>{Z[sm.to] ? req30(Z[sm.to]) : tc('na')}</dd></div>
            <div><dt>{tc('cTrip')}</dt><dd>{sm.km} km · {mins(sm)} min</dd></div><div><dt>{tc('cTraffic')}</dt><dd>{traffic?.[sm.to] != null ? tl(traffic[sm.to]) : tc('na')}</dd></div>
            <div><dt>{tc('cCost')}</dt><dd>{typeof sm.cost === 'number' ? inr(sm.cost) : tc('na')}</dd></div></dl>
          <p><b>{tc('rvWhy')}:</b> {sm.reason}</p></section>}
        <section className="panel">{zsel ? <><div className="toolbar"><h2>{short(zoneLabel(lang, zsel))}</h2>{stat(zsel.status)}</div>
          <dl className="kv"><div><dt>{tc('zdReq')}</dt><dd>{req30(zsel)}</dd></div><div><dt>{tc('zdCap')}</dt><dd>{zsel.available}</dd></div>
            <div><dt>{tc('zdBusy')}</dt><dd>{drivers.filter(d => d.zone === zsel.id && d.status === 'on trip').length}</dd></div><div><dt>{tc('zdGap')}</dt><dd>{sg(zsel.gap)}</dd></div>
            <div><dt>{tc('zdTraffic')}</dt><dd>{traffic?.[zsel.id] != null ? tl(traffic[zsel.id]) : tc('na')}</dd></div></dl>
          <p><b>{tc('zdIn')}:</b> {list(moves.filter(m => m.to === zsel.id), 'from')}. <b>{tc('zdOut')}:</b> {list(moves.filter(m => m.from === zsel.id), 'to')}.</p><small>{tc('zdFormula')}</small></> : <p>{tc('zdHint')}</p>}</section>
        <section className="panel"><h2>{tc('alertsTitle')}</h2>{alerts.length ? alerts.slice(0, 6).map((a, i) => <p key={i} className="alert">{a}</p>) : <p>{tc('noAlerts')}</p>}</section>
      </div></div>
    <section className="panel scroll"><h2>{tc('rTitle')} ({moves.length})</h2>
      {!moves.length ? <p>{tc('noMoves')}</p> : <div className="tall"><table><thead><tr><th>{tc('cDriver')}</th><th>{tc('cRoute')}</th><th>{tc('cDemand')}</th><th>{tc('cTrip')}</th><th>{tc('cTraffic')}</th><th>{tc('cCost')}</th><th>{tc('cStatus')}</th><th>{tc('cAct')}</th></tr></thead>
        <tbody>{moves.map(m => { const s = status(m.driverId)
          return <tr key={m.driverId} className={cc.selMove === m.driverId ? 'sel' : ''}><td>{m.driverId}</td><td>{zs(m.from)} → {zs(m.to)}<small className="r">{m.reason}</small></td>
            <td>{Z[m.to] ? req30(Z[m.to]) : '–'}</td><td>{m.km} km · {mins(m)} min</td>
            <td>{traffic?.[m.to] != null ? <span style={{ color: trafficColor(traffic[m.to]) }}>● {tl(traffic[m.to])}</span> : tc('na')}</td><td>{typeof m.cost === 'number' ? inr(m.cost) : tc('na')}</td>
            <td><span className={`badge ${ST[s][1]}`}>{tc(SK[s])}</span></td>
            <td className="acts"><button onClick={() => cc.setSelMove(m.driverId)}>{tc('aReview')}</button>
              {s === 'pending' && <><button className="primary" onClick={() => cc.onAccept(m)}>{tc('aAccept')}</button><button onClick={() => cc.onReject(m)}>{tc('aReject')}</button></>}</td></tr> })}</tbody></table></div>}
      <small>{live ? tc('liveNote') : tc('simNote')}</small></section>
    <section className="panel scroll"><h2>{tc('cmpTitle')}</h2><table><thead><tr><th>{tc('cmpMetric')}</th><th>{tc('cmpNormal')}</th><th>{tc('cmpRw')}</th></tr></thead>
      <tbody>{rows.map(([l, a, b]) => <tr key={l}><td>{l}</td><td>{a}</td><td><b>{b}</b></td></tr>)}</tbody></table><small>{tc('cmpNote')}</small></section>
  </>
}
