import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// `npm run dev` proxies API calls to `nauto serve` on port 5000.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { '/api': 'http://127.0.0.1:5000' },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    // React + MUI in one ~180 kB (gzip) chunk is fine for an internal tool.
    chunkSizeWarningLimit: 800,
  },
  test: {
    environment: 'happy-dom',
  },
})
