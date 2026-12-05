import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  // Set API_URL to point the dev server at a backend on another port.
  const api = loadEnv(mode, ".", "").API_URL || "http://localhost:8000";
  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: {
        "/healthz": api,
        "/v1": api,
      },
    },
  };
});
