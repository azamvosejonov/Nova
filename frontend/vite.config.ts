import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";

export default defineConfig({
  plugins: [react()],
  resolve: {
    // The i18n catalogs are shared with the backend so the two cannot drift.
    alias: { "@i18n": path.resolve(__dirname, "../shared/i18n") },
  },
  server: {
    port: 5173,
    fs: { allow: [path.resolve(__dirname), path.resolve(__dirname, "../shared")] },
    proxy: { "/api": { target: "http://127.0.0.1:8000", changeOrigin: true } },
  },
  test: { environment: "jsdom", globals: true },
});
