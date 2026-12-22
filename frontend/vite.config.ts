import { resolve } from 'node:path'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The app is served by osTicket at /scp/app/ (built into osTicket/upload/scp/app/).
// In development (npm run dev) requests to /scp/ go to a running osTicket.
const OSTICKET = process.env.OSTICKET_URL ?? 'http://localhost:8099'
const BACKEND = process.env.BACKEND_URL ?? 'http://127.0.0.1:8000'

export default defineConfig({
  base: '/scp/app/',
  plugins: [react()],
  build: {
    outDir: '../osTicket/upload/scp/app',
    emptyOutDir: true,
    // the agent panel (index.html) and the support portal (client.html) are two pages of one build
    rollupOptions: { input: { index: resolve(__dirname, 'index.html'), client: resolve(__dirname, 'client.html') } },
  },
  server: {
    proxy: { '/api': { target: BACKEND }, '/scp/app-api.php': { target: OSTICKET, changeOrigin: true }, '/scp/signin-api.php': { target: OSTICKET, changeOrigin: true }, '/client-api.php': { target: OSTICKET, changeOrigin: true } },
  },
})
