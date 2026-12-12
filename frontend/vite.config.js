import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Office 라이브 모드는 기존 로컬 실행 조회 API를 읽기 전용으로 호출한다.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://127.0.0.1:8030", changeOrigin: true },
    },
  },
});
