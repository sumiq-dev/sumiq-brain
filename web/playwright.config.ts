import { existsSync } from "node:fs";
import { defineConfig, devices } from "@playwright/test";

const PORT = 4180;
const CI = !!process.env.CI;
// The harness is Python: use the project's virtualenv when there is one, else whatever is on PATH.
const VENV = "../.venv/bin/python";
const PYTHON = process.env.E2E_PYTHON ?? (existsSync(VENV) ? VENV : "python3");

// The tests run against the production build, served by the real harness (see e2e/stack/server.py).
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  forbidOnly: CI,
  retries: CI ? 2 : 0,
  workers: CI ? 2 : undefined,
  reporter: CI ? [["github"], ["html", { open: "never" }]] : [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    trace: "on-first-retry",
    screenshot: "only-on-failure",
    locale: "en-US",
    colorScheme: "light",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: `npm run build && ${PYTHON} e2e/stack/server.py --port ${PORT}`,
    url: `http://127.0.0.1:${PORT}/api/health`,
    reuseExistingServer: false,
    timeout: 180_000,
  },
});
