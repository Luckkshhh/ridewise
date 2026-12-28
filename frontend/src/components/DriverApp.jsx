import { useState } from 'react'
import { MapContainer, TileLayer, Polygon, Polyline, CircleMarker, Tooltip } from 'react-leaflet'
import { LANGS, makeT, zoneLabel } from '../i18n'
import { level } from '../logic'
import { demandIn } from '../profit'
import { req30 } from '../logic'
import { spotFor, navUrl, hs } from '../hotspots'
import { zonePolygon, ROUTE } from './ZoneMap'
const NAMES = ['Ravi', 'Suresh', 'Manjunath', 'Kiran', 'Prakash', 'Mahesh', 'Anil', 'Naveen']
const LV = { low: '#9AA7B8', mod: '#E3A33B', high: '#2E9E6B' }
const TABS = [['home', 'tHome'], ['map', 'tMap'], ['profile', 'tProfile']]

export function SignIn({ lang, setLang, hint, onSignIn }) {
  const t = makeT(lang), [id, setId] = useState(''), [pin, setPin] = useState(''), [bad, setBad] = useState(false), [busy, setBusy] = useState(false)
  const submit = e => { e.preventDefault(); setBusy(true); setBad(false); onSignIn(id.trim().toUpperCase(), pin.trim()).catch(() => setBad(true)).finally(() => setBusy(false)) }
  return <div className="driver" lang={lang}>
    <header className="dhead"><b className="brand"><i className="logo">R</i>RideWise</b>
      <select aria-label={t('language')} value={lang} onChange={e => setLang(e.target.value)}>{LANGS.map(([k, n]) => <option key={k} value={k}>{n}</option>)}</select></header>
    <section className="panel"><h2 className="big">{t('signIn')}</h2>
      <form onSubmit={submit} className="signin">
        <label>{t('driverId')}<input type="text" value={id} onChange={e => setId(e.target.value)} autoCapitalize="characters" autoComplete="username" required /></label>
        <label>{t('pin')}<input type="password" inputMode="numeric" value={pin} onChange={e => setPin(e.target.value)} autoComplete="current-password" required /></label>
        {bad && <p className="notice bad" role="alert">{t('badLogin')}</p>}
        <button className="primary lg" disabled={busy}>{t('signInBtn')}</button></form>
      <small>{t('demoNote', { id: hint })}</small></section>
  </div>
}
export default function DriverApp({ lang, setLang, c }) {
  const [tab, setTab] = useState('home'), [online, setOnline] = useState(c.orig.status !== 'offline')
  const t = makeT(lang), { me, orig, mv, status, stats, trend, sim, driverIds, moveIds, setDriverId, zones, live } = c
  const zl = z => zoneLabel(lang, z), here = stats.find(z => z.id === orig.zone), dest = mv && zones.find(z => z.id === mv.to)
  const lv = (z, h) => level(demandIn(trend, z.id, sim.hour + h, z.demand), z.available)
  const mins = mv ? (mv.travelMin ?? Math.round(mv.km / 22 * 60)) : 0, name = NAMES[[...me.id].reduce((a, ch) => a + ch.charCodeAt(0), 0) % NAMES.length]
  const spot = dest && spotFor(dest.id, stats, orig), dz = dest && stats.find(z => z.id === dest.id)
  const rec = !online ? <p>{t('offMsg')}</p> : mv ? <>
    <p className="muted">{hs(lang, 'spot')}</p><h2 className="big">{t('moveTo', { z: spot?.name ?? zl(dest) })}</h2>
    <div className="chips">{[[t('distance'), `${mv.km} ${t('km')}`], [t('time'), `${mins} ${t('min')}`], [`${zl(dest).split(' (')[0]}: ${hs(lang, 'req')}`, req30(dz)], [hs(lang, 'cost'), typeof mv.cost === 'number' ? `₹${mv.cost}` : hs(lang, 'na')], [hs(lang, 'traffic'), hs(lang, 'na')]].map(([k, v]) => <div key={k}><span>{k}</span><b>{v}</b></div>)}</div>
    <p><b>{hs(lang, 'why')}:</b> {hs(lang, 'whyText', { z: zl(dest).split(' (')[0], n: Math.max(0, -dz.gap) })}</p>
    {status === 'pending' && <><div className="btns"><button className="primary lg" onClick={c.onAccept}>{t('accept')}</button><button className="lg" onClick={c.onDecline}>{t('decline')}</button></div><small>{hs(lang, 'note')}</small></>}
    {status === 'accepted' && <div className="btns"><a className="switch" href={navUrl(spot ?? dest)} target="_blank" rel="noreferrer">{hs(lang, 'nav')}</a><button className="primary lg" onClick={c.onArrive}>{t('arrived')}</button><button className="lg" onClick={c.onUndo}>{t('undo')}</button></div>}
    {status === 'declined' && <button className="lg" onClick={c.onUndo}>{t('undo')}</button>}
    {status === 'completed' && <p className="pos">{t('doneMsg', { z: spot?.name ?? zl(dest) })}</p>}
  </> : <><h2 className="big">{t('stay')}</h2><p>{t('stayWhy')}</p></>
  return <div className="driver" lang={lang}>
    <header className="dhead"><b className="brand"><i className="logo">R</i>RideWise</b><button aria-pressed={online} className={online ? 'primary' : ''} onClick={() => setOnline(o => !o)}>{online ? t('online') : t('offline')}</button></header>
    {tab === 'home' && <><p className="muted">{t('hello', { n: name })} · {t('here')}: {zl(here)} {!live && <span className="badge medium">{t('demo')}</span>}</p>
      <section className="panel rec">{rec}</section></>}
    {tab === 'map' && <section className="panel"><MapContainer key={me.id + lang + (mv?.to ?? '')} className="map small" scrollWheelZoom={false} bounds={stats.flatMap(zonePolygon)}>
      <TileLayer url="https://tile.openstreetmap.org/{z}/{x}/{y}.png" attribution="&copy; OpenStreetMap contributors" />
      {stats.map(z => <Polygon key={z.id} positions={zonePolygon(z)} pathOptions={{ color: LV[lv(z, 0)], fillColor: LV[lv(z, 0)], weight: z.id === here.id || z.id === dest?.id ? 4 : 1, fillOpacity: 0.25 }}>
        <Tooltip permanent direction="center" className="zlabel">{zl(z).split(' (')[0]}<small>{t(lv(z, 0))}</small></Tooltip></Polygon>)}
      {online && dest && <Polyline positions={[[orig.lat, orig.lng], [dest.lat, dest.lng]]} pathOptions={{ color: ROUTE, weight: 4, dashArray: '2 8' }} />}
      <CircleMarker center={[orig.lat, orig.lng]} radius={8} pathOptions={{ color: '#fff', weight: 3, fillColor: ROUTE, fillOpacity: 1 }}><Tooltip permanent direction="bottom">{t('you')}</Tooltip></CircleMarker>
    </MapContainer></section>}
    {tab === 'profile' && <section className="panel"><h2 className="big">{name}</h2><p className="muted">{me.id}</p><p>{zl(here)}</p>
      <h3>{t('language')}</h3><div className="btns">{LANGS.map(([k, n]) => <button key={k} className={k === lang ? 'primary' : ''} onClick={() => setLang(k)}>{n}</button>)}</div>
      <div className="mt"><button className="lg" onClick={c.onLogout}>{t('logout')}</button></div></section>}
    <a className="switch" href="#centre">{t('centre')}</a>
    <nav className="tabs">{TABS.map(([k, l]) => <button key={k} className={tab === k ? 'on' : ''} onClick={() => setTab(k)}>{t(l)}</button>)}</nav>
  </div>
}
