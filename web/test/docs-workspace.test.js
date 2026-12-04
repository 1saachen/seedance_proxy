import assert from 'node:assert/strict';
import test from 'node:test';
import { setImmediate } from 'node:timers/promises';

test('the public manual links back to an active workspace and rechecks the session on return', async (t) => {
  const link = { textContent: '工作台' };
  const browser = new EventTarget();
  globalThis.document = { querySelector: () => link };
  globalThis.window = browser;
  t.after(() => {
    delete globalThis.document;
    delete globalThis.window;
  });

  let status = 200;
  t.mock.method(globalThis, 'fetch', async (url) => {
    assert.equal(url, '/api/customer/me');
    return Response.json({}, { status });
  });
  await import('../src/docs-workspace.js');
  await setImmediate();
  assert.equal(link.textContent, '返回工作台');

  status = 401;
  browser.dispatchEvent(new Event('focus'));
  await setImmediate();
  assert.equal(link.textContent, '登录工作台');

  status = 200;
  browser.dispatchEvent(Object.assign(new Event('pageshow'), { persisted: true }));
  await setImmediate();
  assert.equal(link.textContent, '返回工作台');

  status = 503;
  browser.dispatchEvent(new Event('focus'));
  await setImmediate();
  assert.equal(link.textContent, '工作台');
});
