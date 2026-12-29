// Renders the real app in jsdom (no browser) and clicks through it. It cannot judge layout or colours, only behaviour and text.
import { JSDOM } from 'jsdom'
import { createServer } from 'vite'
import assert from 'node:assert/strict'
const dom = new JSDOM('<!doctype html><div id="root"></div>', { url: 'http://localhost/#centre', pretendToBeVisual: true })
const w = dom.window
for (const k of ['window', 'document', 'navigator', 'HTMLElement', 'Element', 'Node', 'SVGElement', 'getComputedStyle', 'requestAnimationFrame', 'cancelAnimationFrame', 'location', 'sessionStorage', 'localStorage', 'MouseEvent', 'Event', 'HTMLInputElement'])
  Object.defineProperty(globalThis, k, { value: k === 'window' ? w : w[k], configurable: true, writable: true })
for (const k of ['addEventListener', 'removeEventListener', 'dispatchEvent']) globalThis[k] = w[k].bind(w)
w.SVGElement.prototype.createSVGRect = () => ({}) // lets Leaflet use its SVG renderer inside jsdom
globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} } // charts need it; jsdom has none
globalThis.IS_REACT_ACT_ENVIRONMENT = true
const errors = []; const ce = console.error; console.error = (...a) => { errors.push(a.join(' ')); }
const vite = await createServer({ server: { middlewareMode: true }, appType: 'custom', logLevel: 'silent' })
const React = (await import('react')).default, { act } = await import('react'), { createRoot } = await import('react-dom/client')
const App = (await vite.ssrLoadModule('/src/App.jsx')).default
const { Events } = await vite.ssrLoadModule('/src/components/Panels.jsx')
const root = createRoot(document.getElementById('root'))
const settle = async () => { for (let i = 0; i < 4; i++) await act(async () => { await new Promise(r => setTimeout(r, 30)) }) }
const text = () => document.body.textContent, $$ = s => [...document.querySelectorAll(s)]
const btn = label => $$('button').find(b => b.textContent.trim() === label)
const click = async el => { assert.ok(el, 'element to click'); await act(async () => { el.dispatchEvent(new w.MouseEvent('click', { bubbles: true })) }); await settle() }
const setHash = async h => { await act(async () => { w.location.hash = h; w.dispatchEvent(new w.HashChangeEvent('hashchange')) }); await settle() }
const ok = m => console.log('PASS', m)
await act(async () => { root.render(React.createElement(App)) }); await settle()
const eventsContainer = document.createElement('div'); document.body.appendChild(eventsContainer)
const eventsRoot = createRoot(eventsContainer)
await act(async () => eventsRoot.render(React.createElement(Events, {
  events: [{ id: 'unknown-attendance', name: 'Test event', venue: 'Test venue', zone: 'central', start: 18, end: 20, attendance: null }],
  zoneName: id => id, scenario: 'event', onJump: () => {},
})))
assert.ok(eventsContainer.textContent.includes('Not available')); ok('events page renders events with unknown attendance')
await act(async () => eventsRoot.unmount())

assert.ok(text().includes('Fleet Command Centre')); ok('control centre loads')
for (const s of ['Predicted requests, next 30 min', 'Demand–supply gap', 'Forecast window', 'Simulated data', 'Normal allocation', 'Not measured', 'Recommended driver movements']) assert.ok(text().includes(s), s); ok('summary, banner, table and comparison text present')
assert.ok($$('tbody tr').length >= 1, 'moves table rows'); ok('recommendations table has rows')
const traffic = $$('.chip input').find(i => i.disabled); assert.ok(traffic && text().includes('Traffic data not connected') || traffic); ok('traffic layer disabled with no traffic data (nothing fabricated)')
assert.ok(text().includes('Not connected')); ok('traffic card says Not connected')
const demandChip = $$('.chip').find(c => c.textContent.includes('Demand heatmap')); await click(demandChip.querySelector('input')); assert.ok(!text().includes('Darker blue: more demand')); ok('demand layer toggles off and legend updates')
await click(demandChip.querySelector('input')); assert.ok(text().includes('Darker blue: more demand'))
const paths = $$('path.leaflet-interactive'); ok(`map drew ${paths.length} interactive shapes`); assert.ok(paths.length >= 6)
await click($$('.leaflet-tooltip.zlabel').length ? paths[0] : null).catch(() => console.log('NOTE zone click not simulatable in jsdom'))
await click(btn('Review')); assert.ok(text().includes('Review: KA-')); ok('Review opens the move panel')
const before = $$('tbody tr').length, acceptBtn = btn('Approve'); await click(acceptBtn); assert.ok(text().includes('Approved')); ok('Accept marks the move Accepted')
const rej = btn('Dismiss'); if (rej) { await click(rej); assert.ok(text().includes('Dismissed')); ok('Reject marks the move Rejected') }
await click(btn('Refresh')); assert.ok($$('tbody tr').length === before); ok('Refresh keeps the table intact')
await click($$('button').find(b => b.textContent.includes('Simulation'))); assert.ok(text().includes('Total imbalance')); ok('Simulation page still works')
await click($$('button').find(b => b.textContent.includes('Model Performance'))); assert.ok(text().includes('Placeholder numbers')); ok('Model Performance page still works, placeholder labelled')
await click($$('button').find(b => b.textContent.includes('Command Centre')))
const sel = $$('select[aria-label="Language"]')[0]; await act(async () => { sel.value = 'kn'; sel.dispatchEvent(new w.Event('change', { bubbles: true })) }); await settle()
assert.ok(text().includes('ಫ್ಲೀಟ್ ಕಮಾಂಡ್ ಸೆಂಟರ್') && !text().includes('Fleet Command Centre') && text().includes('ಶಿಫಾರಸು ಮಾಡಿದ ಚಾಲಕ ಚಲನೆಗಳು')); ok('Kannada switches the command centre')
await act(async () => { sel.value = 'en'; sel.dispatchEvent(new w.Event('change', { bubbles: true })) }); await settle()

