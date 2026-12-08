import { fileURLToPath } from 'node:url';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';
import { publicPages, searchMetadata } from './search-pages.js';

const backendOrigin = process.env.SEEDANCE_BACKEND_ORIGIN || 'http://127.0.0.1:8000';
const backendProxy = {
  target: backendOrigin,
  configure(proxyServer) {
    proxyServer.on('proxyReq', (outgoing, incoming) => {
      outgoing.removeHeader('forwarded');
      outgoing.removeHeader('x-real-ip');
      outgoing.removeHeader('x-forwarded-for');
      if (incoming.socket.remoteAddress) outgoing.setHeader('x-forwarded-for', incoming.socket.remoteAddress);
    });
  },
};
const proxy = { '/api': backendProxy, '/v1': backendProxy, '/openapi.json': backendProxy };

export default defineConfig({
  appType: 'mpa',
  plugins: [react(), searchMetadata()],
  server: { proxy },
  preview: { proxy },
  build: {
    rolldownOptions: {
      input: [...publicPages.map(({ path }) => path), '/console/', '/admin/'].map((path) =>
        fileURLToPath(new URL(`.${path}index.html`, import.meta.url)),
      ),
    },
  },
});
