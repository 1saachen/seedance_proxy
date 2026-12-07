import assert from 'node:assert/strict';
import test from 'node:test';
import { ApiError, customerApi } from '../src/api.js';

const json = (value, status = 200) => Response.json(value, { status });

test('experience estimates and per-call charges use the customer session independently of inference keys', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => json({}));
  const { signal } = new AbortController();
  const inputs = { modality: 'image', model: 'doubao-seedream-5.5', size: '1024x1024', inputImages: 1 };
  await customerApi.priceEstimate(inputs, 'fixture-csrf', signal);
  await customerApi.callCharge('fixture/call', signal);
  const [[estimatePath, estimate], [chargePath, charge]] = fetch.mock.calls.map(({ arguments: args }) => args);
  assert.equal(estimatePath, '/api/customer/price-estimate');
  assert.equal(estimate.method, 'POST');
  assert.equal(estimate.headers['X-CSRF-Token'], 'fixture-csrf');
  assert.deepEqual(JSON.parse(estimate.body), inputs);
  assert.equal(chargePath, '/api/customer/usage/calls/fixture%2Fcall/charge');
  assert.equal(charge.method, 'GET');
  for (const options of [estimate, charge]) {
    assert.equal(options.credentials, 'same-origin');
    assert.equal(options.cache, 'no-store');
    assert.equal(options.headers.Authorization, undefined);
    assert.equal(options.signal, signal);
  }
});

test('wallet top-ups reuse the request id on retries and scope checkout and status checks to the session', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => json({}));
  const { signal } = new AbortController();
  const requestId = '63e1252c-f477-4c0e-bc3d-ebaa35ed530c';
  await customerApi.wallet(signal);
  await customerApi.createTopup(5000, requestId, 'csrf-fixture', signal);
  await customerApi.createTopup(5000, requestId, 'csrf-fixture', signal);
  await customerApi.refreshTopup('order/1', 'csrf-fixture', signal);

  const calls = fetch.mock.calls.map(({ arguments: args }) => args);
  assert.deepEqual(calls.map(([path, options]) => [path, options.method]), [
    ['/api/customer/wallet', 'GET'],
    ['/api/customer/wallet/topups', 'POST'],
    ['/api/customer/wallet/topups', 'POST'],
    ['/api/customer/wallet/topups/order%2F1/refresh', 'POST'],
  ]);
  for (const [, options] of calls) {
    assert.equal(options.credentials, 'same-origin');
    assert.equal(options.cache, 'no-store');
    assert.equal(options.signal, signal);
    assert.equal(options.headers.Authorization, undefined);
    assert.equal(options.headers['X-CSRF-Token'], options.method === 'POST' ? 'csrf-fixture' : undefined);
  }
  assert.deepEqual(JSON.parse(calls[1][1].body), { amountFen: 5000, requestId });
  assert.equal(calls[2][1].body, calls[1][1].body);
  assert.equal(calls[3][1].body, undefined);
});

test('customer read requests use same-origin cookies, no browser caching and explicit usage month', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => json({}));
  const controller = new AbortController();
  await customerApi.me(controller.signal);
  await customerApi.keys(controller.signal);
  await customerApi.prices(controller.signal);
  await customerApi.usage('2026-11', controller.signal);

  assert.deepEqual(
    fetch.mock.calls.map(({ arguments: [path] }) => path),
    ['/api/customer/me', '/api/customer/keys', '/api/customer/prices', '/api/customer/usage?month=2026-11'],
  );
  for (const {
    arguments: [, options],
  } of fetch.mock.calls) {
    assert.equal(options.method, 'GET');
    assert.equal(options.credentials, 'same-origin');
    assert.equal(options.cache, 'no-store');
    assert.equal(options.signal, controller.signal);
    assert.equal(options.headers['X-CSRF-Token'], undefined);
    assert.equal(options.headers.Authorization, undefined);
  }
});

test('usage requests opt into the overview trend and paginate details by the clicked day', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => json({}));
  const controller = new AbortController();

  await customerApi.usage('2026-12', controller.signal, { includeTrend: true, pageSize: 1 });
  await customerApi.usage('2026-11', controller.signal, { day: '2026-11-30', page: 2, pageSize: 50 });
  await customerApi.usage('2026-12', controller.signal, { day: null, page: 1, pageSize: 50 });

  assert.deepEqual(
    fetch.mock.calls.map(({ arguments: [path] }) => path),
    [
      '/api/customer/usage?month=2026-12&pageSize=1&includeTrend=true',
      '/api/customer/usage?month=2026-11&day=2026-11-30&page=2&pageSize=50',
      '/api/customer/usage?month=2026-12&page=1&pageSize=50',
    ],
  );
});

