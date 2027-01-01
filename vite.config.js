import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Set CODEATLAS_API_TARGET when the backend does not run on port 8000.
const apiTarget = process.env.CODEATLAS_API_TARGET || "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": {
        target: apiTarget,
        changeOrigin: true,
        timeout: 150000,
        proxyTimeout: 150000,
      },
    },
  },
  preview: {
    host: "127.0.0.1",
    port: 4173,
    strictPort: true,
  },
});
