import assert from 'node:assert/strict';
import test from 'node:test';
import { AdminApiError, adminApi, adminErrorMessage } from '../src/admin-api.js';

test('admin calls stay separate from customer auth and write once with CSRF', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json({}));
  const csrfToken = 'fixture-csrf';
  const controller = new AbortController();

  await adminApi.me(controller.signal);
  await adminApi.login({ username: 'operator', password: 'fixture-password' });
  await adminApi.createProject({ email: 'qa@example.test', password: 'fixture-password' }, csrfToken);
  await adminApi.confirmStatement('project/fixture', '2026-10', '275.00', csrfToken);

  const requests = fetch.mock.calls.map(({ arguments: args }) => args);
  assert.deepEqual(requests.map(([path, options]) => [path, options.method]), [
    ['/api/admin/me', 'GET'],
    ['/api/admin/login', 'POST'],
    ['/api/admin/projects', 'POST'],
    ['/api/admin/projects/project%2Ffixture/statements/2026-10/confirm', 'POST'],
  ]);
  assert.equal(requests[0][1].signal, controller.signal);
  assert.deepEqual(JSON.parse(requests[3][1].body), { expectedPayableAmount: '275.00' });
  for (const [index, [, options]] of requests.entries()) {
    assert.equal(options.credentials, 'same-origin');
    assert.equal(options.cache, 'no-store');
    assert.equal(options.redirect, 'error');
    assert.equal(options.headers.Authorization, undefined);
    assert.equal(options.headers['X-CSRF-Token'], index < 2 ? undefined : csrfToken);
  }
});

test('changed statement amount is surfaced without replaying the confirmation', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () =>
    Response.json({ detail: { code: 'statement_amount_changed' } }, { status: 409 }),
  );

  await assert.rejects(adminApi.confirmStatement('project', '2026-10', '275.00', 'fixture-csrf'), (error) => {
    assert.ok(error instanceof AdminApiError);
    assert.equal(error.status, 409);
    assert.equal(error.code, 'statement_amount_changed');
    assert.match(adminErrorMessage(error), /刷新账单并重新核对/);
    return true;
  });
  assert.equal(fetch.mock.callCount(), 1);
});

test('admin Key limit updates send both limits to the scoped path with CSRF', async (t) => {
  const updated = {
    id: 'k_fixture', concurrencyLimit: null, rpmLimit: 45, requestsLastMinute: 11,
    activeTasks: 3, activeTextRequests: 2, activeImageRequests: 1, activeConcurrentRequests: 6,
  };
  const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json(updated));

  assert.deepEqual(await adminApi.updateKeyLimits('p/fixture', 'k/fixture', {
    concurrencyLimit: null, rpmLimit: 45,
  }, 'fixture-csrf'), updated);
  const [[path, options]] = fetch.mock.calls.map(({ arguments: args }) => args);
  assert.equal(path, '/api/admin/projects/p%2Ffixture/keys/k%2Ffixture/limits');
  assert.equal(options.method, 'PUT');
  assert.equal(options.headers['X-CSRF-Token'], 'fixture-csrf');
  assert.deepEqual(JSON.parse(options.body), { concurrencyLimit: null, rpmLimit: 45 });
});

test('administrator grants and revokes Seedance through the project entitlement endpoint', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async (_path, options) => Response.json(JSON.parse(options.body)));
  for (const enabled of [true, false]) {
    assert.deepEqual(await adminApi.updateModelAccess('p/fixture', enabled, 'fixture-csrf'), { seedanceEnabled: enabled });
  }
  for (const { arguments: [path, options] } of fetch.mock.calls) {
    assert.equal(path, '/api/admin/projects/p%2Ffixture/model-access');
    assert.equal(options.method, 'PUT');
    assert.equal(options.headers['X-CSRF-Token'], 'fixture-csrf');
    assert.equal(options.credentials, 'same-origin');
  }
});

test('project spend settings read and update individual controls without overwriting the other', async (t) => {
  const controller = new AbortController();
  const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json({
    monthlyBudget: '12.340001', paused: true, month: '2026-12', usedAmount: '2.000000',
    reservedAmount: '1.000000', unknownCount: 0,
  }));

  assert.equal((await adminApi.spendControls('p/fixture', controller.signal)).monthlyBudget, '12.340001');
  await adminApi.updateSpendControls('p/fixture', { monthlyBudget: '12.340001' }, 'fixture-csrf');
  await adminApi.updateSpendControls('p/fixture', { paused: true }, 'fixture-csrf');
  await adminApi.updateSpendControls('p/fixture', { monthlyBudget: null }, 'fixture-csrf');

  const calls = fetch.mock.calls.map(({ arguments: args }) => args);
  const [, read] = calls[0];
  assert.equal(read.method, 'GET');
  assert.equal(read.signal, controller.signal);
  assert.equal(read.headers['X-CSRF-Token'], undefined);
  for (const [path, options] of calls) {
    assert.equal(path, '/api/admin/projects/p%2Ffixture/spend-controls');
    assert.equal(options.credentials, 'same-origin');
    assert.equal(options.cache, 'no-store');
  }
  for (const [, options] of calls.slice(1)) {
    assert.equal(options.method, 'PATCH');
    assert.equal(options.headers['X-CSRF-Token'], 'fixture-csrf');
  }
  assert.deepEqual(calls.slice(1).map(([, options]) => JSON.parse(options.body)), [
    { monthlyBudget: '12.340001' }, { paused: true }, { monthlyBudget: null },
  ]);
});

