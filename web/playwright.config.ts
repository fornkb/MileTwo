import { defineConfig, devices } from "@playwright/test";
import { loadEnv } from "vite";

/* `python -m tools.tasks e2e` starts one server for each worker and then calls this. */
const given = loadEnv("test", ".", "E2E");

export default defineConfig({
  testDir: "e2e",
  testMatch: "*.spec.ts",
  outputDir: "../private/runs/e2e", // pictures and traces of failures stay on this machine
  fullyParallel: true,
  workers: Number(given.E2E_WORKERS ?? 1),
  timeout: 45_000,
  expect: { timeout: 10_000 },
  reporter: [["list"]],
  // The browser that is installed already. Nothing is downloaded.
  use: { channel: "chrome", locale: "en-IN", timezoneId: "Asia/Kolkata", screenshot: "only-on-failure" },
  projects: [
    { name: "desktop", use: { viewport: { width: 1440, height: 900 } } },
    {
      name: "phone",
      use: { ...devices["Pixel 7"], channel: "chrome", viewport: { width: 390, height: 844 } },
    },
  ],
});
