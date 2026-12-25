import react from "@vitejs/plugin-react";
import { loadEnv } from "vite";
import { defineConfig } from "vitest/config";

export default defineConfig(({ mode }) => {
  // The real server of this machine. Several people can each run their own.
  const backend = loadEnv(mode, ".", "BACKEND").BACKEND ?? "http://127.0.0.1:8000";
  return {
    plugins: [react()],
    // Vite allows one dev server per cache folder, so each backend gets a folder of its own.
    cacheDir: `node_modules/.vite/${new URL(backend).port || "default"}`,
    // Small fonts would become data addresses, and the page may load fonts only from our server.
    build: { assetsInlineLimit: 0 },
    server: {
      host: "127.0.0.1",
      strictPort: true,
      // The server compares Host and Origin, so the proxy must leave the Host as it is.
      proxy: Object.fromEntries(
        ["/api", "/healthz", "/readyz"].map((path) => [
          path,
          { target: backend, changeOrigin: false },
        ]),
      ),
    },
    test: { include: ["src/**/*.test.{ts,tsx}"] },
  };
});
