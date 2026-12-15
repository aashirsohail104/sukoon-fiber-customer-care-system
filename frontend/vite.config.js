import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Development server proxies /api to the FastAPI backend on port 8000.
// Production serves the built files from FastAPI (frontend/dist).
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: false,
      },
    },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
});
