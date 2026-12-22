/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  server: {
    // Le backend vérifie Host et Origin : on présente les siens à travers le proxy de dev.
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on('proxyReq', (request) => {
            // Seule une origine locale est réécrite : les autres doivent rester refusées.
            const origin = String(request.getHeader('origin') ?? '')
            if (/^http:\/\/(localhost|127\.0\.0\.1):\d+$/.test(origin)) {
              request.setHeader('origin', 'http://127.0.0.1:8000')
            }
          })
        },
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    restoreMocks: true,
    unstubGlobals: true,
  },
})