test('filtered usage and CSV use the same customer-scoped filters and only the report is paginated', async (t) => {
  const fixture = new TextEncoder().encode('\uFEFFdate,model\n2026-11-01,doubao\n');
  const fetch = t.mock.method(globalThis, 'fetch', async (path) => path.includes('.csv?')
    ? new Response(fixture, { headers: { 'Content-Type': 'text/csv; charset=utf-8' } })
    : json({ items: [] }),
  );
  const controller = new AbortController();
  const filters = { keyId: 'key/name', model: 'doubao-test+', from: '2026-11-01', to: '2026-11-27' };

  await customerApi.usageReport(filters, 2, controller.signal);
  const downloaded = await customerApi.usageReportCsv(filters, controller.signal);
  assert.deepEqual(new Uint8Array(await downloaded.arrayBuffer()), fixture);

  const [[reportPath, read], [csvPath, exportOptions]] = fetch.mock.calls.map(({ arguments: args }) => args);
  const query = 'keyId=key%2Fname&model=doubao-test%2B&from=2026-11-01&to=2026-11-27';
  assert.equal(reportPath, '/api/customer/usage/report?' + query + '&page=2&pageSize=50');
  assert.equal(csvPath, '/api/customer/usage/report.csv?' + query);
  assert.equal(read.headers.Accept, 'application/json');
  assert.equal(exportOptions.headers.Accept, 'text/csv');
  for (const options of [read, exportOptions]) {
    assert.equal(options.credentials, 'same-origin');
    assert.equal(options.cache, 'no-store');
    assert.equal(options.signal, controller.signal);
    assert.equal(options.headers.Authorization, undefined);
  }
});

test('an expired usage report export returns 401 before downloading a response body', async (t) => {
  t.mock.method(globalThis, 'fetch', async () => json({ detail: 'fixture' }, 401));
  await assert.rejects(customerApi.usageReportCsv({}), (error) => error instanceof ApiError && error.status === 401);
});

test('monthly statements are paginated same-origin reads with a scoped CSV path', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => json({ status: 'estimate' }));
  const controller = new AbortController();
  assert.deepEqual(await customerApi.billing('2026-11', 2, controller.signal), { status: 'estimate' });
  const [[path, options]] = fetch.mock.calls.map(({ arguments: args }) => args);
  assert.equal(path, '/api/customer/billing?month=2026-11&page=2&pageSize=50');
  assert.equal(options.credentials, 'same-origin');
  assert.equal(options.cache, 'no-store');
  assert.equal(options.signal, controller.signal);
  assert.equal(options.headers.Authorization, undefined);
  const id = `stmt_${'a'.repeat(32)}`;
  assert.equal(customerApi.billingExportUrl(id), `/api/customer/billing/${id}/export.csv`);
  assert.equal(customerApi.billingExportUrl('../../me'), null);
  assert.equal(customerApi.billingExportUrl(null), null);
});

test('API Key changes and logout send CSRF and never use a bearer secret', async (t) => {
  const credential = 'fixture-only';
  const created = { key: { id: 'key_any' }, secret: 'fixture-secret' };
  const fetch = t.mock.method(globalThis, 'fetch', async (path, options) =>
    path.endsWith('/keys') && options.method === 'POST'
      ? json(created, 201)
      : new Response(null, { status: 204 }),
  );
  assert.deepEqual(await customerApi.createKey('集成脚本', credential), created);
  assert.equal(await customerApi.deleteKey('id/escape', credential), null);
  assert.equal(await customerApi.logout(credential), null);

  const requests = fetch.mock.calls.map(({ arguments: args }) => args);
  assert.deepEqual(
    requests.map(([path, options]) => [path, options.method]),
    [
      ['/api/customer/keys', 'POST'],
      ['/api/customer/keys/id%2Fescape', 'DELETE'],
      ['/api/customer/logout', 'POST'],
    ],
  );
  assert.deepEqual(JSON.parse(requests[0][1].body), { name: '集成脚本' });
  for (const [, options] of requests) {
    assert.equal(options.headers['X-CSRF-Token'], credential);
    assert.equal(options.headers.Authorization, undefined);
  }
});

