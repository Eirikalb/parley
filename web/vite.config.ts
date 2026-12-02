import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In dev, the Parley server runs on :7600 and Vite proxies to it.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:7600",
      "/ws": { target: "ws://127.0.0.1:7600", ws: true },
      "/rtc": { target: "ws://127.0.0.1:7600", ws: true },
      "/manifest.webmanifest": "http://127.0.0.1:7600",
    },
  },
  build: { outDir: "dist", sourcemap: false, chunkSizeWarningLimit: 1500 },
});
