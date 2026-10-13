import { defineConfig, loadEnv } from 'vite';
import vue from '@vitejs/plugin-vue';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.', '');
  const robotBackend = env.VITE_ROBOT_API_BASE_URL || 'http://localhost:8081';
  const robotAlgorithm = env.VITE_ROBOT_ALGORITHM_BASE_URL || 'http://localhost:5001';
  const robotAlgorithmTimeout = Number(env.VITE_ROBOT_ALGORITHM_PROXY_TIMEOUT_MS || 1800000);

  return {
    plugins: [vue()],
    server: {
      port: 5173,
      proxy: {
        '/robot-video': {
          target: env.VITE_ROBOT_VIDEO_BASE_URL || 'http://127.0.0.1:8002',
          changeOrigin: true,
          ws: true,
        },
        '/api/v1': 'http://localhost:8002',
        '/static': 'http://localhost:8002',
        '/uploads': 'http://localhost:8002',
        '/datasets': 'http://localhost:8002',
        '/robot-api': {
          target: robotBackend,
          changeOrigin: true,
          rewrite: path => path.replace(/^\/robot-api/, '/api'),
        },
        '/robot-uploads': {
          target: robotBackend,
          changeOrigin: true,
          rewrite: path => path.replace(/^\/robot-uploads/, '/uploads'),
        },
        '/robot-algorithm': {
          target: robotAlgorithm,
          changeOrigin: true,
          timeout: robotAlgorithmTimeout,
          proxyTimeout: robotAlgorithmTimeout,
          rewrite: path => path.replace(/^\/robot-algorithm/, ''),
        },
        '/ws': {
          target: 'ws://127.0.0.1:8002',
          ws: true,
          changeOrigin: true,
        },
      },
    },
  };
});
