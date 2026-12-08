// Public HTML entries. The build uses the same paths for the page navigation,
// canonical URLs and sitemap. Private applications are separate Vite inputs.
export const publicPages = [
  { path: '/', label: 'Rich 中转' },
  { path: '/docs/', label: 'API 接入文档' },
  {
    path: '/models/doubao-seed/', label: '豆包 Seed 2.1', heading: '豆包 Seed 2.1 对话 API',
    title: '豆包 Seed 2.1 API 接入与选型指南 | Rich 中转',
    description: '比较豆包 Seed 2.1 Lite 和 Pro 的适用任务与 Token 费用，用同一段流式对话示例测试摘要、写作和代码任务。',
  },
  {
    path: '/models/glm-5-4/', label: '智谱 GLM-5.4', heading: '智谱 GLM-5.4 推理 API',
    title: '智谱 GLM-5.4 API 接入、深度思考与输出限制 | Rich 中转',
    description: '使用 glm-5.4 处理代码和多步推理，设置思考与回答共用的 Token 上限，读取最终回复并排查参数错误。',
  },
  {
    path: '/models/seedream/', label: '豆包 Seedream', heading: 'Seedream 图片生成 API',
    title: '豆包 Seedream 图片生成 API、参考图与尺寸选择 | Rich 中转',
    description: '用 Seedream 5.5 或 5.0 Pro 将提示词和参考图生成图片。按目标画幅选择模型与尺寸，查看返回的图片并安全重试请求。',
  },
  {
    path: '/pricing/', label: '模型价格', heading: '文本与图片模型 API 价格',
    title: '豆包 Seed、GLM 与 Seedream API 价格与计费示例 | Rich 中转',
    description: '查看方舟公开参考价，用一次文本对话和一次参考图生图算清 Token、张数和像素档位的费用。登录工作台可查项目生效单价。',
  },
];

const publicByPath = new Map(publicPages.map((page) => [page.path, page]));
const [home, docs] = publicPages;
const blocked = 'User-agent: *\nDisallow: /\n';

// Guide content is authored as HTML sections. Wrap it before Vite resolves
// assets so the initial HTTP response contains all navigation and article text.
function guideHtml(page, body) {
  const links = publicPages.slice(1).map(({ path, label }) =>
    `<li><a href="${path}"${path === page.path ? ' aria-current="page"' : ''}>${label}</a></li>`,
  ).join('\n');
  return `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>${page.title}</title>
  <meta name="description" content="${page.description}" />
  <meta property="og:type" content="website" />
  <meta property="og:locale" content="zh_CN" />
  <meta property="og:site_name" content="${home.label}" />
  <meta property="og:title" content="${page.title}" />
  <meta property="og:description" content="${page.description}" />
  <link rel="stylesheet" href="/src/styles.css" />
  <link rel="stylesheet" href="/docs-assets/reference.css" />
  <script defer src="/docs-assets/reference.js"></script>
</head>
<body class="docs-page">
  <a class="skip-link" href="#guide">跳到正文</a>
  <div class="docs-masthead"><header class="public-header page-width">
    <a class="wordmark" href="/" aria-label="Rich 中转首页"><span class="brand-mark" aria-hidden="true">R</span><span>${home.label}</span></a>
    <nav class="public-nav" aria-label="主导航"><a href="${docs.path}">${docs.label}</a><a class="button secondary" href="/console/">工作台</a></nav>
  </header></div>
  <div class="docs-layout page-width">
    <nav class="docs-toc" aria-labelledby="guide-nav"><h2 id="guide-nav">开发者指南</h2><ul>${links}</ul></nav>
    <main class="docs-main" id="guide">
      <nav class="guide-crumb" aria-label="面包屑"><a href="/">${home.label}</a><span aria-hidden="true"> / </span><span aria-current="page">${page.label}</span></nav>
      <header><h1>${page.heading}</h1><p>${page.description}</p></header>
      ${body}
    </main>
  </div>
</body>
</html>`;
}

export function searchMetadata() {
  const configured = process.env.SEEDANCE_SITE_ORIGIN;
  const origin = configured ? new URL(configured) : null;
  if (origin && (origin.protocol !== 'https:' || origin.href !== `${origin.origin}/`)) {
    throw new Error('SEEDANCE_SITE_ORIGIN must be a public HTTPS origin');
  }
  const verification = [
    ['google-site-verification', process.env.SEEDANCE_GOOGLE_SITE_VERIFICATION],
    ['baidu-site-verification', process.env.SEEDANCE_BAIDU_SITE_VERIFICATION],
  ].filter(([, value]) => value);
  if (origin && verification.some(([, value]) => !/^[\w.=-]+$/.test(value))) {
    throw new Error('Set site verification to the public meta content value only');
  }

  return {
    name: 'rich-public-search',
    configureServer(server) {
      server.middlewares.use('/robots.txt', (_req, res) => {
        res.setHeader('Content-Type', 'text/plain; charset=utf-8');
        res.end(blocked);
      });
    },
    transformIndexHtml: {
      order: 'pre',
      handler(source, context) {
        const page = publicByPath.get(context.path.replace(/\/index\.html$/, '/'));
        if (!page) return;
        const html = page.heading ? guideHtml(page, source) : source;
        const meta = (name, content) => ({ tag: 'meta', attrs: { name, content }, injectTo: 'head' });
        if (!origin || context.server) return { html, tags: [meta('robots', 'noindex')] };

        const url = new URL(page.path, origin).href;
        const schema = page === home
          ? { '@type': 'WebSite', name: home.label, url, inLanguage: 'zh-CN' }
          : { '@type': 'BreadcrumbList', itemListElement: [home, page].map((item, i) => ({
            '@type': 'ListItem', position: i + 1, name: item.label, item: new URL(item.path, origin).href,
          })) };
        return { html, tags: [
          { tag: 'link', attrs: { rel: 'canonical', href: url }, injectTo: 'head' },
          { tag: 'meta', attrs: { property: 'og:url', content: url }, injectTo: 'head' },
          { tag: 'script', attrs: { type: 'application/ld+json' }, injectTo: 'head',
            children: JSON.stringify({ '@context': 'https://schema.org', ...schema }).replaceAll('<', '\\u003c') },
          ...(page === home ? verification.map(([name, value]) => meta(name, value)) : []),
        ] };
      },
    },
    generateBundle() {
      const rules = origin
        ? `User-agent: *\nDisallow: /api/\nDisallow: /v1/\nDisallow: /health\nDisallow: /openapi.json\nSitemap: ${origin.origin}/sitemap.xml\n`
        : blocked;
      this.emitFile({ type: 'asset', fileName: 'robots.txt', source: rules });
      if (!origin) return;
      const urls = publicPages.map(({ path }) => `  <url><loc>${new URL(path, origin).href}</loc></url>`).join('\n');
      this.emitFile({ type: 'asset', fileName: 'sitemap.xml',
        source: `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls}\n</urlset>\n` });
    },
  };
}