test('temporary API Key creation uses its dedicated endpoint and sends lifetime in seconds', async (t) => {
  const created = { key: { expiresAt: '2026-12-01T01:00:00Z' }, secret: 'fixture-secret' };
  const fetch = t.mock.method(globalThis, 'fetch', async () => json(created, 201));
  const controller = new AbortController();

  assert.deepEqual(await customerApi.createTemporaryKey('模型体验', 3600, 'fixture-only', controller.signal), created);
  const [[path, options]] = fetch.mock.calls.map(({ arguments: args }) => args);
  assert.equal(path, '/api/customer/keys/temporary');
  assert.equal(options.method, 'POST');
  assert.equal(options.headers['X-CSRF-Token'], 'fixture-only');
  assert.equal(options.signal, controller.signal);
  assert.deepEqual(JSON.parse(options.body), { name: '模型体验', expiresInSeconds: 3600, autoName: true });
});

test('the customer selects permitted models from the session catalog and submits expiry and scope with CSRF', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async (path) =>
    path.endsWith('/key-models') ? json({ models: [{ id: 'glm-5.4', type: 'text' }] }) :
      json({ detail: { code: 'invalid_key_models' } }, 422));
  assert.deepEqual((await customerApi.keyModels()).models.map((m) => m.id), ['glm-5.4']);
  const form = { name: '脚本', expiresInDays: 30, allowedModels: ['glm-5.4'] };
  await assert.rejects(customerApi.createKey(form, 'csrf-only'), (e) => e.status === 422 && e.code === 'invalid_key_models');
  const [[read, get], [write, post]] = fetch.mock.calls.map((c) => c.arguments);
  assert.equal(read, '/api/customer/key-models');
  assert.equal(get.credentials, 'same-origin');
  assert.equal(write, '/api/customer/keys');
  assert.deepEqual(JSON.parse(post.body), form);
  assert.equal(post.headers['X-CSRF-Token'], 'csrf-only');
  assert.equal(post.headers.Authorization, undefined);
});

test('key access settings use a session PATCH with CSRF and preserve the duplicate-name error', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => json({detail: {code: 'key_name_conflict'}}, 409));
  await assert.rejects(customerApi.updateKey('id/escape', { name: 'other', ipAllowlist: [] }, 'csrf-only'),
    (e) => e.status === 409 && e.code === 'key_name_conflict');
  const [[path, options]] = fetch.mock.calls.map((c) => c.arguments);
  assert.equal(path, '/api/customer/keys/id%2Fescape');
  assert.equal(options.method, 'PATCH');
  assert.equal(options.headers['X-CSRF-Token'], 'csrf-only');
  assert.equal(options.headers.Authorization, undefined);
  assert.deepEqual(JSON.parse(options.body), {name: 'other', ipAllowlist: []});
});

test('expired sessions preserve status and do not replay mutations', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => json({ detail: 'fixture' }, 401));
  await assert.rejects(
    customerApi.createKey('test', 'fixture-only'),
    (error) => error instanceof ApiError && error.status === 401,
  );
  assert.equal(fetch.mock.callCount(), 1);
});

test('task records use only the customer session and key verification stays on the same origin', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async (path) =>
    path.endsWith('/playground/key') ? new Response(null, { status: 204 }) : json({ items: [] }),
  );
  const controller = new AbortController();
  const taskId = `vid_${'c'.repeat(32)}`;
  await customerApi.tasks({ taskId, fromDate: '2026-11-01', status: 'queued', page: 2 }, controller.signal);
  await customerApi.verifyPlaygroundKey('fixture-only', controller.signal);

  const [[list, listOptions], [verify, verifyOptions]] = fetch.mock.calls.map(({ arguments: args }) => args);
  assert.equal(
    list,
    `/api/customer/tasks?page=2&pageSize=20&taskId=${taskId}&fromDate=2026-11-01&status=queued`,
  );
  assert.equal(listOptions.credentials, 'same-origin');
  assert.equal(listOptions.cache, 'no-store');
  assert.equal(listOptions.headers.Authorization, undefined);
  assert.equal(listOptions.signal, controller.signal);
  assert.equal(verify, '/api/customer/playground/key');
  assert.equal(verifyOptions.headers.Authorization, 'Bearer fixture-only');
  assert.equal(verifyOptions.credentials, 'same-origin');
  assert.equal(verifyOptions.redirect, 'error');
  assert.equal(verifyOptions.signal, controller.signal);
});
