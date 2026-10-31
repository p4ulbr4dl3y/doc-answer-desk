import { fileURLToPath, URL } from 'node:url'

import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// The UI is same-origin in production; in development Vite forwards the API paths to the
// Litestar process, so the client never needs CORS or an absolute base URL. The regex is
// explicit because the SPA owns the rest of the URL space (`/corpus`, `/chat`, `/queue`).
const API_PATHS =
  /^\/(ask|search|ingest|jobs|documents|sources|sessions|info|me|healthz|readyz|schema)/
const apiTarget = process.env.OCRAG_API ?? 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  server: {
    port: 5173,
    proxy: { [API_PATHS.source]: { target: apiTarget, changeOrigin: false } },
  },
  test: {
    // `lib/` is pure logic; a component test opts into jsdom with a `@vitest-environment`
    // docblock, so the fast suite stays free of a DOM.
    environment: 'node',
    include: ['src/**/*.test.ts', 'src/**/*.test.tsx'],
    setupFiles: ['./src/test/setup.ts'],
  },
})
