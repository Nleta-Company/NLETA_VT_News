import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const apiProxyTarget = process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8000'
const apiProxyUrl = new URL(apiProxyTarget)
if (
  apiProxyUrl.protocol !== 'http:' ||
  !['127.0.0.1', 'localhost'].includes(apiProxyUrl.hostname) ||
  apiProxyUrl.username ||
  apiProxyUrl.password ||
  apiProxyUrl.search ||
  apiProxyUrl.hash
) {
  throw new Error('VITE_API_PROXY_TARGET must use HTTP and a loopback host.')
}

export default defineConfig({
  plugins: [react()],
  envDir: 'node_modules/.nleta-vt-no-env',
  define: {
    'import.meta.env.VITE_API_BASE_URL': JSON.stringify(
      process.env.VITE_API_BASE_URL || '',
    ),
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: {
      '/api': {
        target: apiProxyTarget,
        changeOrigin: true,
      },
    },
  },
})
