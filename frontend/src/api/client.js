// The only file that knows whether data is mock or from FastAPI.
import * as mock from './mock'
import { recommend } from '../logic'
const BASE = import.meta.env.VITE_API_URL
export const isLive = Boolean(BASE)
async function get(path, params) {
  const res = await fetch(`${BASE}${path}${params ? '?' + new URLSearchParams(params) : ''}`)
  if (!res.ok) throw new Error(`${path} returned ${res.status}`)
  return res.json()
}
export const getZones = async () => BASE ? get('/zones') : mock.zones
export const getEvents = async () => BASE ? get('/events') : mock.events
export const getDrivers = async () => BASE ? get('/drivers') : mock.drivers
export const getDashboard = async () => BASE ? get('/dashboard') : { model: 'Mock data (no model connected)' }
function nextLocalAccountId(prefix, ids) {
  const existing = new Set(ids.filter(Boolean).map(id => id.toUpperCase()))
  const pattern = new RegExp(`^${prefix}(\\d+)$`)
  const max = [...existing].reduce((n, id) => Math.max(n, Number(pattern.exec(id)?.[1] || 0)), 0)
  let next = max + 1
  while (existing.has(`${prefix}${String(next).padStart(3, '0')}`)) next++
  return `${prefix}${String(next).padStart(3, '0')}`
}

export async function login(loginName, password, role = 'driver') {
  if (!BASE) {
    const accounts = (() => { try { return JSON.parse(localStorage.getItem('rw_accounts')) || {} } catch { return {} } })()
    const key = `${role}:${loginName.trim().toLowerCase()}`
    if (accounts[key] && accounts[key].password === password) {
      const account = accounts[key]
      return role === 'operator'
        ? { controllerId: account.controllerId || account.driverId, loginName: account.loginName || loginName, role }
        : { driverId: account.driverId, loginName: account.loginName || loginName, role }
    }
    if (role === 'driver' && mock.drivers.some(d => d.id === loginName.trim().toUpperCase()) && password === '1234') {
      return { driverId: loginName.trim().toUpperCase(), loginName, role }
    }
    throw new Error('Invalid login name or password')
  }
  const res = await fetch(`${BASE}/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ loginName, password, pin: password, role }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new Error(err.detail || 'Invalid login name or password')
  }
  return res.json()
}
export async function signup(loginName, password, role = 'driver') {
  if (!BASE) {
    const accounts = (() => { try { return JSON.parse(localStorage.getItem('rw_accounts')) || {} } catch { return {} } })()
    const key = `${role}:${loginName.trim().toLowerCase()}`
    if (accounts[key]) throw new Error(`Login name '${loginName}' is already registered`)
    const storedIds = Object.values(accounts).map(account => role === 'operator'
      ? account.controllerId || (account.role === 'operator' ? account.driverId : null)
      : account.driverId)
    const id = nextLocalAccountId(role === 'operator' ? 'KA-C' : 'KA-D',
      role === 'operator' ? storedIds : [...mock.drivers.map(driver => driver.id), ...storedIds])
    accounts[key] = role === 'operator'
      ? { controllerId: id, loginName: loginName.trim(), password, role }
      : { driverId: id, loginName: loginName.trim(), password, role }
    try { localStorage.setItem('rw_accounts', JSON.stringify(accounts)) } catch {}
    return role === 'operator'
      ? { controllerId: id, loginName: loginName.trim(), role }
      : { driverId: id, loginName: loginName.trim(), role }
  }
  const res = await fetch(`${BASE}/signup`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ loginName, password, role }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new Error(err.detail || 'Sign up failed')
  }
  return res.json()
}
export async function verifyForgotPassword(loginName, driverId = '', role = 'driver') {
  if (!BASE) {
    if (role === 'operator') {
      const accounts = (() => { try { return JSON.parse(localStorage.getItem('rw_accounts')) || {} } catch { return {} } })()
      const account = accounts[`operator:${loginName.trim().toLowerCase()}`]
      if (account) return { controllerId: account.controllerId || account.driverId, loginName: account.loginName || loginName.trim(), role }
      throw new Error('User Name does not match a controller account')
    }
    const id = driverId.trim().toUpperCase()
    if (mock.drivers.some(d => d.id === id)) return { driverId: id, loginName: loginName.trim(), role: 'driver' }
    throw new Error('User Name and Driver ID do not match any account')
  }
  const res = await fetch(`${BASE}/forgot-password/verify`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ loginName, driverId: role === 'driver' ? driverId : undefined, role }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new Error(err.detail || (role === 'operator'
      ? 'User Name does not match a controller account'
      : 'User Name and Driver ID do not match any account'))
  }
  return res.json()
}
export async function resetPassword(loginName, driverId, newPassword, role = 'driver') {
  if (!BASE) {
    const accounts = (() => { try { return JSON.parse(localStorage.getItem('rw_accounts')) || {} } catch { return {} } })()
    const key = `${role}:${loginName.trim().toLowerCase()}`
    if (role === 'operator' && !accounts[key]) throw new Error('User Name does not match a controller account')
    if (accounts[key]) accounts[key].password = newPassword
    try { localStorage.setItem('rw_accounts', JSON.stringify(accounts)) } catch {}
    return { status: 'ok', message: 'Password updated successfully' }
  }
  const res = await fetch(`${BASE}/forgot-password/reset`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ loginName, driverId: role === 'driver' ? driverId : undefined, newPassword, role }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new Error(err.detail || (role === 'operator'
      ? 'User Name does not match a controller account'
      : 'Password reset failed'))
  }
  return res.json()
}
export const getResponses = async () => BASE ? get('/responses') : {}
export async function postResponse(id, body) {
  const res = await fetch(`${BASE}/responses/${id}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  if (!res.ok) throw new Error(`/responses returned ${res.status}`)
  return res.json()
}
// `ahead` (minutes, 15 or 30) and `demo` are only sent when switched on, so the normal request is unchanged.
const opts = ({ ahead, demo }) => ({ ...(ahead ? { ahead_minutes: ahead } : {}), ...(demo ? { demo: true } : {}) })
export async function predict({ hour, scenario, interval, ahead, demo }) {
  if (BASE) return get('/predict', { hour, scenario, interval, ...opts({ ahead, demo }) })
  const trend = []
  for (let h = 0; h < 24; h += interval / 60) trend.push({ hour: h, demand: mock.demandAt(h, scenario) })
  return { demand: mock.demandAt(hour, scenario), trend }
}
// Returns { moves, zones }. `zones` holds the backend's per-zone before/after numbers (null in mock mode).
// Mock: `drivers` replaces the mock fleet (demo scenario) and `ahead` (minutes) drops moves that cannot arrive in time.
// Live: the backend does both (`ahead_minutes`, `demo`). It builds the demo fleet in memory and returns it as `drivers`.
export async function reposition({ hour, scenario, ahead, demo, drivers }) {
  if (BASE) return get('/reposition/plan', { hour, scenario, ...opts({ ahead, demo }) })
  return { moves: recommend(mock.zones, drivers ?? mock.drivers, mock.demandAt(hour, scenario), ahead ? { maxTravelMin: ahead } : {}), zones: null }
}
export const getModelPerformance = async () => BASE ? get('/model-performance') : mock.modelPerformance()
