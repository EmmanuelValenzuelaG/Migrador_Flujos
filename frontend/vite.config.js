import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'node:path'

export default defineConfig({
  plugins: [vue()],
  base: '/static/vue/',
  build: {
    outDir: resolve(__dirname, '../static/vue'),
    emptyOutDir: true,
    manifest: true,
    sourcemap: false,
  },
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:55480',
      '/login': 'http://127.0.0.1:55480',
      '/static/brand': 'http://127.0.0.1:55480',
    },
  },
})
