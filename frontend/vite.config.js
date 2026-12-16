import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// GitHub Pages base path for user/organization site
// Change '/sukoon-fiber-customer-care-system/' to '/' if deploying to project site
const base = process.env.GITHUB_PAGES ? "/sukoon-fiber-customer-care-system/" : "/";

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
    // Add asset inline limit and sourcemap settings if needed
    assetsInlineLimit: 4096,
  },
  base: base,
});