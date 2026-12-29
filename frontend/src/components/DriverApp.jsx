import { useState } from 'react'
import { MapContainer, TileLayer, Polygon, Polyline, CircleMarker, Tooltip } from 'react-leaflet'
import { verifyForgotPassword, resetPassword } from '../api/client'
import { LANGS, makeT, zoneLabel } from '../i18n'
import { level } from '../logic'
import { demandIn } from '../profit'
import { req30 } from '../logic'
import { spotFor, navUrl, hs } from '../hotspots'
import { zonePolygon, ROUTE } from './ZoneMap'
const LV = { low: '#9AA7B8', mod: '#E3A33B', high: '#2E9E6B' }
const TABS = [['home', 'tHome'], ['map', 'tMap'], ['profile', 'tProfile']]

function PasswordInput({ id, label, value, onChange, autoComplete, minLength, placeholder }) {
  const [visible, setVisible] = useState(false)

  return <label>{label}<span className="password-input">
    <input id={id} type={visible ? 'text' : 'password'} value={value} onChange={onChange} autoComplete={autoComplete} minLength={minLength} placeholder={placeholder} required />
    <button type="button" className="password-toggle" aria-label={visible ? 'Hide password' : 'Show password'} aria-pressed={visible} onClick={() => setVisible(v => !v)}>
      <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        {visible
          ? <><path d="M3 3l18 18" /><path d="M10.6 10.6a2 2 0 002.8 2.8" /><path d="M9.9 5.2A10.8 10.8 0 0112 5c5 0 9 4 10 7a11.8 11.8 0 01-3.1 4.5" /><path d="M6.2 6.2A12.4 12.4 0 002 12c1 3 5 7 10 7 1 0 2-.2 2.9-.5" /></>
          : <><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z" /><circle cx="12" cy="12" r="3" /></>}
      </svg>
    </button>
  </span></label>
}

export function SignIn({ lang, setLang, hint, role = 'driver', onSignIn, onSignUp }) {
  const t = makeT(lang)
  const [mode, setMode] = useState('signin')
  const [loginName, setLoginName] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [resetDriverId, setResetDriverId] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmNewPassword, setConfirmNewPassword] = useState('')
  const [verified, setVerified] = useState(false)
  const [msg, setMsg] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)

  const isSignUp = mode === 'signup'
  const isForgot = mode === 'forgot'
  const title = isForgot
    ? 'Forgot password'
    : role === 'operator'
      ? (isSignUp ? 'Control Centre Sign up' : 'Control Centre Sign in')
      : (isSignUp ? 'Driver Sign up' : 'Driver Sign in')

  const switchMode = next => {
    setMode(next)
    setErr('')
    setMsg('')
    setVerified(false)
    setPassword('')
    setConfirmPassword('')
    setNewPassword('')
    setConfirmNewPassword('')
  }

  const submitAuth = e => {
    e.preventDefault()
    setErr('')
    setMsg('')
    if (isSignUp && password.trim().length < 8) {
      setErr('Password must be at least 8 characters')
      return
    }
    if (isSignUp && password !== confirmPassword) {
      setErr('Passwords do not match')
      return
    }
    setBusy(true)
    const fn = isSignUp
      ? onSignUp(loginName.trim(), password.trim(), role)
      : onSignIn(loginName.trim(), password.trim(), role)
    fn.catch(ex => setErr(ex?.message || t('badLogin'))).finally(() => setBusy(false))
  }

  const submitVerify = e => {
    e.preventDefault()
    setErr('')
    setMsg('')
    setBusy(true)
    verifyForgotPassword(loginName.trim(), resetDriverId.trim())
      .then(() => { setVerified(true); setMsg('Driver verified. Enter your new password.') })
      .catch(ex => setErr(ex?.message || 'Verification failed'))
      .finally(() => setBusy(false))
  }

  const submitReset = e => {
    e.preventDefault()
    setErr('')
    setMsg('')
    if (newPassword !== confirmNewPassword) {
      setErr('New passwords do not match')
      return
    }
    setBusy(true)
    resetPassword(loginName.trim(), resetDriverId.trim(), newPassword.trim())
      .then(() => {
        switchMode('signin')
        setMsg('Password updated. You can now sign in.')
      })
      .catch(ex => setErr(ex?.message || 'Password reset failed'))
      .finally(() => setBusy(false))
  }

  return <div className="driver" lang={lang}>
    <header className="dhead"><b className="brand"><i className="logo">R</i>RideWise</b>
      <select aria-label={t('language')} value={lang} onChange={e => setLang(e.target.value)}>{LANGS.map(([k, n]) => <option key={k} value={k}>{n}</option>)}</select></header>
    <section className="panel"><h2 className="big">{title}</h2>
      {!isForgot && (
        <div className="seg" style={{ marginBottom: 12 }}>
          <button type="button" className={!isSignUp ? 'on' : ''} onClick={() => switchMode('signin')}>Sign in</button>
          <button type="button" className={isSignUp ? 'on' : ''} onClick={() => switchMode('signup')}>Sign up</button>
        </div>
      )}

      {!isForgot && (
        <form onSubmit={submitAuth} className="signin">
          <label>User Name<input type="text" value={loginName} onChange={e => setLoginName(e.target.value)} autoComplete="username" placeholder="Enter your user name" required /></label>
          <PasswordInput id="auth-password" label="Password" value={password} onChange={e => setPassword(e.target.value)} autoComplete={isSignUp ? 'new-password' : 'current-password'} minLength={isSignUp ? 8 : undefined} placeholder="Enter your password" />
          {isSignUp && (
            <PasswordInput id="confirm-password" label="Confirm password" value={confirmPassword} onChange={e => setConfirmPassword(e.target.value)} autoComplete="new-password" placeholder="confirm your password" />
          )}
          {msg && <p className="notice ok" role="status">{msg}</p>}
          {err && <p className="notice bad" role="alert">{err}</p>}
          <button className="primary lg" disabled={busy}>{isSignUp ? 'Create account' : t('signInBtn')}</button>
        </form>
      )}

      {!isForgot && !isSignUp && (
        <div style={{ marginTop: 10 }}>
          <button type="button" className="switch" onClick={() => switchMode('forgot')}>Forgot password?</button>
        </div>
      )}

      {isForgot && !verified && (
        <form onSubmit={submitVerify} className="signin">
          <label>User Name<input type="text" value={loginName} onChange={e => setLoginName(e.target.value)} autoComplete="username" placeholder="Enter your user name" required /></label>
          <label>Driver ID<input type="text" value={resetDriverId} onChange={e => setResetDriverId(e.target.value)} autoCapitalize="characters" placeholder={hint} required /></label>
          {err && <p className="notice bad" role="alert">{err}</p>}
          <button className="primary lg" disabled={busy}>Verify Driver ID</button>
          <button type="button" className="lg" onClick={() => switchMode('signin')}>Back to Sign in</button>
        </form>
      )}

      {isForgot && verified && (
        <form onSubmit={submitReset} className="signin">
          {msg && <p className="notice ok" role="status">{msg}</p>}
          <PasswordInput label="New password" value={newPassword} onChange={e => setNewPassword(e.target.value)} autoComplete="new-password" placeholder="Enter your password" />
          <PasswordInput label="Confirm new password" value={confirmNewPassword} onChange={e => setConfirmNewPassword(e.target.value)} autoComplete="new-password" placeholder="confirm your password" />
          {err && <p className="notice bad" role="alert">{err}</p>}
          <button className="primary lg" disabled={busy}>Update password</button>
          <button type="button" className="lg" onClick={() => switchMode('signin')}>Back to Sign in</button>
        </form>
      )}

    </section>
  </div>
}
export default function DriverApp({ lang, setLang, c }) {
  const [tab, setTab] = useState('home'), [online, setOnline] = useState(c.orig.status !== 'offline')
  const t = makeT(lang), { me, orig, mv, status, stats, trend, sim, driverIds, moveIds, setDriverId, zones, live } = c
  const zl = z => zoneLabel(lang, z), here = stats.find(z => z.id === orig.zone), dest = mv && zones.find(z => z.id === mv.to)
  const lv = (z, h) => level(demandIn(trend, z.id, sim.hour + h, z.demand), z.available)
  const mins = mv ? (mv.travelMin ?? Math.round(mv.km / 22 * 60)) : 0, name = c.name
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
  // A new account has no vehicle record yet: never show another driver's location or suggestions.
  if (!c.linked) return <div className="driver" lang={lang}><section className="panel"><h2 className="big">{t('hello', { n: name })}</h2><p className="muted">{c.account}</p>
    <p>{lang === 'kn' ? 'ನಿಮ್ಮ ಖಾತೆ ಇನ್ನೂ ವಾಹನಕ್ಕೆ ಲಿಂಕ್ ಆಗಿಲ್ಲ. ನಿಮ್ಮ ಆಪರೇಟರ್ ಅನ್ನು ಸಂಪರ್ಕಿಸಿ.' : 'Your account is not linked to a vehicle yet. Ask your operator to add your driver ID.'}</p>
    <button className="lg" onClick={c.onLogout}>{t('logout')}</button></section></div>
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
