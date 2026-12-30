import test from 'node:test'
import assert from 'node:assert/strict'
import { CC, makeTC } from '../src/i18nCC.js'
const ph = s => (s.match(/\{\w+\}/g) || []).sort().join()
test('every control-centre string has English and Kannada with the same placeholders', () => {
  for (const [k, [en, kn]] of Object.entries(CC)) { assert.ok(en && kn, k); assert.equal(ph(en), ph(kn), k) }
})
test('fills placeholders and falls back to English', () => {
  assert.equal(makeTC('en')('mDriversVal', { a: 5, b: 2 }), '5 available · 2 busy'); assert.ok(makeTC('kn')('mDriversVal', { a: 5, b: 2 }).includes('5'))
  assert.equal(makeTC('hi')('refresh'), 'Refresh')
  assert.equal(makeTC('en')('mReqCap', { n: 18 }), 'All 18 zones'); assert.ok(makeTC('kn')('mReqCap', { n: 18 }).includes('18'))
})
