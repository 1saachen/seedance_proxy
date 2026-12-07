import assert from 'node:assert/strict';
import test from 'node:test';
import { keyCreateBody, keyUpdateBody } from '../src/key-options.js';
import { scheduleKeyExpiry } from '../src/active-keys.js';

const form = { name: ' Worker ', lifetime: 'permanent', customExpiry: '', scope: 'all', selected: [] };
const models = [{ id: 'glm-5.4', type: 'text' }];
const now = Date.parse('2026-12-07T10:00:00+08:00');
const payload = (changes) => keyCreateBody({ ...form, ...changes }, models, now);

test('expiry presets count from issuance and a custom Beijing time carries its offset', () => {
  assert.deepEqual(payload({}), { name: 'Worker' });
  for (const days of [7, 30, 90]) assert.deepEqual(payload({ lifetime: String(days) }), { name: 'Worker', expiresInDays: days });
  assert.deepEqual(payload({ lifetime: 'custom', customExpiry: '2026-12-07T10:01' }),
    { name: 'Worker', expiresAt: '2026-12-07T10:01:00+08:00' });
  for (const customExpiry of ['', '2026-12-07T10:00', '2027-02-30T12:00']) {
    assert.throws(() => payload({ lifetime: 'custom', customExpiry }));
  }
});

test('a restricted Key never falls back to all models on an empty or outdated selection', () => {
  assert.deepEqual(payload({ scope: 'selected', selected: ['glm-5.4'] }), { name: 'Worker', allowedModels: ['glm-5.4'] });
  for (const selected of [[], ['unknown'], ['glm-5.4', 'removed']]) {
    assert.throws(() => payload({ scope: 'selected', selected }));
  }
  assert.throws(() => payload({ name: '   ' }));
  assert.deepEqual(payload({ selected: ['glm-5.4'] }), { name: 'Worker' });
});

test('long expirations rearm past browser timer limits and can be cancelled', () => {
  let time = now, callback, timeout, done = 0;
  const clock = { Date: { now: () => time }, setTimeout(fn, ms) { callback = fn; timeout = ms; return 42; },
    clearTimeout(id) { assert.equal(id, 42); callback = null; } };
  const end = now + 90 * 86400_000;
  const stop = scheduleKeyExpiry(end, () => done++, clock);
  for (let i = 0; i < 3; i++) {
    assert.equal(timeout, 2 ** 31 - 1);
    time += timeout; callback(); assert.equal(done, 0);
  }
  assert.equal(timeout, end - time); time = end; callback(); assert.equal(done, 1);
  stop(); assert.equal(callback, null);
});

test('IP restrictions require a selection and editing only changes the chosen fields', () => {
  const formWithIps = { ...form, limitIp: true, ipText: '192.0.2.5，2001:db8::/32\n192.0.2.5' };
  const expected = ['192.0.2.5', '2001:db8::/32'];
  assert.deepEqual(payload(formWithIps), { name: 'Worker', ipAllowlist: expected });
  assert.throws(() => payload({ limitIp: true, ipText: ' , \n' }));
  assert.throws(() => payload({ limitIp: true, ipText: Array.from({length: 257}, (_, i) => 'entry' + i).join('\n') }));
  const key = { name: 'Worker', ipAllowlist: expected };
  assert.deepEqual(keyUpdateBody(formWithIps, key), {});
  assert.deepEqual(keyUpdateBody({ ...formWithIps, name: 'Staging' }, key), { name: 'Staging' });
  assert.deepEqual(keyUpdateBody({ ...formWithIps, limitIp: false }, key), { ipAllowlist: [] });
  assert.deepEqual(payload({ limitIp: false, ipText: 'previous value' }), { name: 'Worker' });
});
