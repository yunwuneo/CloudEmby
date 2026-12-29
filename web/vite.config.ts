import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

export default defineConfig({
  base: '/console/',
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8096',
        changeOrigin: true,
      },
      '/emby': {
        target: 'http://127.0.0.1:8096',
        changeOrigin: true,
      },
      '/health': {
        target: 'http://127.0.0.1:8096',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
});
