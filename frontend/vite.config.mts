import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';

export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      '/api/v1': 'http://localhost:8002',
      '/static': 'http://localhost:8002',
      '/uploads': 'http://localhost:8002',
      '/ws': {
        target: 'ws://127.0.0.1:8002',
        ws: true,
        changeOrigin: true,
      },
    },
  },
});