test('official price import previews the scope, exact ratio and Beijing time and applies its token with CSRF', async (t) => {
  const preview = { effectiveAt: '2026-11-28T16:00:00Z', kind: 'all', payableBps: 5000, previewToken: 'fixture-preview-token' };
  const applied = { createdCount: 28, skippedCount: 0 };
  const controller = new AbortController();
  const fetch = t.mock.method(globalThis, 'fetch', async (_path, { method }) =>
    Response.json(method === 'GET' ? preview : applied),
  );

  const selection = await adminApi.previewVolcenginePrices('2026-11-29T00:00+08:00', { kind: 'all', payableBps: 5000 }, controller.signal);
  assert.deepEqual(selection, preview);
  assert.deepEqual(await adminApi.applyVolcenginePrices(selection, 'fixture-csrf'), applied);

  const [[previewPath, read], [applyPath, write]] = fetch.mock.calls.map(({ arguments: args }) => args);
  assert.equal(
    previewPath,
    '/api/admin/prices/volcengine/preview?effectiveAt=2026-11-29T00%3A00%2B08%3A00&kind=all&payableBps=5000',
  );
  assert.equal(read.signal, controller.signal);
  assert.equal(read.headers['X-CSRF-Token'], undefined);
  assert.equal(applyPath, '/api/admin/prices/volcengine/apply');
  assert.equal(write.method, 'POST');
  assert.equal(write.headers['X-CSRF-Token'], 'fixture-csrf');
  assert.deepEqual(JSON.parse(write.body), preview);
});

test('a stale official price preview requires a fresh review and does not replay writes', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () =>
    Response.json({ detail: { code: 'official_price_preview_stale' } }, { status: 409 }),
  );
  await assert.rejects(
    adminApi.applyVolcenginePrices({ effectiveAt: '2026-12-01T00:00:00Z', previewToken: 'stale' }, 'fixture-csrf'),
    (error) => {
      assert.equal(error.status, 409);
      assert.match(adminErrorMessage(error), /刷新预览后重新核对/);
      return true;
    },
  );
  assert.equal(fetch.mock.callCount(), 1);
});

test('administrator can read the catalog and preview and apply prices for just one model', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json({}));
  const signal = new AbortController().signal;
  const model = { kind: 'image', upstreamModel: 'example-model', payableBps: 6500 };
  const effectiveAt = '2026-12-02T08:00:00+08:00';
  const confirmation = { ...model, effectiveAt, previewToken: 'fixture-preview-token' };
  await adminApi.priceCatalog(signal);
  await adminApi.previewVolcenginePrices(effectiveAt, model, signal);
  await adminApi.applyVolcenginePrices(confirmation, 'fixture-csrf');

  const [[catalogPath, read], [previewPath], [applyPath, write]] = fetch.mock.calls.map(call => call.arguments);
  assert.equal(catalogPath, '/api/admin/prices/catalog');
  assert.equal(read.method, 'GET');
  assert.equal(read.signal, signal);
  assert.equal(read.credentials, 'same-origin');
  const query = new URL(previewPath, 'https://example.test').searchParams;
  assert.deepEqual(Object.fromEntries(query), { effectiveAt, ...model, payableBps: '6500' });
  assert.equal(applyPath, '/api/admin/prices/volcengine/apply');
  assert.equal(write.headers['X-CSRF-Token'], 'fixture-csrf');
  assert.deepEqual(JSON.parse(write.body), confirmation);
});

test('admin reads model prices by modality and writes nonvideo meter prices with CSRF', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json({}));
  const price = {
    kind: 'image', upstreamModel: 'test-model', meter: 'image', effectiveAt: '2026-12-01T08:00:00Z',
    unitPrice: '0.145', source: 'fixture',
  };
  await adminApi.prices('image', 2);
  await adminApi.createGeneralPrice(price, 'fixture-csrf');

  const [[listPath, list], [createPath, create]] = fetch.mock.calls.map(({ arguments: args }) => args);
  assert.equal(listPath, '/api/admin/prices?kind=image&page=2&pageSize=25');
  assert.equal(list.method, 'GET');
  assert.equal(createPath, '/api/admin/prices/general');
  assert.equal(create.method, 'POST');
  assert.equal(create.headers['X-CSRF-Token'], 'fixture-csrf');
  assert.deepEqual(JSON.parse(create.body), price);
});
