import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 本机开发配置：只监听回环地址，端口 5174；/api 代理到本机 Django 8001。
// 构建产物输出到 dist，由 Django 以同源方式提供，不引用任何外部静态资源。
export default defineConfig({
  plugins: [vue()],
  base: '/static/',
  build: {
    outDir: 'dist',
    assetsDir: 'assets',
    emptyOutDir: true,
    // 不生成 sourcemap，避免把源码映射地址写进产物。
    sourcemap: false,
  },
  server: {
    host: '127.0.0.1',
    port: 5174,
    strictPort: true,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8001',
        changeOrigin: false,
      },
    },
  },
})
