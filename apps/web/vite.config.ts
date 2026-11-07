import type { IncomingMessage } from 'node:http'
import { fileURLToPath, URL } from 'node:url'

import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// The UI is same-origin in production; in development Vite forwards the API paths to the
// Litestar process, so the client never needs CORS or an absolute base URL. The regex is
// explicit because the SPA owns the rest of the URL space (`/chat`, `/corpus`, `/queue`).
const API_PATHS =
  /^\/(v1\/)?(ask|auth|audit|search|ingest|jobs|documents|sources|sessions|keys|info|me|healthz|readyz|schema)/
const apiTarget = process.env.OCRAG_API ?? 'http://127.0.0.1:8000'

/**
 * `/search` is both an API call (POST, JSON) and a screen (GET, HTML). A browser opening a
 * link asks for HTML and must get the SPA; without this the proxy would forward the deep
 * link to the API and answer 405 instead of loading the app.
 */
function spaRequest(req: IncomingMessage): string | undefined {
  const wantsHtml = (req.headers.accept ?? '').includes('text/html')
  return wantsHtml && (req.method === 'GET' || req.method === 'HEAD') ? '/index.html' : undefined
}

const proxy = {
  [API_PATHS.source]: { target: apiTarget, changeOrigin: false, bypass: spaRequest },
}

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  server: { port: 5173, proxy },
  preview: { proxy },
  test: {
    // `lib/` is pure logic; a component test opts into jsdom with a `@vitest-environment`
    // docblock, so the fast suite stays free of a DOM.
    environment: 'node',
    include: ['src/**/*.test.ts', 'src/**/*.test.tsx'],
    setupFiles: ['./src/test/setup.ts'],
  },
})
