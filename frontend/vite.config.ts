import { resolve } from 'node:path'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The app is served by osTicket at /scp/app/ (built into osTicket/upload/scp/app/).
// In development (npm run dev) requests to /scp/ go to a running osTicket.
const OSTICKET = process.env.OSTICKET_URL ?? 'http://localhost:8099'

export default defineConfig({
  base: '/scp/app/',
  plugins: [react()],
  build: {
    outDir: '../osTicket/upload/scp/app',
    emptyOutDir: true,
    // the agent panel (index.html), the support portal (client.html) and the preview of the new backend (next.html)
    rollupOptions: { input: { index: resolve(__dirname, 'index.html'), client: resolve(__dirname, 'client.html'), next: resolve(__dirname, 'next.html') } },
  },
  server: {
    proxy: { '/scp/app-api.php': { target: OSTICKET, changeOrigin: true }, '/api/v1': { target: OSTICKET, changeOrigin: true }, '/client-api.php': { target: OSTICKET, changeOrigin: true } },
  },
})
