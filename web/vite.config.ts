import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 前端构建产物输出到 site/（后端单端口托管）；开发服务器 /api 代理到 FastAPI(8000)
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "site",
    emptyOutDir: true,
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
      },
    },
  },
});
