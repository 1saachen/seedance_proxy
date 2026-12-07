import assert from 'node:assert/strict';
import test from 'node:test';
import { activeKeyList } from '../src/active-keys.js';

const now = Date.parse('2026-12-07T09:00:00+08:00');
const permanent = { id: 'long-term', status: 'active', expiresAt: null };
const temporary = (id, offset) => ({ id, status: 'active', expiresAt: new Date(now + offset).toISOString() });

test('the key list keeps usable keys in order and leaves historical records intact', () => {
  const later = temporary('later', 60_000);
  const sooner = temporary('sooner', 5_000);
  const records = [
    { ...later, id: 'deleted', status: 'revoked' },
    later, permanent, temporary('already-due', -1), sooner,
    { ...permanent, status: 'expired' },
    { ...permanent, id: 'unknown-status', status: 'unknown' },
    { ...permanent, id: 'invalid-expiry', expiresAt: 'invalid' },
  ];
  const original = structuredClone(records);
  assert.deepEqual(activeKeyList(records, now), { keys: [later, permanent, sooner], nextExpiry: now + 5_000 });
  assert.deepEqual(records, original);
});

test('temporary keys disappear at their exact expiry and the next expiry is rescheduled', () => {
  const first = temporary('first', 1_000);
  const second = temporary('second', 2_000);
  const records = [first, second];
  assert.deepEqual(activeKeyList(records, now + 999), { keys: records, nextExpiry: now + 1_000 });
  assert.deepEqual(activeKeyList(records, now + 1_000), { keys: [second], nextExpiry: now + 2_000 });
  assert.deepEqual(activeKeyList(records, now + 2_000), { keys: [], nextExpiry: null });
  assert.deepEqual(activeKeyList([permanent], now), { keys: [permanent], nextExpiry: null });
});
