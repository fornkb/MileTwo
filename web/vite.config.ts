import react from "@vitejs/plugin-react";
import { loadEnv } from "vite";
import { defineConfig } from "vitest/config";

export default defineConfig(({ mode }) => {
  // The real server of this machine. Several people can each run their own.
  const backend = loadEnv(mode, ".", "BACKEND").BACKEND ?? "http://127.0.0.1:8000";
  return {
    plugins: [react()],
    server: {
      host: "127.0.0.1",
      strictPort: true,
      proxy: { "/api": backend, "/healthz": backend, "/readyz": backend },
    },
    test: { include: ["src/**/*.test.{ts,tsx}"] },
  };
});
