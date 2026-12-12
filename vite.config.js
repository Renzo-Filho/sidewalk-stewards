import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the API (backend/server.py) serves the data, the saves and the tiles.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": { target: "http://localhost:8001", changeOrigin: true },
      "/tiles": { target: "http://localhost:8001", changeOrigin: true },
    },
  },
});
