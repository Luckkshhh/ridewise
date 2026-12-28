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
export async function login(id, pin) {
  if (!BASE) { if (mock.drivers.some(d => d.id === id) && pin === '1234') return { driverId: id }; throw new Error('Invalid driver ID or PIN') }
  const res = await fetch(`${BASE}/login`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ driverId: id, pin }) })
  if (!res.ok) throw new Error('Invalid driver ID or PIN')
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
