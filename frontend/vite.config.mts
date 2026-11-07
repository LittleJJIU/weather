import { defineConfig, loadEnv } from 'vite';
import vue from '@vitejs/plugin-vue';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.', '');
  const weatherBackend = env.VITE_WEATHER_API_BASE_URL || 'http://127.0.0.1:8002';
  const robotBackend = env.VITE_ROBOT_API_BASE_URL || 'http://localhost:8081';
  const robotAlgorithm = env.VITE_ROBOT_ALGORITHM_BASE_URL || 'http://localhost:5001';
  const robotAlgorithmTimeout = Number(env.VITE_ROBOT_ALGORITHM_PROXY_TIMEOUT_MS || 1800000);
  const twinDataBackend = env.VITE_TWIN_DATA_BASE_URL || 'http://127.0.0.1:8765';
  const useRemoteTwinData = env.VITE_USE_REMOTE_TWIN_DATA === 'true';

  return {
    plugins: [vue()],
    server: {
      port: 5173,
      proxy: {
        '/robot-video': {
          target: env.VITE_ROBOT_VIDEO_BASE_URL || weatherBackend,
          changeOrigin: true,
          ws: true,
        },
        '/api/v1': weatherBackend,
        '/static': weatherBackend,
        '/uploads': weatherBackend,
        '/datasets': weatherBackend,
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
          target: weatherBackend,
          ws: true,
          changeOrigin: true,
        },
        '/coop3d-data': {
          target: env.VITE_COOP3D_DATA_BASE_URL || 'http://127.0.0.1:8767',
          changeOrigin: true,
          rewrite: path => path.replace(/^\/coop3d-data(?=\/|$)/, ''),
        },
        // 数字孪生静态数据：默认读取本地 public/twin-data
        // 设置 VITE_USE_REMOTE_TWIN_DATA=true 时才代理到 Linux
        ...(useRemoteTwinData
          ? {
              '/twin-data': {
                target: twinDataBackend,
                changeOrigin: true,
                rewrite: (path: string) =>
                  path.replace(/^\/twin-data(?=\/|$)/, ''),
              },
            }
          : {}),
      },
    },
  };
});
