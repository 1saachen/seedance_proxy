import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { createServer } from 'vite';

const exec = promisify(execFile);
const web = fileURLToPath(new URL('../', import.meta.url));
const origin = 'https://relay.example';
const paths = ['/', '/docs/', '/models/doubao-seed/', '/models/glm-5-4/', '/models/seedream/', '/pricing/'];
const privatePaths = ['/console/', '/admin/'];
const canonical = /<link rel="canonical" href="([^"]+)"/g;
const noindex = /<meta name="robots" content="[^"]*\bnoindex\b/i;
const matches = (s, regex) => [...s.matchAll(regex)].map((m) => m[1]);

async function build(t, siteOrigin) {
  const dir = await mkdtemp(join(tmpdir(), 'rich-search-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  await exec(process.execPath, ['node_modules/vite/bin/vite.js', 'build', '--outDir', dir], {
    cwd: web, env: { ...process.env, SEEDANCE_SITE_ORIGIN: siteOrigin,
      SEEDANCE_GOOGLE_SITE_VERIFICATION: 'example_google', SEEDANCE_BAIDU_SITE_VERIFICATION: 'example_baidu' },
  });
  return (file) => readFile(join(dir, file), 'utf8');
}

test('the public build links every canonical page and anchor without JavaScript', async (t) => {
  const read = await build(t, origin);
  const urls = matches(await read('sitemap.xml'), /<loc>([^<]+)<\/loc>/g);
  assert.deepEqual(urls.sort(), paths.map((path) => origin + path).sort());
  const robots = await read('robots.txt');
  assert.ok(robots.includes('Sitemap: ' + origin + '/sitemap.xml'));
  assert.match(robots, /^User-agent: \*$/m);
  for (const path of [...paths, ...privatePaths]) {
    assert.ok(!matches(robots, /^Disallow: (\S+)$/gm).some((rule) => path.startsWith(rule)), path);
  }
  assert.match(robots, /^Disallow: \/api\/$/m);
  assert.match(robots, /^Disallow: \/v1\/$/m);

  const pages = new Map();
  const titles = new Set();
  const descriptions = new Set();
  for (const path of paths) {
    const html = await read(path.slice(1) + 'index.html');
    pages.set(path, html);
    assert.deepEqual(matches(html, canonical), [origin + path]);
    assert.ok(html.includes('property="og:url" content="' + origin + path + '"'));
    assert.doesNotMatch(html, noindex);
    assert.doesNotMatch(html, /seedance|\/api\/customer\/docs\/video/i);
    assert.equal(matches(html, /<h1\b[^>]*>([^<]+)<\/h1>/g).length, 1);
    const [title] = matches(html, /<title>([^<]+)<\/title>/g);
    const [summary] = matches(html, /<meta name="description" content="([^"]+)"/g);
    assert.ok(title && summary && html.includes('<main'), path);
    titles.add(title);
    descriptions.add(summary);
    const schema = JSON.parse(matches(html, /<script type="application\/ld\+json">(.*?)<\/script>/gs)[0]);
    if (path === '/') {
      assert.equal(schema['@type'], 'WebSite');
      assert.equal(schema.url, origin + '/');
      assert.match(html, /name="google-site-verification" content="example_google"/);
      assert.match(html, /name="baidu-site-verification" content="example_baidu"/);
    } else {
      assert.equal(schema['@type'], 'BreadcrumbList');
      assert.deepEqual(schema.itemListElement.map((item) => item.item), [origin + '/', origin + path]);
      assert.doesNotMatch(html, /site-verification/);
    }
  }
  assert.equal(titles.size, paths.length);
  assert.equal(descriptions.size, paths.length);
  const fromHome = new Set();
  for (const [path, html] of pages) {
    for (const href of matches(html, /<a\b[^>]*\bhref="([^"]+)"/g)) {
      const target = new URL(href, origin + path);
      if (target.origin !== origin) continue;
      if (privatePaths.includes(target.pathname) || target.pathname === '/openapi.json') continue;
      assert.ok(pages.has(target.pathname), href);
      if (target.hash) assert.ok(pages.get(target.pathname).includes('id="' + target.hash.slice(1) + '"'), href);
      if (path === '/') fromHome.add(target.pathname);
    }
  }
  assert.deepEqual([...fromHome].sort(), [...paths].sort());
  await t.test('public guides omit prices and existing billing bookmarks lead to usage information', () => {
    for (const [path, html] of pages) {
      assert.doesNotMatch(html, /参考价|刊例价|价格表|计费示例|首张免费|price-table/, path);
      assert.doesNotMatch(html.replace(/<[^>]+>/g, ' '), /[¥￥]\s*\d|\d(?:[.,]\d+)*\s*元/, path);
      if (path === '/docs/' || path.startsWith('/models/')) {
        assert.doesNotMatch(html, /href="\/pricing(?:[/"#?])/, path);
      }
    }
    const billing = pages.get('/pricing/');
    assert.doesNotMatch(billing, /开发者指南/);
    assert.match(billing, /href="\/console\/#prices"/);
    assert.match(billing, /href="\/console\/#billing"/);
    for (const section of ['text', 'image', 'project']) {
      assert.ok(billing.includes('<section id="' + section + '">'));
    }
  });
  for (const path of privatePaths) {
    const html = await read(path.slice(1) + 'index.html');
    assert.match(html, noindex);
    assert.deepEqual(matches(html, canonical), []);
    assert.doesNotMatch(html, /site-verification/);
  }
  const { stdout: map } = await exec(process.execPath, ['scripts/nginx-search-map.js'], { cwd: web });
  for (const path of paths) assert.ok(map.includes('    ' + path + ' "";'));
  for (const path of [...privatePaths, '/api/', '/v1/']) assert.ok(!map.includes(path));
  assert.ok(map.includes('default "noindex, nofollow"'));
});

test('an unconfigured build is not indexable and publishes no verification or sitemap', async (t) => {
  const read = await build(t, '');
  assert.equal(await read('robots.txt'), 'User-agent: *\nDisallow: /\n');
  await assert.rejects(read('sitemap.xml'), { code: 'ENOENT' });
  for (const path of paths) {
    const html = await read(path.slice(1) + 'index.html');
    assert.match(html, noindex);
    assert.deepEqual(matches(html, canonical), []);
    assert.doesNotMatch(html, /site-verification|application\/ld\+json/);
  }
});

test('dev serves the readable guide, blocks crawlers and returns 404 for missing pages', async (t) => {
  const previous = process.env.SEEDANCE_SITE_ORIGIN;
  process.env.SEEDANCE_SITE_ORIGIN = origin;
  t.after(() => {
    if (previous === undefined) delete process.env.SEEDANCE_SITE_ORIGIN;
    else process.env.SEEDANCE_SITE_ORIGIN = previous;
  });
  const server = await createServer({ root: web, logLevel: 'error',
    server: { host: '127.0.0.1', port: 0, hmr: false, watch: null } });
  t.after(() => server.close());
  await server.listen();
  const base = 'http://127.0.0.1:' + server.httpServer.address().port;
  const page = await fetch(base + '/models/seedream/');
  assert.equal(page.status, 200);
  const html = await page.text();
  assert.match(html, /<h1>Seedream 图片生成 API<\/h1>/);
  assert.match(html, noindex);
  assert.doesNotMatch(html, /rel="canonical"|site-verification/);
  assert.equal(await (await fetch(base + '/robots.txt')).text(), 'User-agent: *\nDisallow: /\n');
  assert.equal((await fetch(base + '/missing-page/')).status, 404);
});
