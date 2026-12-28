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
export async function login(loginName, password, role = 'driver') {
  if (!BASE) {
    const accounts = (() => { try { return JSON.parse(localStorage.getItem('rw_accounts')) || {} } catch { return {} } })()
    const key = `${role}:${loginName.trim().toLowerCase()}`
    if (accounts[key] && accounts[key].password === password) return { driverId: accounts[key].driverId, loginName, role }
    if (role === 'driver' && mock.drivers.some(d => d.id === loginName.trim().toUpperCase()) && password === '1234') {
      return { driverId: loginName.trim().toUpperCase(), loginName, role }
    }
    throw new Error('Invalid login name or password')
  }
  const res = await fetch(`${BASE}/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ loginName, driverId: loginName, password, pin: password, role }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new Error(err.detail || 'Invalid login name or password')
  }
  return res.json()
}
export async function signup(loginName, password, role = 'driver', driverId = '') {
  if (!BASE) {
    const accounts = (() => { try { return JSON.parse(localStorage.getItem('rw_accounts')) || {} } catch { return {} } })()
    const key = `${role}:${loginName.trim().toLowerCase()}`
    if (accounts[key]) throw new Error(`Login name '${loginName}' is already registered`)
    const id = (driverId || (role === 'operator' ? `OP-${loginName}` : loginName)).trim().toUpperCase()
    accounts[key] = { driverId: id, loginName: loginName.trim(), password, role }
    try { localStorage.setItem('rw_accounts', JSON.stringify(accounts)) } catch {}
    return { driverId: id, loginName: loginName.trim(), role }
  }
  const res = await fetch(`${BASE}/signup`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ loginName, password, role, driverId: driverId || undefined }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new Error(err.detail || 'Sign up failed')
  }
  return res.json()
}
export async function verifyForgotPassword(loginName, driverId) {
  if (!BASE) {
    const id = driverId.trim().toUpperCase()
    if (mock.drivers.some(d => d.id === id)) return { driverId: id, loginName: loginName.trim(), role: 'driver' }
    throw new Error('User Name and Driver ID do not match any account')
  }
  const res = await fetch(`${BASE}/forgot-password/verify`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ loginName, driverId }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new Error(err.detail || 'User Name and Driver ID do not match any account')
  }
  return res.json()
}
export async function resetPassword(loginName, driverId, newPassword) {
  if (!BASE) {
    const accounts = (() => { try { return JSON.parse(localStorage.getItem('rw_accounts')) || {} } catch { return {} } })()
    const key = `driver:${loginName.trim().toLowerCase()}`
    if (accounts[key]) {
      accounts[key].password = newPassword
      try { localStorage.setItem('rw_accounts', JSON.stringify(accounts)) } catch {}
    }
    return { status: 'ok', message: 'Password updated successfully' }
  }
  const res = await fetch(`${BASE}/forgot-password/reset`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ loginName, driverId, newPassword }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new Error(err.detail || 'Password reset failed')
  }
  return res.json()
}
export const getResponses = async () => BASE ? get('/responses') : {}
export async function postResponse(id, body) {
  const res = await fetch(`${BASE}/responses/${id}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  if (!res.ok) throw new Error(`/responses returned ${res.status}`)
  return res.json()
}
export async function predict({ hour, scenario, interval }) {
  if (BASE) return get('/predict', { hour, scenario, interval })
  const trend = []
  for (let h = 0; h < 24; h += interval / 60) trend.push({ hour: h, demand: mock.demandAt(h, scenario) })
  return { demand: mock.demandAt(hour, scenario), trend }
}
export async function reposition({ hour, scenario }) {
  if (BASE) return get('/reposition', { hour, scenario })
  return recommend(mock.zones, mock.drivers, mock.demandAt(hour, scenario))
}
export const getModelPerformance = async () => BASE ? get('/model-performance') : mock.modelPerformance()
