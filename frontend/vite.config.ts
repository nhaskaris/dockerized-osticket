import { resolve } from 'node:path'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The app is served at /scp/app/ by the web container. In development (npm run dev) /api goes to a running backend.
const BACKEND = process.env.BACKEND_URL ?? 'http://127.0.0.1:8000'

export default defineConfig({
  base: '/scp/app/',
  plugins: [react()],
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    // the agent panel (index.html) and the support portal (client.html) are two pages of one build
    rollupOptions: { input: { index: resolve(__dirname, 'index.html'), client: resolve(__dirname, 'client.html') } },
  },
  server: {
    proxy: { '/api': { target: BACKEND } },
  },
})