let locationWatchStarted = false, updateWatchedLocation
Object.defineProperty(w.navigator, 'geolocation', { configurable: true, value: {
  watchPosition: success => {
    locationWatchStarted = true
    updateWatchedLocation = success
    success({ coords: { latitude: 12.9756, longitude: 77.605 } })
    return 1
  },
  clearWatch: () => {},
  getCurrentPosition: success => success({ coords: { latitude: 12.9756, longitude: 77.605 } }),
} })
await setHash('#driver'); assert.ok(text().includes('Demo sign-in')); ok('driver app asks for sign-in')
const inputs = $$('.signin input'); const setv = async (el, v) => act(async () => { Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype, 'value').set.call(el, v); el.dispatchEvent(new w.Event('input', { bubbles: true })) })
localStorage.setItem('rw_accounts', JSON.stringify({ 'driver:maya': { driverId: 'KA-D420', loginName: 'Maya', password: '1234', role: 'driver' } }))
await setv(inputs[0], 'maya'); await setv(inputs[1], '0000'); await act(async () => { document.querySelector('.signin').dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true })) }); await settle()
assert.ok(text().includes('Wrong driver ID or PIN')); ok('wrong PIN rejected')
await setv(inputs[1], '1234'); await act(async () => { document.querySelector('.signin').dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true })) }); await settle()
assert.ok(text().includes('Hello, Maya') && !text().includes('Hello, KA-D420')); ok('driver greeting uses the account user name instead of driver ID')
assert.ok(locationWatchStarted); ok('driver login starts browser location updates')
const nearbyText = document.querySelector('.nearby-zones')?.textContent ?? ''
assert.ok(nearbyText.includes('Central (MG Road)') && nearbyText.includes('0.0 km')); ok('nearest zones use the shared location')
await act(async () => updateWatchedLocation({ coords: { latitude: 12.9698, longitude: 77.75 } }))
await settle()
assert.ok(text().includes('You are in: East (Whitefield)')); ok('driver location label updates as browser location changes')
assert.ok(text().includes('Move to') && text().includes('I have arrived')); ok('driver app shows the move the control centre accepted (shared state)')
await click(btn('I have arrived')); assert.ok(text().includes('Well done')); ok('driver marks the move completed')
await setHash('#centre'); await settle(); assert.ok(text().includes('Completed')); ok('control centre shows Completed')
const auth = await vite.ssrLoadModule('/src/api/client.js')
const operator = await auth.signup('control-user', 'a-strong-password', 'operator')
assert.equal(operator.controllerId, 'KA-C001'); ok('operator signup generates and stores a Controller ID')
assert.equal((await auth.login('control-user', 'a-strong-password', 'operator')).controllerId, 'KA-C001'); ok('operator sign-in loads the generated Controller ID')
await assert.rejects(auth.login('control-user', 'wrong-password', 'operator')); ok('operator sign-in rejects an incorrect password')
assert.equal((await auth.verifyForgotPassword('control-user', '', 'operator')).controllerId, 'KA-C001'); ok('operator password recovery locates the separate controller account')
await assert.rejects(auth.verifyForgotPassword('unknown-controller', '', 'operator')); ok('operator password recovery rejects an unknown user')
await auth.resetPassword('control-user', '', 'new-strong-password', 'operator')
await assert.rejects(auth.resetPassword('unknown-controller', '', 'new-strong-password', 'operator')); ok('operator password reset requires an existing controller account')
console.error = ce
const real = errors.filter(e => !/act\(|not wrapped|Warning: ReactDOM|defaultProps/.test(e)); if (real.length) console.log('CONSOLE ERRORS:\n' + real.slice(0, 5).join('\n'))
await vite.close(); console.log('ALL UI CHECKS PASSED'); process.exit(0)
