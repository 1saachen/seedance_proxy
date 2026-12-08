import { publicPages } from '../search-pages.js';

// For an existing Nginx vhost that sends a site-wide X-Robots-Tag. Include at
// http scope and use $richproxy_robots only in the indexable site's server.
const files = ['/robots.txt', '/sitemap.xml', '/coastal-tram.webp'];
const paths = publicPages.flatMap(({ path }) => [
  ...(path === '/' ? [] : [path.slice(0, -1)]), path, path + 'index.html',
]);
console.log([
  'map $uri $richproxy_robots {',
  '    default "noindex, nofollow";',
  ...[...paths, ...files].map((path) => '    ' + path + ' "";'),
  '}',
].join('\n'));
