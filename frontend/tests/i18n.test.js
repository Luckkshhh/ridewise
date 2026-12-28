import test from 'node:test'
import assert from 'node:assert/strict'
import { T, LANGS, makeT } from '../src/i18n.js'
import { level } from '../src/logic.js'
test('every language has every string and zone name', () => {
  for (const [l] of LANGS) {
    assert.deepEqual(Object.keys(T[l]).sort(), Object.keys(T.en).sort(), l)
    assert.deepEqual(Object.keys(T[l].zones).sort(), Object.keys(T.en.zones).sort(), l)
    assert.ok(Object.values(T[l]).every(v => v), l)
  }
})
test('placeholders survive translation and fill in', () => {
  for (const [l] of LANGS) { const s = makeT(l)('onWay', { z: 'ZZ', m: 12 }); assert.ok(s.includes('ZZ') && s.includes('12') && !s.includes('{'), l) }
})
test('demand levels', () => { assert.equal(level(10, 10), 'low'); assert.equal(level(20, 10), 'mod'); assert.equal(level(30, 10), 'high') })
