import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const backend = process.env.PBNIFY_BACKEND ?? process.env.PBONICA_BACKEND ?? "http://127.0.0.1:8000";

export default defineConfig(({ command }) => ({
  plugins: [react()],
  // In production Django serves index.html and whitenoise serves the assets under /static/.
  base: command === "build" ? "/static/" : "/",
  server: {
    host: "0.0.0.0",
    port: 5173,
    proxy: {
      "/api": backend,
      "/preview": backend,
      "/admin": backend,
      "/static/admin": backend,
    },
  },
}));
